# -*- coding: utf-8 -*-
"""分时做T信号（2026-11-26）：用 QMT 实时1分钟K线做日内高抛低吸。

数据源：data/_qmt_bridge/minute_export.json（QMT内置策略导出，每60s）
字段：{ts, bars:{CODE:{t,c,o,h,l,v},...}}

用户口径：量化做大的好处是数据时效性——做T必须用分时，不能用日线猜。

信号（全部只用已发生的分钟K，无未来函数）：
  1) 均价线(VWAP)偏离：价格 < VWAP*(1-0.5%) 且量能温和 → 正T低吸区间
                        价格 > VWAP*(1+0.5%) → 反T高抛区间
  2) 日内位置：当前价在当日 high/low 的 pos<30% → 低吸；pos>70% → 高抛
  3) 均价线斜率：VWAP 上行 + 价上穿VWAP → 正T确认；VWAP 下行 + 价下穿 → 反T确认
  4) 尾盘回归：14:30 后偏离收敛 → 平T仓（不留隔夜T）
输出 dict: {action: BUY/RTS/HOLD, reason, vwap, pos, dev, buy_px, sell_px, confidence}
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys, statistics

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, TOOLS)
ROOT = os.path.dirname(TOOLS)
MINUTE = os.path.join(ROOT, 'data', '_qmt_bridge', 'minute_export.json')


def load_minute(code, max_age_sec=300):
    """取某票分时K线（自动归一代码格式），过期返回[]。"""
    try:
        d = json.load(open(MINUTE, encoding='utf-8'))
    except Exception:
        return []
    import time
    if time.time() - float(d.get('ts') or 0) > max_age_sec:
        return []
    bars = d.get('bars') or {}
    bare = str(code or '')[-6:]
    for k in (code, str(code or '').upper(), bare):
        if k in bars:
            return bars[k]
    for k, v in bars.items():
        if str(k).replace('.SH','').replace('.SZ','') == bare:
            return v
    return []


def analyze(bars, last_price=None):
    """分时做T信号。bars = [{t,c,o,h,l,v}] 升序。"""
    if not bars or len(bars) < 5:
        return {'action': 'HOLD', 'reason': '分时数据不足(<5根)', 'n': len(bars or [])}
    seq = bars[-60:]  # 近60分钟
    c = [float(x.get('c') or 0) for x in seq]
    h = [float(x.get('h') or 0) for x in seq]
    l = [float(x.get('low') or x.get('l') or 0) for x in seq]
    v = [float(x.get('v') or x.get('volume') or 0) for x in seq]
    cur = float(last_price or c[-1])
    if cur <= 0: cur = c[-1]
    # VWAP（累计成交额/量）
    cv = sum(c[k]*v[k] for k in range(len(c)))
    vv = sum(v)
    vwap = cv/vv if vv > 0 else sum(c)/len(c)
    # 日内高低位置
    hi, lo = max(h), min(x for x in l if x > 0) if any(x > 0 for x in l) else min(c)
    pos = (cur-lo)/(hi-lo)*100 if hi > lo else 50.0
    dev = (cur/vwap-1)*100 if vwap > 0 else 0.0
    # VWAP斜率（最近10根）
    vwap_recent = sum(c[-10:]*1.0)/10 if False else sum(c[-10:])/10
    vwap_prev = sum(c[-20:-10])/10 if len(c) >= 20 else vwap_recent
    slope = vwap_recent - vwap_prev
    # 上穿/下穿
    cross_up = len(c) >= 3 and c[-2] <= vwap and c[-1] > vwap
    cross_dn = len(c) >= 3 and c[-2] >= vwap and c[-1] < vwap
    # 时段（从时间戳 t=YYYYMMDDHHMMSS）
    tstr = str(seq[-1].get('t') or '')[-6:]
    hhmm = int(tstr[:4]) if tstr.isdigit() and len(tstr) >= 4 else 0
    tail = hhmm >= 1430
    # 决策
    action, reason, conf = 'HOLD', '', 0
    if tail and abs(dev) > 0.3:
        action = 'RTS' if dev > 0 else 'BUY'
        reason = '尾盘偏离回归(%.2f%%)→平T仓' % dev
        conf = 60
    elif pos < 30 and dev < -0.5 and (cross_up or slope > 0):
        action = 'BUY'
        reason = '分时低位(pos%.0f%%,偏离%.2f%%,VWAP%s)→正T低吸' % (
            pos, dev, '上行' if slope > 0 else '走平')
        conf = 75 if cross_up else 60
    elif pos > 70 and dev > 0.5 and (cross_dn or slope < 0):
        action = 'RTS'
        reason = '分时高位(pos%.0f%%,偏离%.2f%%,VWAP%s)→反T高抛' % (
            pos, dev, '下行' if slope < 0 else '走平')
        conf = 75 if cross_dn else 60
    else:
        reason = '分时中性(pos%.0f%%,偏离%.2f%%)→观望' % (pos, dev)
    return {
        'action': action, 'reason': reason, 'confidence': conf,
        'vwap': round(vwap, 3), 'pos': round(pos, 1), 'dev': round(dev, 2),
        'cur': round(cur, 3), 'hi': round(hi, 3), 'lo': round(lo, 3),
        'buy_px': round(min(cur * 0.995, vwap * 0.99), 3),
        'sell_px': round(max(cur * 1.005, vwap * 1.01), 3),
        'n': len(seq), 'tail': tail,
    }


if __name__ == '__main__':
    for code in ['000001.SZ', '000333.SZ']:
        bars = load_minute(code)
        r = analyze(bars)
        print(code, 'n', len(bars), json.dumps(r, ensure_ascii=False))
