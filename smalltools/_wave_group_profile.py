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
import json,os,sys,glob,statistics,time

HERE=os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0,HERE); ROOT=os.path.dirname(HERE); sys.path.insert(0,ROOT)
PDIR=os.path.join(ROOT,'data','params','wave_profiles')
IDX=os.path.join(PDIR,'index.json')

# 全局默认（来自 §70 网格，样本内外均92%）
GLOBAL_DEFAULT={
    'wave_disc_pct':4.5,'wave_take_profit_pct':0.8,'wave_stop_pct':10.0,
    'wave_hold_max':10,'wave_res_min':2,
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
        import _stock_archetype as SA
        f=None
        import _style_profile as SP
        f=SP.features(snaps)
        atr=f.get('atr_pct',0); weave=SA.weave_score(snaps)
        if atr<2.5 or weave>=0.3: return 'WEAVE'
        if atr<3.5: return 'LOW_VOL'
        if atr>=5.0: return 'VOLATILE'
        return 'MID_VOL'
    except Exception:
        return 'UNKNOWN'


def sector_of(code):
    """从 leader 映射取板块。"""
    try:
        import json as _j
        m=_j.load(open(os.path.join(ROOT,'data','_industry_leader_map.json'),encoding='utf-8'))
        bare=str(code)[-6:]
        for sec,val in (m or {}).items():
            codes=val if isinstance(val,list) else (val.get('codes') if isinstance(val,dict) else [])
            if any(bare in str(x) for x in codes): return sec
    except Exception:
        pass
    return None


def profile_for(code, snaps=None):
    """取该票应加载的参数：板块 → 走势 → 全局。"""
    idx=load_index()
    sec=sector_of(code)
    if sec:
        g=load_group('sector',sec)
        if g and g.get('params'): return {'source':'sector:'+sec,'params':dict(GLOBAL_DEFAULT,**g['params'])}
    if snaps:
        st=classify_style(snaps)
        g=load_group('style',st)
        if g and g.get('params'): return {'source':'style:'+st,'params':dict(GLOBAL_DEFAULT,**g['params'])}
    return {'source':'global','params':dict(idx.get('global') or GLOBAL_DEFAULT)}


if __name__=='__main__':
    import json as _j
    print('index:',_j.dumps(load_index(),ensure_ascii=False)[:400])
    print('profile for sh600188:',profile_for('sh600188'))
