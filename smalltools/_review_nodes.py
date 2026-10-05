# -*- coding: utf-8 -*-
"""复盘沉淀节点 A/B/C/D 的 Python 侧实现（2026-09-25 新增）

## 来源
用户 2026-09-25 复盘 5 只票（百润/宁波银行/晋控/兖矿/…）时用到的分析，要求
「沉淀成 pipeline 节点参与选股决策」，全选 A/B/C/D。

本模块是**单一事实源**：阈值一律来自实测统计而非拍脑袋，Kotlin 侧（`…topology/nodes/`）
必须按这里同口径移植，避免双端口径漂移。

## 四件事与各自的阈值依据
- **A `cyclical_turn` 周期反转** —— 依据 `_cycle_stats.py deep`（842 事件 / 23 票×13 年）。
  数据**否定**「简单买亏损」：真亏损持有3年中位 -12.93% vs 较高盈利 +80.01%；
  但**支持**「周期底 + 业绩反转」，反转组的三条判据差：
    营收增速 Δ+9.11pp（-1.59% vs -10.69%）、净利增速降幅小 22.44pp、毛利率低 10.12pp。
  → 默认 `mode="turn"`：不推翻 `FinancialHealthNode` 的亏损排雷，只在周期行业给反转加成。
    另两种模式（`exempt` 放开亏损、`reverse` 亏损反向加分）为开关，留待回测对比。
- **B `main_force_adjust` 主力阶段接主链** —— 复用 `_main_force.detect()`（已与 Kotlin
  `MainForceStageNode` 同口径），本函数只负责把它变成**选股打分与环境适配**。
- **C `countertrend_defense` 逆势防御** —— 纯价量，度量「大盘跌的时候它跌得少多少」，
  用下行捕获率 downside_capture（<1 抗跌）与下行相对收益 rs_down。
- **D `explain_pick` 选中理由可解释** —— 汇总上游各节点结果，产出结构化 reasons +
  一句话摘要 + 分数拆解，让「为什么选它」可追溯（而不是黑箱一个分）。

## 用法
    from _review_nodes import cyclical_turn, main_force_adjust, \\
        countertrend_defense, explain_pick
"""
from typing import Dict, List, Optional, Sequence

# ══════════════════════════════ A 周期反转 ══════════════════════════════

# 周期行业关键词（与 App 侧行业名对齐）
CYCLICAL_INDUSTRIES = (
    "煤炭", "有色", "化工", "石油", "石化", "钢铁", "航运", "水泥",
    "造纸", "橡胶", "稀有金属", "工业金属", "贵金属", "化学制品",
)

# 三种模式的摆动幅度（回测可切），默认 turn 是数据支持的那个
MODE_HINT = {
    "turn": "不推翻亏损排雷，仅给周期反转加成（数据支持，默认）",
    "exempt": "周期行业亏损不剔除、给中性分（用户原方案，回测待验）",
    "reverse": "周期行业亏损/高PE 加分、PE极低减分（回测大概率跑输）",
}


def is_cyclical(name: str = "", industry: str = "") -> bool:
    s = "%s%s" % (name or "", industry or "")
    return any(k in s for k in CYCLICAL_INDUSTRIES)


