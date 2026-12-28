# -*- coding: utf-8 -*-
"""做T 次日交易范围预测 + 早盘情绪修正（2026-09-25 新增）

## 它解决什么问题
用户原话：「前一个交易日需要做预测一个交易范围，但是第二天要根据大盘高开低开
以及环境情绪来决定」。

现有 `_t_decision.decide(prev_close, open_, state)` 是**开盘后**决策（必须有 open_），
给的是「正T/反T/观望 + 买卖区」。本模块补的是它前面那一步：

  T-1 收盘后 → predict_range() 预测次日 [低, 高] 交易范围 → 落盘计划
  T  日开盘  → refine() 用「大盘缺口 + 板块 + 情绪」修正范围 → 调用 _t_decision 定方向

## 预测口径（不用未来函数，只用截至 T-1 的数据）
近 N 日（默认 20）真实振幅 amp = (high - low) / prev_close，取**中位数**（抗单边毛刺）；
再算振幅中「开盘价之上」的占比 up_share = (high - open) / (high - low)，用来把振幅
不对称地分配到上下两侧 —— 这样预测出的高低点不是简单对称 ±amp，而是贴合该票
惯有的日内形态（高开票通常上影大、低开票通常下影大）。

## 情绪修正（T 日早盘实际发生后才可用）
  market_gap  大盘（上证）开盘涨跌幅%
  sector_chg  个股所属板块开盘涨跌幅%
  breadth     涨跌家数比（>1 表示涨多跌少；None=未知）
情绪档 PANIC/WEAK/NEUTRAL/STRONG/EUPHORIA 影响两件事：
  1. 区间整体平移（情绪好→重心上移）
  2. 区间宽度缩放（恐慌/亢奋都放大波动，平静收窄）
最后交 `_t_decision.decide()` 定方向，本模块只负责「价位区间」。

## 用法
  python smalltools/t/t_range.py 601001                      # T-1：预测次日范围
  python smalltools/t/t_range.py 601001 --save               # 落盘 data/t_plans/
  python smalltools/t/t_range.py 601001 --open 9.85 --market-gap -0.8 --sector -1.2
                                                            # T 日：带开盘/情绪修正
  python smalltools/t/t_range.py --plan                      # 列出已落盘的计划
"""
import argparse
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from datetime import datetime

sys.path.insert(0, HERE)

REPO_ROOT = os.path.dirname(HERE)
PLAN_DIR = os.path.join(REPO_ROOT, "data", "t_plans")

# 做T单边成本（印花税+佣金+滑点），振幅不足以覆盖则不该做
COST_PCT = 0.30
# 2026-10-16 振幅体制统计落地（全池 17.2 万窗口，见 docs/量化统计与算法手册.md §4.9⑩）：
#   近20日振幅 A20 < 2.5% 的票，未来20日振幅仅 2.62%、只有 25% 的窗口能到 3%
#   → 空间覆盖不了成本+利润，做T池应直接排除；原阈值只有 0.6%（≈无效）
MIN_AMP_T = 2.5
# 情绪档 → (重心平移系数, 宽度缩放)
MOOD_SCALE = {
    "PANIC":    (-0.45, 1.25),
    "WEAK":     (-0.20, 1.10),
    "NEUTRAL":  (0.00, 1.00),
    "STRONG":   (+0.20, 1.10),
    "EUPHORIA": (+0.40, 1.25),
}


def full_code(code):
    """6 位裸代码 → sh/sz 前缀（kline_store / 腾讯源口径）。"""
    c = (code or "").strip()
    if c.startswith(("sh", "sz", "bj")):
        return c
    if len(c) == 6 and c.isdigit():
        return ("sh" if c[0] in "56" else ("bj" if c[0] in "48" else "sz")) + c
    return c


def snaps_of(code, days=160):
    """按票取最近 days 根日线（kline_store 分片优先，绝不静默回退全量）。

    2026-12-24 修：原实现经 `review.review_tools._Bars` 取数，该模块导入
    `report.table_img` 在 bootstrap 改写 sys.path 后失败，异常被这里静默吞掉
    → build_plan / batch / refine 全部返回「K线不足」，T-1 做T区间计划落盘为空
    （data/t_plans/2026-12-23.json 只剩 error）。改走单一事实源 kline_store
    的分片接口，缺票就是缺票，不付 400MB 全量代价。
    """
    try:
        from kline.kline_store import load_store_for
        st = load_store_for([full_code(code)], bars=days) or {}
        for _k, v in st.items():
            return (v or {}).get("snaps") or []
    except Exception:  # noqa: BLE001
        return []
    return []


def _median(xs):
    """中位数（做T振幅/上下影估计的抗异常值统计量），空列表返回 0.0。"""
    xs = sorted(xs)
    n = len(xs)
    if not n:
        return 0.0
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2.0


