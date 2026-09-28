# -*- coding: utf-8 -*-
"""## 涨停 / 跌停家数统计与「变盘阈值」回测（2026-09-28 新增）

### 起因（用户 2026-09-28）
「能不能统计一下每天的跌停数目/涨停数目，如果在多少就有可能会产生变盘？
比如大盘大跌或者大涨。」

### 口径（务必先看）
- **池 = `data/kline_store.json`（688 只，2008 起）**，不是全市场 5000+ 只。
  所以统计出的**绝对家数偏小**，但看的是**占比（密度）**，跨年可比。
- 涨跌停判定按板块限价：主板(`sh60`/`sz00`) ±10%；创业板(`sz30`)/科创板(`sh688`) ±20%。
  用 0.98 折让（涨停 = 涨幅 ≥ 限价×0.98；跌停 = 跌幅 ≤ −限价×0.98），兼容四舍五入。
- **「大盘」= 池内等权平均日涨跌**（与涨跌停同源、自洽），未来 N 日按复利累计。
  不用上证指数是因为指数缓存只有 ~600 根（约 2.4 年），样本不够。

### 统计
按 **涨停占比 / 跌停占比** 分档，看未来 1/3/5/10 日「大盘」的均值与中位数：
- 跌停占比极高（恐慌）→ 未来是否更容易反弹（跌无可跌）；
- 涨停占比极高（亢奋）→ 未来是否更容易回落（过热）。

### 用法
    python _limit_stats.py --build      # 统计每日涨跌停家数 → data/_limit_stats.json
    python _limit_stats.py --sweep      # 分档回测（变盘阈值）
"""
import argparse
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

OUT_JSON = os.path.join(ROOT, "data", "_limit_stats.json")

# 分档（占比 %）
BINS = [(0.0, 1.0), (1.0, 2.0), (2.0, 4.0), (4.0, 7.0), (7.0, 100.0)]
FWD_NS = (1, 3, 5, 10)


def limit_of(code):
    """板块涨跌停限价（0.10 / 0.20）。"""
    c = str(code or "").lower()
    if c.startswith("sz30") or "688" in c[:6]:
        return 0.20
    return 0.10


def build_daily(log=print):
    """→ {date: {"up": n, "dn": n, "n": tot, "avg": 等权平均涨跌%}}，按日升序。"""
    import _kline_store as ks
    store = ks.load_store()
    daily = {}
    for code, v in (store or {}).items():
        snaps = (v or {}).get("snaps") or []
        lim = limit_of(code)
        hi_th, lo_th = lim * 98.0, -lim * 98.0   # 0.20*98=19.6（%）→ 对应 ±19.6%
        for s in snaps:
            d = s.get("date")
            if not d:
                continue
            chg = s.get("changePct")
            if chg is None:
                continue
            try:
                chg = float(chg)
            except (TypeError, ValueError):
                continue
            rec = daily.setdefault(d, {"up": 0, "dn": 0, "n": 0, "sum": 0.0})
            rec["n"] += 1
            rec["sum"] += chg
            if chg >= hi_th:
                rec["up"] += 1
            elif chg <= lo_th:
                rec["dn"] += 1
    out = {}
    for d in sorted(daily):
        r = daily[d]
        out[d] = {"up": r["up"], "dn": r["dn"], "n": r["n"],
                  "avg": round(r["sum"] / r["n"], 4) if r["n"] else 0.0}
    doc = {"updated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "n_days": len(out), "days": out}
    try:
        os.makedirs(os.path.dirname(OUT_JSON), exist_ok=True)
        tmp = OUT_JSON + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False)
        os.replace(tmp, OUT_JSON)
        log("✅ %d 个交易日已落盘 %s" % (len(out), os.path.relpath(OUT_JSON, ROOT)))
    except OSError as e:
        log("落盘失败: %s" % e)
    return out


def load_daily(log=print):
    try:
        with open(OUT_JSON, encoding="utf-8") as f:
            return (json.load(f) or {}).get("days") or {}
    except (OSError, ValueError):
        log("无缓存，先跑 --build")
        return {}