def cyclical_turn(fin_by_year: Dict[int, Dict], name: str = "", industry: str = "",
                  mode: str = "turn", this_year: Optional[int] = None) -> Dict:
    """周期反转判定。

    fin_by_year: {2015: {"eps":..,"roe":..,"kf":..,"np_growth":..,
                         "rev_growth":..,"gm":..}, ...}（`_cycle_stats.annual()` 产物）

    三条实证判据（见模块 docstring），每条给 0~1 贡献：
      rev_imp  营收增速边际改善（前一期的跌幅在收窄 / 转正）
      loss_narrow 净利降幅收窄（弱 Julia 绝对值对比）
      gm_low   毛利率处自身历史低位（反转组毛利率中位显著更低）

    返回 {cyclical, mode, turn_score, tags, reasons, exempt_loss, pe_bias}
    exempt_loss 只在 mode=exempt/reverse 下为 True（告诉调用方别因亏损剔它）。
    """
    out = {"cyclical": False, "mode": mode, "turn_score": 0.0, "tags": [],
           "reasons": [], "exempt_loss": False, "pe_bias": 0.0}
    if not is_cyclical(name, industry):
        out["reasons"].append("非周期行业，不参与周期反转判定")
        return out
    out["cyclical"] = True

    if not fin_by_year or len(fin_by_year) < 3:
        out["reasons"].append("财务序列不足3年，降级")
        return out

    ys = sorted(fin_by_year)
    this_year = this_year or ys[-1]
    cur = fin_by_year.get(this_year) or {}
    prev = fin_by_year.get(this_year - 1) or fin_by_year.get(ys[-2]) or {}

    eps = cur.get("eps")
    roe = cur.get("roe")
    prev_eps = prev.get("eps")
    cur_rev = cur.get("rev_growth")
    prev_rev = prev.get("rev_growth")
    cur_np = cur.get("np_growth")
    prev_np = prev.get("np_growth")
    gm = cur.get("gm")
    gms = [v["gm"] for v in fin_by_year.values()
           if isinstance(v, dict) and v.get("gm") is not None]

    score = 0.0
    # ① 营收增速边际改善 —— 实证 Δ+9.11pp，权重最高
    if cur_rev is not None and prev_rev is not None:
        if cur_rev > prev_rev:
            score += 0.40
            out["reasons"].append("营收增速边际改善 %.1f%%→%.1f%%" % (prev_rev, cur_rev))
        elif cur_rev > prev_rev - 3:
            score += 0.18
            out["reasons"].append("营收增速基本走平 %.1f%%" % cur_rev)
    # ② 净利降幅收窄 —— 反转组 -34.64% vs 未反转 -57.09%
    if cur_np is not None and prev_np is not None:
        if cur_np > prev_np:
            score += 0.30
            out["reasons"].append("净利降幅收窄 %.0f%%→%.0f%%" % (prev_np, cur_np))
    elif cur_np is not None and cur_np > 0:
        score += 0.30
        out["reasons"].append("净利同比转正 %.1f%%" % cur_np)
    # ③ 毛利率处自身历史低位 —— 反转组 14.52% < 未反转 24.63%
    if gm is not None and len(gms) >= 3:
        lo = min(gms)
        hi = max(gms)
        if hi > lo and gm <= lo + (hi - lo) * 0.35:
            score += 0.30
            out["reasons"].append("毛利率处历史低位 %.1f%%（区间 %.1f~%.1f）" % (gm, lo, hi))

    # 基本要求：必须真的处在低位（不是已经涨高之后的继续向好）
    if prev_eps is not None and eps is not None and eps < prev_eps:
        out["tags"].append("PROFIT_STILL_DOWN")
        out["reasons"].append("当期EPS仍低于上期（底部确认中）")

    out["turn_score"] = round(min(score, 1.0) * 100, 1)

    if out["turn_score"] >= 60:
        out["tags"].append("CYCLICAL_TURN")
    elif out["turn_score"] >= 35:
        out["tags"].append("CYCLICAL_WATCH")

    # ── 模式分支：只有非默认模式才动「亏损排雷」 ──
    if mode == "exempt":
        out["exempt_loss"] = True
        out["reasons"].append("[exempt] 周期行业豁免亏损排雷")
    elif mode == "reverse":
        out["exempt_loss"] = True
        if eps is not None and eps <= 0:
            out["pe_bias"] = +8.0
            out["reasons"].append("[reverse] 亏损/负PE 加分 +8")
        elif roe is not None and roe < 5:
            out["pe_bias"] = +5.0
            out["reasons"].append("[reverse] 低ROE(<5%) 加分 +5")
        elif roe is not None and roe > 20:
            out["pe_bias"] = -6.0
            out["reasons"].append("[reverse] 高ROE(>20%)利润爆表 减分 -6")
    return out


