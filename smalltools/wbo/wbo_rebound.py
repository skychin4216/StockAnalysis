# -*- coding: utf-8 -*-
"""WBO E 档：左侧低吸 + 右侧确认 双入口（2026-12-15 用户口径）。

用户观察「长下影线后容易反弹，尤其放量」，并问是否还有其他高概率反弹形态。
回测（`smalltools/bt/rebound_pattern_bt.py`，400 只 × 3000 根，锚点每 5 根，
确认日买入、−5% 止损、fwd5/fwd10 收盘 + 期间最高）结论：

  形态            n      fwd5      胜率    PF     兑现≥3%
  L1 长下影线    8661   +0.56%   44.3%  1.28    39.8%
  L2 长下影+放量  544   +0.36%   42.1%  1.16    43.0%   ← 放量本身无增量（低于 L1）
  L3 长下影+缩量 3791   +0.61%   44.2%  1.32    39.3%
  L4 地量十字星  2470   +0.19%   42.7%  1.10    35.8%
  L5 破位反包     450   +0.49%   42.4%  1.24    39.1%
  L6 长下影+超跌  836   +1.66%   47.5%  1.82    52.3%   ← 左侧低吸基准
  L7 长下影+站MA5 4590  +0.63%   45.0%  1.32    40.7%
  L8 近3日≥2根下影 2114 +0.61%   44.9%  1.31    38.2%

关键分层（长下影按 pos60 = 收盘/60日高−1 切）：
  深跌 pos60≤−30%   n=819  f5=+1.69% 胜47.7% PF1.83 兑现53.1%
  中跌 −30~−15%     n=2878 f5=+0.46% 胜45.2% PF1.23 兑现40.1%
  浅跌 −15~0%       n=4931 f5=+0.44% 胜43.1% PF1.22 兑现37.6%
  非跌 >0%          n=0    （长下影本身就是下跌形态，非跌区间无样本）
→ **长下影的超额收益几乎全部来自超跌**；「放量」单独看反而略差于基准。

右侧确认分层（L6 票在 T+1 的状态 → 决定是否值得进）：
  T+1 涨 + 站MA5+MA10+MA20  n=120 f5=+6.05% 胜67.5% PF6.77 兑现82.5%  ← 主战场
  T+1 涨 + 站MA5+MA10        n=102 f5=+4.61% 胜63.7% PF4.49 兑现78.4%
  T+1 涨 + 站MA5             n=94  f5=+1.87% 胜54.3% PF2.18 兑现66.0%
  T+1 涨（仅涨）             n=78  f5=+2.87% 胜61.5% PF3.16 兑现57.7%
  T+1 跌（未确认）           n=314 f5=−0.81% 胜31.8% PF0.72 兑现33.4%  ← 负期望，必须排除

→ **双入口设计成立**：
  · 入口一「左侧低吸」：深跌长下影当日买（PF1.82，弱但正）→ 需小仓位试错。
  · 入口二「右侧确认」：等 T+1 站回 MA5/10/20 再买（PF6.77 / 兑现 82.5%）→ 主战场。
  · 未确认（T+1 继续跌）= 负期望 → 硬排除，不是降权。

本模块是 PC 单一事实源；APK 端 `WboShort.kt` 镜像同判据（E 档）。
开关：`WBO_SCHEMES` 含 E 才启用；`WBO_E_RIGHT_CONFIRM=on` = 只做右侧确认（默认 on，
因为左侧单独买 PF 仅 1.82 且兑现率仅 52%，性价比明显低于右侧）。
"""
from __future__ import print_function
import os

# 形态阈值（与回测脚本 rebound_pattern_bt.py 严格一致，改一处必须两处同改）
SHADOW_BODY_RATIO = 2.0    # 下影线 ≥ 实体 × 2.0
SHADOW_RANGE_RATIO = 0.40  # 下影线 ≥ 当根振幅 × 40%
POS60_DEEP = -0.30         # 超跌：收盘较 60 日高 ≤ −30%
VOL_MA_LEN = 5             # 放量/缩量对照的前 N 日均量


def _ma(vals, n, i):
    """i 日（含）往前 n 日均值；不足返回 None。"""
    if i + 1 < n:
        return None
    return sum(vals[i - n + 1:i + 1]) / float(n)


def long_lower_shadow(snaps, i):
    """长下影线判定（阳线 + 下影 ≥ 实体×2 + 下影 ≥ 振幅×40%）。"""
    if i < 0 or i >= len(snaps):
        return False
    s = snaps[i]
    try:
        h = float(s.get('high') or s.get('close') or 0)
        l = float(s.get('low') or s.get('close') or 0)
        c = float(s.get('close') or 0)
        o = float(s.get('open') or s.get('close') or 0)
    except (TypeError, ValueError):
        return False
    if min(h, l, c) <= 0:
        return False
    rng = h - l
    if rng <= 0:
        return False
    lower = min(o, c) - l
    body = abs(c - o)
    if c <= o:                     # 必须阳线（收 > 开）
        return False
    return lower >= body * SHADOW_BODY_RATIO and lower / rng >= SHADOW_RANGE_RATIO


