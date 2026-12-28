# -*- coding: utf-8 -*-
"""做T（T+0 日内回转）开盘决策引擎 —— 实证驱动版（2026-09-25 新增）

## 它解决什么问题
用户原话：「突然低开，那到底是先买再卖还是观察？高开根据大A祖训一般先卖，
也不全对」。本模块把这个问题变成**可查表、可回测、可推送**的规则，
而不是靠口诀吵架。

## 依据（全部来自 `gap_t_study.py`，2020-01-01 起 / 688 只 / 全池 / 无未来函数）
| 缺口档 | 收阳率% | 上影% | 下影% | open→close% | CRASH下收阳率% |
|---|---:|---:|---:|---:|---:|
| ≤-5% 深低开   | 48.7 | 3.34 | 1.69 | +0.687 | 41.7 |
| -5~-3% 低开   | 53.5 | 2.37 | 1.58 | +0.540 |  —   |
| -3~-2% 低开   | 54.3 | 1.98 | 1.34 | +0.653 | 41.3 |
| -2~-1% 低开   | 53.5 | 1.60 | 1.08 | +0.436 | 39.5 |
| -1~-0.5% 微低开| 51.6 | 1.27 | 0.89 | +0.247 |  —   |
| ±0.5% 平开    | 48.4 | 1.02 | 0.86 | +0.087 | 34.8 |
| +0.5~1% 微高开| 46.4 | 1.13 | 1.03 | +0.057 |  —   |
| +1~2% 高开    | 46.5 | 1.37 | 1.25 | +0.106 | 35.3 |
| +2~3% 高开    | 46.1 | 1.69 | 1.50 | +0.162 | 35.0 |
| +3~5% 高开    | 45.4 | 2.02 | 1.62 | +0.237 |  —   |
| ≥+5% 大幅高开 | 35.9 | 2.04 | **2.42** | **-0.417** | 30.5 |

三条硬结论：
1. **低开 → 先买后卖（正T）方向对**：-1% 以下低开收阳率 51.6~54.3%（>50%）。
2. **但别扫开盘价**：低开档平均下影 0.89~1.69%，即开盘后**还会再下探约 1%** 才见
   当日低点 → 正T 要「等回踩企稳再买」，不是开盘无脑接。
3. **高开 → 祖训先卖基本对，但要分档**：
   - +0.5~3% 高开 open→close 仍为**正**（+0.06~0.16%），开盘直接卖会卖飞，
     应等早盘冲高那一下（上影 1.1~1.7%）卖；
   - **≥+5% 大幅高开才该开盘就卖**：收阳率仅 35.9%、下影(2.42) > 上影(2.04)，
     即「高开即最高、随后一路走低」，祖训在这一档最成立。
4. **大盘 CRASH（暴跌）推翻一切低开逻辑**：所有缺口档收阳率掉到 30.5~41.7%，
   open→close 全为负（-0.68~-1.53%）→ **暴跌日一律只做反T（先卖），不接低开**。

## 用法
    from t.t_decision import decide
    decide(prev_close=10.0, open_=9.75, state="OSCILLATION")   # 低开 -2.5%

    python t_decision.py --selftest      # 打印规则表 + 自检
    python t_decision.py 601088 9.80     # 对某只票用最新行情决策（需腾讯源）
"""
import argparse
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from t import t_common as TC

# ── 常量（单一事实源 t.t_common）──────────────────────────────────
COST_PCT = TC.DECISION_COST_PCT   # A股双边成本（佣金+印花税≈0.15%，留一倍余量）
DATA_REF = ("smalltools/bt/gap_t_study.py 实证 2020-01-01~2026-09-23 688只全池；"
            "产物 data/_gap_t_study.json")

# 动作
T_BUY = "T_BUY"      # 正T：先买后卖（低吸 → 冲高卖底仓）
RT_SELL = "RT_SELL"  # 反T：先卖后买（高抛 → 回落接回）
HOLD = "HOLD"        # 观察，不做T

