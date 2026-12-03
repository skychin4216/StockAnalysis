# -*- coding: utf-8 -*-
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

import requests
r = requests.get("https://qt.gtimg.cn/q=sh601001", timeout=10,
                 headers={"User-Agent": "Mozilla/5.0"}, proxies={"http": None, "https": None})
r.encoding = "gbk"
f = r.text.strip().split("=", 1)[1].strip().strip('"').split("~")
print("名称", f[1])
print("现价", f[3], "昨收", f[4], "今开", f[5])
print("涨跌", f[31], "涨跌%", f[32])
print("最高", f[33], "最低", f[34])
print("成交量(手)", f[36], "成交额(万)", f[37])
