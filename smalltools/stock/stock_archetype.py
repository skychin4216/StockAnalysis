# -*- coding: utf-8 -*-
"""股票原型分类 + 主力操盘足迹挖掘（2026-11-21 大任务阶段1/2）。

用户口径：不是只调阈值，要根据历史经验判断主力怎么操作某一类股票，
因为主力操盘手法有足迹可循。按以下维度分类，每类找不同的指标体系：

分类维度：
1. 代码段：688/300/301(科技成长) / 60/00(主板) / 8/4(北交)
2. 股息率：高股息(>=3%) / 中 / 低(<1%)  ← 数据来自 _dividend_cache.json
3. 波动形态：高波动急拉 / 织布机(窄幅横盘) / 慢牛趋势 / 暴跌反弹
4. 行业：科技/金融/消费/周期 ← 数据来自 _industry_leader_map / candidate_universe

主力足迹（从历史K线统计每类特有模式）：
- 吸筹：缩量下跌后放量不涨（OBV背离）
- 拉升：连续大阳+量能放大（wave特征）
- 出货：高位放量滞涨+长上影
- 洗盘：急跌后快速收回（V型）

输出：data/params/archetypes.json（分类标签）+ 各类足迹统计
"""
from __future__ import print_function
import argparse, json, os, sys, statistics, math, time
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE=os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0,HERE)
ROOT=os.path.dirname(HERE)
sys.path.insert(0,ROOT)
from kline import kline_store as K 
from signals import style_profile as SP 

OUT=os.path.join(ROOT,'data','params','archetypes.json')


def code_segment(code):
    """代码段分类。"""
    c=str(code)
    bare=c[2:] if c[:2].isalpha() else c
    if bare.startswith('688'): return 'STAR688'
    if bare.startswith(('300','301')): return 'GEM300'
    if bare.startswith(('8','4')): return 'BSE'
    if bare.startswith('6'): return 'MAIN_SH'
    if bare.startswith(('0','3')): return 'MAIN_SZ'
    return 'OTHER'


def dividend_yield(code, price, div_cache=None):
    """从历史DPS估算年化股息率%。"""
    if div_cache is None: return None
    bare=code[2:] if code[:2].isalpha() else code
    recs=(div_cache.get('data') or {}).get(bare) or []
    if not recs or not price: return None
    # 近12个月DPS之和
    cutoff=time.time()-365*86400
    total=0.0
    for r in recs:
        try:
            ts=time.mktime(time.strptime(r['date'],'%Y-%m-%d'))
            if ts>=cutoff: total+=float(r.get('dps') or 0)
        except Exception:
            pass
    if total<=0: return None
    return total/price*100


def weave_score(snaps, n=60):
    """织布机程度：近n日振幅小 + 收盘价集中 + 均线走平。"""
    if len(snaps)<n: return 0.0
    w=snaps[-n:]
    c=[s['close'] for s in w]
    hi=max(s['high'] for s in w); lo=min(s['low'] for s in w)
    amp=(hi-lo)/c[-1]*100 if c[-1]>0 else 0
    ma5=sum(c[-5:])/5; ma20=sum(c[-20:])/20; ma60=sum(c)/n
    flat=1-min(1.0,(max(ma5,ma20,ma60)-min(ma5,ma20,ma60))/c[-1]*100/3)
    return round(max(0,min(1,(1-amp/25)*0.5+flat*0.5)),3)


def trend_type(snaps):
    """趋势型：上升/下降/震荡（用MA20/60 + 60日收益）。"""
    if len(snaps)<70: return 'UNKNOWN'
    c=[s['close'] for s in snaps]
    ma20=sum(c[-20:])/20; ma60=sum(c[-60:])/60
    ret60=(c[-1]/c[-61]-1)*100 if len(c)>60 and c[-61]>0 else 0
    if ma20>ma60 and ret60>8: return 'UPTREND'
    if ma20<ma60 and ret60<-8: return 'DOWNTREND'
    return 'OSCILLATION'