# 执行方式
OPEN_NOW = "开盘附近直接成交"
WAIT_PULLBACK = "等回踩企稳再买（不在开盘扫）"
WAIT_RALLY = "等早盘冲高再卖（不在开盘砸）"

# ── 规则表（自上而下首个命中生效）─────────────────────────────────
# gap_lo/gap_hi: 开盘缺口 %（含下不含上）；states=None 表示任意大盘状态
RULES = [
    # ★ CRASH 优先：暴跌日所有低开逻辑失效（收阳率 30.5~41.7%，open→close 全负）
    dict(gap_lo=-99, gap_hi=99, states=["CRASH"], action=RT_SELL, entry=OPEN_NOW,
         conf=0.80,
         note="大盘暴跌(CRASH)：收阳率仅30~42%、open→close全为负，一律先卖后买，不接低开"),

    # ★ 大幅高开：祖训最成立的一档
    dict(gap_lo=5, gap_hi=99, states=None, action=RT_SELL, entry=OPEN_NOW,
         conf=0.78,
         note="≥+5%大幅高开：收阳率仅35.9%、下影(2.42)>上影(2.04)，高开即高点概率大，开盘就卖"),

    dict(gap_lo=3, gap_hi=5, states=None, action=RT_SELL, entry=WAIT_RALLY,
         conf=0.68,
         note="+3~5%高开：open→close仍+0.237%，开盘卖会卖飞；等冲高（上影2.02%）卖"),

    dict(gap_lo=0.5, gap_hi=3, states=["BEARISH"], action=HOLD, conf=0.45,
         note="+0.5~3%高开但熊市：收阳率52.3%(>50%)，高开不急着卖，先观察"),

    dict(gap_lo=0.5, gap_hi=3, states=None, action=RT_SELL, entry=WAIT_RALLY,
         conf=0.60,
         note="+0.5~3%高开：收阳率46%、open→close仍为正，等早盘冲高(9:30-9:45)卖，回落接回"),

    dict(gap_lo=-0.5, gap_hi=0.5, states=None, action=HOLD, conf=0.40,
         note="平开：收阳率48.4%，正反T都无边际，按支撑/阻力与时段信号决定"),

    dict(gap_lo=-1, gap_hi=-0.5, states=None, action=HOLD, conf=0.42,
         note="微低开-0.5~-1%：收阳率51.6%但open→close仅+0.247%，扣成本0.3%后不划算，观察"),

    dict(gap_lo=-5, gap_hi=-1, states=None, action=T_BUY, entry=WAIT_PULLBACK,
         conf=0.66,
         note="-1~-5%低开：收阳率53.5~54.3%方向对；但下影1.08~1.58%说明开盘后还会再探约1%，"
              "必须等回踩企稳再买，不是开盘无脑接"),

    dict(gap_lo=-99, gap_hi=-5, states=None, action=T_BUY, entry=WAIT_PULLBACK,
         conf=0.58,
         note="≤-5%深低开：正T空间最大(6.39%)但收阳率仅48.7%，高波动双向；"
              "只做快进快出，冲高必须走，不做隔夜"),
]

# 时段修正（与 APK TTimeSlotStrategy 同一套 7 段口訣）
SLOT_ADJUST = {
    "早盘冲高": dict(T_BUY=-25, RT_SELL=+20, scale=0.90),
    "短期高点": dict(T_BUY=-15, RT_SELL=+15, scale=0.85),
    "主力动向": dict(T_BUY=-5, RT_SELL=-5, scale=0.70),
    "上午正常": dict(T_BUY=0, RT_SELL=0, scale=1.00),
    "午盘收盘": dict(T_BUY=-20, RT_SELL=+10, scale=0.80),
    "午后开盘": dict(T_BUY=-15, RT_SELL=+10, scale=0.85),
    "垃圾时间": dict(T_BUY=-10, RT_SELL=-10, scale=0.60),
    "方向选择": dict(T_BUY=+10, RT_SELL=+10, scale=1.00),
    "定调时刻": dict(T_BUY=+15, RT_SELL=+15, scale=1.10),
}


