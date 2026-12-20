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


def is_main_board(code):
    """主板判定（**全仓唯一来源**；与 APK `util/BoardUtils.isMainBoard` 同式）。

    2026-12-13 用户口径：「创业板 300 / 301 开头的票我不能买」。
    此前多处私有实现写成 `not code.startswith(('sz300','sz301','sh688','bj'))`，
    传**裸六位码**（300750）时前缀匹配不到 → 直接被当主板放行。这里统一先归一化再判：

      主板 = 排除 创业板(300/301)、科创板(688/689)、北交所(bj 前缀 或 43/83/87/92 开头)
             B 股(sh900 / sz200)、指数(sh000 / sz399)
      入参兼容 sz300750 / sh688981 / 300750 三种写法
    """
    c = str(code or "").strip().lower()
    if not c:
        return False
    if c.startswith("bj"):
        return False
    if "." in c:
        # QMT 格式 600519.SH / 000001.SH(指数) / 900901.SH(沪B) / 399006.SZ(指数) / 200011.SZ(深B)
        num, mkt = c.split(".", 1)
        if mkt == "sh" and num[:3] in ("000", "900"):
            return False
        if mkt == "sz" and num[:3] in ("399", "200"):
            return False
        bare = num[-6:]
    else:
        # 带前缀的指数 / B 股先剔掉（裸码 000001 是平安银行，不能误杀）
        if c.startswith(("sh000", "sz399", "sh900", "sz200")):
            return False
        bare = c[-6:] if len(c) >= 6 else c
    if len(bare) < 6:
        return True
    # ETF/LOF/基金（沪 51/56/58，深 15/16/18）不是可下单的个股
    if bare[:2] in ("51", "56", "58", "15", "16", "18"):
        return False
    return not (bare.startswith("300") or bare.startswith("301") or bare.startswith("688")
                or bare.startswith("43") or bare.startswith("83")
                or bare.startswith("87") or bare.startswith("92"))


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