# ══════════════════════════════ B 主力阶段接主链 ══════════════════════════════

# ⚠ 这组数是 2026-09-25 回测改过的（`_review_backtest.py b`，60票/70asof/2021起），
#   不是拍脑袋。原版给 PULL +6.0，实测 PULL 的 T+5 中位 **-0.66%**（追高吃亏）→ 改成 0。
#   实测排序（T+10 中位）：WASH +2.52% > BUILD +0.84% ≈ PULL +0.81% >> DUMP -1.16%
MF_BASE_SCORE = {
    "DUMP": -100.0,   # 出货：一票否决（实测 T+10 -1.16%，最差）
    "PULL": 0.0,      # 拉升：实测 T+5 -0.66% → **不给加分**，仅提示
    "WASH": +9.0,     # 洗盘：实测最优（T+5 胜率67.6%/中位+1.79%）
    "BUILD": +5.0,    # 建仓：略优于基准
    "NONE": 0.0,
}
# 拉升 + 短期涨太多 → 额外扣（回测里 PULL 的 T+5 为负就是这个拖的）
MF_PULL_CHASE_PENALTY = -3.0
# 环境适配：不同环境对各阶段的容忍度不同
MF_ENV_MULT = {
    "bullish": {"PULL": 1.0, "WASH": 0.9, "BUILD": 0.8},
    "oscillation": {"PULL": 1.0, "WASH": 1.2, "BUILD": 1.1},
    "bearish": {"PULL": 1.0, "WASH": 1.1, "BUILD": 1.2},  # 熊市别追拉升
}


def main_force_adjust(mf: Dict, env: str = "oscillation") -> Dict:
    """把 `_main_force.detect()` 的结果转成选股打分。

    mf: {"stage","conf","reasons"}；env: bullish/oscillation/bearish
    返回 {score_delta, verdict, reasons}
    """
    stage = (mf or {}).get("stage", "NONE")
    conf = float((mf or {}).get("conf") or 0.0)
    reasons = list((mf or {}).get("reasons") or [])

    base = MF_BASE_SCORE.get(stage, 0.0)
    mult = MF_ENV_MULT.get(env, {}).get(stage, 1.0)
    delta = base * mult * max(conf, 0.35)      # conf 太低时不给足分

    if stage == "DUMP":
        verdict = "否决（主力出货）"
    elif stage == "PULL":
        # 回测教训：拉升阶段买入 T+5 中位 -0.66%，尤其「短期涨幅过大」时最差
        if any("追高" in r or "涨幅过大" in r for r in reasons):
            delta += MF_PULL_CHASE_PENALTY
            verdict = "扣分（拉升中但已追高）"
        else:
            verdict = "中性（拉升中，按实测量不给加分）"
    elif stage in ("WASH", "BUILD"):
        verdict = "加分（%s）" % ("洗盘承接" if stage == "WASH" else "建仓潜伏")
    else:
        verdict = "无明确信号"

    return {"score_delta": round(delta, 2), "verdict": verdict,
            "stage": stage, "conf": conf, "reasons": reasons}


# ══════════════════════════════ C 逆势防御 ══════════════════════════════

# ════════════════════════════ B+ 控盘/机构/龙虎榜 接主链（ABC 整合，2026-10-01）══════════════════════════════
# 复用 control_identify / _main_force / _holder_signals / _lhb 的结果，转成选股打分。
# 这四个 adjust 是「主力画像」的单一事实源，_publish_candidates.build_candidates 的
# 共振重排与 _main_force_profile.py 的统一画像都调用 profile_adjust，避免双端口径漂移。

