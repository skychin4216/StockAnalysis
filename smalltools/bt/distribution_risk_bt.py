# -*- coding: utf-8 -*-
"""拉高出货识别判据统计（2026-11-20）：急拉后哪些特征能区分"出货"vs"主升"。

用户观察：超声电子历史急拉有拉高出货(后10日-20%)也有主升(+58%)，想做个 node 识别并剔除出货。
本脚本：全池扫描"急拉日"(单日>=7% 或 3日>=15%)，计算当日特征，看哪些特征能区分后续10日涨跌。
特征：放量滞涨(量比高但涨幅收窄)、长上影、收盘位置、连续上影、RSI超买、前期涨幅。
输出：data/_stats/distribution_risk_bt.json
"""
from __future__ import print_function
import argparse,json,os,sys,statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE=os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path: sys.path.insert(0,HERE)
ROOT=os.path.dirname(HERE)
if ROOT not in sys.path: sys.path.insert(0,ROOT)
from kline import kline_store as K 

OUT=os.path.join(ROOT,'data','_stats','distribution_risk_bt.json')
START='2022-01-01'; MIN_BARS=70

def rsi(cs,n=6):
    if len(cs)<n+1: return 50
    g=sum(max(cs[i]-cs[i-1],0) for i in range(len(cs)-n,len(cs)))/n
    l=sum(max(cs[i-1]-cs[i],0) for i in range(len(cs)-n,len(cs)))/n
    return 100*g/(g+l) if g+l>0 else 50

def feats(snaps,i):
    s=snaps[i]; prev=snaps[i-1]
    c=[x['close'] for x in snaps[:i+1]]
    v=[x['volume'] for x in snaps[:i+1]]
    hi=s['high']; lo=s['low']; op=s['open']; cl=s['close']
    rng=hi-lo if hi>lo else 1
    upper=(hi-max(op,cl))/rng          # 上影占比
    pos=(cl-lo)/rng                     # 收盘位置
    chg=(cl/prev['close']-1)*100
    volr=v[-1]/(sum(v[-6:-1])/5) if sum(v[-6:-1])>0 else 1
    chg5=(cl/c[-6]-1)*100 if len(c)>=6 else 0
    chg20=(cl/c[-21]-1)*100 if len(c)>=21 else 0
    # 近3日上影频现
    ups=0
    for j in range(i-2,i+1):
        x=snaps[j]; r=x['high']-x['low']
        if r>0 and (x['high']-max(x['open'],x['close']))/r>0.3: ups+=1
    return {'chg':chg,'upper':upper,'pos':pos,'volr':volr,'chg5':chg5,'chg20':chg20,
            'up_shadow_cnt':ups,'rsi':rsi(c)}

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--max-codes',type=int,default=400)
    a=ap.parse_args()
    store=K.load_store()
    codes=[c for c in store if len(store[c].get('snaps') or [])>=MIN_BARS+15][:a.max_codes]
    print('全池',len(codes),'只...')
    rows=[]
    for code in codes:
        full=[s for s in (store[code].get('snaps') or []) if s.get('close')]
        n=len(full); i=MIN_BARS
        while i<n-11:
            d=full[i]['date']
            if d<START: i+=1; continue
            c=[s['close'] for s in full[:i+1]]
            d1=(c[-1]/c[-2]-1)*100; d3=(c[-1]/c[-4]-1)*100
            if d1>=7 or d3>=15:
                f=feats(full,i)
                r10=(full[min(i+10,n-1)]['close']/c[-1]-1)*100
                rows.append(dict(f,ret10=r10,code=code,date=d))
                i=max(i+11,i+2); continue   # 同一波只取首个急拉日
            i+=1
    if not rows: print('无样本'); return
    print('急拉事件数',len(rows))
    # 分组统计：按特征阈值分"疑似出货"vs"疑似主升"
    def grp(name,cond):
        sub=[r for r in rows if cond(r)]
        if not sub: return
        rets=[r['ret10'] for r in sub]
        print('%-22s n=%-5d 后10日均=%+7.2f%% 中位=%+7.2f%% 下跌占比=%.0f%%'%(
            name,len(sub),statistics.mean(rets),statistics.median(rets),
            sum(1 for x in rets if x<0)*100.0/len(rets)))
        return {'n':len(sub),'avg':round(statistics.mean(rets),2),
                'median':round(statistics.median(rets),2),
                'down_pct':round(sum(1 for x in rets if x<0)*100.0/len(rets),1)}
    base=grp('全部急拉',lambda r:True)
    out={'base':base,'groups':{}}
    for name,cond in [
        ('放量滞涨(量比>2且收盘位<0.5)',lambda r:r['volr']>2 and r['pos']<0.5),
        ('长上影(上影>0.4)',lambda r:r['upper']>0.4),
        ('连续上影>=2',lambda r:r['up_shadow_cnt']>=2),
        ('高位(20日涨>20%)',lambda r:r['chg20']>20),
        ('RSI超买>70',lambda r:r['rsi']>70),
        ('疑似出货(上影>0.3且量比>1.5且收盘位<0.6)',
         lambda r:r['upper']>0.3 and r['volr']>1.5 and r['pos']<0.6),
        ('强势续涨(收盘位>0.85且量比>1.2)',lambda r:r['pos']>0.85 and r['volr']>1.2),
    ]:
        g=grp(name,cond)
        if g: out['groups'][name]=g
    out['note']='急拉日后10日收益分组; 特征区分出货vs主升; 2022起'
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    with open(OUT,'w',encoding='utf-8') as f: json.dump(out,f,ensure_ascii=False,indent=2)
    print('落盘',OUT)

if __name__=='__main__': main()
