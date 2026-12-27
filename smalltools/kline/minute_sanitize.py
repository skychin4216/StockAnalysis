# -*- coding: utf-8 -*-
"""清理补拉分时脏数据（2026-11-27）。

腾讯 minute/query 在限流/异常时返回结构不同的 rows（时间全0000、
价格是个位数分钟序号），会污染时段画像（实测算出振幅800%、低高点全在段7）。
校验规则：
  1) 时间 HHMM 必须在 0930~1500（允许 1500 收盘）
  2) 价格中位数必须与当日 kline_store 收盘价相差 <=50%
  3) 每天>=100根有效分钟K
不合格的票直接从该日归档里删除；整日全不合格则删除文件。
"""
from __future__ import print_function
import json, os, sys, glob, statistics
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE=TOOLS; sys.path.insert(0,HERE)
ROOT=os.path.dirname(HERE)
HIST=os.path.join(ROOT,'data','minute_history')
STORE=os.path.join(ROOT,'data','kline_store.json')


def hhmm(t):
    s=str(t)
    if len(s)>=12: s=s[-6:-2]      # 20261102093000 -> 0930
    elif len(s)>=4: s=s[-4:]
    try: return int(s)
    except Exception: return -1


def main():
    st=json.load(open(STORE,encoding='utf-8'))
    total=kept=removed=0
    for fp in sorted(glob.glob(os.path.join(HIST,'*.json'))):
        d=json.load(open(fp,encoding='utf-8'))
        date=d.get('date') or os.path.basename(fp)[:4]+'-'+os.path.basename(fp)[4:6]+'-'+os.path.basename(fp)[6:8]
        bars=d.get('bars') or {}
        clean={}
        for code,seq in bars.items():
            total+=1
            bare=''.join(ch for ch in code if ch.isdigit())[-6:]
            # 2026-12-27：5 开头 ETF（sh588170/sh512890）此前被映射成 sz 导致参考收盘取不到、量级校验失效
            full=('sh' if bare.startswith(('5','6','9')) else ('bj' if bare.startswith(('4','8')) else 'sz'))+bare
            sn=[s for s in (st.get(full,{}).get('snaps') or []) if s.get('date')==date]
            ref=float(sn[0]['close']) if sn and sn[0].get('close') else 0
            good=[b for b in seq if 930<=hhmm(b.get('t'))<=1500 and float(b.get('c') or 0)>0]
            if len(good)<100:
                removed+=1; continue
            med=statistics.median([float(b['c']) for b in good])
            if ref>0 and (abs(med/ref-1)>0.5):
                removed+=1; continue
            clean[code]=good; kept+=1
        if clean:
            d['bars']=clean
            json.dump(d,open(fp,'w',encoding='utf-8'),ensure_ascii=False)
        else:
            os.remove(fp)
            print('删除全脏文件',os.path.basename(fp))
    print('校验完成: 总%d 保留%d 剔除%d'%(total,kept,removed))

if __name__=='__main__': main()
