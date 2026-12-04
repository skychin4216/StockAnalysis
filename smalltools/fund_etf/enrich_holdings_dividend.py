# -*- coding: utf-8 -*-
"""给 _holdings.json 每条持仓补股息字段（2026-11-29 §128）。

字段：div_yield(%)/payout(%)/next_ex_date/last_ex_date/dps_next/annual_div_est(预计年收息=市值×div_yield/100)
数据源：data/_dividend_hold.json（实仓分红卡，优先）、data/picks/_dividend_selection.json（候选池）。
幂等：已有字段且值非空不覆盖；匹配不到填 None 并标 div_source='missing'。
不改 qty/avg/account 等原有字段。

用法：python smalltools/_enrich_holdings_dividend.py [--write]
"""

from __future__ import print_function

# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_HERE)
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---
import argparse, io, json, os, sys, time

ROOT = _ROOT
HOLD = os.path.join(ROOT,'data','_holdings.json')
DIVH = os.path.join(ROOT,'data','_dividend_hold.json')
DIVS = os.path.join(ROOT,'data','_dividend_selection.json')

FIELDS = ('div_yield','payout','next_ex_date','last_ex_date','dps_next','annual_div_est','div_source')


def load(p):
    try:
        return json.load(io.open(p,encoding='utf-8'))
    except Exception:
        return None


def bare(code):
    return str(code or '').replace('sh','').replace('sz','').replace('bj','')


def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--write',action='store_true'); a=ap.parse_args()
    holds=load(HOLD) or []
    dh=load(DIVH) or {}; ds=load(DIVS) or {}
    # 索引
    idx={}
    for c in (dh.get('cards') or []):
        idx[bare(c.get('code') or c.get('bare'))]=c
    for c in (ds.get('picks') or []):
        k=bare(c.get('code'))
        idx.setdefault(k,c)
    changed=0; matched=0
    for h in holds:
        k=bare(h.get('code'))
        src=idx.get(k)
        before=tuple(h.get(f) for f in FIELDS)
        if src:
            matched+=1
            dy=src.get('div_yield')
            qty=float(h.get('qty') or 0); avg=float(h.get('avg') or 0)
            est=round(qty*avg*float(dy)/100,2) if dy not in (None,'') and qty and avg else None
            defaults={'div_yield':dy,'payout':src.get('payout'),
                      'next_ex_date':src.get('next_ex_date') or '',
                      'last_ex_date':src.get('last_ex_date') or '',
                      'dps_next':src.get('dps_next'),
                      'annual_div_est':est,'div_source':'dividend_hold' if src in (dh.get('cards') or []) else 'dividend_selection'}
        else:
            defaults={'div_yield':None,'payout':None,'next_ex_date':'','last_ex_date':'',
                      'dps_next':None,'annual_div_est':None,'div_source':'missing'}
        for f,v in defaults.items():
            if h.get(f) in (None,''):
                h[f]=v
        if before!=tuple(h.get(f) for f in FIELDS): changed+=1
    print('持仓',len(holds),'匹配股息源',matched,'更新',changed)
    for h in holds[:6]:
        print(' ',h.get('code'),h.get('name'),'div_yield',h.get('div_yield'),
              'annual_div_est',h.get('annual_div_est'),'src',h.get('div_source'))
    if a.write:
        json.dump(holds,io.open(HOLD,'w',encoding='utf-8'),ensure_ascii=False,indent=1)
        print('已写回',HOLD)
    else:
        print('[dry-run] 未写回，加 --write 生效')


if __name__=='__main__': main()
