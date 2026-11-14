# -*- coding: utf-8 -*-
"""走势 → 算法路由 + 仓位算法（2026-11-14）。

用户口径：「针对不同走势的股票，选择最佳的算法进行操作」。
本模块把「走势判定」直接映射到「该用哪套算法 + 用多大仓位」，是 `_t_position.advice`
（只回答今天卖几成）之上的**策略选择层**。

理论来源（每条都对应实测，见 docs/量化统计与算法手册.md §64）；路由分支本身在
§66 用 `smalltools/_algo_ab_bt.py` 做了算法级 A/B 复核（每格实测 mean 见 `EXPECT`），
已按实测修正 4 处（走平前兆按指数分档 / 走平+强势转趋势跟随 / 破位+强势转趋势跟随 /
破位放量不再机械 T+1 出 / 上涨加速+跌透不砍到半仓）。

原始理论来源（每条都对应实测，见 §64）：
  · Wyckoff 派发 / Dow 三段论 / 二阶动量拐点 → 「上涨但斜率衰减(走平前兆)」档
     实测 5日 +0.31%、MAE -3.43%、跌5%概率 31.3% = 全样本最差 → 倒金字塔减仓(scale-out)
  · 趋势跟随 / 海龟（跌破均线=趋势结束） → 「上涨加速 + 所属板块指数上行」档
     实测 +0.47%，胜率仅 47.5% → 靠盈亏比与纪律，正金字塔加仓 + 破 MA20 全出
  · β / 相对强弱(RS) / 板块轮动 → 基准指数按板块选
     实测：创业板下行 × 个股「上涨加速」= -0.61%/胜41%（n=13258）→ 板块下行时禁止趋势加仓
  · 固定风险法（仓位 = 风险预算 ÷ 止损幅度）+ 1/4 凯利
     实测胜率/盈亏比 → 凯利 f* 与 1/4 凯利、按 MAE 反推固定风险仓位（下表常量）

仓位口径（都按**占总资金**计，只约束「新增/加仓」额度，不含已持有底仓）：
  · KELLY_Q   = 1/4 凯利（f* = p - q/b，p=实测胜率，b=实测盈亏比）
  · FIXED_RISK= 单笔风险 1% ÷ |实测 5 日 MAE|
  · 取两者较小值 → cap_pct
  · 正金字塔：首笔 40%cap，浮盈 +3% 加 30%cap，+6% 加 30%cap（越涨加得越少）
  · 倒金字塔：一次性减到 keep_pct，反弹到 MA20 附近再减一档

用法：
    from _strategy_router import route
    r = route(snaps, code="sh600141")
    print(r["line"])
    python smalltools/_strategy_router.py 600141 300750
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import _t_position as TP  # noqa: E402

# ── 实测校准（§64：717 只 × 2018 起 × 每 3 日采样；5 日前向）──
# 1/4 凯利 = f*/4，单位 = 总资金占比
KELLY_Q = {
    "上涨加速": 0.016,
    "走平前兆": 0.011,
    "走平": 0.011,
    "破位": 0.022,
    "下行": 0.014,
    "下跌·破MA60": 0.038,
}
# 固定风险：单笔风险 1% ÷ |实测 5 日 MAE|
FIXED_RISK = {
    "上涨加速": 0.295,
    "走平前兆": 0.292,
    "走平": 0.383,
    "破位": 0.350,
    "下行": 0.333,
    "下跌·破MA60": 0.389,
}
RISK_BUDGET = 0.01          # 单笔风险预算 1% 总资金

ALGO_CN = {
    "TREND_FOLLOW": "趋势跟随（海龟：站上MA20持有，破MA20全出）",
    "SCALE_OUT": "倒金字塔减仓（顶部一次减大部分）",
    "INTRA_T": "只做日内T（底仓不动，高抛低吸）",
    "PANIC_REBOUND": "恐慌反弹博弈（破位放量，卖3成当日回补、收回MA20再转趋势）",  # §66 改
    "LEFT_DIP_WAIT": "左侧等右侧（破位未放量，卖4成等收回MA20）",
    "STAND_ASIDE": "不参与（空仓/只留1成，等指数转强）",
}

# ── §66 算法级 A/B 实测（2026-11-14，smalltools/_algo_ab_bt.py，数据 data/_stats/algo_ab_bt.json）──
# 717 只 × 2018 起 × 每 3 日采样，入场=当日收盘，5 日前向，扣 0.16% 双边成本（按暴露摊销）。
# 值是**本金收益率 mean%**；括号内是该格实测最优（HOLD5/TREND/SCALE_OUT 三者同 5 日口径可比）。
# 读法：①「跌落/跌透」格 HOLD5 最肥（破位+跌透 +1.03%）；②「指数强势」格 TREND 明显更好
#      （走平+强势 TREND +0.63% vs 只做T +0.38%）；③走平前兆三格全 ≈0 或负，只能减仓不能进攻。
EXPECT = {
    ("上涨加速", "强势"): {"HOLD5": 0.68, "TREND": 0.99, "SCALE_OUT": 0.20, "best": "TREND"},
    ("上涨加速", "中线"): {"HOLD5": 0.09, "TREND": 0.06, "SCALE_OUT": 0.03, "best": "HOLD5"},
    ("上涨加速", "跌透"): {"HOLD5": 0.52, "TREND": 0.13, "SCALE_OUT": 0.15, "best": "HOLD5"},
    ("下行", "强势"): {"HOLD5": 0.68, "TREND": 1.03, "SCALE_OUT": 0.20, "best": "TREND"},
    ("下行", "中线"): {"HOLD5": 0.53, "TREND": 0.76, "SCALE_OUT": 0.16, "best": "TREND"},
    ("下行", "跌透"): {"HOLD5": 0.03, "TREND": -0.29, "SCALE_OUT": 0.01, "best": "HOLD5"},
    ("破位", "强势"): {"HOLD5": -0.17, "TREND": 0.05, "SCALE_OUT": -0.05, "best": "TREND"},
    ("破位", "中线"): {"HOLD5": 0.26, "TREND": 0.04, "SCALE_OUT": 0.08, "best": "HOLD5"},
    ("破位", "跌透"): {"HOLD5": 1.03, "TREND": 0.10, "SCALE_OUT": 0.31, "best": "HOLD5"},
    ("走平", "强势"): {"HOLD5": 0.38, "TREND": 0.63, "SCALE_OUT": 0.12, "best": "TREND"},
    ("走平", "中线"): {"HOLD5": -0.09, "TREND": 0.09, "SCALE_OUT": -0.03, "best": "TREND"},
    ("走平", "跌透"): {"HOLD5": 0.10, "TREND": -0.29, "SCALE_OUT": 0.03, "best": "HOLD5"},
    ("走平前兆", "强势"): {"HOLD5": -0.15, "TREND": -0.11, "SCALE_OUT": -0.04, "best": "CASH"},
    ("走平前兆", "中线"): {"HOLD5": 0.06, "TREND": -0.18, "SCALE_OUT": 0.02, "best": "HOLD5"},
    ("走平前兆", "跌透"): {"HOLD5": 0.79, "TREND": 0.05, "SCALE_OUT": 0.24, "best": "HOLD5"},
}


def expect_of(stage, idx_label):
    """该格实测期望（%）；无样本返回 None。"""
    return EXPECT.get((stage, idx_label))


def _cap(stage):
    """新增/加仓额度上限（占总资金）= min(1/4 凯利, 固定风险仓位)。"""
    k = KELLY_Q.get(stage, KELLY_Q["走平"])
    f = FIXED_RISK.get(stage, FIXED_RISK["走平"])
    return round(min(k, f), 3), k, f


def pick_algo(stage, idx_label, vol_ratio, pos60, above60,
              idx_name="大盘", slope=None, slope_prev=None, cap_pct=0.0):
    """纯函数：走势档 + 所属指数三态 + 放量 + 位置 → (算法, 留成数, 加仓计划, 理由)。

    从 `route()` 抽出，供 `smalltools/_algo_ab_bt.py` 逐样本复算「路由会选什么」，
    保证 A/B 回测与生产路由**同源**（改这里 = 改生产，不会口径漂移）。
    """
    idx_weak = idx_label == "跌透"
    idx_strong = idx_label == "强势"
    vr = vol_ratio or 0.0
    pos = pos60 if pos60 is not None else 0.5
    if above60 and idx_weak and vr >= TP.HEAVY_VOL and pos >= 0.6:
        return ("STAND_ASIDE", 0.1, "禁止加仓（等所属板块指数转强）",
                "仍在MA60上方+%s指数走弱+放量滞涨(量比%.1f)=最危险格" % (idx_name, vr))
    if stage == "走平前兆":
        if idx_strong:
            # §66：该格三个 5 日动作实测全负（HOLD5 -0.15 / TREND -0.11 / 减仓 -0.04）→ 越低仓越好
            return ("SCALE_OUT", 0.2, "禁止加仓（该格实测全为负，能减就再减）",
                    "MA20斜率衰减+%s指数强势：实测 HOLD5 -0.15%% / TREND -0.11%% / 减仓 -0.04%%" % idx_name)
        keep_pre = 0.5 if idx_weak else 0.3
        note = ("该格实测 HOLD5 +0.79%（跌透后衰减仍偏正，别砍太狠）" if idx_weak
                else "该格实测 HOLD5 +0.06% ≈ 无收益，减仓只为降波动")
        return ("SCALE_OUT", keep_pre, "禁止加仓（走平前兆不加，等重新加速或回踩MA20站稳）",
                "MA20 斜率由%+.2f%%衰减到%+.2f%%（二阶动量拐点/派发初期）；%s"
                % (slope_prev or 0.0, slope or 0.0, note))
    if stage == "走平" and idx_weak:
        return ("SCALE_OUT", 0.3, "禁止加仓", "MA20 走平+%s指数走弱" % idx_name)
    if stage == "走平" and idx_strong:
        # §66：走平+指数强势 = 上升中继，TREND +0.63% 远优于只做T +0.38%
        return ("TREND_FOLLOW", 0.7, "不再减仓；破 MA20 才出（正金字塔小仓加）",
                "MA20走平但%s指数强势：实测 TREND +0.63%% / 只做T +0.38%%，按趋势跟随" % idx_name)
    if stage == "破位":
        if vr >= TP.HEAVY_VOL:
            # §66 表4：该子集 隔日卖 +0.10%，拿到 5 日 +0.95%，站回MA20继续持有 +0.44%/1.5日（日均最高）
            return ("PANIC_REBOUND", 0.7,
                    "当日回补做T，**站回 MA20 前别死拿、站回后按趋势持有**（不要机械 T+1 出）",
                    "放量破位(量比%.1f)=恐慌盘：实测隔日卖仅 +0.10%%、拿 5 日 +0.95%%" % vr)
        if idx_strong:
            # §66：破位+指数强势，左侧等待是最差（SCALE_OUT -0.05% / LEFT_DIP_WAIT -0.05%）vs TREND +0.05%
            return ("TREND_FOLLOW", 0.6, "按趋势跟随，收回 MA20 即持有，再破再出",
                    "破位但%s指数强势：实测 TREND +0.05%% vs 减仓 -0.05%%，不该在此左侧等待" % idx_name)
        return ("LEFT_DIP_WAIT", 0.6, "等收回MA20再谈加仓",
                "跌破MA20且MA20下行但未放量（实测 5日 +0.55%，不砍最低点）")
    if stage == "上涨加速" and idx_strong:
        return ("TREND_FOLLOW", 0.8,
                ("正金字塔：首笔40%%上限，浮盈+3%%加30%%，+6%%加30%%（单票新增≤%.1f%%总资金）"
                 % (cap_pct * 100)),
                "上涨加速+%s指数强势：趋势跟随，破MA20全出" % idx_name)
    if stage == "上涨加速" and not idx_weak:
        return ("INTRA_T", 0.7, "不加仓（指数未强势，只做日内T）",
                "上涨加速但%s指数仅%s：持有+高抛低吸" % (idx_name, idx_label))
    if stage == "上涨加速":
        return ("SCALE_OUT", 0.7, "禁止加仓（板块走弱，但不建议砍到半仓以下）",
                "个股上涨加速但%s指数%s：实测该格 HOLD5 +0.52%% 最肥（减到 0.3 只剩 +0.15%%），"
                "故只降一档防补跌" % (idx_name, idx_label))
    if pos <= TP.LOW_POS and idx_weak:
        return ("INTRA_T", 0.6, "只做日内回补，不加底仓",
                "低位+%s指数跌透：低吸高抛降成本" % idx_name)
    return ("INTRA_T", 0.6,
            "%s（新增≤%.1f%%总资金）" % ("可小仓试" if not idx_weak else "只做T", cap_pct * 100),
            "震荡区：底仓做T为主")


def route(snaps, code=None, label=None, store=None, price=None):
    """走势 → (算法, 保留成数, 加仓计划, 新增仓位上限)。"""
    t = TP.trend_of(snaps)
    if t.get("trend") == "未知":
        return {"ok": False, "algo": "INTRA_T", "algo_cn": ALGO_CN["INTRA_T"],
                "keep_pct": 0.5, "cap_pct": 0.0, "add_plan": "不加仓",
                "line": "🧭 算法：数据不足，先按常规做T（不加仓）"}

    st = TP.slope_stage(snaps, price=price)
    stage = st.get("stage") or "走平"
    vr = TP.vol_ratio(snaps)
    bs = TP.board_state(code, store) if code else {"idx_name": "大盘", "idx_label": label or "中线"}
    idx_label = label or bs.get("idx_label") or "中线"
    idx_name = bs.get("idx_name", "大盘")
    px = float(price) if price else (t.get("price") or 0.0)
    pos = t.get("pos60") if t.get("pos60") is not None else 0.5
    ma60 = t.get("ma60") or 0.0
    above60 = bool(ma60 and px >= ma60 * TP.BREAK_MA60)

    # 仓位表键：破位且已跌破 MA60 → 用「下跌·破MA60」那行（凯利更高但波动也大）
    cap_key = "下跌·破MA60" if (stage == "破位" and ma60 and px < ma60) else stage
    cap, kelly_q, fixed = _cap(cap_key)

    algo, keep, add_plan, why = pick_algo(
        stage, idx_label, vr, pos, above60, idx_name=idx_name,
        slope=st.get("slope"), slope_prev=st.get("slope_prev"), cap_pct=cap)

    line = "🧭 算法：%s ｜留%d成｜%s ← %s" % (ALGO_CN[algo], round(keep * 10), add_plan, why)
    return {"ok": True, "algo": algo, "algo_cn": ALGO_CN[algo], "keep_pct": keep,
            "add_plan": add_plan, "why": why, "line": line,
            "stage": stage, "cap_key": cap_key, "trend": t.get("trend"), "pos60": pos,
            "idx_name": idx_name, "idx_label": idx_label, "vol_ratio": round(vr, 2),
            "cap_pct": cap, "kelly_quarter": kelly_q, "fixed_risk": fixed,
            "risk_budget": RISK_BUDGET, "expect": expect_of(stage, idx_label)}


def main(argv=None):
    import argparse
    import json

    ap = argparse.ArgumentParser()
    ap.add_argument("codes", nargs="*")
    a = ap.parse_args(argv)

    import _kline_store as KS
    store = KS.load_store() or {}
    codes = a.codes
    if not codes:
        from _t_range import holdings_paths
        for p in holdings_paths():
            try:
                with open(p, encoding="utf-8") as f:
                    codes += [h.get("code") for h in (json.load(f) or []) if h.get("code")]
            except Exception:  # noqa: BLE001
                pass
    import _t_range as TR
    for c in dict.fromkeys(codes):
        full = TR.full_code(c)
        snaps = ((store.get(full) or {}).get("snaps")
                 or (store.get("sh" + c[-6:]) or {}).get("snaps")
                 or (store.get("sz" + c[-6:]) or {}).get("snaps") or [])
        if not snaps:
            print("%-8s 无K线" % c)
            continue
        r = route(snaps, code=full, store=store)
        print("%-8s %s" % (c, r["line"]))
        if r.get("ok"):
            print("         仓位算法：1/4凯利 %.1f%% ｜ 固定风险 %.1f%% ｜ 取小 %.1f%%（单笔风险预算 %.0f%%）"
                  % (r["kelly_quarter"] * 100, r["fixed_risk"] * 100, r["cap_pct"] * 100,
                     r["risk_budget"] * 100))
            e = r.get("expect") or {}
            if e:
                print("         该格实测(§66)：HOLD5 %+.2f%% ｜ TREND %+.2f%% ｜ 减仓 %+.2f%%"
                      % (e.get("HOLD5", 0.0), e.get("TREND", 0.0), e.get("SCALE_OUT", 0.0)))


if __name__ == "__main__":
    main()
