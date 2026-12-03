# -*- coding: utf-8 -*-
"""Wave多维度过滤器实验（2026-11-22）—— 用户要求：不止ATR/折价/共振，要用趋势/量能/板块位置。

维度：
A 大趋势：MA20>MA60(多头) / 大盘方向 / 个股相对大盘强弱
B 量能：量比、OBV相对MAOBV、ADL(涨跌家数比代理)
C 摆动共振：MACD零轴位置、KDJ/SKDJ金叉、BIAS乖离、BB位置
D **板块内相对位置**（用户重点）：该票在其板块内当日涨幅排名 前5/前10
E 背离：MACD顶/底背离、量价背离

方法：用ATR出场（3×ATR卖半+2×ATR追踪+2×ATR止损）做基线，
     逐维度加过滤，看胜率/盈亏比/信号数变化。
输出：data/_stats/wave_filter_multidim.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import argparse,json,os,sys,statistics,collections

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
from sector.sector_extra_map import EXTRA_SECTORS
from wave.wave_sector_atr_fit import build, exit_atr

OUT=os.path.join(ROOT,'data','_stats','wave_filter_multidim.json')
COST=0.3


def _obv_above(ind,i):
    """OBV相对其20日均线（phase4无maobv，临时算）。"""
    try:
        ob=ind.get('obv') or []
        if i<20 or len(ob)<=i: return False
        seg=ob[i-19:i+1]
        ma=sum(seg)/len(seg)
        return ob[i]>ma
    except Exception:
        return False


def collect_trades(store):
    """收集所有板块的trades，带多维度特征。"""
    all_tr=[]
    for board,codes in EXTRA_SECTORS.items():
        arrs={}
        for code in codes:
            sn=[s for s in (store.get(code,{}).get('snaps') or []) if s.get('close')]
            A=build(sn) if len(sn)>=250 else None
            if A: arrs[code]=(A,sn)
        if len(arrs)<2: continue
        # 每只票的trades
        per_code={}
        for code,(A,sn) in arrs.items():
            ind=PI.compute(sn); tr=[]
            # 自算OBV（phase4不含）
            _c=[x['close'] for x in sn]; _v=[x.get('volume') or 0 for x in sn]
            _obv=[0.0]*len(_c)
            for _k in range(1,len(_c)):
                _obv[_k]=_obv[_k-1]+(_v[_k] if _c[_k]>_c[_k-1] else (-_v[_k] if _c[_k]<_c[_k-1] else 0))
            ind['obv']=_obv
            c=A['c']; n=A['n']; op=A['open']
            i=60
            while i<n-25-1:
                if not A['islow'][i] or A['res'][i]<2 or A['disc'][i]<3.0: i+=1; continue
                if not (op[i+1]<c[i]): i+=1; continue
                entry=i+1; buy=min(op[i+1],c[i+1])
                pnl,d=exit_atr(A,entry,buy,3,2,2,25)
                # 特征（入场日i）
                ma20=PI.sma(c,20)[i]; ma60=PI.sma(c,60)[i]
                feat={
                    'trend_up': bool(ma20 and ma60 and ma20>ma60),
                    'above_ma20': bool(ma20 and c[i]>ma20),
                    'macd_above0': bool(ind['dif'][i]>0 and ind['dea'][i]>0),
                    'kdj_gold': bool(ind['K'][i] and ind['D'][i] and ind['K'][i]>ind['D'][i]),
                    'skdj_gold': bool(ind['SK'][i] and ind['SD'][i] and ind['SK'][i]>ind['SD'][i]),
                    'obv_above': _obv_above(ind,i),
                    'bb_pos': round(ind['percent_b'][i] or 50,1),
                    'bias6': round(ind['bias6'][i] or 0,1),
                    'vol_ratio': round(ind['vol_ratio'][i] or 1,2),
                    'day_chg': round((c[i]/c[i-1]-1)*100,2),
                }
                tr.append({'pnl':pnl-COST,'feat':feat,'board':board,'date':sn[i]['date']})
                i=entry+d+1
            per_code[code]=tr
        # 板块内排名：用该板块"全部成分股"当天涨幅排序（不只信号票）
        board_day_chg={}   # date -> {code: chg}
        for code,(A,sn) in arrs.items():
            for k in range(1,len(sn)):
                cc=A['c']
                if k>=len(cc): break
                board_day_chg.setdefault(sn[k]['date'],{})[code]=(cc[k]/cc[k-1]-1)*100
        for code,tr in per_code.items():
            for t in tr:
                dmap=board_day_chg.get(t['date']) or {}
                my=t['feat']['day_chg']
                rank=sum(1 for v in dmap.values() if v>my)+1
                t['rank_in_board']=rank
                t['board_size']=len(dmap) or len(arrs)
        for tr in per_code.values(): all_tr+=tr
    return all_tr


def stat(tr):
    if len(tr)<20: return None
    p=[t['pnl'] for t in tr]
    w=[x for x in p if x>0]; l=[abs(x) for x in p if x<0]
    return {'n':len(p),'win':round(len(w)*100.0/len(p),1),'avg':round(statistics.mean(p),2),
            'pl':round(statistics.mean(w)/statistics.mean(l),2) if w and l else 0}


def main():
    ap=argparse.ArgumentParser(); a=ap.parse_args()
    store=K.load_store()
    print('收集交易+多维特征...')
    all_tr=collect_trades(store)
    base=stat(all_tr)
    print('\n=== 基线(ATR出场,无过滤) ===')
    print('  n=%d 胜%.1f%% 期望%+.2f%% 盈亏比%.2f'%(base['n'],base['win'],base['avg'],base['pl']))
    filters={
        'A1 趋势向上(MA20>MA60)': lambda t: t['feat']['trend_up'],
        'A2 站上MA20': lambda t: t['feat']['above_ma20'],
        'B1 MACD零轴上': lambda t: t['feat']['macd_above0'],
        'B2 OBV在MA之上': lambda t: t['feat']['obv_above'],
        'C1 KDJ金叉': lambda t: t['feat']['kdj_gold'],
        'C2 SKDJ金叉': lambda t: t['feat']['skdj_gold'],
        'C3 BB低位(<40)': lambda t: t['feat']['bb_pos']<40,
        'C4 BIAS负(<0)': lambda t: t['feat']['bias6']<0,
        'D1 板块内前5': lambda t: t['rank_in_board']<=5,
        'D2 板块内前10': lambda t: t['rank_in_board']<=10,
        'D3 板块内后50%(弱势)': lambda t: t['rank_in_board']>t['board_size']/2,
        'E1 趋势向上+MACD零轴上': lambda t: t['feat']['trend_up'] and t['feat']['macd_above0'],
        'E2 趋势向上+KDJ金叉': lambda t: t['feat']['trend_up'] and t['feat']['kdj_gold'],
        'E3 趋势向上+板块前10': lambda t: t['feat']['trend_up'] and t['rank_in_board']<=10,
        'E4 趋势向上+OBV上方+前10': lambda t: t['feat']['trend_up'] and t['feat']['obv_above'] and t['rank_in_board']<=10,
    }
    print('\n=== 各过滤器效果 ===')
    rows=[]
    for name,fn in filters.items():
        sub=[t for t in all_tr if fn(t)]
        s=stat(sub)
        if not s: 
            print('  %-24s 样本不足(%d)'%(name,len(sub))); continue
        rows.append({'filter':name,**s})
        d_win=s['win']-base['win']; d_pl=s['pl']-base['pl']; keep=s['n']*100.0/base['n']
        print('  %-24s n%-5d(留%4.0f%%) 胜%.1f%%(%+5.1f) 盈亏比%.2f(%+5.2f) 期望%+.2f%%'%(
            name,s['n'],keep,s['win'],d_win,s['pl'],d_pl,s['avg']))
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'base':base,'filters':rows},open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('\n落盘',OUT)

if __name__=='__main__': main()
