# -*- coding: utf-8 -*-
"""抓取 27 只行业/主题 ETF 的日 K 历史（AKShare），写入 data/_etf_kline.json。

用途：补足「统一 K 线源(kline_store) 只含股票、不含 ETF」的缺口，使
_etf_walk_forward.py 能跑样本外验证。

数据接口：akshare fund_etf_hist_em（前复权日线）。
用法：python fetch_etf_history.py
"""
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()
try:
    import akshare as ak
except ImportError:
    print("未安装 akshare：pip install akshare")
    sys.exit(2)

from etf_walk_forward import etf_universe  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "_etf_kline.json")


def fetch_one(code):
    """返回 (snaps, err)。snaps: [{date,open,high,low,close,volume}]。

    接口：akshare fund_etf_hist_sina（东方财富 em 接口本机被拦截，改新浪源）。
    """
    try:
        df = ak.fund_etf_hist_sina(symbol=code)
    except Exception as e:  # noqa: BLE001
        return None, str(e)[:120]
    cols = list(df.columns)

    def _c(*names):
        for n in names:
            if n in cols:
                return n
        return None
    dcol = _c("日期", "date")
    ocol = _c("开盘价", "open")
    hcol = _c("最高价", "high")
    lcol = _c("最低价", "low")
    ccol = _c("收盘价", "close")
    vcol = _c("成交量", "volume")
    if not (dcol and ccol):
        return None, "列缺失:%s" % cols
    snaps = []
    for _, row in df.iterrows():
        try:
            snaps.append({
                "date": str(row[dcol]),
                "open": float(row[ocol]),
                "high": float(row[hcol]),
                "low": float(row[lcol]),
                "close": float(row[ccol]),
                "volume": float(row[vcol]),
            })
        except (KeyError, ValueError, TypeError):
            continue
    return (snaps or None), None


def main():
    codes = etf_universe()
    print("待抓取 ETF %d 只" % len(codes))
    out = {}
    for c in codes:
        snaps, err = fetch_one(c)
        if snaps:
            out[c] = {"name": c, "snaps": snaps}
            print("  OK   %s  %d 根" % (c, len(snaps)))
        else:
            print("  FAIL %s  %s" % (c, err))
        time.sleep(0.4)  # 避免东方财富接口限频
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("已写 %s（%d 只）" % (OUT, len(out)))


if __name__ == "__main__":
    main()
