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
    # 2026-12-13 修裸码冲突（原 setdefault 先到先得导致 11 处错名）：
    #   sh000001=上证指数 抢了裸码 000001 → 平安银行显示成「上证指数」；
    #   sz000688=科创50  抢了裸码 000688 → 国城矿业显示成「科创50」；
    #   还有 7 处存成「裸码→裸码」（300251→"300251"）等于没查。
    # 口径：**裸码只给沪深个股（60/00/30/68 开头），指数/ETF 不占裸码**；
    #      同裸码冲突时以个股覆盖指数（后写优先），且 name 等于码一律不写。
    def _valid_nm(nm, code):
        nm = str(nm or "").strip()
        return (nm and nm != code and nm != code[-6:] and not nm.isdigit())

    bare_rank = {}   # bare -> (rank, nm)  rank 越小越优先
    for code, ent in store.items():
        if not isinstance(ent, dict):
            continue
        nm = str(ent.get("name") or "").strip()
        if not _valid_nm(nm, code):
            continue
        names[code] = nm
        bare = code[-6:]
        # 指数(sh000xxx/sz399xxx)、ETF(5/1 开头) 不占裸码
        if code.startswith(("sh000", "sz399")) or bare[0] in ("5", "1"):
            continue
        rank = 0 if code.startswith(("sh60", "sz00", "sz30", "sh68")) else 1
        if bare not in bare_rank or rank < bare_rank[bare][0]:
            bare_rank[bare] = (rank, nm)
    for bare, (_rank, nm) in bare_rank.items():
        names[bare] = nm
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
