# -*- coding: utf-8 -*-
"""主战场判定（单一事实源，2026-11-25）：波谷+谷拐上买 / 波峰+峰拐下卖。

数据依据 data/stats/wave_peak_trough_core.json（754只/2018起）：
  仅买点 ATR 出场 胜51.2%/+2.45%；加峰拐卖 胜59.1%/+4.16%。
  共振叠加几乎无增益，六维是精选档（盈亏比1.65→1.83）。

三方案（回测 wave_plan_bt.py 对比后按此配置）：
  A=缠论底分型3根（默认，滞后1根）
  B=分形5根突破（中长线用：不买最低点，突破分形高点买）
  C=ZigZag5%+动态连跌70%分位+陡斜率（短线特殊标记档，笔数少但强）

函数入口：
  is_buy(snaps, i=None, scheme='A', require_turn=True, down_mode='off', slope=False)
  is_sell(snaps, i=None, scheme='A', require_turn=True)
  mark(snaps, i=None) -> dict 给 APK 显示的特殊标记
"""
from __future__ import print_function
import os, sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
sys.path.insert(0, HERE)
from wave.wave_system_bt import build_turn_maps, ma_of, IDX_OF, index_dev, index_gate
from wave.wave_fractal_bt import chan3, fractal5, zigzag, slope_maps


def _prep(snaps):
    h = [float(s.get('high') or 0) for s in snaps]
    l = [float(s.get('low') or 0) for s in snaps]
    c = [float(s.get('close') or 0) for s in snaps]
    return h, l, c


def shapes(snaps, scheme='A'):
    """形态集合（2026-12-13 用户要求：删掉缠论 A 档，原 B/C 改名为 A/B）。

    · **A（默认）** = fractal5：5 根底分型确认（允许滞后 0~2 根）—— 原 B 档，
      2026-12-13 回测 126 笔 50.0%/+0.69%/PF1.46/兑现 75.4%，唯一正期望档
    · **B** = zigzag 5%：原 C 档，样本少（1 笔），保留但默认不用
    · 缠论三笔档**已删除**（61 笔 36.1%/-0.60% 负期望，见手册 §173）；
      传旧别名 'C' 按 B 处理，防止旧配置静默走回旧映射。
    """
    h, l, c = _prep(snaps)
    if scheme == 'B' or scheme == 'C':
        return zigzag(h, l, 5.0)
    return fractal5(h, l)


def down_days(snaps, i):
    c = [float(s.get('close') or 0) for s in snaps]
    d = 0
    for k in range(min(i, len(c) - 1), 0, -1):
        if c[k] < c[k - 1]:
            d += 1
        else:
            break
    return d


def dyn_threshold(snaps, tr, i):
    """该股历史波谷前连跌天数70%分位（只用 i 之前，无未来函数）。"""
    vals = sorted(down_days(snaps, t) for t in tr if t < i)
    vals = [v for v in vals if v > 0]
    return vals[int(len(vals) * 0.7)] if vals else None


def is_buy(snaps, i=None, scheme='A', require_turn=True, down_mode='off', slope=False):
    """主战场买：波谷形态 + BB/OBV谷拐上（+可选连跌/斜率约束）。scheme A=分形5（默认）/B=ZigZag。"""
    if not snaps:
        return False
    i = len(snaps) - 1 if i is None else i
    if i < 30 or i >= len(snaps):
        return False
    tr, _ = shapes(snaps, scheme)
    # B方案：分形确认点滞后2根，允许 0~2 根前
    # 2026-11-26 修：分型确认日与谷拐上常不同日（分型要低价、拐头要回升），
    # 统一放宽到近2日内出现过底分型（与回测 B 方案同口径），否则主战场永远0笔。
    hit = any(t in tr for t in range(max(0, i - 2), i + 1))
    if not hit:
        return False
    buy_t, sell_t = build_turn_maps(snaps)
    if require_turn and i not in buy_t:
        return False
    if down_mode == 'fix3' and down_days(snaps, i) < 3:
        return False
    if down_mode == 'dyn70':
        thr = dyn_threshold(snaps, tr, i)
        if thr is None or down_days(snaps, i) < thr:
            return False
    if slope:
        sb, _ = slope_maps(snaps, buy_t, sell_t)
        if i not in sb:
            return False
    return True


