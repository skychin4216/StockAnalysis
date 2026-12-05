# -*- coding: utf-8 -*-
"""股票池来源统一入口（2026-09-16，用户 2026-09-16 反馈）。

背景：回测引擎 `backtest_selection.run_backtest` 此前只接 `hot_sector_config`
硬编码的 ETF 重仓+机构池（291 只主板龙头）。新建 `cybc_pool.py`（双创核心池
433 只）后，exe 回测看不到新池。本模块把两个池合并成统一字典接口，供
backtest_selection.run_backtest / APK usecase_pipeline 选择。

支持来源（pool_source）：
- "leaders": 旧 hot_sector_config（默认，向后兼容）
- "cybc"   : 新 _cybc_pool.json（双创核心池）
- "union"  : 两者去重并集（按代码）
- 文件存在性保护：_cybc_pool.json 不存在 → cybc/union 自动降级为 leaders
"""
import json
import os


HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                 # AutoQuant/
PROJECT_ROOT = os.path.dirname(ROOT)          # StockAnalysis/
LEADERS_FILE = os.path.join(PROJECT_ROOT, "data", "picks", "_cybc_pool.json")

POOL_LABELS = {
    "leaders": "旧池（ETF重仓+机构 主板龙头，~291只）",
    "cybc":    "新池（双创核心 300/688，~433只）",
    "union":   "并集（去重）",
}


def _norm(code):
    """统一代码为 cache 标准 secid（sh601969 / sz300773）。

    hot_sector_config: '601969.SH' / '002176.SZ'
    _cybc_pool.json:   '300773'     / '688981'
    fetch_universe 内部走 screen_smalltools.load_cache 的 cache key。
    """
    if not code:
        return ""
    c = str(code).strip()
    if "." in c:                            # 600969.SH / 002176.SZ
        c = c.split(".")[0]
    if len(c) >= 2 and c[:2] in ("sh", "sz", "bj"):   # 已经是 secid
        return c
    # A 股沪深归类：6 开头沪市（含 60x/688/689），其它深市
    prefix = "sh" if c.startswith("6") else "sz"
    return prefix + c


def _cybc_dict():
    """读 _cybc_pool.json → {secid: {name, sector, sub_sector, mcap, pe}}。

    sector/sub_sector 用东财行业（f100）的二级分类（如"元件"/"电池"/"半导体"）。
    文件缺失/损坏返回空 dict，由调用方降级。
    """
    if not os.path.isfile(LEADERS_FILE):
        return {}
    try:
        d = json.load(open(LEADERS_FILE, encoding="utf-8"))
        pool = d.get("pool") or []
        out = {}
        for p in pool:
            code = _norm(p.get("code"))
            if not code or not code[2:].isdigit():
                continue
            ind = p.get("industry") or ""
            out[code] = {
                "name": p.get("name", ""),
                "sector": ind,
                "sub_sector": ind,
                "sub_sector_desc": ind,
                "exchange": "创业板" if code.startswith(("sz300", "sz301"))
                            else "科创板" if code.startswith(("sh688", "sh689"))
                            else "主板",
                "mcap": p.get("mcap"),
                "pe": p.get("pe"),
                "score": p.get("score"),
                "core": p.get("core", False),
                "_src": "cybc",
            }
        return out
    except (OSError, ValueError):
        return {}


def _leaders_dict():
    """旧 hot_sector_config 池 → {secid: {...}}。"""
    from ui.hot_sector_config import get_all_leaders  # 延迟导入避免循环
    out = {}
    for code, info in get_all_leaders().items():
        secid = _norm(code)
        if not secid or not secid[2:].isdigit():
            continue
        info2 = dict(info)
        info2["_src"] = "leaders"
        out[secid] = info2
    return out


def resolve_pool(source="leaders"):
    """按 source 返回统一字典 {code: meta}。

    cybc/union 当 _cybc_pool.json 不存在时自动降级为 leaders，
    并打 warning，便于 PC 端尚未跑池构建时仍可用。
    """
    s = (source or "leaders").lower()
    if s == "cybc":
        cy = _cybc_dict()
        return cy if cy else _leaders_dict()
    if s == "union":
        cy = _cybc_dict()
        ld = _leaders_dict()
        merged = dict(ld)
        merged.update({k: v for k, v in cy.items() if k not in merged})
        return merged if merged else _leaders_dict()
    return _leaders_dict()


def pool_summary(source="leaders"):
    """UI 展示用：返回 (n_pool, label)。"""
    d = resolve_pool(source)
    return len(d), POOL_LABELS.get(source, source)

def name_of(code, default=None):
    """2026-12-05：与 APK CandidatePool.nameOf 对齐 —— 备选池缺名时回落 kline_store 名称。"""
    try:
        names = _load().get("names") or {}
    except Exception:  # noqa: BLE001
        names = {}
    n = names.get(code) or names.get(str(code)[-6:])
    if n:
        return n
    try:
        from kline import kline_store as K
        st = K.load_store()
        c = code if len(code) > 6 else ("sh" if str(code).startswith("6") else "sz") + str(code)
        nm = (st.get(c) or {}).get("name")
        if nm and nm != c[-6:]:
            return nm
    except Exception:  # noqa: BLE001
        pass
    return default or str(code)