def amp_regime(snaps, lookback=20):
    """振幅体制判定（2026-10-16 全池实证落地，见 docs/量化统计与算法手册.md §4.9）。

    把「股票当前处于振幅周期的哪一段」量化出来，供做T选票与选股闸门直接用：
      · A20   近20日振幅中位数（%）
      · rel   A20 / 过去约250日 A20 中位数（相对自身常态的倍数）
      · grp   沉寂(低振幅) / 收缩中 / 扩张启动 / 高位活跃 / 常态
      · zone  价位（低位<= -20%，中位 -20~-5%，高位> -5%；相对近60日高点）

    实证（17.2万窗口，2020-2026，无未来函数）：
      · 做T空间：A20<1.5%→前向20日振幅仅1.55%（4.4%窗口≥3%）；A20≥7%→7.75%（99.6%）；
        即 A20<2.5% 基本没有做T空间 → MIN_AMP_T 门槛。
      · 方向：低位/跌后「扩张启动」最强（20日 +9.05%、胜率62.8%）；
        「高位活跃」反而负超额（20日 -0.68%、胜率41.1%）→ 只做反T不格局。
    """
    if len(snaps) < lookback + 3:
        return {"grp": "常态", "note": "数据不足，按常态处理", "a20": None, "rel": None,
                "zone": "未知", "t_ok": True}
    a20s = []
    for i in range(lookback - 1, len(snaps)):
        vals = []
        for j in range(i - lookback + 2, i + 1):
            if j < 1:
                continue
            pc = float(snaps[j - 1].get("close") or 0)
            hi = float(snaps[j].get("high") or 0)
            lo = float(snaps[j].get("low") or 0)
            if pc > 0 and hi > 0 and lo > 0:
                vals.append((hi - lo) / pc * 100)
        if vals:
            a20s.append(_median(vals))
    if len(a20s) < 2:
        return {"grp": "常态", "note": "数据不足，按常态处理", "a20": None, "rel": None,
                "zone": "未知", "t_ok": True}
    a20 = a20s[-1]
    n = len(a20s)
    idxs = [n - 1 - k * 20 for k in range(13) if n - 1 - k * 20 >= 0]
    base = _median([a20s[i] for i in idxs]) or 1e-9
    rel = a20 / base
    a20p = a20s[n - 21] if n >= 21 else None
    if rel <= 0.75 and a20 <= 3.0:
        grp = "沉寂(低振幅)"
    elif a20p and a20p > 0 and a20 / a20p <= 0.70:
        grp = "收缩中"
    elif a20p and a20p > 0 and a20 / a20p >= 1.50 and a20 >= 3.0:
        grp = "扩张启动"
    elif rel >= 1.50 and a20 >= 5.0:
        grp = "高位活跃"
    else:
        grp = "常态"
    hi60 = max((float(b.get("high") or 0) for b in snaps[-60:]), default=0.0)
    c = float(snaps[-1].get("close") or 0)
    pos60 = (c / hi60 - 1) * 100 if hi60 else 0.0
    zone = "低位" if pos60 <= -20 else ("中位" if pos60 <= -5 else "高位")
    t_ok = a20 >= MIN_AMP_T
    if grp == "扩张启动" and zone in ("低位", "中位"):
        note = "%s+%s：主力进场概率高，优先做T（20日 +9.05%%/胜率62.8%%）" % (grp, zone)
    elif grp == "高位活跃" or (zone == "高位" and rel >= 1.2):
        note = "%s+%s：多为派发/高潮，只做反T高抛不格局（20日 -0.68%%/胜率41.1%%）" % (grp, zone)
    elif zone == "高位" and a20 < 2.5:
        note = "高位+极静：无人问津易阴跌（60日 -5.14%%），做T空间也不足"
    elif not t_ok:
        note = "振幅 A20=%.2f%% < %.1f%%：空间不足，不建议做T" % (a20, MIN_AMP_T)
    else:
        note = "%s+%s：振幅 %.2f%%（自身常态 %.2f 倍）" % (grp, zone, a20, rel)
    return {"grp": grp, "rel": round(rel, 2), "a20": round(a20, 2), "zone": zone,
            "pos60": round(pos60, 1), "t_ok": t_ok, "note": note}


