#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 data/kline_store.json 导出全样本代码清单（裸6位），供 APK 抄底扫描池直接读 kline_store 714 只全样本。

APK 端 QuantWorkbenchFragment 会读 filesDir/kline_universe.txt 并入扫描池（见 klineStoreUniverse 逻辑）。
PC 守护应在每次 kline_store 保鲜后重新生成，并把该文件落到 APK 的 filesDir（如 adb push 或由同步通道下发）。

用法：
    python smalltools/_kline_universe.py            # 写 data/kline_universe.txt
    python smalltools/_kline_universe.py --count    # 仅打印只数
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _kline_store import load_store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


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
