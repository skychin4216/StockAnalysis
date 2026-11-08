# -*- coding: utf-8 -*-
"""四相链 C 相的「经验因子适配层」—— 把三态 链积累的经验变成可乘的分数（2026-11-01）。

## 为什么需要这层

四相链原本的 `phase_score` 只用了 5 个便宜技术特征（涨跌/位置/振幅/量比/板块），
把三态（`short_term_*_pipeline.xml` 里 28 个节点）沉淀的经验全丢了。
用户指出：「之前的算法 usecase 根据已有经验来预测，这也有参考价值」。

本模块把这些经验接回来，但**不复用 DAG 胶水**（旧节点之间靠 `ctx.get("n_boost")`
硬编码串联，直接搬会绑死在三态结构里），只复用**算法本身**并把口径固定在这里：

| 因子 | 来源 | 口径（均已在前向回测里验证过） |
|---|---|---|
| 主力阶段 | `_main_force.detect` | BUILD +5 / PULL 0 / WASH +9 / DUMP −8 |
| 高位放量滞涨 | 同上 | chg20>=20 且 conf>=0.8 且放量 → **硬剔除**（DUMP 里唯一显著为负的子集） |
| 控盘类型 | `_control_identify` 规则 | 游资主导 +6 / 高控盘 +4 / 多主力博弈 −5 |
| 筹码结构 | `_chip_dist.compute` | 获利盘>=80% +3 / <=20% −2 |
| 振幅体制 | 自算 | 2%~6% +2 / <2% −2 / >9% −1 |

⚠️ **收益/涨跌一律由 close 推导**，不用 `changePct`：kline_store 的 changePct
只有最近几个交易日有效（2023 年后 61.9% 为 0），直接用它会把「涨停家数」「OBV 方向」
全部算错（旧 `_control_identify.classify` 就吃了这个亏）。

## 可开关

每个因子都有独立开关，`exp_factors(snaps, off=set())` 可单独关掉做对照回测。
"""
import math
import os

HERE = os.path.dirname(os.path.abspath(__file__))

# ── 权重（来自已验证的前向回测，勿随手改）──────────────────────────────
STAGE_DELTA = {"BUILD": 5.0, "PULL": 0.0, "WASH": 9.0, "DUMP": -8.0}

HARD_DUMP_CHG20 = 20.0
HARD_DUMP_CONF = 0.8

CONTROL_DELTA = {
    "游资主导": 6.0,      # 2021-2026 六年均5全正，最稳
    "高控盘": 4.0,        # 无超额，但振幅大 → 做T价值
    "多主力博弈": -5.0,   # 胜率最低（43.6%/41.1%），回避
    "机构票": -2.0,       # 前向最弱
}

CHIP_HIGH = 0.80
CHIP_LOW = 0.20
CHIP_DELTA_HIGH = 3.0
CHIP_DELTA_LOW = -2.0


def _f(x, d=0.0):
    try:
        v = float(x)
        return v if math.isfinite(v) else d
    except Exception:
        return d


def closes_of(snaps):
    return [_f(s.get("close")) for s in snaps]


def chg(closes, n):
    """近 n 日涨幅（%），close 比值口径。"""
    if not closes or len(closes) <= n:
        return 0.0
    a, b = closes[-n - 1], closes[-1]
    if a <= 0 or b <= 0:
        return 0.0
    return (b / a - 1.0) * 100.0


def chg_series(snaps):
    """日涨跌（%）序列，由 close 推导（不用 changePct）。"""
    cl = closes_of(snaps)
    out = []
    for i in range(1, len(cl)):
        a, b = cl[i - 1], cl[i]
        out.append((b / a - 1.0) * 100.0 if a > 0 and b > 0 else 0.0)
    return out


def vol_ratio(snaps):
    """量比：近 5 日均量 / 近 20 日均量（>1 放量）。"""
    vols = [_f(s.get("volume")) for s in snaps]
    vols = [v for v in vols if v > 0]
    if len(vols) < 20:
        return 0.0
    recent = sum(vols[-5:]) / 5.0
    base = sum(vols[-20:]) / 20.0
    return recent / base if base > 0 else 0.0