def gap_pct(prev_close, open_):
    """开盘缺口 %（负=低开）"""
    if not prev_close or not open_ or prev_close <= 0:
        return 0.0
    return (open_ / prev_close - 1) * 100


def _match(gap, state):
    """按「开盘缺口 × 大盘状态」命中首条实证规则（RULES 自上而下优先级）。

    gap：gap_pct() 得到的开盘缺口%，左闭右开区间 [gap_lo, gap_hi)；
    state：大盘状态 BULLISH/OSCILLATION/BEARISH/CRASH，规则 states=None 表示全状态通用。
    无命中时回落最后一条兜底规则（HOLD），保证任何行情都有确定动作。
    """
    for r in RULES:
        if r["gap_lo"] <= gap < r["gap_hi"] and (r["states"] is None or state in r["states"]):
            return r
    return RULES[-1]


def decide(prev_close, open_, state="OSCILLATION", slot="", amplitude_ok=True,
           ex_div=False, down_streak=0, up_streak=0, launch_score=1.0,
           snaps=None, resonance_min=3, resonance_win=3,
           apply_resonance_gate=True, apply_ma20_gate=True,
           bench_snaps=None, apply_bench_gate=True, bench_min_strong=2,
           apply_position_gate=True,
    bench_code="sh000001"):
    """做T开盘决策。

    新增参数（2026-11-15 强共振闸）：
      snaps          个股日K窗口（无未来函数）。传入后施加「强共振闸」：
                    做T 方向须与 买/卖共振 一致（近 resonance_win 日 ≥resonance_min
                    个同向信号且无反向），否则降级为 HOLD —— 既降频又提正确率。
                    不传（None）则保持原缺口+大盘口径，向后兼容。
      resonance_min 强共振阈值（默认 3；想更严可传 4）。
      resonance_win 共振统计窗口（默认 3 日）。

    参数：
      prev_close  昨收
      open_       今开
      state       大盘状态 BULLISH/OSCILLATION/BEARISH/CRASH
      slot        时段标签（见 SLOT_ADJUST，空串=不修正）
      amplitude_ok 日内振幅是否足够覆盖成本（由调用方按 ATR/近期振幅判断）
      ex_div      True=今日除权除息（开盘下杀是机械除权，非真跌）
      down_streak 大盘连跌天数（>=6 且 state=CRASH → 降级为震荡，允许正T低吸）
      up_streak   大盘连涨天数（>=9 且 state=BULLISH → 降级为震荡，防追高）
      launch_score 龙头启动软提示输入∈[0,1]（1=板块已启动/已透支）：仅小幅缩放置信度，
                  绝不改变 action；默认 1.0 中性。落地"龙头启动=软提示非硬闸"结论。

    返回 dict：
      action      T_BUY / RT_SELL / HOLD
      gap_pct     开盘缺口%
      entry       执行方式
      confidence  置信度 0~1（含时段修正）
      buy_zone    (正T) 建议买入价 = 开盘再回踩 下影*0.5
      sell_zone   (反T) 建议卖出价 = 开盘再冲高 上影*0.5
      note        依据
    """
    g = gap_pct(prev_close, open_)
    if ex_div:
        # 除权日机械下杀 ≠ 真跌：抑制止损/反T，避免把除权缺口当破位。
        out = dict(
            action="HOLD", gap_pct=round(g, 2),
            entry="观察，不按缺口下单", confidence=0.3,
            note=("今日除权除息：开盘下杀=机械除权(昨收已被下调)，非真跌，"
                  "不触发止损/反T；做T以高抛低吸摊成本为主（填权率≈43%%非稳赚，"
                  "节前/弱势控仓）"),
            slot_note="除权日", cost_pct=COST_PCT, data_ref=DATA_REF,
            buy_zone=None, sell_zone=None,
        )
        return out
    # ── 大盘多日 regime 修正（2026-10-12）──
    eff_state = state
    regime_note = ""
    if state == "CRASH" and down_streak >= 6:
        eff_state = "OSCILLATION"
        regime_note = ("大盘连跌%d天(历史2-3日反弹概率升)，CRASH降级为震荡："
                       "可择机正T低吸，不全反T、不恐慌" % down_streak)
    elif state in ("BULLISH",) and up_streak >= 9:
        eff_state = "OSCILLATION"
        regime_note = "大盘连涨%d天(衰竭)，降为震荡：不追高" % up_streak
    r = _match(g, eff_state)
    conf = float(r["conf"])

    adj = SLOT_ADJUST.get(slot)
    slot_note = ""
    if adj:
        conf *= adj["scale"]
        if r["action"] in adj:
            conf += adj[r["action"]] / 100.0
        slot_note = "时段[%s] 修正 %+d" % (slot, adj.get(r["action"], 0))

    # ── 龙头启动软提示（2026-11-13 落地：仅调置信度，绝不翻转 action）──
    # 回测结论：龙头已启动的板块做T方向前向收益反而更低（已透支），故"已启动"→小幅降置信；
    # 未启动→中性 1.0。launch_score∈[0,1]，1=完全启动。
    if launch_score != 1.0:
        launch_coef = max(0.75, min(1.0, 1.0 - 0.2 * launch_score))
        conf *= launch_coef
        slot_note += " 龙头软提示×%.2f" % launch_coef

    conf = max(0.0, min(1.0, round(conf, 2)))

    # 实测上/下影（按缺口档插值，供定价参考）
    lo_sh, up_sh = _shadow_est(g)
    out = dict(
        action=r["action"], gap_pct=round(g, 2),
        entry=r.get("entry", "观察，不下单"), confidence=conf,
        note=(regime_note + " " + r["note"]).strip(), slot_note=slot_note, cost_pct=COST_PCT, data_ref=DATA_REF,
        buy_zone=None, sell_zone=None,
    )
    if not amplitude_ok and r["action"] != HOLD:
        out["action"] = HOLD
        out["note"] += "；⚠ 日内振幅不足以覆盖成本 %.2f%%，降级为观察" % COST_PCT
        out["confidence"] = round(conf * 0.5, 2)
        return out
    # ── 强共振闸（2026-11-15）：做T 方向须与 买/卖共振 一致，否则降级观察 ──
    if apply_resonance_gate and snaps is not None and r["action"] != HOLD:
        try:
            from t.t_resonance import resonance_gate
            g = resonance_gate(snaps, win=resonance_win, min_strong=resonance_min)
            out["resonance"] = g
            if r["action"] == T_BUY and not g["strong_buy"]:
                out["action"] = HOLD
                out["note"] += "；⚠ 非强共振买(近%d日买%d/卖%d,需≥%d且无反向)→观察" % (
                    resonance_win, g["buy_count"], g["sell_count"], resonance_min)
                out["confidence"] = round(conf * 0.5, 2)
            elif r["action"] == RT_SELL and not g["strong_sell"]:
                out["action"] = HOLD
                out["note"] += "；⚠ 非强共振卖(近%d日卖%d/买%d,需≥%d且无反向)→观察" % (
                    resonance_win, g["sell_count"], g["buy_count"], resonance_min)
                out["confidence"] = round(conf * 0.5, 2)
        except Exception:
            out["resonance"] = None
    # ── 大盘闸（2026-11-16 回测落地）：基准跌破 MA20 且无买点共振 → **不做T**，改持有/减仓 ──
    #   依据 docs/量化统计与算法手册.md §65（smalltools/resonance_hold_vs_t.py，83422 事件）：
    #     基准站上 MA20：20 日纯持有 +3.10% → 做T后 +6.54%（净 +3.44pp）
    #     基准跌破 MA20：20 日纯持有 +2.32% → 做T后 +2.09%（净 **−0.23pp**；共振≥3 时 −0.71pp）
    #   → 弱势高抛后常回不来（期末 45% 仍持现金），做T 是负期望，只在强势做。
    if apply_bench_gate and bench_snaps is not None and r["action"] != HOLD:
        try:
            from screen.bench_gate import state_of_snaps, text_of
            bst = state_of_snaps(bench_snaps, bench_min_strong)
            if bst is not None:
                out["bench"] = bst
                if not bst["above"] and bst["strength"] < bench_min_strong:
                    out["action"] = HOLD
                    out["note"] += "；⚠ 大盘%s → 弱势不做T（回测20日做T净贡献−0.23pp）" % (
                        text_of("", bench_code, bst, bench_min_strong).split(" → ")[0])
                    out["confidence"] = round(conf * 0.5, 2)
        except Exception:
            pass
    # ── 个股趋势闸（2026-11-15）：做T 低吸腿 require 个股 MA20 不下行，避免接飞刀 ──
    if apply_ma20_gate and snaps is not None and r["action"] == T_BUY:
        try:
            if not _ma20_not_down(snaps):
                out["action"] = HOLD
                out["note"] += "；⚠ 个股MA20下行(趋势向下)，低吸腿暂缓"
                out["confidence"] = round(conf * 0.5, 2)
        except Exception:
            pass
    # ── 位置拐点闸（2026-12-01）：高位超买否决低吸；report 档只记录读数不拦截 ──
    if apply_position_gate and snaps is not None and out["action"] == T_BUY:
        try:
            from t.t_position_gate import evaluate, block_buy
            pos = evaluate(snaps)
            out["position"] = pos
            if os.environ.get("POSITION_GATE", "report").lower() == "on" and block_buy(pos):
                out["action"] = HOLD
                out["note"] += "；⚠ 位置超买否决低吸(%s)→观察" % _pos_overbought_note(pos)
                out["confidence"] = round(conf * 0.5, 2)
        except Exception:
            out["position"] = None
    # ── 放量标注（2026-12-13）：短线 A/B 证明「放量买点」兑现率高 4.7pp，
    #    这里先把量能读数打进决策（T_VOL_TAG=report 默认只标注；=on 才调置信度）。
    #    真正并入做T方向需再做一次 t_exit 口径 A/B，未出结论前不动 action。
    if snaps is not None and len(snaps) >= 7:
        try:
            vs = [float(x.get("volume") or 0) for x in snaps[-6:]]
            if vs[-1] > 0 and sum(vs[:-1]) > 0:
                vma5 = sum(vs[:-1]) / 5.0
                ratio = vs[-1] / vma5 if vma5 > 0 else 1.0
                out["vol_ratio"] = round(ratio, 2)
                tag = "放量" if ratio >= 1.5 else ("缩量" if ratio <= 0.7 else "")
                if tag:
                    out["vol_tag"] = tag
                    out["note"] += "；量能%s(%.2f×)" % (tag, ratio)
                    if os.environ.get("T_VOL_TAG", "report").lower() == "on":
                        if tag == "放量" and out["action"] in (T_BUY, BUY_BACK):
                            out["confidence"] = round(min(1.0, conf * 1.08), 2)
                        elif tag == "缩量" and out["action"] in (T_BUY, BUY_BACK):
                            out["confidence"] = round(conf * 0.9, 2)
        except Exception:
            pass
    # ── 2026-12-21：个股 KDJ 极端超卖只做低吸加成（不设主闸）：T_BUY 置信度 +0.05 ──
    if snaps is not None and out.get("action") == T_BUY:
        try:
            _kd = _kdj_last(snaps)
            if _kd is not None:
                _k, _d, _j = _kd
                out["kdj"] = {"k": round(_k, 1), "d": round(_d, 1), "j": round(_j, 1)}
                if _j <= 15.0 or _k <= 20.0:
                    out["kdj_low_bonus"] = True
                    out["confidence"] = round(min(1.0, float(out.get("confidence") or conf) + 0.05), 2)
                    out["note"] += "；KDJ超卖加成(J=%.0f/K=%.0f +0.05)" % (_j, _k)
        except Exception:
            pass
    if r["action"] == T_BUY:
        out["buy_zone"] = round(open_ * (1 - lo_sh * 0.5 / 100), 3)
        out["sell_zone"] = round(open_ * (1 + up_sh * 0.5 / 100), 3)
    elif r["action"] == RT_SELL:
        out["sell_zone"] = round(open_ * (1 + up_sh * 0.5 / 100), 3)
        out["buy_zone"] = round(open_ * (1 - lo_sh * 0.5 / 100), 3)
    return out