def predict_range(snaps, lookback=20, ex_div_gap=None, market_shift=0.0, live=None,
                  market_bias=0.0, sentiment=0.0, macro_risk=0.0, gap_open=0.0, capital_flow=0.0):
    """T-1 预测次日交易范围（纯历史统计，无未来函数）。

    返回 dict：base(昨收) / pred_low / pred_high / amp_pct / up_share / enough

    ex_div_gap：除权除息日的机械缺口（= 实时今开/kline_store末根昨收 - 1，负值）。
        提供时，最后一根 bar 的前收是被除权抬高的价，改用今开作基准去失真，
        避免除权日振幅被虚假放大、range 失真。
    live：实时价（盘中传入）。提供时以实时价为中枢展开区间，保证低吸在均价下方、
        高抛在均价上方（正T：下方买/上方卖），避免末根收盘与实时价脱节时整条带悬浮。
    market_bias / sentiment / capital_flow / macro_risk：多因子环境偏移（均取 ±1），
        2026-10-15 用户需求，向后兼容（默认全 0 不影响旧调用）。权重：
        market_bias 0.6（大盘支撑）> sentiment 0.25（情绪/量能）> capital_flow 0.18（资金流）
        > macro_risk 0.12（外围/宏观）。合成后与 market_shift 叠加平移中枢。
    gap_open：今开相对昨收（±，如 -0.01=低开1%）。非对称修正低吸/高抛区间：
        高开→低吸区间上移、高抛区间更高（偏正T）；低开→反向。
    """
    if len(snaps) < lookback + 2:
        return None
    amps, ups = [], []
    last_i = len(snaps) - 1
    for i in range(len(snaps) - lookback, len(snaps)):
        b, p = snaps[i], snaps[i - 1]
        try:
            hi = float(b.get("high") or 0)
            lo = float(b.get("low") or 0)
            op = float(b.get("open") or 0)
            pc = float(p.get("close") or 0)
        except (TypeError, ValueError):
            continue
        if not (hi and lo and pc) or hi <= lo:
            continue
        pc_use = op if (ex_div_gap is not None and i == last_i) else pc
        amps.append((hi - lo) / pc_use * 100)
        ups.append((hi - op) / (hi - lo) if op else 0.5)
    if not amps:
        return None
    amp = _median(amps)
    up = sum(ups) / len(ups)
    base = float(snaps[-1].get("close") or 0)
    # 2026-10-15：实时价优先作中枢（低吸在均价下方/高抛在上方）
    if live is not None:
        try:
            lv = float(live)
            if lv > 0:
                base = lv
        except (TypeError, ValueError):
            pass
    if not base:
        return None
    up = min(max(up, 0.15), 0.85)   # 防极端
    # 多因子环境偏移（2026-10-15 用户需求，向后兼容：默认全 0 不影响旧调用）
    # market_bias 大盘支撑(±1) / sentiment 情绪(±1) / capital_flow 资金流(±1) / macro_risk 外围(±1)
    bias = max(-0.6, min(0.6, 0.6 * market_bias + 0.25 * sentiment
                          + 0.18 * capital_flow + 0.12 * macro_risk))
    # market_shift：大盘连跌→重心下移（防过早接飞刀）；连涨衰竭→下移（防追高）。
    # 量纲同 MOOD_SCALE 的 shift（占振幅比例），由 regime_shift_pct 给出，默认 0。
    shift = (market_shift or 0.0) + bias
    center = base * (1 + shift * amp / 100)
    # 今开相对昨收(gap_open, ±) → 非对称修正低吸/高抛区间
    # 高开：低吸区间上移(更难接)、高抛区间更高；低开反之（偏正T/反T 自适应）。
    g = max(-0.5, min(0.5, gap_open))
    lo_f = amp * (1 - up) / 100.0
    hi_f = amp * up / 100.0
    if g > 0:
        pred_low = center * (1 - lo_f * (1 - 0.3 * g))
        pred_high = center * (1 + hi_f * (1 + 0.5 * g))
    else:
        a = -g
        pred_low = center * (1 - lo_f * (1 + 0.3 * a))
        pred_high = center * (1 + hi_f * (1 - 0.5 * a))
    return {
        "base": round(base, 3),
        "pred_low": round(pred_low, 3),
        "pred_high": round(pred_high, 3),
        "amp_pct": round(amp, 2),
        "up_share": round(up, 3),
        # 2026-10-16 落地：振幅门槛由「2倍成本(0.6%)」收紧到 MIN_AMP_T(2.5%)，
        # 实证依据 §4.9⑩ —— A20<2.5% 的票前向振幅仅 2.62%、仅 25% 窗口≥3%，做T赚不到钱。
        "enough": amp >= max(COST_PCT * 2, MIN_AMP_T),
        # 注意键名 amp_regime：plan["regime"] 已被「大盘连跌/连涨」占用（build_plan），勿混用
        "amp_regime": amp_regime(snaps, lookback),
        "market_shift": round(shift, 3),
        "env_bias": round(bias, 3),
        "asof": str(snaps[-1].get("date") or ""),
    }


def mood_of(market_gap=0.0, sector_chg=0.0, breadth=None, down_streak=0, up_streak=0):
    """大盘缺口 + 板块 + 涨跌家数比 + 大盘多日连跌/连涨 → 情绪档 + 说明。"""
    score = 0.0
    if market_gap <= -1.5:
        score -= 1.0
    elif market_gap <= -0.5:
        score -= 0.5
    elif market_gap >= 1.5:
        score += 1.0
    elif market_gap >= 0.5:
        score += 0.5
    if sector_chg <= -2.0:
        score -= 0.6
    elif sector_chg >= 2.0:
        score += 0.6
    if breadth:
        if breadth >= 2.0:
            score += 0.5
        elif breadth <= 0.5:
            score -= 0.5
    # 大盘多日 regime：连跌深→反弹预期(抬升情绪)；连涨久→衰竭(压低情绪)
    score += streak_bias(down_streak, up_streak)
    score = max(-1.6, min(1.6, score))
    if score <= -1.0:
        name = "PANIC"
    elif score <= -0.3:
        name = "WEAK"
    elif score < 0.3:
        name = "NEUTRAL"
    elif score < 1.0:
        name = "STRONG"
    else:
        name = "EUPHORIA"
    return {"mood": name, "score": round(score, 2),
            "note": "大盘%+.2f%% 板块%+.2f%% 连跌%d/连涨%d" % (market_gap, sector_chg, down_streak, up_streak)}


def apply_mood(rng, mood):
    """把情绪平移/缩放应用到预测区间。"""
    shift, widen = MOOD_SCALE.get(mood["mood"], (0.0, 1.0))
    amp = rng["amp_pct"] * widen
    base = rng["base"]
    up = rng["up_share"]
    # 情绪好 → 重心上移（按振幅的比例平移）
    center = base * (1 + shift * amp / 100)
    return {
        "pred_low": round(center * (1 - amp * (1 - up) / 100), 3),
        "pred_high": round(center * (1 + amp * up / 100), 3),
        "amp_pct": round(amp, 2),
        "shift_pct": round(shift * rng["amp_pct"], 2),
        "widen": widen,
    }


# ── 大盘多日连跌/连涨（regime）层（2026-10-12 用户需求）────────────
# 此前做T 只看个股近 5/10/20 日振幅，忽略大盘连续下跌/上涨。实证
# （kline_store close-to-close 全历史）：
#   科创50 连跌>=6天 → 次日 +0.94% / 胜率66.7%（n=15，最敏感）
#   上证  连跌>=8天 → 次日 +0.62% / 胜率83.3%（n=6）；连跌8-9天后3日 +1.36%
#   创业板 连跌8-9天后3日 +1.70% / 胜率100%（n=6）
#   连涨>=9~11天 → 衰竭（次日弱/负，不宜追高）
# 结论：连跌越深→反弹概率越高（做T 可偏正T低吸，但仍是下行中需谨慎）；
#       连涨越久→越衰竭（不追高）。
INDEX_REGIME = ["sh000001", "sh000688", "sz399006", "sh000300"]


