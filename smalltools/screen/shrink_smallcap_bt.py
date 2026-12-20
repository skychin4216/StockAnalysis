# -*- coding: utf-8 -*-
"""缩量低市值超跌反包补票（shrink_smallcap）历史回测（2026-12-20）。

用户质疑：东方海洋(sz002086) 那种「连续涨太多」的票被 shrink_smallcap 当超跌反包选中，
是不是接飞刀？本脚本复刻 shrink_smallcap.scan() 的选股判据，在全池历史逐日回放，
统计入选后 D+1/D+3/D+5 前向收益、胜率、盈亏比，并按「20日涨幅」分桶验证
「已暴涨票是否更差」，为高位闸（MAX_RET20/MAX_POS60）提供证据。

口径（无未来函数，只用 asof 及之前数据）：
  - 每日：asof 当日涨停(chg >= limit_thr-0.3) 且 近10日出现过 <= -8% 大跌
  - 记录入选时 ret20（20日累计涨幅）、pos60（60日位置）、市值分
  - 前向：D+1/D+3/D+5 收盘相对入选日收盘涨跌%；区间内最高/最低（判断做T空间）
  - 分桶：ret20 <=0 / 0~15 / 15~30 / >30（>30 即被新高位闸剔除的「已暴涨」组）
  - 样本：kline_shards/*.pkl 全池，近 250 交易日

用法：
  python smalltools/screen/shrink_smallcap_bt.py
  python smalltools/screen/shrink_smallcap_bt.py --json
"""
import argparse
import bisect
import glob
import json
import os
import pickle
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)
sys.path.insert(0, HERE)

from shrink_smallcap import chg_at, _f, limit_thr  # noqa: E402

OUT = os.path.join(ROOT, "data", "stats_archive", "shrink_smallcap_bt.json")
CRASH_PCT = -8.0
CRASH_WINDOW = 10
NEUTRAL = 1.0
HOLD = 5


def _ret_bucket(ret20):
    if ret20 <= 0:
        return "ret20<=0"
    if ret20 <= 15:
        return "ret20 0~15"
    if ret20 <= 30:
        return "ret20 15~30"
    return "ret20>30(已暴涨/新闸剔除)"


