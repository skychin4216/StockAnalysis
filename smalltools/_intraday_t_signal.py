# -*- coding: utf-8 -*-
"""分时做T信号（2026-11-22）—— 按《短线分时做T完整实战手册》实现。

手册核心（可量化部分）：
1. 分时优先、K线辅助
2. 量能标准：对比「前30分钟均量」——拉升<70%无量、急跌<50%洗盘、放量>150%真出货
3. 均价线（VWAP）为多空分界
4. 14:00定方向
5. 大盘/板块同向确认（逆势降权）
6. 止损 0.5%-1%，单日累计亏2%停手
7. 交易窗口：10:00-11:20 / 14:00-14:40

接口：
  analyze(minute_bars, day_snaps, idx_state, sector_state) -> dict
    minute_bars: [{time,open,close,high,low,volume}] 升序，当日分时
    day_snaps:   日线（辅助）
  -> {t_signal: BUY_T|SELL_T|HOLD|NO_TRADE, reason, vwap, vol_ratio, window_ok, aligned}
"""
from __future__ import print_function
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# 手册参数
VOL_WEAK = 0.70      # 拉升量能 < 前30分钟均量70% = 无量
VOL_WASH = 0.50      # 急跌量能 < 50% = 洗盘可接
VOL_DUMP = 1.50      # 放量 > 150% = 真出货
STOP_PCT = 1.0       # 单次止损上限%
DAY_LOSS_LIMIT = 2.0 # 单日累计亏损上限%
WINDOWS = [((10, 0), (11, 20)), ((14, 0), (14, 40))]   # 有效交易窗口


def _hm(t):
    """'HH:MM' 或 'HHMM' -> (h,m)。"""
    s = str(t).replace(':', '')
    if len(s) >= 4 and s[:4].isdigit():
        return int(s[:2]), int(s[2:4])
    return (0, 0)


def in_window(t):
    hm = _hm(t)
    for a, b in WINDOWS:
        if a <= hm <= b:
            return True
    return False


def vwap_of(bars):
    """当日均价线（VWAP）。"""
    num = 0.0
    den = 0.0
    for b in bars:
        v = float(b.get('volume') or 0)
        px = (float(b.get('high') or b['close']) + float(b.get('low') or b['close'])
              + float(b['close'])) / 3.0
        num += px * v
        den += v
    return num / den if den > 0 else 0.0


def avg_vol_first30(bars):
    """前30分钟均量（按bar数近似：若1分钟bar取前30根）。"""
    if not bars:
        return 0.0
    k = min(30, len(bars))
    return sum(float(b.get('volume') or 0) for b in bars[:k]) / k


def analyze(minute_bars, idx_state=None, sector_state=None):
    """分时做T信号。返回 dict。"""
    if not minute_bars or len(minute_bars) < 10:
        return {'t_signal': 'NO_TRADE', 'reason': '分时数据不足'}
    cur = minute_bars[-1]
    px = float(cur['close'])
    vwap = vwap_of(minute_bars)
    base_vol = avg_vol_first30(minute_bars)
    cur_vol = float(cur.get('volume') or 0)
    vr = cur_vol / base_vol if base_vol > 0 else 1.0
    window_ok = in_window(cur.get('time') or cur.get('date') or '')
    # 大盘/板块同向（逆势降权）
    aligned = True
    if idx_state is not None:
        aligned = aligned and (idx_state >= 0)
    if sector_state is not None:
        aligned = aligned and (sector_state >= 0)

    # 早盘前30分钟不操作
    hm = _hm(cur.get('time') or cur.get('date') or '')
    if hm < (10, 0):
        return {'t_signal': 'NO_TRADE', 'reason': '早盘观察期(9:30-10:00)',
                'vwap': round(vwap, 3), 'vol_ratio': round(vr, 2)}

    # ① 无量急跌回踩均价线企稳 → BUY_T（手册6大必买点1）
    if px <= vwap * 1.002 and vr < VOL_WASH and aligned:
        return {'t_signal': 'BUY_T', 'reason': '无量急跌回踩均价线(量%.0f%%<50%%)' % (vr * 100),
                'vwap': round(vwap, 3), 'vol_ratio': round(vr, 2), 'window_ok': window_ok}

    # ② 无量脉冲冲高远离均价线 → SELL_T（手册6大必卖点1）
    if px >= vwap * 1.015 and vr < VOL_WEAK:
        return {'t_signal': 'SELL_T', 'reason': '无量冲高偏离均价%.1f%%(量%.0f%%<70%%)' % (
            (px / vwap - 1) * 100, vr * 100),
            'vwap': round(vwap, 3), 'vol_ratio': round(vr, 2), 'window_ok': window_ok}

    # ③ 放量急跌 → 真出货，不接（手册）
    if px < vwap and vr > VOL_DUMP:
        return {'t_signal': 'NO_TRADE', 'reason': '放量急跌%.0f%%=真出货，不接' % (vr * 100),
                'vwap': round(vwap, 3), 'vol_ratio': round(vr, 2)}

    # ④ 逆势信号降权
    if not aligned:
        return {'t_signal': 'HOLD', 'reason': '大盘/板块逆势，降权观望',
                'vwap': round(vwap, 3), 'vol_ratio': round(vr, 2)}

    # ⑤ 垃圾时间（横盘织布、量能枯竭）
    if vr < 0.4 and abs(px / vwap - 1) < 0.003:
        return {'t_signal': 'NO_TRADE', 'reason': '垃圾时间(量能枯竭+横盘)',
                'vwap': round(vwap, 3), 'vol_ratio': round(vr, 2)}

    return {'t_signal': 'HOLD', 'reason': '无明确信号', 'vwap': round(vwap, 3),
            'vol_ratio': round(vr, 2), 'window_ok': window_ok}


def risk_check(entry_price, cur_price, day_pnl_pct=0.0):
    """做T风控：单次止损1%、单日累计亏2%停手。"""
    loss = (cur_price / entry_price - 1) * 100 if entry_price > 0 else 0
    if loss <= -STOP_PCT:
        return {'action': 'STOP', 'reason': '单次止损-%.1f%%(上限1%%)' % loss}
    if day_pnl_pct <= -DAY_LOSS_LIMIT:
        return {'action': 'STOP_ALL', 'reason': '单日累计亏%.1f%%，当日停手' % day_pnl_pct}
    return {'action': 'OK', 'loss': round(loss, 2)}


if __name__ == '__main__':
    # 自测：构造一段分时
    bars = [{'time': '09:%02d' % m, 'open': 10.0, 'close': 10.0 + 0.01 * (m % 5),
             'high': 10.05, 'low': 9.95, 'volume': 1000} for m in range(30, 60)]
    bars += [{'time': '10:%02d' % m, 'open': 10.0, 'close': 9.92, 'high': 10.0,
              'low': 9.90, 'volume': 400} for m in range(0, 10)]
    print(analyze(bars, idx_state=0.5, sector_state=0.3))
