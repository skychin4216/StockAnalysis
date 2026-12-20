# -*- coding: utf-8 -*-
"""fetch_reference_pools.py — 抓取参考池：
  进攻/宽基：沪深300成分（华泰柏瑞沪深300ETF 510300 跟踪标的）
  防守：中证红利(000922)成分（防守型红利基金持仓的近似）
同时缓存两指数日线，供防守仓位/基准模拟。输出 data/cache/reference_pools.pkl。
"""
import os
import pickle
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

CACHE_DIR = os.path.join("data", "cache")
OUT = os.path.join(CACHE_DIR, "reference_pools.pkl")


def to_sym(code):
    code = str(code).zfill(6)
    if code.startswith(("60", "68", "9")):
        return code + ".SH"
    if code.startswith(("0", "2", "3")):
        return code + ".SZ"
    return code + ".BJ"


def fetch_cons(index_code, label):
    import akshare as ak
    try:
        df = ak.index_stock_cons(symbol=index_code)
        codes = df["品种代码"].astype(str).tolist()
        names = dict(zip(df["品种代码"].astype(str), df["品种名称"]))
    except Exception as e:
        print(f"[{label}] index_stock_cons 失败({e})，尝试 csindex 源...")
        df = ak.index_stock_cons_csindex(symbol=index_code)
        codes = df["成分券代码"].astype(str).tolist()
        names = dict(zip(df["成分券代码"].astype(str), df["成分券名称"]))
    syms = {to_sym(c) for c in codes}
    names = {to_sym(c): n for c, n in names.items()}
    print(f"[{label}] {index_code}: {len(syms)} 只成分")
    return syms, names


def fetch_idx(ak_code, cache_name, start="2025-04-01", end="2026-08-15"):
    path = os.path.join(CACHE_DIR, cache_name + ".csv")
    if os.path.exists(path):
        df = pd.read_csv(path, parse_dates=["date"])
        print(f"[{cache_name}] 缓存 {len(df)} 行")
        return df
    import akshare as ak
    raw = ak.stock_zh_index_daily(symbol=ak_code)
    raw = raw.rename(columns=str.lower)
    raw["date"] = pd.to_datetime(raw["date"])
    df = raw[["date", "open", "high", "low", "close", "volume"]]
    df["symbol"] = cache_name
    df = df[(df["date"] >= start) & (df["date"] <= end)].reset_index(drop=True)
    os.makedirs(CACHE_DIR, exist_ok=True)
    df.to_csv(path, index=False)
    print(f"[{cache_name}] 拉取 {len(df)} 行")
    return df


def main():
    hs300, n300 = fetch_cons("000300", "沪深300")
    div, ndiv = fetch_cons("000922", "中证红利")
    idx300 = fetch_idx("sh000300", "INDEX_HS300")
    idx_div = fetch_idx("sh000922", "INDEX_DIV")
    pool = {"hs300": hs300, "dividend": div,
            "names": {**n300, **ndiv},
            "idx300": idx300, "idx_div": idx_div}
    with open(OUT, "wb") as f:
        pickle.dump(pool, f)
    print(f"已保存 {OUT}")


if __name__ == "__main__":
    main()
