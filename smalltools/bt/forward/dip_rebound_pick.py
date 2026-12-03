"""跌透反弹候选（1~3 日超短）—— 2026-10-29

依据 `docs/量化统计与算法手册.md` §16 的实测结论（`smalltools/left_low_bt.py`）：
  · 买在当日最低价、持到 t+N 收盘 ≥+0.5% 的概率：N=1 68.2% / N=3 61.4% / N=5 59.2%
  · 「冰点当天抢」只有 5 日 57.2%、破低率 81.7%、中位浮亏 -3.2%
  · 真正占优的是「弱势期」= 指数近 5 日 ≤-4%：5 日 65.4%、中位利差 +4.86%
  · 2026-10 本月：5 日仅 36.2% → **只能做 T+1~T+3 超短，不许拿 5 日**

因此本脚本做两件事：
  ① 打印当前大盘是否进入「弱势期（跌透）」→ 决定这次是「主战场」还是「小仓试」
  ② 从 kline_store 全池筛「个股也跌透」的票：5日跌幅深 + 位置低 + 连跌 + 有流动性，
     盘中用实时价补今日涨跌，给低吸价 / +1% / +2% 目标价

用法：
    python smalltools/dip_rebound_pick.py                 # 默认参数
    python smalltools/dip_rebound_pick.py --drop5 -10 --pos 0.25 --top 12
    python smalltools/dip_rebound_pick.py --json
"""
from __future__ import annotations
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---


import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from datetime import datetime

import numpy as np

sys.path.insert(0, TOOLS)
from kline import kline_store as K # noqa: E402

DATA_DIR = os.path.join(_ROOT, "data")
OUT_JSON = os.path.join(DATA_DIR, "_dip_rebound_pick.json")
INDEXES = {"sh000001": "上证", "sz399001": "深证", "sz399006": "创业板", "sh000688": "科创50"}


def _snaps(store, code):
    v = store.get(code)
    if isinstance(v, dict):
        return v.get("snaps") or []
    return v or []


def rsi(closes, n=6):
    if len(closes) < n + 1:
        return None
    d = np.diff(np.array(closes[-(n + 1):], dtype=float))
    up = d[d > 0].sum() / n
    dn = -d[d < 0].sum() / n
    if dn == 0:
        return 100.0
    rs = up / dn
    return round(100 - 100 / (1 + rs), 1)


def index_state(store):
    """指数近 5 日涨跌（含今日实时）→ 是否「跌透/弱势期」"""
    try:
        from market.rt_quote import rt_quote
    except Exception:  # noqa: BLE001
        rt_quote = None
    out = {}
    for code, nm in INDEXES.items():
        snaps = _snaps(store, code)
        if len(snaps) < 6:
            continue
        last5 = [x.get("close") for x in snaps[-6:]]
        cur = last5[-1]
        rt = (rt_quote([code]) or {}).get(code) if rt_quote else None
        if rt and rt.get("price"):
            cur = float(rt["price"])
            today = rt.get("chg_pct")
        else:
            today = (last5[-1] / last5[-2] - 1) * 100 if last5[-2] else None
        base = last5[-6] if len(last5) >= 6 else last5[0]
        r5 = (cur / base - 1) * 100 if base else None
        out[code] = {"name": nm, "price": round(cur, 2),
                     "today_pct": None if today is None else round(today, 2),
                     "ret5_pct": None if r5 is None else round(r5, 2)}
    return out


def scan(store, drop5=-8.0, max_pos=0.30, min_vol_wan=5.0, top=15, need_today_down=True):
    rows = []
    for code in store.keys():
        if code.startswith("sh000") or code.startswith("sz399"):
            continue
        snaps = _snaps(store, code)
        if len(snaps) < 70:
            continue
        c = [x.get("close") or 0 for x in snaps]
        v = [x.get("volume") or 0 for x in snaps]
        if not c[-1]:
            continue
        close = c[-1]
        win = c[-60:]
        lo60, hi60 = min(win), max(win)
        pos60 = (close - lo60) / (hi60 - lo60) if hi60 > lo60 else None
        if pos60 is None or pos60 > max_pos:
            continue
        chg5 = (close / c[-6] - 1) * 100 if len(c) >= 6 and c[-6] else None
        chg20 = (close / c[-21] - 1) * 100 if len(c) >= 21 and c[-21] else None
        if chg5 is None or chg5 > drop5:
            continue
        streak = 0
        for i in range(len(c) - 1, 0, -1):
            if c[i] < c[i - 1]:
                streak += 1
            else:
                break
        hi52 = max(c[-250:]) if len(c) >= 250 else max(c)
        dist52 = close / hi52 - 1 if hi52 else None
        # 流动性：kline_store 的 volume 单位不统一（手/股混），故用「20 日均量(万手)」做粗筛，
        # 金额口径改由实时行情展示，避免出现 1000 亿的假数。
        vol20 = float(np.mean([x for x in v[-20:] if x])) / 1e4
        if vol20 < min_vol_wan:
            continue
        # 前低（近 20 日最低收盘，不含当日）+ 距前低位置（§26 实测：贴前低只当观察信号）
        low20 = float(np.min(c[-21:-1])) if len(c) > 21 else float(np.min(c[:-1]))
        to_low = (close / low20 - 1) if low20 else None
        rows.append({
            "code": code, "close": close, "pos60": round(pos60, 3),
            "chg5": round(chg5, 2),
            "chg20": None if chg20 is None else round(chg20, 2),
            "streak": streak, "dist52": None if dist52 is None else round(dist52, 3),
            "rsi6": rsi(c), "vol20_wan": round(vol20, 1),
            "vr": round(v[-1] / (np.mean(v[-6:-1]) or 1), 2) if len(v) > 6 else None,
            "prev_low": round(low20, 2),
            "to_low": None if to_low is None else round(to_low, 4),
            "break_stop": round(low20 * 0.99, 2),
            "signal": ("观察·贴前低" if (to_low is not None and 0.98 <= close / low20 <= 1.02)
                       else "候选"),
        })
    # 实时价补今日涨跌 + 名字
    try:
        from market.rt_quote import rt_quote
        quotes = rt_quote([r["code"] for r in rows]) or {} if rows else {}
    except Exception:  # noqa: BLE001
        quotes = {}
    keep = []
    for r in rows:
        q = quotes.get(r["code"]) or {}
        name = q.get("name") or ""
        if "ST" in name.upper() or "退" in name:
            continue
        r["name"] = name
        r["price"] = q.get("price") or r["close"]
        r["today_pct"] = q.get("chg_pct")
        if need_today_down and isinstance(r["today_pct"], (int, float)) and r["today_pct"] > 0:
            continue
        keep.append(r)
    # 排序：跌得深 + 位置低 + 连跌多（反弹弹性），并轻微惩罚天量
    def key(r):
        return (-(r["chg5"]) * 1.0) + (max_pos - r["pos60"]) * 20 + r["streak"] * 0.8
    keep.sort(key=key, reverse=True)
    return keep[:top]


