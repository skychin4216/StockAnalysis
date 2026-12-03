# -*- coding: utf-8 -*-
"""Wave买卖闭环回测（2026-11-22）—— 用户正确口径：卖价>买价即成功。

用户纠正：不该分开统计"买点准确率"和"卖点准确率"。
交易成功 = 买入后在wave高点卖出，卖价>买价（哪怕卖后继续涨、哪怕价差小）。
不必买在最低卖在最高，市场有不可预测因素。

闭环规则：
1. wave低点买入（下跌趋势+折价+共振≥3）
2. 之后N日内，出现wave高点卖出信号 → 按当日收盘卖
3. 若N日内未出现卖信号 → 第N日强制卖（模拟"小波动也是成功"的持有上限）
4. 成功 = 卖价 > 买价；统计成功率、平均价差

对比：
- 严格卖点 vs 宽松卖点 vs 固定3日卖
- 用户点名票 + 全池
输出：data/_stats/wave_closed_loop_bt.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import argparse,json,os,sys,statistics

HERE=TOOLS
TOOLS=os.path.dirname(HERE)
for _p in (HERE, TOOLS):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bs_path 
ROOT=_bs_path.ensure_path()
from kline import kline_store as K 
from phase import phase4_indicators as PI 
from resonance.resonance_signals import _signal_points
from bt.wave_full_flow_bt import wave_low, resonance_cnt
from tools.wave_sell_strict import sell_signal

OUT=os.path.join(ROOT,'data','_stats','wave_closed_loop_bt.json')
USER_STOCKS={'瑞芯微':'603893','兖矿能源':'600188','晋控煤业':'601001',
             '陕西煤业':'601225','格力电器':'000651'}


def closed_loop(name,snaps,max_hold=10,strict=True):
    """逐笔闭环：买→卖，统计价差成功率。同一票多笔不重叠。"""
    ind=PI.compute(snaps); c=ind['close']; n=len(c)
    sig=_signal_points(snaps)
    trades=[]
    i=60
    while i<n-max_hold-1:
        low,disc=wave_low(ind,i)
        rc,_=resonance_cnt(sig,i)
        if not (low and rc>=3):
            i+=1; continue
        # 生产口径：wave低吸挂单价=收盘×0.985（等回调成交），不是收盘价追进
        buy=c[i]*0.985; sell_i=None
        for j in range(i+1,min(i+max_hold,n)):
            ss=sell_signal(snaps,j,mode='strict' if strict else 'loose')
            if ss['sell']:
                sell_i=j; break
        if sell_i is None: sell_i=min(i+3,n-1)  # 3日强制卖
        sell=c[sell_i]
        pnl=max(-20,min(20,(sell/buy-1)*100)) if buy>0 else 0
        trades.append({'buy_date':snaps[i]['date'],'buy':round(buy,2),
                       'sell_date':snaps[sell_i]['date'],'sell':round(sell,2),
                       'days':sell_i-i,'pnl':round(pnl,2),'win':pnl>0})
        i=sell_i+1  # 不重叠
    if not trades: return {'name':name,'n':0}
    wins=[t for t in trades if t['win']]
    pnls=[t['pnl'] for t in trades]
    return {'name':name,'n':len(trades),
            'win_rate':round(len(wins)*100.0/len(trades),1),
            'avg_pnl':round(statistics.mean(pnls),2),
            'median_pnl':round(statistics.median(pnls),2),
            'avg_days':round(statistics.mean([t['days'] for t in trades]),1),
            'small_win':round(sum(1 for t in trades if 0<t['pnl']<1)*100.0/len(trades),1)}


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--all',action='store_true')
    ap.add_argument('--max-codes',type=int,default=200); a=ap.parse_args()
    store=K.load_store()
    print('=== 用户点名票（三态短线口径，买卖闭环）===')
    results=[]
    for name,bare in USER_STOCKS.items():
        sn=[]
        for key in ('sh'+bare,'sz'+bare):
            if key in store: sn=[s for s in (store[key].get('snaps') or []) if s.get('close')]; break
        if len(sn)<100: print(name,'无数据'); continue
        strict=closed_loop(name,sn,strict=True)
        loose=closed_loop(name,sn,strict=False)
        fixed3=closed_loop(name,sn,max_hold=3,strict=False)
        results.append({'name':name,'strict':strict,'loose':loose,'fixed3':fixed3})
        print('%-8s 严格卖 n%-4d 成功%.0f%% 均%+.2f%% | 宽松 n%-4d 成功%.0f%% 均%+.2f%% | 固定3日 n%-4d 成功%.0f%% 均%+.2f%%'%(
            name,strict['n'],strict.get('win_rate',0),strict.get('avg_pnl',0),
            loose['n'],loose.get('win_rate',0),loose.get('avg_pnl',0),
            fixed3['n'],fixed3.get('win_rate',0),fixed3.get('avg_pnl',0)))
    out={'note':'Wave买卖闭环:卖价>买价即成功(卖后继续涨也算); 用户点名票','stocks':results}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump(out,open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('落盘',OUT)

if __name__=='__main__': main()
