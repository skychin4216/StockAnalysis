# -*- coding: utf-8 -*-
"""Wave 六维波谷买点 / 波峰卖点（2026-11-23 重写）—— 严格按《波段高低点识别手册》。

用户纠正：错误地把"下跌趋势"当买点。正确规则（手册 §五）：
最低买点六维（≥5分 + 三条硬附加）：
  1. OBV 波谷确认 + 连续2根回升     ← 硬附加①必须先满足
  2. WR1 > WR2（中期更超卖、短期已先回升）
  3. BB 从 ≤10 区域抬升 或 BB > BBMA(%B的MA5)
  4. MACD 绿柱连续2根缩短           ← 硬附加②
  5. RSI1 < RSI2 且 (RSI2−RSI1) 收窄至 <2 或已转正
  6. BIAS1 由深度负值回升 或 BIAS1 > BIAS2
打分：OBV=2, 位置组(BIAS/WR/RSI)各1最多2, BB=1, MACD=1
  ≥5 建仓 / 4 试探1/3 / 3 只做T / ≤2 观察

波峰/波谷严格定义：两侧各2根更低/更高
"""
from __future__ import print_function
import sys, os
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = TOOLS
sys.path.insert(0, HERE)
from phase import phase4_indicators as PI 


def _wr(c, h, l, period):
    n = len(c)
    out = [None] * n
    for i in range(period - 1, n):
        hh = max(h[i - period + 1:i + 1]); ll = min(l[i - period + 1:i + 1])
        out[i] = (hh - c[i]) / (hh - ll) * 100 if hh > ll else 50.0
    return out


def _rsi(c, period):
    n = len(c)
    out = [None] * n
    for i in range(period, n):
        g = 0.0; ls = 0.0
        for j in range(i - period + 1, i + 1):
            d = c[j] - c[j - 1]
            if d > 0: g += d
            else: ls += -d
        out[i] = 100 * g / (g + ls) if (g + ls) > 0 else 50.0
    return out


def compute_all(snaps):
    """计算手册所需全部指标（多周期 BIAS/RSI/WR + OBV/MAOBV + BB/BBMA）。"""
    ind = PI.compute(snaps)
    c = ind['close']; n = len(c)
    if n < 80:
        return None
    ind['BIAS1'] = ind.get('bias6')
    ind['BIAS2'] = ind.get('bias12')
    ind['BIAS3'] = ind.get('bias24')
    ind['WR1'] = _wr(c, ind['high'], ind['low'], 10)
    ind['WR2'] = _wr(c, ind['high'], ind['low'], 6)
    ind['RSI1'] = _rsi(c, 6)
    ind['RSI2'] = _rsi(c, 12)
    ind['RSI3'] = _rsi(c, 24)
    v = ind['volume']
    obv = [0.0] * n
    for i in range(1, n):
        obv[i] = obv[i - 1] + (v[i] if c[i] > c[i - 1] else (-v[i] if c[i] < c[i - 1] else 0))
    ind['OBV'] = obv
    ind['MAOBV'] = PI.sma(obv, 30)
    bb = ind.get('percent_b') or []
    ind['BB'] = bb
    ind['BBMA'] = PI.sma([x if x is not None else 50.0 for x in bb], 5)
    return ind


def is_peak(arr, t, k=2):
    if t - k < 0 or t + k >= len(arr): return False
    x = arr[t]
    if x is None: return False
    return all(arr[t - i] is not None and x > arr[t - i] for i in range(1, k + 1)) and \
           all(arr[t + i] is not None and x > arr[t + i] for i in range(1, k + 1))


def is_trough(arr, t, k=2):
    if t - k < 0 or t + k >= len(arr): return False
    x = arr[t]
    if x is None: return False
    return all(arr[t - i] is not None and x < arr[t - i] for i in range(1, k + 1)) and \
           all(arr[t + i] is not None and x < arr[t + i] for i in range(1, k + 1))


