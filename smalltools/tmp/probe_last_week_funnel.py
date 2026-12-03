# -*- coding: utf-8 -*-
"""临时探针：上周（2026-10-19~23）短线链能不能选到 端侧AI / 物理AI 票。"""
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

import io
import json
import os
import sys

ROOT = _ROOT
for p in (_TOOLS, os.path.join(_ROOT, "app", "src", "main", "assets", "usecases")):
    if p not in sys.path:
        sys.path.insert(0, p)

from kline.kline_store import load_store      # noqa: E402
import usecase_pipeline as up            # noqa: E402

DAYS = ["2026-10-19", "2026-10-20", "2026-10-21", "2026-10-22", "2026-10-23"]
IN_STORE = {"sz002050": "三花智控", "sh601689": "拓普集团",
            "sh688017": "绿的谐波", "sh603728": "鸣志电器"}
MISSING = {"sh601100": "恒立液压", "sh603893": "瑞芯微", "sz300458": "全志科技",
           "sh688099": "晶晨股份", "sh688608": "恒玄科技", "sh688018": "乐鑫科技"}


_CODE_RE = None


def codes_of(out):
    """从任意节点输出里抽代码集合（含纯字符串代码列表）。"""
    global _CODE_RE
    if _CODE_RE is None:
        import re
        _CODE_RE = re.compile(r"^(sh|sz|bj)\d{6}$")
    s = set()

    def walk(o, depth=0):
        if depth > 4 or o is None:
            return
        if isinstance(o, str):
            v = o.strip().lower()
            if _CODE_RE.match(v):
                s.add(v)
        elif isinstance(o, dict):
            for k in ("secid", "code", "symbol"):
                v = o.get(k)
                if isinstance(v, str):
                    walk(v, depth + 1)
            for v in o.values():
                walk(v, depth + 1)
        elif isinstance(o, (list, tuple, set)):
            for v in o:
                walk(v, depth + 1)
    walk(out)
    return s


def cnt(out):
    if out is None:
        return 0
    if isinstance(out, (list, tuple)):
        return len(out)
    if isinstance(out, dict):
        for k in ("picks", "rows", "items", "out"):
            if isinstance(out.get(k), list):
                return len(out[k])
        return len(out)
    return 1


def main():
    cache = load_store()
    print("宇宙 %d 只；不在库里：%s" % (len(cache), "、".join(
        "%s(%s)" % (v, k) for k, v in MISSING.items() if k not in cache)))
    for d in DAYS:
        common = up.UseCaseRunner("common", cache=cache, asof=d, period="short").run(with_stages=True)
        seed = {k: v for k, v in (common.get("stages") or {}).items() if v is not None}
        res = up.UseCaseRunner("short_term_period", cache=cache, asof=d, period="short",
                               seed_stage_outputs=seed).run(with_stages=True)
        st = res.get("stages") or {}
        orders = res.get("orders") or []
        print("\n=== %s  direction=%s  订单=%d  notes=%d" % (
            d, res.get("direction"), len(orders), len(res.get("notes") or [])))
        print("    订单: %s" % ("、".join("%s %s" % (o.get("name"), o.get("secid")) for o in orders) or "无"))
        print("    节点漏斗: %s" % " → ".join("%s=%d" % (k, cnt(v)) for k, v in st.items()
                                        if cnt(v) > 0 and not k.startswith("n_limit")))
        # 目标票最深到哪个节点
        for code, name in IN_STORE.items():
            reached = [k for k, v in st.items() if code in codes_of(v)]
            print("    %-6s %-5s 最深节点=%s" % (name, code, reached[-1] if reached else "❌ 一个节点都没进"))


if __name__ == "__main__":
    main()
