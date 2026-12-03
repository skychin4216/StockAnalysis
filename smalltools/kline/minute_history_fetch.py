# -*- coding: utf-8 -*-
"""批量补拉历史分时（腾讯 minute/query 可回溯至 2019）→ minute_history/ 归档。

用户要求：股票备选池 + 龙头 都要有分时历史，用于时段画像/做T回测。
数据源：https://web.ifzq.gtimg.cn/appstock/app/minute/query?code=XXX&date=YYYY-MM-DD
       返回 [HHMM, price, cum_vol, cum_amt]，每分钟一点，全天240根。
用法：
  python smalltools/kline/minute_history_fetch.py --days 20 --codes 30   # 试跑
  python smalltools/kline/minute_history_fetch.py --days 60 --codes 0    # 全池+龙头
"""
from __future__ import print_function
import os, sys, json, time, datetime, argparse
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE=os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0,HERE)
ROOT=os.path.dirname(HERE)
HIST=os.path.join(ROOT,'data','minute_history')
BRIDGE=os.path.join(ROOT,'data','_qmt_bridge')


def qmt_code(code):
    c=str(code or '').upper()
    if '.' in c: return c
    b=''.join(ch for ch in c if ch.isdigit())[-6:]
    if c.startswith('SH'): return b+'.SH'
    if c.startswith('SZ'): return b+'.SZ'
    return b+('.SH' if b.startswith(('6','9')) else '.SZ')


def tx_code(full):
    """600905.SH -> sh600905"""
    n,m=full.split('.')
    return m.lower()+n


def fetch_one(full, date):
    import urllib.request
    url='https://web.ifzq.gtimg.cn/appstock/app/minute/query?code=%s&date=%s'%(tx_code(full),date)
    try:
        r=urllib.request.urlopen(url,timeout=8).read().decode('utf-8','ignore')
        d=json.loads(r)
        node=(d.get('data') or {}).get(tx_code(full)) or {}
        rows=(node.get('data') or {}).get('data') or []
        if not rows: return []
        out=[]
        prev_vol=0.0
        for x in rows:
            if len(x)<3: continue
            t=str(x[0]).zfill(4)
            try: hh=int(t[:2])*100+int(t[2:])
            except Exception: continue
            # 2026-11-27：腾讯限流/异常时 rows 结构不同（时间全0000、x[1]是分钟序号
            # 而非价格）→ 严格校验，否则会污染时段画像（实测算出振幅800%）。
            if not (930<=hh<=1500): continue
            try: px=float(x[1]); cv=float(x[2])
            except Exception: continue
            if px<=0 or px>100000: continue
            out.append({'t':date.replace('-','')+t+'00','c':px,'o':px,'h':px,'l':px,
                        'v':max(0.0,cv-prev_vol)})
            prev_vol=cv
        if len(out)<100: return []
        # 价格量级校验：与当日 kline_store 收盘价相差>50% 视为脏数据
        try:
            import statistics as _st
            st=json.load(open(os.path.join(ROOT,'data','kline_store.json'),encoding='utf-8'))
            bare=''.join(ch for ch in full if ch.isdigit())[-6:]
            k=('sh' if bare.startswith(('6','9')) else 'sz')+bare
            sn=[s for s in (st.get(k,{}).get('snaps') or []) if s.get('date')==date]
            if sn and sn[0].get('close'):
                ref=float(sn[0]['close'])
                med=_st.median([b['c'] for b in out])
                if ref>0 and abs(med/ref-1)>0.5: return []
        except Exception:
            pass
        return out
    except Exception:
        return []


def trading_days(n):
    """从指数日线取真实交易日（避免把未来/节假日当交易日；腾讯对非交易日会
    静默返回上一交易日数据，若不校验会污染时段画像）。"""
    ds=[]
    try:
        st=json.load(open(os.path.join(ROOT,'data','kline_store.json'),encoding='utf-8'))
        for k in ('sh000001','sz399001','sh000300'):
            sn=(st.get(k,{}).get('snaps') or [])
            if sn:
                ds=[s['date'] for s in sn if s.get('date') and
                    s['date']<datetime.date.today().strftime('%Y-%m-%d')]
                break
    except Exception:
        pass
    if not ds:
        d=datetime.date.today()-datetime.timedelta(days=1)
        while len(ds)<n:
            if d.weekday()<5: ds.append(d.strftime('%Y-%m-%d'))
            d-=datetime.timedelta(days=1)
        ds=ds[::-1]
    return ds[-n:]


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--days',type=int,default=20)
    ap.add_argument('--codes',type=int,default=30,help='0=全池+龙头')
    a=ap.parse_args()
    codes=[]
    try:
        pool=json.load(open(os.path.join(BRIDGE,'pool_export.json'),encoding='utf-8'))
        codes+=list(pool.get('codes') or [])
    except Exception: pass
    try:
        from resonance.resonance_pool import USER_LEADERS
        codes+=[qmt_code(c) for c in USER_LEADERS]
    except Exception: pass
    # 持仓优先
    pos=[]
    try:
        d=json.load(open(os.path.join(BRIDGE,'positions_export.json'),encoding='utf-8'))
        for p in (d.get('positions') or []):
            c=''.join(ch for ch in str(p.get('code') or p.get('stock_code') or '') if ch.isdigit())[-6:]
            if len(c)==6: pos.append(qmt_code(c))
    except Exception: pass
    codes=sorted(set(pos+codes))
    if a.codes>0: codes=codes[:a.codes]
    days=trading_days(a.days)
    print('补拉 %d 只 × %d 交易日 -> %s'%(len(codes),len(days),HIST),flush=True)
    os.makedirs(HIST,exist_ok=True)
    total=0
    for di,date in enumerate(days):
        fp=os.path.join(HIST,date.replace('-','')+'.json')
        doc={'date':date,'ts':time.time(),'bars':{}}
        if os.path.exists(fp):
            try: doc=json.load(open(fp,encoding='utf-8'))
            except Exception: pass
        bars=doc.get('bars') or {}
        added=0
        for code in codes:
            if code in bars and len(bars[code])>=200: continue   # 已有完整日
            seq=fetch_one(code,date)
            if len(seq)>=100:
                bars[code]=seq; added+=1
        doc['bars']=bars
        json.dump(doc,open(fp,'w',encoding='utf-8'),ensure_ascii=False)
        total+=added
        print('  %s 新增 %d 只 (共%d)'%(date,added,len(bars)),flush=True)
        time.sleep(0.15)
    print('完成 新增票日 %d'%total)

if __name__=='__main__': main()
