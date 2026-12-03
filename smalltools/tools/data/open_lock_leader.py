# -*- coding: utf-8 -*-
"""「9:30 就封板」龙头 → 板块真龙头确认 → 跟踪清单（2026-11-16 用户口径）。

用户原话：「后续短线优先从 龙头/行业/概念 这几类里找当天 9:30 就封板的龙头，
然后可以确定哪个板块是真龙头，从而重点跟踪那个板块（包括 ETF）」。

做法（全部来自东财涨停池，含**首次封板时间 fbt**，这是「9:30 就封板」的唯一客观依据）：
  1. 拉当日涨停池（push2ex getTopicZTPool），按 fbt 升序；
  2. 「开盘即封」= fbt ≤ --open-lock（默认 09:30:59，即集合竞价/开盘 1 分钟内封板）；
  3. 按**行业板块**聚合：开盘即封家数、涨停总数、最高连板、炸板率；
  4. 板块判定为「真龙头板块」需同时满足：
       开盘即封 ≥ 1 家
       涨停家数 ≥ min_limit（默认 3）      ← 有梯队，不是孤票
       最高连板 ≥ min_boards（默认 1）
       炸板率 ≤ max_break（默认 0.5）
  5. 每个真龙头板块给出：龙头（最早封板、连板最高的那只）+ 同板块跟随票 + 对应 ETF（名称模糊匹配）。

用法：
  python data/open_lock_leader.py                 # 今天（交易日）
  python data/open_lock_leader.py --date 20261114
  python data/open_lock_leader.py --open-lock 09:35:00 --json
"""

from __future__ import print_function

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
import datetime as dt
import json
import os
import re
import sys

ROOT = _ROOT
sys.path.insert(0, os.path.join(ROOT, "smalltools"))

UT = "7eea3edcaed734bea9cbfc24409ed989"
URL = ("https://push2ex.eastmoney.com/getTopicZTPool?ut=%s&dpt=wz.ztzt"
       "&Pageindex=0&pagesize=500&sort=fbt:asc&date=%s" % (UT, "%s"))
HDR = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
       "Referer": "https://quote.eastmoney.com/ztb/detail"}


def _hhmmss(v):
    """fbt(如 93000/100530) → 'HH:MM:SS'。"""
    try:
        s = str(int(v)).zfill(6)
        return "%s:%s:%s" % (s[0:2], s[2:4], s[4:6])
    except Exception:  # noqa: BLE001
        return ""


def fetch_pool(date_str):
    import requests  # noqa: PLC0415
    r = requests.get(URL % date_str, timeout=20, headers=HDR,
                     proxies={"http": None, "https": None})
    if r.status_code != 200:
        return []
    try:
        j = r.json()
    except Exception:  # noqa: BLE001
        return []
    pool = ((j.get("data") or {}).get("pool")) or []
    out = []
    for x in pool:
        out.append({
            "code": str(x.get("c") or "").zfill(6),
            "name": x.get("n") or "",
            "pct": float(x.get("zdp") or 0),
            "boards": int(x.get("lbc") or 1),          # 连板数
            "fbt": _hhmmss(x.get("fbt")),              # 首次封板时间
            "fbt_raw": int(x.get("fbt") or 999999),
            "zbc": int(x.get("zbc") or 0),             # 炸板次数
            "sector": x.get("hybk") or "其他",
            "mcap": float(x.get("tshare") or 0),
        })
    out.sort(key=lambda a: (a["fbt_raw"], -a["boards"]))
    return out


def sector_stats(pool, open_lock):
    """按行业聚合 → {sector: {...}}。"""
    sec = {}
    for x in pool:
        s = sec.setdefault(x["sector"], {
            "sector": x["sector"], "n_limit": 0, "n_open": 0, "max_boards": 0,
            "break_n": 0, "stocks": [], "open_stocks": [],
        })
        s["n_limit"] += 1
        s["max_boards"] = max(s["max_boards"], x["boards"])
        if x["zbc"] > 0:
            s["break_n"] += 1
        s["stocks"].append(x)
        if x["fbt"] and x["fbt"] <= open_lock:
            s["n_open"] += 1
            s["open_stocks"].append(x)
    for s in sec.values():
        s["break_rate"] = s["break_n"] / float(s["n_limit"] or 1)
        s["stocks"].sort(key=lambda a: (-a["boards"], a["fbt_raw"]))
        s["leader"] = s["stocks"][0] if s["stocks"] else None
    return sec


