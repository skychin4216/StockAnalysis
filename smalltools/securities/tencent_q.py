# -*- coding: utf-8 -*-
"""腾讯 qt.gtimg 实时行情解析（含成交量），供 ETF/个股实时量能计算。
2026-10-09 从 _rt_quote 抽出带 volume/amount 的规范解析，作为统一实时源之一。
注意：_rt_quote 是 agent 面向的最小字段版；本模块是带量的完整版，新增实时量能请走这里。
"""
import re, requests
import os as _os, sys as _sys
import os, sys

_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)


def _norm(code):
    c = code.strip().lower()
    if c.startswith(("sh", "sz", "bj")) and len(c) >= 8:
        return c
    if len(c) == 6 and c.isdigit():
        return ("sh" if c[0] in "69" else "sz" if c[0] in "03"
                else "bj" if c[0] in "48" else "sh") + c
    return c


def tencent_q(codes):
    from ingest.data_mode import check_live
    check_live("tencent")
    if isinstance(codes, str):
        codes = [codes]
    norm = [_norm(c) for c in codes if c]
    if not norm:
        return {}
    url = "https://qt.gtimg.cn/q=" + ",".join(norm)
    try:
        r = requests.get(url, timeout=10,
                         headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"})
        r.encoding = "gbk"
    except Exception as e:
        return {"_err": str(e)}
    out = {}
    for line in r.text.strip().split(";"):
        line = line.strip()
        if "=" not in line:
            continue
        code = line.split("=")[0].replace("v_", "").strip()
        m = re.search(r'="([^"]*)"', line)
        if not m:
            continue
        f = m.group(1).split("~")
        try:
            out[code] = {
                "name": f[1],
                "price": float(f[3]),
                "pre_close": float(f[4]),
                "open": float(f[5]),
                "volume": float(f[6]) if len(f) > 6 and f[6] else 0.0,
                "amount": float(f[7]) if len(f) > 7 and f[7] else 0.0,
                "high": float(f[33]) if len(f) > 33 else 0.0,
                "low": float(f[34]) if len(f) > 34 else 0.0,
                "chg_pct": float(f[32]) if len(f) > 32 and f[32] else 0.0,
                "time": f[30] if len(f) > 30 else "",
            }
        except (ValueError, IndexError):
            pass
    return out


if __name__ == "__main__":
    import json
    print(json.dumps(tencent_q(_sys.argv[1:]), ensure_ascii=False, indent=2))