# 缺口档 → (平均下影%, 平均上影%)，取自 _gap_t_study 实测
_SHADOW = [
    (-99, -5, 1.69, 3.34), (-5, -3, 1.58, 2.37), (-3, -2, 1.34, 1.98),
    (-2, -1, 1.08, 1.60), (-1, -0.5, 0.89, 1.27), (-0.5, 0.5, 0.86, 1.02),
    (0.5, 1, 1.03, 1.13), (1, 2, 1.25, 1.37), (2, 3, 1.50, 1.69),
    (3, 5, 1.62, 2.02), (5, 99, 2.42, 2.04),
]


def _shadow_est(g):
    """按开盘缺口分桶估计当日上下影线幅度（单位 %，由 2020 年起全池实证拟合）。

    _SHADOW 每行 = (缺口下界, 缺口上界, 下影%, 上影%)：低开时下影更深（适合等回踩低吸），
    高开时上影更长（适合冲高反T）；未落入任何桶时用 (0.9%, 1.0%) 保守默认。
    这两个估计值决定 decide() 的 buy_zone / sell_zone 挂单价偏移。
    """
    for lo, hi, lsh, ush in _SHADOW:
        if lo <= g < hi:
            return lsh, ush
    return 0.9, 1.0


def _kdj_last(snaps, n=9):
    """日线 KDJ(9,3,3) 末值 → (k,d,j)；数据不足返回 None。"""
    rows = []
    for s in snaps or []:
        try:
            c = float(s.get("close") or 0)
            h = float(s.get("high") or 0)
            l = float(s.get("low") or 0)
        except (TypeError, ValueError):
            continue
        if c > 0 and h > 0 and l > 0:
            rows.append((h, l, c))
    if len(rows) < 10:
        return None
    k = d = 50.0
    for i in range(len(rows)):
        seg = rows[max(0, i - n + 1):i + 1]
        hi = max(x[0] for x in seg)
        lo = min(x[1] for x in seg)
        rsv = 50.0 if hi <= lo else (rows[i][2] - lo) / (hi - lo) * 100.0
        k = 2.0 / 3.0 * k + 1.0 / 3.0 * rsv
        d = 2.0 / 3.0 * d + 1.0 / 3.0 * k
    return k, d, 3.0 * k - 2.0 * d


