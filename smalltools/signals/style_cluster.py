# -*- coding: utf-8 -*-
"""股池走势分类 + 参数模板批量生成 + 回测（2026-11-21）。

流程：
1. 从 candidate_universe（midcap805 + leaders + watch）取票，算走势特征
2. 简化 K-means 聚类成 K 类（K=4：高波动急跌/低波动蓝筹/趋势慢牛/震荡）
3. 每类拟合一套参数（用该类中代表票），保存独立模板文件
4. 回测验证：分类参数 vs 默认参数在各类样本上的信号收益

输出：data/params/clusters.json（分类结果）+ data/params/profiles/cluster_*.json
      data/_stats/style_cluster_bt.json（回测）
"""
from __future__ import print_function
import argparse, json, os, sys, math, statistics, time
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE=os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0,HERE)
ROOT=os.path.dirname(HERE)
sys.path.insert(0,ROOT)
from signals import style_profile as SP 
from kline.kline_store import load_store

OUT_CLUSTER=os.path.join(ROOT,'data','params','clusters.json')
OUT_BT=os.path.join(ROOT,'data','_stats','style_cluster_bt.json')

# 聚类中心初值（按特征经验设定4类）
INIT_CENTERS=[
    {'vol_ann':55,'atr_pct':6.5,'amp20_med':20,'bbw_pct':90,'ma20_slope':0,'limitup_freq':5},  # 高波动
    {'vol_ann':22,'atr_pct':2.0,'amp20_med':10,'bbw_pct':50,'ma20_slope':0,'limitup_freq':0},  # 低波动
    {'vol_ann':35,'atr_pct':4.0,'amp20_med':15,'bbw_pct':60,'ma20_slope':8,'limitup_freq':1},  # 上升趋势
    {'vol_ann':35,'atr_pct':4.0,'amp20_med':15,'bbw_pct':60,'ma20_slope':-8,'limitup_freq':1}, # 下降趋势
]
CLUSTER_NAMES=['高波动急拉急跌型','低波动稳健型','上升趋势型','下降趋势型']


def feat_vec(f):
    keys=['vol_ann','atr_pct','amp20_med','bbw_pct','ma20_slope','limitup_freq']
    return [f.get(k,0) for k in keys]