def _agg(rets):
    if not rets:
        return {"n": 0, "win": None, "mean": None, "pl": None}
    up = [r for r in rets if r >= NEUTRAL]
    dn = [r for r in rets if r <= -NEUTRAL]
    denom = len(up) + len(dn)
    return {
        "n": len(rets),
        "win": round(len(up) / denom * 100, 1) if denom else None,
        "mean": round(statistics.mean(rets), 2),
        "med": round(statistics.median(rets), 2),
        "pl": (round(statistics.mean(up) / abs(statistics.mean(dn)), 2)
               if dn and statistics.mean(dn) != 0 else None),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--max-stocks", type=int, default=0)
    a = ap.parse_args()

    shards = sorted(glob.glob(os.path.join(ROOT, "data", "kline_shards", "*.pkl")))
    if a.max_stocks:
        shards = shards[:a.max_stocks]
    events = []
    for f in shards:
        code = os.path.basename(f).replace(".pkl", "")
        if code.startswith(("sh000", "sz399")):
            continue
        try:
            d = pickle.load(open(f, "rb"))
        except Exception:
            continue
        sn = d.get("snaps") or []
        if len(sn) < 80:
            continue
        ds = [str(s.get("date") or "")[:10] for s in sn]
        for i in range(CRASH_WINDOW, len(sn) - HOLD):
            c = chg_at(sn, i)
            if c is None or c < limit_thr(code) - 0.3:
                continue
            prior = [chg_at(sn, j) for j in range(i - CRASH_WINDOW, i)]
            if not any(x is not None and x <= CRASH_PCT for x in prior):
                continue
            ci = _f(sn[i].get("close"))
            if i < 20 or ci <= 0:
                continue
            base20 = _f(sn[i - 20].get("close"))
            if base20 <= 0:
                continue
            ret20 = (ci / base20 - 1) * 100
            win60 = sn[max(0, i - 59):i + 1]
            hi60 = max((_f(s.get("high")) or _f(s.get("close"))) for s in win60) or 0.0
            lo60 = min((_f(s.get("low")) or _f(s.get("close")))
                       for s in win60 if (_f(s.get("low")) or _f(s.get("close"))) > 0) or ci
            pos60 = (ci - lo60) / (hi60 - lo60) if hi60 > lo60 else 0.0
            fwd = {}
            for h in (1, 3, 5):
                cj = _f(sn[i + h].get("close"))
                if cj > 0:
                    fwd["D+%d" % h] = round((cj / ci - 1) * 100, 2)
            hi_fwd = max((_f(s.get("high")) or 0) for s in sn[i + 1:i + HOLD + 1])
            lo_fwd = min((_f(s.get("low")) or ci)
                         for s in sn[i + 1:i + HOLD + 1] if (_f(s.get("low")) or ci) > 0)
            events.append({
                "code": code, "date": ds[i], "entry": round(ci, 2),
                "ret20": round(ret20, 1), "pos60": round(pos60, 2),
                "fwd": fwd,
                "hi5_pct": round((hi_fwd / ci - 1) * 100, 2) if hi_fwd > 0 else None,
                "lo5_pct": round((lo_fwd / ci - 1) * 100, 2) if lo_fwd > 0 else None,
            })

    by_bucket = {}
    for b in ("ret20<=0", "ret20 0~15", "ret20 15~30", "ret20>30(已暴涨/新闸剔除)"):
        grp = [e for e in events if _ret_bucket(e["ret20"]) == b]
        by_bucket[b] = {
            "n": len(grp),
            "D+1": _agg([e["fwd"]["D+1"] for e in grp if "D+1" in e["fwd"]]),
            "D+3": _agg([e["fwd"]["D+3"] for e in grp if "D+3" in e["fwd"]]),
            "D+5": _agg([e["fwd"]["D+5"] for e in grp if "D+5" in e["fwd"]]),
            "hi5_mean": round(statistics.mean([e["hi5_pct"] for e in grp if e["hi5_pct"] is not None]), 2) if grp else None,
            "lo5_mean": round(statistics.mean([e["lo5_pct"] for e in grp if e["lo5_pct"] is not None]), 2) if grp else None,
        }

    all_d5 = [e["fwd"]["D+5"] for e in events if "D+5" in e["fwd"]]
    res = {
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
        "name": "shrink_smallcap_backtest",
        "cmd": "python smalltools/screen/shrink_smallcap_bt.py",
        "caliber": "全池 kline_shards，复刻 shrink_smallcap 判据：当日涨停+近10日有<=-8%大跌；无未来函数；D+1/3/5 收盘相对入选收盘",
        "n_stocks": len(shards), "events": len(events),
        "all_D5": _agg(all_d5),
        "by_bucket": by_bucket,
        "conclusion": "",
    }
    # 结论
    b_over = by_bucket["ret20>30(已暴涨/新闸剔除)"]["D+5"]
    b_low = by_bucket["ret20<=0"]["D+5"]
    if b_over["n"] and b_low["n"] and b_over["mean"] is not None and b_low["mean"] is not None:
        res["conclusion"] = ("已暴涨组(ret20>30) D+5 均值 %.2f%%/胜率%s%% vs 低位组(ret20<=0) %.2f%%/胜率%s%%"
                             " → %s" % (b_over["mean"], b_over["win"], b_low["mean"], b_low["win"],
                                        "暴涨组更差，高位闸有效" if b_over["mean"] < b_low["mean"] else "暴涨组不差，需重估高位闸"))

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=2)

    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        print("缩量低市值超跌反包回测：%d 只 / %d 事件" % (len(shards), len(events)))
        print("全体 D+5:", res["all_D5"])
        for b, v in by_bucket.items():
            print("  %-24s n=%-5d D+5均值=%-7s 胜率=%-6s%% 盈亏比=%s" %
                  (b, v["n"], v["D+5"]["mean"], v["D+5"]["win"], v["D+5"]["pl"]))
        print("结论:", res["conclusion"])
        print("report ->", OUT)


if __name__ == "__main__":
    main()
