# coding:utf-8
"""QMT [see docs/QMT_manual] Python [see docs/QMT_manual]2026-11-18[see docs/QMT_manual]

[see docs/QMT_manual]
  1. QMT [see docs/QMT_manual] -> [see docs/QMT_manual] -> Python [see docs/QMT_manual] -> [see docs/QMT_manual] -> [see docs/QMT_manual]
  2.  init() [see docs/QMT_manual] ACCOUNT_ID [see docs/QMT_manual]
  3. [see docs/QMT_manual]/[see docs/QMT_manual]PC exe[[see docs/QMT_manual]][see docs/QMT_manual] data/_qmt_bridge/orders.json
     [see docs/QMT_manual] run_time  CHECK_INTERVAL_SEC [see docs/QMT_manual] -> passorder -> [see docs/QMT_manual] fills.json

[see docs/QMT_manual]
  - [see docs/QMT_manual] orders.json[see docs/QMT_manual] PC [see docs/QMT_manual] UI/[see docs/QMT_manual]QMT [see docs/QMT_manual]
  - prType=11[see docs/QMT_manual]quickTrade=2[see docs/QMT_manual] 2[see docs/QMT_manual] 0/1 [see docs/QMT_manual]
  - [see docs/QMT_manual] PC [see docs/QMT_manual]main_board_only[see docs/QMT_manual]
"""
import json
import os
import time
import hashlib
import hmac

# [see docs/QMT_manual] [see docs/QMT_manual] UI [see docs/QMT_manual] QMT [see docs/QMT_manual] [see docs/QMT_manual]
ACCOUNT_ID = '910900002205'           # [see docs/QMT_manual]2026-11-19 [see docs/QMT_manual]
STRATEGY_NAME = 'StockAnalysisResonance'
# 2026-11-20[see docs/QMT_manual] remark->order_id[see docs/QMT_manual] order_callback [see docs/QMT_manual]
ORDER_ID_MAP = {}
CHECK_INTERVAL_SEC = 10
MAX_ORDER_AMOUNT = 30000.0
MAIN_BOARD_ONLY = True
# 2026-11-19BRIDGE_DIR [see docs/QMT_manual] _bridge_dir[see docs/QMT_manual]
# RECORDED_REPO = [see docs/QMT_manual]
RECORDED_REPO = r'E:\Android\StockAnalysis'

# QMT [see docs/QMT_manual]ContextInfo [see docs/QMT_manual]


def _bridge_dir():
    """[see docs/QMT_manual] PC [see docs/QMT_manual] data/_qmt_bridge2026-11-19[see docs/QMT_manual]

    [see docs/QMT_manual] QMT  __file__ [see docs/QMT_manual] QMT [see docs/QMT_manual]
    D:\\StockAnalysis [see docs/QMT_manual]/[see docs/QMT_manual] data\\_qmt_bridge [see docs/QMT_manual]
       [see docs/QMT_manual] STOCKANALYSIS_ROOT
       RECORDED_REPO[see docs/QMT_manual]
       [see docs/QMT_manual] X:\\Android\\StockAnalysis
       [see docs/QMT_manual] StockAnalysis
    [see docs/QMT_manual] RECORDED_REPOinit [see docs/QMT_manual]
    """
    import os
    sub = os.path.join('data', '_qmt_bridge')

    def ok(root):
        return bool(root) and os.path.isdir(os.path.join(root, sub))

    cands = [os.environ.get('STOCKANALYSIS_ROOT', ''), RECORDED_REPO]
    # [see docs/QMT_manual]Windows[see docs/QMT_manual] X:\Android\StockAnalysis
    try:
        import string
        for letter in string.ascii_uppercase:
            drive = letter + ':\\'
            if not os.path.isdir(drive):
                continue
            cands.append(os.path.join(drive, 'Android', 'StockAnalysis'))
        for letter in string.ascii_uppercase:
            drive = letter + ':\\'
            if os.path.isdir(drive):
                cands.append(os.path.join(drive, 'StockAnalysis'))
    except Exception:
        pass
    for root in cands:
        if ok(root):
            return os.path.join(root, sub)
    return os.path.join(RECORDED_REPO, sub)


def _is_main_board(code):
    """600/601/603/605.SH + 000/001/002/003.SZ[see docs/QMT_manual]/[see docs/QMT_manual]/[see docs/QMT_manual]"""
    if '.' not in code:
        return False
    num, mkt = code.split('.')
    return (mkt == 'SH' and num[:3] in ('600', '601', '603', '605')) or \
           (mkt == 'SZ' and num[:3] in ('000', '001', '002', '003'))


