# -*- coding: utf-8 -*-
"""ABC 浪识别（2026-11-20）—— 基于 ZigZag 摆动点的波段划分 + 买卖点。

用户口径：识别 A浪/B浪/C浪什么时候开始，拿到完美买点和卖点；暴跌启动立刻清仓。
算法：用百分比阈值 ZigZag 找摆动高低点；三连摆动 (高→低→高→低) 构成 ABC 调整浪：
  A浪 = 高点→第一个低点（主跌）
  B浪 = 第一个低点→反弹高点（反弹诱多）
  C浪 = 反弹高点→更低点（主跌末端=买点）
输出：
  waves(idx_snaps, pct=5.0) -> [{wave:'A|B|C', start, end, start_px, end_px, chg_pct}]
  signal(idx_snaps) -> {action:'CLEAR|BUY|HOLD', wave, reason}
统计依据：crash_circuit_bt.json（熔断清仓回撤-20.8%→-2.3%）。
"""
from __future__ import print_function
import sys
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

def zigzag(snaps, pct=5.0):
    """返回摆动点 [(idx, 'H'/'L', price)]，按阈值过滤反向波动。"""
    if len(snaps) < 3: return []
    pts=[]; ext_i=0; ext=snaps[0]['close']; direction=0
    # 先确定初始方向：找第一个显著离开起点的方向
    for i,s in enumerate(snaps):
        c=s['close']; chg=(c/ext-1)*100 if ext>0 else 0
        if chg>=pct: direction=1; break
        if chg<=-pct: direction=-1; break
        if c>ext: ext=c; ext_i=i
        elif c<ext: ext=c; ext_i=i
    for i,s in enumerate(snaps):
        c=s['close']
        if direction>=0 and c>=ext:
            ext=c; ext_i=i; continue
        if direction<=0 and c<=ext:
            ext=c; ext_i=i; continue
        # 到这里：方向与当前运动相反
        chg=(c/ext-1)*100 if ext>0 else 0
        if direction>=0 and chg<=-pct:
            pts.append((ext_i,'H',ext)); direction=-1; ext=c; ext_i=i
        elif direction<=0 and chg>=pct:
            pts.append((ext_i,'L',ext)); direction=1; ext=c; ext_i=i
    return pts

def waves(snaps, pct=5.0):
    pts=zigzag(snaps,pct)
    out=[]
    # 找 高-低-高-低 四摆构成 ABC
    for i in range(len(pts)-3):
        p0,p1,p2,p3=pts[i:i+4]
        if p0[1]=='H' and p1[1]=='L' and p2[1]=='H' and p3[1]=='L':
            for w,a,b in [('A',p0,p1),('B',p1,p2),('C',p2,p3)]:
                chg=(b[2]/a[2]-1)*100
                out.append({'wave':w,'start':snaps[a[0]]['date'],'end':snaps[b[0]]['date'],
                            'start_px':round(a[2],2),'end_px':round(b[2],2),
                            'chg_pct':round(chg,2)})
    return out

def signal(snaps, pct=5.0, fresh_days=3):
    """当前阶段清仓/买入（2026-11-20 修：优先判当前下跌→CLEAR，再判C浪末端新鲜→BUY）。"""
    pts=zigzag(snaps,pct)
    ws=waves(snaps,pct)
    if not ws: return {'action':'HOLD','wave':None,'reason':'无ABC形态','fresh':False}
    last_c=next((w['end'] for w in reversed(ws) if w['wave']=='C'), None)
    days_after=0
    if last_c:
        idxs=[i for i,s in enumerate(snaps) if s['date']>=last_c]
        days_after=(len(idxs)-1) if idxs else 0
    fresh=last_c is not None and 0<=days_after<=fresh_days
    # ① 当前处于下跌通道（最后摆动是高点，现价已跌破> pct）→ 清仓（无论A浪C浪）
    if pts and pts[-1][1]=='H':
        last_h_px=pts[-1][2]
        if snaps[-1]['close'] < last_h_px*(1-pct/100.0):
            return {'action':'CLEAR','wave':'A/C','reason':'高点%.0f后跌>%.1f%%,清仓'%(last_h_px,pct),'fresh':True}
    # ② C浪末端新鲜买点
    last_c_wave=next((w for w in reversed(ws) if w['wave']=='C'), None)
    if last_c_wave and last_c_wave['chg_pct']<=-pct and fresh:
        return {'action':'BUY','wave':'C','reason':'C浪末端买点:'+last_c_wave['end']+'(+%d日)'%days_after,'fresh':True}
    if last_c_wave and last_c_wave['chg_pct']<=-pct and not fresh:
        return {'action':'HOLD','wave':'C','reason':'C浪末端已过(%d日>%d),不追'%(days_after,fresh_days),'fresh':False}
    return {'action':'HOLD','wave':'C','reason':'持有观察','fresh':fresh}


if __name__=='__main__':
    import json,os,sys
    ROOT=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0,os.path.dirname(os.path.abspath(__file__)))
    from kline import kline_store as K 
    store=K.load_store()
    for code in ['sh000688','sz399006']:
        snaps=[s for s in (store[code].get('snaps') or []) if s.get('close') and s['date']>='2026-05-01']
        print('====',code,'摆动点:',zigzag(snaps,5.0)[-8:])
        print('ABC浪:',json.dumps(waves(snaps,5.0)[-6:],ensure_ascii=False))
        print('当前信号:',signal(snaps,5.0))
