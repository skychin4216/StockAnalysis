# -*- coding: utf-8 -*-
"""题材板块扫描（2026-11-22 任务3）—— 找龙头带动连续涨≥5日的题材行情。

用户题材：创新药/农业(大米)/端侧/机器人/传媒文化/锂电池/有色/贵金属金银铝/电力电网/化工林业等。
方法：每个题材用代表股篮子，构造等权指数，扫描2008-2026，
找"连续涨≥5日"且"龙头(篮子中最强票)领先"的行情段，提取启动特征。
输出：data/_stats/theme_scan.json
"""
from __future__ import print_function
import argparse,json,os,sys,statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE=os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0,HERE); ROOT=os.path.dirname(HERE); sys.path.insert(0,ROOT)
from kline import kline_store as K 

OUT=os.path.join(ROOT,'data','_stats','theme_scan.json')

# 题材→代表股篮子（代码）
THEMES={
 '创新药':['sh600276','sz300122','sh688180','sz002821','sh603259'],
 '农业种植':['sh600598','sz000998','sz002041','sh600108','sz300087'],
 '端侧AI':['sz002881','sz603160','sz300458','sh688018','sz002049'],
 '机器人':['sz002527','sz300024','sh688017','sz002747','sz300124'],
 '传媒文化':['sz002602','sz002027','sz300418','sz300251','sh601098'],
 '锂电池':['sz300014','sz300750','sz002460','sh603659','sz300073'],
 '有色金属':['sh601899','sh603993','sz000630','sh600362','sz002460'],
 '贵金属':['sh600547','sh601899','sz002155','sh600988','sz000975'],
 '电力':['sh600900','sz003816','sh601985','sh600011','sh601991'],
 '电网设备':['sh600406','sz002028','sh600089','sz002879','sh601179'],
 '化工':['sh600309','sz002648','sh600426','sh600277','sz000422'],
 '白酒':['sh600519','sz000858','sh600809','sz002304','sh600702'],
 '半导体':['sh688981','sz002371','sz300308','sh603986','sz002049'],
 '券商':['sh600030','sh601211','sz300059','sh601688','sz000776'],
 '军工':['sh600893','sz002179','sh601989','sz300696','sh600760'],
}

MIN_RUN=5  # 连续涨≥5日


def theme_index(store, codes):
    """构造题材等权指数（归一化每日收益累加）。"""
    series={}
    for code in codes:
        sn=[s for s in (store.get(code,{}).get('snaps') or []) if s.get('close')]
        if len(sn)<100: continue
        d={s['date']:s['close'] for s in sn}
        dates=sorted(d)
        series[code]=(d,dates)
    if not series: return [],{}
    alldates=sorted(set().union(*[set(x[1]) for x in series.values()]))
    idx=[]; prev=None; prev_r=1.0
    for dt in alldates:
        vals=[]
        for code,(d,dates) in series.items():
            if dt in d and prev and prev in d and d[prev]>0:
                vals.append(d[dt]/d[prev]-1)
        r=sum(vals)/len(vals) if vals else 0
        # 限制异常收益（前复权跳变）
        r=max(-0.15,min(0.15,r))
        cur=(prev_r*(1+r))
        idx.append((dt,cur,r))
        prev=dt
        prev_r=cur
    return idx,series


def find_runs(idx, min_run=MIN_RUN):
    """找连续涨≥min_run日的行情段。"""
    runs=[]
    streak=0; start_i=0
    for i,(dt,val,r) in enumerate(idx):
        if r>0:
            if streak==0: start_i=i
            streak+=1
        else:
            if streak>=min_run:
                runs.append((start_i,i-1,streak))
            streak=0
    if streak>=min_run: runs.append((start_i,len(idx)-1,streak))
    return runs


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--min-run',type=int,default=5)
    a=ap.parse_args()
    store=K.load_store()
    out={}
    for theme,codes in THEMES.items():
        idx,series=theme_index(store,codes)
        runs=find_runs(idx,a.min_run)
        # 统计每段：龙头（涨幅最大的成分股）是否领先
        details=[]
        for si,ei,streak in runs:
            sdt,sv,_=idx[si]; edt,ev,_=idx[ei]
            gain=(ev/sv-1)*100
            # 龙头：期间涨幅最大的票
            leader=None; lgain=0
            for code,(d,dates) in series.items():
                if sdt in d and edt in d and d[sdt]>0:
                    g=(d[edt]/d[sdt]-1)*100
                    if g>lgain: lgain=g; leader=code
            details.append({'start':sdt,'end':edt,'days':streak,'gain':round(gain,1),
                            'leader':leader,'leader_gain':round(lgain,1)})
        out[theme]={'n_runs':len(runs),'runs':details[:20]}
        print('%-8s 连续涨≥%d日行情 %d段, 最长%d日, 最大涨幅%.0f%%'%(
            theme,a.min_run,len(runs),max([r['days'] for r in details]) if details else 0,
            max([r['gain'] for r in details]) if details else 0))
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'note':'题材板块扫描;连续涨≥%d日行情;龙头=期间涨幅最大成分股'%a.min_run,
               'themes':out},open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('落盘',OUT)

if __name__=='__main__': main()
