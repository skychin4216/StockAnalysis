# -*- coding: utf-8 -*-
"""短线「优先龙头/行业/概念」加分 A/B 回测（2026-11-11）。

同一份 cache（切成 date<=asof，无未来函数），分别跑短线三态链：
  · LEADER_CONCEPT_BONUS=on   （默认，命中风口标签候选 +bonus 后重排）
  · LEADER_CONCEPT_BONUS=off  （关闭，纯上游质量分）

取各锚点三态并集 top-k，算前向 5/10/20 交易日收益与胜率，做配对对比。
验证「短线优先龙头/行业/概念 → 是否优于全量备选池」这一设计前提。

用法：
  python smalltools/leader/_leader_priority_bt.py --recent 12
  python smalltools/leader/_leader_priority_bt.py --recent 24 --k 3,5 --fwd 5,10,20
  python smalltools/leader/_leader_priority_bt.py --recent 12 --bonus 12   # 调 bonus 再比
输出：控制台对照表 + data/_stats/leader_priority_bt.json
"""
import argparse
import json
import os
import sys
import time
from calendar import monthrange
from datetime import date

# 2026-12-02：搬到 leader/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
ROOT = _ROOT
USECASES = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
for _p in (HERE, USECASES):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# 回测离线口径：关掉 LLM agent 打分（历史锚点无缓存会长时间阻塞）。
for _k in ("AGENT_ORDER_SCORE", "SCORE_LAYER"):
    os.environ.setdefault(_k, "off")
os.environ.setdefault("AGENT_ORDER_MODE", "fused")

from _full_cycle_backtest import load_cache  # noqa: E402
from usecase_pipeline import UseCaseRunner  # noqa: E402

_STATES = ("bullish", "oscillation", "bearish")


def build_asof_cache(cache, asof):
    out = {}
    for code, ent in cache.items():
        snaps = ent.get("snaps") or []
        sub = [s for s in snaps if s["date"] <= asof]
        if len(sub) >= 20:
            out[code] = {"name": ent.get("name") or code, "snaps": sub}
    return out


def cache_key(cache, code):
    c = str(code or "").strip()
    if not c:
        return None
    if c in cache:
        return c
    bare = c[-6:]
    for pref in ("sh", "sz", "bj"):
        k = pref + bare
        if k in cache:
            return k
    return bare if bare in cache else None


def fwd_ret(cache, code, asof, n):
    snaps = (cache.get(code) or {}).get("snaps") or []
    idx = None
    for i, s in enumerate(snaps):
        if s["date"] >= asof:
            idx = i
            break
    if idx is None or idx + n >= len(snaps):
        return None
    c0 = snaps[idx].get("close")
    c1 = snaps[idx + n].get("close")
    if not c0 or not c1:
        return None
    return (c1 / c0 - 1.0) * 100.0


def st_usecase(state):
    return {
        "id": "st_%s" % state,
        "name": "st %s" % state,
        "steps": [
            ("usecases/stock_picking_common_pipeline.xml", "", "公共L0/L1"),
            ("usecases/short_term_%s_pipeline.xml" % state, "", "短线%s" % state),
        ],
        "config": {
            "orderType": "ShortTermQuant",
            "maxHoldings": "5", "maxStocksPerStrategy": "15",
            "holdingPeriod": "short",
        },
    }


def run_state(cache, asof, state, on):
    os.environ["LEADER_CONCEPT_BONUS"] = "on" if on else "off"
    try:
        runner = UseCaseRunner("st_%s_%s" % (state, asof),
                               cache=cache, asof=asof, period="short")
        res = runner.run(usecase=st_usecase(state))
    except Exception as e:  # noqa: BLE001
        return None
    out = {}
    for o in res.get("orders") or []:
        sid = o.get("secid") or o.get("code")
        if not sid:
            continue
        k = cache_key(cache, sid)
        if k:
            out[k] = max(out.get(k, 0.0), float(o.get("score") or 0.0))
    return out


def run_anchor(cache, asof, on):
    merged = {}
    for st in _STATES:
        r = run_state(cache, asof, st, on)
        if r:
            for k, v in r.items():
                merged[k] = max(merged.get(k, 0.0), v)
    ranked = sorted(merged.items(), key=lambda x: -x[1])
    return ranked


def summarize(picks, cache, asof, ks, fwds):
    out = {}
    for k in ks:
        top = picks[:k]
        out[k] = {}
        for n in fwds:
            vals = [v for v in (fwd_ret(cache, c, asof, n) for c, _ in top) if v is not None]
            if vals:
                out[k][n] = (sum(vals) / len(vals),
                             sum(1 for v in vals if v > 0) * 100.0 / len(vals),
                             len(vals))
            else:
                out[k][n] = (None, None, 0)
    return out