def report(idx, rows, args):
    print("跌透反弹候选 ｜ %s" % datetime.now().strftime("%Y-%m-%d %H:%M"))
    print("\n【大盘】")
    weak = False
    for code, d in idx.items():
        r5 = d["ret5_pct"]
        tag = ""
        if r5 is not None and r5 <= -4.0:
            tag = "  ← 跌透(≤-4%)"
            weak = True
        print("  %-6s %8.2f  今日 %s%%  近5日 %s%%%s"
              % (d["name"], d["price"],
                 "—" if d["today_pct"] is None else "%+.2f" % d["today_pct"],
                 "—" if r5 is None else "%+.2f" % r5, tag))
    print("  判定：%s" % ("✅ 弱势期/跌透——按统计这是主战场（5日胜率 65.4%%，中位利差 +4.9%%）"
                        if weak else
                        "⚠ 未达『跌透』（指数近5日 >-4%）——属下跌中继，只做 T+1~T+3 小仓，"
                        "别按主战场满仓"))
    print("\n【候选】条件：5日跌幅 ≤%.1f%% / pos60 ≤%.2f / 连跌 / 20日均量≥%.0f万手 / 今日仍在跌"
          % (args.drop5, args.pos, args.min_vol))
    hdr = ("%-6s %-8s %7s %7s %7s %4s %6s %7s %5s %7s %7s %7s %7s %8s %-12s"
           % ("名称", "代码", "现价", "今日%", "5日%", "连跌", "pos60", "距52高",
              "RSI6", "均量万手", "低吸价", "目标+1%", "目标+2%", "前低", "信号"))
    print(hdr)
    print("-" * len(hdr))
    for r in rows:
        p = r["price"]
        print("%-6s %-8s %7.2f %7s %7.2f %4d %6.2f %7s %5s %7.0f %7.2f %7.2f %7.2f %8.2f %-12s"
              % (r["name"][:6], r["code"], p,
                 "—" if r["today_pct"] is None else "%+.2f" % r["today_pct"],
                 r["chg5"], r["streak"], r["pos60"],
                 "—" if r["dist52"] is None else "%.0f%%" % (r["dist52"] * 100),
                 "—" if r["rsi6"] is None else "%.0f" % r["rsi6"],
                 r["vol20_wan"], p * 0.985, p * 1.01, p * 1.02,
                 r.get("prev_low") or 0, r.get("signal") or "候选"))
    print("\n打法（依据 §16/§26 实测）：① 只做 T+1~T+3，第 3 日不创新高就走；"
          "② 「观察·贴前低」不是买点——§26 实测贴前低后 58% 继续破低，首仓分 3 笔；"
          "③ 收盘跌破前低×0.99 无条件止损、不补仓不摊薄；"
          "④ 本月 5 日胜率仅 36.2%，不许拿 5 日；⑤ 单票小仓（弱势期≤2 成、中继期≤1 成）。")


def main(argv=None):
    ap = argparse.ArgumentParser(description="跌透反弹候选（1~3 日超短）")
    ap.add_argument("--drop5", type=float, default=-8.0, help="5 日跌幅上限（%%%%）")
    ap.add_argument("--pos", type=float, default=0.30, help="pos60 上限")
    ap.add_argument("--min-vol", type=float, default=5.0,
                    help="20 日均量下限（万手；kline_store 量纲不统一，只作粗流动性筛）")
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    store = K.load_store()
    idx = index_state(store)
    rows = scan(store, drop5=a.drop5, max_pos=a.pos, min_vol_wan=a.min_vol, top=a.top)
    res = {"generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
           "index": idx, "rows": rows}
    try:
        with open(OUT_JSON, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
    except OSError:
        pass
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1))
    else:
        report(idx, rows, a)
        print("\n已落盘 %s" % OUT_JSON)
    return 0


if __name__ == "__main__":
    sys.exit(main())
