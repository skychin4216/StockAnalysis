# -*- coding: utf-8 -*-
"""当前生产短线链（WBO 主战场）2008 起完整回测。

## 口径（2026-11-29）
生产短线链 = `AutoQuant/usecase_screen.py:304-308` → `_wbo_short.scan_short()`
（三态链 2026-11-26 已删除，见手册 §140；本脚本测的是**当前生产链**）。

无未来函数：
- 每周/每月最后一个交易日为锚点，只把该日及之前的 snaps 喂给 scan_short；
- 性能优化：每个锚点裁剪到最近 140 根（scan_short 只需近 90 根 + lookback），
  已验证与全量 snaps 结果完全一致（同一批代码）；
- 复权坏点：`_kline_store.sanitize_snaps` 消毒（MAX_DAY_CHG=0.21）。

买入 = 锚点次日开盘（更保守）；卖出 = 持有 N 日后收盘（N=1/5/10/20）。
成本 0.2% 单边（与项目 `_node_ablation_bt` 一致，往返 0.4%）。

## 输出
`data/_wbo_short_bt2008.json`：{meta, summary, by_year, rows[]}
`data/_wbo_short_bt2008.jsonl`：逐笔明细（锚点/代码/买入/卖出/收益）
用法：python smalltools/wbo/wbo_short_bt2008.py [--anchor month|week] [--start 2008-01-01]
"""
from __future__ import print_function
import argparse
import io
import json
import os
import statistics
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
from kline import kline_store as K 
from kline import kline_clean as KC
from wbo import wbo_short as _wbo_short 

OUT = os.path.join(ROOT, "data", "_wbo_short_bt2008.json")
OUTL = os.path.join(ROOT, "data", "_wbo_short_bt2008.jsonl")
COST = 0.2  # 单边 %，往返 0.4%
FWDS = [1, 5, 10, 20]
CROP = 140


def anchors(store, start, kind):
    """所有票的交易日并集 → 每月/每周最后交易日。"""
    dates = set()
    for v in store.values():
        if isinstance(v, dict):
            for s in v.get("snaps", []):
                if s.get("date", "") >= start:
                    dates.add(s["date"])
    ds = sorted(dates)
    out = []
    if kind == "month":
        groups = {}
        for d in ds:
            groups.setdefault(d[:7], []).append(d)
        out = [v[-1] for v in groups.values()]
    else:
        # 按 ISO 周
        import datetime
        groups = {}
        for d in ds:
            y, m, dd = map(int, d.split("-"))
            wk = datetime.date(y, m, dd).isocalendar()[:2]
            groups.setdefault(wk, []).append(d)
        out = [v[-1] for v in groups.values()]
    return [d for d in out if d >= start]


def crop_store(store, asof):
    out = {}
    for k, v in store.items():
        s = [x for x in v.get("snaps", []) if x.get("date", "") <= asof]
        if len(s) >= 90:
            out[k] = dict(v, snaps=s[-CROP:])
    return out


def buy_next_open(full, code, asof):
    """锚点次日开盘价（用原始未裁剪全史）。"""
    snaps = full.get(code, {}).get("snaps", [])
    for i, s in enumerate(snaps[:-1]):
        if s["date"] == asof:
            nxt = snaps[i + 1]
            o = float(nxt.get("open") or 0)
            return o, nxt["date"]
    return None, None


def fwd_close(full, code, buy_date, n):
    snaps = full.get(code, {}).get("snaps", [])
    idx = None
    for i, s in enumerate(snaps):
        if s["date"] == buy_date:
            idx = i
            break
    if idx is None or idx + n >= len(snaps):
        return None
    c = float(snaps[idx + n].get("close") or 0)
    return c if c > 0 else None


def stats_of(rets):
    if not rets:
        return {"n": 0}
    wins = [x for x in rets if x > 0]
    loss = [x for x in rets if x <= 0]
    pf = (sum(wins) / abs(sum(loss))) if loss and sum(loss) != 0 else None
    return {
        "n": len(rets),
        "win": round(len(wins) / len(rets), 4),
        "avg": round(statistics.mean(rets), 4),
        "med": round(statistics.median(rets), 4),
        "pf": round(pf, 3) if pf is not None else None,
    }


