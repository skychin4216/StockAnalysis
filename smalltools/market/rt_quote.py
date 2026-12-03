# -*- coding: utf-8 -*-
"""实时行情（腾讯 qt.gtimg.cn）批量抓取 —— 永远取最新价，不读 kline 缓存昨收。

用途：
 ① agent「看看某只票」一律走实时，替换旧的 kline_store 查价（避免拿到昨收当现价）；
 ② 做T 区间位置守卫(range_context) 传实时 current，修正破位误判。
用法（agent 路由）：
  python -c "from smalltools._rt_quote import rt_quote; import json; print(json.dumps(rt_quote(['sz002281']), ensure_ascii=False, indent=2))"
支持 6 位代码或 sh/sz/bj 前缀；返回 {归一代码: {name,price,pre_close,open,high,low,chg_pct,time}}。
"""
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import re

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)


def _norm(code):
    c = code.strip().lower()
    if c.startswith(("sh", "sz", "bj")) and len(c) >= 8:
        return c
    if len(c) == 6 and c.isdigit():
        return ("sh" if c[0] in "69" else "sz" if c[0] in "03"
                else "bj" if c[0] in "48" else "sh") + c
    return c


def _parse_line(line):
    if "=" not in line:
        return None, None
    code = line.split("=")[0].replace("v_", "").strip()
    m = re.search(r'="([^"]*)"', line)
    if not m:
        return code, None
    f = m.group(1).split("~")
    try:
        return code, {
            "name": f[1],
            "price": float(f[3]),
            "pre_close": float(f[4]),
            "open": float(f[5]),
            "volume": float(f[6]) if len(f) > 6 and f[6] else 0.0,      # 成交量(手，当日累计)
            "amount": float(f[37 - 1]) if len(f) > 36 and f[36] else 0.0,  # 成交额(万元)
            "high": float(f[33]) if len(f) > 33 else 0.0,
            "low": float(f[34]) if len(f) > 34 else 0.0,
            "turnover": float(f[37]) if len(f) > 37 and f[37] else 0.0,    # 换手率%
            "chg_pct": float(f[32]) if len(f) > 32 and f[32] else 0.0,
            "time": f[30] if len(f) > 30 else "",
            # 2026-11-18 审查修：腾讯 PB 下标统一为 f[46]（与 APK TencentStockSource:131、
            # sector_quote.py:88、holdings_flow_daemon.py:263 一致）；旧版 f[43] 取错字段，
            # 导致 _dividend_watch 派息率排序异常。
            "pe": float(f[39]) if len(f) > 39 and f[39] else 0.0,
            "pb": float(f[46]) if len(f) > 46 and f[46] else 0.0,
        }
    except (ValueError, IndexError):
        return code, None


def rt_quote(codes):
    """codes: 6 位或 sh/sz/bj 前缀。返回 {归一代码: {...实时字段...}}。"""
    import requests
    from ingest.data_mode import check_live
    check_live("tencent")
    if isinstance(codes, str):
        codes = [codes]
    codes = [c for c in (codes or []) if c]
    if not codes:
        return {}
    norm = [_norm(c) for c in codes]
    url = "https://qt.gtimg.cn/q=" + ",".join(norm)
    try:
        r = requests.get(url, timeout=10, headers={
            "User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"})
        r.encoding = "gbk"
    except Exception as e:
        return {"_err": str(e)}
    out = {}
    for line in r.text.strip().split(";"):
        line = line.strip()
        if not line:
            continue
        code, d = _parse_line(line)
        if code and d:
            out[code] = d
    return out


if __name__ == "__main__":
    import json
    print(json.dumps(rt_quote(sys.argv[1:]), ensure_ascii=False, indent=2))
