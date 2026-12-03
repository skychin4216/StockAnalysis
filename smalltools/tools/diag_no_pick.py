# -*- coding: utf-8 -*-
"""诊断为什么最近选不到股票：逐层统计过滤点。"""
from __future__ import print_function
import sys, datetime, collections, os
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from resonance import resonance_executor as R 
from resonance.resonance_signals import _signal_points, is_tradeable
from wave import wave_main_battle as MB 


def main():
    store = R.load_store()
    c = R.cfg()
    ms = int(c['min_resonance'])
    pool = R._pool_codes(store)
    cnt = collections.Counter()
    samples = []
    today = datetime.date.today()
    for code, source in pool:
        item = store.get(code) or {}
        cnt['pool'] += 1
        if code.startswith(('sh000', 'sz399')):
            cnt['skip_index'] += 1; continue
        if bool(c['main_board_only']) and not R.is_main_board(code):
            cnt['skip_nonmain'] += 1; continue
        snaps0 = [s for s in (item.get('snaps') or [])
                  if s.get('close') and s.get('date', '') >= '2022-01-01']
        if not is_tradeable(code, item=item, snaps=snaps0):
            cnt['skip_st'] += 1; continue
        snaps = R.sanitize_snaps(snaps0)
        if len(snaps) < 90:
            cnt['skip_short'] += 1; continue
        try:
            d = (today - datetime.datetime.strptime(snaps[-1]['date'], '%Y-%m-%d').date()).days
            if d > R.FRESH_MAX_DAYS:
                cnt['skip_stale'] += 1; continue
        except Exception:
            cnt['skip_dateerr'] += 1; continue
        cnt['fresh'] += 1
        sig = _signal_points(snaps[-80:])
        buy, sell = {}, {}
        for name, (bs, ss) in sig.items():
            for i in bs: buy[i] = buy.get(i, 0) + 1
            for i in ss: sell[i] = sell.get(i, 0) + 1
        last = len(snaps[-80:]) - 1
        b = buy.get(last, 0)
        s = sell.get(last, 0)
        mb = False
        try:
            mb = MB.is_buy(snaps)
        except Exception as e:
            cnt['main_exc'] += 1
            if len(samples) < 3:
                samples.append(('main_exc', code, str(e)[:80]))
        if b >= 1: cnt['buy_ge1'] += 1
        if b >= 2: cnt['buy_ge2'] += 1
        if b >= ms: cnt['buy_ge_min'] += 1
        if mb: cnt['main_buy'] += 1
        if b >= ms or mb: cnt['pass_gate'] += 1
        if s >= ms: cnt['sell_block'] += 1
        if len(samples) < 8 and (b >= 2 or mb):
            samples.append(('pass', code, 'buy%d sell%d main%s date%s' % (
                b, s, mb, snaps[-1]['date'])))
    print('配置 min_resonance=%d main_board_only=%s FRESH_MAX_DAYS=%d' % (
        ms, c['main_board_only'], R.FRESH_MAX_DAYS))
    print('\n过滤统计:')
    for k, v in cnt.items():
        print('  %-16s %d' % (k, v))
    print('\n样本:')
    for x in samples:
        print(' ', x)
    print('\n最近末根日期分布:')
    dd = collections.Counter()
    for code, src in pool:
        sn = [s for s in ((store.get(code) or {}).get('snaps') or []) if s.get('close')]
        if sn: dd[sn[-1].get('date', '')] += 1
    for d, n in dd.most_common(8):
        print('  %s : %d' % (d, n))


if __name__ == '__main__':
    main()