def control_adjust(rec, env="oscillation"):
    """把 `_control_identify.classify` 的结果转成选股打分。

    rec: {label, score_delta, ctrl, mcap, reasons}
    返回 {score_delta, verdict, label, reasons}
    """
    rec = rec or {}
    label = rec.get("label", "") or ""
    base = float(rec.get("score_delta") or 0.0)
    if "游资" in label:
        mult = {"bullish": 0.8, "oscillation": 1.0, "bearish": 1.4}.get(env, 1.0)
        base = -abs(base) * mult
        verdict = "扣分(游资主导·快进快出)"
    elif "高控盘" in label:
        mult = {"bullish": 1.0, "oscillation": 1.1, "bearish": 1.2}.get(env, 1.0)
        base = abs(base) * mult
        verdict = "加分(高控盘单主力)"
    elif "机构票" in label:
        verdict = "中性偏正(机构票·多资金分散)"
    elif "多主力博弈" in label:
        verdict = "中性(两主力互掐·非控盘)"
    else:
        verdict = "中性(无控盘)"
    return {"score_delta": round(base, 2), "verdict": verdict, "label": label,
            "reasons": list(rec.get("reasons") or [])}


def holder_adjust(rec, env="oscillation"):
    """把 `_holder_signals.json` 的 国家队/社保/北向 信号转成选股打分。"""
    rec = rec or {}
    types = rec.get("types") or []
    states = rec.get("states") or {}
    d = 0.0
    reasons = []
    if "国家队" in types:
        st = states.get("国家队", "")
        if "减" in st or "退" in st:
            d -= 2.0; reasons.append("国家队%s(减仓谨慎)" % st)
        else:
            d += 2.0; reasons.append("国家队持仓(护盘底仓)")
    if "社保" in types:
        st = states.get("社保", "")
        if "减" in st:
            d -= 2.0; reasons.append("社保%s" % st)
        else:
            d += 2.0; reasons.append("社保加仓(长线底仓)")
    if "北向" in types:
        st = states.get("北向", "")
        if "减" in st:
            d -= 1.0; reasons.append("北向%s" % st)
        else:
            d += 1.0; reasons.append("北向持有")
    long_only = [t for t in types if t in ("国家队", "社保", "北向")]
    if len(long_only) >= 2:
        d += 1.0; reasons.append("多路长线资金共振(%s)" % "/".join(long_only))
    verdict = "加分(机构/国家队背书)" if d > 0 else ("扣分" if d < 0 else "中性")
    return {"score_delta": round(d, 2), "verdict": verdict, "reasons": reasons}


def lhb_adjust(rec, env="oscillation"):
    """把 `data/_lhb.json` 的龙虎榜席位级信号转成选股打分（游资 vs 机构 精确区分）。"""
    rec = rec or {}
    if not rec:
        return {"score_delta": 0.0, "verdict": "无龙虎榜", "reasons": []}
    typ = rec.get("type", "") or ""
    org_net = float(rec.get("org_net") or 0.0)
    times = int(rec.get("lhb_times") or 0)
    d = 0.0
    reasons = []
    if typ == "游资":
        d += 0.5; reasons.append("龙虎榜游资主导(短线动量)")
        if times >= 3:
            d -= 1.0; reasons.append("多次上榜(过度交易谨慎)")
    elif typ == "机构" or org_net > 0:
        d += 2.0 if org_net > 1 else 1.0
        reasons.append("龙虎榜机构净买%.1f亿" % org_net)
    elif org_net < 0:
        d -= 1.0; reasons.append("龙虎榜机构净卖%.1f亿" % (-org_net))
    verdict = "加分" if d > 0 else ("扣分" if d < 0 else "中性")
    return {"score_delta": round(d, 2), "verdict": verdict, "reasons": reasons}