def _log(action, **kw):
    """[see docs/QMT_manual]2026-11-20[see docs/QMT_manual]QMT [see docs/QMT_manual]/[see docs/QMT_manual]/[see docs/QMT_manual]/[see docs/QMT_manual]"""
    try:
        parts = ["[StockAnalysis][%s]" % action]
        for k, v in kw.items():
            parts.append("%s=%s" % (k, v))
        print(" ".join(parts))
    except Exception:
        pass


def _append_fill(rec):
    """[see docs/QMT_manual]/[see docs/QMT_manual] fills.json[see docs/QMT_manual] PC GUI [see docs/QMT_manual]"""
    path = os.path.join(_bridge_dir(), 'fills.json')
    try:
        with open(path, 'r', encoding='utf-8') as f:
            d = json.load(f)
    except Exception:
        d = {'fills': []}
    rec = dict(rec)
    rec['ts_epoch'] = time.time()
    rec['ts'] = time.strftime('%Y-%m-%d %H:%M:%S')
    d.setdefault('fills', []).append(rec)
    d['fills'] = d['fills'][-500:]
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _export_market_data(ContextInfo):
    """ QMT [see docs/QMT_manual]2026-11-20[see docs/QMT_manual] exe/PC [see docs/QMT_manual]

     Python  xtquant [see docs/QMT_manual] QMT [see docs/QMT_manual] -> [see docs/QMT_manual]
     ContextInfo.get_full_tick[see docs/QMT_manual]get_market_data_ex [see docs/QMT_manual]K[see docs/QMT_manual]
    [see docs/QMT_manual] data/_qmt_bridge/market_snapshot.json{ts,time,source,index_*,stock_*}
    [see docs/QMT_manual] 10 [see docs/QMT_manual] QMT [see docs/QMT_manual]
    """
    now = time.time()
    if getattr(ContextInfo, '_last_export', 0) and now - ContextInfo._last_export < 10:
        return
    ContextInfo._last_export = now
    try:
        d = {'ts': now, 'time': time.strftime('%Y-%m-%d %H:%M:%S'), 'source': 'QMT'}
        #  [see docs/QMT_manual] + [see docs/QMT_manual]
        syms = ['000001.SH', '399001.SZ', '000300.SH', '399006.SZ', '600000.SH']
        try:
            ticks = ContextInfo.get_full_tick(syms)
            for sym in syms:
                t = (ticks or {}).get(sym)
                if not t:
                    continue
                key = sym.split('.')[0]
                rec = {'last': float(t.get('lastPrice') or 0),
                       'open': float(t.get('open') or 0),
                       'high': float(t.get('high') or 0),
                       'low': float(t.get('low') or 0),
                       'pre_close': float(t.get('lastClose') or 0),
                       'volume': float(t.get('volume') or 0),
                       'time': t.get('time', '')}
                _stock_syms = ('600000', '000001SZ')  # [see docs/QMT_manual] index_
                d[('stock_' if (sym in ('600000.SH',)) else 'index_') + key] = rec
        except Exception:
            pass
        #  K[see docs/QMT_manual]2[see docs/QMT_manual]
        try:
            data = ContextInfo.get_market_data_ex(
                field_list=['close', 'open', 'high', 'low', 'volume'],
                stock_list=['000001.SH'], period='1d', count=2,
                dividend_type='none', subscribe=True)
            df = (data or {}).get('000001.SH')
            if df is not None and len(df) > 0:
                d['sh_daily'] = {'date': str(list(df.index)[-1]),
                                 'close': float(df['close'].iloc[-1])}
        except Exception:
            pass
        path = os.path.join(_bridge_dir(), 'market_snapshot.json')
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, path)
        # [see docs/QMT_manual]10[see docs/QMT_manual] QMT [see docs/QMT_manual]
        _idx = d.get('index_000001') or {}
        if _idx.get('last'):
            print('[StockAnalysis] market_snapshot OK sh=%.2f @%s' % (_idx['last'], d['time']))
        # 2026-11-21 [see docs/QMT_manual] PC [see docs/QMT_manual](pool_export.json)[see docs/QMT_manual]K
        try:
            _pp = os.path.join(_bridge_dir(), 'pool_export.json')
            with open(_pp, "r", encoding="utf-8") as _f:
                _pool = json.load(_f)
            _codes = _pool.get("codes") or []
            # [see docs/QMT_manual] BATCH=8 [see docs/QMT_manual]66[see docs/QMT_manual]120[see docs/QMT_manual]QMT
            _idx = int(getattr(ContextInfo, "_kline_cursor", 0))
            _batch = _codes[_idx:_idx+8]
            if not _batch and _codes:
                _idx = 0; _batch = _codes[:8]
            ContextInfo._kline_cursor = (_idx + 8) % max(1, len(_codes))
            _kl = {}
            for _c in _batch:
                _d = ContextInfo.get_market_data_ex(
                    field_list=['close','open','high','low','volume'],
                    stock_list=[_c], period="1d", count=120,
                    dividend_type="none", subscribe=False)
                _df = (_d or {}).get(_c)
                if _df is not None and len(_df) > 0:
                    _kl[_c] = [{"date": str(_ix), "close": float(_r["close"]),
                                "open": float(_r["open"]), "high": float(_r["high"]),
                                "low": float(_r["low"]), "volume": float(_r["volume"])}
                               for _ix, _r in _df.iterrows()]
            # [see docs/QMT_manual]8
            _kp = os.path.join(_bridge_dir(), 'kline_export.json')
            _all = {}
            try:
                with open(_kp,"r",encoding="utf-8") as _f:
                    _all = (json.load(_f).get("bars") or {})
            except Exception:
                pass
            _all.update(_kl)
            if _all:
                _tmp = _kp + ".tmp"
                with open(_tmp, "w", encoding="utf-8") as _f:
                    json.dump({"ts": now, "bars": _all}, _f, ensure_ascii=False)
                os.replace(_tmp, _kp)
                _log("KLINE_EXPORT", batch=len(_kl), total=len(_all), cursor=ContextInfo._kline_cursor)
        except Exception as _e:
            _log("KLINE_EXPORT_FAIL", err=str(_e)[:120])
    except Exception as _e:
        _log("KLINE_EXPORT_OUTER_FAIL", err=str(_e)[:120])


