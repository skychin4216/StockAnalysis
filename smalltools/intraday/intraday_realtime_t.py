# -*- coding: utf-8 -*-
"""盘中实时动态做T（2026-11-27 用户定稿）：替代盘前静态挂单。

用户口径：股票盘中变化很大，必须根据【实时量能 + 实时趋势】决策；
并叠加「每票时段经验」（某票 10:00 / 13:30 拉起概率大等，session_profile.py）。

三层信号（全部只用已发生的分钟K，严格无未来函数）：
  A. 实时量能：当前5分钟量 / 前20分钟均量（放量>1.5 / 缩量<0.7）、累计量比
  B. 实时趋势：VWAP斜率(近10分钟)、价格相对VWAP偏离、5分钟动量、是否上穿/下穿VWAP
  C. 时段经验：当前30分钟段在历史画像里是「低点高发段」还是「高点高发段」、
               该段「拉起概率」是否>=60%，置信度>=30才启用（样本不足时不用）

决策：
  正T(BUY) = 低位(VWAP下方) + 缩量企稳/放量下杀衰竭 + 当前段是低点高发段或拉起概率高
  反T(RTS) = 高位(VWAP上方) + 放量滞涨/上冲乏力 + 当前段是高点高发段
  尾盘(>=14:30) 一律平T仓，不留隔夜

输出 dict: action/reason/confidence/seg/vwap/dev/vol_ratio/trend/buy_px/sell_px/session_hint
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import json, os, sys, statistics, time
HERE=TOOLS; TOOLS=os.path.dirname(HERE)
sys.path.insert(0,HERE); sys.path.insert(0,TOOLS)
ROOT=os.path.dirname(TOOLS)
from intraday.intraday_t_signal import load_minute
from signals.session_profile import load as load_profile, seg_of


def _vwap(bars):
    tv=sv=0.0
    for b in bars:
        p=float(b.get('c') or 0); v=float(b.get('v') or 0)
        tv+=p*v; sv+=v
    return tv/sv if sv>0 else (bars[-1].get('c') if bars else 0)


def analyze(code, last_price=None, now_hhmm=None, snaps=None, index_snaps=None):
    """实时做T决策。code 任意格式；bars 来自 QMT minute_export.json。

    2026-11-27：先过 _t_direction_gate 的【大盘+个股走势方向闸】（用户定稿，
    三份手册口径），不允许或方向确定后，实时量能/趋势只用于「扣扳机」与微调，
    不再自行决定方向。"""
    from t.t_direction_gate import direction as _dir
    from qmt import qmt_minute_reader as _MR
    empty={'action':'HOLD','reason':'','confidence':0}
    # 2026-12-28：QMT 1m 统一入口（minute_history → minute_export），并传给方向闸扣扳机
    _mb = _MR.load_day_bars(code, min_bars=20)
    bars = _mb['bars'] or load_minute(code)
    _minute_src = _mb['src'] or ('minute_export' if bars else '')
    _gate = {}
    if snaps:
        _gate = _dir(snaps[-120:], index_snaps, minute_bars=bars,
                     now_hhmm=now_hhmm, code=code)
        if not _gate.get('allow'):
            return dict(empty, reason='方向闸: '+str(_gate.get('reason') or ''),
                        confidence=0, direction_gate=_gate, minute_src=_minute_src)

    if not bars or len(bars)<20:
        return dict(empty,reason='分时数据不足(<20根)')
    cs=[float(b.get('c') or 0) for b in bars]
    vs=[float(b.get('v') or 0) for b in bars]
    cur=float(last_price or cs[-1])
    vwap=_vwap(bars)
    if vwap<=0: return dict(empty,reason='VWAP无效')
    dev=(cur/vwap-1)*100
    # A. 实时量能
    v5=sum(vs[-5:])/5 if len(vs)>=5 else 0
    v20=sum(vs[-25:-5])/20 if len(vs)>=25 else (sum(vs[:-5])/max(1,len(vs)-5))
    vr=v5/v20 if v20>0 else 1.0
    # B. 实时趋势
    vw_prev=_vwap(bars[:-10]) if len(bars)>=30 else vwap
    slope=(vwap/vw_prev-1)*100 if vw_prev>0 else 0
    mom5=(cs[-1]/cs[-6]-1)*100 if len(cs)>=6 else 0
    # 上穿/下穿 VWAP（前一根在下方/上方，当前越过去）
    prev=cs[-2] if len(cs)>=2 else cur
    cross_up = prev<=vw_prev and cur>vwap
    cross_dn = prev>=vw_prev and cur<vwap
    # C. 时段经验
    t = now_hhmm or int(time.strftime('%H%M'))
    seg = seg_of(str(t).zfill(4))
    prof = load_profile(code)
    conf = int(prof.get('confidence') or 0)
    low_seg = int(prof.get('best_low_seg') or -1)
    high_seg = int(prof.get('best_high_seg') or -1)
    pull_pct = (prof.get('pull_pct') or [0]*8)[seg] if prof else 0
    low_pct = (prof.get('low_pct') or [0]*8)[seg] if prof else 0
    high_pct = (prof.get('high_pct') or [0]*8)[seg] if prof else 0
    hint = ''
    if conf>=30:
        hint = '段%d经验:低点%.0f%%/高点%.0f%%/拉起%.0f%%(置信%d)'%(
            seg,low_pct,high_pct,pull_pct,conf)
    # 尾盘平仓
    if t>=1430:
        return dict(empty,reason='尾盘≥14:30 平T仓不留隔夜',confidence=90,
                    seg=seg,vwap=round(vwap,3),dev=round(dev,2),vol_ratio=round(vr,2),
                    trend=round(slope,3),session_hint=hint)
    # 方向闸偏好（用户定稿：大盘跌+个股向上→反T，大盘涨+个股向上→正T）
    _prefer=_gate.get('prefer')
    score=0; bd=[]
    if _prefer: bd.append('方向闸:%s(%s)'%(_prefer,_gate.get('reason','')))
    # 正T：低位 + 缩量企稳 + 动量转正
    if dev<=-0.4: score+=2; bd.append('VWAP下方%.2f%%'%dev)
    if vr<0.7: score+=2; bd.append('缩量%.2f(抛压衰竭)'%vr)
    elif vr>1.5 and mom5<0: score+=1; bd.append('放量下杀%.2f'%vr)
    if slope>0 or cross_up: score+=2; bd.append('VWAP上行/上穿')
    if mom5>0.2: score+=1; bd.append('5分钟动量+%.2f%%'%mom5)
    if conf>=30 and (seg==low_seg or pull_pct>=60):
        score+=2; bd.append('时段经验利多(段%d)'%seg)
    # 反T：高位 + 放量滞涨
    rscore=0; rd=[]
    if dev>=0.4: rscore+=2; rd.append('VWAP上方%.2f%%'%dev)
    if vr>1.5 and mom5<0.1: rscore+=2; rd.append('放量滞涨%.2f'%vr)
    if slope<0 or cross_dn: rscore+=2; rd.append('VWAP下行/下穿')
    if mom5<-0.2: rscore+=1; rd.append('5分钟动量%.2f%%'%mom5)
    if conf>=30 and seg==high_seg: rscore+=2; rd.append('时段经验高点段%d'%seg)
    if _prefer=='BUY': score+=3
    elif _prefer=='RTS': rscore+=3
    base={'seg':seg,'vwap':round(vwap,3),'dev':round(dev,2),
          'direction_gate':_gate,'minute_src':_minute_src,
          'vol_ratio':round(vr,2),'trend':round(slope,3),'mom5':round(mom5,2),
          'session_hint':hint,'score_buy':score,'score_sell':rscore}
    if score>=5 and score>rscore:
        return dict(base,action='BUY',reason='实时正T: '+' + '.join(bd),
                    confidence=min(95,50+score*6),
                    buy_px=round(cur,2),sell_px=round(vwap*(1+0.006),2))
    if rscore>=5 and rscore>score:
        return dict(base,action='RTS',reason='实时反T: '+' + '.join(rd),
                    confidence=min(95,50+rscore*6),
                    sell_px=round(cur,2),buy_px=round(vwap*(1-0.006),2))
    return dict(base,action='HOLD',confidence=20,
                reason='实时中性(买%d/卖%d): %s'%(score,rscore,'; '.join(bd+rd)))


if __name__=='__main__':
    codes=sys.argv[1:] or ['000001.SZ','600188.SH']
    for c in codes:
        r=analyze(c)
        print(c,r.get('action'),r.get('reason'),'| 段',r.get('seg'),
              '量比',r.get('vol_ratio'),'偏离',r.get('dev'),'经验',r.get('session_hint'))