# ── 因子 1：主力阶段 ────────────────────────────────────────────────
def main_force_factor(snaps, chip=None):
    """返回 (delta, tag, hard_drop)。"""
    try:
        import _main_force as MF
    except Exception:
        return 0.0, "mf:不可用", False
    try:
        r = MF.detect(snaps, chip=chip)
    except Exception:
        return 0.0, "mf:异常", False
    if not isinstance(r, dict):
        return 0.0, "mf:空", False
    stage = r.get("stage") or ""
    conf = _f(r.get("conf"))
    c20 = _f(r.get("chg20"))
    vr = _f(r.get("vol_ratio"), 1.0)
    hard = bool(stage == "DUMP" and c20 >= HARD_DUMP_CHG20 and conf >= HARD_DUMP_CONF and vr >= 1.2)
    d = STAGE_DELTA.get(stage, 0.0)
    # PULL 里「贴新高追高」再扣一点（与 main_force_score 的 PULL-3 同口径）
    if stage == "PULL" and conf >= 0.8 and vr >= 1.5:
        d -= 3.0
    return d, "mf:%s/%.2f" % (stage or "?", conf), hard


# ── 因子 2：控盘类型（close 版，不依赖 changePct）────────────────────
_MV = {}


def mv_of(code):
    """总市值（亿）—— 来自 data/_market_snapshot.json（kline_store 没有市值字段）。"""
    if not _MV:
        try:
            import json
            import os
            p = os.path.join(os.path.dirname(HERE), "data", "_market_snapshot.json")
            snap = json.load(open(p, encoding="utf-8")) or {}
            for full, info in snap.items():
                mv = (info or {}).get("mv_total_yi")
                if mv:
                    _MV[str(full)[-6:]] = float(mv)
        except Exception:  # noqa: BLE001
            pass
    return _MV.get(str(code)[-6:]) if code else None


def control_factor(snaps, code=None):
    """用「市值 + 换手 + 振幅 + 涨停(close 版) + OBV(close 版)」判控盘类型。

    口径来自 `docs/选股思路/如何识别高控盘.md` + `_control_backtest` 前向验证：
      小盘(<150亿) + 控盘度 0~6 → 高控盘（单主力）
      ≥1000 亿 → 机构票（多资金分散，前向最弱）
      小盘 + 高换手/涨停/宽振幅 → 游资主导（2021-2026 六年均5全正，最稳）
      高换手对峙 + 宽振幅 → 多主力博弈（胜率最低，回避）
    """
    if len(snaps) < 60:
        return 0.0, "ctl:短"
    seg = snaps[-60:]
    cl = closes_of(seg)
    if cl[-1] <= 0:
        return 0.0, "ctl:价"
    turns = [_f(s.get("turnover")) for s in seg if _f(s.get("turnover")) > 0]
    avg_turn = sum(turns) / len(turns) if turns else 0.0
    tail20, tail20_cl = seg[-20:], cl[-20:]
    lo = min((_f(s.get("low")) or tail20_cl[i]) for i, s in enumerate(tail20))
    hi = max((_f(s.get("high")) or tail20_cl[i]) for i, s in enumerate(tail20))
    amp20 = (hi - lo) / cl[-1] * 100.0 if cl[-1] else 0.0
    cs = chg_series(seg)          # len = len(seg)-1，cs[i-1] 对应 seg[i] 的涨跌
    up_lim = sum(1 for x in cs if x >= 9.5)
    # OBV 斜率（close 版：涨加量、跌减量）；seg[0] 无前值，按涨处理
    obv, obvs = 0.0, [0.0]
    for i, s in enumerate(seg):
        v = _f(s.get("volume"))
        prev_chg = cs[i - 1] if i >= 1 else 0.0
        obv += v if prev_chg >= 0 else -v
        obvs.append(obv)
    obv_slope = (obvs[-1] - obvs[0]) / (abs(obvs[0]) + 1e-9)

    mv = mv_of(code)
    if mv is not None and mv >= 1000.0:
        return CONTROL_DELTA["机构票"], "ctl:机构票(%.0f亿)" % mv
    if up_lim >= 2 or (amp20 >= 12 and avg_turn >= 5):
        return CONTROL_DELTA["游资主导"], "ctl:游资(涨停%d/振幅%.0f%%)" % (up_lim, amp20)
    if amp20 >= 15 and avg_turn >= 8:
        return CONTROL_DELTA["多主力博弈"], "ctl:博弈(换手%.1f)" % avg_turn
    ctrl = 0
    if 0 < avg_turn < 2.5:
        ctrl += 1
    if 0 < amp20 < 10:
        ctrl += 1
    if obv_slope > 0:
        ctrl += 1
    if ctrl >= 3:
        small = mv is not None and mv < 150.0
        return CONTROL_DELTA["高控盘"], "ctl:高控盘(%d%s)" % (ctrl, ",小盘" if small else "")
    return 0.0, "ctl:中性"


