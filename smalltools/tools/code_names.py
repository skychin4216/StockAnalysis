# -*- coding: utf-8 -*-
"""代码 → 中文名 轻量表生成器（2026-12-08）。

## 为什么需要
exe「技术扫描 → 扫描股票池」的数据来自 `AutoQuant/data/cache/*.csv`，文件名是 `600519_SH.csv`，
没有中文名；旧逻辑把 `_` 后半段当名称 → 整列显示成 "SH"/"SZ"（用户实测「结果没有股票名称」）。
`data/kline_store.json` 里每个代码都带 `name`，但它是 400MB+，UI 里不能直接读。

本脚本从 kline_store 抽一份 `{secid: name}` 的小表（~30KB），exe / APK 侧都按这个读。

## 用法
  python smalltools/tools/code_names.py                  # 重建 data/_code_names.json
  python smalltools/tools/code_names.py --out X.json     # 指定输出
"""
from __future__ import print_function

import argparse
import json
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)                      # smalltools
_ROOT = os.path.dirname(_TOOLS)                      # 仓库根
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

DEFAULT_OUT = os.path.join(_ROOT, "data", "_code_names.json")


def build(out=DEFAULT_OUT, store_path=None):
    path = store_path or os.path.join(_ROOT, "data", "kline_store.json")
    t0 = time.time()
    with open(path, encoding="utf-8") as f:
        store = json.load(f)
    names = {}
    for code, ent in store.items():
        if not isinstance(ent, dict):
            continue
        nm = str(ent.get("name") or "").strip()
        if nm:
            names[code] = nm
            names.setdefault(code[-6:], nm)
    tmp = out + ".tmp"
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(names, f, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(tmp, out)
    print("代码名表：%d 条（secid+裸码）→ %s  %.1fs"
          % (len(names), out, time.time() - t0))
    return names


def main():
    ap = argparse.ArgumentParser(description="生成 代码→中文名 轻量表")
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--store", default=None)
    a = ap.parse_args()
    build(out=a.out, store_path=a.store)


if __name__ == "__main__":
    main()
