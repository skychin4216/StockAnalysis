# -*- coding: utf-8 -*-
"""回测：短线要不要 pass>=5 / L1放量确认 / L2资金净流入 闸门（2026-11-27 用户任务4）。

用户质疑：「短线没有必要资金量吧？可以删除么？」
对照（入场=WBO主战场买点，持有5/10/25日收盘卖，成本0.2%）：
  G0 无闸（当前生产 WBO 模式）
  G1 pass>=5 硬闸（旧 pick_buy_list）
  G2 L1 放量确认（近5日均量 >= 近20日均量*1.1）
  G3 L2 资金/动量（OBV 上行）
  G4 pass>=5 + L1 + L2 全闸（旧六层闸门近似）
  G5 缩量低吸（近5日均量 <= 近20日均量*0.9）——反向验证
输出 data/_stats/short_gate_bt.json
"""
from __future__ import print_function
import json, os, sys, statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,HERE)
ROOT=os.path.dirname(HERE)
from kline import kline_store as K 
from wave.wave_main_battle import is_buy as wbo_buy
OUT=os.path.join(ROOT,'data','_stats','short_gate_bt.json')
COST=0.2
POL=('G0_none','G1_pass5','G2_vol_up','G3_obv_up','G4_all','G5_vol_dry')


def main():
    st=K.load_store()
    codes=[k for k in st if not k.startswith(('sh000','sz399','bj899'))][:250]
    print('回测 %d 只 × %d 闸门 × 3持有期...'%(len(codes),len(POL)))
    agg={(p,h):[] for p in POL for h in (5,10,25)}
    done=0
    for code in codes:
        sn=[s for s in (st.get(code,{}).get('snaps') or [])
            if s.get('close') and s.get('date','')>='2018-01-01']
        if len(sn)<120: continue
        done+=1
        c=[float(s['close']) for s in sn]
        h=[float(s.get('high') or c[k]) for k,s in enumerate(sn)]
        l=[float(s.get('low') or c[k]) for k,s in enumerate(sn)]
        v=[float(s.get('volume') or 0) for k,s in enumerate(sn)]
        obv=[0.0]*len(c)
        for k in range(1,len(c)):
            obv[k]=obv[k-1]+(v[k] if c[k]>c[k-1] else (-v[k] if c[k]<c[k-1] else 0))
        for t in range(60,len(c)-26,5):
            if not wbo_buy(sn,t): continue
            v5=sum(v[t-4:t+1])/5; v20=sum(v[t-19:t+1])/20
            vol_up=v20>0 and v5>=v20*1.1
            vol_dry=v20>0 and v5<=v20*0.9
            obv_up=obv[t]>obv[t-1]
            ok={'G0_none':True,'G1_pass5':False,   # WBO链 pass恒1 → 全否
                'G2_vol_up':vol_up,'G3_obv_up':obv_up,
                'G4_all':vol_up and obv_up,
                'G5_vol_dry':vol_dry}
            for p in POL:
                if not ok[p]: continue
                for hd in (5,10,25):
                    if t+hd>=len(c): continue
                    r=(c[t+hd]/c[t]-1)*100-COST
                    if abs(r)>100: continue
                    agg[(p,hd)].append(r)
        if done%50==0: print('  ...%d'%done,flush=True)
    res={}
    for (p,hd),a in agg.items():
        if not a: res['%s_h%d'%(p,hd)]={'n':0}; continue
        pos=[x for x in a if x>0]; neg=[x for x in a if x<0]
        res['%s_h%d'%(p,hd)]={'n':len(a),'avg':round(statistics.mean(a),2),
             'win':round(len(pos)*100.0/len(a),1),
             'pl':round(statistics.mean(pos)/abs(statistics.mean(neg)),2) if pos and neg else 0}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'meta':{'stocks':done,'since':'2018-01-01','cost':COST,
                       'entry':'WBO主战场','note':'G1_pass5 因WBO链pass恒1而全否'},
               'strategies':res},open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('\n%-18s %8s %9s %8s %7s'%('闸门','笔数','均值%','胜率%','盈亏比'))
    for k,s in res.items():
        if s.get('n',0)>=30:
            print('%-18s %8d %+8.2f%% %7.1f%% %7.2f'%(k,s['n'],s['avg'],s['win'],s['pl']))
        else: print('%-18s %8d  --  (信号被闸门全部否决)'%(k,s['n']))
    print('\n落盘',OUT)

if __name__=='__main__': main()
