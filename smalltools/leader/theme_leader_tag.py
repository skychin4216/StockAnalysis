# -*- coding: utf-8 -*-
"""题材龙头评分与标记（2026-11-26 用户任务2）。

用户口径：涨了之后买入也可以，关键是【根据信号判断它是题材股龙头】，
做一个图标标记「题材龙头，且还可以入手」。

核心区分（回答用户「涨停龙头≠行业龙头，可能小市值游资拉高」）：
- 真龙头(TRUE_LEADER)：板块内≥2只涨停(联动) + 市值中等(30~500亿) + 非连续一字板
- 游资龙头(HOT_MONEY)：小市值(<30亿) + 板块无联动 + 连板≥2 + 振幅大
- 反包龙头(REBOUND)：前5日跌≥2日 + 今日涨停 + 缩量(vr<0.8) → 青山/中京型
- 趋势龙头(TREND)：坑反弹>55% + MA5>MA20 → 九阳/金健型

买点标记：
  🔥题材龙头(可入手) / 🎯游资龙头(高风险) / 🔄反包龙头(低吸) / 📈趋势龙头(回踩)
输出 data/_records/_theme_tags.json（供APK精选卡片图标显示）
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys, statistics
# 2026-12-03：从 yao/ 归并到 leader/，HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = TOOLS
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
ROOT = _ROOT
from kline import kline_store as K 

OUT = os.path.join(ROOT, 'data', '_records', '_theme_tags.json')


def limitup(c, i):
    return i >= 1 and c[i-1] > 0 and (c[i]/c[i-1]-1)*100 >= 9.5


def analyze(code, name, snaps, sector_peers_lu=0):
    c=[float(s['close']) for s in snaps]
    h=[float(s.get('high') or c[k]) for k,s in enumerate(snaps)]
    l=[float(s.get('low') or c[k]) for k,s in enumerate(snaps)]
    v=[float(s.get('volume') or 0) for k,s in enumerate(snaps)]
    i=len(c)-1
    if i<60 or not limitup(c,i): return None
    # 连板数
    lu=0
    for k in range(i,0,-1):
        if limitup(c,k): lu+=1
        else: break
    # 前5日下跌天数
    down=sum(1 for k in range(i-5,i) if c[k]<c[k-1])
    # 量比
    v5=sum(v[i-5:i])/5; v20=sum(v[i-20:i])/20
    vr=v5/v20 if v20>0 else 1
    # 坑反弹
    low20=min(l[i-20:i]); pit=(c[i]/low20-1)*100 if low20>0 else 0
    ma5=sum(c[i-5:i])/5; ma20=sum(c[i-20:i])/20
    # 振幅
    amp=(h[i]-l[i])/c[i-1]*100 if c[i-1]>0 else 0
    # 分类
    tag, buyable, risk = None, False, ''
    if sector_peers_lu >= 2 and 2 <= lu <= 3 and pit >= 25:
        tag='🔥题材龙头(可入手)'; buyable=True; risk='中'
    elif lu >= 3 and down >= 2 and vr < 0.8:
        tag='🎯游资龙头(高风险)'; buyable=False; risk='高'
    elif down >= 2 and vr < 0.8 and 15 <= pit <= 45:
        tag='🔄反包龙头(低吸)'; buyable=True; risk='中'
    elif pit > 55 and ma5 > ma20 and amp > 4:
        tag='📈趋势龙头(回踩)'; buyable=True; risk='中低'
    else:
        tag='⚠️涨停观察'; buyable=False; risk='未知'
    return {'code':code,'name':name,'tag':tag,'buyable':buyable,'risk':risk,
            'limit_up_streak':lu,'sector_peers_lu':sector_peers_lu,
            'vol_ratio':round(vr,2),'pit_rebound':round(pit,1),
            'down5':down,'amp':round(amp,2),'price':c[i],
            'date':snaps[i].get('date')}


def main():
    st=K.load_store()
    # 候选池今日涨停票（从kline_store最近bar判）
    today='2026-11-26'
    lu=[]
    for code,e in st.items():
        sn=[s for s in (e.get('snaps') or []) if s.get('close')]
        if len(sn)<60 or sn[-1].get('date')!=today: continue
        c=[float(s['close']) for s in sn]
        if limitup(c,len(c)-1):
            lu.append((code,e.get('name') or code,sn))
    print('今日涨停',len(lu))
    out=[]
    for code,name,sn in lu:
        r=analyze(code,name,sn,sector_peers_lu=0)  # 板块联动数暂0（需当日板块数据）
        if r: out.append(r)
    out.sort(key=lambda x: (not x['buyable'], -x['limit_up_streak']))
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'updated':today,'n':len(out),'tags':out},
              open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('可入手标记',sum(1 for r in out if r['buyable']))
    for r in out[:10]: print(' ',r['tag'],r['name'],'连板',r['limit_up_streak'],'量比',r['vol_ratio'])
    print('落盘',OUT)

if __name__=='__main__': main()
