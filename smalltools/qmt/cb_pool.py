# -*- coding: utf-8 -*-
"""可转债票池 → `data/qmt_bridge/cb_request.json`（2026-12-07 用户需求）。

为什么需要：`WBO_Meta.py` 的 `CB_EXPORT` 只有在 `cb_request.json` 给出票池时才有数据，
否则日志一直是 `codes=0`。而本地 `kline_store` 里**没有可转债**（688 只全是股票），
所以只能从外部源取。

数据源：东财可转债列表（`push2 clist fs=b:MK0354`，本机实测可达），按成交额降序取前 N。
只写票池，不下载、不下单、不改任何交易口径——QMT 侧是否交易仍由 `trade_gate` 决定。

用法：
  python smalltools/qmt/cb_pool.py                    # 取成交额前 20 只写入
  python smalltools/qmt/cb_pool.py --n 15 --dry        # 只打印预览
  python smalltools/qmt/cb_pool.py --codes 113050.SH 123138.SZ   # 手工指定
"""
from __future__ import print_function

import argparse
import json
import os
import sys
import time

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

BR = os.path.join(ROOT, "data", "qmt_bridge")
OUT = os.path.join(BR, "cb_request.json")

_SH_PREFIX = ("110", "111", "113", "118")
_SZ_PREFIX = ("123", "127", "128")


def _suffix(code6):
    c = str(code6 or "")[:6]
    if c.startswith(_SH_PREFIX):
        return ".SH"
    if c.startswith(_SZ_PREFIX):
        return ".SZ"
    return ""


def fetch_top(n=20, log=print):
    """东财可转债列表 → 成交额前 n 的完整代码（XXXXXX.SH/SZ）。失败返回 []。"""
    try:
        import requests
    except ImportError:
        log("[cb_pool] 缺少 requests")
        return []
    url = "https://push2.eastmoney.com/api/qt/clist/get"
    params = {"pn": 1, "pz": max(40, n * 2), "po": 1, "np": 1, "fltt": 2, "invt": 2,
              "fid": "f6", "fs": "b:MK0354", "fields": "f12,f14,f6,f3"}
    rows = []
    last_err = ""
    for _try in range(3):
        try:
            r = requests.get(url, params=params, timeout=12,
                             proxies={"http": None, "https": None})
            rows = ((r.json() or {}).get("data") or {}).get("diff") or []
            if rows:
                break
        except Exception as e:  # noqa: BLE001
            last_err = str(e)[:120]
            time.sleep(1.5)
    if not rows:
        log("[cb_pool] 东财接口失败：%s" % (last_err or "空返回"))
        return []
    out = []
    for x in rows:
        c6 = str(x.get("f12") or "")
        sfx = _suffix(c6)
        if len(c6) != 6 or not sfx:
            continue
        out.append({"code": c6 + sfx, "name": str(x.get("f14") or ""),
                    "amount": float(x.get("f6") or 0), "chg": float(x.get("f3") or 0)})
        if len(out) >= n:
            break
    return out


def write(codes, log=print):
    doc = {"codes": list(codes), "n": len(codes), "asof": time.strftime("%Y-%m-%d"),
           "by": "cb_pool", "ts": time.time(),
           "note": "PC→QMT 指定可转债票池，WBO_Meta 下一轮 CB_EXPORT 使用"}
    try:
        os.makedirs(BR, exist_ok=True)
        tmp = OUT + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
        os.replace(tmp, OUT)
        log("[cb_pool] ✓ 已写 %s（%d 只）" % (OUT, len(codes)))
        return OUT
    except Exception as e:  # noqa: BLE001
        log("[cb_pool] 写 cb_request.json 失败：%s" % str(e)[:120])
        return ""


def main():
    ap = argparse.ArgumentParser(description="可转债票池 → cb_request.json")
    ap.add_argument("--n", type=int, default=20, help="取成交额前 N 只（默认 20）")
    ap.add_argument("--dry", action="store_true", help="只预览不写文件")
    ap.add_argument("--codes", nargs="*", help="手工指定完整代码（XXXXXX.SH/SZ）")
    a = ap.parse_args()
    if a.codes:
        codes = [c.strip().upper() for c in a.codes if c.strip()]
        print("[cb_pool] 手工票池 %d 只：%s" % (len(codes), "、".join(codes)))
    else:
        rows = fetch_top(max(1, a.n))
        if not rows:
            print("[cb_pool] 未取到可转债列表（接口不可达）；可改用 --codes 手工指定")
            return 1
        print("[cb_pool] 东财成交额前 %d 只：" % len(rows))
        for x in rows:
            print("  %-10s %-8s 成交额 %.1f亿  涨幅 %+.2f%%"
                  % (x["code"], x["name"], x["amount"] / 1e8, x["chg"]))
        codes = [x["code"] for x in rows]
    if a.dry:
        print("[cb_pool] DRY-RUN，未写文件（去掉 --dry 才写）")
        return 0
    return 0 if write(codes) else 1


if __name__ == "__main__":
    sys.exit(main())
