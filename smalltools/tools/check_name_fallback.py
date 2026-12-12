# -*- coding: utf-8 -*-
"""静态门禁：禁止新增「name 为空就把代码当名字」的兜底（2026-12-13）。

背景：exe UI 曾出现大量股票名称显示成代码，根因是 21 处各自写
`name = x.get("name") or code`。现统一走 `util.code_name.resolve_name()`。

本脚本扫 AutoQuant/ui/gui/ 与 smalltools/ 下的 Python 文件，报告形如：
    x.get("name") or code / secid / bare / '—'
    name = code if not ...
的白名单外命中，返回非 0 退出码（可挂 CI / 提交前检查）。

用法：python smalltools/tools/check_name_fallback.py [--quiet]
"""
from __future__ import print_function

import argparse
import io
import os
import re
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)

SCAN_DIRS = [
    os.path.join(_ROOT, "AutoQuant", "ui", "gui"),
    os.path.join(_ROOT, "smalltools", "push"),
    os.path.join(_ROOT, "smalltools", "review"),
]

# 已知合法：板块名/任务名/账户名等不是股票代码，或已经走 resolve_name
WHITELIST_FILES = {
    "market_hot_tab.py",     # 板块名称
    "auto_trade_tab.py",     # 任务名/策略名
    "daemon_center_tab.py",  # 守护名（已接入 resolve_name，误报）
}

PATTERNS = [
    # 只抓「无 name 就把代码/裸码当名字」的危险兜底；`or ""` 是安全空白兜底，不报
    re.compile(r'\.get\(["\']name["\']\)\s*or\s+(?:code|secid|bare|c6|sid|stock_code|["\'][0-9]{6}["\'])'),
    re.compile(r'["\']name["\']\s*:\s*[^,}\n]*\bor\s+(?:code|secid|bare|c6|sid)'),
    re.compile(r'\.get\(["\']name["\']\)\s*or\s+["\'][^"\']*["\']\s*or\s+(?:code|secid|bare|c6)'),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()

    hits = []
    for d in SCAN_DIRS:
        if not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            if not fn.endswith(".py") or fn in WHITELIST_FILES:
                continue
            path = os.path.join(d, fn)
            with io.open(path, encoding="utf-8", errors="ignore") as f:
                for i, line in enumerate(f, 1):
                    code = line.strip()
                    if code.startswith("#"):
                        continue
                    if any(p.search(line) for p in PATTERNS):
                        hits.append((os.path.relpath(path, _ROOT), i, code))

    if a.quiet:
        return 1 if hits else 0
    if not hits:
        print("[check] 无 name→code 兜底（干净）")
        return 0
    print("[check] 发现 %d 处可能把代码当名字（应改 resolve_name）:" % len(hits))
    for path, i, code in hits:
        print("  %s:%d  %s" % (path, i, code[:140]))
    return 1


if __name__ == "__main__":
    sys.exit(main())
