# -*- coding: utf-8 -*-
"""四页台账 → 分桶权重校准（2026-10-31）。

用户口径：**先攒 2~4 周台账，再做分桶权重校准**。所以本工具默认是「攒够才出手」：
`--min-days 14`（2 周）以下只打印进度，不产出权重文件；`--min-days 28` 可放到 4 周。

## 四个台账（四页各自的落盘）
| 台账 | 文件 | 用途 |
|---|---|---|
| PC 选股 | `data/selection_records/**/_pick_ledger.jsonl` | period / secid / asof |
| APK 选股 | `data/apk_picks/orders.jsonl` | trade_date / stock_code / score_at_buy / order_type |
| 做T | `data/t_ledger/trades.jsonl` | code / side / price / date（算做T价差） |
| 实盘胜率 | `data/_quant_winrate.jsonl` | 已实现盈亏 |

## 分桶维度（每个桶算 n / 前向5日 / 前向10日 / 胜率）
`周期 × 大盘三态(跌透/中线/强势) × 评分段 × 振幅体制`
→ 输出每个桶相对全样本的**建议权重**（= 桶均值/全样本均值，clip 到 [0.5, 1.8]，不足 10 样本的桶不出权重）。
前向收益一律用 `kline_store` 现算（买入=入选日收盘，卖出=第 N 个交易日收盘），无未来函数。

用法：
```
python smalltools/_ledger_bucket_calib.py                 # 看攒了多少天（不产出权重）
python smalltools/_ledger_bucket_calib.py --emit          # 达标后产出 data/_bucket_weights.json
python smalltools/_ledger_bucket_calib.py --min-days 28   # 放到 4 周才出手
```
结果：`data/_stats/ledger_bucket_calib.json`（含进度、桶表、权重）。
"""
import argparse
import datetime
import glob
import io
import json
import os
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

OUT_STATS = os.path.join(ROOT, "data", "_stats", "ledger_bucket_calib.json")
OUT_WEIGHTS = os.path.join(ROOT, "data", "_bucket_weights.json")


def _rows(path):
    out = []
    try:
        for ln in io.open(path, encoding="utf-8", errors="replace"):
            ln = ln.strip()
            if not ln:
                continue
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
    except OSError:
        pass
    return out


def _snaps(store, code):
    c = str(code or "").strip().lower()
    for k in (c, c[-6:], "sh" + c[-6:], "sz" + c[-6:], "bj" + c[-6:]):
        if k in store:
            return (store[k] or {}).get("snaps") or []
    return []


def fwd(store, code, date, n):
    snaps = _snaps(store, code)
    if not snaps:
        return None
    dates = [s.get("date") for s in snaps]
    if date not in dates:
        return None
    i = dates.index(date)
    if i + n >= len(snaps):
        return None
    c0 = snaps[i].get("close")
    c1 = snaps[i + n].get("close")
    if not c0 or not c1 or float(c0) <= 0:
        return None
    return (float(c1) / float(c0) - 1) * 100


def amp20(store, code, date):
    snaps = _snaps(store, code)
    if not snaps:
        return None
    dates = [s.get("date") for s in snaps]
    if date not in dates:
        return None
    i = dates.index(date)
    win = snaps[max(0, i - 19): i + 1]
    amps = []
    for s in win:
        hi, lo, pc = s.get("high"), s.get("low"), s.get("close")
        if hi and lo and pc and float(pc) > 0:
            amps.append((float(hi) - float(lo)) / float(pc) * 100)
    return sum(amps) / len(amps) if amps else None


def score_bucket(s):
    if s is None:
        return "无分"
    if s >= 90:
        return "≥90"
    if s >= 80:
        return "80-90"
    return "<80"


def amp_bucket(a):
    if a is None:
        return "未知"
    if a >= 4.5:
        return "高振幅≥4.5"
    if a >= 2.5:
        return "中振幅2.5-4.5"
    return "低振幅<2.5"


