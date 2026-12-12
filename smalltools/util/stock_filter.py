# -*- coding: utf-8 -*-
"""ST / 退市票统一过滤器（2026-12-08 用户口径：「无论如何都要过滤 ST 票」）。

## 为什么单独一层
各条链（XML DAG 全池、ETF 成员、抄底缓存、共振埋伏、五段推送）各自取数，ST 过滤散落且缺失：
实测 `kline_store` 里仍有 4 只（*ST泉为/ST人福/*ST景谷/ST亿利），一旦进入 DAG 全池就会被选出来。
这里做单一事实源，所有「选股侧」入口统一调用；**持仓/实仓展示不过滤**（自己的持仓必须能看见）。

## 判定
名称含 `ST` / `退` / `*`（含 `*ST`、`SST`、`退市整理`）。大小写不敏感。
"""
from __future__ import print_function


def is_st_name(name):
    nm = str(name or "").upper()
    if not nm:
        return False
    return any(x in nm for x in ("ST", "退", "*"))


def name_of(secid, store=None):
    """从 store 取名（store 可选，避免重复加载）。"""
    try:
        if store is None:
            from kline.kline_store import load_store
            store = load_store()
        return str((store.get(secid) or {}).get("name") or "")
    except Exception:  # noqa: BLE001
        return ""


def is_st(secid, name=None, store=None):
    if name is None:
        name = name_of(secid, store=store)
    return is_st_name(name)


def split_st(codes, store=None):
    """[(keep, dropped, dropped_names)]；codes 为 secid 列表。"""
    keep, dropped = [], []
    for c in codes or []:
        nm = name_of(c, store=store)
        (dropped if is_st_name(nm) else keep).append(c)
    return keep, dropped


if __name__ == "__main__":
    import sys
    from kline.kline_store import load_store
    st = load_store()
    hits = [(k, v.get("name")) for k, v in st.items()
            if is_st_name((v or {}).get("name"))]
    print("ST/退市票 %d 只：" % len(hits))
    for k, n in hits:
        print("  %s %s" % (k, n))
