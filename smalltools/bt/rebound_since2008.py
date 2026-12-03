# -*- coding: utf-8 -*-
"""2008起全池反弹段统计 + 中军技术特征（2026-11-29 任务1）。

数据缺口：kline_store 839只中仅122只2008起，其余按各自起始年参与（QMT历史导出卡140/830，
登录后跑 `python smalltools/qmt/qmt_history_sync.py` 补拉）。本脚本在现有数据上尽量往前统计。

输出 data/_stats/rebound_since2008.json
"""
from __future__ import print_function
import io, json, os, sys, statistics, time
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
from collections import defaultdict

HERE=os.path.dirname(os.path.abspath(__file__)); ROOT=os.path.dirname(HERE)
sys.path.insert(0,HERE)
from kline import kline_store as K 

OUT=os.path.join(ROOT,'data','_stats','rebound_since2008.json')
THEMES={'半导体':('半导体','芯片','微电子','中芯','寒武纪','海光','韦尔','兆易','澜起','芯原','长电','通富'),
 'PCB':('生益','沪电','深南','景旺','胜宏','兴森','鹏鼎'),
 'CPO算力':('光模块','中际旭创','新易盛','天孚','光迅','浪潮','曙光','润泽','云赛'),
 '机器人':('机器人','谐波','埃斯顿','绿的','汇川','拓普','三花','鸣志','双环'),
 '消费':('酒','食品','牧','汤臣','伊利','美的'),
 '医药':('医药','药','生物','医疗','凯莱英','药明','智飞'),
 '煤炭能源':('煤炭','煤业','能源','兖矿','平煤','神华'),
 '有色':('黄金','紫金','铝业','铜业','钼','锂业','赣锋','天齐')}

def sector_of(n):
    for s,ks in THEMES.items():
        if any(k in n for k in ks): return s
    return None

def features(s, i, c, v, h, l):
    """中军在反弹起点的技术特征。"""
    f={}
    f['pos60']=round((c[i]/max(h[max(0,i-59):i+1])-1)*100,1)
    f['chg20']=round((c[i]/c[i-20]-1)*100,2) if i>=20 else 0
    f['rsi6']=None
    if i>=6:
        g=sum(max(c[k]-c[k-1],0) for k in range(i-5,i+1))
        ls=sum(max(c[k-1]-c[k],0) for k in range(i-5,i+1))
        f['rsi6']=round(100*g/(g+ls),1) if g+ls else 50
    f['vr20']=round((v[i]/(sum(v[i-20:i])/20)),2) if sum(v[i-20:i]) else 0
    ma5=sum(c[i-4:i+1])/5; ma20=sum(c[i-19:i+1])/20
    f['ma5_gt_ma20']=ma5>ma20
    f['slope20']=round((c[i]/c[i-20]-1)*100,2) if i>=20 else 0
    return f

