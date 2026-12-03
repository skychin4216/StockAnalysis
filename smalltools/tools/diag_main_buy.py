# -*- coding: utf-8 -*-
"""诊断主战场买点票在 candidates() 的哪一步被过滤。"""
from __future__ import print_function
import sys, datetime, os
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from resonance import resonance_executor as R 
from wave import wave_main_battle as MB 
from resonance.resonance_signals import _signal_points


def main():
    store = R.load_store()
    c = R.cfg()
    ms = int(c['min_resonance'])
    pool = R._pool_codes(store)
    for code, source in pool:
        item = store.get(code) or {}
        if code.startswith(('sh000', 'sz399')): continue
        if bool(c['main_board_only']) and not R.is_main_board(code): continue
        snaps0 = [s for s in (item.get('snaps') or []) if s.get('close') and s.get('date','')>='2022-01-01']
        snaps = R.sanitize_snaps(snaps0)
        if len(snaps) < 90: continue
        try:
            d = (datetime.date.today() - datetime.datetime.strptime(snaps[-1]['date'],'%Y-%m-%d').date()).days
            if d > R.FRESH_MAX_DAYS: continue
        except Exception: continue
        if not MB.is_buy(snaps): continue
        print('\n=== %s %s 主战场买 ===' % (code, item.get('name','')))
        sig = _signal_points(snaps[-80:])
        buy, sell = {}, {}
        for name,(bs,ss) in sig.items():
            for i in bs: buy[i]=buy.get(i,0)+1
            for i in ss: sell[i]=sell.get(i,0)+1
        last=len(snaps[-80:])-1
        print('共振买',buy.get(last,0),'卖',sell.get(last,0),'min',ms)
        win=snaps[-80:]
        order=R.dynamic_order(win,idx=last,live_price=0.0,strength=buy.get(last,0),code=code)
        print('dynamic_order',order.get('action'),order.get('trend'),order.get('price'))
        avg,wr,n,valid=R.eval_effectiveness(win,min_strong=ms,max_hold=10,code=code)
        print('eff_valid',valid,'n',n,'avg',round(avg,2) if avg else avg,'wr',wr)
        price=round(order['price'],3)
        print('price',price,'max_price',c['max_price'])
        rng=R.predict_resonance_range(win,idx=last,buy_strength=buy.get(last,0))
        ladder=R.build_ladder(price,rng)
        print('ladder',len(ladder) if ladder else 0)


if __name__=='__main__':
    main()
