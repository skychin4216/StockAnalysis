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


def is_index(code):
    """指数判定（sh000xxx / sz399xxx / 000001.SH / 399006.SZ；裸码 000001 = 平安银行，非指数）。"""
    c = str(code or "").strip().lower()
    if not c:
        return False
    if "." in c:
        num, mkt = c.split(".", 1)
        return (mkt == "sh" and num[:3] == "000") or (mkt == "sz" and num[:3] == "399")
    return c.startswith(("sh000", "sz399"))


def is_etf(code):
    """ETF/LOF/基金判定（沪 51/56/58、深 15/16/18；与 APK BoardUtils.isEtf 同式）。

    2026-12-19：ETF 无个股 PE/PB 基本面口径（持仓监控不得报「亏损/破净/高估值」误报），
    且用户口径「ETF 已持仓无论如何保留一手（100股）」。
    """
    c = str(code or "").strip().lower()
    if not c:
        return False
    if "." in c:
        bare = c.split(".", 1)[0][-6:]
    else:
        x = c[-6:] if len(c) >= 6 else c
        bare = x[-6:]
    if len(bare) < 6:
        return False
    return bare[:2] in ("51", "56", "58", "15", "16", "18")


SH_MAIN_PREFIX = ("600", "601", "603", "605")
SZ_MAIN_PREFIX = ("000", "001", "002", "003")


def is_main_board(code):
    """沪深主板**股票**判定（**全仓唯一来源**；与 APK `BoardUtils.isMainBoard` / QMT `_is_main_board` 同式）。

    2026-12-24 用户定稿：「主板就是只上证、深圳两个股票，指数是指数，ETF 是 ETF，
    三者不需要交叉，也没有必要交叉」——本函数只认主板股票，无交叉开关：
      · 沪主板 600/601/603/605，深主板 000/001/002/003；
      · 指数（is_index）、ETF（is_etf）、双创(300/301/688/689)、北交、B 股一律 False。
    裸码 000001 = 平安银行（True），000001.SH = 上证指数（False）。
    下单端「可买」判据用 `is_buyable()` = `is_main_board() or is_etf()`。
    """
    c = str(code or "").strip().lower()
    if not c:
        return False
    market, bare = "", ""
    if "." in c:
        num, market = c.split(".", 1)
        bare = num[-6:]
    elif len(c) >= 8 and c[:2] in ("sh", "sz", "bj"):
        market, bare = c[:2], c[-6:]
    else:
        bare = c[-6:] if len(c) >= 6 else c
    if len(bare) != 6 or is_index(c) or is_etf(c):
        return False
    if market == "sh":
        return bare.startswith(SH_MAIN_PREFIX)
    if market == "sz":
        return bare.startswith(SZ_MAIN_PREFIX)
    if market == "bj":
        return False
    return bare.startswith(SH_MAIN_PREFIX + SZ_MAIN_PREFIX)


def is_buyable(code):
    """可买品种（主板股票 + ETF；买不了双创/北交/指数/B股）。

    用户口径：「能买主板的人可以买 ETF，但是买不了双创」。
    可转债另有独立白名单 `core/qmt/WBO.py::_is_convertible_bond`。
    """
    return is_main_board(code) or is_etf(code)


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