def run():
    t0=time.time(); st=K.load_store()
    idx=[x for x in (st.get('sh000001',{}).get('snaps') or []) if float(x.get('close') or 0)>0]
    ic=[float(x['close']) for x in idx]; ids=[str(x.get('date')) for x in idx]
    # 反弹段：阶段低点后20日涨>=5%，从2008起
    starts=[]
    for i in range(60,len(ic)-21):
        if ic[i]!=min(ic[i-5:i+6]): continue
        if (ic[i+20]/ic[i]-1)*100>=5: starts.append(i)
    dedup=[]
    for i in starts:
        if not dedup or i-dedup[-1]>25: dedup.append(i)
    print('2008起反弹段',len(dedup))

    # 全票 map
    pm={}; smeta={}
    for code,e in st.items():
        if code.startswith(('sh000','sz399','bj899')): continue
        arr=[x for x in (e.get('snaps') or []) if float(x.get('close') or 0)>0]
        if len(arr)<60: continue
        pm[code]={str(x['date']):k for k,x in enumerate(arr)}
        smeta[code]=(arr,e.get('name') or code)

    rows=[]
    for ii,i in enumerate(dedup):
        d0,d1=ids[i],ids[min(i+20,len(ic)-1)]
        # 各板块内按 d0 之前数据选锚（事前），再看 d0→d1 超额
        secmem=defaultdict(list)
        for code,mp in pm.items():
            if d0 not in mp or d1 not in mp: continue
            sec=sector_of(smeta[code][1])
            if not sec: continue
            secmem[sec].append(code)
        anchors=[]
        for sec,codes in secmem.items():
            cand=[]
            for code in codes:
                arr,name=smeta[code]; k=pm[code][d0]
                if k<60 or k+20>=len(arr): continue
                c=[float(x['close']) for x in arr]; v=[float(x.get('volume') or 0) for x in arr]
                h=[float(x['high']) for x in arr]; l=[float(x['low']) for x in arr]
                feat=features(arr,k,c,v,h,l)
                # 事前锚：chg20>10 且 ma5>ma20 且 pos60>-30
                if feat['chg20']>10 and feat['ma5_gt_ma20'] and feat['pos60']>-30:
                    cand.append((code,name,feat))
            if not cand: continue
            cand.sort(key=lambda x:-x[2]['chg20'])
            top=cand[0]
            # 区间超额（锚 vs 板块全体）
            rets=[]
            for code in codes:
                a,name=smeta[code]; m=pm[code]
                if d0 in m and d1 in m and m[d1]<len(a):
                    rets.append((float(a[m[d1]]['close'])/float(a[m[d0]]['close'])-1)*100)
            avg=statistics.mean(rets) if rets else 0
            tr=(float(smeta[top[0]][0][pm[top[0]][d1]]['close'])/
                float(smeta[top[0]][0][pm[top[0]][d0]]['close'])-1)*100
            anchors.append({'sector':sec,'anchor':top[1],'code':top[0],
                            'features':top[2],'ret20':round(tr,2),
                            'sector_avg':round(avg,2),'excess':round(tr-avg,2)})
        lead=sum(1 for a in anchors if a['excess']>0)
        row={'start':d0,'end':d1,'index_fwd20':round((ic[i+20]/ic[i]-1)*100,2),
             'n_sectors':len(anchors),'lead':lead,
             'lead_pct':round(100*lead/max(1,len(anchors)),1),'anchors':anchors}
        rows.append(row)
        print('%s→%s 指数+%.1f%% 事前锚领涨%d/%d(%.0f%%)'%(d0,d1,row['index_fwd20'],lead,len(anchors),row['lead_pct']))

    # 汇总锚特征（领涨 vs 未领涨）
    feat_lead=defaultdict(list); feat_fail=defaultdict(list)
    for r in rows:
        for a in r['anchors']:
            tgt=feat_lead if a['excess']>0 else feat_fail
            for k in ('pos60','chg20','rsi6','vr20','slope20'):
                if a['features'].get(k) is not None: tgt[k].append(a['features'][k])
    fsum={k:{'lead_med':round(statistics.median(v),2) if v else None,
             'fail_med':round(statistics.median(feat_fail[k]),2) if feat_fail[k] else None}
          for k,v in feat_lead.items()}
    doc={'ts':time.time(),'elapsed':round(time.time()-t0,1),
         'data_note':'kline_store 839只仅122只2008起；QMT历史导出卡140/830待登录补拉，其余按各自起始年参与',
         'rebound_segments':len(rows),'avg_lead_pct':round(statistics.mean([r['lead_pct'] for r in rows]),1) if rows else 0,
         'rows':rows,'feature_summary':fsum}
    json.dump(doc,io.open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=1)
    print('平均领涨率',doc['avg_lead_pct'],'%','| 特征中位',json.dumps(fsum,ensure_ascii=False)[:500])
    print('落盘',OUT)

if __name__=='__main__': run()