def month_end_anchors(y1, y2):
    out = []
    for y in range(y1, y2 + 1):
        for m in range(1, 13):
            d = monthrange(y, m)[1]
            out.append("%04d-%02d-%02d" % (y, m, d))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recent", type=int, default=12, help="最近 N 个月末锚点")
    ap.add_argument("--y1", type=int, default=2020)
    ap.add_argument("--y2", type=int, default=2026)
    ap.add_argument("--k", type=str, default="3,5")
    ap.add_argument("--fwd", type=str, default="5,10,20")
    ap.add_argument("--bonus", type=str, default=None,
                    help="覆盖 XML 里的 bonus（仅展示用，回测走 XML 默认值）")
    args = ap.parse_args()
    ks = [int(x) for x in args.k.split(",")]
    fwds = [int(x) for x in args.fwd.split(",")]

    print("⏳ 加载 kline_store ...")
    t0 = time.time()
    full = load_cache()
    print("  cache=%d 只, 用时 %.1fs" % (len(full), time.time() - t0))

    anchors = month_end_anchors(args.y1, args.y2)
    # 只保留 cache 里确有数据的锚点
    valid = []
    for a in anchors:
        c = build_asof_cache(full, a)
        if len(c) >= 200:
            valid.append(a)
    # 锚点距数据末需 ≥25 个交易日，否则 fwd=10/20 无未来窗口（取不到收益）
    last_date = max(s["date"] for e in full.values() for s in e.get("snaps", []))
    last_ord = date(*(int(x) for x in last_date.split("-"))).toordinal()
    valid = [a for a in valid
             if date(*(int(x) for x in a.split("-"))).toordinal() <= last_ord - 25]
    valid = valid[-args.recent:]
    print("🎯 锚点 %d 个: %s .. %s（数据末 %s）" % (len(valid), valid[0], valid[-1], last_date))

    rec_on, rec_off = [], []
    for i, a in enumerate(valid, 1):
        cache = build_asof_cache(full, a)
        on = run_anchor(cache, a, True)
        off = run_anchor(cache, a, False)
        rec_on.append((a, on))
        rec_off.append((a, off))
        non = sum(1 for _ in on)
        noff = sum(1 for _ in off)
        print("  [%d/%d] %s  on选%d off选%d" % (i, len(valid), a, non, noff), flush=True)

    # ⚠ 前向收益必须读「全量」cache（切片 cache 已裁掉 asof 之后数据，会算不出未来收益）
    summ_on = [summarize(p, full, a, ks, fwds) for a, p in rec_on]
    summ_off = [summarize(p, full, a, ks, fwds) for a, p in rec_off]

    print("\n=== 短线「龙头/行业/概念加分」A/B 对比（前向收益 %）===")
    print("%-4s %-4s | %-22s | %-22s | 差值" % ("k", "fwd", "onus=on(均/胜/数)", "onus=off(均/胜/数)"))
    diffs = []
    for k in ks:
        for n in fwds:
            von = [s[k][n][0] for s in summ_on if s[k][n][0] is not None]
            voff = [s[k][n][0] for s in summ_off if s[k][n][0] is not None]
            mon = sum(von) / len(von) if von else 0.0
            moff = sum(voff) / len(voff) if voff else 0.0
            won = sum(s[k][n][1] for s in summ_on if s[k][n][1] is not None) / max(1, len([1 for s in summ_on if s[k][n][1] is not None]))
            woff = sum(s[k][n][1] for s in summ_off if s[k][n][1] is not None) / max(1, len([1 for s in summ_off if s[k][n][1] is not None]))
            d = mon - moff
            diffs.append((k, n, mon, moff, d, won, woff))
            print("%-4d %-4d | %6.2f%%/%.0f%%/%-3d | %6.2f%%/%.0f%%/%-3d | %+.2f%%"
                  % (k, n, mon, won, len(von), moff, woff, len(voff), d))

    out = {
        "recent": args.recent, "anchors": valid,
        "k": ks, "fwd": fwds,
        "summary_on": summ_on, "summary_off": summ_off,
        "diff": [{"k": k, "fwd": n, "on_mean": mon, "off_mean": moff,
                  "diff": d, "on_win": won, "off_win": woff} for k, n, mon, moff, d, won, woff in diffs],
    }
    od = os.path.join(ROOT, "data", "_stats")
    os.makedirs(od, exist_ok=True)
    op = os.path.join(od, "leader_priority_bt.json")
    json.dump(out, open(op, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("\n✅ 落盘 %s" % op)


if __name__ == "__main__":
    main()