# ── 因子 3：筹码结构 ────────────────────────────────────────────────
def chip_factor(snaps, chip=None):
    if chip is None:
        try:
            import _chip_dist as CD
            chip = CD.compute(snaps[-120:])
        except Exception:
            return 0.0, "chip:不可用"
    profit = chip.get("profit_ratio") if isinstance(chip, dict) else None
    if profit is None:
        return 0.0, "chip:空"
    p = _f(profit)
    if p >= CHIP_HIGH:
        return CHIP_DELTA_HIGH, "chip:获利%.0f%%" % (p * 100)
    if p <= CHIP_LOW:
        return CHIP_DELTA_LOW, "chip:套牢%.0f%%" % ((1 - p) * 100)
    return 0.0, "chip:%.0f%%" % (p * 100)


# ── 因子 4：振幅体制 ────────────────────────────────────────────────
def amp_factor(snaps):
    seg = snaps[-21:]
    if len(seg) < 6:
        return 0.0, "amp:短"
    amps = []
    for i in range(1, len(seg)):
        h, l, pc = _f(seg[i].get("high")), _f(seg[i].get("low")), _f(seg[i - 1].get("close"))
        if pc > 0 and h > 0:
            amps.append((h - l) / pc * 100.0)
    if not amps:
        return 0.0, "amp:空"
    amps.sort()
    a = amps[len(amps) // 2]
    if 2.0 <= a <= 6.0:
        return 2.0, "amp:%.2f%%" % a
    if a < 2.0:
        return -2.0, "amp:死股%.2f%%" % a
    if a > 9.0:
        return -1.0, "amp:过宽%.2f%%" % a
    return 0.0, "amp:%.2f%%" % a


# ── 因子 5：右侧动量 / 趋势（2026-11-02 补入）───────────────────────
# 对应三态 `leader_track` / `heat_score` / `multi_period_hot` / `cross_day_aggregation`
# 的「右侧」属性。四相原生打分是 analyze_snaps（偏左侧六项严选/粘合低吸），
# 牛市里系统性漏掉「已经在走强」的票（诊断 §3.2：四相牛市 5 日中位 −0.15%，三态 +1.18%）。
# 口径来自 `_feature_mining`（D5）：放量 + 强动量 + 贴新高 + 多头排列 期望最高。
def trend_factor(snaps):
    cl = closes_of(snaps)
    if len(cl) < 60:
        return 0.0, "trd:短"
    c = cl[-1]
    if c <= 0:
        return 0.0, "trd:价"

    def _ma(n):
        return sum(cl[-n:]) / n if len(cl) >= n else c

    d = 0.0
    m5, m10, m20 = _ma(5), _ma(10), _ma(20)
    # 多头排列（右侧趋势）
    if c > m5 > m10 > m20:
        d += 4.0
    elif c > m20:
        d += 2.0
    # 贴新高（距 60 日高 ≤ 3%）
    hi = max(cl[-60:])
    dist = (c / hi - 1.0) * 100.0 if hi > 0 else -50.0
    if dist >= -3.0:
        d += 2.0
    # 20 日动量
    c20 = chg(cl, 20)
    if c20 >= 8.0:
        d += 2.0
    # 放量且近 5 日上涨（资金在进）
    vr = vol_ratio(snaps)
    if vr >= 1.3 and chg(cl, 5) > 0:
        d += 2.0
    return d, "trd:多头%d/新高%.0f%%/20日%+.0f%%" % (
        int(c > m5 > m10 > m20), dist, c20)


# ── 因子 6：超跌反弹（2026-11-02 补入）───────────────────────────────
# 对应三态 `bounce_reversal` / `reversal_pick`（短线超跌反弹）。口径：
#   位置超跌（pos60 ≤ 20）+ 企稳形态（连跌≥3 后 3 日不新低 + 低点抬高，同 `_is_stabilize`）。
# 依据 `_left_low_bt` / `_intraday_pull_backtest`：跌透后再吸、且要企稳确认，不在下跌当天接。
def bounce_factor(snaps):
    cl = closes_of(snaps)
    if len(cl) < 25:
        return 0.0, "bnc:短"
    c = cl[-1]
    if c <= 0:
        return 0.0, "bnc:价"
    win = cl[-60:] if len(cl) >= 60 else cl
    lo, hi = min(win), max(win)
    pos60 = ((c - lo) / (hi - lo) * 100.0) if hi > lo else 50.0
    if pos60 > 25.0:
        return 0.0, "bnc:高位%.0f%%" % pos60
    d = 2.0 if pos60 <= 20.0 else 0.0
    if pos60 <= 10.0:
        d += 1.0

    # 企稳形态：近 3 日低点抬高 + 不新低（前面有 ≥3 连跌）
    try:
        lows = [_f(s.get("low")) for s in snaps]
        n = len(cl)
        down3 = any(cl[j] < cl[j - 1] and cl[j - 1] < cl[j - 2]
                    for j in range(n - 4, max(n - 12, 2), -1))
        rising = lows[-1] > lows[-2] > lows[-3]
        no_new = min(lows[-3:]) > min(lows[max(n - 13, 0):n - 3])
        if down3 and rising and no_new:
            d += 4.0
    except Exception:  # noqa: BLE001
        pass

    # 深跌后收阳（超跌反弹的右侧确认）
    if chg(cl, 5) <= -5.0 and chg(cl, 1) > 0:
        d += 2.0
    return d, "bnc:位置%.0f%%/%+.0f" % (pos60, d)


# ── 因子 7：量价加权（对应三态 volume_price_factor，2026-11-02 补入）──
# 相对强度(RS vs 沪深300)已在 analyze_snaps + trend_factor 覆盖；这里只补三态里
# 「量」的两条硬伤：无量/缩量、死猫跳(连跌后弱反弹=下跌中继，回测 fwd10 胜率仅 42.9%)。
def vp_factor(snaps):
    if len(snaps) < 30:
        return 0.0, "vp:短"
    cl = closes_of(snaps)
    if cl[-1] <= 0:
        return 0.0, "vp:价"
    vols = [_f(s.get("volume")) for s in snaps]
    d = 0.0
    tags = []
    prev5 = sum(vols[-6:-1])
    if prev5 > 0:
        vr = vols[-1] / (prev5 / 5.0)
        if vr < 0.5:
            d -= 4.0
            tags.append("无量%.2f" % vr)
        elif vr < 0.8:
            d -= 2.0
            tags.append("缩量%.2f" % vr)
    try:
        from _dead_cat import current_state as _dc
        if _dc(snaps).get("hit"):
            d -= 8.0
            tags.append("死猫跳")
    except Exception:  # noqa: BLE001
        pass
    return d, "vp:" + ("|".join(tags) if tags else "正常")


# ── 合成 ────────────────────────────────────────────────────────────
ALL_FACTORS = ("mf", "ctl", "chip", "amp", "trd", "bnc", "vp")


def exp_factors(snaps, off=None, chip=None, code=None, period=None):
    """合成经验因子。

    返回 {delta, hard, tags: [...], parts: {name: delta}}
    hard=True 表示触发硬剔除（只有「高位放量滞涨」一条）。
    code 用于查市值（判机构票 / 小盘高控盘）。

    period 门控（2026-11-02 `_phase_loser_mine` 全周期实测）：
      · trd(右侧动量/个股动量) 在短/中/长 20/60 日全负贡献（trd>0 胜率 53.7/48.3/42.0%
        均低于 trd=0 的 71.4/53.6/45.2%）→ 默认关。「右侧」在 A 股靠板块龙头(board_coef)，
        不靠个股动量。保留代码供 A/B（period=None 时不关）。
      · bnc(超跌反弹) 短线正、中长负 → 仅短线保留。
    """
    off = set(off or ())
    if period in ("short", "mid", "long"):
        off.add("trd")
        if period != "short":
            off.add("bnc")
    parts, tags = {}, []
    total, hard = 0.0, False

    if "mf" not in off:
        d, tag, h = main_force_factor(snaps, chip=chip)
        parts["mf"] = d
        tags.append(tag)
        total += d
        hard = hard or h
    if "ctl" not in off:
        d, tag = control_factor(snaps, code=code)
        parts["ctl"] = d
        tags.append(tag)
        total += d
    if "chip" not in off:
        d, tag = chip_factor(snaps, chip=chip)
        parts["chip"] = d
        tags.append(tag)
        total += d
    if "amp" not in off:
        d, tag = amp_factor(snaps)
        parts["amp"] = d
        tags.append(tag)
        total += d
    if "trd" not in off:
        d, tag = trend_factor(snaps)
        parts["trd"] = d
        tags.append(tag)
        total += d
    if "bnc" not in off:
        d, tag = bounce_factor(snaps)
        parts["bnc"] = d
        tags.append(tag)
        total += d
    if "vp" not in off:
        d, tag = vp_factor(snaps)
        parts["vp"] = d
        tags.append(tag)
        total += d

    return {"delta": round(total, 3), "hard": hard, "tags": tags, "parts": parts}