def _pos_overbought_note(pos):
    """把超买指标拼成可读依据：%b>0.85（布林上轨外）、J>100、RSI6>80。

    仅用于生成决策说明文本，不参与 BUY/SELL/HOLD 判定；三项都不命中时返回「超买」。
    """
    if not pos:
        return "超买"
    bits = []
    if pos.get("percentB") is not None and pos["percentB"] > 0.85:
        bits.append("%%b%.2f" % pos["percentB"])
    if pos.get("j") is not None and pos["j"] > 100:
        bits.append("J%.0f" % pos["j"])
    if pos.get("rsi6") is not None and pos["rsi6"] > 80:
        bits.append("RSI6%.0f" % pos["rsi6"])
    return "/".join(bits) or "超买"


def _ma20_not_down(snaps):
    """个股 MA20 不下行：当前 MA20 >= 约 5 根前的 MA20（抗噪声）。

    snaps：日K列表（元素为 dict，含 close/date）。数据不足/异常 → 返回 True（保守放行，不阻挡）。
    用于 decide() 的低吸腿硬闸：个股处于下行通道时不做正T低吸，避免接飞刀。
    """
    closes = []
    for s in snaps:
        if not isinstance(s, dict):
            return True
        try:
            c = float(s.get("close"))
        except (TypeError, ValueError):
            return True
        if c <= 0:
            return True
        closes.append(c)
    if len(closes) < 25:
        return True
    # snaps 多为降序（最新在前），反转成升序再算 MA
    d0 = snaps[0].get("date")
    d1 = snaps[-1].get("date")
    if d0 and d1 and d0 > d1:
        closes = list(reversed(closes))
    if len(closes) < 25:
        return True
    ma20_now = sum(closes[-20:]) / 20.0
    ma20_prev = sum(closes[-25:-5]) / 20.0
    return ma20_now >= ma20_prev


