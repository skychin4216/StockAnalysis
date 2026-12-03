# -*- coding: utf-8 -*-
"""Wave分组参数系统（2026-11-22）—— 先定走势/板块，再加载对应参数。

用户洞察：500+只股票用一套参数太难兼容。应按走势类型/板块分组，每组独立参数。

目录：
data/params/wave_profiles/
  style/{style}.json   按走势类型（VOLATILE/LOW_VOL/WEAVE/UPTREND/DOWNTREND）
  sector/{sector}.json 按板块（煤炭/银行/半导体/...）
  index.json           索引+全局默认

接口：
  profile_for(code, snaps=None) -> dict  取该票应加载的参数（板块优先→走势兜底→全局）
  fit_group(codes_snaps, ...) -> dict     用一组票拟合参数
  save_group(kind, key, profile)          保存
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json,os,sys,glob,statistics,time

HERE=TOOLS
sys.path.insert(0,HERE); ROOT=os.path.dirname(HERE); sys.path.insert(0,ROOT)
PDIR=os.path.join(ROOT,'data','params','wave_profiles')
IDX=os.path.join(PDIR,'index.json')

# 全局默认（来自 §70 网格，样本内外均92%）
GLOBAL_DEFAULT={
    'wave_disc_pct':4.5,'wave_take_profit_pct':0.8,'wave_stop_pct':10.0,
    'wave_hold_max':25,'wave_res_min':2,
}


def _ensure():
    os.makedirs(os.path.join(PDIR,'style'),exist_ok=True)
    os.makedirs(os.path.join(PDIR,'sector'),exist_ok=True)


def load_index():
    try: return json.load(open(IDX,encoding='utf-8'))
    except Exception: return {'global':dict(GLOBAL_DEFAULT),'style':{},'sector':{}}


def load_group(kind,key):
    p=os.path.join(PDIR,kind,key+'.json')
    try: return json.load(open(p,encoding='utf-8'))
    except Exception: return None


def save_group(kind,key,profile):
    _ensure()
    p=os.path.join(PDIR,kind,key+'.json')
    json.dump(profile,open(p,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    idx=load_index()
    idx.setdefault(kind,{})[key]={'file':f'{kind}/{key}.json','name':profile.get('name'),
                                   'n':profile.get('n'),'win':profile.get('win'),
                                   'updated':profile.get('updated')}
    json.dump(idx,open(IDX,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
    return p


def classify_style(snaps):
    """走势分类（复用 archetype 的 ATR 主判据）。"""
    if not snaps or len(snaps)<80: return 'UNKNOWN'
    try:
        from stock import stock_archetype as SA 
        f=None
        from signals import style_profile as SP 
        f=SP.features(snaps)
        atr=f.get('atr_pct',0); weave=SA.weave_score(snaps)
        if atr<2.5 or weave>=0.3: return 'WEAVE'
        if atr<3.5: return 'LOW_VOL'
        if atr>=5.0: return 'VOLATILE'
        return 'MID_VOL'
    except Exception:
        return 'UNKNOWN'


_SECTOR_CACHE=None


def _build_sector_map():
    """构建 code6 -> board 映射（适配 _industry_leader_map 的 sectors/core_leaders 结构）。"""
    global _SECTOR_CACHE
    if _SECTOR_CACHE is not None: return _SECTOR_CACHE
    m={}
    try:
        import json as _j
        d=_j.load(open(os.path.join(ROOT,'data','_industry_leader_map.json'),encoding='utf-8'))
        for s in (d.get('sectors') or []):
            board=s.get('board') or s.get('track')
            if not board: continue
            for l in (s.get('core_leaders') or []):
                c=str(l.get('code') or '')[-6:]
                if len(c)==6: m[c]=board
            for k in ('day_hot','month_hot'):
                c=str((s.get(k) or {}).get('code') or '')[-6:]
                if len(c)==6: m[c]=board
    except Exception:
        pass
    _SECTOR_CACHE=m
    return m


def sector_of(code):
    """code -> board（适配 core_leaders 结构）。"""
    m=_build_sector_map()
    return m.get(str(code)[-6:])


def profile_for(code, snaps=None):
    """取该票应加载的参数：板块 → 走势 → 全局。"""
    idx=load_index()
    sec=sector_of(code)
    if sec:
        # 文件名归一化（去Ⅱ/空格/斜杠），与 _wave_sector_fit 保存时一致
        for k in (sec, sec.replace('/','_').replace('Ⅱ','').replace(' ',''), sec.replace('Ⅱ','').replace(' ',''), sec.replace('Ⅱ','')):
            g=load_group('sector',k)
            if g and g.get('params'): return {'source':'sector:'+k,'params':dict(GLOBAL_DEFAULT,**g['params'])}
    if snaps:
        st=classify_style(snaps)
        g=load_group('style',st)
        if g and g.get('params'): return {'source':'style:'+st,'params':dict(GLOBAL_DEFAULT,**g['params'])}
    return {'source':'global','params':dict(idx.get('global') or GLOBAL_DEFAULT)}


if __name__=='__main__':
    import json as _j
    print('index:',_j.dumps(load_index(),ensure_ascii=False)[:400])
    print('profile for sh600188:',profile_for('sh600188'))