def _index_streaks(snaps, tail=80):
    """末段连跌/连涨天数（close-to-close 日收益）。"""
    rets = []
    for i in range(1, min(len(snaps), tail + 1)):
        a = snaps[i - 1].get("close"); b = snaps[i].get("close")
        if a and b and a > 0:
            rets.append((b / a - 1) * 100)
    d = u = 0
    for r in reversed(rets):
        if r < 0: d += 1
        else: break
    for r in reversed(rets):
        if r > 0: u += 1
        else: break
    return d, u


def market_streak():
    """大盘（上证/科创50/创业板/沪深300）连跌/连涨天数 + 反弹/衰竭评分。

    返回 dict：ok / down_streak(各指数最大连跌) / up_streak(最大连涨) /
    per{code:{down,up}} / rebound(0~1) / exhaust(0~1) / label。
    kline_store 不可用时 ok=False（调用方降级为不修正）。
    """
    try:
        from kline.kline_store import load_store
        st = load_store()
    except Exception:  # noqa: BLE001
        return {"ok": False}
    down_max = up_max = 0
    per = {}
    for c in INDEX_REGIME:
        sn = (st.get(c) or {}).get("snaps", [])
        if len(sn) < 5:
            continue
        d, u = _index_streaks(sn)
        per[c] = {"down": d, "up": u}
        down_max = max(down_max, d); up_max = max(up_max, u)
    if down_max >= 8:
        rebound = 0.8
    elif down_max >= 6:
        rebound = 0.6
    elif down_max >= 4:
        rebound = 0.3
    else:
        rebound = 0.0
    if up_max >= 11:
        exhaust = 0.9
    elif up_max >= 9:
        exhaust = 0.6
    else:
        exhaust = 0.0
    if down_max >= 6:
        label = "大盘连跌(反弹窗口)"
    elif up_max >= 9:
        label = "大盘连涨(衰竭)"
    else:
        label = "震荡"
    return {"ok": True, "down_streak": down_max, "up_streak": up_max,
            "per": per, "rebound": rebound, "exhaust": exhaust, "label": label}


_BENCH_SNAPS_CACHE = {}


def bench_snaps(bench="sh000001", ttl=600):
    """基准指数日线（做T 大盘闸用）：10 分钟进程内缓存，取不到回落上证，再取不到返回 None。

    口径与 `_bench_gate` 一致（120 根窗口，判定也由 _bench_gate.state_of_snaps 做）。
    """
    import time as _time
    now = _time.time()
    hit = _BENCH_SNAPS_CACHE.get(bench)
    if hit and now - hit[0] < ttl:
        return hit[1]
    try:
        from kline.kline_store import load_store
        st = load_store()
    except Exception:  # noqa: BLE001
        return None
    sn = (st.get(bench) or {}).get("snaps") or []
    if not sn and bench != "sh000001":
        bench = "sh000001"     # 本机缺该指数 → 回落上证（用户口径）
        sn = (st.get(bench) or {}).get("snaps") or []
    if not sn:
        return None
    _BENCH_SNAPS_CACHE[bench] = (now, sn)
    return sn


def streak_bias(down_streak, up_streak):
    """连跌/连涨 → 情绪偏移（叠加到 mood_of 的 score）。"""
    bias = 0.0
    if down_streak >= 8:
        bias += 0.5
    elif down_streak >= 6:
        bias += 0.35
    elif down_streak >= 4:
        bias += 0.15
    if up_streak >= 11:
        bias -= 0.5
    elif up_streak >= 9:
        bias -= 0.3
    return max(-0.8, min(0.8, bias))


def regime_shift_pct(down_streak, up_streak):
    """T-1 预测区间的重心平移（占振幅比例，同 MOOD_SCALE 量纲）。

    连跌→重心下移（防过早接飞刀）；连跌>=6 且未衰竭→部分回补(抓反弹)。
    连涨>=9→下移(防追高回落)。
    """
    s = 0.0
    if down_streak >= 8:
        s -= 0.45
    elif down_streak >= 6:
        s -= 0.30
    elif down_streak >= 4:
        s -= 0.15
    if up_streak >= 11:
        s -= 0.30
    elif up_streak >= 9:
        s -= 0.15
    if down_streak >= 6 and up_streak < 9:
        s += 0.20
    return max(-0.6, min(0.30, s))


