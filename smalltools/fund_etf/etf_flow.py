# -*- coding: utf-8 -*-
"""宽基ETF 实时量能 + 国家队进场识别（2026-10-09）。
实时源：腾讯 qt.gtimg（可达，含成交量 f[6]）。
国家队(承托不拉高)识别：
  主信号 = 宽基ETF 普遍尾盘回收(recover：现价>开盘 或 (现价-最低)/(最高-最低)>0.6)；
           国家队托盘=拉权重ETF且只托不拉，表现为多只宽基ETF 同步从低位拉回。
  量能信号(次) = ETF 量比 = 今日实时量 / 近20日均值；均值来自本地滚动缓存 data/_etf_vol_avg.json
           （首跑无基准→vol_ratio=None，随每日运行自播种，逐日变准）。
替代：旧的东财 push2his/push2 ETF 资金流（本机不可达，已废弃，改走腾讯实时量）。
"""
import os, sys, json, datetime
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE = TOOLS
TOOLS = os.path.dirname(HERE)
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
ROOT = _bs_path.ensure_path()
DATA_DIR = os.path.join(ROOT, "data")
CACHE = os.path.join(DATA_DIR, "_etf_vol_avg.json")
from securities.tencent_q import tencent_q

BROAD_ETFS = {
    "sh510300": "沪深300ETF华泰柏瑞",
    "sh510330": "沪深300ETF华夏",
    "sh510500": "中证500ETF",
    "sh510050": "上证50ETF",
    "sh588000": "科创50ETF",
    "sz159915": "创业板ETF",
}


def _load_cache():
    try:
        with open(CACHE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_cache(c):
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(CACHE, "w", encoding="utf-8") as f:
            json.dump(c, f, ensure_ascii=False)
    except Exception:
        pass


def etf_vol_ratio(code):
    d = tencent_q([code]).get(code)
    if not d:
        return None
    cache = _load_cache()
    hist = cache.get(code)
    if not isinstance(hist, list):
        hist = []
    avg = sum(hist) / len(hist) if hist else 0.0
    ratio = d["volume"] / avg if avg > 0 else None
    return {"code": code, "name": d["name"], "volume": d["volume"], "avg20": round(avg),
            "vol_ratio": round(ratio, 2) if ratio else None, "baseline_days": len(hist)}


def national_team_signal(threshold=1.3, recover_need=4):
    q = tencent_q(list(BROAD_ETFS.keys()))
    cache = _load_cache()
    today = datetime.date.today().strftime("%Y-%m-%d")
    rows = []
    recover_cnt = 0
    new_vol = {}
    for code, name in BROAD_ETFS.items():
        d = q.get(code)
        if not d:
            continue
        high = d["high"]; low = d["low"]; price = d["price"]; open_ = d["open"]
        pos = (price - low) / (high - low) if high > low else 0.0
        recover = price > open_ or pos > 0.6
        if recover:
            recover_cnt += 1
        new_vol[code] = d["volume"]
    dates = cache.get("_dates", [])
    if today not in dates and new_vol:
        for code, vol in new_vol.items():
            hist = cache.get(code) or []
            hist.append(vol)
            cache[code] = hist[-20:]
        dates = dates + [today]
        cache["_dates"] = dates[-20:]
        _save_cache(cache)
    for code, name in BROAD_ETFS.items():
        d = q.get(code)
        if not d:
            continue
        hist = cache.get(code) or []
        avg = sum(hist) / len(hist) if hist else 0.0
        ratio = d["volume"] / avg if avg > 0 else None
        high = d["high"]; low = d["low"]; price = d["price"]; open_ = d["open"]
        pos = (price - low) / (high - low) if high > low else 0.0
        recover = price > open_ or pos > 0.6
        rows.append({"code": code, "name": name, "vol_ratio": round(ratio, 2) if ratio else None,
                     "chg_pct": d["chg_pct"], "tail_pos": round(pos, 2),
                     "recover": recover, "hot": (ratio is not None and ratio >= threshold)})
    triggered = [r for r in rows if r["hot"]]
    national = recover_cnt >= recover_need
    return {"etfs": rows, "recover_count": recover_cnt, "national_team": bool(national),
            "triggered": triggered, "threshold": threshold,
            "note": "主信号=宽基ETF普遍尾盘回收(托而不拉)；量比需本地基准自播种(首跑可能不足)"}


if __name__ == "__main__":
    print(json.dumps(national_team_signal(), ensure_ascii=False, indent=2))
