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

import re
s = open('e:/Android/alpha-quant-trading-system/output/diagrams/full_architecture.svg', encoding='utf-8').read()
# 第一个 ds_tencent 节点的 text（id=n_ds_tencent_0 是大文本，id=n_ds_tencent 是 id 小文本）
for m in re.finditer(r'<text[^>]*>([^<]+)</text>', s):
    print(m.group(0))
    print('---')
    if m.start() > 4000:
        break