def profile_adjust(profile, env="oscillation"):
    """把「主力画像」(control+main_force+holder+lhb) 合成为单一选股 delta。"""
    profile = profile or {}
    ctrl = profile.get("control") or {}
    mf = profile.get("main_force") or {}
    holder = profile.get("holder") or {}
    lhb = profile.get("lhb") or {}
    deltas = []
    if ctrl:
        a = control_adjust(ctrl, env); deltas.append(a)
    if mf and mf.get("stage"):
        a = main_force_adjust(mf, env); deltas.append(a)
    if holder:
        a = holder_adjust(holder, env); deltas.append(a)
    if lhb:
        a = lhb_adjust(lhb, env); deltas.append(a)
    d = sum(x["score_delta"] for x in deltas)
    reasons = []
    for x in deltas:
        reasons += (x.get("reasons") or [])[:2]
    verdict = "加分(主力画像正面)" if d > 0 else ("扣分(主力画像负面)" if d < 0 else "中性")
    return {
        "score_delta": round(d, 2), "verdict": verdict, "reasons": reasons,
        "parts": {
            "control": ctrl.get("label"),
            "stage": mf.get("stage"),
            "holder": holder.get("types"),
            "lhb": lhb.get("type"),
        },
    }

def _rets(snaps: Sequence[Dict], key: str = "close") -> List[float]:
    """日收益率序列(%)。

    ⚠ 前复权会把早年价格压成 0/负数（兖矿等高分红票已实测），直接相邻相除会
    ZeroDivisionError 或产生荒谬收益率 → 遇无效价位就**断开**，不横跨失真段。
    """
    out: List[float] = []
    prev = None
    for s in snaps or []:
        v = s.get(key)
        if v is None:
            continue
        v = float(v)
        if v <= 0.5:
            prev = None
            continue
        if prev is not None:
            out.append((v / prev - 1) * 100)
        prev = v
    return out


def countertrend_defense(snaps: Sequence[Dict], bench_snaps: Sequence[Dict],
                         lookback: int = 60, bench_drop: float = -0.5) -> Dict:
    """逆势防御强度：大盘跌的日子它相对抗跌多少。

    downside_capture = 个股在大盘下跌日的平均涨幅 ÷ 大盘平均涨幅
        < 1 → 抗跌（好）；> 1 → 跌得比大盘还狠（差）
    rs_down   = 同样这些日子的 (个股 - 大盘) 平均 %（越大越好）

    返回 {defense_score, downside_capture, rs_down, n_days, tags, reason}
    """
    out = {"defense_score": 50.0, "downside_capture": None, "rs_down": None,
           "n_days": 0, "tags": [], "reason": ""}
    sr = _rets(snaps or [])
    br = _rets(bench_snaps or [])
    n = min(len(sr), len(br), lookback)
    if n < 10:
        out["reason"] = "样本不足(%d<10)" % n
        return out
    sr, br = sr[-n:], br[-n:]

    pairs = [(s, b) for s, b in zip(sr, br) if b <= bench_drop]
    if len(pairs) < 3:
        out["reason"] = "大盘下跌日不足(%d)" % len(pairs)
        return out

    s_avg = sum(s for s, _ in pairs) / len(pairs)
    b_avg = sum(b for _, b in pairs) / len(pairs)
    rs = sum(s - b for s, b in pairs) / len(pairs)
    cap = (s_avg / b_avg) if b_avg else None      # 两者皆负 → 比值越小越抗跌

    # 打分：相对收益 rs 为主要依据，每 1pp 给 8 分，封顶 0~100
    score = 50.0 + rs * 8.0
    score = max(0.0, min(100.0, score))

    out.update({"defense_score": round(score, 1), "rs_down": round(rs, 3),
                "n_days": len(pairs),
                "downside_capture": round(cap, 3) if cap is not None else None})
    if cap is not None and cap < 0.8:
        out["tags"].append("STRONG_DEFENSE")
    elif cap is not None and cap > 1.2:
        out["tags"].append("HIGH_BETA_DOWN")
    out["reason"] = "下跌日%d天 个股%+.2f%% 大盘%+.2f%% 相对%+.2fpp" % (
        len(pairs), s_avg, b_avg, rs)
    return out


