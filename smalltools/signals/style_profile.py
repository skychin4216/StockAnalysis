# -*- coding: utf-8 -*-
"""走势类型参数模板系统（2026-11-21）—— 按走势特征生成可复用参数。

用户意图：针对瑞芯微这类"高波动、急拉急跌"股票拟合一套最优波段参数，保存成模板，
以后相似走势的股票直接套用；后续研究其他特殊走势股票再生成新模板。

架构：
  data/params/style_profiles.json = {
    "profiles": {
      "VOLATILE_SWING": {   # 模板ID
        "name": "高波动波段型(瑞芯微)",
        "features": {vol_ann, atr_pct, amp20_med, bbw_pct, ma20_slope, limitup_freq},  # 中心特征
        "params": {...拟合出的最优参数...},
        "source": "sh603893", "fitted_at": ..., "backtest": {...}
      },
      ...
    }
  }
接口：
  features(snaps) -> dict          # 算走势特征向量
  distance(f1, f2) -> float        # 特征距离（标准化）
  match(snaps, profiles=None) -> (profile_id, profile)  # 找最近模板
  fit(snaps, source) -> profile    # 网格搜索拟合最优参数
  save(profile) / load()
"""
from __future__ import print_function
import json, os, sys, math, time
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE=os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0,HERE)
ROOT=os.path.dirname(HERE)
IDX=os.path.join(ROOT,'data','params','index.json')
PDIR=os.path.join(ROOT,'data','params','profiles')
DB=IDX  # 兼容旧引用

# 参数空间（拟合时网格搜索）
DEFAULT_PARAMS={
    'bb_n':20, 'bb_k':2.0, 'bbma_n':5,
    'wr1_n':10, 'wr2_n':6,
    'macd_fast':12, 'macd_slow':26, 'macd_signal':9,
    'rsi1_n':6, 'rsi2_n':12, 'rsi3_n':24,
    'bias1_n':6, 'bias2_n':12, 'bias3_n':24,
    'obv_ma':30,
    'sell_clear':5, 'sell_half':4, 'sell_t':3,   # 卖点分级阈值
    'buy_build':5, 'buy_probe':4, 'buy_t':3,     # 买点分级阈值
    'obv_below_days':2, 'bb_clear':30,           # 清仓矩阵
}


def _sma(v,p):
    if not v or len(v)<p: return [None]*len(v)
    out=[None]*(p-1); s=sum(v[:p]); out.append(s/p)
    for i in range(p,len(v)):
        s+=v[i]-v[i-p]; out.append(s/p)
    return out


