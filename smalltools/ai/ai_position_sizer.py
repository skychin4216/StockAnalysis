# -*- coding: utf-8 -*-
"""AI 仓位管理（2026-11-23）—— 按市场状态 + 信号强度动态定仓位。

用户要求：加上AI功能对仓位进行管理。规则基于已回测的结论：
1. 科创50深跌<-5%（胜率64.6% vs 49.0%）→ 允许更高总仓
2. 信号强度（_wave_atr_exit.strength_score）越高 → 单票仓位越大
3. 大盘熔断/暴跌 → 清零
4. 最多持3只，单票不超过总仓1/3

输出：{total_ratio, per_stock_ratio, max_stocks, reasons}
"""
from __future__ import print_function
import json, os, sys
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)

# 仓位档位
MAX_STOCKS = 3
PER_STOCK_CAP = 1.0 / 3      # 单票不超过总仓1/3


def _kc_dev(store, date=None):
    """科创50距MA20偏离%。"""
    try:
        from screen.kechuang_gate_verify import kc_states
        st = kc_states(store) or {}
        if not st:
            return None
        if date is None:
            date = max(st.keys())
        return (st.get(date) or {}).get('dev')
    except Exception:
        return None


def _crash_on():
    """熔断是否触发。"""
    try:
        from crash import crash_circuit as CC 
        from kline import kline_store as K 
        st = K.load_store()
        sn = [s for s in (st.get('sh000001', {}).get('snaps') or []) if s.get('close')][-10:]
        if len(sn) < 5:
            return False
        r = CC.state(sn)
        # 2026-11-23 修：_crash_circuit.state 返回键是 halted/clear，原来查 halt 无效
        return bool(r.get('halted') or r.get('halt') or r.get('clear'))
    except Exception:
        return False


def size_positions(store, signals=None, total_capital=None):
    """计算仓位方案。

    signals: [{code, strength}]（strength 0~100，来自 _wave_atr_exit.strength_score）
    返回 {
      'total_ratio': 总仓位比例(0~1),
      'per_stock': [{'code','ratio','amount','reason'}],
      'max_stocks': 3,
      'reasons': [...]
    }
    """
    reasons = []
    # ① 熔断 → 空仓
    if _crash_on():
        return {'total_ratio': 0.0, 'per_stock': [], 'max_stocks': MAX_STOCKS,
                'reasons': ['大盘熔断/暴跌 → 空仓']}

    # ② 市场状态定总仓
    dev = _kc_dev(store)
    if dev is None:
        total = 0.4
        reasons.append('科创50无数据 → 保守总仓40%')
    elif dev < -10:
        total = 0.7
        reasons.append('科创50跌%.1f%%(深跌) → 总仓70%%（历史胜率83%%）' % dev)
    elif dev < -5:
        total = 0.6
        reasons.append('科创50跌%.1f%%(够深) → 总仓60%%（历史胜率64.6%%）' % dev)
    elif dev < 0:
        total = 0.4
        reasons.append('科创50跌%.1f%%(浅跌) → 总仓40%%以控风险' % dev)
    else:
        total = 0.3
        reasons.append('科创50涨%.1f%%(无深跌机会) → 总仓30%%' % dev)

    # ③ 按信号强度分配单票
    sigs = (signals or [])[:MAX_STOCKS]
    per = []
    if sigs:
        # 强度加权，单票不超过1/3
        weights = []
        for s in sigs:
            sc = float(s.get('strength') or 50)
            # 80+ → 1.0, 40 → 0.7, <20 → 0.5
            w = 1.0 if sc >= 80 else (0.7 if sc >= 40 else 0.5)
            weights.append(w)
        wsum = sum(weights) or 1.0
        for s, w in zip(sigs, weights):
            ratio = min(PER_STOCK_CAP, total * w / wsum)
            per.append({'code': s.get('code'), 'ratio': round(ratio, 3),
                        'amount': round((total_capital or 0) * ratio, 0) if total_capital else None,
                        'strength': s.get('strength'),
                        'reason': '强度%s → 单票%.0f%%总仓' % (s.get('strength'), ratio * 100)})
        reasons.append('信号%d只，按强度加权分配' % len(sigs))
    else:
        reasons.append('无信号 → 只给仓位上限，不分配')

    return {'total_ratio': round(total, 2), 'per_stock': per,
            'max_stocks': MAX_STOCKS, 'kc_dev': dev, 'reasons': reasons}


if __name__ == '__main__':
    sys.path.insert(0, HERE)
    from kline.kline_store import load_store
    st = load_store()
    print('=== 无信号（只看总仓）===')
    print(json.dumps(size_positions(st), ensure_ascii=False, indent=2))
    print('\n=== 模拟2个信号 ===')
    r = size_positions(st, signals=[{'code': 'sh600188', 'strength': 85},
                                    {'code': 'sz000651', 'strength': 45}], total_capital=100000)
    print(json.dumps(r, ensure_ascii=False, indent=2))
