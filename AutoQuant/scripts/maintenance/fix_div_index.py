# -*- coding: utf-8 -*-
"""修复 INDEX_DIV(中证红利000922) 日线缓存：多源重试，并更新 reference_pools.pkl 的 idx_div。"""
import os
import pickle

import pandas as pd

CACHE_DIR = os.path.join("data", "cache")
PATH = os.path.join(CACHE_DIR, "INDEX_DIV.csv")
POOL = os.path.join(CACHE_DIR, "reference_pools.pkl")
START, END = "2025-04-01", "2026-08-15"


def norm(raw):
    raw = raw.rename(columns=str.lower)
    raw["date"] = pd.to_datetime(raw["date"])
    for col in ("open", "high", "low", "close"):
        if col not in raw.columns:
            raise ValueError(f"缺列 {col}")
    if "volume" not in raw.columns:
        raw["volume"] = 0
    df = raw[["date", "open", "high", "low", "close", "volume"]].copy()
    df["symbol"] = "INDEX_DIV"
    df = df[(df["date"] >= START) & (df["date"] <= END)].reset_index(drop=True)
    return df


def try_sources():
    import akshare as ak
    attempts = [
        ("stock_zh_index_daily_tx", lambda: ak.stock_zh_index_daily_tx(symbol="sh000922")),
        ("index_zh_a_hist", lambda: ak.index_zh_a_hist(symbol="000922", period="daily",
                                                       start_date=START.replace("-", ""),
                                                       end_date=END.replace("-", ""))),
        ("stock_zh_index_daily_em", lambda: ak.stock_zh_index_daily_em(symbol="sh000922")),
        ("stock_zh_index_daily", lambda: ak.stock_zh_index_daily(symbol="sh000922")),
    ]
    for name, fn in attempts:
        try:
            df = norm(fn())
            print(f"[{name}] {len(df)} 行")
            if len(df) > 100:
                return df
        except Exception as e:
            print(f"[{name}] 失败: {e}")
    return None


def main():
    # 先删空缓存
    if os.path.exists(PATH) and os.path.getsize(PATH) < 200:
        os.remove(PATH)
        print("已删除空缓存 INDEX_DIV.csv")
    if os.path.exists(PATH):
        df = pd.read_csv(PATH, parse_dates=["date"])
        if len(df) > 100:
            print(f"缓存已有 {len(df)} 行，无需修复")
            return
    df = try_sources()
    if df is None or len(df) == 0:
        print("所有数据源失败")
        return
    df.to_csv(PATH, index=False)
    print(f"已写入 {PATH} ({len(df)} 行)")
    # 更新 pkl
    if os.path.exists(POOL):
        with open(POOL, "rb") as f:
            pool = pickle.load(f)
        pool["idx_div"] = df
        with open(POOL, "wb") as f:
            pickle.dump(pool, f)
        print("已更新 reference_pools.pkl idx_div")


if __name__ == "__main__":
    main()