def live_levels(plan, price, label="", prev_close=None, now_open=None):
    """**当日盘面修正**（2026-10-31 用户需求：次日计划不能照搬，要结合当时盘面）。

    思路：T-1 的计划只是「昨日收盘视角的区间」。真到 T 日盘中，价格已经动了，
    必须用**实时价 + 当日缺口 + 大盘三态**重算档位，否则会出现「价格已跌破昨日低吸档
    还在等更低」「日内已冲高却仍按昨日高抛档等」的错配。

    参数
      plan        : build_plan 的产物（含 base/amp_pct/pred_low/pred_high/up_share）
      price       : 实时价
      label       : 大盘三态（跌透/中线/强势），决定低吸/高抛的偏置
      prev_close  : 昨收（可选，用于算当日缺口）
      now_open    : 今开（可选，优先于 prev_close 算缺口）

    返回 {"low","high","amp_pct","bias","gap_pct","label"}，价格 3 位小数。
    """
    try:
        price = float(price)
    except (TypeError, ValueError):
        return None
    if price <= 0:
        return None
    amp = float(plan.get("amp_pct") or 0.0)
    if amp <= 0:
        return None
    # 三态偏置：跌透 → 更愿意在下方接（低吸档更宽）、高抛别指望太高；
    #           强势 → 反过来（高抛档更宽、低吸别追）。
    k_low, k_high = {"跌透": (0.55, 0.38), "强势": (0.38, 0.55)}.get(label, (0.46, 0.46))
    gap = 0.0
    ref = None
    try:
        if now_open:
            ref = float(now_open)
        elif prev_close:
            ref = float(prev_close)
    except (TypeError, ValueError):
        ref = None
    if ref and ref > 0:
        gap = (price / ref - 1.0) * 100.0
        g = max(-3.0, min(3.0, gap)) / 100.0
        # 低开 → 低吸更难（下移）、高抛更难（下移）；高开反之
        k_low *= (1 + 0.35 * g)
        k_high *= (1 - 0.35 * g)
    low = price * (1 - amp * k_low / 100.0)
    high = price * (1 + amp * k_high / 100.0)
    # 用 T-1 区间做护栏：修正不得偏离昨日计划 ±3%（防日内跑飞/数据毛刺）。
    # ⚠ 护栏只在「仍在现价正确一侧」时生效 —— 否则会出现 low > price 的荒诞档位
    #   （首次实测 002837 现价 37.80 而修正低吸 38.40，等于让用户「往下买更贵」）。
    pl, ph = plan.get("pred_low"), plan.get("pred_high")
    try:
        if pl:
            _floor = float(pl) * 0.97
            if _floor < price:
                low = max(low, _floor)
        if ph:
            _cap = float(ph) * 1.03
            if _cap > price:
                high = min(high, _cap)
    except (TypeError, ValueError):
        pass
    if low >= price:
        low = price * (1 - max(0.3, amp * 0.2) / 100.0)
    if high <= price:
        high = price * (1 + max(0.3, amp * 0.2) / 100.0)
    if high <= low:
        return None
    return {"low": round(low, 3), "high": round(high, 3),
            "amp_pct": round(amp, 2), "gap_pct": round(gap, 2), "label": label,
            "bias_low": round(k_low, 2), "bias_high": round(k_high, 2)}


def tiers(rng, n=3):
    """把范围切成低吸档/高抛档（做T挂单参考）。

    低吸档落在区间**下半部**（pred_low→中位，递增），高抛档落在**上半部**
    （中位→pred_high，递增），两者不重叠：buy 最高档 < sell 最低档。
    """
    lo, hi = rng["pred_low"], rng["pred_high"]
    mid = (lo + hi) / 2.0
    span_b = (mid - lo) / (n + 1)
    span_s = (hi - mid) / (n + 1)
    return {
        "buy_tiers": [round(lo + span_b * (i + 1), 3) for i in range(n)],
        "sell_tiers": [round(mid + span_s * (i + 1), 3) for i in range(n)],
    }


def live_tiers(plan, price, label="", prev_close=None, now_open=None, n=3):
    """盘中档位单一事实源（2026-12-24 用户口径：预测区间档位 = 实盘挂单价）。

    `live_levels` 给当日修正后的 [low, high]，再按 `tiers()` 切 n 档低吸 / n 档高抛；
    返回同时含 low/high/amp_pct/bias/gap_pct/label 与 buy_tiers/sell_tiers，
    供 `t_plan_text._live_map`（计划书）与 `t/rolling_t.plan_t`（实盘挂单）共用，
    避免「计划书一套档位、QMT 挂单另一套」。
    """
    lv = live_levels(plan, price, label=label, prev_close=prev_close, now_open=now_open)
    if not lv:
        return None
    t = tiers({"pred_low": lv["low"], "pred_high": lv["high"]}, n=n)
    out = dict(lv)
    out.update(t)
    out["price"] = round(float(price), 3)
    return out


def refine(rng, stock_open, market_gap=0.0, sector_chg=0.0, breadth=None,
           state="OSCILLATION", slot="", down_streak=None, up_streak=None, snaps=None,
           code=None):
    """T 日早盘修正：情绪(+大盘多日regime) → 区间；再交 _t_decision 定方向。

    code：标的代码（可传裸码或带前缀）。2026-12-24 修：原实现内部用了未定义的
    `code` 变量，异常被 `except Exception: pass` 静默吞掉 → 除权检测恒不生效、
    大盘闸恒用上证（688/创业板票没有按 bench_of 选所属板块指数）。
    未显式传时回落到 build_plan 产物里的 rng["code"]。
    """
    _code = str(code or rng.get("code") or "")
    if down_streak is None or up_streak is None:
        try:
            _ms = market_streak()
            if _ms.get("ok"):
                down_streak = _ms["down_streak"]; up_streak = _ms["up_streak"]
        except Exception:
            pass
    down_streak = int(down_streak or 0); up_streak = int(up_streak or 0)
    mood = mood_of(market_gap, sector_chg, breadth, down_streak, up_streak)
    adj = apply_mood(rng, mood)
    out = dict(mood, **adj)
    out["regime"] = {"down_streak": down_streak, "up_streak": up_streak,
                     "label": "大盘连跌%d天/连涨%d天" % (down_streak, up_streak)}
    try:
        from t.t_decision import decide
        ex_div = False
        _snaps = snaps
        if _code:
            try:
                from dividend.dividend_drift import ex_div_check
                if not _snaps:
                    _snaps = snaps_of(_code)
                ctx = ex_div_check(full_code(_code), _snaps or [])
                ex_div = bool(ctx.get("is_ex_div"))
            except Exception:
                pass
        _bc = "sh000001"
        try:
            from screen.bench_gate import bench_of
            if _code:
                _bc = bench_of(full_code(_code))
        except Exception:
            pass
        d = decide(rng["base"], stock_open, state=state, slot=slot,
                   amplitude_ok=adj["amp_pct"] >= COST_PCT * 2, ex_div=ex_div,
                   down_streak=down_streak, up_streak=up_streak, snaps=snaps,
                   bench_snaps=bench_snaps(_bc), bench_code=_bc)  # 2026-11-16 大盘闸：弱势不做T
        out["decision"] = d
    except Exception as e:  # noqa: BLE001
        out["decision"] = {"error": "%s: %s" % (type(e).__name__, e)}
    out.update(tiers(adj))
    return out


