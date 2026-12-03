#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 data/kline_store.json 导出全样本代码清单（裸6位），供 APK 抄底扫描池直接读 kline_store 714 只全样本。

APK 端 QuantWorkbenchFragment 会读 filesDir/kline_universe.txt 并入扫描池（见 klineStoreUniverse 逻辑）。
PC 守护应在每次 kline_store 保鲜后重新生成，并把该文件落到 APK 的 filesDir（如 adb push 或由同步通道下发）。

用法：
    python data/kline_universe.py            # 写 data/kline_universe.txt
    python data/kline_universe.py --count    # 仅打印只数
"""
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

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kline.kline_store import load_store

ROOT = _ROOT


def main():
    s = load_store()
    codes = set()
    for code in s.keys():
        bare = code[-6:] if len(code) >= 6 else code
        codes.add(bare)
    if "--count" in sys.argv:
        print("kline_store 全样本只数 = %d" % len(codes))
        return
    out = os.path.join(ROOT, "data", "kline_universe.txt")
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(sorted(codes)))
    print("导出 %d 只到 %s" % (len(codes), out))


if __name__ == "__main__":
    main()
