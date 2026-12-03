# -*- coding: utf-8 -*-
"""Wave历史高分票加权（2026-11-22 任务4）—— 用 wave_history_stats.json 给选股打分。

用户洞察：同样的股票、同样的主力拉升手法差不多 → 历史wave频率高的票优先。
bonus 来源：data/_stats/wave_history_stats.json（396只，按有效wave比例排名）。
分级：Top50 +8 / Top100 +5 / Top200 +2 / 其余 0。
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json,os,sys

HERE=TOOLS
ROOT=os.path.dirname(HERE)
STATS=os.path.join(ROOT,'data','_stats','wave_history_stats.json')
from util import bootstrap as _bs_path 
_bs_path.ensure_path()
_cache=None


def _load():
    global _cache
    if _cache is None:
        try:
            d=json.load(open(STATS,encoding='utf-8'))
            top=d.get('top') or []
            _cache={r['code']:r for r in top}
        except Exception:
            _cache={}
    return _cache


def boost(code, cur_wave=False, snaps=None):
    """返回 (delta, reason)。snaps 提供时先查wave退潮(DECAY/STABLE不再加权)。"""
    bare=str(code or '')
    if '.' in bare: bare=bare.split('.')[0]
    if bare[:2].isalpha(): bare=bare[2:]
    # 2026-11-22：wave退潮检测——波峰消失/稳定期不再按wave加权
    if snaps:
        try:
            from tools import wave_decay as _WD 
            d=_WD.detect(snaps)
            if d['state'] in ('DECAY','STABLE'):
                return (0, 'wave退潮:%s(%s)'%(d['state'], ','.join(d['parts'][:1])))
        except Exception:
            pass
    m=_load()
    r=m.get(bare) or m.get(('sh' if bare.startswith('6') else 'sz')+bare)
    if not r:
        return (0,'')
    rank_score=r.get('score',0)
    # 当前处于wave状态 → 额外加权(用户：优先做处于wave类型的股票)
    cur_bonus=4 if cur_wave else 0
    if rank_score>=75: return (8+cur_bonus,'历史wave强(%.0f分/%.0f次胜%.0f%%)'%(rank_score,r['n_wave'],r['win5']))
    if rank_score>=73: return (5+cur_bonus,'历史wave中(%.0f分/胜%.0f%%)'%(rank_score,r['win5']))
    if rank_score>=70: return (2+cur_bonus,'历史wave弱(%.0f分)'%rank_score)
    return (cur_bonus,'')


if __name__=='__main__':
    for c in ['sz300014','sh688981','sz301081','sh600519','sz000001']:
        print(c,boost(c))
