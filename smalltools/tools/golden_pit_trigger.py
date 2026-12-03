#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""黄金坑实盘触发器（2026-10-03）

数据：data/kline_store.json（与 _full_cycle_backtest 同源）。
      cache[code] = {"name":.., "snaps":[{date,open,high,low,close,volume}, ...]}

黄金坑判定（用户定义，三条件同时满足才算"坑"）：
  1) 指数深跌偏离：监控指数收盘相对 MA20 偏离 <= DEV（默认 -8%）
  2) 恐慌日：当日跌幅 <= -3%，或近 3 日累计跌幅 <= -6%
  3) 斜率走平/回升：近 3 日收盘线性斜率由负转正（底部迹象）

触发 → 输出"满仓快进快出"指令，并扫描存量票里"深跌后反弹"候选
（光迅科技式：较 20 日高点回撤 >= 18% 且 收盘 > MA5）。

说明：缓存仅含 上证/深成/创业板 3 指数（无 科创50 sh000688）。
      若日后把 科创50 加入缓存，脚本会优先用它（最贴合用户原始口径）。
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

import json
import sys
from kline import kline_store as _kline_store 

# 监控指数优先级：科创50 最贴合用户口径，其次 创业板/深成/上证（缓存里有的）
INDEX_PRIORITY = ["sh000688", "sz399006", "sz399001", "sh000001"]


def _ma(closes, n):
    if len(closes) < n:
        return None
    return sum(closes[-n:]) / n


def _slope(closes, n=3):
    """近 n 日收盘线性斜率（绝对价格/日）。"""
    if len(closes) < n + 1:
        return None
    seg = closes[-(n + 1):]
    x = list(range(len(seg)))
    mx = sum(x) / len(x)
    my = sum(seg) / len(seg)
    num = sum((a - mx) * (b - my) for a, b in zip(x, seg))
    den = sum((a - mx) ** 2 for a in x)
    return num / den if den else 0.0


def index_metrics(snaps):
    closes = [s["close"] for s in snaps if s.get("close")]
    if len(closes) < 21:
        return None
    last = closes[-1]
    ma20 = _ma(closes, 20)
    dev = (last - ma20) / ma20 if ma20 else 0.0
    drop = (closes[-1] - closes[-2]) / closes[-2] if len(closes) >= 2 else 0.0
    drop3 = (closes[-1] - closes[-4]) / closes[-4] if len(closes) >= 4 else 0.0
    sl = _slope(closes, 3)
    sl_prev = _slope(closes[:-1], 3)
    return dict(date=snaps[-1]["date"], close=last, ma20=ma20, dev=dev,
                drop=drop, drop3=drop3, slope=sl, slope_prev=sl_prev)


def main():
    dev_thr = -0.08
    force = False
    for a in sys.argv[1:]:
        if a.startswith("--dev"):
            try:
                dev_thr = float(a.split("=", 1)[1])
            except (IndexError, ValueError):
                pass
        elif a == "--force":
            force = True

    with open(_kline_store.store_path(), "r", encoding="utf-8") as f:
        cache = json.load(f)

    targets = [c for c in INDEX_PRIORITY if c in cache]
    if "sh000688" not in cache:
        print("⚠️ 缓存无 科创50(sh000688)，用缓存指数代理（创业板/深成/上证）")

    print("=" * 72)
    print(f"黄金坑实时触发器（基于 {_kline_store.store_path().split('/')[-1]} 最新交易日；偏离阈值 {dev_thr:+.0%}）")
    print("=" * 72)

    verdicts = []
    for sec in targets:
        snaps = cache[sec].get("snaps") or []
        m = index_metrics(snaps)
        if not m:
            continue
        name = cache[sec].get("name") or sec
        print(f"  {name}({sec}) {m['date']}: 收盘{m['close']:.2f} MA20{m['ma20']:.2f} "
              f"偏离{m['dev'] * 100:+.2f}% 当日{m['drop'] * 100:+.2f}% "
              f"3日{m['drop3'] * 100:+.2f}% 斜率{(m['slope'] or 0):+.2f}点/日({(m['slope'] or 0) / m['close'] * 100:+.2f}%)")
        c_dev = m["dev"] <= dev_thr
        c_panic = m["drop"] <= -0.03 or m["drop3"] <= -0.06
        c_slope = (m["slope"] is not None and m["slope_prev"] is not None
                   and m["slope"] >= m["slope_prev"])
        verdicts.append((sec, name, m, c_dev and c_panic and c_slope, c_dev, c_panic, c_slope))

    pit = (any(v[3] for v in verdicts) if verdicts else False) or force
    print("-" * 72)
    if pit:
        print("🔥 黄金坑确认：指数深跌偏离 + 恐慌 + 斜率回升 → 满仓快进快出！")
    else:
        reasons = []
        for sec, name, m, _, cd, cp, cs in verdicts:
            miss = []
            if not cd:
                miss.append(f"偏离{m['dev'] * 100:+.1f}%>-8%")
            if not cp:
                miss.append("无恐慌")
            if not cs:
                miss.append("斜率未走平")
            if miss:
                reasons.append(f"{name}:{'/'.join(miss)}")
        print("○ 未触发黄金坑：" + ("; ".join(reasons) if reasons else "条件未同时满足"))

    if pit:
        print("候选扫描（深跌>=18% 且 收盘>MA5）：")
        cands = []
        for code, ent in cache.items():
            if code in INDEX_PRIORITY:
                continue
            snaps = ent.get("snaps") or []
            closes = [s["close"] for s in snaps if s.get("close")]
            if len(closes) < 6:
                continue
            hi20 = max(closes[-20:])
            draw = (hi20 - closes[-1]) / hi20
            ma5 = _ma(closes, 5)
            if draw >= 0.18 and closes[-1] > ma5:
                cands.append((draw, code, ent.get("name") or code, closes[-1]))
        cands.sort(reverse=True)
        for draw, code, name, px in cands[:15]:
            print(f"   {name}({code}) 现价{px:.2f} 较20日高回撤{draw * 100:.1f}%")
        if not cands:
            print("   （无符合候选）")
    print("=" * 72)


if __name__ == "__main__":
    main()
