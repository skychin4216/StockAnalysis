# -*- coding: utf-8 -*-
"""refer_docs 新文档扫描与台账（2026-11-09 用户需求 #4）。

职责 = 只做「扫描 + 台账登记」这类机械活；内容提取与观点分析由 IDE Agent 完成
（见 .codebuddy/skills/refer-docs-watch/SKILL.md）。

用法：
    python smalltools/refer_docs_watch.py                # 扫描，输出 JSON（new/updated/clean）
    python smalltools/refer_docs_watch.py --mark <文件名>  # 登记已分析（mtime/size 自动读）
    python smalltools/refer_docs_watch.py --list         # 列台账
"""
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

REF_DIR = r"E:\Android\refer_docs"
MARKER = os.path.join(_ROOT,
                      "data", "refer_docs", "_analyzed.json")
EXTS = {".pdf", ".docx", ".doc", ".md", ".txt", ".xlsx", ".pptx"}


def _load_marker():
    try:
        with open(MARKER, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_marker(d):
    os.makedirs(os.path.dirname(MARKER), exist_ok=True)
    with open(MARKER, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)


def _stat(path):
    st = os.stat(path)
    return {"mtime": st.st_mtime, "size": st.st_size}


def scan():
    if not os.path.isdir(REF_DIR):
        return {"error": "refer_docs 目录不存在: %s" % REF_DIR, "new": [], "updated": [], "clean": False}
    marker = _load_marker()
    new, updated = [], []
    for name in sorted(os.listdir(REF_DIR)):
        p = os.path.join(REF_DIR, name)
        if not os.path.isfile(p) or os.path.splitext(name)[1].lower() not in EXTS:
            continue
        cur = _stat(p)
        rec = marker.get(name)
        if rec is None:
            new.append({"name": name, **cur})
        elif abs(float(rec.get("mtime", 0)) - cur["mtime"]) > 1 or int(rec.get("size", 0)) != cur["size"]:
            updated.append({"name": name, **cur})
    return {"new": new, "updated": updated, "clean": not new and not updated}


def mark(name):
    p = os.path.join(REF_DIR, name)
    if not os.path.isfile(p):
        print(json.dumps({"ok": False, "error": "文件不存在: %s" % p}, ensure_ascii=False))
        return 1
    marker = _load_marker()
    import time
    marker[name] = {**_stat(p), "analyzed_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    _save_marker(marker)
    print(json.dumps({"ok": True, "name": name, "marker": MARKER}, ensure_ascii=False))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mark", metavar="FILE", help="登记某文件为已分析")
    ap.add_argument("--list", action="store_true", help="列出台账")
    args = ap.parse_args()
    if args.mark:
        sys.exit(mark(args.mark))
    if args.list:
        print(json.dumps(_load_marker(), ensure_ascii=False, indent=2))
        return
    print(json.dumps(scan(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
