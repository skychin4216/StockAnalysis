# -*- coding: utf-8 -*-
"""·双创超跌反抽 Step 2 探针 v3（2026-09-16，17 年全历史网格拟合后口径）。

v2 → v3 演进（backtest_dip_v3.py，2008 起 429 只核心池，483 组网格）：
  ✓ 用户三条直觉全部被数据验证：
    ① 「连续跌之后…再去低吸」（藺矿能源教训）→ 当日收跌 + 缩量(≤0.7×5日均量)
       双条件：净 +1.43%/笔（无此双条件仅 +1.03%）；
    ② 「次日没有怎么涨…低位继续低吸/做T」→ S3 智能持有（t+1 冲高≥2% 落袋，
       收盘已回本则卖，否则延 t+2 回本卖）优于 S2 条件单、S1 收盘卖；
    ③ 深跌+企稳仍是基座：距60日高 ≤-25% + 近20日 ≥0（V 型右侧）+ 主线行业
       （行业 chg20 中位动量榜前30%）+ 板内市值前3 龙头。
  ✗ 十字星单独不加分（星=off 更优，缩量才是关键因子）；
  最优组合：722 笔 / 胜率 72.6% / 净 +1.43%/笔 / 15-17 年里 15 年正收益。

输出：① v3 当日候选（核心池股票，含板内排名/主线热度/实时估值/量能列）
      ② 指数环境标注 ③ S3 执行提示。
数据：_kline_cybc.json（双创全池日K，主线行业判定用全池更稳）
      + _cybc_pool.json（核心池=候选范围）+ 腾讯实时估值。
用法：python probe_dip_rebound.py   （盘后跑；当日跌/缩量用最新收盘K判定）
"""
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import datetime
import json
import os
import sys
from collections import defaultdict

import requests

from backtest.backtest_dip_rebound import HOT_TOP_PCT, LEADER_TOPN, load_all, median  # noqa: E402

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
      "Referer": "https://gu.qq.com/"}
PX = {"http": None, "https": None}

# v3 定稿参数（backtest_dip_v3.py 网格最优）
DD_X = -25          # 距60日高回撤 ≤ -25%
CHG_Y = 0           # 近20日 ≥ 0（企稳）
VR_K = 0.7          # 当日量 / 5日均量 ≤ 0.7（缩量）


def quotes(secids):
    out = {}
    for i in range(0, len(secids), 30):
        batch = secids[i:i + 30]
        try:
            r = requests.get("https://qt.gtimg.cn/q=" + ",".join(batch),
                             timeout=12, headers=UA, proxies=PX)
            r.encoding = "gbk"
        except Exception:
            continue
        for seg in r.text.strip().split(";"):
            f = seg.split("~")
            if len(f) > 46 and f[2]:
                secid = ("sh" if f[2].startswith("6") else "sz") + f[2]
                try:
                    out[secid] = {
                        "name": f[1], "pct": float(f[32]),
                        "mcap": float(f[45]), "pe": float(f[39]),
                        "vr": float(f[49]), "turn": float(f[38]),
                    }
                except (ValueError, IndexError):
                    pass
    return out


