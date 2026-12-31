# -*- coding: utf-8 -*-
"""做T 1m 方向分流回测（2026-12-31，588170 × 249日1m）。

对照口径：
  · OLD（现网缺陷）：px < 当日VWAP×(1-0.2%) 或低于静态触发价 且 3根1m斜率 ≥ -0.30%
    → 一律发 ETF_FWD 低吸（不区分快速上冲）；
  · NEW（t_timing_split.judge）：快速上冲(3m斜率≥+0.25% 且 VWAP上方≥+0.15%) → ETF_REV 高抛；
    持续下行 → HOLD；VWAP下方承接 → ETF_FWD 低吸。

评价（纯因果，全部只用触发时点及之前的 1m bar，前瞻仅用于事后评估）：
  · ETF_FWD：买入 px，未来 30min 最高价相对买价的收益（≥+0.4% / ≥+0.6% 胜率）、
    未来 30min 最低回撤（止损风险）；
  · ETF_REV：卖出 px，未来 30min 最低价相对卖价的回落（≥-0.4% 接回胜率），
    以及卖飞风险（未来 30min 最高价 - px）。

结果落 data/stats_archive/timing_split_bt.json。
"""
from __future__ import annotations

import glob
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, "smalltools")
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from t import t_timing_split as TS  # noqa: E402

CODE = sys.argv[1] if len(sys.argv) > 1 else "588170"
KEY = CODE + ".SH"
HIST = os.path.join(ROOT, "data", "minute_history")
OUT = os.path.join(ROOT, "data", "stats_archive", "timing_split_bt.json")
HORIZON = 30