def init(ContextInfo):
    ContextInfo.accid = ACCOUNT_ID
    if ACCOUNT_ID:
        ContextInfo.set_account(ACCOUNT_ID)
    ContextInfo.bridge_dir = _bridge_dir()
    ContextInfo.processed = set()      # [see docs/QMT_manual]
    ContextInfo.token = ''
    if not os.path.isdir(ContextInfo.bridge_dir):
        print('[StockAnalysis] [X] [see docs/QMT_manual]', ContextInfo.bridge_dir,
              '-> [see docs/QMT_manual] PC [see docs/QMT_manual] data/_qmt_bridge[see docs/QMT_manual] STOCKANALYSIS_ROOT=[see docs/QMT_manual]')
        return
    # 2026-11-20 [see docs/QMT_manual]run_time [see docs/QMT_manual]4[see docs/QMT_manual]('SH')[see docs/QMT_manual]3[see docs/QMT_manual]QMT[see docs/QMT_manual]
    # [see docs/QMT_manual]
    try:
        ContextInfo.run_time('resonance_poll', '{}nSecond'.format(max(1, CHECK_INTERVAL_SEC)),
                             '2020-01-01 00:00:00', 'SH')
    except Exception:
        # [see docs/QMT_manual]3[see docs/QMT_manual]QMT
        ContextInfo.run_time('resonance_poll', '{}nSecond'.format(max(1, CHECK_INTERVAL_SEC)),
                             '2020-01-01 00:00:00')
    # 2026-11-20 [see docs/QMT_manual] handlebar [see docs/QMT_manual]
    period = getattr(ContextInfo, 'period', None) or getattr(ContextInfo, 'cycle', None) or ''
    _log('INIT', account=ACCOUNT_ID, bridge=ContextInfo.bridge_dir)
    print('[StockAnalysis] init ok, bridge=', ContextInfo.bridge_dir,
          'account=', ACCOUNT_ID or '([see docs/QMT_manual])', 'timer=OK',
          '| period=', period,
          '| [see docs/QMT_manual],[see docs/QMT_manual]![see docs/QMT_manual]QMT[see docs/QMT_manual][[see docs/QMT_manual]][see docs/QMT_manual]')
    # 2026-11-20 [see docs/QMT_manual]init [see docs/QMT_manual]([see docs/QMT_manual])[see docs/QMT_manual]_last_export[see docs/QMT_manual] handlebar/after_init [see docs/QMT_manual]