def _etf_of(sector, etf_doc):
    """板块名 → ETF（名称模糊匹配；找不到返回 []）。"""
    if not etf_doc:
        return []
    funds = etf_doc.get("funds") or []
    key = re.sub(r"(Ⅱ|III|II|概念|板块|行业)", "", sector or "")
    hits = []
    for f in funds:
        nm = (f.get("name") or "") + " " + (f.get("theme") or "")
        if key and (key[:2] in nm or key in nm):
            hits.append({"code": f.get("code"), "name": f.get("name")})
    return hits[:3]


def run(date_str=None, open_lock="09:30:59", min_limit=3, min_boards=1,
        max_break=0.5, as_json=False):
    date_str = date_str or dt.date.today().strftime("%Y%m%d")
    pool = fetch_pool(date_str)
    if not pool:
        print("涨停池为空（非交易日 / 停牌 / 接口不可达）：%s" % date_str)
        return {}
    etf_doc = None
    try:
        with open(os.path.join(ROOT, "data", "_etf_holdings.json"), encoding="utf-8") as f:
            etf_doc = json.load(f)
    except Exception:  # noqa: BLE001
        pass

    sec = sector_stats(pool, open_lock)
    real = []
    for s in sec.values():
        ok = (s["n_open"] >= 1 and s["n_limit"] >= min_limit
              and s["max_boards"] >= min_boards and s["break_rate"] <= max_break)
        if ok:
            real.append(s)
    real.sort(key=lambda a: (-a["n_open"], -a["max_boards"], -a["n_limit"]))

    res = {"date": date_str, "open_lock": open_lock, "n_limit": len(pool),
           "n_open": sum(1 for x in pool if x["fbt"] and x["fbt"] <= open_lock),
           "sectors": [], "top_open": [x for x in pool if x["fbt"] and x["fbt"] <= open_lock][:20]}

    print("== 9:30 封板龙头 / 板块真龙头确认  %s ==" % date_str)
    print("涨停 %d 家 ｜ %s 前封板 %d 家 ｜ 板块 %d 个，其中「真龙头板块」%d 个"
          % (len(pool), open_lock, res["n_open"], len(sec), len(real)))
    for s in real[:8]:
        ld = s["leader"]
        etfs = _etf_of(s["sector"], etf_doc)
        item = {
            "sector": s["sector"], "n_limit": s["n_limit"], "n_open": s["n_open"],
            "max_boards": s["max_boards"], "break_rate": round(s["break_rate"], 2),
            "leader": {"code": ld["code"], "name": ld["name"], "boards": ld["boards"],
                       "fbt": ld["fbt"]} if ld else None,
            "open_codes": [x["code"] for x in s["open_stocks"]],
            "all_codes": [x["code"] for x in s["stocks"]][:10],
            "etf": etfs,
        }
        res["sectors"].append(item)
        print("\n🏆 %s ｜ 涨停%d 开盘即封%d 最高%d板 炸板率%.0f%%"
              % (s["sector"], s["n_limit"], s["n_open"], s["max_boards"], s["break_rate"] * 100))
        print("   真龙头：%s(%s) %d板 首封%s" % (ld["name"], ld["code"], ld["boards"], ld["fbt"]))
        print("   开盘即封：%s" % "、".join("%s(%s)" % (x["name"], x["code"]) for x in s["open_stocks"][:5]))
        if etfs:
            print("   对应 ETF：%s" % "、".join("%s(%s)" % (e["name"], e["code"]) for e in etfs))
    if not real:
        print("\n今日无「开盘即封 + 梯队完整」的板块 → 短线不追首板，等回踩/均线粘合低吸。")

    out = os.path.join(ROOT, "data", "_open_lock_leader.json")
    try:
        with open(out, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
        print("\n结果已落盘 %s" % out)
    except Exception as e:  # noqa: BLE001
        print("落盘失败：%s" % e)
    if as_json:
        print(json.dumps(res, ensure_ascii=False))
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="")
    ap.add_argument("--open-lock", default="09:30:59")
    ap.add_argument("--min-limit", type=int, default=3)
    ap.add_argument("--min-boards", type=int, default=1)
    ap.add_argument("--max-break", type=float, default=0.5)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    run(a.date or None, a.open_lock, a.min_limit, a.min_boards, a.max_break, a.json)


if __name__ == "__main__":
    main()
