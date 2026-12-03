# -*- coding: utf-8 -*-
"""把 PC 板块映射 `data/board_index.json` 同步到 APK assets（单一事实源）。

`board_index.json` = 102 行业 + 18 概念 + 20 子行业 → 成分股列表，
是「搜索板块名 → 成分股」的唯一数据源：

  - PC / exe：`AutoQuant/ui/board_search.py` 直接读 `data/board_index.json`
  - APK：`app/.../util/BoardIndex.kt` 读 `assets/data/board_index.json`（本脚本产出的精简副本）

2026-11-12 起因「输入 消费 / 消费电子 / 光 / 光通信 搜不到板块」而建立两端共用。
PC 侧板块映射更新后必须跑一次本脚本，否则 APK 会拿旧板块表。

用法：
    python smalltools/sync_board_index.py            # 同步并打印统计
    python smalltools/sync_board_index.py --check    # 只校验是否一致（CI / 自检）
"""

from __future__ import annotations

# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import argparse
import json
import os
import sys

ROOT = _ROOT
SRC = os.path.join(ROOT, "data", "board_index.json")
DST = os.path.join(ROOT, "app", "src", "main", "assets", "data", "board_index.json")
GROUPS = ("industry", "concept", "subindustry")


def slim(doc):
    return {k: doc.get(k, {}) for k in ("asof",) + GROUPS}


def main():
    ap = argparse.ArgumentParser(description="PC 板块映射 → APK assets 同步")
    ap.add_argument("--check", action="store_true", help="只比对，不写盘")
    a = ap.parse_args()
    if not os.path.isfile(SRC):
        print("源缺失：%s" % SRC)
        return 1
    with open(SRC, encoding="utf-8") as f:
        doc = slim(json.load(f))
    body = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
    sectors = sum(len(doc.get(g) or {}) for g in GROUPS)
    same = False
    if os.path.isfile(DST):
        with open(DST, encoding="utf-8") as f:
            same = json.load(f) == doc
    if a.check:
        print("%s | 板块 %d | APK assets %s" %
              ("一致" if same else "需同步", sectors, os.path.relpath(DST, ROOT)))
        return 0 if same else 2
    os.makedirs(os.path.dirname(DST), exist_ok=True)
    with open(DST, "w", encoding="utf-8") as f:
        f.write(body)
    print("已同步 %s（板块 %d / %d 字节 / %s）" %
          (os.path.relpath(DST, ROOT), sectors, len(body.encode("utf-8")),
           "内容未变" if same else "已更新"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