def _mark_consumed(ContextInfo, path, doc, keys):
    """[see docs/QMT_manual] consumed=True[see docs/QMT_manual] QMT [see docs/QMT_manual]

    2026-11-23 P1-4[see docs/QMT_manual] doc[see docs/QMT_manual]
    [see docs/QMT_manual] PC [see docs/QMT_manual]->[see docs/QMT_manual]
    [see docs/QMT_manual][[see docs/QMT_manual] -> [see docs/QMT_manual] keys -> [see docs/QMT_manual]]
    """
    try:
        with open(path, 'r', encoding='utf-8') as f:
            latest = json.load(f)
    except Exception:
        latest = doc          # [see docs/QMT_manual]
    n_mark = 0
    for o in (latest.get('orders') or []):
        if str(o.get('id')) in keys and not o.get('consumed'):
            o['consumed'] = True; n_mark += 1
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(latest, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    if n_mark:
        _log('MARK_CONSUMED', n=n_mark)


def process_cancels(ContextInfo):
    """[see docs/QMT_manual] PC [see docs/QMT_manual]2026-11-20[see docs/QMT_manual] cancel_orders.json[see docs/QMT_manual] remark [see docs/QMT_manual]

    [see docs/QMT_manual] ORDER_ID_MAP -> [see docs/QMT_manual] order_id 
    [see docs/QMT_manual] MAX_CANCEL_RETRY [see docs/QMT_manual] CANCEL_FAILED [see docs/QMT_manual]
    """
    path = os.path.join(ContextInfo.bridge_dir, 'cancel_orders.json')
    try:
        with open(path, 'r', encoding='utf-8') as f:
            doc = json.load(f)
    except Exception:
        return
    cancels = doc.get('cancels') or []
    pending = [c for c in cancels if not c.get('consumed')]
    if not pending:
        return
    _log('CANCEL_REQ', n=len(pending), mapped=len(ORDER_ID_MAP))
    changed = False
    for c in pending:
        remark = str(c.get('remark') or c.get('id') or '')
        order_id = ORDER_ID_MAP.get(remark)
        if not order_id:
            # [see docs/QMT_manual] -> [see docs/QMT_manual]
            retry = int(c.get('retry') or 0) + 1
            c['retry'] = retry
            changed = True
            if retry <= 20:   # [see docs/QMT_manual]20[see docs/QMT_manual]10[see docs/QMT_manual]@1m[see docs/QMT_manual]
                _log('CANCEL_WAIT', remark=remark, retry=retry)
                continue
            # [see docs/QMT_manual] order_id -> [see docs/QMT_manual]
            _log('CANCEL_TIMEOUT', remark=remark)
            _append_fill({'status': 'CANCEL_FAILED', 'remark': remark,
                          'reason': '[see docs/QMT_manual](order_callback[see docs/QMT_manual])[see docs/QMT_manual]'})
            c['consumed'] = True
            continue
        try:
            ret = cancel(order_id, ACCOUNT_ID, ContextInfo)
            _log('CANCEL_RESULT', remark=remark, order_id=order_id, ret=ret)
            if ret != 0:
                _log('CANCEL_FAIL', remark=remark, ret=ret)
                c['retry'] = int(c.get('retry') or 0) + 1
                continue   # [see docs/QMT_manual]
            _append_fill({'status': 'CANCELLED', 'remark': remark,
                          'order_id': order_id, 'ret': ret})
            c['consumed'] = True
            changed = True
        except Exception as e:
            _log('CANCEL_ERROR', remark=remark, err=str(e)[:80])
            _append_fill({'status': 'CANCEL_FAILED', 'remark': remark, 'reason': str(e)[:120]})
            c['consumed'] = True
            changed = True
    if changed:
        try:
            tmp = path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(doc, f, ensure_ascii=False)
            os.replace(tmp, path)
        except Exception:
            pass


def _export_positions(ContextInfo):
    """2026-11-23 [see docs/QMT_manual]get_trade_detail_data  QMT **[see docs/QMT_manual]**[see docs/QMT_manual] ContextInfo [see docs/QMT_manual]

    [see docs/QMT_manual]get_trade_detail_data(accountid, accounttype, datatype)
      accounttype: 'stock'/'credit'/'future'
      datatype:    'position'/'order'/'deal'/'account'
    [see docs/QMT_manual]
    """
    now=time.time()
    if getattr(ContextInfo,"_last_pos",0) and now-ContextInfo._last_pos<60: return
    ContextInfo._last_pos=now
    rows=[]
    try:
        # [see docs/QMT_manual]QMT [see docs/QMT_manual] Python [see docs/QMT_manual]
        _fn=globals().get('get_trade_detail_data')
        if _fn is None:
            _log('POSITIONS_SKIP', reason='no get_trade_detail_data in globals')
            return
        data=_fn(ACCOUNT_ID, 'stock', 'position')
        for d in (data or []):
            try:
                code=getattr(d,'m_strInstrumentID','') or ''
                mkt=getattr(d,'m_strExchangeID','') or ''
                vol=getattr(d,'m_nVolume',0) or 0
                can_use=getattr(d,'m_nCanUseVolume',vol) or vol
                cost=getattr(d,'m_dOpenPrice',0) or 0
                if code and vol>0:
                    rows.append({'code':(mkt.lower() if mkt else '')+code,
                                 'qty':int(vol),'can_use':int(can_use),
                                 'avg':round(float(cost),3)})
            except Exception:
                pass
        p=os.path.join(_bridge_dir(),"positions_export.json")
        tmp=p+".tmp"
        with open(tmp,"w",encoding="utf-8") as f:
            json.dump({'ts':now,'positions':rows},f,ensure_ascii=False)
        os.replace(tmp,p)
        _log('POSITIONS_EXPORT', n=len(rows))
    except Exception as e:
        # 2026-11-23[see docs/QMT_manual]/[see docs/QMT_manual]
        _log('POSITIONS_SKIP', err=str(e)[:80])


def _export_extended(ContextInfo):
    """2026-11-22 [see docs/QMT_manual]/[see docs/QMT_manual]/[see docs/QMT_manual]120[see docs/QMT_manual]"""
    now=time.time()
    if getattr(ContextInfo,"_last_ext",0) and now-ContextInfo._last_ext<120: return
    ContextInfo._last_ext=now
    out={}
    #  [see docs/QMT_manual]get_sector_list[see docs/QMT_manual]
    try:
        _gsl=globals().get('get_sector_list')
        secs=_gsl() if _gsl else None
        if secs is None:
            # 2026-11-23QMT[see docs/QMT_manual] get_sector_list
            # [see docs/QMT_manual]data/params/wave_profiles/index.json  sector [see docs/QMT_manual]
            try:
                _idx_p=os.path.join(os.path.dirname(_bridge_dir()),'params','wave_profiles','index.json')
                _idx=json.load(open(_idx_p,encoding='utf-8'))
                secs=list((_idx.get('sector') or {}).keys())
                out["sectors_src"]="local"
            except Exception:
                secs=None
        if secs is not None:
            out["sectors"]=list(secs)[:200] if hasattr(secs,"__iter__") else str(secs)[:500]
    except Exception:
        pass
    #  [see docs/QMT_manual]get_full_tick [see docs/QMT_manual]+[see docs/QMT_manual]
    try:
        seed=["000001.SH","399001.SZ","000300.SH","399006.SZ","000688.SH",
              "600519.SH","601398.SH","600036.SH","601899.SH","300750.SZ",
              "002594.SZ","600030.SH","601318.SH","000858.SZ","002371.SZ"]
        ticks=ContextInfo.get_full_tick(seed) or {}
        up=sum(1 for t in ticks.values() if float(t.get("lastPrice") or 0)>float(t.get("lastClose") or 0))
        dn=sum(1 for t in ticks.values() if float(t.get("lastPrice") or 0)<float(t.get("lastClose") or 0))
        out["breadth"]={"up":up,"down":dn,"total":len(ticks)}
    except Exception:
        pass
    #  [see docs/QMT_manual]query [see docs/QMT_manual]
    try:
        acct=getattr(ContextInfo,"account",None) or ACCOUNT_ID
        # [see docs/QMT_manual]
        for fn_name in ("get_account_info","get_trade_account","query_account"):
            fn=getattr(ContextInfo,fn_name,None)
            if fn:
                try:
                    info=fn(acct)
                    if info: out["account"]=str(info)[:500]
                    break
                except Exception:
                    pass
    except Exception:
        pass
    if out:
        out["ts"]=now
        p=os.path.join(_bridge_dir(),"extended_export.json")
        tmp=p+".tmp"
        with open(tmp,"w",encoding="utf-8") as f:
            json.dump(out,f,ensure_ascii=False,default=str)
        os.replace(tmp,p)
        _log("EXTENDED_EXPORT",keys=list(out.keys()))


def _export_minute(ContextInfo):
    """2026-11-22 [see docs/QMT_manual]2[see docs/QMT_manual]1[see docs/QMT_manual]K[see docs/QMT_manual]PCT/[see docs/QMT_manual]10[see docs/QMT_manual]60[see docs/QMT_manual]"""
    now=time.time()
    if getattr(ContextInfo,"_last_min",0) and now-ContextInfo._last_min<60: return
    ContextInfo._last_min=now
    try:
        pool_path=os.path.join(_bridge_dir(),"pool_export.json")
        codes=[]
        try:
            codes=(json.load(open(pool_path,encoding="utf-8")).get("codes") or [])[:10]
        except Exception:
            pass
        min_kl={}
        for code in codes:
            d=ContextInfo.get_market_data_ex(
                field_list=["close","open","high","low","volume"],
                stock_list=[code],period="1m",count=240,
                dividend_type="none",subscribe=False)
            df=(d or {}).get(code)
            if df is not None and len(df)>0:
                min_kl[code]=[{"t":str(ix),"c":float(r["close"]),"o":float(r["open"]),
                              "h":float(r["high"]),"l":float(r["low"]),"v":float(r["volume"])}
                             for ix,r in df.iterrows()]
        if min_kl:
            mp=os.path.join(_bridge_dir(),"minute_export.json")
            tmp=mp+".tmp"
            with open(tmp,"w",encoding="utf-8") as f:
                json.dump({"ts":now,"bars":min_kl},f,ensure_ascii=False)
            os.replace(tmp,mp)
            _log("MINUTE_EXPORT",n=len(min_kl))
    except Exception:
        pass


def resonance_poll(ContextInfo):
    """[see docs/QMT_manual] ->  orders.json -> [see docs/QMT_manual] live+token -> passorder"""
    process_cancels(ContextInfo)
    _export_minute(ContextInfo)
    _export_market_data(ContextInfo)   # 2026-11-22 P0[see docs/QMT_manual]handlebar[see docs/QMT_manual]([see docs/QMT_manual]10s[see docs/QMT_manual])
    _export_extended(ContextInfo)
    _export_positions(ContextInfo)
    path = os.path.join(ContextInfo.bridge_dir, 'orders.json')
    try:
        with open(path, 'r', encoding='utf-8') as f:
            doc = json.load(f)
    except Exception:
        return
    meta = doc.get('meta') or {}
    #  2026-11-19 [see docs/QMT_manual]
    #    meta.live=True   [see docs/QMT_manual] live=True [see docs/QMT_manual]   HMAC[see docs/QMT_manual]   [see docs/QMT_manual]/[see docs/QMT_manual]
    if not meta.get('live') or not meta.get('token'):
        return
    #  [see docs/QMT_manual]PC [see docs/QMT_manual] live=FalseQMT [see docs/QMT_manual]
    try:
        hb_path = os.path.join(ContextInfo.bridge_dir, 'live_heartbeat.json')
        with open(hb_path, 'r', encoding='utf-8') as f:
            hb = json.load(f)
        if not hb.get('live') or (time.time() - float(hb.get('ts', 0))) > 30:
            _append_fill({'status': 'BLOCKED', 'reason': '[see docs/QMT_manual]/[see docs/QMT_manual](>30s)[see docs/QMT_manual]'})
            return
    except Exception:
        _append_fill({'status': 'BLOCKED', 'reason': '[see docs/QMT_manual]/[see docs/QMT_manual]fail-closed [see docs/QMT_manual]'})
        return
    # -b 2026-11-20 [see docs/QMT_manual]meta.sim / [see docs/QMT_manual].sim [see docs/QMT_manual] = [see docs/QMT_manual]
    #   [see docs/QMT_manual]"[see docs/QMT_manual]"user_order_id [see docs/QMT_manual]
    #   [see docs/QMT_manual] + PC [see docs/QMT_manual] LIVE_RESONANCE [see docs/QMT_manual] QMT_SIM_BRIDGE [see docs/QMT_manual] token[see docs/QMT_manual]
    sim_mode = bool(meta.get('sim')) or bool(hb.get('sim'))
    try:
        with open(os.path.join(ContextInfo.bridge_dir, 'sim_mode.flag'), 'r', encoding='utf-8') as f:
            sim_mode = sim_mode or bool(json.load(f).get('sim'))
    except Exception:
        pass
    token = str(meta['token'])
    #  HMAC [see docs/QMT_manual]token = ts|account|strategy|sigQMT [see docs/QMT_manual]
    parts = token.split('|')
    if len(parts) != 4:
        _append_fill({'status': 'BLOCKED', 'reason': 'token[see docs/QMT_manual]'})
        return
    ts, tacc, tst, sig = parts
    try:
        if abs(time.time() - float(ts)) > 30:
            _append_fill({'status': 'BLOCKED', 'reason': 'token[see docs/QMT_manual](>30s)'})
            return
    except Exception:
        _append_fill({'status': 'BLOCKED', 'reason': 'token[see docs/QMT_manual]'})
        return
    # [see docs/QMT_manual]2026-11-20 [see docs/QMT_manual]
    #   (a) qmt_hmac.key = PC [see docs/QMT_manual] sha256(secret) 32[see docs/QMT_manual] -> [see docs/QMT_manual] key
    #   (b) [see docs/QMT_manual] .secret_pass [see docs/QMT_manual] -> [see docs/QMT_manual] sha256  key
    try:
        with open(os.path.join(ContextInfo.bridge_dir, 'qmt_hmac.key'), 'rb') as f:
            raw = f.read().strip()
    except Exception:
        _append_fill({'status': 'BLOCKED', 'reason': 'qmt_hmac.key [see docs/QMT_manual]fail-closed'})
        return
    body_bytes = ('|'.join(parts[:3])).encode('utf-8')
    key_candidates = [raw, hashlib.sha256(raw).digest()]
    ok_sig = any(hmac.compare_digest(sig, hmac.new(k, body_bytes, hashlib.sha256).hexdigest())
                 for k in key_candidates)
    if not ok_sig:
        _append_fill({'status': 'BLOCKED', 'reason': 'token[see docs/QMT_manual]'})
        return
    if tacc != ACCOUNT_ID or tst != STRATEGY_NAME:
        _append_fill({'status': 'BLOCKED', 'reason': 'token[see docs/QMT_manual]/[see docs/QMT_manual]'})
        return
    #  token [see docs/QMT_manual] = [see docs/QMT_manual] ID [see docs/QMT_manual]3[see docs/QMT_manual]
    batch = '|'.join(parts[:3])
    if not hasattr(ContextInfo, 'batch') or ContextInfo.batch != batch:
        ContextInfo.batch = batch
        # [see docs/QMT_manual] processed -- [see docs/QMT_manual]"[see docs/QMT_manual]"[see docs/QMT_manual] id [see docs/QMT_manual]
    #  [see docs/QMT_manual] meta [see docs/QMT_manual]GUI [see docs/QMT_manual]
    limit = float(meta.get('max_order_amount') or MAX_ORDER_AMOUNT)
    _log('POLL_ORDERS', n=len(doc.get('orders') or []), sim=sim_mode, limit=limit)
    consumed_now = set()
    for o in (doc.get('orders') or []):
        key = str(o.get('id') or (str(o.get('qmt_code')) + str(o.get('price')) + str(o.get('qty'))))
        if key in ContextInfo.processed or o.get('consumed'):
            continue
        # 2026-11-23 P1-5[see docs/QMT_manual]--[see docs/QMT_manual]
        _ots = str(o.get('ts') or '')
        if _ots:
            _today = time.strftime('%Y-%m-%d')
            if _ots[:10] != _today:
                _append_fill({'id': key, 'status': 'EXPIRED', 'reason': '[see docs/QMT_manual](%s)' % _ots[:10],
                              'code': o.get('qmt_code') or '', 'qty': 0, 'price': 0})
                ContextInfo.processed.add(key); consumed_now.add(key)
                continue
        code = o.get('qmt_code') or ''
        side = str(o.get('side') or 'buy').lower()
        qty = int(o.get('qty') or 0)
        price = float(o.get('price') or 0)
        amount = qty * price
        if not code or qty <= 0 or price <= 0 or not ACCOUNT_ID:
            _append_fill({'id': key, 'status': 'REJECTED', 'reason': '[see docs/QMT_manual]/[see docs/QMT_manual]',
                          'code': code, 'qty': qty, 'price': price})
            ContextInfo.processed.add(key); consumed_now.add(key); continue
        if MAIN_BOARD_ONLY and not _is_main_board(code):
            _append_fill({'id': key, 'status': 'REJECTED', 'reason': '[see docs/QMT_manual]UI [see docs/QMT_manual]',
                          'code': code, 'qty': qty, 'price': price})
            ContextInfo.processed.add(key); consumed_now.add(key); continue
        if amount > limit:
            _append_fill({'id': key, 'status': 'REJECTED',
                          'reason': '[see docs/QMT_manual]%.0f>[see docs/QMT_manual]%.0f' % (amount, limit),
                          'code': code, 'qty': qty, 'price': price})
            ContextInfo.processed.add(key); consumed_now.add(key); continue
        # opType: 23  / 24 [see docs/QMT_manual]orderType 1101 [see docs/QMT_manual]prType 11 [see docs/QMT_manual]quickTrade 2 [see docs/QMT_manual]
        op = 23 if side == 'buy' else 24
        # 2026-11-19[see docs/QMT_manual] userOrderId[see docs/QMT_manual] dealInfo.m_strRemark [see docs/QMT_manual]
        # PC [see docs/QMT_manual]/[see docs/QMT_manual] qmt_live [see docs/QMT_manual]
        # 2026-11-20 [see docs/QMT_manual] tag/key[see docs/QMT_manual] remark [see docs/QMT_manual]ORDER_ID_MAP [see docs/QMT_manual]
        _pfx = ('BS|' if side == 'buy' else 'SS|') if sim_mode else (('B|' if side == 'buy' else 'S|'))
        user_order_id = _pfx + str(o.get('tag') or key)
        try:
            _log('SUBMIT', code=code, side=side, qty=qty, price=price,
                 user_order_id=user_order_id, sim=sim_mode)
            ret = passorder(op, 1101, ACCOUNT_ID, code, 11, price, qty,
                            STRATEGY_NAME, 2, user_order_id, ContextInfo)
            ok = (ret == 0)
            _log('SUBMIT_RESULT', code=code, ret=ret, ok=ok)
            _append_fill({'id': key, 'status': 'SENT' if ok else 'FAILED',
                          'ret': ret, 'code': code, 'qty': qty, 'price': price,
                          'side': side, 'tag': o.get('tag', ''), 'token': token})
        except Exception as e:
            ok = False
            _append_fill({'id': key, 'status': 'ERROR', 'reason': str(e),
                          'code': code, 'qty': qty, 'price': price, 'token': token})
        if ok:
            ContextInfo.processed.add(key); consumed_now.add(key)
        # 2026-11-19[see docs/QMT_manual] consumed=false[see docs/QMT_manual] processed
    if consumed_now:
        try:
            _mark_consumed(ContextInfo, path, doc, consumed_now)
        except Exception as e:
            _append_fill({'status': 'WARN', 'reason': 'consumed[see docs/QMT_manual]: %s' % e})


def deal_callback(ContextInfo, dealInfo):
    """[see docs/QMT_manual]-> [see docs/QMT_manual] fills.json[see docs/QMT_manual] PC [see docs/QMT_manual]"""
    try:
        code = dealInfo.m_strInstrumentID + '.' + dealInfo.m_strExchangeID
        remark = getattr(dealInfo, 'm_strRemark', '') or ''
        #  userOrderId [see docs/QMT_manual]B| buy / S| sell[see docs/QMT_manual]
        side = ''
        for p in ('BS|', 'B|'):
            if remark.startswith(p):
                side = 'buy'; break
        if not side:
            for p in ('SS|', 'S|'):
                if remark.startswith(p):
                    side = 'sell'; break
        if not side and dealInfo.m_nVolume < 0:
            side = 'sell'  # [see docs/QMT_manual]
        _log('DEAL', code=code, qty=int(dealInfo.m_nVolume),
             price=float(dealInfo.m_dPrice), side=side, remark=remark)
        _append_fill({'status': 'DEAL', 'code': code,
                      'qty': int(dealInfo.m_nVolume), 'price': float(dealInfo.m_dPrice),
                      'side': side, 'remark': remark})
    except Exception:
        pass


def order_callback(ContextInfo, orderInfo):
    """[see docs/QMT_manual]50[see docs/QMT_manual]/55[see docs/QMT_manual]/56[see docs/QMT_manual]/57[see docs/QMT_manual]"""
    try:
        # 2026-11-20[see docs/QMT_manual] remark->order_id [see docs/QMT_manual]
        remark = getattr(orderInfo, 'm_strRemark', '') or ''
        oid = getattr(orderInfo, 'm_strOrderSysID', '') or getattr(orderInfo, 'm_strOrderID', '')
        status = int(orderInfo.m_nOrderStatus)
        if remark and oid:
            ORDER_ID_MAP[remark] = oid
        _log('ORDER_STATUS', remark=remark, oid=oid, status=status)
        if status == 57:
            _append_fill({'status': 'INVALID',
                          'code': getattr(orderInfo, 'm_strInstrumentID', ''),
                          'reason': getattr(orderInfo, 'm_strErrorMsg', '')})
    except Exception:
        pass


def handlebar(ContextInfo):
    """[see docs/QMT_manual]run_time [see docs/QMT_manual]handlebar [see docs/QMT_manual]

    2026-11-20[see docs/QMT_manual][[see docs/QMT_manual]][see docs/QMT_manual] [quote]start simulation mode
    fills.json [see docs/QMT_manual]--run_time [see docs/QMT_manual]handlebar [see docs/QMT_manual]/[see docs/QMT_manual]
    [see docs/QMT_manual]processed [see docs/QMT_manual] run_time [see docs/QMT_manual]
    """
    try:
        resonance_poll(ContextInfo)
        _export_market_data(ContextInfo)
    except Exception:
        pass
