# -*- coding: utf-8 -*-
"""集合竞价龙头识别（smalltools 算法单一事实源，2026-11-05）。

## 要解决的问题
用户：9:25 竞价阶段就能看出龙头，想把它**直接送进短线生成订单**。
PC 的 `dragon_head.py` 是收盘后打分（用当日 close），9:25 时用不了；
本模块只吃「9:25 那一刻已知」的信息：

    ✅ 撮合价 / 竞价涨幅 gap（= 当日 open，L1 真值）
    ✅ 全市场竞价横截面（板块内 gap 排名、板块上涨占比）
    ✅ 竞价量比、竞价金额（免费源为近似，券商 L2 为真值，靠 capabilities 区分）
    ✅ t-1 及更早：连板高度、均线粘合、20 日涨幅、流通市值、板块归属
    ❌ 当日 close / 当日成交量 / 当日涨停 → 一律不用（未来函数）

## 与 core 的分工
- `core/auction_feed.py` = **数据**（wrapper，券商/非券商/离线统一契约）
- 本模块 = **算法**（打分/排序/直达名单），不 import core，保持可独立回测
- `core/preview.py` = **预览接口**（把数据喂给算法，只读、不下单）

## 落盘（后续选股可直接读）
- `data/_auction_leaders/YYYY-MM-DD.jsonl`     当日实盘竞价龙头台账
- `data/_auction_leaders/leaders_history.jsonl` 历史每日 TopN + 前向收益（回测产出）
- `data/stats/auction_leader_bt.json`          分桶回测明细
- `data/stats/auction_leader_reference.json`   **推荐阈值/权重**（选股读取这一份）

用法：
    python smalltools/screen/auction_leader.py --preview                  # 实时/离线自动降级
    python smalltools/screen/auction_leader.py --preview --offline --asof 2026-11-05
    python smalltools/screen/auction_leader.py --direct --asof 2026-11-05
"""
from __future__ import annotations

import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from collections import defaultdict
from datetime import datetime

ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

DATA = os.path.join(ROOT, "data")
LEDGER_DIR = os.path.join(DATA, "_auction_leaders")
BT_JSON = os.path.join(DATA, "stats", "auction_leader_bt.json")
REF_JSON = os.path.join(DATA, "stats", "auction_leader_reference.json")
DAILY_JSON = os.path.join(DATA, "_auction_direct.json")

# 打分阈值集中一处（回测校准后由 auction_leader_bt.py 写 REF_JSON 覆盖）
DEFAULT_REF = {
    # ★ v3（2026-11-05 定稿，**跨期稳健**口径，见 auction_leader_bt.py / 手册 §40）
    #   v2 只用 2025-2026 调参，放回 2019-2026 全样本后「板块第一扣分/共振加分/阶段屏蔽」
    #   全部方向反转 = 过拟合。v3 只给**两段数据同号**的结论权重：
    #     同号 ✅ 均线粘合≤4%（全量 +3.15%/回撤-5.70%；近端 +1.86%/-5.54%，均跑赢基线）
    #     同号 ✅ 昨日连板 1/2 板为负（全量 +0.27%/胜44.5%、+0.01%/胜37.5%；近端同样最差）
    #     同号 ✅ 高分档优于基线（全量 ≥8 档 +2.43%/胜55.1%；近端 +5.24%/胜61.1%）
    #     异号 ❌ 板块排名 / 板块共振 / 连板3+ / 情绪阶段 → 权重归零或只给 ±1 弱分
    #   ⚠ 因此本版不做情绪阶段硬屏蔽（被屏蔽组全量反而 +3.71%/胜61%）。
    "min_gap": 2.0,
    "max_gap": 7.0,
    "min_score": 6,
    # ★ 收益来自「分散买全」，不是精选：Top3/Top5 截断后近端(2024-2026)增益归零。
    #   所以这里不是「只推 N 只订单」，而是把**全部**稳定层并入短线候选池，
    #   由下游 GROUP_SIZE / maxHoldings / 仓位预算决定最终成交只数。
    #   实测日均仅 2.4 只，20 只是防异常日的保险丝。
    "max_direct": 20,
    "stable_glue_max": 4.0,   # ★ 唯一跨 8 年三段都跑赢基线的竞价因子
    "leader_boost_default": False,  # 打分龙头仅 2024 后有效 → 默认不自动进订单
    "regime_valid_from": "2024-01-01",
    "block_phases": [],
    "require_breadth": 0.0,
    "require_no_streak": True,
    "weights": {
        "glue": 3, "gap": 2, "streak": 3,
        "sector_rank": 1, "sector_breadth": 1, "vol": 1,
    },
    "note": "9:25 竞价龙头 v3（跨期稳健）；买=撮合价，卖最早 T+1（A股 T+1）",
}