def footprint(snaps):
    """主力足迹统计（该类股票特有的模式频率）。"""
    if len(snaps)<80: return {}
    c=[s['close'] for s in snaps]
    v=[s.get('volume') or 0 for s in snaps]
    h=[s.get('high') or s['close'] for s in snaps]
    l=[s.get('low') or s['close'] for s in snaps]
    n=len(c)
    absorb=0; pump=0; distribute=0; wash=0
    for i in range(30,n-5):
        chg=(c[i]/c[i-1]-1)*100
        volr=v[i]/(sum(v[i-5:i])/5) if sum(v[i-5:i])>0 else 1
        # 吸筹：缩量下跌后放量不涨
        if chg<-1 and volr<0.8 and i>2 and c[i-2]>c[i-1]:
            if v[i+1]>v[i]*1.3 and abs(c[i+1]/c[i]-1)*100<1.5: absorb+=1
        # 拉升：连续2根大阳+放量
        if chg>3 and volr>1.3 and i>0 and (c[i-1]/c[i-2]-1)*100>1: pump+=1
        # 出货：高位长上影+放量滞涨
        upper=(h[i]-max(c[i],min(c[i],h[i])))/(h[i]-l[i]) if h[i]>l[i] else 0
        if volr>1.5 and upper>0.4 and 0<=chg<2: distribute+=1
        # 洗盘：急跌后2日内收回
        if chg<-3 and i+2<n and c[i+2]>=c[i-1]*0.98: wash+=1
    per=100.0/max(1,n-35)
    return {'absorb':round(absorb*per,1),'pump':round(pump*per,1),
            'distribute':round(distribute*per,1),'wash':round(wash*per,1)}


def classify(code, snaps, div_cache):
    """综合分类标签。"""
    c=[s['close'] for s in snaps if s.get('close')]
    if not c: return None
    seg=code_segment(code)
    dy=dividend_yield(code,c[-1],div_cache)
    div_class='HIGH_DIV' if dy and dy>=3 else ('MID_DIV' if dy and dy>=1 else 'LOW_DIV')
    weave=weave_score(snaps)
    trend=trend_type(snaps)
    f=SP.features(snaps)
    vol=f.get('vol_ann',0)
    atr=f.get('atr_pct',0)
    # 用ATR%为主判据（年化波动在A股普遍40~55%，区分度差；ATR能区分银行2% vs 科技7%）
    if atr<2.5 or weave>=0.3: shape='WEAVE'       # 织布机/窄幅
    elif atr<3.5: shape='LOW_VOL'
    elif atr>=5.0: shape='HIGH_VOL'
    else: shape='MID_VOL'
    # 原型组合：代码段+股息+形态+趋势
    archetype='%s_%s_%s_%s'%(seg,div_class,shape,trend)
    return {'code':code,'segment':seg,'div_yield':round(dy,2) if dy else None,
            'div_class':div_class,'weave':weave,'trend':trend,'shape':shape,
            'vol_ann':vol,'features':f,'archetype':archetype,
            'footprint':footprint(snaps)}


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--max-codes',type=int,default=400)
    a=ap.parse_args()
    store=K.load_store()
    # 合并专题样本库（高股息主板票，补kline_store偏差）
    try:
        extra=json.load(open(os.path.join(ROOT,'data','params','archetype_klines.json'),encoding='utf-8'))
        store.update({k:{'snaps':v} for k,v in extra.items()})
    except Exception:
        pass
    try: div=json.load(open(os.path.join(ROOT,'data','_dividend_cache.json'),encoding='utf-8'))
    except Exception: div={}
    codes=list(store.keys())[:a.max_codes]
    out=[]; by_shape={}; by_seg={}; by_div={}
    for ci,code in enumerate(codes):
        sn=[s for s in (store[code].get('snaps') or []) if s.get('close')]
        if len(sn)<80: continue
        r=classify(code,sn,div)
        if r:
            out.append(r)
            by_shape.setdefault(r['shape'],[]).append(r)
            by_seg.setdefault(r['segment'],[]).append(r)
            by_div.setdefault(r['div_class'],[]).append(r)
        if (ci+1)%100==0: print(' ',ci+1,'/',len(codes))
    print('\n=== 分类统计 ===')
    for k,v in by_shape.items(): print(' 形态',k,len(v))
    for k,v in by_seg.items(): print(' 代码段',k,len(v))
    for k,v in by_div.items(): print(' 股息',k,len(v))
    print('\n=== 主力足迹（各形态平均 %）===')
    for k,v in by_shape.items():
        if not v: continue
        fp={x:statistics.mean([r['footprint'].get(x,0) for r in v if r.get('footprint')]) for x in ('absorb','pump','distribute','wash')}
        print('  %s: 吸筹%.1f 拉升%.1f 出货%.1f 洗盘%.1f'%(k,fp['absorb'],fp['pump'],fp['distribute'],fp['wash']))
    doc={'created':time.strftime('%Y-%m-%d %H:%M:%S'),'n':len(out),
         'stocks':out,'by_shape':{k:len(v) for k,v in by_shape.items()},
         'by_segment':{k:len(v) for k,v in by_seg.items()},
         'by_dividend':{k:len(v) for k,v in by_div.items()}}
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump(doc,open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('落盘',OUT,'n=',len(out))

if __name__=='__main__': main()