def features(snaps):
    """走势特征向量（用于匹配相似股票）。"""
    if not snaps or len(snaps)<60:
        return {}
    c=[float(s['close']) for s in snaps]
    h=[float(s.get('high') or s['close']) for s in snaps]
    l=[float(s.get('low') or s['close']) for s in snaps]
    v=[float(s.get('volume') or 0) for s in snaps]
    n=len(c)
    # 年化波动率
    rets=[(c[i]/c[i-1]-1) for i in range(1,n) if c[i-1]>0]
    # winsorize±20%：过滤IPO/复权异常跳变，避免波动率爆炸
    rets=[max(-0.2,min(0.2,r)) for r in rets]
    vol_ann=(sum((r-sum(rets)/len(rets))**2 for r in rets)/len(rets))**0.5*math.sqrt(252)*100 if rets else 0
    # ATR%
    trs=[]
    for i in range(1,n):
        tr=max(h[i]-l[i],abs(h[i]-c[i-1]),abs(l[i]-c[i-1]))
        trs.append(min(30.0,tr/c[i-1]*100))
    atr_pct=sum(trs[-14:])/min(14,len(trs)) if trs else 0
    # 20日振幅中位数
    amps=[]
    for i in range(20,n):
        amps.append((max(h[i-19:i+1])-min(l[i-19:i+1]))/c[i]*100 if c[i]>0 else 0)
    amps.sort()
    amp20=amps[len(amps)//2] if amps else 0
    # BBW分位（当前在250日中的分位）
    mid=_sma(c,20); bbw=[]
    for i in range(19,n):
        w=c[i-19:i+1]; m=sum(w)/20
        sd=(sum((x-m)**2 for x in w)/20)**0.5
        if m>0: bbw.append(4*sd/m*100)
    cur=bbw[-1] if bbw else 0
    rank=sum(1 for x in bbw[-250:] if x<=cur)/max(1,len(bbw[-250:]))*100
    # MA20/MA60斜率
    ma20=_sma(c,20); ma60=_sma(c,60)
    slope20=(ma20[-1]/ma20[-11]-1)*100 if ma20[-1] and ma20[-11] else 0
    # 涨跌停频率（近60日 abs涨跌>=9.5%）
    lim=sum(1 for i in range(max(1,n-60),n) if abs(c[i]/c[i-1]-1)*100>=9.5)
    return {'vol_ann':round(vol_ann,2),'atr_pct':round(atr_pct,2),
            'amp20_med':round(amp20,2),'bbw_pct':round(rank,1),
            'ma20_slope':round(slope20,2),'limitup_freq':lim}


def distance(f1,f2):
    """标准化特征距离（各维度按经验尺度归一）。"""
    scales={'vol_ann':30,'atr_pct':5,'amp20_med':20,'bbw_pct':100,'ma20_slope':10,'limitup_freq':10}
    if not f1 or not f2: return float('inf')
    s=0.0; cnt=0
    for k,sc in scales.items():
        if k in f1 and k in f2:
            s+=((f1[k]-f2[k])/sc)**2; cnt+=1
    return math.sqrt(s/cnt) if cnt else float('inf')


def load():
    """从独立文件加载全部模板（data/params/profiles/*.json）。"""
    out={'profiles':{}}
    try:
        os.makedirs(PDIR,exist_ok=True)
        for fn in os.listdir(PDIR):
            if not fn.endswith('.json'): continue
            pid=fn[:-5]
            try:
                out['profiles'][pid]=json.load(open(os.path.join(PDIR,fn),encoding='utf-8'))
            except Exception:
                pass
    except Exception:
        pass
    return out


def save(doc):
    """保存模板到独立文件 + 刷新索引。"""
    os.makedirs(PDIR,exist_ok=True)
    idx={'version':1,'updated':time.strftime('%Y-%m-%d %H:%M:%S'),'profiles':{}}
    for pid,p in (doc.get('profiles') or {}).items():
        fp=os.path.join(PDIR,pid+'.json')
        json.dump(p,open(fp,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
        idx['profiles'][pid]={'file':'profiles/'+pid+'.json','name':p.get('name'),
            'source':p.get('source'),'features':p.get('features'),
            'fit_score':p.get('backtest',{}).get('fit_score')}
    json.dump(idx,open(IDX,'w',encoding='utf-8'),ensure_ascii=False,indent=2)


def match(snaps, doc=None):
    doc=doc or load()
    f=features(snaps)
    best=None; bd=float('inf')
    for pid,p in (doc.get('profiles') or {}).items():
        d=distance(f,p.get('features') or {})
        if d<bd: bd=d; best=(pid,p)
    if best is None: return None,None,float('inf')
    return best[0],best[1],bd


def _eval_params(ind, params):
    """用给定参数评估波段信号的前向收益（真实回测核心）。

    返回 (score, n_signals)：score=买点后5日收益均值 - 卖点后5日收益均值（越高越好）。
    """
    from swing.swing_indicators import sma
    c=ind['close']; n=len(c)
    if n<100: return -1e9, 0
    # OBV周期参数化（银行股需用60过滤量噪音）
    obv_ma=int(params.get('obv_ma',30))
    ob=ind['obv']
    mo=sma(ob,obv_ma)
    bb_n=int(params.get('bb_n',20))
    bb=ind.get('bb_by_n',{}).get(bb_n, ind['bb'])
    # BB极值阈值按周期缩放：短周期BB波动小，用更宽松阈值
    bb_hi = 70 if bb_n<=6 else (80 if bb_n<=10 else 90)
    bb_lo = 30 if bb_n<=6 else (20 if bb_n<=10 else 10)
    # 滚动60日分位（短周期BB用绝对阈值无信号，改用相对分位）
    bb_rank=[None]*len(bb)
    for _i in range(60,len(bb)):
        if bb[_i] is None: continue
        _w=[x for x in bb[_i-60:_i+1] if x is not None]
        if _w: bb_rank[_i]=sum(1 for x in _w if x<=bb[_i])/len(_w)*100
    bbma_n=int(params.get('bbma_n',5))
    bbv=[x if x is not None else 0.0 for x in bb]
    bbm=sma(bbv,bbma_n)
    st=int(params.get('sell_t',3)); sh=int(params.get('sell_half',4)); sc=int(params.get('sell_clear',5))
    bt=int(params.get('buy_t',3)); bp=int(params.get('buy_probe',4)); bbld=int(params.get('buy_build',5))
    buy_rets=[]; sell_rets=[]
    for i in range(40,n-6):
        if bb[i] is None or bb[i-1] is None: continue
        # 简化打分（与_swing_signal同口径，参数化）
        ob_peak = ob[i]>ob[i-1] and ob[i-1]>ob[i-2] if i>=2 else False
        ob_trough = ob[i]<ob[i-1] and ob[i-1]<ob[i-2] if i>=2 else False
        ob_above = mo[i] is not None and ob[i]>mo[i]
        b1,b2,b3=(ind['bias'][x][i] for x in (6,12,24))
        w1,w2=ind['wr'][10][i],ind['wr'][6][i]
        r1,r2,r3=(ind['rsi'][x][i] for x in (6,12,24))
        macd,mp=ind['macd'][i],ind['macd'][i-1]
        sell=0; buy=0
        if ob_peak: sell+=2
        pos=0
        if w1 is not None and w2 is not None and abs(w1-w2)<=5 and w1<w2: pos+=1
        if b1 is not None and b2 is not None and b3 is not None and b1<b2 and b1<b3: pos+=1
        if r1 is not None and r2 is not None and r3 is not None and r1>r2 and r1>r3 and (r1-r2)<2: pos+=1
        sell+=min(2,pos)
        if ((bb[i]>=bb_hi or (bb_rank[i] is not None and bb_rank[i]>=95)) and bb[i]<bb[i-1]): sell+=1
        if macd>=0 and mp is not None and macd<mp: sell+=1
        if ob_trough: buy+=2
        pos=0
        if w1 is not None and w2 is not None and w1>w2: pos+=1
        if r1 is not None and r2 is not None and r3 is not None and r1<r2 and r1<r3 and (r2-r1)<2: pos+=1
        if b1 is not None and i>=1 and ind['bias'][6][i-1] is not None and b1>ind['bias'][6][i-1] and b2 is not None and b1>b2: pos+=1
        buy+=min(2,pos)
        if ((bb[i]<=bb_lo or (bb_rank[i] is not None and bb_rank[i]<=5)) and bb[i]>bb[i-1]): buy+=1
        if macd<=0 and mp is not None and macd>mp: buy+=1
        # 分级（参数化）
        r5=(c[min(i+5,n-1)]/c[i]-1)*100 if c[i]>0 else 0
        if sell>=sc: sell_rets.append(-r5)  # 卖后跌=正
        elif sell>=sh: sell_rets.append(-r5*0.5)
        elif sell>=st: pass  # 做T不评分
        if buy>=bbld: buy_rets.append(r5)
        elif buy>=bp: buy_rets.append(r5*0.5)
    if len(buy_rets)+len(sell_rets)<10: return -1e9, len(buy_rets)+len(sell_rets)
    # 目标：买点后涨、卖点后跌；用 trimmed mean 防极端
    def tmean(a):
        if not a: return 0.0
        s=sorted(a); k=max(1,len(s)//10)
        return sum(s[k:len(s)-k])/len(s[k:len(s)-k]) if len(s)>2*k else sum(s)/len(s)
    score=tmean(buy_rets)+tmean(sell_rets)
    return score, len(buy_rets)+len(sell_rets)


def fit(snaps, source='', name='', overrides=None, verbose=True):
    """网格搜索拟合最优参数（目标：波段信号前向5日收益最大化）。"""
    from swing.swing_indicators import compute
    # 支持单票(list[dict]) 或 多票(list[list[dict]])
    if snaps and isinstance(snaps[0], list):
        inds=[compute(s) for s in snaps if len(s)>=100]
    else:
        inds=[compute(snaps)]
    if not inds: return None
    # 预计算多周期BB（供bb_n参数搜索，避免重复计算）
    from swing.swing_indicators import compute as _comp
    for _ind in inds:
        _c=[s['close'] for s in _ind.get('_snaps',[])] if _ind.get('_snaps') else None
    ind=inds[0]
    c=ind['close']; n=len(c)
    if n<100: return None
    best=None; best_score=-1e9; best_ns=0
    # 搜索空间：分级阈值（订单量小，基于真实回测）
    sell_t_opts=[2,3]
    sell_half_opts=[3,4]
    sell_clear_opts=[4,5]
    buy_t_opts=[2,3]
    buy_probe_opts=[3,4]
    buy_build_opts=[4,5]
    bbma_opts=[3,5,8]
    obv_ma_opts=[10,30,60]
    bb_n_opts=[6,10,20]
    for bbn_period in bb_n_opts:
        for obvma in obv_ma_opts:
            for st in sell_t_opts:
                for sh in sell_half_opts:
                    if sh<=st: continue
                    for sc in sell_clear_opts:
                        if sc<=sh: continue
                        for bt in buy_t_opts:
                            for bp in buy_probe_opts:
                                if bp<=bt: continue
                                for bg in buy_build_opts:
                                    if bg<=bp: continue
                                    for bbn in bbma_opts:
                                        p=dict(DEFAULT_PARAMS)
                                        p.update({"sell_t":st,"sell_half":sh,"sell_clear":sc,
                                                  "buy_t":bt,"buy_probe":bp,"buy_build":bg,
                                                  "bbma_n":bbn,"obv_ma":obvma,"bb_n":bbn_period})
                                        scores=[]; nss=[]
                                        for _ind in inds:
                                            _s,_ns=_eval_params(_ind,p)
                                            if _s>-1e8: scores.append(_s); nss.append(_ns)
                                        score=sum(scores)/len(scores) if scores else -1e9
                                        ns=sum(nss)
                                        if score>best_score:
                                            best_score=score; best=p; best_ns=ns

    if best is None: return None
    prof={'name':name or '走势模板','source':source,
          'fitted_at':time.strftime('%Y-%m-%d %H:%M:%S'),
          'features':features(snaps),'params':best,
          'backtest':{'fit_score':round(best_score,3),'bars':n,'n_signals':best_ns}}
    if verbose:
        print('拟合完成',source or '(无来源)','得分%.3f'%best_score,'信号数',best_ns)
        print('  特征',prof['features'])
        print('  参数',{k:best[k] for k in ('sell_t','sell_half','sell_clear','buy_t','buy_probe','buy_build','bbma_n')})
    return prof


def register(profile, profile_id=None):
    doc=load()
    pid=profile_id or profile.get('source','CUSTOM').replace('.','_')
    doc.setdefault('profiles',{})[pid]=profile
    save(doc)
    return pid


if __name__=='__main__':
    import argparse,urllib.request
    ap=argparse.ArgumentParser()
    ap.add_argument('--fit',default='',help='拟合股票代码(如 sh603893)')
    ap.add_argument('--show',action='store_true')
    ap.add_argument('--match',default='',help='匹配股票代码')
    a=ap.parse_args()
    if a.fit:
        url='https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,2024-01-01,2026-11-21,700,qfq'%a.fit
        d=json.loads(urllib.request.urlopen(url,timeout=15).read().decode())
        rows=d['data'][a.fit].get('qfqday') or d['data'][a.fit].get('day')
        snaps=[{'date':r[0],'open':float(r[1]),'close':float(r[2]),
                'high':float(r[3]),'low':float(r[4]),'volume':float(r[5])} for r in rows]
        p=fit(snaps,source=a.fit,name='%s走势模板'%a.fit)
        if p:
            pid=register(p); print('已保存模板',pid)
    if a.match:
        url='https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,2024-01-01,2026-11-21,700,qfq'%a.match
        d=json.loads(urllib.request.urlopen(url,timeout=15).read().decode())
        rows=d['data'][a.match].get('qfqday') or d['data'][a.match].get('day')
        snaps=[{'date':r[0],'open':float(r[1]),'close':float(r[2]),
                'high':float(r[3]),'low':float(r[4]),'volume':float(r[5])} for r in rows]
        pid,p,dist=match(snaps)
        print('匹配模板',pid,'距离',round(dist,3))
        print('特征',features(snaps))
    if a.show or (not a.fit and not a.match):
        print(json.dumps(load(),ensure_ascii=False,indent=2)[:3000])
