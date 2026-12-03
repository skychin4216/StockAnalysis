# -*- coding: utf-8 -*-
"""长线价值闸（2026-11-29）：高股息 × 周期性 × 分红融资比>1 × 不ST。

PC 为单一计算端，APK 镜像 `LongValueGateNode.kt`，两端同阈值、同行业表、同 fail-closed 口径。

⚠️ 口径演进（2026-11-29 晚）：
  v1（已废弃）用 `_dividend_watch.json` 的 94 只手工高息池做判定 ——
     B 相 268 只候选里只能筛出 1 只，宇宙太窄不能上生产。
  v2（本文件）改用**全市场**明细：
     - 分红：`div_market.py` 抓的 data/_div_market_cache.json（每股税前派息 + 当期总股本）
     - 融资：data/_fin_market_cache.json（IPO/定增/配股/可转债募资额）
     - 行业：data/_market_snapshot.json 的东财行业（4600 只覆盖）
     - 行情：ctx.cache 的日线（TTM 股息率 = 近12个月每股派息和 / 当日收盘价）
  TTM 股息率与分红融资比都支持按 asof 重放（回测无未来函数）。

输入：任意 [(code, score)]（或 {"rows":[{"code","score"}]}）
输出：过滤后的 [(code, score)]，写 ctx.stage(node.id) + ctx.stage("long_value_gate")
"""
from __future__ import print_function
import datetime as dt
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
# 2026-12-02：smalltools 子目录重构后，裸名 import（_adj_price 等）需先注册一级子目录
try:
    from util import bootstrap as _bs_path 
    _bs_path.ensure_path()
except Exception:
    pass
DIV_MKT = os.path.join(ROOT, "data", "_div_market_cache.json")
FIN_MKT = os.path.join(ROOT, "data", "_fin_market_cache.json")
SNAPSHOT = os.path.join(ROOT, "data", "_market_snapshot.json")

# 东财行业口径的周期行业（data/_market_snapshot.json 的 industry 共 128 个，这里取 26 个）。
# 建材（水泥/玻璃玻纤/装修建材/非金属材料）单列黑名单：手册 §139.3 实测 1 年 −0.21%/胜率 33.3%。
CYCLICAL_INDUSTRIES = (
    "煤炭开采", "焦炭Ⅱ", "油气开采Ⅱ", "石油", "化学原料", "化学制品", "化纤",
    "化学纤维", "电子化学品Ⅱ", "塑料", "橡胶", "农化制品",
    "普钢", "特钢Ⅱ", "冶钢原料", "小金属", "工业金属", "贵金属", "能源金属",
    "金属新材料", "造纸", "水泥", "玻璃玻纤", "航运港口",
)
# 黑名单：建材系（水泥/玻璃/装修建材/非金属材料）
SECTOR_BLACKLIST = ("装修建材", "非金属材料", "玻璃玻纤", "水泥")
# 保留旧口径的关键词匹配（行业字段缺失时兜底），与 APK CYC_KW 一致
CYCLICAL_KEYWORDS = ("煤炭", "有色", "化工", "石油", "石化", "钢铁", "航运",
                     "水泥", "造纸", "橡胶", "稀有金属", "工业金属", "贵金属", "化学制品")

_CACHE = {}