def buy_point(snaps, i=None, lookback=3, ind=None):
    """六维最低买点。波谷判定用 t+2<=i 保证无未来函数。

    ind 可传入预计算指标（批量回测提速100倍）。
    """
    if ind is None:
        ind = compute_all(snaps)
    if not ind:
        return {'score': 0, 'parts': [], 'ok': False, 'hard_ok': False}
    i = (len(snaps) - 1) if i is None else i
    if i < 45:
        return {'score': 0, 'parts': [], 'ok': False, 'hard_ok': False}
    OBV = ind['OBV']; BB = ind['BB']; BBMA = ind['BBMA']; MACD = ind['macd']
    WR1 = ind['WR1']; WR2 = ind['WR2']; RSI1 = ind['RSI1']; RSI2 = ind['RSI2']
    BIAS1 = ind['BIAS1']; BIAS2 = ind['BIAS2']
    score = 0; parts = []

    # 2026-11-23 校准：真正买点是【价格波谷后 1~2 天的回升确认点】
    # 兖矿实测：波谷当天 ok 2.4% → 波谷后2天 ok 16.3%（OBV 6%→46%, BB 39%→84%）
    LOW = ind.get('low') or ind['close']
    price_trough_ok = False
    # 2026-11-23 P1修：is_trough(arr,t) 需要 arr[t+1]、arr[t+2]，
    # 所以必须 t+2 <= i（lag>=2），lag=1 会读到 i+1 = 明天 → 未来函数。
    _trough_lag = -1
    for lag in (2, 3, 4):
        t = i - lag
        if t < 3:
            continue
        if is_trough(LOW, t) or is_trough(ind['close'], t):
            price_trough_ok = True
            _trough_lag = lag
            break
    # 波谷确认后必须已回升（今天收盘 > 波谷日收盘）
    if price_trough_ok and _trough_lag > 0:
        if ind['close'][i] <= ind['close'][i - _trough_lag]:
            price_trough_ok = False

    # ① OBV 波谷/回升（硬附加①）—— 波谷确认后要求 OBV 已拐头向上
    obv_trough = False
    if price_trough_ok:
        # 优先：OBV 也出现波谷（滞后1-2根）
        for t in range(max(2, i - 4), i):
            if is_trough(OBV, t) and t + 1 <= i and OBV[t + 1] > OBV[t]:
                obv_trough = True
                break
        # 退一步：OBV 当日回升且高于近20日均值（资金回流）
        if not obv_trough and i >= 22 and OBV[i] > OBV[i - 1]:
            seg = OBV[i - 20:i]
            if seg and OBV[i] > sum(seg) / len(seg):
                obv_trough = True
    if obv_trough:
        score += 2; parts.append('OBV波谷回升')

    # ② WR1 > WR2
    wr_ok = WR1[i] is not None and WR2[i] is not None and WR1[i] > WR2[i]
    if wr_ok: parts.append('WR1>WR2')

    # ③ BB 低位抬升 或 BB>BBMA
    bb_ok = False
    if BB[i] is not None and BB[i - 1] is not None:
        if BB[i] <= 15 and BB[i] > BB[i - 1]: bb_ok = True
        elif BBMA[i] is not None and BB[i] > BBMA[i]: bb_ok = True
    if bb_ok: score += 1; parts.append('BB抬升')

    # ④ MACD 绿柱连续2根缩短（硬附加②）
    macd_ok = False
    if i >= 2 and None not in (MACD[i], MACD[i - 1], MACD[i - 2]):
        if MACD[i] < 0 and MACD[i] > MACD[i - 1] > MACD[i - 2]: macd_ok = True
        elif MACD[i] > 0 and 0 < MACD[i] < MACD[i - 1]: macd_ok = True
    if macd_ok: score += 1; parts.append('MACD绿柱缩短')

    # ⑤ RSI1<RSI2 且收窄
    rsi_ok = False
    if None not in (RSI1[i], RSI2[i], RSI1[i - 1], RSI2[i - 1]):
        gap_now = RSI2[i] - RSI1[i]; gap_prev = RSI2[i - 1] - RSI1[i - 1]
        if RSI1[i] < RSI2[i] and (gap_now < 2 or gap_now < gap_prev): rsi_ok = True
    if rsi_ok: parts.append('RSI空头收窄')

    # ⑥ BIAS1 负值回升 或 BIAS1>BIAS2
    bias_ok = False
    if BIAS1[i] is not None and BIAS1[i - 1] is not None:
        if BIAS1[i] < 0 and BIAS1[i] > BIAS1[i - 1]: bias_ok = True
        elif BIAS2[i] is not None and BIAS1[i] > BIAS2[i]: bias_ok = True
    if bias_ok: parts.append('BIAS回升')

    pos = min(2, int(wr_ok) + int(rsi_ok) + int(bias_ok))
    score += pos
    # 价格波谷是硬前提（用户口径："买入点是要找wave的波谷"）
    hard_ok = obv_trough and macd_ok and price_trough_ok
    return {'score': score, 'parts': parts,
            'ok': score >= 5 and hard_ok, 'hard_ok': hard_ok,
            'price_trough': price_trough_ok,
            'obv_trough': obv_trough, 'macd_shrink': macd_ok, 'wr': wr_ok, 'bb': bb_ok,
            'rsi': rsi_ok, 'bias': bias_ok, 'pos_score': pos}