# ── 把防御分转成选股 delta（2026-09-25 回测标定，`_review_backtest.py c`）──
# 结论不是「越抗跌越好」，而是**倒 U**：过度防御会牺牲弹性。
#   bearish  T+10 中位：低 1.35% < 最高 2.55% ≈ 第2 2.77% < **第3 4.83%**
#   bullish  T+10 中位：最高 0.81%（垫底）< 低 0.97% < 第2 2.82%
#   oscillation：无区分（几乎全负）→ 基本不加分
DEFENSE_QT_DELTA = {
    "bearish":     [-3.0, +8.0, +5.0, +1.0],   # 第1..4组：低/中低/中高/最高
    "oscillation": [0.0, +1.0, +1.0, -1.0],
    "bullish":     [0.0, +2.0, -2.0, -4.0],    # 牛市下过度防御要扣分
}


def defense_rank_delta(scores_by_code: Dict[str, float], env: str = "oscillation",
                       ngroup: int = 4) -> Dict[str, float]:
    """按**池内相对分位**给出 delta —— 必须与回测口径一致（回测用 qcut 分位），
    拿绝对分数硬套会错位。

    scores_by_code: {code: defense_score}（来自 `countertrend_defense`）
    返回 {code: delta}
    """
    if not scores_by_code:
        return {}
    deltas = DEFENSE_QT_DELTA.get(env, DEFENSE_QT_DELTA["oscillation"])
    xs = sorted(scores_by_code.items(), key=lambda kv: kv[1])
    out = {}
    step = max(1, len(xs) // ngroup)
    for g in range(ngroup):
        chunk = xs[g * step:(g + 1) * step] if g < ngroup - 1 else xs[(ngroup - 1) * step:]
        for code, _ in chunk:
            out[code] = deltas[min(g, len(deltas) - 1)]
    return out


# ══════════════════════════════ D 选中理由可解释 ══════════════════════════════

def explain_pick(code: str = "", name: str = "", base_score: float = 0.0,
                 parts: Optional[Dict] = None) -> Dict:
    """把上游各节点的 dict 结果汇总成人话。

    parts 可含：mf(dict) / defensive(dict) / cyclical(dict) / fines(dict) /
                sector(str) / news(str) / flows(str) ...
    返回 {score, breakdown[{item,delta}], reasons[], one_line}
    """
    parts = parts or {}
    breakdown: List[Dict] = []
    reasons: List[str] = []

    mf = parts.get("mf") or {}
    if isinstance(mf, dict) and mf.get("score_delta"):
        stage_cn = {"BUILD": "建仓吸货", "PULL": "拉升中", "WASH": "震仓洗盘",
                    "DUMP": "主力出货", "NONE": "无信号"}.get(mf.get("stage"), "")
        breakdown.append({"item": "主力阶段·%s" % stage_cn,
                          "delta": mf["score_delta"]})
        if mf.get("verdict"):
            reasons.append("%s：%s" % (stage_cn, mf["verdict"]))
        for r in (mf.get("reasons") or [])[:2]:
            reasons.append("  · %s" % r)

    dfn = parts.get("defense") or {}
    if isinstance(dfn, dict) and dfn.get("n_days"):
        # 防御分映射成 -10~+10 的分数贡献
        delta = round((dfn["defense_score"] - 50.0) / 5.0, 2)
        breakdown.append({"item": "逆势防御(%s)" % (",".join(dfn.get("tags") or []) or "中性"),
                          "delta": delta})
        reasons.append("逆势防御：%s" % dfn.get("reason", ""))

    cyc = parts.get("cyclical") or {}
    if isinstance(cyc, dict) and cyc.get("cyclical"):
        tags = cyc.get("tags") or []
        delta = 0.0
        if "CYCLICAL_TURN" in tags:
            delta = 6.0
        elif "CYCLICAL_WATCH" in tags:
            delta = 2.0
        delta += float(cyc.get("pe_bias") or 0.0)
        if delta:
            breakdown.append({"item": "周期%s(%s)" % ("反转" if "CYCLICAL_TURN" in tags else "观察",
                                                     cyc.get("mode", "")), "delta": delta})
        for r in (cyc.get("reasons") or [])[:3]:
            reasons.append("  · %s" % r)

    total = float(base_score) + sum(float(b["delta"]) for b in breakdown)
    short_line = "%s%s  %.1f分" % (name or "", "(%s)" % code if code else "", total)
    contrib = "  ".join("%s%s%+.1f" % (b["item"], ":", b["delta"]) for b in breakdown)
    return {
        "code": code, "name": name, "score": round(total, 2),
        "breakdown": breakdown, "reasons": reasons,
        "one_line": short_line + (("  [%s]" % contrib) if contrib else ""),
    }

def classify_mainforce_phase(prof, env="oscillation", period=None):
    # 把主力画像转成「控盘相位 + 等待时机」标签（用户决策 2026-10-01：控盘用于时机，不加分）
    prof = prof or {}
    ctrl = prof.get("control") or {}
    mf = prof.get("main_force") or {}
    holder = prof.get("holder") or {}
    lhb = prof.get("lhb") or {}
    label = ctrl.get("label") or ""
    stage = mf.get("stage") or ""
    htypes = holder.get("types") or []
    ltype = lhb.get("type") or ""
    short = period in ("超短", "短线")
    pos60 = ctrl.get("pos60") or 0.0  # neg=below 60d high; <=-20 => low position
    low_pos = pos60 <= -20
    # 出货/派发：拉升出货(仍在高位拉抬)=>短线快出；纯派发(已跌回低位)=>回避
    # 游资优先（回测 2021-2026 全池16万采样：游资低位/出货前向最优，6年均5全正，
    # 故不因「出货」而否决游资；快进快出反而该在拉高派发段博弈反弹）
    if "游资" in label or ltype == "游资":
        if low_pos or stage == "DUMP" or "出货" in stage:
            return ("游资主导·快进快出", "游资低位/出货·反弹胜率最优", "entry")
        if short:
            return ("游资主导·快进快出", "砸出低点·等企稳反弹", "entry")
        return ("游资主导·快进快出", "短线动量·谨慎", "wait")
    if stage == "DUMP" or "出货" in stage or "派发" in stage:
        if low_pos:
            return ("高位派发·出货", "纯派发·回避不接飞刀", "avoid")
        return ("高位派发·出货", "拉升出货·短线快出", "entry")
    if stage == "BUILD" or "吸筹" in stage or "建仓" in stage:
        return ("主力吸筹", "等突破确认再跟", "wait")
    if stage == "PULL" or "拉升" in stage:
        if low_pos:
            return ("控盘拉升·低位启动", "低位启动·短线跟随", "entry")
        return ("控盘拉升·高位", "高位拉升·不追高", "wait")
    if stage == "WASH" or "锁仓" in label or "高控盘" in label or "洗盘" in label:
        if low_pos:
            return ("高控盘·锁仓", "低位洗盘·长线做T低吸高抛降成本", "hold")
        if short:
            return ("高控盘·锁仓", "已控盘已涨·等回调低吸", "wait")
        return ("高控盘·锁仓", "长线锁仓·不追高", "hold")
    longs = [t for t in htypes if t in ("国家队", "社保", "北向")]
    if longs:
        if short:
            return ("机构/长线资金", "已持仓·等回调", "wait")
        return ("机构/长线资金", "长线底仓·持有", "hold")
    if "机构票" in label:
        return ("机构票·多资金分散", "等时机·前向偏弱", "wait")
    if "多主力博弈" in label:
        return ("多主力博弈·非控盘", "两主力互掐·回避", "avoid")
    return ("中性·无控盘", "", "")
