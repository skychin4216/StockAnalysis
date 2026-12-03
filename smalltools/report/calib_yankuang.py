# -*- coding: utf-8 -*-
"""兖矿能源六维波谷校准（2026-11-23）—— 用户点名样本。

目标：找出兖矿历史真实的"波谷买点"，看六维读数在那天的表现，
对比我的 buy_point 判定，定位差距在哪一维。

方法：
1. 用"局部最低点"（价格前后各5日最低）定义客观波谷
2. 在每个波谷日算六维读数（OBV/WR/BB/MACD/RSI/BIAS 各自是否满足）
3. 统计：真波谷日里，六维各维度的命中率
4. 对比：非波谷日的命中率（找区分度）
"""
from __future__ import print_function
import sys, os, json
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE); ROOT = os.path.dirname(HERE); sys.path.insert(0, ROOT)
from wave import wave_point6 as P6 
from kline.kline_store import load_store


def find_price_troughs(c, lo, k=5):
    """客观波谷：价格前后各k日最低。"""
    out = []
    for i in range(k, len(c) - k):
        if lo[i] == min(lo[i - k:i + k + 1]):
            out.append(i)
    return out


def main():
    store = load_store()
    code = 'sh600188'
    sn = [s for s in (store.get(code, {}).get('snaps') or []) if s.get('close')]
    print('兖矿能源 %s：%d 根K线 %s ~ %s' % (
        code, len(sn), sn[0]['date'], sn[-1]['date']))
    c = [s['close'] for s in sn]
    lo = [s.get('low') or s['close'] for s in sn]
    ind = P6.compute_all(sn)

    troughs = find_price_troughs(c, lo, 5)
    print('客观波谷数（前后5日最低）:', len(troughs))

    # 在真波谷日算六维
    hit = {'obv_trough': 0, 'macd_shrink': 0, 'wr': 0, 'bb': 0, 'rsi': 0, 'bias': 0}
    score_sum = 0
    ok_cnt = 0
    valid = 0
    detail = []
    for t in troughs:
        if t < 45:
            continue
        r = P6.buy_point(sn, t, ind=ind)
        valid += 1
        score_sum += r['score']
        if r['ok']:
            ok_cnt += 1
        for k in hit:
            if r.get(k):
                hit[k] += 1
        detail.append((sn[t]['date'], round(c[t], 2), r['score'], r['parts']))

    print('\n=== 真波谷日的六维命中率（n=%d）===' % valid)
    for k, v in hit.items():
        print('  %-12s %5.1f%%' % (k, v * 100.0 / max(1, valid)))
    print('  平均得分 %.2f / 建仓线5分' % (score_sum * 1.0 / max(1, valid)))
    print('  判定为买点(ok)的比例: %.1f%%' % (ok_cnt * 100.0 / max(1, valid)))

    # 非波谷日对比（随机采样）
    n_trough = set(troughs)
    others = [i for i in range(45, len(c)) if i not in n_trough]
    import random
    random.seed(42)
    samp = random.sample(others, min(300, len(others)))
    hit2 = {'obv_trough': 0, 'macd_shrink': 0, 'wr': 0, 'bb': 0, 'rsi': 0, 'bias': 0}
    ok2 = 0
    for t in samp:
        r = P6.buy_point(sn, t, ind=ind)
        if r['ok']:
            ok2 += 1
        for k in hit2:
            if r.get(k):
                hit2[k] += 1
    print('\n=== 非波谷日对照（n=%d）===' % len(samp))
    for k, v in hit2.items():
        print('  %-12s %5.1f%%' % (k, v * 100.0 / max(1, len(samp))))
    print('  判定为买点比例: %.1f%%' % (ok2 * 100.0 / max(1, len(samp))))

    print('\n=== 最近20个真波谷的六维明细 ===')
    for d, px, sc, parts in detail[-20:]:
        print('  %s 收%7.2f 得分%d %s' % (d, px, sc, ','.join(parts)))


if __name__ == '__main__':
    main()
