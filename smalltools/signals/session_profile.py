# -*- coding: utf-8 -*-
"""每票日内时段画像（2026-11-27）：从 QMT 分时历史归档统计「哪个时段容易出低点/高点/拉起」。

数据源：data/minute_history/YYYYMMDD.json（minute_archive.py 每轮归档，QMT 实时1分钟K）
8个30分钟段：09:30-10:00 / 10:00-10:30 / ... / 14:30-15:00

每票统计（滚动，样本越多越可信）：
  low_seg[i]     当日最低价落在段 i 的次数占比
  high_seg[i]    当日最高价落在段 i 的次数占比
  pull_seg[i]    段 i 内「自段内低点拉起>=0.6%」的概率（用户说的「10点/13:30左右拉起」）
  amp_med        日内振幅中位数（做T空间）
输出 data/_records/session_profile.json，供 intraday.intraday_realtime_t.py 实时决策用。
"""
from __future__ import print_function
import json, os, sys, glob, statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,HERE)
ROOT=os.path.dirname(HERE)
HIST=os.path.join(ROOT,'data','minute_history')
OUT=os.path.join(ROOT,'data','_records','session_profile.json')
SEGS=[(930,1000),(1000,1030),(1030,1100),(1100,1130),
      (1300,1330),(1330,1400),(1400,1430),(1430,1500)]


def seg_of(t):
    """t like '20261126093100' or '0931' -> 0..7"""
    s=str(t)
    hhmm=int(s[-6:-2]) if len(s)>=6 else 0
    for i,(a,b) in enumerate(SEGS):
        if a<=hhmm<b: return i
    return 7


def build():
    files=sorted(glob.glob(os.path.join(HIST,'*.json')))
    if not files: return {}
    prof={}
    for fp in files:
        try: d=json.load(open(fp,encoding='utf-8'))
        except Exception: continue
        for code,bars in (d.get('bars') or {}).items():
            if not bars or len(bars)<30: continue
            p=prof.setdefault(code,{'days':0,'low':[0]*8,'high':[0]*8,
                                    'pull':[0]*8,'seg_cnt':[0]*8,'amps':[]})
            byseg={i:[] for i in range(8)}
            for b in bars:
                byseg[seg_of(b.get('t'))].append(b)
            seq=[b for b in bars if float(b.get('c') or 0)>0]   # 剔除0价脏点
            if not seq: continue
            cs=[float(b['c']) for b in seq]
            hi=max(cs); lo=min(cs)
            # 低/高点所在段（用 c 近似，QMT分钟K无独立high/low时用 c）
            lows=[b for b in seq if float(b['c'])<=lo*1.0005]
            highs=[b for b in seq if float(b['c'])>=hi*0.9995]
            if lows: p['low'][seg_of(lows[0].get('t'))]+=1
            if highs: p['high'][seg_of(highs[-1].get('t'))]+=1
            # 段内拉起：段低点→段收盘涨幅>=0.6%
            for i in range(8):
                ss=byseg[i]
                if not ss: continue
                p['seg_cnt'][i]+=1
                sc=[float(x['c']) for x in ss if float(x.get('c') or 0)>0]
                if sc and min(sc)>0 and (sc[-1]/min(sc)-1)*100>=0.6: p['pull'][i]+=1
            if lo>0: p['amps'].append((hi-lo)/lo*100)
            p['days']+=1
    out={}
    for code,p in prof.items():
        n=max(1,p['days'])
        out[code]={
            'days':p['days'],
            'low_pct':[round(x*100.0/n,1) for x in p['low']],
            'high_pct':[round(x*100.0/n,1) for x in p['high']],
            'pull_pct':[round(p['pull'][i]*100.0/max(1,p['seg_cnt'][i]),1) for i in range(8)],
            'amp_med':round(statistics.median(p['amps']),2) if p['amps'] else 0,
            'best_low_seg':max(range(8),key=lambda i:p['low'][i]),
            'best_high_seg':max(range(8),key=lambda i:p['high'][i]),
            'confidence':min(100,p['days']*5),   # 20天=100
        }
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'files':len(files),'profiles':out},
              open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    return out


def load(code):
    try:
        d=json.load(open(OUT,encoding='utf-8'))
    except Exception: return {}
    p=d.get('profiles') or {}
    bare=''.join(ch for ch in str(code) if ch.isdigit())[-6:]
    return p.get(code) or p.get(bare) or next(
        (v for k,v in p.items() if ''.join(ch for ch in k if ch.isdigit())[-6:]==bare),{})


if __name__=='__main__':
    r=build()
    print('时段画像 %d 只 / 归档天数见 profiles.days'%len(r))
    for c in list(r)[:5]:
        p=r[c]; print(' ',c,'days',p['days'],'低点段',p['best_low_seg'],'高点段',p['best_high_seg'],
                      '振幅',p['amp_med'],'拉起概率',p['pull_pct'])
    print('落盘',OUT)
