# -*- coding: utf-8 -*-
"""exe 端「股票 / 板块」搜索单一事实源（2026-11-12，与 APK `StockSearch` + `BoardIndex` 同口径）。

背景：APK 侧雷达六个子页此前只按 `code/name` 匹配，输入「消费」「消费电子」「光」
「光通信」这类**板块名**永远无结果。exe 侧同样如此（各 tab 里是
`if q and q not in (name + code).lower()`）。现在两端都读同一份
`data/board_index.json`（PC 是源头，APK assets 是同步副本），把个股所属板块名
当作搜索标签，并显式给出「命中板块」提示。

用法（各 gui tab 统一）：
    from ui import board_search as BS
    BS.matches(q, code, name)          # 单条是否命中
    BS.rank(q, rows, lambda r: [...])  # 相关度排序
    BS.sector_hint(q)                  # "板块：消费电子(10) · ..."
"""
from __future__ import annotations

import json
import os
import sys
import threading

_BY_CODE = {}
_SECTORS = {}
_LOADED = False
_LOCK = threading.Lock()

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _data_dir():
    try:
        from ui.paths import repo_data_dir
        d = repo_data_dir()
        if d and os.path.isdir(d):
            return d
    except Exception:  # noqa: BLE001
        pass
    if getattr(sys, "frozen", False):
        return os.path.join(os.path.dirname(sys.executable), "data")
    return os.path.join(_ROOT, "data")


def _bare(code):
    c = str(code or "")
    for p in ("sh", "sz", "bj"):
        if c.startswith(p):
            return c[len(p):]
    return c[-6:] if len(c) > 6 else c


def _load():
    global _LOADED
    if _LOADED:
        return
    with _LOCK:
        if _LOADED:
            return
        try:
            with open(os.path.join(_data_dir(), "board_index.json"), encoding="utf-8") as f:
                doc = json.load(f)
            for group in ("industry", "concept", "subindustry"):
                for name, codes in (doc.get(group) or {}).items():
                    _SECTORS[name] = list(codes or [])
                    for c in codes or []:
                        c = str(c).strip()
                        if not c:
                            continue
                        _BY_CODE.setdefault(c, set()).add(name)
                        _BY_CODE.setdefault(_bare(c), set()).add(name)
        except Exception:
            pass          # 缺文件时退化为纯 code/name 匹配，不崩
        _LOADED = True


def normalize(s):
    out = []
    for ch in str(s or ""):
        o = ord(ch)
        if o == 0x3000:
            out.append(" ")
        elif 0xFF01 <= o <= 0xFF5E:
            out.append(chr(o - 0xFEE0))
        elif ch.isspace() or ch in "*.-_/":
            continue
        else:
            out.append(ch.lower())
    return "".join(out)


def tags_of(code):
    _load()
    return sorted(_BY_CODE.get(str(code or "")) or _BY_CODE.get(_bare(code)) or ())


def hit_sectors(query):
    q = normalize(query)
    if not q:
        return []
    _load()
    return [n for n in _SECTORS if q in normalize(n)]


def sector_hint(query):
    hits = hit_sectors(query)
    if not hits:
        return ""
    return "板块：" + " · ".join("%s(%d)" % (n, len(_SECTORS[n])) for n in hits[:6])


def matches(query, code, name, *extra_tags):
    """单条是否命中：代码 / 名称 / 板块名 / 附加标签。"""
    q = normalize(query)
    if not q:
        return True
    c, b, n = normalize(code), normalize(_bare(code)), normalize(name)
    if q in (c, b, n) or c.startswith(q) or b.startswith(q) or n.startswith(q):
        return True
    if q in c or q in b or q in n:
        return True
    for t in list(extra_tags) + tags_of(code):
        if q in normalize(t):
            return True
    return False


def rank(query, items, fields):
    """相关度降序（同分保持原顺序）；fields = [code, name, ...]。"""
    q = normalize(query)
    if not q:
        return list(items)
    out = []
    for i, it in enumerate(items):
        f = list(fields(it) or [])
        code = str(f[0] if f else "")
        name = str(f[1] if len(f) > 1 else "")
        c, b, n = normalize(code), normalize(_bare(code)), normalize(name)
        score = 0
        if q in (c, b, n):
            score = 1000
        elif c.startswith(q) or b.startswith(q):
            score = 900 - len(q)
        elif n.startswith(q):
            score = 880 - len(q)
        elif q in n:
            score = 780 - len(q)
        elif q in c or q in b:
            score = 800 - len(q)
        if not score:
            for t in list(f[2:]) + tags_of(code):
                if q in normalize(t):
                    score = 480 - len(q)
                    break
        if score:
            out.append((-score, i, it))
    out.sort(key=lambda x: (x[0], x[1]))
    return [x[2] for x in out]


def stats():
    _load()
    return "sectors=%d tagged=%d" % (len(_SECTORS), len(_BY_CODE))