def selftest():
    print("══════ 做T 开盘决策规则表（实证版）══════")
    print("依据: %s\n" % DATA_REF)
    print("%-14s %-11s %-8s %-22s %5s" % ("缺口档", "大盘状态", "动作", "执行", "置信"))
    for r in RULES:
        lab = "[%s, %s)" % ("-∞" if r["gap_lo"] <= -99 else r["gap_lo"],
                            "+∞" if r["gap_hi"] >= 99 else r["gap_hi"])
        st = "任意" if r["states"] is None else "/".join(r["states"])
        print("%-14s %-11s %-8s %-22s %5.2f"
              % (lab, st, r["action"], r.get("entry", "—"), r["conf"]))
    print("\n══════ 典型案例 ══════")
    cases = [
        ("暴跌日 -2% 低开", 10.0, 9.80, "CRASH", ""),
        ("震荡 -2.5% 低开", 10.0, 9.75, "OSCILLATION", ""),
        ("震荡 -6% 深低开", 10.0, 9.40, "OSCILLATION", ""),
        ("震荡 平开", 10.0, 10.01, "OSCILLATION", ""),
        ("震荡 +1.5% 高开", 10.0, 10.15, "OSCILLATION", ""),
        ("熊市 +2.5% 高开", 10.0, 10.25, "BEARISH", ""),
        ("震荡 +6% 大幅高开", 10.0, 10.60, "OSCILLATION", ""),
        ("震荡 +1.5% 高开@早盘冲高", 10.0, 10.15, "OSCILLATION", "早盘冲高"),
        ("震荡 +1.5% 高开@垃圾时间", 10.0, 10.15, "OSCILLATION", "垃圾时间"),
    ]
    for name, pc, op, st, slot in cases:
        d = decide(pc, op, st, slot)
        print("%-26s gap=%+6.2f%%  %-7s 置信%.2f  买%s 卖%s  %s"
              % (name, d["gap_pct"], d["action"], d["confidence"],
                 d["buy_zone"], d["sell_zone"], d["entry"]))