def build_plan(code, lookback=20, market_shift=None):
    """T-1 生成次日做T计划（预测范围 + 分档 + 除权提示 + 大盘regime修正）。

    market_shift=None 时自动按大盘连跌/连涨天数算（regime_shift_pct）；
    传 0 可强制不修正。
    """
    snaps = snaps_of(code)
    ms = None
    if market_shift is None:
        try:
            ms = market_streak()
            if ms.get("ok"):
                market_shift = regime_shift_pct(ms["down_streak"], ms["up_streak"])
        except Exception:
            pass
    rng = predict_range(snaps, lookback, market_shift=market_shift or 0.0)
    if not rng:
        return {"error": "K线不足（需 %d+ 日）" % (lookback + 2), "code": full_code(code)}
    plan = dict(rng)
    plan.update(tiers(rng))
    plan["code"] = full_code(code)
    plan["name"] = (snaps[-1].get("name") if snaps else "") or ""
    plan["created_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    # 仓位建议（2026-11-02 用户需求）：高位大胆多卖、下跌趋势不长期持有、确定上涨少卖防踏空。
    # T-1 收盘态用「大盘连跌/连涨天数」近似三态（不额外加载指数库）。
    try:
        from t import t_position as TP 
        _dn = int((ms or {}).get("down_streak") or 0)
        _up = int((ms or {}).get("up_streak") or 0)
        _label = "跌透" if _dn >= 4 else ("强势" if _up >= 6 else "中线")
        _bench = []
        try:                              # 优先用大盘三态（与选股 push 同一口径）
            from market import market_env as _ME 
            _bench = snaps_of("sh000001")
            _label = _ME.state3(_bench).get("label") or _label
        except Exception:
            pass
        # 2026-11-14 §64：把 code 传进去 → advice 内部按**所属板块**选基准指数
        #（688→科创50 / 300,301→创业板 / 其余→上证），_label 仅作兜底
        # 2026-12-19：逐票操作方式 做T(tt)/解套(un)/波段(swing) + 成本价（解套回本清仓）
        plan["pos_advice"] = TP.advice(snaps, price=plan.get("base"), label=_label,
                                       bench=_bench, code=code,
                                       mode=holding_mode(code),
                                       cost=holding_cost(code))
        # 2026-12-19：当日冲高清仓计划（预估日高 + 4:3:3 分批挂卖 + 回落/14:45 兜底）
        # + 大盘同模型预估日高（按所属板块指数）与开盘缺口动态调整（高开/低开/平开）
        try:
            _idx_code, _idx_name = TP.board_index(code)
            _mkt_snaps = _bench or snaps_of("sh000001")
            try:
                _s2 = snaps_of(_idx_code)
                if _s2:
                    _mkt_snaps = _s2
            except Exception:  # noqa: BLE001
                pass
            plan["exit_high"] = TP.exit_high_plan(snaps, prev_close=plan.get("base"),
                                                  mkt_snaps=_mkt_snaps, mkt_name=_idx_name,
                                                  code=code)
        except Exception:  # noqa: BLE001
            pass
        # 2026-11-14 §65：走势 → 算法路由（趋势跟随/倒金字塔/日内T/恐慌反弹/左侧等右侧/不参与）
        try:
            from screen import strategy_router as SR 
            _r = SR.route(snaps, code=code, label=_label, store=None, price=plan.get("base"))
            plan["algo"] = {"algo": _r.get("algo"), "algo_cn": _r.get("algo_cn"),
                            "keep_pct": _r.get("keep_pct"), "cap_pct": _r.get("cap_pct"),
                            "add_plan": _r.get("add_plan"), "line": _r.get("line"),
                            "stage": _r.get("stage"), "idx_name": _r.get("idx_name"),
                            "idx_label": _r.get("idx_label")}
        except Exception as _e:
            plan["algo"] = {"algo": "INTRA_T", "line": "算法路由失败: %s" % _e}
    except Exception as e:  # noqa: BLE001
        plan["pos_advice"] = {"ok": False, "reason": "%s: %s" % (type(e).__name__, e)}
    if ms and ms.get("ok"):
        plan["regime"] = {"down_streak": ms["down_streak"], "up_streak": ms["up_streak"], "label": ms["label"]}
        if ms["down_streak"] >= 6:
            plan["regime_note"] = ("⚠️ 大盘连跌%d天（历史2-3日反弹概率升）：做T偏正T低吸但仍是下行中，"
                                    "买区已下移、不追早；反弹到位即走" % ms["down_streak"])
        elif ms["up_streak"] >= 9:
            plan["regime_note"] = "⚠️ 大盘连涨%d天（衰竭）：做T不追高，反T优先" % ms["up_streak"]
    # 除权除息检测（2026-09-29）：除权日机械下杀非真跌，不恐慌止损；做T摊成本为主
    try:
        from dividend.dividend_drift import ex_div_check
        ctx = ex_div_check(full_code(code), snaps) if snaps else {}
        if ctx.get("is_ex_div"):
            g = ctx.get("gap_pct")
            gstr = ("机械下杀 %.2f%%" % g) if g is not None else "机械下杀(分红除权)"
            plan["ex_div"] = {k: ctx[k] for k in ("gap_pct", "env", "holiday_tight", "holiday")}
            plan["ex_div_note"] = (
                "⚠️ 今日除权除息(%s)：%s（昨收已被交易所下调，非真跌）—"
                "不恐慌止损/反T；做T以高抛低吸摊成本为主（填权率≈43%%非稳赚%s），%s"
                % (ctx.get("name", "XD"), gstr,
                   "·节前资金紧控仓" if ctx["holiday_tight"] else "",
                   "弱势市等企稳再加" if ctx["env"] == "DOWN" else "大盘转强可低吸等填权"))
    except Exception:
        pass
    return plan


def save_plan(plan):
    """把单票次日计划并入 `data/t_plans/YYYY-MM-DD.json` 的 plans 字典（同日增量合并）。"""
    os.makedirs(PLAN_DIR, exist_ok=True)
    p = os.path.join(PLAN_DIR, "%s.json" % datetime.now().strftime("%Y-%m-%d"))
    try:
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
        else:
            data = {}
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("plans", {})
    if isinstance(data["plans"], dict):
        data["plans"][plan["code"]] = plan
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return p


def save_batch(plans):
    """批量计划**全量覆盖**当日 plans。

    2026-09-25：单票 `save_plan` 是 merge 语义，批量跑完只会把新票塞进去，
    **已清仓的票永远留在文件里**（隆平高科/海南橡胶踩坑）。
    故批量模式最后以本次结果整体覆盖一次。
    """
    os.makedirs(PLAN_DIR, exist_ok=True)
    p = os.path.join(PLAN_DIR, "%s.json" % datetime.now().strftime("%Y-%m-%d"))
    data = {"date": datetime.now().strftime("%Y-%m-%d"), "plans": plans}
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return p


def list_plans(date=None):
    date = date or datetime.now().strftime("%Y-%m-%d")
    p = os.path.join(PLAN_DIR, "%s.json" % date)
    if not os.path.exists(p):
        return {}
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f).get("plans") or {}
    except (OSError, ValueError):
        return {}