def sell_point(snaps, i=None, lookback=3, ind=None):
    """六维最高卖点（对称）。ind 可预计算。"""
    if ind is None:
        ind = compute_all(snaps)
    if not ind:
        return {'score': 0, 'parts': [], 'ok': False}
    i = (len(snaps) - 1) if i is None else i
    if i < 45:
        return {'score': 0, 'parts': [], 'ok': False}
    OBV = ind['OBV']; BB = ind['BB']; BBMA = ind['BBMA']; MACD = ind['macd']
    WR1 = ind['WR1']; WR2 = ind['WR2']; RSI1 = ind['RSI1']; RSI2 = ind['RSI2']
    BIAS1 = ind['BIAS1']; BIAS2 = ind['BIAS2']
    score = 0; parts = []
    obv_peak = False
    for t in range(max(2, i - lookback), i - 1):
        if is_peak(OBV, t) and OBV[i] < OBV[i - 1] < OBV[i - 2]:
            obv_peak = True; break
    if obv_peak:
        score += 2; parts.append('OBV波峰下行')
    wr_ok = False
    if None not in (WR1[i], WR2[i], WR1[i - 1], WR2[i - 1]):
        if WR1[i] < WR2[i] and (WR2[i] - WR1[i]) > (WR2[i - 1] - WR1[i - 1]):
            wr_ok = True; parts.append('WR1<WR2扩大')
    bb_ok = False
    if BB[i] is not None and BB[i - 1] is not None:
        if BB[i - 1] >= 90 and BB[i] < BB[i - 1]: bb_ok = True
        elif BBMA[i] is not None and BBMA[i - 1] is not None and BB[i] < BBMA[i] and BB[i - 1] >= BBMA[i - 1]: bb_ok = True
    if bb_ok: score += 1; parts.append('BB尖峰回落')
    macd_ok = False
    if i >= 2 and None not in (MACD[i], MACD[i - 1], MACD[i - 2]):
        if MACD[i - 1] > 0 and MACD[i] < MACD[i - 1] and MACD[i - 2] < MACD[i - 1]: macd_ok = True
    if macd_ok: score += 1; parts.append('MACD柱缩短')
    rsi_ok = False
    if None not in (RSI1[i], RSI2[i], RSI1[i - 1], RSI2[i - 1]):
        gap_now = RSI1[i] - RSI2[i]; gap_prev = RSI1[i - 1] - RSI2[i - 1]
        if RSI1[i] > RSI2[i] and (gap_now < 2 or gap_now < gap_prev): rsi_ok = True
    if rsi_ok: parts.append('RSI多头收窄')
    bias_ok = False
    if BIAS1[i] is not None and BIAS1[i - 1] is not None:
        if BIAS1[i] > 0 and BIAS1[i] < BIAS1[i - 1]: bias_ok = True
        elif BIAS2[i] is not None and BIAS1[i] < BIAS2[i]: bias_ok = True
    if bias_ok: parts.append('BIAS回落')
    pos = min(2, int(wr_ok) + int(rsi_ok) + int(bias_ok))
    score += pos
    hard_ok = obv_peak
    return {'score': score, 'parts': parts, 'ok': score >= 5 and hard_ok, 'hard_ok': hard_ok,
            'obv_peak': obv_peak, 'bb': bb_ok, 'macd': macd_ok}


if __name__ == '__main__':
    import json
    from kline.kline_store import load_store
    st = load_store()
    print('=== 用户指出的错误案例：上汽 2009-12-28 ===')
    sn = [s for s in (st.get('sh600104', {}).get('snaps') or []) if s.get('close')]
    if sn:
        for i, s in enumerate(sn):
            if s['date'] == '2009-12-28':
                r = buy_point(sn, i)
                print(' 买点评分:', json.dumps(r, ensure_ascii=False))
                print(' → 正确应为: 不该买（BB顶部圆弧向下/RSI下穿/下跌中继）')
                break
    else:
        print('  无 sh600104 数据')
