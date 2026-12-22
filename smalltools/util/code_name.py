# -*- coding: utf-8 -*-
"""股票代码 → 中文名 的**单一事实源**（2026-12-13）。

## 为什么需要（用户实测「exe UI 很多股票名称显示成代码」）

数据源头 `data/kline_store.json` 是干净的（856 只 name 全部非空、无一个等于代码），
但下游 21 处各自写 `"name": x.get("name") or code` 兜底，一旦上游数据不带 name，
就把代码当名字显示；`data/code_names.json` 旧版还有 11 处裸码冲突
（`000001` 被上证指数抢占 → 平安银行显示成「上证指数」）。

本模块提供统一入口 `resolve_name()`：
  · **校验**：name 等于代码/裸码/纯数字一律视为缺失（堵死所有污染入口）；
  · **查表优先级**：调用方传入 name → 完整 secid 名表 → kline_store 按票分片 → 裸码名表；
  · **缓存**：轻量名表 lru_cache 一次加载（47KB），按票查询 lru_cache；
  · **绝不全量**：需要 kline_store 时走 `load_store_for([code], bars=2)`，不解析 400MB。

## 用法

```python
from util.code_name import resolve_name

name = resolve_name(code)                       # code 可为 sh600519 / 600519 / 600519.SH
name = resolve_name(code, fallback=row.get("name"))   # 上游 name 优先（会校验）
name = resolve_name(code, fallback_store=store)       # 调用方已加载 store，零成本
```

禁止再在新代码里写 `name = x.get("name") or code` —— 一律走本函数。
"""
from __future__ import print_function

import json
import os
import sys
from functools import lru_cache

_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    from util import bootstrap as _bootstrap
    _ROOT = _bootstrap.repo_root()
except Exception:  # noqa: BLE001
    pass

NAMES_JSON = os.path.join(_ROOT, "data", "code_names.json")

# 已知更名/歧义覆盖（移植自 APK StockNameFix.OVERRIDES 的关键项）
# 优先级最高，防止上游数据错名。
OVERRIDES = {
    "sz000001": "平安银行",    # sh000001=上证指数，不能按裸码覆盖
    "sz000688": "国城矿业",    # sh000688=科创50
    "sh601328": "交通银行",
}


def _valid(nm, code):
    """name 有效性：非空、不等于代码/裸码/带后缀码、非纯数字。"""
    nm = str(nm or "").strip()
    if not nm:
        return False
    c = str(code or "").strip()
    bare = c[-6:] if len(c) >= 6 else c
    # 排除各种代码写法本身（600519 / sh600519 / 600519.SH / 600519_SZ）
    if nm == c or nm == bare or nm.isdigit():
        return False
    nm_digits = "".join(ch for ch in nm if ch.isdigit())
    if nm_digits == bare and len(nm) <= 12:
        return False
    return True


def to_secid(code):
    """各种写法 → sh/sz/bj + 6 位；失败返回原样小写。"""
    s = str(code or "").strip().lower()
    # 已有 sh/sz/bj 前缀 → 保留原前缀（sh000001 是上证指数，不能改判成 sz000001！）
    if len(s) == 8 and s[:2] in ("sh", "sz", "bj") and s[2:].isdigit():
        return s
    d = "".join(ch for ch in s if ch.isdigit())[-6:]
    if len(d) != 6:
        return s
    if d[0] in ("6", "5", "9"):
        return "sh" + d
    if d[0] in ("0", "3"):
        return "sz" + d
    if d[0] in ("4", "8"):
        return "bj" + d
    return s