def equity(rows, key):
    """按锚点等权组合复利：每个锚点把资金均分给当轮 picks，锚点收益=均值。
    比逐笔复利贴近实盘（单轮同时持有多只，不是一笔一笔全仓滚）。"""
    by_anchor = {}
    for r in rows:
        v = r.get(key)
        if v is not None:
            by_anchor.setdefault(r["asof"], []).append(v)
    nav = 1.0
    curve = []
    for asof in sorted(by_anchor):
        rs = by_anchor[asof]
        nav *= (1 + statistics.mean(rs) / 100.0)
        curve.append(round(nav, 4))
    return curve, len(by_anchor)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--anchor", default="month", choices=["month", "week"])
    ap.add_argument("--start", default="2008-01-01")
    ap.add_argument("--out", default=OUT)
    a = ap.parse_args()
    t0 = time.time()

    raw = K.load_store()
    full = {}
    for k, v in raw.items():
        if isinstance(v, dict) and k[:2] in ("sh", "sz"):
            # sanitize(压极端脏根) + clean(剔复权口径脏段)，否则 ±6800% 假收益
            snaps = KC.clean_snaps(K.sanitize_snaps(v.get("snaps", [])))
            if snaps:
                full[k] = dict(v, snaps=snaps)
    print("数据加载 %.1fs, %d 只" % (time.time() - t0, len(full)))
    ans = anchors(full, a.start, a.anchor)
    print("锚点 %d 个: %s ~ %s" % (len(ans), ans[0] if ans else "-", ans[-1] if ans else "-"))

    all_rows = []
    for ai, asof in enumerate(ans):
        t = time.time()
        cr = crop_store(full, asof)
        try:
            picks = _wbo_short.scan_short(cr, asof=asof, max_items=5, main_board=True)
        except Exception as e:
            print("  %s ERR %s" % (asof, str(e)[:80]))
            continue
        for p in picks:
            code = p["code"]
            op, bd = buy_next_open(full, code, asof)
            if not op or op <= 0:
                continue
            rec = {"asof": asof, "code": code, "name": p.get("name", ""),
                   "score": p.get("score"), "buy_date": bd, "buy": round(op, 3)}
            for n in FWDS:
                c = fwd_close(full, code, bd, n)
                rec["fwd%d" % n] = round((c / op - 1.0) * 100 - 2 * COST, 4) if c else None
            all_rows.append(rec)
        if (ai + 1) % 25 == 0 or ai == len(ans) - 1:
            print("  [%d/%d] %s  picks=%d  %.1fs" % (ai + 1, len(ans), asof, len(picks), time.time() - t))

    with io.open(OUTL, "w", encoding="utf-8") as f:
        for r in all_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    summary = {}
    for n in FWDS:
        key = "fwd%d" % n
        rets = [r[key] for r in all_rows if r.get(key) is not None]
        s = stats_of(rets)
        nav, n_anchor = equity(all_rows, key)
        s["nav"] = nav
        s["nav_anchors"] = n_anchor
        summary[key] = s

    by_year = {}
    for r in all_rows:
        y = r["asof"][:4]
        by_year.setdefault(y, []).append(r)
    year_stats = {}
    for y, rs in sorted(by_year.items()):
        rets = [r["fwd20"] for r in rs if r.get("fwd20") is not None]
        s = stats_of(rets)
        s["n_orders"] = len(rs)
        s["n_anchors"] = len(set(r["asof"] for r in rs))
        year_stats[y] = s

    result = {
        "name": "WBO 短线主战场链 2008 起完整回测",
        "cmd": "python smalltools/wbo/wbo_short_bt2008.py --anchor %s --start %s" % (a.anchor, a.start),
        "meta": {
            "anchor": a.anchor, "start": a.start, "n_anchors": len(ans),
            "n_orders": len(all_rows), "cost_side_pct": COST,
            "buy": "锚点次日开盘", "sell": "持有N日收盘",
            "source": "生产链 _wbo_short.scan_short (AutoQuant/usecase_screen.py:304-308)",
            "sanitize": "kline_store.sanitize_snaps MAX_DAY_CHG=0.21",
            "elapsed_s": round(time.time() - t0, 1),
        },
        "summary": summary,
        "by_year": year_stats,
        "rows": all_rows,
    }
    with io.open(a.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False)
    print("\n=== 汇总 ===")
    for n in FWDS:
        s = summary["fwd%d" % n]
        print("  fwd%-2d n=%4d 胜率%.1f%% 均%+.2f%% 中位%+.2f%% PF=%s 组合净值%.2f (%d轮)" % (
            n, s["n"], s.get("win", 0) * 100, s.get("avg", 0), s.get("med", 0),
            s.get("pf"), s["nav"][-1] if s["nav"] else 1, s.get("nav_anchors", 0)))
    print("→", a.out, OUTL)


if __name__ == "__main__":
    main()