def holding_tratio(code):
    """【已废弃 2026-12-19】旧逐票固定做T仓位（holdings.json 的 t_ratio），保留读兼容。"""
    try:
        import json as _json
        paths = holdings_paths()
        p = paths[0] if paths else None
        if not p or not os.path.isfile(p):
            return 0.0
        with open(p, encoding="utf-8") as f:
            rows = _json.load(f) or []
        for h in rows:
            if str(h.get("code") or "")[-6:] == str(code or "")[-6:]:
                return float(h.get("t_ratio") or 0)
    except Exception:  # noqa: BLE001
        pass
    return 0.0


def mode_of_holding(h):
    """持仓 dict → 操作方式：tt=做T（默认）/ un=解套 / swing=波段。

    单一事实源 data/holdings.json 的 `mode` 字段；缺省 manual（手动=不自动交易，最安全）。
    2026-12-20：后台管线（做T/解套/持仓管理/信号）统一用本函数分流。
    """
    m = str((h or {}).get("mode") or "").strip().lower()
    return m if m in ("manual", "tt", "un", "swing") else "manual"


def holding_mode(code):
    """逐票操作方式（2026-12-19 用户口径）：tt=做T（默认）/ un=解套（滚动T+小加→回本清仓）
    / swing=波段（趋势持有·见顶分批清）。

    单一事实源 data/holdings.json 的 `mode` 字段；缺省 manual（手动=不自动交易）。
    """
    try:
        import json as _json
        paths = holdings_paths()
        p = paths[0] if paths else None
        if not p or not os.path.isfile(p):
            return "manual"
        with open(p, encoding="utf-8") as f:
            rows = _json.load(f) or []
        for h in rows:
            if str(h.get("code") or "")[-6:] == str(code or "")[-6:]:
                return mode_of_holding(h)
    except Exception:  # noqa: BLE001
        pass
    return "manual"


def holding_cost(code):
    """逐票持仓成本价（holdings.json 的 avg）；取不到返回 0.0（解套算回本价用）。"""
    try:
        import json as _json
        paths = holdings_paths()
        p = paths[0] if paths else None
        if not p or not os.path.isfile(p):
            return 0.0
        with open(p, encoding="utf-8") as f:
            rows = _json.load(f) or []
        for h in rows:
            if str(h.get("code") or "")[-6:] == str(code or "")[-6:]:
                return float(h.get("avg") or 0.0)
    except Exception:  # noqa: BLE001
        pass
    return 0.0


def holdings_paths():
    """实仓文件候选路径（本仓库优先，另兼容 StockAnalysis 工作副本）。"""
    cands = [os.path.join(REPO_ROOT, "data", "holdings.json"),
             r"E:\Android\StockAnalysis\data\holdings.json"]
    return [p for p in cands if os.path.exists(p)]


def batch(codes=None, holdings=None, lookback=20, save=True, log=print):
    """对一批票（或全部持仓）批量生成 T-1 次日做T计划。

    收盘后跑一次，次日开盘前即可查（落 data/t_plans/YYYY-MM-DD.json）。
    """
    if not codes:
        p = holdings or (holdings_paths() or [None])[0]
        if not p or not os.path.exists(p):
            return {"error": "找不到 _holdings.json（用 --holdings 指定）"}
        try:
            with open(p, encoding="utf-8") as f:
                # 2026-09-25：只取 qty>0 的持仓（文件里曾有 qty=0 的僵尸条目
                # 如隆平高科/海南橡胶，会被误当成持仓出做T计划）
                codes = []
                skipped = []
                skipped_t1 = []
                for h in json.load(f):
                    if not h.get("code"):
                        continue
                    try:
                        qty = float(h.get("qty") or 0)
                    except (TypeError, ValueError):
                        qty = 0.0
                    if qty > 0:
                        # 2026-11-14：锁定仓（core/locked）不做T —— exe「🔒 锁定」与观察池配套
                        if h.get("locked") or h.get("core"):
                            skipped.append(str(h.get("code")))
                            continue
                        # 2026-12-16 用户口径：**持仓需满 T+1 才有做T信号**。
                        # 当天买入（T+0）的票不出次日做T计划（买入当天就做T = 违反 T+1）。
                        try:
                            from screen import hold_age as _HA
                            _ok, _why = _HA.t_signal_eligible(h)
                        except Exception:  # noqa: BLE001
                            _ok, _why = True, ""
                        if not _ok:
                            skipped_t1.append(str(h.get("code")))
                            continue
                        codes.append(h.get("code"))
        except (OSError, ValueError) as e:
            return {"error": "读持仓失败: %s" % e}
        if skipped:
            log("  🔒 锁定仓跳过做T（%d 只）：%s" % (len(skipped), ", ".join(skipped)))
        if skipped_t1:
            log("  ⏳ T+1 未满跳过做T（%d 只）：%s" % (len(skipped_t1), ", ".join(skipped_t1)))
    out = {}
    for c in codes:
        plan = build_plan(c, lookback)
        if plan.get("error"):
            out[full_code(c)] = plan
            log("  %-9s ✗ %s" % (full_code(c), plan["error"]))
            continue
        if save:
            save_plan(plan)
        out[full_code(c)] = plan
        log("  %-9s %.2f ~ %.2f  (振幅%.2f%%, %s)"
            % (full_code(c), plan["pred_low"], plan["pred_high"], plan["amp_pct"],
               "够" if plan["enough"] else "不足"))
    # 全量覆盖一次，剔除已清仓票的旧计划（merge 会残留）
    if save and out:
        p = save_batch(out)
        log("  已全量覆盖落盘 → %s" % p)
    return out