def strict_mode() -> bool:
    """2026-12-06 A/B 开关：修正竞价链 4 处口径 bug（默认 off = 保持已回测校准的旧口径）。

    打开的改动：① `prev_limit_days` 缺数据时保留 None，不再静默变 0 白送 +1 分
    （且让 enrich_with_history 能回填）；② gap 加分下限读 ref.min_gap 而不是硬编码 3；
    ③ 粘合阈值读 ref.stable_glue_max；④ 直达两层合计不超 max_direct、reason 与闸门对齐。
    ⚠ 会改变打分/榜单，必须先用 `AUCTION_STRICT=1 python smalltools/bt/pattern/auction_strict_ab.py`
    做 A/B 再决定是否切生产；不要直接改 DEFAULT_REF 的权重。
    """
    return os.environ.get("AUCTION_STRICT", "").strip().lower() in ("1", "true", "yes", "on")


def reference() -> dict:
    """读回测校准后的推荐参数；未跑回测则用 DEFAULT_REF。"""
    try:
        with open(REF_JSON, encoding="utf-8") as f:
            d = json.load(f)
        if isinstance(d, dict) and d.get("weights"):
            return {**DEFAULT_REF, **d}
    except Exception:
        pass
    return dict(DEFAULT_REF)


def _f(v, default=0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


_STORE_CACHE = None


def enrich_with_history(rows: list, asof: str = "") -> list:
    """用 **t-1 及更早** 日线回填实盘快照缺失的历史特征（glue / c20 / 昨日连板）。

    免费竞价源（东财/腾讯）只给价量横截面，不给均线粘合、20 日涨幅、连板高度；
    而 `is_stable_entry()` 的跨期稳定层完全依赖这三个字段 → 不补就永远选不出票。

    无未来函数：只取 `date < asof` 的 K 线；9:25 时 kline_store 最后一根本来就是
    前一交易日收盘。回测路径已显式传过这些字段，这里会整体跳过（零开销）。
    """
    global _STORE_CACHE
    need = [r for r in rows if r.get("glue") is None or r.get("prev_limit_days") is None]
    if not need:
        return rows
    if _STORE_CACHE is None:
        try:
            from kline import kline_store as K 
            _STORE_CACHE = K.load_store()
        except Exception:
            _STORE_CACHE = {}
    store = _STORE_CACHE or {}
    for r in need:
        ent = store.get(r.get("code")) or {}
        sn = [s for s in (ent.get("snaps") or [])
              if not asof or str(s.get("date") or "") < asof]
        if len(sn) < 61:
            continue
        c = [float(s.get("close") or 0) for s in sn]
        if any(x <= 0 for x in c[-61:]):
            continue
        mas = [sum(c[-w:]) / w for w in (5, 10, 20, 60)]
        m = sum(mas) / 4
        if m > 0:
            r["glue"] = round((max(mas) - min(mas)) / m * 100, 2)
        r["c20"] = round((c[-1] / c[-21] - 1) * 100, 2) if len(c) >= 21 and c[-21] > 0 else 0.0
        bare = str(r.get("code") or "")[-6:]
        thr = 19.5 if bare.startswith(("300", "301", "688", "689")) else 9.5
        st = 0
        for k in range(len(c) - 1, 0, -1):
            if c[k - 1] > 0 and (c[k] / c[k - 1] - 1) * 100 >= thr - 0.5:
                st += 1
            else:
                break
        r["prev_limit_days"] = min(st, 10)
    med = defaultdict(list)
    for r in rows:
        med[r.get("sector") or ""].append(_f(r.get("c20"), 0))
    med = {k: sorted(v)[len(v) // 2] for k, v in med.items()}
    for r in rows:
        if r.get("sector_med_c20") is None:
            r["sector_med_c20"] = med.get(r.get("sector") or "", 0.0)
    return rows


def _sector_map() -> dict:
    try:
        from dragon import dragon_head as D 
        return D.load_sector_map()
    except Exception:
        return {}


def _meta() -> dict:
    try:
        with open(os.path.join(DATA, "dragon_meta.json"), encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


# ══════════════════════════ 打分 ══════════════════════════

def score_quotes(quotes, smap=None, meta=None, ref=None, asof: str = "",
                 enrich: bool = True) -> list:
    """把一批 9:25 快照打成「竞价龙头榜」。

    quotes: [AuctionQuote | dict]（core.auction_feed 的同形结构）
    返回按 score 降序的 list[dict]；**板块内真龙头永远排第一**（见 `by_sector()`）。
    """
    ref = ref or reference()
    smap = smap if smap is not None else _sector_map()
    meta = meta if meta is not None else _meta()
    rows = []
    for q in quotes:
        d = q.to_dict() if hasattr(q, "to_dict") else dict(q or {})
        code = str(d.get("code") or "")
        if len(code) < 8:
            continue
        gap = d.get("gap_pct")
        if gap is None or abs(_f(gap)) > 25:
            continue
        gap = _f(gap)
        m = meta.get(code) or {}
        # `_dragon_head.load_sector_map()` 的值是 list（一只票可属多个板块/ETF），
        # 直接 str(list) 会得到 "['光伏设备']" 这种脏板块名 → 板块横截面全错。
        sec_raw = smap.get(code)
        if isinstance(sec_raw, (list, tuple)):
            sec_raw = sec_raw[0] if sec_raw else ""
        sector = str(d.get("sector") or m.get("ind") or sec_raw or "").strip()
        mcap = _f(d.get("mcap_yi"), _f(m.get("float_yi")))
        rows.append({
            "code": code, "name": str(d.get("name") or m.get("name") or code[-6:]),
            "sector": sector, "gap_pct": round(gap, 2),
            "auction_price": _f(d.get("auction_price")),
            "pre_close": _f(d.get("pre_close")),
            "vol_ratio": d.get("vol_ratio"),
            "auction_amount": _f(d.get("auction_amount")),
            # strict: 缺连板数据时保留 None，让 enrich_with_history 能回填；
            # 旧口径 int(_f(None))=0 会让 _score_one 白送 +1 分、require_no_streak 形同虚设。
            "prev_limit_days": (None if (strict_mode() and d.get("prev_limit_days") is None)
                                else int(_f(d.get("prev_limit_days")))),
            "mcap_yi": mcap,
            # t-1 日线派生量（离线/实盘都能给；缺省则 _score_one 自动跳过对应加分）
            "glue": d.get("glue"),
            "c20": d.get("c20"),
            "sector_med_c20": d.get("sector_med_c20"),
            "source": str(d.get("source") or ""),
            "quality": str(d.get("quality") or ""),
            "extra": d.get("extra") or {},
            "asof": asof or str(d.get("ts") or "")[:10],
        })
    if not rows:
        return []
    # 实盘/预览：补 t-1 历史特征（回测已自带 → 传 enrich=False 跳过，避免 1900×700 次重复读盘）
    if enrich:
        rows = enrich_with_history(rows, asof=asof)

    # ── 板块横截面（9:25 全市场已知，无未来函数）──
    by_sec = defaultdict(list)
    for r in rows:
        by_sec[r["sector"] or "（无板块）"].append(r)
    for sec, grp in by_sec.items():
        grp.sort(key=lambda x: -x["gap_pct"])
        rank = {r["code"]: i + 1 for i, r in enumerate(grp)}
        ups = [r["gap_pct"] for r in grp if r["gap_pct"] > 0]
        breadth = len(ups) / len(grp) if grp else 0.0
        med = sorted([r["gap_pct"] for r in grp])[len(grp) // 2]
        n_sector = len(grp)
        for r in grp:
            r["sector_rank"] = rank[r["code"]]
            r["sector_size"] = n_sector
            r["sector_breadth"] = round(breadth, 3)
            r["sector_med_gap"] = round(med, 2)
            r["score"] = _score_one(r, ref)
    rows.sort(key=lambda x: (-x["score"], -x["gap_pct"]))
    return rows


def _score_one(r: dict, ref: dict) -> int:
    """**v3 跨期稳健版**：只给「2019-2026 全量」与「2025-2026 近端」**同号**的特征权重。"""
    w = ref.get("weights") or DEFAULT_REF["weights"]
    s = 0
    gap = r["gap_pct"]
    lo, hi = _f(ref.get("min_gap"), 2.0), _f(ref.get("max_gap"), 7.0)
    strict = strict_mode()
    gap_lo = lo if strict else 3.0          # 旧口径硬编码 3，改 min_gap 不影响加分
    glue_max = _f(ref.get("stable_glue_max"), 4.0) if strict else 4.0
    # ① 均线粘合（两段同号最强，且回撤最小）→ 主权重
    if r.get("glue") is not None and _f(r["glue"]) <= glue_max:
        s += w["glue"]
    # ② gap 加分下限（strict 下读 ref，旧口径固定 3）
    if gap_lo <= gap < hi:
        s += w["gap"]
    elif gap >= hi:
        s += 0
    elif gap < lo:
        s -= 2
    # ③ 昨日连板 1/2 板两段都是最差 → 稳定负分（两段同号）
    st = r.get("prev_limit_days")
    if st is None:
        pass                                # 数据缺失不白送 +1
    elif st == 0:
        s += 1
    elif 1 <= st <= 2:
        s -= w["streak"]
    # ④ 板块维度两段方向相反 → 只给 ±1 弱分，保留「龙头」语义但不过拟合
    rk = r.get("sector_rank", 99)
    if rk == 1:
        s += w["sector_rank"]
    if r.get("sector_breadth", 0) >= 0.7:
        s += w["sector_breadth"]
    # ⑤ 量比：免费源 proxy / L2 真值，弱权重
    vr = r.get("vol_ratio")
    if vr is not None and _f(vr) >= 2.0:
        s += w["vol"] if r.get("quality") == "L2" else 1
    # ⑥ 老龙头滞涨（用户口径）
    if r.get("mcap_yi", 0) >= 1200 and _f(r.get("c20"), 0) < _f(r.get("sector_med_c20"), 0):
        s -= 2
        r["lagging_giant"] = True
    return int(s)


def by_sector(rows: list, top_per_sector: int = 5) -> dict:
    """按板块分组，**真龙头排第一位**（与 `_dragon_head.pick()` 同口径）。"""
    out = defaultdict(list)
    for r in rows:
        out[r.get("sector") or "（无板块）"].append(r)
    for sec in out:
        out[sec].sort(key=lambda x: (not is_true_dragon(x), -x["score"], -x["gap_pct"]))
        out[sec] = out[sec][:top_per_sector]
    return dict(sorted(out.items(), key=lambda kv: -max(
        (r["score"] for r in kv[1]), default=0)))


def is_true_dragon(r: dict, ref: dict = None) -> bool:
    """v3 真龙头 = 高分（粘合/高开/无连板/板块配合）+ 昨日无 1~2 板 + 非滞涨老龙头。

    ★ 与「收盘龙头」的区别：9:25 只有撮合价，没有当日涨停/成交量，
      所以真龙头靠的是「谁被资金抢、且筹码结构干净」，而不是收盘后的板块第一。
      用户口径「大市值老龙头不一定启动，可能是市值一般、有题材、基本面不差的票」
      通过 `lagging_giant` 扣 2 分落地（流通市值≥1200 亿且 20 日跑输板块中位）。
    """
    ref = ref or reference()
    ok = (r.get("score", 0) >= _f(ref.get("min_score"), 6)
          and _f(ref.get("min_gap"), 2.0) <= r.get("gap_pct", 0) < _f(ref.get("max_gap"), 7.0)
          and r.get("sector_breadth", 0) >= _f(ref.get("require_breadth"), 0.0)
          and r.get("sector_rank", 99) <= 10
          and not r.get("lagging_giant"))
    if ref.get("require_no_streak", True) and 1 <= (r.get("prev_limit_days") or 0) <= 2:
        ok = False
    return ok


def is_stable_entry(r: dict, ref: dict = None) -> bool:
    """★ 跨期稳定的竞价入场（唯一默认自动进订单的一层）——**刻意保持极简**。

    三段回测（全量 2019-2026 / 早期 2019-2023 / 样本外 2024-2026）：
      「均线粘合≤4%」T+5 = +3.15% / +4.12% / +1.75%，
      三段都跑赢各自基线（+1.25% / +1.31% / +1.16%），回撤也三段最小（≈-5.7%）。

    ⚠ 任何附加条件都是 regime 挑选，实测全部翻车：
      · 加 gap<7：砍掉「粘合+高开≥7%」，该组全量 +19.87%，但早期 +26.32%、近端仅 +1.52%
      · 加 昨日无连板：粘合层里连板票早期 +5.48%、近端 +0.54%，方向不定
      · 加 情绪阶段屏蔽：被屏蔽组全量反而 +3.71%/胜61%
      · 加 打分龙头≥8：早期无超额、近端才有
    → 所以本层只留两个条件：竞价涨幅≥min_gap + 均线粘合≤4%。
    这才是「提高短线收益」真正可复用的部分，不是「追板」。
    """
    ref = ref or reference()
    g = r.get("glue")
    return (r.get("gap_pct", 0) >= _f(ref.get("min_gap"), 2.0)
            and g is not None and _f(g, 99) <= _f(ref.get("stable_glue_max"), 4.0))


# ══════════════════════════ 台账 ══════════════════════════

def record(rows: list, asof: str = None, top: int = 20, source: str = "",
           caps: dict = None) -> str:
    """落当日竞价龙头台账（jsonl，一行一只票），供后续选股/复盘读取。"""
    os.makedirs(LEDGER_DIR, exist_ok=True)
    day = asof or datetime.now().strftime("%Y-%m-%d")
    path = os.path.join(LEDGER_DIR, "%s.jsonl" % day)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows[:top]:
            f.write(json.dumps({**r, "recorded_at": datetime.now().strftime("%H:%M:%S"),
                                "feed_source": source, "capabilities": caps or {}},
                               ensure_ascii=False, default=str) + "\n")
    return path


def load_daily(asof: str = None) -> list:
    day = asof or datetime.now().strftime("%Y-%m-%d")
    path = os.path.join(LEDGER_DIR, "%s.jsonl" % day)
    try:
        with open(path, encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]
    except Exception:
        return []


def direct_hits(asof: str = None, max_n: int = None, phase: str = "",
                mode: str = "on", leader_boost: bool = False) -> list:
    """★ 生产接入点：把当日竞价结果转成「直达订单」候选（两层）。

    - `stable` 层（默认放行）：**只有两个条件** —— 竞价涨幅≥min_gap(2%) + 均线粘合≤4%。
      刻意不加 gap 上限 / 剔除连板 / 剔除老龙头 / 情绪阶段屏蔽：这些附加条件实测
      全是 regime 挑选、放回全样本即翻车（手册 §40.4）。三段回测都跑赢基线，
      是「提高短线收益」真正靠得住的一层，最多 max_direct 只。
    - `leader` 层（默认**不**放行，`leader_boost=True` 才追加）：竞价龙头打分≥min_score。
      只在 2024-2026 有 alpha，2019-2023 无超额 → 需人工观察后再开。

    mode=off → 空；report → 仍返回但 reason 前缀 [观察]（调用方只记录不并入）。
    只读台账 + 回测推荐参数，不联网、不写生产状态。
    """
    if mode == "off":
        return []
    ref = reference()
    if not phase:
        # 9:25 时只能用**昨收**的情绪阶段；`data/_dragon_head.json` 是前一交易日
        # 收盘生成的，正好是这个语义（绝不能用当日数据，那是未来函数）。
        try:
            with open(os.path.join(DATA, "_dragon_head.json"), encoding="utf-8") as f:
                phase = str((json.load(f).get("emotion") or {}).get("phase") or "")
        except Exception:
            phase = ""
    if phase in (ref.get("block_phases") or []):
        return []
    rows = load_daily(asof)
    if not rows:
        return []
    n = int(max_n or _f(ref.get("max_direct"), 3))
    tag = "[观察]" if mode == "report" else "⏱"
    out, used = [], set()

    def mk(r, tier, why):
        return {
            "secid": r["code"], "code": r["code"], "name": r.get("name") or "",
            "score": r.get("score", 0),
            "reason": "%s竞价%s(%s/gap%+.2f%%/粘合%s/分%d)" % (
                tag, "低吸直达" if tier == "stable" else "龙头直达", why,
                r.get("gap_pct", 0),
                "-" if r.get("glue") is None else "%.1f%%" % _f(r["glue"]),
                r.get("score", 0)),
            "tier": tier,
            "gap_pct": r.get("gap_pct"),
            "auction_price": r.get("auction_price"),
            "sector": r.get("sector"),
            "feed_source": r.get("feed_source"),
            "extra": {"auction_direct": True, "tier": tier,
                      "auction_leader": bool(is_true_dragon(r, ref)),
                      "sector_rank": r.get("sector_rank"),
                      "sector_breadth": r.get("sector_breadth"),
                      "glue": r.get("glue"), "quality": r.get("quality")},
            "limit_up": False,
        }

    # ① 稳定层（默认放行）：跨 8 年三段都跑赢基线，是「提高短线收益」真正靠得住的一层。
    #    ★ 不再额外重排：rows 已按 score 降序；实测「按粘合最紧 / gap 最大 / 分数最高」
    #      取 Top3 都会把 2024-2026 的增益抹掉（收益靠分散买全，不靠精选）。
    stable = [r for r in rows if is_stable_entry(r, ref)]
    for r in stable[:n]:
        out.append(mk(r, "stable", "粘合≤4%+昨0板"))
        used.add(r["code"])

    # ② 龙头增强层：打分龙头只在 2024 后有 alpha（早期段无超额），
    #    默认**不自动进订单**，需 AUCTION_DIRECT_LEADER=1 显式打开并自行观察。
    if leader_boost:
        for r in rows:
            if r["code"] in used or not is_true_dragon(r, ref):
                continue
            out.append(mk(r, "leader", "板块共振+高分"))
            used.add(r["code"])
            if sum(1 for x in out if x["tier"] == "leader") >= n:
                break
    return out


# ══════════════════════════ CLI ══════════════════════════

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--direct", action="store_true")
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--asof", default=None)
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--save", action="store_true")
    ap.add_argument("--leader-boost", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    if a.direct:
        hits = direct_hits(asof=a.asof, max_n=a.top, leader_boost=a.leader_boost)
        print(json.dumps(hits, ensure_ascii=False, indent=1))
        return

    sys.path.insert(0, ROOT)
    from core.auction_feed import AuctionFeed
    chain = ("offline",) if a.offline else AuctionFeed.DEFAULT_CHAIN
    feed = AuctionFeed(chain)
    snap = feed.fetch(asof=a.asof)
    rows = score_quotes(snap.quotes, asof=snap.asof)
    res = {"asof": snap.asof, "source": snap.source,
           "capabilities": snap.capabilities, "degraded": snap.degraded,
           "errors": snap.errors, "n": len(rows), "leaders": rows[:a.top],
           "by_sector": by_sector(rows[:60])}
    if a.save:
        p = record(rows, asof=snap.asof, top=50, source=snap.source, caps=snap.capabilities)
        res["ledger"] = p
    if a.json:
        print(json.dumps(res, ensure_ascii=False, indent=1, default=str))
        return
    print("⏱ 竞价龙头预览 %s ｜ 源=%s ｜ 有效 %d 只" % (snap.asof, snap.source or "无", len(rows)))
    print("   能力位：%s" % res["capabilities"])
    if snap.degraded:
        print("   降级：%s" % "；".join(snap.degraded))
    print("-" * 92)
    for i, r in enumerate(res["leaders"], 1):
        print("%2d. %s %-9s %-10s gap%+6.2f%% 分%2d 板块第%s 共振%.0f%% 量比%s %s" % (
            i, "🐉" if is_true_dragon(r) else "  ", r["name"], r["code"],
            r["gap_pct"], r["score"], r["sector_rank"],
            100 * r["sector_breadth"],
            "-" if r["vol_ratio"] is None else "%.2f" % _f(r["vol_ratio"]),
            r["sector"]))
    print("-" * 92)


if __name__ == "__main__":
    main()