def _load(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default if default is not None else {}


def _data(path):
    """读缓存文件的 data 段（带进程内缓存，回测同进程多次调用不重复读盘）。"""
    if path in _CACHE:
        return _CACHE[path]
    doc = _load(path, {})
    data = doc.get("data") if isinstance(doc, dict) else None
    if data is None:
        data = doc if isinstance(doc, dict) else {}
    _CACHE[path] = data
    return data


def _pairs(x):
    out = []
    if isinstance(x, dict):
        if isinstance(x.get("rows"), list):
            x = x["rows"]
        elif isinstance(x.get("codes"), list):
            x = x["codes"]
        else:
            return out
    if not isinstance(x, (list, tuple)):
        return out
    for it in x:
        if isinstance(it, (list, tuple)) and len(it) >= 2 and isinstance(it[0], str):
            try:
                out.append((it[0], float(it[1])))
            except (TypeError, ValueError):
                continue
        elif isinstance(it, dict):
            c = str(it.get("code") or it.get("secid") or "")
            if c:
                try:
                    out.append((c, float(it.get("score") or 0.0)))
                except (TypeError, ValueError):
                    out.append((c, 0.0))
        elif isinstance(it, str):
            out.append((it, 0.0))
    return out


def _bare(code):
    return str(code or "")[-6:]


def _snapshot():
    """{裸码: {name, industry}}（_market_snapshot.json，4600 只覆盖）。"""
    if "snap" in _CACHE:
        return _CACHE["snap"]
    snap = _load(SNAPSHOT, {})
    out = {}
    for full, info in (snap or {}).items():
        if not isinstance(info, dict):
            continue
        out[str(full)[-6:]] = {"name": str(info.get("name") or ""),
                               "industry": str(info.get("industry") or "")}
    _CACHE["snap"] = out
    return out


def _is_cyclical(sector):
    if not sector:
        return False
    if sector in CYCLICAL_INDUSTRIES:
        return True
    return any(k in sector for k in CYCLICAL_KEYWORDS)


def _blacklisted(sector):
    return bool(sector) and any(k in sector for k in SECTOR_BLACKLIST)


def _ttm_dps(bare, asof):
    """近 12 个月每股税前派息和（asof 之前）。无记录返回 (0.0, 0)。

    ⚠ 2026-11-29 两处修：
      ① `asof=None` 时原实现**不设窗口下界**，把该票**全部历史**派息加起来
         （神华 → 23.67 元/股，是真实 TTM 2.01 的 12 倍）→ 闸门/价值表股息率全部虚高。
         现在 asof 为空时取「最新可用交易日」作基准，仍按 12 个月窗口算。
      ② 只统计**已除权**的记录：东财 `EX_DIVIDEND_DATE` 对「预案已公告、尚未除权」
         的方案也预填了未来日期（实测 2026-11-30 之后有 28 条），
         计入会把未到账的派息算进 TTM。
    """
    recs = _data(DIV_MKT).get(bare) or []
    if not recs:
        return 0.0, 0
    if not asof:
        asof = _latest_div_date()
    asof = str(asof)
    lo = _year_ago(asof)
    sel = [r for r in recs if lo <= str(r[0]) <= asof]
    dps = sum(float(r[1]) for r in sel)
    years = len({str(r[0])[:4] for r in sel})
    return dps, years


def _latest_div_date():
    """全市场最新的（已发生）除权日，作为 asof=None 时的基准。

    取**各票最新除权日的中位数**附近的全局最新值：直接取 max 会被个别
    提前公告的 2026-12 预案（未除权）带偏，故用「≤ 今天 的最大除权日」。
    """
    if "latest_div" in _CACHE:
        return _CACHE["latest_div"]
    today = dt.date.today().isoformat()
    best = ""
    for recs in (_data(DIV_MKT) or {}).values():
        for r in recs:
            d = str(r[0])
            if d <= today and d > best:
                best = d
    _CACHE["latest_div"] = best or today
    return _CACHE["latest_div"]


def _year_ago(asof):
    """asof 的去年同月同日（YYYY-MM-DD → YYYY-1-MM-DD）。

    ⚠ 2026-11-29 修 bug：原实现 `"%04d-%s" % (int(asof[:4]) - 1, asof[4:])`
    把 `asof[4:]`（"11-27"，**带连字符**）当月日拼进去 → 产出 `"2025--11-27"`
    这种非法日期串。字符串比较下它小于所有 "2025-xx-xx" → TTM 窗口下界失效，
    多算了一整年派息（神华 TTM 从 2.01 被算成 5.25，股息率 3.95% → 10.32%，
    直接把高息票的错误地推进闸门）。
    """
    y = int(asof[:4])
    mmdd = asof[5:]          # 只取 "MM-DD"，跳过第 5 位的分隔符
    return "%04d-%s" % (y - 1, mmdd)


def _ratio_at(bare, asof):
    """分红融资比 = Σ现金分红 / Σ股权融资（asof 之前）。返回 (ratio, status)。"""
    divs = _data(DIV_MKT).get(bare) or []
    fins = _data(FIN_MKT).get(bare) or []
    if not divs or not fins:
        return None, "unknown"
    dc = 0.0
    for d, dps, shares in divs:
        if asof and d > asof:
            continue
        dc += dps * (shares or 0.0)
    fc = 0.0
    for d, amt, _kind in fins:
        if asof and d > asof:
            continue
        fc += float(amt) * 1e8
    if fc <= 0 or dc <= 0:
        return None, "unknown"
    return dc / fc, "ok"


def _price_at(ctx, code, asof):
    """asof 当日**真实价（未复权）**，用作股息率分母。

    ⚠ 2026-11-29 口径修正（两轮）：
      v1 以为 `kline_store` 历史段是加法复权 → 用 `_adj_price.true_price()` 还原；
      v2 实测：store 抄的是腾讯**坏掉的 qfq**（600188 在 2021-03-24 出现 -0.16 元、
         2012-2026 共 306 根假跳变），已由 `_kline_rebuild.py` 用腾讯 **raw（不复权）**
         全量重建为连续前复权序列。
      现在 store 里是**连续前复权价**，跨除权日可比；但**股息率分母必须是真实价**
      （每股派息是面值金额，除以复权价会把股息率放大数倍）。
      → 优先取 raw 缓存的真实价；raw 缺失时用「前复权价 ÷ 复权系数」换算；
         两者都拿不到才回退到前复权价。
      APK 端 `daily_snapshot` 存的就是未复权真实价 → 两端口径一致。
    """
    cache = getattr(ctx, "cache", None) or {}
    ent = cache.get(code) or cache.get("sh" + _bare(code)) or cache.get("sz" + _bare(code))
    snaps = (ent or {}).get("snaps") or []
    if asof:
        snaps = [s for s in snaps if str(s.get("date") or "") <= asof]
    if not snaps:
        return 0.0
    last = snaps[-1]
    date = str(last.get("date") or "")
    qcf = float(last.get("close") or 0)
    if qcf <= 0:
        return 0.0
    try:
        from fund_etf import adj_price as _adj_price
        # ① 最准：raw 缓存里的真实价
        rp = float(_adj_price.raw_price(code, date) or 0)
        if rp > 0:
            return rp
        # ② 换算：前复权价 ÷ 该日之后的复权系数
        tp = float(_adj_price.true_price(code, qcf, date) or 0)
        if tp > 0:
            return tp
    except Exception:  # noqa: BLE001
        pass
    return qcf


def long_value_gate(ctx, node, inputs):
    cfg = node.config or {}
    src = cfg.get("sourceNode") or "n_screen"
    min_yield = float(cfg.get("minDivYield") or 4.0)
    min_ratio = float(cfg.get("minDivFinRatio") or 1.0)
    cyclical_only = str(cfg.get("cyclicalOnly") or "true").lower() != "false"
    blacklist = {x.strip() for x in str(cfg.get("sectorBlacklist") or "").split(",") if x.strip()}
    cand = _pairs(ctx.get(src) if ctx.get(src) is not None else inputs)
    if not cand:
        ctx.notes.append("[long_value_gate] 上游 %s 无候选" % src)
        return []

    div_mkt = _data(DIV_MKT)
    if not div_mkt:
        ctx.notes.append("[long_value_gate] 全市场分红明细缺失 → fail-closed，长线本轮空仓")
        return []
    ind = _snapshot()
    asof = getattr(ctx, "asof", None)

    kept, drop = [], {"yield": 0, "ratio": 0, "cycle": 0, "st": 0, "data": 0}
    for code, score in cand:
        bare = _bare(code)
        meta = ind.get(bare) or {}
        sector = meta.get("industry") or ""
        name = meta.get("name") or ""
        if "ST" in name.upper() or "退" in name:
            drop["st"] += 1
            continue
        dps, years = _ttm_dps(bare, asof)
        if dps <= 0:
            drop["data"] += 1
            continue
        px = _price_at(ctx, code, asof)
        if px <= 0:
            drop["data"] += 1
            continue
        dy = dps / px * 100.0
        if dy < min_yield:
            drop["yield"] += 1
            continue
        ratio, status = _ratio_at(bare, asof)
        if status != "ok" or ratio is None or ratio <= min_ratio:
            drop["ratio"] += 1
            continue
        if cyclical_only and not _is_cyclical(sector):
            drop["cycle"] += 1
            continue
        if blacklist and _blacklisted(sector):
            drop["cycle"] += 1
            continue
        kept.append((code, score))
    kept.sort(key=lambda x: -x[1])
    ctx.notes.append("[long_value_gate] %s 入=%d 出=%d（股息不足-%d 融资比不过-%d "
                     "非周期/黑名单-%d 无分红数据-%d ST-%d）"
                     % (src, len(cand), len(kept), drop["yield"], drop["ratio"],
                        drop["cycle"], drop["data"], drop["st"]))
    ctx.stage(node.id, kept)
    ctx.stage("long_value_gate", kept)
    return kept