def main():
    ap = argparse.ArgumentParser(description="做T 次日范围预测 + 早盘修正")
    ap.add_argument("code", nargs="?", default="")
    ap.add_argument("--lookback", type=int, default=20)
    ap.add_argument("--save", action="store_true", help="落盘 data/t_plans/")
    ap.add_argument("--open", type=float, default=0.0, help="T日实际开盘价（触发修正）")
    ap.add_argument("--market-gap", type=float, default=0.0, help="大盘开盘涨跌幅%%")
    ap.add_argument("--sector", type=float, default=0.0, help="板块涨跌幅%%")
    ap.add_argument("--breadth", type=float, default=0.0, help="涨跌家数比")
    ap.add_argument("--state", default="OSCILLATION",
                    choices=["BULLISH", "OSCILLATION", "BEARISH", "CRASH"])
    ap.add_argument("--slot", default="")
    ap.add_argument("--plan", action="store_true", help="列出已落盘计划")
    ap.add_argument("--batch", action="store_true", help="对全部持仓批量出次日计划")
    ap.add_argument("--codes", default="", help="逗号分隔代码，配合 --batch")
    ap.add_argument("--holdings", default="", help="实仓 json 路径（默认 data/holdings.json）")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    if args.plan:
        print(json.dumps(list_plans(), ensure_ascii=False, indent=2))
        return
    if args.batch:
        codes = [c.strip() for c in args.codes.split(",") if c.strip()] or None
        print("\n【持仓次日做T范围】")
        out = batch(codes, args.holdings or None, args.lookback, True,
                    log=lambda s: print(s))
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        elif out.get("error"):
            print("  " + out["error"])
        return
    if not args.code:
        ap.error("需要 code，或 --plan / --batch")

    plan = build_plan(args.code, args.lookback)
    if plan.get("error"):
        print(json.dumps(plan, ensure_ascii=False))
        return

    if args.open > 0:
        plan["refined"] = refine(plan, args.open, args.market_gap, args.sector,
                                 args.breadth or None, args.state, args.slot,
                                 code=args.code)

    if args.save:
        plan["_saved"] = save_plan(plan)

    if args.json:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return

    r = plan
    print("\n【%s %s 次日做T范围】基准日 %s 昨收 %.2f"
          % (r["code"], r.get("name") or "", r["asof"], r["base"]))
    print("  预测区间  %.2f ~ %.2f   预期振幅 %.2f%%  上行占比 %.0f%%  %s"
          % (r["pred_low"], r["pred_high"], r["amp_pct"], r["up_share"] * 100,
             "✅振幅够" if r["enough"] else "⚠振幅不足(%.2f%%)" % COST_PCT))
    print("  低吸档    " + " / ".join(str(x) for x in r["buy_tiers"]))
    print("  高抛档    " + " / ".join(str(x) for x in r["sell_tiers"]))
    # 2026-10-16 落地：振幅体制（§4.9）——做T值不值得做、该正T还是反T
    reg = r.get("amp_regime")
    if reg:
        print("  振幅体制  %s · %s" % (reg.get("grp"), reg.get("note") or ""))

    rf = r.get("refined")
    if rf:
        print("\n  ── 早盘修正（大盘%+.2f%% 板块%+.2f%%）──" % (args.market_gap, args.sector))
        print("  情绪 %s(%.2f) 重心%+.2f%% 宽度×%.2f"
              % (rf["mood"], rf["score"], rf["shift_pct"], rf["widen"]))
        print("  修正区间  %.2f ~ %.2f（振幅 %.2f%%）" % (rf["pred_low"], rf["pred_high"], rf["amp_pct"]))
        print("  低吸档    " + " / ".join(str(x) for x in rf["buy_tiers"]))
        print("  高抛档    " + " / ".join(str(x) for x in rf["sell_tiers"]))
        d = rf.get("decision") or {}
        if d.get("error"):
            print("  方向      (决策失败 %s)" % d["error"])
        else:
            print("  方向      %s  缺口%+.2f%%  置信%.2f" % (d["action"], d["gap_pct"], d["confidence"]))
            print("  执行      %s" % d["entry"])
            if d.get("buy_zone"):
                print("  买区 %.2f / 卖区 %.2f" % (d["buy_zone"], d["sell_zone"]))
            print("  依据      %s" % d["note"])
    if r.get("_saved"):
        print("\n  已落盘 → %s" % r["_saved"])


if __name__ == "__main__":
    main()
