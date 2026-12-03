# -*- coding: utf-8 -*-
"""大盘反转实时检测 + 微信通知（2026-11-29 用户任务2）。

每天用 kline_store 最新日K检测指数/ETF 放量长阳：
- 触发：连续下跌后（前5日<=-3% 或 收<MA20），当日涨>=2%、量>=20日均量*1.3、收盘位置>=70%
- 任意 2 个指数强确认 → 发微信「B反起点，仓位3~5成」
- 触发时同时挑选「超跌未涨停」的高弹性票（pos60<=-30%、当日涨3~9.5%未涨停、缩量），
  加入 push_latest.json 买入候选（供 auto_orders.py 生成 QMT 订单）

用法：
  python smalltools/market/market_reversal_notify.py --check        # 只检测不推
  python smalltools/market/market_reversal_notify.py --push         # 检测+推送+加候选
  python smalltools/market/market_reversal_notify.py --asof 2026-11-27 --dry-run
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import argparse, io, json, os, sys, time

# 2026-12-02：搬到 market/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = TOOLS
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
sys.path.insert(0,HERE)
from kline import kline_store as K 

OUT=os.path.join(ROOT,'data','_stats','market_reversal_notify.json')
IDX={'sh000001':'上证','sz399001':'深证','sh000688':'科创50','sz399006':'创业板',
     'sh000300':'沪深300','sh510300':'沪深300ETF','sh588000':'科创50ETF'}

def detect(snaps, asof=None):
    s=[x for x in snaps if float(x.get('close') or 0)>0 and (asof is None or str(x.get('date'))<=asof)]
    if len(s)<60: return None
    c=[float(x['close']) for x in s]; v=[float(x.get('volume') or 0) for x in s]
    h=[float(x['high']) for x in s]; l=[float(x['low']) for x in s]
    chg=(c[-1]/c[-2]-1)*100
    pre5=(c[-2]/c[-7]-1)*100
    ma20=sum(c[-21:-1])/20
    vr20=v[-1]/(sum(v[-21:-1])/20) if sum(v[-21:-1]) else 0
    pos=(c[-1]-l[-1])/(h[-1]-l[-1])*100 if h[-1]>l[-1] else 50
    down = pre5<=-3 or c[-2]<ma20
    ok = down and chg>=2 and vr20>=1.3 and pos>=70
    return {'date':str(s[-1]['date']),'chg':round(chg,2),'vr20':round(vr20,2),
            'close_pos':round(pos,0),'pre5':round(pre5,2),'reversal':bool(ok),
            'strong':bool(ok and chg>=5)}

def oversold_not_limitup(store, asof, max_n=5):
    """超跌未涨停高弹性：pos60<=-30%、当日涨3~9.5%、未涨停、缩量。"""
    out=[]
    for code,e in store.items():
        if code.startswith(('sh000','sz399','bj899','sh510','sz159')): continue
        s=[x for x in (e.get('snaps') or []) if float(x.get('close') or 0)>0 and str(x.get('date') or '')<=asof]
        if len(s)<90 or str(s[-1]['date'])!=asof: continue
        c=[float(x['close']) for x in s]; h=[float(x['high']) for x in s]
        v=[float(x.get('volume') or 0) for x in s]
        chg=(c[-1]/c[-2]-1)*100
        if not (3<=chg<=9.5): continue
        pos60=(c[-1]/max(h[-60:])-1)*100
        if pos60>-30: continue
        vr=(sum(v[-5:])/5)/(sum(v[-25:-5])/20) if sum(v[-25:-5]) else 0
        if vr>1.3: continue
        out.append({'code':code,'name':e.get('name') or code,'chg':round(chg,2),
                    'pos60':round(pos60,1),'vr5':round(vr,2),'price':c[-1]})
    out.sort(key=lambda x:(x['pos60'],-x['chg']))
    return out[:max_n]

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--asof',default=None)
    ap.add_argument('--check',action='store_true')
    ap.add_argument('--push',action='store_true')
    ap.add_argument('--add-candidates',action='store_true',help='把超跌未涨停票写入push_latest.json供_auto_orders生成QMT订单')
    ap.add_argument('--dry-run',action='store_true')
    args=ap.parse_args()
    st=K.load_store()
    asof=args.asof or max(str(x.get('date')) for e in st.values()
                          for x in (e.get('snaps') or []) if x.get('date'))
    sigs={}
    for code,name in IDX.items():
        e=st.get(code)
        if not e: continue
        r=detect(e.get('snaps') or [],asof)
        if r: sigs[name]=dict(r,code=code)
    nrev=sum(1 for r in sigs.values() if r['reversal'])
    nstrong=sum(1 for r in sigs.values() if r['strong'])
    picks=oversold_not_limitup(st,asof) if (nrev>=2 and not args.check) else []
    doc={'ts':time.time(),'asof':asof,'signals':sigs,'n_reversal':nrev,
         'n_strong':nstrong,'node':'B反起点' if nrev>=2 else '未确认',
         'position':'3~5成' if nrev>=2 else '维持原档',
         'oversold_picks':picks,'note':'放量长阳(涨>=2%+量>=1.3x20日均+收盘位置>=70%)+此前下跌；>=2指数确认=B反'}
    # 超跌未涨停票写入 push_latest.json（供 auto_orders.py → orders.json → QMT）
    added=[]
    if args.add_candidates and picks and not args.dry_run:
        try:
            pl=os.path.join(ROOT,'data','push_latest.json')
            d=json.load(io.open(pl,encoding='utf-8'))
            rows=d.setdefault('items',{}).setdefault('picks',{}).setdefault('rows',[])
            have={str(r[1]).replace('sh','').replace('sz','') for r in rows if isinstance(r,list) and len(r)>1}
            for p in picks:
                bare=p['code'].replace('sh','').replace('sz','')
                if bare in have: continue
                px=p['price']
                row=[p['name'],bare,'B反超跌','—','短线',
                     'B反起点超跌未涨停(pos60%.0f%%,涨%.1f%%未封板)'%(p['pos60'],p['chg']),
                     '—','—','—','—','+%.1f%%'%p['chg'],
                     '%.3f/%.3f/%.3f'%(px,px,px),'%.3f/%.3f/%.3f'%(px,px,px),
                     'B反高弹性','—','%.1f%%'%p['pos60'],'超跌未涨停','B反超跌','短线']
                rows.append(row); added.append(bare)
            d['asof']=asof; d['generated_at']=time.strftime('%Y-%m-%d %H:%M:%S')
            json.dump(d,io.open(pl,'w',encoding='utf-8'),ensure_ascii=False,indent=1)
            print('已写入push_latest候选',added)
        except Exception as ex:
            print('写候选失败',repr(ex))
    doc['added_candidates']=added
    json.dump(doc,io.open(OUT,'w',encoding='utf-8'),ensure_ascii=False,indent=1)
    print('=== 大盘反转检测',asof,'===')
    for name,r in sigs.items():
        print(' %-10s %s 涨%+6.2f%% 量比%.2f 收位%.0f%% %s'%(
            name,r['date'],r['chg'],r['vr20'],r['close_pos'],
            '强反转' if r['strong'] else ('反转' if r['reversal'] else '-')))
    print('确认',nrev,'个/强',nstrong,'个 | 节点',doc['node'],'| 仓位',doc['position'])
    print('超跌未涨停候选',len(picks),[(p['code'],p['name'],p['chg'],p['pos60']) for p in picks])
    if args.push and nrev>=2 and not args.dry_run:
        try:
            sys.path.insert(0,HERE)
            from publish_candidates import load_notify_cfg,_push_wechat
            title='🚀 大盘B反起点确认 %s（%d指数放量长阳）'%(asof,nrev)
            lines=['节点：A杀后B反起点 | 建议仓位 3~5成（首笔≤3成，三天不新低加至5成，不追长阳上沿）','']
            for name,r in sorted(sigs.items(),key=lambda x:-x[1]['chg']):
                if r['reversal']: lines.append('%s %+.2f%% 量比%.2f %s'%(name,r['chg'],r['vr20'],'⭐强' if r['strong'] else ''))
            if picks:
                lines+=['','超跌未涨停高弹性（pos60≤-30%且涨3~9.5%未封板）：']
                for p in picks: lines.append(' • %s %s %+.2f%% pos60%.1f%%'%(p['code'],p['name'],p['chg'],p['pos60']))
            ok=_push_wechat(title,'\n'.join(lines),load_notify_cfg())
            print('推送结果',ok)
        except Exception as ex:
            print('推送失败',repr(ex))
    elif args.push and args.dry_run:
        print('[dry-run] 不实际推送')
    print('OUT=',OUT)

if __name__=='__main__': main()