def main():
    cache, caps = load_all()
    today = datetime.date.today().isoformat()
    try:
        with open(os.path.join(os.path.dirname(HERE), "data",
                               "_cybc_pool.json"), encoding="utf-8") as f:
            pool = {p["code"] for p in json.load(f).get("pool") or []}
    except (OSError, ValueError):
        pool = set()

    # 行业分组（当前市值 → 板内排名/中位）
    by_ind = defaultdict(list)
    for secid, cap in caps.items():
        ent = cache.get(secid) or {}
        if cap > 0:
            by_ind[ent.get("industry") or "其他"].append((cap, secid))

    # 行业动量：板内成员（截至最新收盘）chg20 中位 → 主线榜前 30%
    ind_mom = {}
    for ind, members in by_ind.items():
        chgs = []
        for _, secid in members:
            snaps = cache[secid].get("snaps") or []
            if len(snaps) > 21:
                chgs.append((snaps[-1]["close"] / snaps[-21]["close"] - 1) * 100)
        if len(chgs) >= 3:
            ind_mom[ind] = median(chgs)
    ranked = sorted(ind_mom.items(), key=lambda kv: -kv[1])
    hot = {i for i, _ in ranked[:max(1, int(len(ranked) * HOT_TOP_PCT))]}

    # 指数环境
    print("═" * 78)
    print("指数环境（%s）" % today)
    print("═" * 78)
    for secid, label in (("sh000001", "上证"), ("sz399006", "创业板指"),
                         ("sh000688", "科创50")):
        snaps = cache.get(secid, {}).get("snaps") or []
        if len(snaps) < 61:
            continue
        c = [s["close"] for s in snaps]
        ma20 = sum(c[-20:]) / 20
        ma60 = sum(c[-60:]) / 60
        dd60 = (c[-1] / max(c[-60:]) - 1) * 100
        chg20 = (c[-1] / c[-21] - 1) * 100
        trend = "多头" if c[-1] > ma20 > ma60 else ("空头" if c[-1] < ma20 < ma60 else "震荡")
        print("  %-5s %s 距60日高 %+6.1f%%  近20日 %+6.1f%%  MA20/60 %s（%s）"
              % (label, ("%.0f" % c[-1]).rjust(6), dd60, chg20,
                 "上" if c[-1] > ma20 else "下", trend))
    print("\n主线行业榜（chg20 中位，前 30%% = %d 个）：" % len(hot))
    for ind, m in ranked[:12]:
        mark = "★" if ind in hot else " "
        print("  %s %-10s %+6.1f%%" % (mark, ind, m))

    # 实时估值（只拉池内股票，省请求）
    qs = quotes([s for s in cache if s[2:] in pool])

    # 逐股 v3 因子（截至最新收盘 + 实时估值标注）
    print("\n═" * 78)
    print("v3 当日候选（核心池 · 主线 · 板内前3 · 距60高≤-25% · 近20日≥0 · "
          "当日收跌 · 缩量≤0.7 —— 回测 72.6%胜率/净+1.43%口径）")
    print("═" * 78)
    cands = []
    for secid, cap in caps.items():
        if secid[2:] not in pool:                    # 候选范围 = 核心池
            continue
        ent = cache.get(secid) or {}
        snaps = ent.get("snaps") or []
        if len(snaps) < 65 or cap <= 0:
            continue
        ind = ent.get("industry") or "其他"
        members = sorted(by_ind.get(ind, []), reverse=True)
        rank = [s for _, s in members].index(secid) + 1
        leader = rank <= LEADER_TOPN
        closes = [s["close"] for s in snaps]
        highs = [s["high"] for s in snaps]
        lows = [s["low"] for s in snaps]
        vols = [s["volume"] for s in snaps]
        dd60 = (closes[-1] / max(closes[-60:]) - 1) * 100
        chg20 = (closes[-1] / closes[-21] - 1) * 100
        chg1 = (closes[-1] / closes[-2] - 1) * 100          # 当日涨跌
        vol5 = sum(vols[-6:-1]) / 5                          # 前5日均量
        vr_hist = vols[-1] / vol5 if vol5 > 0 else None      # 收盘口径缩量
        atr20 = sum((highs[i] - lows[i]) / closes[i]
                    for i in range(len(closes) - 20, len(closes))) / 20 * 100
        if not (leader and ind in hot):
            continue
        strict = (dd60 <= DD_X and chg20 >= CHG_Y and chg1 < 0
                  and vr_hist is not None and vr_hist <= VR_K)
        loose = (dd60 <= -20 and chg20 >= -5)                # v2 口径对照
        if not (strict or loose):
            continue
        q = qs.get(secid) or {}
        cands.append({
            "secid": secid, "name": q.get("name") or ent.get("name", ""),
            "industry": ind, "rank": rank, "mcap": q.get("mcap") or cap,
            "pe": q.get("pe"), "vr_rt": q.get("vr"), "turn": q.get("turn"),
            "pct": q.get("pct"), "dd60": dd60, "chg20": chg20, "chg1": chg1,
            "vr_hist": round(vr_hist, 2) if vr_hist else None,
            "atr20": atr20, "date": snaps[-1]["date"], "strict": strict,
        })
    cands.sort(key=lambda r: (not r["strict"], r["dd60"]))  # 严格口径优先
    strict_n = sum(1 for r in cands if r["strict"])
    if not cands:
        print("  （今日无信号——龙头们或未跌透、或未企稳、或板块非主线；空仓也是仓位）")
    else:
        print("  %-6s %-8s %-8s %3s %6s %5s %5s %6s %7s %7s %5s %5s"
              % ("名称", "代码", "行业", "板内", "市值亿", "PE", "缩量",
                 "今日%", "距60高", "近20日", "ATR", "口径"))
        for r in cands[:25]:
            print("  %-6s %-8s %-8s 第%2d名 %6.0f %5s %5s %+6.2f %+7.1f%% %+7.1f%% %5.1f %s"
                  % (r["name"], r["secid"][2:], r["industry"][:8], r["rank"],
                     r["mcap"], ("%.0f" % r["pe"]) if r["pe"] else "-",
                     ("%.2f" % r["vr_hist"]) if r["vr_hist"] else "-",
                     r["chg1"], r["dd60"], r["chg20"], r["atr20"],
                     "★v3" if r["strict"] else "v2"))
        print("\n  执行（S3 智能持有，回测优于纯+2%条件单）：")
        print("   ① 次日冲高 ≥+2% → max(+2%, 收盘) 落袋；")
        print("   ② 次日收盘已回本（≥买价）→ 收盘卖；")
        print("   ③ 次日收盘仍亏 → 不格局，延一天：t+2 冲高≥+2% 止盈，否则 t+2 收盘卖。")
        print("  （严格 v3 口径 %d 只 / 全部 %d 只；★v3 为可执行信号，v2 仅对照）"
              % (strict_n, len(cands)))

    outp = os.path.join(HERE, "data", "_probe_dip_rebound.json")
    with open(outp, "w", encoding="utf-8") as f:
        json.dump({"asof": today, "version": 3,
                   "kline_date": cands[0]["date"] if cands else None,
                   "params": {"dd60": DD_X, "chg20": CHG_Y, "vr": VR_K,
                              "sell": "S3"},
                   "hot_industries": sorted(hot), "candidates": cands},
                  f, ensure_ascii=False, indent=1)
    print("落盘：%s" % outp)


if __name__ == "__main__":
    main()
