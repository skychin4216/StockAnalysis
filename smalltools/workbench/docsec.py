# -*- coding: utf-8 -*-
"""手册/文档章节幂等写入工具（2026-11-29）。

背景：报告脚本反复往 `docs/量化统计与算法手册.md` 追加结论，直接 append 会导致
- 同编号章节重复（§143/§144 被跑第二次就变成两份）
- 章节号与已有章节撞号（§144 已被"长线价值链"占用）
- SCRIPTS.md 里同一个脚本条目重复追加

本模块提供：
- `replace_section(doc_path, header, body)`：把以 `header` 开头的那一整节
  （从该 header 行到下一个 `## ` 之前）整体替换为 `body`；不存在则追加到文末。
- `replace_block(path, marker, body)`：把 `marker`（如 `## _xxx.py（...）`）标记的
  整块（到下一个 `## ` 之前）替换为 `body`；不存在则追加。
- `next_section_no(doc_path, prefix="§")`：扫描文档已用的章节号，返回下一个可用号。

约定：文档统一 LF 换行；写入时保持原换行风格（读时按 \n 归一，写回时按原文件）。
"""
import io
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import re

SEC_RE = re.compile(r"^##\s+§(\d+)")


def _read(path):
    raw = io.open(path, "rb").read()
    crlf = b"\r\n" in raw
    txt = raw.decode("utf-8").replace("\r\n", "\n")
    return txt, crlf


def _write(path, txt, crlf):
    out = txt.replace("\n", "\r\n") if crlf else txt
    with io.open(path, "wb") as f:
        f.write(out.encode("utf-8"))


def _block_bounds(lines, start):
    """start 是章节 header 的行号，返回该章节结束（不含）的行号。"""
    i = start + 1
    while i < len(lines) and not lines[i].startswith("## "):
        i += 1
    return i


def replace_section(doc_path, header, body):
    """替换 `header`（例如 '## §143 xxx'）整节；不存在则追加。

    body 传完整章节文本（含 header 行），返回 'replaced' / 'appended'。
    """
    txt, crlf = _read(doc_path)
    lines = txt.split("\n")
    hi = None
    for i, ln in enumerate(lines):
        if ln.startswith(header):
            hi = i
            break
    body_lines = body.rstrip("\n").split("\n")
    if hi is None:
        new_lines = lines
        while new_lines and new_lines[-1].strip() == "":
            new_lines.pop()
        new_lines += [""] + body_lines + [""]
        _write(doc_path, "\n".join(new_lines), crlf)
        return "appended"
    end = _block_bounds(lines, hi)
    new_lines = lines[:hi] + body_lines + [""] + lines[end:]
    _write(doc_path, "\n".join(new_lines), crlf)
    return "replaced"


def replace_block(path, marker, body):
    """替换以 marker 开头的块（到下一个 '## ' 之前）；不存在则追加。"""
    return replace_section(path, marker, body)


def next_section_no(doc_path, start=145):
    """返回文档中未被占用的最小章节号（>= start）。"""
    txt, _ = _read(doc_path)
    used = set()
    for ln in txt.split("\n"):
        m = SEC_RE.match(ln)
        if m:
            used.add(int(m.group(1)))
    n = start
    while n in used:
        n += 1
    return n


def section_exists(doc_path, header):
    txt, _ = _read(doc_path)
    for ln in txt.split("\n"):
        if ln.startswith(header):
            return True
    return False


def set_doc_head(doc_path, old, new):
    """替换文档头部的 '最近更新' 标记（幂等：已含 new 则不动）。"""
    txt, crlf = _read(doc_path)
    if new in txt[:3000]:
        return False
    if old in txt:
        txt = txt.replace(old, new, 1)
        _write(doc_path, txt, crlf)
        return True
    return False


if __name__ == "__main__":
    import sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    doc = os.path.join(root, "docs", "量化统计与算法手册.md")
    print("下一个可用章节号:", next_section_no(doc))
    for h in ["## §143", "## §144", "## §145"]:
        print(h, "exists" if section_exists(doc, h) else "-")