def kmeans(feats, k=4, iters=20):
    centers=[feat_vec(c) for c in INIT_CENTERS[:k]]
    assign=[0]*len(feats)
    for _ in range(iters):
        new_assign=[]
        for f in feats:
            v=feat_vec(f)
            ds=[math.sqrt(sum((v[i]-c[i])**2 for i in range(len(v)))) for c in centers]
            new_assign.append(ds.index(min(ds)))
        if new_assign==assign: break
        assign=new_assign
        for ci in range(k):
            pts=[feat_vec(feats[j]) for j in range(len(feats)) if assign[j]==ci]
            if pts:
                centers[ci]=[sum(p[i] for p in pts)/len(pts) for i in range(len(pts[0]))]
    return assign, centers


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--max-codes',type=int,default=200)
    ap.add_argument('--k',type=int,default=4)
    a=ap.parse_args()
    store=load_store()
    # 股池取票
    uni=json.load(open(os.path.join(ROOT,'data','candidate_universe.json'),encoding='utf-8'))
    codes=set()
    for w in (uni.get('watch') or []): codes.add(w)
    for g in (uni.get('leaders') or []):
        for c in (g.get('codes') or []): codes.add(c)
    for c in (uni.get('midcap') or [])[:a.max_codes]: codes.add(c)
    # 归一到 store key
    avail=[]
    for c in codes:
        bare=c[2:] if c[:2].isalpha() else c
        for key in (c,bare,'sh'+bare,'sz'+bare):
            if key in store and len(store[key].get('snaps') or [])>=120:
                avail.append((c,key)); break
    print('可用票',len(avail),'/',len(codes))
    feats=[]; used=[]
    for ci,(code,key) in enumerate(avail):
        sn=[s for s in (store[key].get('snaps') or []) if s.get('close')]
        f=SP.features(sn)
        if f: feats.append(f); used.append((code,sn))
        if (ci+1)%100==0: print(' 特征',ci+1,'/',len(avail))
    if len(feats)<20: print('样本不足'); return
    assign,centers=kmeans(feats,a.k)
    print('\n=== 分类结果 ===')
    clusters={}
    for ci in range(a.k):
        members=[used[j][0] for j in range(len(used)) if assign[j]==ci]
        fs=[feats[j] for j in range(len(feats)) if assign[j]==ci]
        name=CLUSTER_NAMES[ci] if ci<len(CLUSTER_NAMES) else '类型%d'%ci
        print('类%d %s: %d只 均波动%.1f%% ATR%.1f%%'%(ci,name,len(members),
              statistics.mean([f['vol_ann'] for f in fs]) if fs else 0,
              statistics.mean([f['atr_pct'] for f in fs]) if fs else 0))
        clusters[str(ci)]={'name':name,'n':len(members),'center':centers[ci],'members':members[:50]}
    json.dump({'k':a.k,'clusters':clusters,'created':time.strftime('%Y-%m-%d %H:%M:%S')},
              open(OUT_CLUSTER,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('落盘',OUT_CLUSTER)
    # ② 每类拟合一套参数（用类中特征最接近中心的那只作代表）
    print('\n=== 每类拟合参数 ===')
    doc=SP.load()
    bt={'clusters':{},'compare':{}}
    for ci in range(a.k):
        members=[used[j] for j in range(len(used)) if assign[j]==ci]
        if not members: continue
        # 用该类全部成员票合集拟合（避免单票过拟合）
        member_snaps=[sn for code,sn in members if len(sn)>=100]
        rep=members[0][0]
        prof=SP.fit(member_snaps,source=rep,name='%s(类%d)'%(CLUSTER_NAMES[ci] if ci<len(CLUSTER_NAMES) else '类%d'%ci,ci),verbose=False)
        if not prof: continue
        pid='cluster_%d'%ci
        prof['cluster']={'id':ci,'name':clusters[str(ci)]['name'],'n':clusters[str(ci)]['n'],'representative':rep[0]}
        SP.register(prof,pid)
        doc=SP.load()
        score=prof['backtest']['fit_score']
        bt['clusters'][pid]={'name':prof['name'],'rep':rep[0],'score':score,'n_stocks':clusters[str(ci)]['n']}
        print('  类%d %s 代表%s 得分%.3f -> %s'%(ci,CLUSTER_NAMES[ci],rep[0],score,pid))
    # ③ 回测对比：分类参数 vs 默认参数（在各类全部样本上）
    print('\n=== 回测对比（分类参数 vs 默认）===')
    from swing.swing_indicators import compute
    from swing.swing_signal import state_at
    for ci in range(a.k):
        members=[used[j] for j in range(len(used)) if assign[j]==ci]
        if not members: continue
        pid='cluster_%d'%ci
        prof=doc['profiles'].get(pid)
        params=prof.get('params') if prof else {}
        cls_ret=[]; def_ret=[]
        for code,sn in members:
            ind=compute(sn); c=ind['close']
            for i in range(40,len(sn)-6):
                r5=(c[min(i+5,len(c)-1)]/c[i]-1)*100
                s1=state_at(ind,i,params); s0=state_at(ind,i,{})
                if s1['action'] in ('HALF','CLEAR'): cls_ret.append(-r5)
                elif s1['action'] in ('BUILD','PROBE'): cls_ret.append(r5)
                if s0['action'] in ('HALF','CLEAR'): def_ret.append(-r5)
                elif s0['action'] in ('BUILD','PROBE'): def_ret.append(r5)
        def tm(a):
            if not a: return 0
            s=sorted(a); k=max(1,len(s)//10)
            return sum(s[k:len(s)-k])/len(s[k:len(s)-k]) if len(s)>2*k else sum(s)/len(s)
        bt['compare'][pid]={'n_signals_cls':len(cls_ret),'n_signals_def':len(def_ret),
            'cls_avg':round(tm(cls_ret),3),'def_avg':round(tm(def_ret),3)}
        print('  %s: 分类%.3f(n=%d) vs 默认%.3f(n=%d)'%(pid,tm(cls_ret),len(cls_ret),tm(def_ret),len(def_ret)))
    os.makedirs(os.path.dirname(OUT_BT),exist_ok=True)
    json.dump(bt,open(OUT_BT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('落盘',OUT_BT)

if __name__=='__main__': main()
