# -*- coding: utf-8 -*-
"""专题样本库：批量拉取高股息/主板票历史K线（2026-11-21）。

kline_store 偏创业板科技股(308/400)，缺银行/煤炭/电力等高股息主板票。
本脚本从股息缓存取票，用腾讯日K接口拉取，缓存到 data/params/archetype_klines.json，
供 stock_archetype.py 分类和参数拟合使用（不污染 kline_store）。
"""
from __future__ import print_function
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

import json, os, sys, time, urllib.request

ROOT=_ROOT
OUT=os.path.join(ROOT,'data','params','archetype_klines.json')


def fetch(code, start='2024-01-01', end='2026-11-21', count=700):
    sec=('sh' if code.startswith('6') else 'sz')+code
    url='https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,%s,%s,%d,qfq'%(sec,start,end,count)
    d=json.loads(urllib.request.urlopen(url,timeout=15).read().decode())
    rows=(d.get('data') or {}).get(sec,{}).get('qfqday') or (d.get('data') or {}).get(sec,{}).get('day') or []
    return [{'date':r[0],'open':float(r[1]),'close':float(r[2]),
             'high':float(r[3]),'low':float(r[4]),'volume':float(r[5])} for r in rows]


def main():
    ap_args=sys.argv[1:]
    max_n=int(ap_args[0]) if ap_args else 40
    div=json.load(open(os.path.join(ROOT,'data','_dividend_cache.json'),encoding='utf-8'))
    codes=list((div.get('data') or {}).keys())[:max_n]
    try:
        cache=json.load(open(OUT,encoding='utf-8'))
    except Exception:
        cache={}
    for i,code in enumerate(codes):
        if code in cache and len(cache[code])>100: continue
        try:
            snaps=fetch(code)
            if len(snaps)>=100:
                cache[code]=snaps
                print('  %s %d根'%(code,len(snaps)))
        except Exception as e:
            print('  %s ERR %s'%(code,str(e)[:40]))
        time.sleep(0.1)
    os.makedirs(os.path.dirname(OUT),exist_ok=True)
    json.dump(cache,open(OUT,'w',encoding='utf-8'),ensure_ascii=False)
    print('保存',len(cache),'只 ->',OUT,'大小%.1fMB'%(os.path.getsize(OUT)/1024/1024))

if __name__=='__main__': main()