def sweep(log=print):
    """按 涨停占比 / 跌停占比 分档 → 未来 N 日大盘（池内等权）表现。"""
    daily = load_daily(log)
    if not daily:
        return {}
    dates = sorted(daily)
    idx = {d: i for i, d in enumerate(dates)}
    rows = []
    for i, d in enumerate(dates):
        rec = daily[d]
        n = rec["n"] or 1
        rec2 = {"up_pct": rec["up"] * 100.0 / n, "dn_pct": rec["dn"] * 100.0 / n,
                "up": rec["up"], "dn": rec["dn"], "n": n, "d": d}
        for k in FWD_NS:
            j = i + k
            if j >= len(dates):
                continue
            # 未来 k 日累计（复利）
            cum = 1.0
            ok = True
            for t in range(i + 1, i + k + 1):
                if t >= len(dates):
                    ok = False
                    break
                cum *= (1.0 + (daily[dates[t]]["avg"] or 0.0) / 100.0)
            if ok:
                rec2["fwd%d" % k] = (cum - 1.0) * 100
        rows.append(rec2)

    def _agg(vals):
        if not vals:
            return None
        s = sorted(vals)
        m = len(s) // 2
        med = s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2
        return {"mean": round(sum(vals) / len(vals), 3), "median": round(med, 3),
                "n": len(vals),
                "up_ratio": round(sum(1 for v in vals if v > 0) * 100 / len(vals), 1)}

    res = {"limit_up": {}, "limit_dn": {}}
    for key, field in (("limit_up", "up_pct"), ("limit_dn", "dn_pct")):
        for lo, hi in BINS:
            sub = [r for r in rows if lo <= r[field] < hi]
            if not sub:
                continue
            item = {"label": "%.1f~%.1f%%" % (lo, hi), "n_days": len(sub),
                    "avg_up": round(sum(r["up"] for r in sub) / len(sub), 1),
                    "avg_dn": round(sum(r["dn"] for r in sub) / len(sub), 1)}
            for k in FWD_NS:
                a = _agg([r["fwd%d" % k] for r in sub if r.get("fwd%d" % k) is not None])
                if a:
                    item["fwd%d" % k] = a
            res[key]["%.1f_%.1f" % (lo, hi)] = item
    # 极端日 Top（跌停占比最高 / 涨停占比最高）
    res["top_dn_days"] = sorted(rows, key=lambda r: -r["dn_pct"])[:10]
    res["top_up_days"] = sorted(rows, key=lambda r: -r["up_pct"])[:10]
    res["_meta"] = {"n_days": len(rows), "pool_n": rows[-1]["n"] if rows else 0}
    return res


def main():
    ap = argparse.ArgumentParser(description="涨停/跌停家数统计与变盘阈值回测")
    ap.add_argument("--build", action="store_true", help="统计每日涨跌停家数并落盘")
    ap.add_argument("--sweep", action="store_true", help="分档回测变盘阈值")
    a = ap.parse_args()

    if a.build:
        build_daily()
        return 0
    if a.sweep:
        r = sweep()
        meta = r.pop("_meta", {})
        print("池内样本: %d 个交易日（池 %d 只）" % (meta.get("n_days", 0), meta.get("pool_n", 0)))
        for key, title in (("limit_dn", "【跌停占比分档】→ 未来大盘表现"),
                           ("limit_up", "【涨停占比分档】→ 未来大盘表现")):
            print("\n" + title)
            for k, it in (r.get(key) or {}).items():
                seg = "  %-12s 天数=%-5d 均跌停%.1f只 均涨停%.1f只" % (
                    it["label"], it["n_days"], it["avg_dn"], it["avg_up"])
                for n in FWD_NS:
                    f = it.get("fwd%d" % n)
                    if f:
                        seg += " | 未来%d日 中位%+.2f%%(涨%.0f%%)" % (
                            n, f["median"], f["up_ratio"])
                print(seg)
        print("\n跌停最密集 Top5:")
        for r2 in (r.get("top_dn_days") or [])[:5]:
            print("  %s 跌停%.1f%%(%d只) 涨停%.1f%%(%d只)"
                  % (r2["d"], r2["dn_pct"], r2["dn"], r2["up_pct"], r2["up"]))
        print("涨停最密集 Top5:")
        for r2 in (r.get("top_up_days") or [])[:5]:
            print("  %s 涨停%.1f%%(%d只) 跌停%.1f%%(%d只)"
                  % (r2["d"], r2["up_pct"], r2["up"], r2["dn_pct"], r2["dn"]))
        return 0
    ap.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
