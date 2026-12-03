# -*- coding: utf-8 -*-
"""
基金/ETF 专用 K 线存储（独立于 kline_store 的 A 股个股池）。

为什么单独存：
    kline_store.json 只装 A 股个股 + 指数（714 只，无具体 ETF）。
    基金方案 / ETF 五条件 需要 ETF 日 K，此前各回测脚本各自 inline 拉腾讯接口，
    既重复又在被反爬墙时反复失败。统一在此文件缓存，只需拉一次。

取数：腾讯 web.ifzq.gtimg.cn fqkline day (qfq 前复权)。
存储：data/fund_klines.json = { code: {name, dates:[], open:[], high:[], low:[], close:[], volume:[]} }

用法：
    from fund_etf.fund_klines import load_fund_klines, fetch_fund_klines
    d = load_fund_klines()          # 读缓存（无则返回 {}）
    d = fetch_fund_klines(force=True)  # 强制重新拉取并写盘
"""
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys, time
HERE = TOOLS
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (HERE, TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import requests

OUT = os.path.join(ROOT, "data", "fund_klines.json")
HDR = {"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"}

# 默认基金池（基金投资方案.md 六个 ETF + 沪深300 基准）
DEFAULT_POOL = {
    "sh510300": "沪深300ETF", "sh510880": "红利ETF", "sh510500": "中证500ETF",
    "sh513100": "纳指ETF", "sh518880": "黄金ETF", "sz159915": "创业板ETF",
    "sh000300": "沪深300(基准)",
}

def _fetch_one(code, start="2005-01-01", tries=3):
    for _ in range(tries):
        try:
            time.sleep(0.4)
            r = requests.get("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
                             params={"param": f"{code},day,{start},2099-12-31,3200,qfq"},
                             timeout=25, headers=HDR)
            node = (r.json().get("data") or {}).get(code) or {}
            rows = node.get("qfqday") or node.get("day") or []
            if not rows:
                return None
            out = {"dates": [], "open": [], "high": [], "low": [], "close": [], "volume": []}
            for x in rows:
                if not x or not x[0]:
                    continue
                out["dates"].append(x[0])
                out["open"].append(float(x[1])); out["high"].append(float(x[2]))
                out["low"].append(float(x[3])); out["close"].append(float(x[4]))
                out["volume"].append(float(x[5]) if len(x) > 5 else 0.0)
            return out
        except Exception:
            continue
    return None

def fetch_fund_klines(pool=None, force=False):
    """拉取并写盘。force=False 时跳过已缓存的标的。"""
    pool = pool or DEFAULT_POOL
    data = load_fund_klines() if not force else {}
    for code, name in pool.items():
        if code in data and not force:
            continue
        rec = _fetch_one(code)
        if rec:
            rec["name"] = name
            data[code] = rec
            print(f"  + {code} {name}: {len(rec['dates'])} 根")
        else:
            print(f"  ! {code} {name}: 拉取失败(可能被反爬墙拦截，稍后重试)")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(data, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    return data

def load_fund_klines():
    if not os.path.exists(OUT):
        return {}
    try:
        return json.load(open(OUT, encoding="utf-8"))
    except Exception:
        return {}

if __name__ == "__main__":
    print("拉取基金/ETF 日K ->", OUT)
    fetch_fund_klines(force=True)