def collect():
    """汇总四台账 → 统一记录 [dict(date, code, period, score, src)]。"""
    recs = []
    # ① PC 选股台账
    for f in glob.glob(os.path.join(ROOT, "data", "selection_records", "**",
                                    "_pick_ledger.jsonl"), recursive=True):
        for d in _rows(f):
            asof = str(d.get("asof") or "")[:10]
            for p in (d.get("picks") or []):
                if not isinstance(p, dict):
                    continue
                recs.append({"date": asof, "code": p.get("secid"),
                             "period": p.get("period") or "—",
                             "score": p.get("ratio"), "src": "pc"})
    # ② APK 选股台账
    for d in _rows(os.path.join(ROOT, "data", "apk_picks", "orders.jsonl")):
        recs.append({"date": str(d.get("trade_date") or "")[:10],
                     "code": d.get("stock_code"),
                     "period": (d.get("order_type") or "").replace("Quant", "") or "—",
                     "score": d.get("score_at_buy"), "src": "apk"})
    # ③④ 做T / 实盘胜率（仅计入覆盖度，不参与分桶方向）
    extra = len(_rows(os.path.join(ROOT, "data", "t_ledger", "trades.jsonl"))) + \
        len(_rows(os.path.join(ROOT, "data", "_quant_winrate.jsonl")))
    return recs, extra


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-days", type=int, default=14, help="至少攒够多少天（默认 14=2 周）")
    ap.add_argument("--min-n", type=int, default=10, help="桶内最少样本才出权重")
    ap.add_argument("--emit", action="store_true", help="达标后写 data/_bucket_weights.json")
    args = ap.parse_args()

    import _kline_store as KS
    import _market_env as ME
    store = KS.load_store()
    recs, extra = collect()
    recs = [r for r in recs if r.get("date") and r.get("code")]
    if not recs:
        print("台账为空：四个页面还没产生记录")
        return

    dates = sorted({r["date"] for r in recs})
    span = (datetime.date.fromisoformat(dates[-1])
            - datetime.date.fromisoformat(dates[0])).days + 1
    print("台账覆盖 %s ~ %s（%d 天）｜有效记录 %d 条｜做T/实盘记录 %d 条"
          % (dates[0], dates[-1], span, len(recs), extra))
    if span < args.min_days:
        need = args.min_days - span
        print("⏳ 还需攒 %d 天（当前 %d / 目标 %d 天）→ 本次不产出权重（用户口径：先攒 2~4 周）"
              % (need, span, args.min_days))
        os.makedirs(os.path.dirname(OUT_STATS), exist_ok=True)
        io.open(OUT_STATS, "w", encoding="utf-8").write(json.dumps(
            {"ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
             "span_days": span, "min_days": args.min_days, "records": len(recs),
             "status": "collecting", "need_days": need}, ensure_ascii=False, indent=1))
        return

    # 大盘三态（按日期缓存）
    state_cache = {}
    bench = (store.get("sh000001") or store.get("sh000300") or {}).get("snaps") or []
    bdates = [s.get("date") for s in bench]

    def label_on(d):
        if d in state_cache:
            return state_cache[d]
        i = None
        for j in range(len(bdates) - 1, -1, -1):
            if bdates[j] <= d:
                i = j
                break
        lab = "中线"
        if i is not None and i >= 25:
            lab = ME.state3(bench[max(0, i - 69): i + 1]).get("label") or "中线"
        state_cache[d] = lab
        return lab

    buckets = defaultdict(lambda: {"f5": [], "f10": [], "n": 0})
    allf5 = []
    for r in recs:
        code, d = r["code"], r["date"]
        f5, f10 = fwd(store, code, d, 5), fwd(store, code, d, 10)
        if f5 is None:
            continue
        key = (r["period"], label_on(d), score_bucket(r["score"]),
               amp_bucket(amp20(store, code, d)))
        b = buckets[key]
        b["n"] += 1
        b["f5"].append(f5)
        allf5.append(f5)
        if f10 is not None:
            b["f10"].append(f10)

    base = sum(allf5) / len(allf5) if allf5 else 0.0
    rows, weights = [], {}
    for key, b in sorted(buckets.items(), key=lambda kv: -kv[1]["n"]):
        m5 = sum(b["f5"]) / len(b["f5"]) if b["f5"] else None
        m10 = sum(b["f10"]) / len(b["f10"]) if b["f10"] else None
        win = (sum(1 for x in b["f5"] if x > 0) / len(b["f5"]) * 100) if b["f5"] else None
        w = None
        if b["n"] >= args.min_n and base not in (0, None) and m5 is not None:
            w = round(max(0.5, min(1.8, 1.0 + (m5 - base) / abs(base + 1e-9) * 0.5)), 3)
            weights["|".join(key)] = w
        rows.append({"bucket": list(key), "n": b["n"],
                     "fwd5": round(m5, 3) if m5 is not None else None,
                     "fwd10": round(m10, 3) if m10 is not None else None,
                     "win5": round(win, 1) if win is not None else None,
                     "weight": w})

    print("\n%-8s %-6s %-6s %-14s %5s %8s %8s %6s %6s"
          % ("周期", "三态", "评分", "振幅", "n", "5日", "10日", "胜率", "权重"))
    for r in rows[:40]:
        b = r["bucket"]
        print("%-8s %-6s %-6s %-14s %5d %8s %8s %6s %6s" % (
            b[0], b[1], b[2], b[3], r["n"],
            ("%+.2f%%" % r["fwd5"]) if r["fwd5"] is not None else "—",
            ("%+.2f%%" % r["fwd10"]) if r["fwd10"] is not None else "—",
            ("%.0f%%" % r["win5"]) if r["win5"] is not None else "—",
            ("%.2f" % r["weight"]) if r["weight"] else "—"))

    payload = {"ts": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
               "span_days": span, "records": len(recs), "scored": len(allf5),
               "baseline_fwd5": round(base, 3), "status": "ready" if weights else "thin",
               "buckets": rows, "weights": weights}
    os.makedirs(os.path.dirname(OUT_STATS), exist_ok=True)
    io.open(OUT_STATS, "w", encoding="utf-8").write(
        json.dumps(payload, ensure_ascii=False, indent=1))
    print("\n全样本 5日均值 %+.2f%%｜桶数 %d｜出权重 %d 个 → %s"
          % (base, len(rows), len(weights), OUT_STATS))
    if not weights:
        print("⏳ 暂无桶达到 --min-n=%d 样本 → 仍属「攒台账」阶段，不出权重（当前最大桶 n=%d）"
              % (args.min_n, max((r["n"] for r in rows), default=0)))
    if args.emit and weights:
        io.open(OUT_WEIGHTS, "w", encoding="utf-8").write(json.dumps(
            {"ts": payload["ts"], "baseline_fwd5": payload["baseline_fwd5"],
             "weights": weights}, ensure_ascii=False, indent=1))
        print("已写 %s（供选股打分按桶乘权重）" % OUT_WEIGHTS)


if __name__ == "__main__":
    main()
