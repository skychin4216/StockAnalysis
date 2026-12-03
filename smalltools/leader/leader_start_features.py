# -*- coding: utf-8 -*-
"""妖股启动前特征分析（2026-11-26 用户任务3）。

对比：九阳股份/金牛化工/克来机电/青山纸业/金健米业/中京电子。
找每只票 2026-07 至今的「连板启动点」（连续涨停或单日涨停后5日涨幅>15%），
回溯启动前20日的特征：连跌天数、振幅中位数、WR10、量比、MA20/MA60、
黄金坑(20日新低后5日回升)、缩量穿越密集区。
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

OUT = os.path.join(ROOT, 'data', '_stats', 'yao_features.json')
TARGETS = {
    'sz002242': '九阳股份', 'sh600722': '金牛化工', 'sh603960': '克来机电',
    'sh600103': '青山纸业', 'sh600127': '金健米业', 'sz002579': '中京电子',
}


def limitup(c, i):
    return i >= 1 and c[i-1] > 0 and (c[i]/c[i-1]-1)*100 >= 9.5


def wr10(h, l, c, i, n=10):
    if i < n: return 50
    hh = max(h[i-n+1:i+1]); ll = min(l[i-n+1:i+1])
    return (hh-c[i])/(hh-ll)*100 if hh > ll else 50


def features(sn, i):
    """启动点 i 之前20日的特征。"""
    c = [float(s['close']) for s in sn]
    h = [float(s.get('high') or c[k]) for k,s in enumerate(sn)]
    l = [float(s.get('low') or c[k]) for k,s in enumerate(sn)]
    v = [float(s.get('volume') or 0) for k,s in enumerate(sn)]
    if i < 25: return None
    w = c[i-20:i]
    # 连跌天数（启动前）
    down = 0
    for k in range(i-1, 0, -1):
        if c[k] < c[k-1]: down += 1
        else: break
    # 振幅中位数
    amps = [(h[k]-l[k])/c[k-1]*100 for k in range(i-20, i) if c[k-1] > 0]
    amp = statistics.median(amps) if amps else 0
    # 量比（启动前5日量/20日均量）
    v5 = sum(v[i-5:i])/5 if len(v) >= 5 else 0
    v20 = sum(v[i-20:i])/20 if len(v) >= 20 else 1
    vr = v5/v20 if v20 > 0 else 1
    # MA关系
    ma5 = sum(c[i-5:i])/5; ma20 = sum(c[i-20:i])/20
    ma60 = sum(c[i-60:i])/60 if i >= 60 else ma20
    # 黄金坑：前20日最低点距启动日的涨幅
    low20 = min(l[i-20:i]); pit = (c[i]/low20-1)*100 if low20 > 0 else 0
    return {
        'down_days': down, 'amp_med': round(amp, 2), 'wr10': round(wr10(h,l,c,i-1), 1),
        'vol_ratio': round(vr, 2), 'ma5_gt_ma20': ma5 > ma20,
        'ma20_gt_ma60': ma20 > ma60, 'pit_rebound%': round(pit, 1),
        'pos20': round((c[i]-min(w))/(max(w)-min(w))*100, 1) if max(w) > min(w) else 50,
    }


def main():
    st = K.load_store(); result = {}
    for code, name in TARGETS.items():
        sn = [s for s in (st.get(code, {}).get('snaps') or [])
              if s.get('close') and s.get('date', '') >= '2026-07-01']
        if len(sn) < 60: continue
        c = [float(s['close']) for s in sn]
        starts = []
        for i in range(25, len(c)-5):
            if not limitup(c, i): continue
            # 连板启动：当日涨停 或 5日涨幅>15%
            if (c[i+5]/c[i]-1)*100 < 12: continue
            f = features(sn, i)
            if f: starts.append({'date': sn[i]['date'], 'price': c[i], **f})
        # 去重（15日内只留第一个）
        uniq = []
        for s in starts:
            if not uniq or (s['date'] > uniq[-1]['date'][:4]+'-'+str(int(uniq[-1]['date'][5:7])).zfill(2)+'-'+str(int(uniq[-1]['date'][8:10])+15).zfill(2)):
                uniq.append(s)
        result[name] = {'code': code, 'n_starts': len(uniq), 'starts': uniq[:6]}
        print('\n%s %s 启动次数 %d' % (name, code, len(uniq)))
        for s in uniq[:4]:
            print('  ', s['date'], '价', s['price'], '连跌', s['down_days'],
                  '振幅', s['amp_med'], 'WR', s['wr10'], '量比', s['vol_ratio'],
                  '坑反弹', s['pit_rebound%'], 'MA5>20', s['ma5_gt_ma20'])
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(result, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