def pos60(snaps, i):
    """收盘较近 60 日最高价的相对位置（负 = 距高点跌幅）。"""
    if i < 0 or i >= len(snaps):
        return 0.0
    win = snaps[max(0, i - 59):i + 1]
    hi = 0.0
    for s in win:
        try:
            hi = max(hi, float(s.get('high') or s.get('close') or 0))
        except (TypeError, ValueError):
            continue
    c = float(snaps[i].get('close') or 0)
    if hi <= 0 or c <= 0:
        return 0.0
    return c / hi - 1.0


def volume_ratio(snaps, i):
    """当日量 / 前 N 日均量（无历史返回 None）。"""
    if i < VOL_MA_LEN or i >= len(snaps):
        return None
    vs = []
    for s in snaps[max(0, i - VOL_MA_LEN):i + 1]:
        try:
            vs.append(float(s.get('volume') or 0))
        except (TypeError, ValueError):
            vs.append(0.0)
    if len(vs) < VOL_MA_LEN + 1:
        return None
    vma = sum(vs[:-1]) / float(VOL_MA_LEN)
    if vma <= 0:
        return None
    return vs[-1] / vma


def left_entry(snaps, i):
    """左侧低吸判据：深跌 + 长下影线。

    返回 dict（含说明），不满足返回 None。
    """
    if i is None or i < 60 or i >= len(snaps):
        return None
    if not long_lower_shadow(snaps, i):
        return None
    p60 = pos60(snaps, i)
    if p60 > POS60_DEEP:
        return None
    vr = volume_ratio(snaps, i)
    vol_note = ''
    if vr is not None:
        if vr >= 1.5:
            vol_note = ' 放量%.1f×' % vr
        elif vr <= 0.8:
            vol_note = ' 缩量%.1f×' % vr
    return {
        'flag': '🅴E·左侧低吸(深跌长下影)',
        'scheme': 'E',
        'pos60': round(p60 * 100, 1),
        'vol_ratio': round(vr, 2) if vr is not None else None,
        'note': '深跌%.0f%% + 长下影%s' % (p60 * 100, vol_note),
    }


def right_confirm(snaps, i):
    """右侧确认判据：信号日(i)之后 T+1 站回 MA5/MA10/MA20。

    注意「确认」用的是 **i+1 这根已收盘的 K 线**，因此调用方必须在
    i+1 已收盘后（即 i+2 起算买点）才用它下单 → 无未来函数。
    返回 dict（含确认强度），不满足返回 None。
    """
    j = i + 1
    if j < 20 or j >= len(snaps):
        return None
    try:
        c = [float(s.get('close') or 0) for s in snaps]
    except (TypeError, ValueError):
        return None
    if c[j] <= 0:
        return None
    # T+1 必须涨（否则 = 未确认 = 负期望，直接排除）
    if c[j] <= c[i]:
        return None
    mas = {}
    for n in (5, 10, 20):
        m = _ma(c, n, j)
        if m is None:
            return None
        mas[n] = m
    if c[j] < mas[5]:
        return None                      # 没站回 MA5 → 未确认
    score = 1
    if c[j] >= mas[10]:
        score += 1
    if c[j] >= mas[20]:
        score += 1
    return {
        'confirmed': True,
        'score': score,                  # 1=只站MA5 / 2=+MA10 / 3=+MA20
        'label': '确认站MA%s' % '/'.join(str(n) for n, m in sorted(mas.items()) if c[j] >= m),
        'confirm_date': snaps[j].get('date'),
    }


def scan(snaps, lookback=3):
    """在最近 lookback 根内找「左侧低吸 + 可选右侧确认」的候选。

    返回 (hit_index, info) 或 (None, None)。
      · hit_index = 形态成立日（左侧买点）
      · info.confirmed = T+1 是否已确认（决定是左侧买还是等右侧）
    """
    n = len(snaps)
    for k in range(1, max(1, lookback) + 1):
        i = n - k
        if i < 60:
            break
        info = left_entry(snaps, i)
        if not info:
            continue
        # 右侧确认：需要 i+1 已收盘
        rc = right_confirm(snaps, i)
        info['right'] = rc
        info['confirmed'] = bool(rc)
        if rc:
            info['flag'] = '🅴E·右侧确认(%s)' % rc['label']
            info['note'] = info['note'] + ' → ' + rc['label']
        return i, info
    return None, None


def e_enabled():
    """E 档是否启用（WBO_SCHEMES 含 E）。"""
    import os
    raw = (os.environ.get('WBO_SCHEMES') or 'A').replace(' ', '')
    return 'E' in {x.upper() for x in raw.split(',') if x}


def right_only():
    """是否只做右侧确认（默认 on：左侧单独买 PF 仅 1.82）。

    `WBO_E_RIGHT_CONFIRM=off` 可关掉 → 允许纯左侧低吸试错仓。
    """
    v = (os.environ.get('WBO_E_RIGHT_CONFIRM') or 'on').strip().lower()
    return v not in ('0', 'off', 'false', 'no')