@lru_cache(maxsize=1)
def _table():
    """轻量名表（data/code_names.json，_lru 一次加载）。"""
    try:
        with open(NAMES_JSON, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


@lru_cache(maxsize=8192)
def _resolve_cached(code, fallback, use_store, strict):
    """内部纯函数（code 已归一到 secid），可缓存。"""
    secid = to_secid(code)
    bare = secid[-6:] if len(secid) >= 6 else secid

    # 0) 覆盖表（**必须按完整 secid**，否则 sh000001 上证指数会被 sz000001 覆盖）
    if secid in OVERRIDES:
        return OVERRIDES[secid]

    # 1) 上游传入的 name（校验后优先）
    if _valid(fallback, secid):
        return str(fallback).strip()

    # 2) 完整 secid 查轻量表（先 secid，不先查裸码——这是 11 处冲突的根因）
    nm = _table().get(secid)
    if _valid(nm, secid):
        return str(nm).strip()

    # 3) kline_store 按票分片（权威，且只取 2 根，毫秒级）
    if use_store:
        try:
            from kline.kline_store import load_store_for
            ent = (load_store_for([secid], bars=2) or {}).get(secid) or {}
            nm = ent.get("name") if isinstance(ent, dict) else None
            if _valid(nm, secid):
                return str(nm).strip()
        except Exception:
            pass

    # 4) 裸码兜底（名表已修冲突，最后才用）
    nm = _table().get(bare)
    if _valid(nm, bare):
        return str(nm).strip()

    return "" if strict else (str(code) if code else "")


def resolve_name(code, fallback=None, fallback_store=None, strict=False):
    """返回股票中文名；任何来源都校验，绝不返回代码当名字。

    Args:
        code: secid / 裸码 / 600519.SH 等写法
        fallback: 上游数据自带的 name（优先，但会校验）
        fallback_store: 调用方已加载的 store dict（可选，本版未直接用；
                        保留参数兼容，内部仍走分片以免全量加载）
        strict: True=查不到返回空串；False=返回原 code（用于显示兜底）

    Returns:
        str 中文名（或 strict=False 时的 code）
    """
    if not code:
        return "" if strict else ""
    # fallback_store 若已带该票 name，零成本取用（不进缓存 key，避免 dict 不可哈希）
    if fallback_store and _valid(fallback, code):
        return str(fallback).strip()
    if fallback_store is not None and not fallback:
        secid = to_secid(code)
        try:
            ent = (fallback_store.get(secid) or fallback_store.get(str(code))
                   or fallback_store.get(secid[-6:]) or {})
            nm = ent.get("name") if isinstance(ent, dict) else None
            if _valid(nm, secid):
                return str(nm).strip()
        except Exception:
            pass
    return _resolve_cached(str(code).strip().lower(),
                           str(fallback or ""), True, bool(strict))


def selftest():
    """防复发断言（2026-12-13）：任何一条失败都说明补名链路被污染。"""
    checks = [
        ("sz000001", None, "平安银行"),   # 裸码 000001 曾被引擎指数抢占
        ("sh000001", None, "上证指数"),   # 完整 secid 不能被 sz000001 覆盖
        ("000688", None, "国城矿业"),     # 裸码 000688 曾被科创50抢占
        ("sh510500", None, "中证500ETF南方"),
        ("sh600519", "600519", "贵州茅台"),       # fallback 是代码 → 必须忽略
        ("sh600519", "600519.SH", "贵州茅台"),    # 带后缀代码 → 必须忽略
        ("sz000001", "上证指数", "平安银行"),     # 上游错名 → 覆盖表纠正
        ("300251", "300251", "光线传媒"),         # 裸码→裸码 污染
        ("688347", "688347", "华虹宏力"),
    ]
    bad = []
    for code, fb, want in checks:
        got = resolve_name(code, fallback=fb)
        if want not in got:
            bad.append((code, fb, want, got))
    if bad:
        for x in bad:
            print("FAIL %s fallback=%r want=%s got=%s" % x)
        raise AssertionError("resolve_name selftest 失败 %d 项" % len(bad))
    assert resolve_name("999999", strict=True) == ""
    print("resolve_name selftest: %d/%d 通过" % (len(checks), len(checks)))


if __name__ == "__main__":
    tests = ["sz000001", "sh000001", "000688", "sh510500", "sh600519",
             "300251", "688347", "600519.SH", "999999"]
    for c in tests:
        print("%-12s -> %s" % (c, resolve_name(c)))
    selftest()
