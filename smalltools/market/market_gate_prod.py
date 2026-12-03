# -*- coding: utf-8 -*-
"""按市场匹配指数的生产闸门/加分（2026-11-23）。

基于实测（§87.2）：各市场对应指数的方向完全不同，不能用统一闸门。

规则（回测支撑）：
  上证主板 60xxxx ：指数涨>5% 胜81.6%/+11.34%，跌>10% 胜44.4%/-1.36%
    → 指数深跌时**扣分/跳过**；指数上涨时**加分**
  创业板 300/301  ：指数跌5-10% 胜71.1%/+6.53%，涨>5% 胜37.5%/+3.00%
    → 指数深跌时**加分**
  深主板 000-002  ：指数跌>10% 胜66.7%/+9.57%
    → 深跌加分
  科创 688        ：样本少，不特殊处理

接口：
  market_of(code) -> 'sh'|'sz'|'cyb'|'kcb'|'bj'
  index_state(store, code, date) -> {dev, nolow3, idx_name}
  score_adjust(store, code, date) -> (delta, reason)   加分/扣分
  hard_gate(store, code, date) -> (ok, reason)         硬闸门（仅上证深跌时拒）
"""
from __future__ import print_function
import os
import sys
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

sys.path.insert(0, HERE)

INDEX_OF = {
    'sh': ('sh000001', '上证指数'),
    'sz': ('sz399001', '深证成指'),
    'cyb': ('sz399006', '创业板指'),
    'kcb': ('sh000688', '科创50'),
    'bj': ('bj899050', '北证50'),
}

_CACHE = {}


def market_of(code):
    """判断市场。"""
    b = str(code)[-6:]
    if b.startswith('688'):
        return 'kcb'
    if b.startswith(('300', '301')):
        return 'cyb'
    if b.startswith(('8', '4')):
        return 'bj'
    if b.startswith('6'):
        return 'sh'
    return 'sz'


def _states(store, mkt):
    """缓存各指数状态（2026-11-23 修：key 带 store id，避免换 store 后拿到旧缓存）。"""
    key = ('st', id(store), mkt)
    if key in _CACHE:
        return _CACHE[key]
    code, name = INDEX_OF.get(mkt, (None, None))
    if not code:
        _CACHE[key] = {}
        return {}
    try:
        from phase import phase4_indicators as PI 
        sn = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
        if len(sn) < 80:
            _CACHE[key] = {}
            return {}
        c = [s['close'] for s in sn]
        lo = [s.get('low') or s['close'] for s in sn]
        ma20 = PI.sma(c, 20)
        st = {}
        for i in range(60, len(sn)):
            if not ma20[i]:
                continue
            st[sn[i]['date']] = {
                'dev': round((c[i] / ma20[i] - 1) * 100, 2),
                'nolow3': all(lo[i - j] >= min(lo[max(0, i - j - 3):i - j]) for j in (1, 2, 3)) if i >= 4 else False,
            }
        _CACHE[key] = st
        return st
    except Exception:
        _CACHE[key] = {}
        return {}


def index_state(store, code, date):
    mkt = market_of(code)
    st = _states(store, mkt)
    g = st.get(date) or {}
    return {'market': mkt, 'idx_name': INDEX_OF.get(mkt, ('', ''))[1],
            'dev': g.get('dev'), 'nolow3': g.get('nolow3')}


def score_adjust(store, code, date):
    """返回 (加分delta, 原因)。加分范围 -10 ~ +15。"""
    s = index_state(store, code, date)
    dev = s['dev']
    if dev is None:
        return 0, '无指数数据'
    mkt = s['market']
    if mkt == 'sh':
        # 上证主板：指数涨加分、深跌扣分
        if dev > 5:
            return 15, '上证涨%.1f%%(历史胜81.6%%)' % dev
        if dev > 0:
            return 5, '上证涨%.1f%%' % dev
        if dev < -10:
            return -10, '上证跌%.1f%%(历史胜44.4%%)' % dev
        return 0, '上证跌%.1f%%' % dev
    if mkt == 'cyb':
        # 创业板：指数深跌加分
        if -10 <= dev < -5:
            return 15, '创业板指跌%.1f%%(历史胜71.1%%)' % dev
        if dev < -10:
            return 12, '创业板指深跌%.1f%%' % dev
        if dev > 5:
            return -5, '创业板指涨%.1f%%(历史胜37.5%%)' % dev
        return 0, '创业板指%.1f%%' % dev
    if mkt == 'sz':
        # 深主板：深跌加分
        if dev < -10:
            return 15, '深证跌%.1f%%(历史胜66.7%%)' % dev
        if dev > 5:
            return 8, '深证涨%.1f%%' % dev
        return 0, '深证%.1f%%' % dev
    # 科创/北交：不特殊处理
    return 0, '%s%.1f%%' % (s['idx_name'], dev)


def hard_gate(store, code, date):
    """硬闸门：仅上证主板在指数深跌>10%时拒绝（历史胜44%/-1.36%）。"""
    s = index_state(store, code, date)
    # dev=None（无指数数据）时放行：数据缺失不应阻塞交易，但由 score_adjust 记 '无指数数据'
    if s['market'] == 'sh' and s['dev'] is not None and s['dev'] < -10:
        return False, '上证跌%.1f%%<-10%%(历史胜44.4%%/-1.36%%)，本轮不买' % s['dev']
    return True, ''


if __name__ == '__main__':
    from kline.kline_store import load_store
    st = load_store()
    for c in ('sh600188', 'sz000651', 'sz300750', 'sh688981'):
        d = max(_states(st, market_of(c)).keys()) if _states(st, market_of(c)) else None
        print('%-10s 市场=%-3s %s' % (c, market_of(c), score_adjust(st, c, d)))
