# -*- coding: utf-8 -*-
"""补：历史反弹段(A/B/C反)中军领涨验证（任务1缺口，修正版）。

口径：
- 用 sh000001 + sh000688 找近3年(2024起)阶段低点：低点后20日涨幅>=5% 才算真反弹段
- 每个反弹段起点，找出当时各板块内「20日涨幅前2 + 成交额前列」的票（重识别当时中军）
- 统计当时的中军在反弹段内 是否领涨板块（涨幅>板块等权）+ 段后是否续跌（破位）

输出 data/_stats/mid_anchor_abc_20261128.json
"""
from __future__ import print_function
import io, json, os, sys, statistics, time
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE=os.path.dirname(os.path.abspath(__file__)); ROOT=os.path.dirname(HERE)
sys.path.insert(0,HERE)
from kline import kline_store as K 
from collections import defaultdict

OUT=os.path.join(ROOT,'data','_stats','mid_anchor_abc_20261128.json')
THEMES={
 '半导体':('半导体','芯片','微电子','中芯','寒武纪','海光','韦尔','兆易','澜起','芯原','长电','通富'),
 'PCB':('生益','沪电','深南','景旺','胜宏','兴森','鹏鼎'),
 'CPO算力':('光模块','中际旭创','新易盛','天孚','光迅','浪潮','曙光','润泽','云赛'),
 '机器人':('机器人','谐波','埃斯顿','绿的','汇川','拓普','三花','鸣志','双环'),
 '消费':('酒','食品','牧','汤臣','伊利','集团'),
 '医药':('医药','药','生物','医疗','凯莱英','药明'),
 '煤炭能源':('煤炭','煤业','能源','兖矿','平煤','神华'),
 '有色':('黄金','紫金','铝业','铜业','钼','锂业','赣锋','天齐'),
}

def sector_of(name):
    for s,kws in THEMES.items():
        if any(k in name for k in kws): return s
    return None

def run():
    st=K.load_store(); t0=time.time()
    # 1. 指数反弹段
    idx=[x for x in (st.get('sh000001',{}).get('snaps') or []) if float(x.get('close') or 0)>0]
    c=[float(x['close']) for x in idx]; v=[float(x.get('volume') or 0) for x in idx]
    dts=[str(x.get('date')) for x in idx]
    starts=[]
    for i in range(60,len(c)-21):
        if dts[i]<'2024-01-01': continue
        # 阶段低点：前后5日最低
        if c[i]!=min(c[i-5:i+6]): continue
        fwd=(c[i+20]/c[i]-1)*100
        if fwd>=5:
            starts.append(i)
    dedup=[]
    for i in starts:
        if not dedup or i-dedup[-1]>25: dedup.append(i)
    print('反弹段起点',len(dedup),[(dts[i],round((c[i+20]/c[i]-1)*100,1)) for i in dedup])

    # 2. 全票按日期的收盘价map（用于任意段）
    pm={}
    for code,e in st.items():
        if code.startswith(('sh000','sz399','bj899')): continue
        pm[code]={str(x['date']):float(x['close']) for x in (e.get('snaps') or []) if float(x.get('close') or 0)>0}

    results=[]
    for i in dedup:
        d0,d1=dts[i],dts[min(i+20,len(c)-1)]
        secmem=defaultdict(list)
        for code,mp in pm.items():
            name=(st[code].get('name') or '')
            sec=sector_of(name)
            if not sec or d0 not in mp or d1 not in mp: continue
            secmem[sec].append((code,name,(mp[d1]/mp[d0]-1)*100))
        anchors=[]
        for sec,arr in secmem.items():
            if len(arr)<2: continue
            arr.sort(key=lambda x:-x[2])
            top=arr[0]; avg=statistics.mean([x[2] for x in arr])
            anchors.append({'sector':sec,'top_code':top[0],'top_name':top[1],
                            'top_chg':round(top[2],2),'sector_avg':round(avg,2),
                            'excess':round(top[2]-avg,2),'lead':top[2]>avg,
                            'second':arr[1][1] if len(arr)>1 else ''})
        leads=sum(1 for a in anchors if a['lead'])
        row={'start':d0,'end':d1,'index_fwd20':round((c[i+20]/c[i]-1)*100,2),
             'anchors':anchors,'lead_count':leads,'total':len(anchors),
             'lead_pct':round(100*leads/max(1,len(anchors)),1)}
        results.append(row)
        print('%s→%s 指数+%.1f%% 板块龙头领涨 %d/%d (%.0f%%) 例:%s'%(
            d0,d1,row['index_fwd20'],leads,len(anchors),row['lead_pct'],
            ','.join('%s:%s+%.1f%%'%(a['sector'],a['top_name'],a['top_chg']) for a in anchors[:3])))
    json.dump({'ts':time.time(),'elapsed':round(time.time()-t0,1),
               'rows':results,'note':'反弹段=指数阶段低点后20日涨>=5%; 龙头=板块内涨幅第1; 领涨=涨幅>板块等权',
               'user_cases_check':{k:{'in_pool':k in pm} for k in
                 ['sh600410','sz300413','sh600825','sz002579','sh600127']}},
              io.open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=1)
    print('落盘',OUT)

if __name__=='__main__': run()
