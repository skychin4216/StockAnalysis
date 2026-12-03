# -*- coding: utf-8 -*-
"""拉高出货风险识别（2026-11-20）——选股/做T共用节点算法单一事实源。

背景：用户观察急拉后可能是拉高出货(后10日-20%)也可能是主升(+58%)，要一个 node 供多 usecase 用。
统计依据：data/_stats/distribution_risk_bt.json（8266急拉事件，2022起全池）：
  · 出货特征组(高位/连续上影/放量滞涨) 后10日均+0.6~0.9%、中位转负、下跌占比54%（弱于全样本+1.96%）
  · 强势续涨组(收盘位>0.85+量比>1.2) 后10日均+2.31%（明显强）
  · 区分度有限(下跌占比仅49%->54%)，故用「降权/加权」而非一票否决。

接口：score(snaps, i=None) -> {risk: 'high'|'mid'|'low', score: 0~10, reasons: [...]}
  risk/score 越高 = 越像出货（应降权）；低 = 强势续涨（可加权）。
  snaps 为旧→新升序 dict列表，含 close/open/high/low/volume。
"""
from __future__ import print_function
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---


def _rsi(cs, n=6):
    if len(cs) < n + 1: return 50.0
    g = sum(max(cs[i]-cs[i-1], 0) for i in range(len(cs)-n, len(cs))) / n
    l = sum(max(cs[i-1]-cs[i], 0) for i in range(len(cs)-n, len(cs))) / n
    return 100.0*g/(g+l) if g+l > 0 else 50.0


def score(snaps, i=None):
    if not snaps or len(snaps) < 25:
        return {'risk': 'low', 'score': 0.0, 'reasons': ['数据不足']}
    i = (len(snaps)-1) if i is None else min(i, len(snaps)-1)
    s = snaps[i]; prev = snaps[i-1]
    c = [x['close'] for x in snaps[:i+1]]
    v = [float(x.get('volume') or 0) for x in snaps[:i+1]]
    hi, lo, op, cl = s['high'], s['low'], s['open'], s['close']
    rng = hi - lo if hi > lo else 1.0
    upper = (hi - max(op, cl)) / rng
    pos = (cl - lo) / rng
    chg = (cl/prev['close']-1)*100 if prev['close'] > 0 else 0
    volr = v[-1]/(sum(v[-6:-1])/5) if sum(v[-6:-1]) > 0 else 1.0
    chg20 = (cl/c[-21]-1)*100 if len(c) >= 21 else 0
    # 近3日上影频现
    ups = 0
    for j in range(max(0,i-2), i+1):
        x = snaps[j]; r = x['high']-x['low']
        if r > 0 and (x['high']-max(x['open'], x['close']))/r > 0.3: ups += 1

    sc = 0.0; reasons = []
    # 出货加分（降权项）
    if chg20 > 20: sc += 2.0; reasons.append('高位20日涨%.0f%%+2' % chg20)
    if ups >= 2: sc += 2.0; reasons.append('连续上影%d根+2' % ups)
    if volr > 2 and pos < 0.5: sc += 2.0; reasons.append('放量滞涨(量比%.1f收盘位%.2f)+2' % (volr, pos))
    if upper > 0.4: sc += 1.5; reasons.append('长上影%.2f+1.5' % upper)
    if _rsi(c) > 70: sc += 1.0; reasons.append('RSI超买+1')
    if chg >= 7 and pos < 0.6: sc += 1.5; reasons.append('急拉近涨停但收盘弱+1.5')
    # 强势续涨减分（加权项）
    if pos > 0.85 and volr > 1.2:
        sc -= 2.0; reasons.append('强势续涨(收盘位%.2f量比%.1f)-2' % (pos, volr))
    sc = max(0.0, min(10.0, sc))
    risk = 'high' if sc >= 5 else ('mid' if sc >= 2.5 else 'low')
    return {'risk': risk, 'score': round(sc, 1), 'reasons': reasons or ['无出货特征']}


def multiplier(result, high=0.7, low=1.05):
    """给选股打分用的乘数：高风险降权、低风险小幅加权。"""
    r = result.get('risk')
    return high if r == 'high' else (1.0 if r == 'mid' else low)


if __name__ == '__main__':
    import json, os, sys
    ROOT = _ROOT
    sys.path.insert(0, TOOLS)
    from kline import kline_store as K 
    store = K.load_store()
    for code in sys.argv[1:] or ['sz000823', 'sz000593']:
        snaps = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
        print(code, json.dumps(score(snaps), ensure_ascii=False))