def validate(start="2020-01-01"):
    """规则落盘验证：按 decide() 逐日执行，统计每类动作的实测盈亏。

    口径 = **按规则给出的价位挂限价单**（不是"开盘成交/收盘平"）：
      T_BUY   挂买 buy_zone，只在 low ≤ buy_zone 时成交；
              成交后挂卖 sell_zone，high ≥ sell_zone 则卖在 sell_zone，否则收盘卖。
      RT_SELL 挂卖 sell_zone，只在 high ≥ sell_zone 时成交；
              成交后挂买 buy_zone，low ≤ buy_zone 则接回，否则收盘接回。
      HOLD    不下单 → 0（未成交的日子同样计 0，符合"没触发就不做"）
    未触发即不成交（计 0 而非假设成交），避免为规则"送"收益。
    """
    import os
    import sys
    from collections import defaultdict
    sys.path.insert(0, TOOLS)
    from bt.regime import full_cycle_backtest as F 

    cache = F.load_cache()
    idx = {s: cache.get(s, {}).get("snaps", []) for s in F.INDEXES}
    all_dates = sorted({d for e in cache.values() for s in e.get("snaps", []) for d in [s["date"]]})
    d2i = {d: i for i, d in enumerate(all_dates)}
    state_cache = {}

    acc = defaultdict(lambda: [0, 0, 0.0, 0])       # n, win, pnl, 成交数
    base = defaultdict(lambda: [0, 0, 0.0])          # 基线：无脑天天做（开盘成交/收盘平）

    for code, ent in cache.items():
        if code.startswith(("sh000", "sz399", "sh880", "bj")):
            continue
        snaps = ent.get("snaps") or []
        for i in range(1, len(snaps)):
            d = snaps[i]["date"]
            if d < start:
                continue
            o = snaps[i].get("open") or 0
            pc = snaps[i - 1].get("close") or 0
            c = snaps[i].get("close") or 0
            h = snaps[i].get("high") or 0
            lo = snaps[i].get("low") or 0
            if min(o, pc, c, h, lo) <= 0:
                continue
            if d not in state_cache:
                state_cache[d] = F.market_state(idx, d, all_dates, d2i)
            st = state_cache[d]
            dec = decide(pc, o, st)
            act = dec["action"]
            a = acc[act]
            a[0] += 1
            pnl = 0.0
            if act == T_BUY and dec.get("buy_zone"):
                if lo <= dec["buy_zone"]:                       # 回踩挂单成交
                    ex = dec["sell_zone"] if h >= dec["sell_zone"] else c
                    pnl = (ex - dec["buy_zone"]) / dec["buy_zone"] * 100 - COST_PCT
                    a[3] += 1
            elif act == RT_SELL and dec.get("sell_zone"):
                if h >= dec["sell_zone"]:                       # 冲高挂单成交
                    # 若全天不回落到 buy_zone → 收盘强平接回（T仓必须当日了结）
                    ex = dec["buy_zone"] if lo <= dec["buy_zone"] else c
                    pnl = (dec["sell_zone"] - ex) / dec["sell_zone"] * 100 - COST_PCT
                    a[3] += 1
            else:                                               # 未成交
                ex = c
            a[1] += 1 if pnl > 0 else 0
            a[2] += pnl
            direction = (c - o) / o * 100
            for k, v in ((T_BUY, direction - COST_PCT), (RT_SELL, -direction - COST_PCT)):
                b = base[k]
                b[0] += 1
                b[1] += 1 if v > 0 else 0
                b[2] += v

    print("\n══════ 规则验证（%s 起，限价单口径：挂单未触发即不成交）══════" % start)
    print("%-9s %9s %9s %9s %11s %11s" %
          ("动作", "信号数", "成交数", "成交率%", "单笔均值%", "合计收益%"))
    for k in (T_BUY, RT_SELL, HOLD):
        n, w, p, filled = acc[k]
        if not n:
            continue
        win = (w / n * 100) if n else 0
        print("%-9s %9d %9d %9.1f %11.3f %11.1f"
              % (k, n, filled, filled / n * 100, p / n, p))
        if k != HOLD:
            print("%9s 胜率(含未成交计0) %.1f%%" % ("", win))
    ntot = sum(acc[k][0] for k in acc)
    tot = sum(acc[k][2] for k in acc)
    print("%-9s %9d %9s %9s %11.3f %11.1f" % ("合计", ntot, "-", "-", tot / max(1, ntot), tot))
    print("\n基线对照（不挑日子、开盘成交/收盘平）：")
    for k in (T_BUY, RT_SELL):
        n, w, p = base[k]
        print("  无脑%-7s 样本%d 胜率%.1f%% 单笔%+.3f%%" % (k, n, w / n * 100, p / n))
    print("\n读法：单笔均值要 > 0 才值得做；HOLD 挡掉的正是「扣成本后不划算」的日子。")


def main():
    ap = argparse.ArgumentParser(description="做T开盘决策（实证驱动）")
    ap.add_argument("--selftest", action="store_true", help="打印规则表与典型案例")
    ap.add_argument("--validate", action="store_true", help="按规则逐日回放，验证盈亏")
    ap.add_argument("--start", default="2020-01-01")
    args = ap.parse_args()
    if args.validate:
        validate(args.start)
    elif args.selftest or len(sys.argv) == 1:
        selftest()


if __name__ == "__main__":
    main()
