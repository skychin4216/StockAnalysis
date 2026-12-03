# -*- coding: utf-8 -*-
"""Wave板块级参数拟合（2026-11-22）—— 煤炭/银行/半导体等各自最优参数。

用户洞察：不同板块主力手法不同，应板块级拟合（走势级之外再加一层）。
流程：从 _industry_leader_map 取板块→龙头股 → 每板块网格搜索 → 保存 sector/*.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import argparse,json,os,sys,statistics,itertools,collections

HERE=TOOLS
sys.path.insert(0,HERE); ROOT=os.path.dirname(HERE); sys.path.insert(0,ROOT)
from util import bootstrap as _bs_path 
_bs_path.ensure_path()
from kline import kline_store as K 
from bt.fit import wave_group_fit as GF 
from wave import wave_group_profile as GP 

OUT=os.path.join(ROOT,'data','_stats','wave_sector_fit.json')


def sector_codes():
    """板块→代表股：优先扩展表，回落行业龙头映射。"""
    try:
        from sector.sector_extra_map import EXTRA_SECTORS
        return {k: list(v) for k, v in EXTRA_SECTORS.items()}
    except Exception:
        pass
    try:
        d=json.load(open(os.path.join(ROOT,'data','_industry_leader_map.json'),encoding='utf-8'))
        out={}
        for s in d.get('sectors') or []:
            board=s.get('board') or s.get('track')
            codes=[]
            for l in (s.get('core_leaders') or []):
                c=l.get('secid') or (('sh' if str(l.get('code',''))[:1]=='6' else 'sz')+str(l.get('code','')))
                if c: codes.append(c)
            for k in ('day_hot','month_hot'):
                h=s.get(k) or {}
                c=h.get('secid')
                if c and c not in codes: codes.append(c)
            if board and codes: out[board]=codes
        return out
    except Exception:
        return {}


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--min-stocks',type=int,default=2); a=ap.parse_args()
    store=K.load_store()
    secs=sector_codes()
    print('板块',len(secs),'个')
    results={}
    for board,codes in secs.items():
        arrs=[]
        for code in codes:
            sn=[s for s in (store.get(code,{}).get('snaps') or []) if s.get('close')]
            if len(sn)<250: continue
            A=GF.build(sn)
            if A: arrs.append(A)
        if len(arrs)<a.min_stocks:
            print('  %-10s 数据不足(%d只) skip'%(board,len(arrs))); continue
        r=GF.grid(arrs)
        if not r:
            print('  %-10s 无有效信号 skip'%board); continue
        wr,avg,params,n=r
        prof={'name':'板块-'+board,'sector':board,'n':len(arrs),'win':round(wr,1),
              'avg':round(avg,2),'signals':n,'params':params,'updated':'2026-11-22'}
        # 板块名用于文件名（去掉特殊字符）
        key=board.replace('/','_').replace('Ⅱ','').replace(' ','')
        GP.save_group('sector',key,prof)
        results[board]={'win':round(wr,1),'avg':round(avg,2),'n':len(arrs),
                        'disc':params['wave_disc_pct'],'tgt':params['wave_take_profit_pct']}
        print('  %-10s %d只 胜%.1f%% 期望%+.2f%% | disc%.1f tgt%.1f stop%d hold%d'%(
            board,len(arrs),wr,avg,params['wave_disc_pct'],params['wave_take_profit_pct'],
            params['wave_stop_pct'],params['wave_hold_max']))
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump({'note':'板块级wave参数','sectors':results},open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    print('\n落盘',OUT,len(results),'个板块')

if __name__=='__main__': main()
