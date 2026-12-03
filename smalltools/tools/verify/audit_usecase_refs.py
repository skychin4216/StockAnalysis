#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""静态审计：Kotlin 里引用的 usecase 是否都在 assets/usecases 中存在。

防止再出现「调用已删除的独立 usecase（如 sector_ambush_hot / sector_ambush_cyclical）
却因 UseCaseLoader.run 不抛异常、只把错误放进返回的 errors 而静默失败」这类 bug。

用法：
    python smalltools/verify/audit_usecase_refs.py
退出码 0=全部存在；1=存在悬空引用（需修复）。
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
import re
import sys

ROOT = _ROOT
USECASE_DIR = os.path.join(ROOT, "app", "src", "main", "assets", "usecases")
SRC_DIR = os.path.join(ROOT, "app", "src", "main", "java")


def existing_usecases():
    out = set()
    if not os.path.isdir(USECASE_DIR):
        return out
    for fn in os.listdir(USECASE_DIR):
        if fn.endswith("_usecase.xml"):
            out.add(fn[: -len("_usecase.xml")])
    return out


def referenced_usecases():
    # 只抓「紧跟在 run( 后的首个引号串」，避免 re.S 跨行吞到日志模板串
    pats = [
        re.compile(r'UseCaseLoader\s*\.\s*run\(\s*"([^"]+)"', re.S),
        re.compile(r'markSources\(\s*\w+\s*,\s*\w+\s*,\s*"([^"]+)"', re.S),
        re.compile(r'runUsecase\(\s*"([^"]+)"', re.S),
    ]
    refs = set()
    for dp, _, fns in os.walk(SRC_DIR):
        for fn in fns:
            if not fn.endswith(".kt"):
                continue
            with open(os.path.join(dp, fn), encoding="utf-8", errors="ignore") as f:
                txt = f.read()
            for p in pats:
                for m in p.finditer(txt):
                    name = m.group(1)
                    # 跳过 KDoc 注释里的占位符（如 UseCaseLoader.run("<cycle>")）
                    if "<" in name or ">" in name:
                        continue
                    refs.add(name)
    return refs


def main():
    existing = existing_usecases()
    refs = referenced_usecases()
    print("存在的 usecase 数: %d" % len(existing))
    print("Kotlin 引用的 usecase 数: %d" % len(refs))
    if not existing:
        print("警告：未找到 usecase 目录 %s" % USECASE_DIR)
    missing = sorted(r for r in refs if r not in existing)
    if not missing:
        print("✅ 所有引用的 usecase 均存在，无悬空调用。")
        return 0
    print("❌ 以下引用的 usecase 在 assets/usecases 中不存在（悬空调用，会静默失败）：")
    for m in missing:
        print("   - %s" % m)
    return 1


if __name__ == "__main__":
    sys.exit(main())