def is_sell(snaps, i=None, scheme='A', require_turn=True):
    """主战场卖：波峰形态 + BB/OBV峰拐下（清仓，不留T）。"""
    if not snaps:
        return False
    i = len(snaps) - 1 if i is None else i
    if i < 30 or i >= len(snaps):
        return False
    _, pk = shapes(snaps, scheme)
    hit = any(t in pk for t in range(max(0, i - 2), i + 1))
    if not hit:
        return False
    _, sell_t = build_turn_maps(snaps)
    if require_turn:
        return any(k in sell_t for k in range(max(0, i - 2), i + 1))
    return True


def chan3_hit(snaps, i=None, require_turn=True):
    """缠论底分型（3 根、近 2 根内）+ BB/OBV 谷拐上 → **+2 加分项**（不是入选项）。

    2026-12-14 用户口径：旧 A 档（缠论）负期望已删，但保留这个维度做同分排序加分；
    命中只加 2 分、不新增名额，绝不改变「谁入选」。
    """
    if not snaps:
        return False
    i = len(snaps) - 1 if i is None else i
    if i < 30 or i >= len(snaps):
        return False
    h, l, _ = _prep(snaps)
    try:
        tr, _pk = chan3(h, l)
    except Exception:
        return False
    if not any(t in tr for t in range(max(0, i - 2), i + 1)):
        return False
    if not require_turn:
        return True
    buy_t, _sell_t = build_turn_maps(snaps)
    return i in buy_t


def limit_pullback_hit(snaps, i=None, pullback=5.0, window=5, ma_ref=10):
    """**C 档（2026-12-14 新增）：涨停后震荡回踩低吸**。

    用户思路：老龙头/趋势龙/补涨龙涨停后进入震荡，震荡期低位买入胜率与盈亏比更好。
    判据（回测 limit_pullback_bt：回踩5%+持10日 = 均值+1.59%/PF3.11 vs 基线+0.54%/PF1.36）：
      近 window 日（默认5）内出现过涨停 → 当日回踩 ≥pullback%（相对涨停日收盘）
      且未破涨停日开盘（实体）且收盘 ≥MA10×0.98。
    """
    if not snaps:
        return False
    i = len(snaps) - 1 if i is None else i
    if i < 30 or i >= len(snaps):
        return False
    c = [float(s.get("close") or 0) for s in snaps]
    o = [float(s.get("open") or 0) for s in snaps]
    for t in range(max(20, i - window), i):
        if t < 1 or c[t - 1] <= 0 or c[t] <= 0:
            continue
        chg = (c[t] / c[t - 1] - 1.0) * 100.0
        if abs(chg) > 21.0 or chg < 9.5:
            continue
        if c[i] > c[t] * (1 - pullback / 100.0):
            continue
        if o[t] > 0 and c[i] < o[t] * 0.98:
            continue
        ma = sum(c[max(0, i - ma_ref + 1): i + 1]) / max(1, len(c[max(0, i - ma_ref + 1): i + 1]))
        if ma > 0 and c[i] >= ma * 0.98:
            return True
    return False


def mark(snaps, i=None):
    """APK 精选卡片特殊标记（2026-12-13：A=分形突破 / B=ZigZag陡拐，缠论档已删）。"""
    i = len(snaps) - 1 if i is None else i
    b_zig = is_buy(snaps, i, 'B', down_mode='dyn70', slope=True)
    b_a = is_buy(snaps, i, 'A')
    s_any = is_sell(snaps, i, 'A')
    if s_any:
        return {'flag': '🔻主战场卖', 'scheme': 'A', 'color': '#26C6DA'}
    if b_zig:
        return {'flag': '⚡B·ZigZag陡拐', 'scheme': 'B', 'color': '#FF5252'}
    if b_a:
        return {'flag': '📈A·分形突破', 'scheme': 'A', 'color': '#FFB74D'}
    return {'flag': '', 'scheme': '', 'color': '#90A4AE'}