def _stats(vals):
    if not vals:
        return {"n": 0}
    vals = sorted(vals)
    return {"n": len(vals), "mean": round(sum(vals) / len(vals), 3),
            "median": round(vals[len(vals) // 2], 3),
            "win40": round(100.0 * sum(1 for v in vals if v >= 0.4) / len(vals), 1),
            "win60": round(100.0 * sum(1 for v in vals if v >= 0.6) / len(vals), 1)}


def run():
    files = sorted(glob.glob(os.path.join(HIST, "20??????.json")))
    recs = []
    for fp in files:
        try:
            d = json.load(open(fp, encoding="utf-8"))
            bars = (d.get("bars") or {}).get(KEY) or []
        except Exception:  # noqa: BLE001
            continue
        if len(bars) < HORIZON + 15:
            continue
        day = os.path.basename(fp)[:8]
        day_open = float(bars[0].get("o") or bars[0].get("c") or 0)
        for i in range(12, len(bars) - HORIZON):
            t = str(bars[i].get("t") or "")[-6:]
            if not ("093500" <= t <= "143000"):
                continue
            px = float(bars[i].get("c") or 0)
            if px <= 0:
                continue
            win = bars[:i + 1]
            f = TS.features(CODE, bars=win, price=px)
            if not f:
                continue
            vw = f["vwap"]
            jd = TS.judge(CODE, bars=win, price=px)
            # OLD1：VWAP 下方 0.2% 且 3m 斜率不持续下行
            old_fwd = (f["vwap_dev_pct"] <= -0.2 and f["slope_3m_pct"] >= -0.30)
            # OLD2（真实线上口径模拟）：静态触发价 = 当日开盘下浮 0.3% 且 3m 斜率不持续下行
            old_static = (day_open > 0 and px < day_open * 0.997 and f["slope_3m_pct"] >= -0.30)
            if not (old_fwd or old_static or jd["action"] == "ETF_REV"):
                continue
            fut = bars[i + 1:i + 1 + HORIZON]
            hi = max(float(b.get("h") or b.get("c") or 0) for b in fut)
            lo = min(float(b.get("l") or b.get("c") or 1e9) for b in fut)
            end = float(fut[-1].get("c") or px)
            # 对称 T 闭环（目标 +0.4% / 止损 −0.4%，逐根 1m 顺序判定，30min 到期按收盘平）：
            # 低吸=先买后卖；高抛=先卖后买回；两者共用同一因果路径
            tp, sl = 0.004, -0.004
            net = (end / px - 1) * 100
            for b in fut:
                h, l = float(b.get("h") or b.get("c") or px), float(b.get("l") or b.get("c") or px)
                if l <= px * (1 + sl):
                    net = sl * 100
                    break
                if h >= px * (1 + tp):
                    net = tp * 100
                    break
            recs.append({"date": day, "t": t, "px": px,
                         "old": "ETF_FWD" if (old_fwd or old_static) else "-",
                         "old_static": old_static,
                         "new": jd["action"], "slope": f["slope_3m_pct"],
                         "dev": f["vwap_dev_pct"], "vr": f["vr"],
                         "up_down_vr": (jd.get("volume_confirm") or {}).get("up_down_vr"),
                         "fwd_max": round((hi / px - 1) * 100, 3),
                         "fwd_min": round((lo / px - 1) * 100, 3),
                         "fwd_end": round((end / px - 1) * 100, 3),
                         "sell_pullback": round((1 - lo / px) * 100, 3),
                         "sell_risk": round((hi / px - 1) * 100, 3),
                         "buy_net": round(net, 3), "sell_net": round(-net, 3)})
    groups = {}
    selectors = {
        "OLD_ETF_FWD": lambda r: r["old"] == "ETF_FWD",
        "NEW_ETF_FWD": lambda r: r["new"] == "ETF_FWD",
        "NEW_ETF_REV": lambda r: r["new"] == "ETF_REV",
        "NEW_REV_RALLY": lambda r: r["new"] == "ETF_REV" and r["slope"] >= 0.25 and r["dev"] >= 0.15,
        "NEW_REV_NOVOL": lambda r: r["new"] == "ETF_REV" and not (r["slope"] >= 0.25 and r["dev"] >= 0.15),
        "OLD_STATIC_FWD": lambda r: r["old_static"],
        "OLD_STATIC_FALSE_LOWBUY": lambda r: r["old_static"] and r["new"] == "ETF_REV",
        "NEW_RALLY_SUPPRESSED_FWD": lambda r: r["old"] == "ETF_FWD" and r["new"] != "ETF_FWD",
    }
    for act, fn in selectors.items():
        sub = [r for r in recs if fn(r)]
        fwd = _stats([r["fwd_max"] for r in sub])
        pull = _stats([r["sell_pullback"] for r in sub])
        dd = [r["fwd_min"] for r in sub]
        bn = [r["buy_net"] for r in sub]
        sn = [r["sell_net"] for r in sub]
        def _pn(xs):
            if not xs:
                return {"mean": 0, "win": 0, "pf": 0}
            g = sum(x for x in xs if x > 0)
            l = -sum(x for x in xs if x < 0)
            return {"mean": round(sum(xs) / len(xs), 3),
                    "win": round(100.0 * sum(1 for x in xs if x > 0) / len(xs), 1),
                    "pf": round(g / l, 2) if l > 0 else 0}
        groups[act] = {"n": len(sub), "fwd30_max": fwd,
                       "sell30_pullback": pull,
                       "fwd30_min_mean": round(sum(dd) / len(dd), 3) if dd else 0.0,
                       "fwd30_end_mean": round(sum(r["fwd_end"] for r in sub) / len(sub), 3) if sub else 0.0,
                       "buy_t_pnl": _pn(bn), "sell_t_pnl": _pn(sn)}
    # 1010/1040 场景专项核对
    day = "20261231"
    spots = [r for r in recs if r["date"] == day and r["t"] in ("101000", "104000")]
    out = {"code": CODE, "files": len(files), "trigger_n": len(recs),
           "horizon_min": HORIZON, "groups": groups, "spots": spots}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("样本(OLD触发) %d 次 / %d 日" % (len(recs), len(files)))
    for k, v in groups.items():
        print("  %-13s n=%3d | 买入30m最高 %+.3f%% ≥0.4%%:%s%% ≥0.6%%:%s%% | 卖出30m回落 %+.3f%% ≥0.4%%:%s%%"
              % (k, v["n"], v["fwd30_max"].get("mean", 0), v["fwd30_max"].get("win40", 0),
                 v["fwd30_max"].get("win60", 0), v["sell30_pullback"].get("mean", 0),
                 v["sell30_pullback"].get("win40", 0)))
    for k, v in groups.items():
        b, s = v["buy_t_pnl"], v["sell_t_pnl"]
        print("     ↳ %-13s 低吸T 均%+.3f%% 胜%s%% PF%s ｜ 高抛T 均%+.3f%% 胜%s%% PF%s"
              % (k, b["mean"], b["win"], b["pf"], s["mean"], s["win"], s["pf"]))
    for s in spots:
        print("  场景 %s %s px=%.3f old=%s new=%s slope=%+.3f dev=%+.3f"
              % (s["date"], s["t"], s["px"], s["old"], s["new"], s["slope"], s["dev"]))
    return out


if __name__ == "__main__":
    run()
