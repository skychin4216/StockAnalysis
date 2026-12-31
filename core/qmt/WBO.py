# coding:utf-8
# ===== 版本号（唯一来源；改版本只改这一行） =====
WBO_VERSION = 'v20261227a'
# 部署说明: D:/QMT/python/WBO.py 是 base64 密文（单行），**不能在里面加注释**；
#           D 盘伴随文件 WBO.version.json + WBO.sha256 记录密文 sha256/mtime/来源 commit。
#           日志横幅 [WBO_BUILD] 直接打印本常量；日志里没有该行 = QMT 跑的还是旧代码。
# 生成    : python smalltools/qmt/qmt_wbo_version.py --write
# ===============================================================
"""QMT 内置策略：WBO 文件桥接下单执行器（2026-12-07 中文日志版）。

链路：
  1. QMT「模型交易」运行本策略 → init() 设置账号与桥接目录；
  2. 每 CHECK_INTERVAL_SEC 秒轮询 PC 写来的 data/qmt_bridge/orders.json；
  3. 校验 live / token / 30s 心跳 / HMAC 后调用 passorder 下单，成交回写 fills.json；
  4. 同时导出 K线、分钟线、集合竞价快照、合约元数据、持仓、指数快照。

注意：
  - 只有「模型交易」界面运行才产生委托，编辑器点运行不算；
  - 限价单 prType=11、quickTrade=2；
  - 主板白名单由 PC 侧 orders.json 与 MAIN_BOARD_ONLY 双重把关；
  - 日志格式 [StockAnalysis][英文TAG] [中文说明] ...，英文 TAG 供 qmt_status.py 计数，勿改。
"""
import json
import os
import time
import hashlib
import hmac

# WBO UI WBO QMT WBO
ACCOUNT_ID = '910900002205'           # WBO2026-11-19 WBO
STRATEGY_NAME = 'StockAnalysisResonance'
# 2026-11-20WBO remark->order_idWBO order_callback WBO
ORDER_ID_MAP = {}
# 2026-12-16：撤单能力探测缓存（探测一次，结果复用）
_CANCEL_CAP = type('_CancelCap', (object,), {'fn': None})()
CHECK_INTERVAL_SEC = 10
MAX_ORDER_AMOUNT = 30000.0
MAIN_BOARD_ONLY = True
# 2026-11-19BRIDGE_DIR WBO _bridge_dirWBO
# RECORDED_REPO = WBO
RECORDED_REPO = r'E:\Android\StockAnalysis'

# QMT WBOContextInfo WBO


def _bridge_dir():
    """WBO PC WBO data/_qmt_bridge2026-11-19WBO

    WBO QMT  __file__ WBO QMT WBO
    D:\\StockAnalysis WBO/WBO data\\_qmt_bridge WBO STOCKANALYSIS_ROOT
       RECORDED_REPOWBO
       WBO X:\\Android\\StockAnalysis
       WBO StockAnalysis
    WBO RECORDED_REPOinit WBO
    """
    # 2026-12-06：目录治理后 PC 统一 data/qmt_bridge；旧策略重编译前
    # 由 data/_qmt_bridge → data/qmt_bridge 目录联接保证两条路径是同一份数据。
    import os
    subs = (os.path.join('data', 'qmt_bridge'),
            os.path.join('data', '_qmt_bridge'))

    def ok(root):
        return bool(root) and any(os.path.isdir(os.path.join(root, s)) for s in subs)

    cands = [os.environ.get('STOCKANALYSIS_ROOT', ''), RECORDED_REPO]
    # WBOWindowsWBO X:\Android\StockAnalysis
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
        if not ok(root):
            continue
        for sub in subs:
            p = os.path.join(root, sub)
            if os.path.isdir(p):
                return p
    return os.path.join(RECORDED_REPO, subs[0])


def is_index(code):
    """指数判定（sh000xxx / sz399xxx / 000001.SH / 399006.SZ）。"""
    c = str(code or '').strip().lower()
    if '.' in c:
        num, mkt = c.split('.', 1)
        return (mkt == 'sh' and num[:3] == '000') or (mkt == 'sz' and num[:3] == '399')
    return c.startswith(('sh000', 'sz399'))


def is_etf(code):
    """ETF/LOF/基金判定（沪 51/56/58，深 15/16/18）。"""
    c = str(code or '').strip().lower()
    if '.' in c:
        bare = c.split('.', 1)[0][-6:]
    else:
        bare = c[-6:]
    return len(bare) >= 6 and bare[:2] in ('51', '56', '58', '15', '16', '18')


def _is_main_board(code):
    """沪深主板**股票**判定（与 PC `stock_filter.is_main_board()` 同判据，三分类独立、无交叉开关）。

    2026-12-24 用户定稿：「主板就是只上证、深圳两个股票，指数是指数，ETF 是 ETF」。
    两边是否漂移由 `python smalltools/qmt/verify_board_consistency.py` 自动比对。
    """
    c = str(code or '').strip().lower()
    if not c:
        return False
    market, bare = '', ''
    if '.' in c:
        num, market = c.split('.', 1)
        bare = num[-6:]
    elif len(c) >= 8 and c[:2] in ('sh', 'sz', 'bj'):
        market, bare = c[:2], c[-6:]
    else:
        bare = c[-6:] if len(c) >= 6 else c
    if len(bare) != 6 or is_index(c) or is_etf(c):
        return False
    if market == 'sh':
        return bare.startswith(('600', '601', '603', '605'))
    if market == 'sz':
        return bare.startswith(('000', '001', '002', '003'))
    if market == 'bj':
        return False
    return bare.startswith(('600', '601', '603', '605', '000', '001', '002', '003'))


def is_buyable(code):
    """可买品种 = 主板股票 ∪ ETF（买不了双创/北交/指数/B股）。"""
    return _is_main_board(code) or is_etf(code)


def _is_convertible_bond(code):
    """可转债：沪 110xxx/111xxx/113xxx.SH，深 123xxx/128xxx.SZ。

    2026-12-09：WBO_CB 策略下发的订单带 tag='CB|...'，走这条白名单；
    普通订单仍受 MAIN_BOARD_ONLY 约束，不会误放开创业板/科创板。
    """
    if '.' not in code:
        return False
    num, mkt = code.split('.')
    if mkt == 'SH':
        return num[:3] in ('110', '111', '113')
    if mkt == 'SZ':
        return num[:3] in ('123', '128')
    return False


# 日志动作中文对照：保留 [英文TAG] 不变（qmt_status.py 按 TAG 计数），只追加中文说明。
LOG_CN = {
    'INIT': '初始化策略', 'POLL_ORDERS': '轮询订单文件', 'SUBMIT': '提交委托',
    'SUBMIT_RESULT': '委托回执', 'DEAL': '成交回报', 'ORDER_STATUS': '委托状态变更',
    'MARK_CONSUMED': '标记订单已消费', 'SIM_POSITION': '更新模拟持仓',
    'CANCEL_REQ': '发起撤单', 'CANCEL_WAIT': '等待撤单回报', 'CANCEL_TIMEOUT': '撤单超时',
    'CANCEL_RESULT': '撤单结果', 'CANCEL_FAIL': '撤单失败', 'CANCEL_ERROR': '撤单异常',
    'KLINE_REQUEST': '收到K线补拉请求', 'QMT_HIST': '全历史K线导出进度',
    'KLINE_EXPORT': '导出当日K线', 'KLINE_EXPORT_FAIL': 'K线导出失败',
    'KLINE_EXPORT_OUTER_FAIL': 'K线导出外层异常', 'MINUTE_EXPORT': '导出分钟线',
    'MINUTE_HISTORY_FETCH': '分钟线历史补拉', 'FINANCIAL_EXPORT': '导出财务数据',
    'POSITIONS_EXPORT': '导出真实持仓', 'POSITIONS_SKIP': '跳过持仓导出',
    'EXTENDED_EXPORT': '导出扩展信息(板块/涨跌家数/账户)',
    'META_EXPORT': '导出合约元数据', 'META_EXPORT_FAIL': '合约元数据导出失败',
    'META_EXPORT_SKIP': '跳过合约元数据导出',
    'AUCTION_EXPORT': '导出集合竞价快照', 'AUCTION_EXPORT_FAIL': '竞价快照导出失败',
}


def _fsize(path):
    """文件字节数（失败返回 -1，不抛）。2026-12-16 用于导出日志写明落盘大小。"""
    try:
        return os.path.getsize(path)
    except Exception:
        return -1


def _log(action, **kw):
    """统一日志：[StockAnalysis][TAG] [中文说明] k=v ..."""
    try:
        parts = ["[StockAnalysis][%s]" % action]
        cn = LOG_CN.get(action)
        if cn:
            parts.append("[%s]" % cn)
        for k, v in kw.items():
            parts.append("%s=%s" % (k, v))
        print(" ".join(parts))
    except Exception:
        pass


def _append_fill(rec):
    """WBO/WBO fills.jsonWBO PC GUI WBO"""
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


def _get_mdata(ContextInfo, fields, codes, period, count, subscribe=False):
    """ Fetch bars via LOW-LEVEL get_market_data2 only.
    NEVER call get_market_data_ex: its wrapper has a field_list= bug in this QMT build.
    """
    ctx = getattr(ContextInfo, 'context', None)
    import pandas as pd

    def _to_df(ori):
        result = {}
        if not ori:
            return result
        ifield = 'stime'
        for sym in ori:
            if fields:
                fl2 = fields if ifield in fields else [ifield] + list(fields)
                df = pd.DataFrame(ori[sym], columns=fl2)
                df2 = df[list(fields)]
                df2.index = df[ifield]
            else:
                df = pd.DataFrame(ori[sym])
                if ifield in df:
                    df.index = df[ifield]
                df2 = df
            result[sym] = df2
        return result

    if ctx is None:
        return {}
    # 1st attempt: direct low-level
    try:
        ori = ctx.get_market_data2(fields, codes, period, '', '', count,
                                    'none', True, subscribe)
        r = _to_df(ori)
        if r and any(len(v) > 0 for v in r.values()):
            if not getattr(ContextInfo, '_sig_logged', False):
                print('[StockAnalysis][MDATA] [取数成功] GMD2_OK keys=%s period=%s n=%s' %
                      (list(r.keys())[:2], period, len(ori.get(codes[0], [])) if codes else 0))
                ContextInfo._sig_logged = True
            return r
        # empty result -> fall through to download path
    except Exception as _ge:
        if not getattr(ContextInfo, '_gmd2_err', False):
            print('[StockAnalysis][MDATA] [取数失败] GMD2_FAIL %s' % str(_ge)[:100])
            ContextInfo._gmd2_err = True

    # 2nd attempt: download history for each code then retry (fixes missing 1d)
    try:
        # QMT built-in ContextInfo.context has NO download_history_data.
        # Correct way: subscribe_quote(code, period, dividend_type, callback) then GMD2.
        sub = getattr(ctx, 'subscribe_quote', None)
        if sub and codes:
            for _c in codes[:8]:
                try:
                    sub(_c, period, 'none', None)
                except Exception as _se:
                    if not getattr(ContextInfo, '_sub_err_logged', False):
                        print('[StockAnalysis][SUB_ERR] [订阅异常] %s %s' % (_c, str(_se)[:80]))
                        ContextInfo._sub_err_logged = True
            ori = ctx.get_market_data2(fields, codes, period, '', '', count,
                                        'none', True, True)
            r = _to_df(ori)
            if r and any(len(v) > 0 for v in r.values()):
                print('[StockAnalysis][MDATA] [补下载后取数成功] GMD2_AFTER_DL_OK period=%s' % period)
                return r
            # 盘后/未订阅品种 GMD2 返回空属常态（分钟线另由 get_full_tick / MINUTE_EXPORT
            # 导出，实测 MINUTE_EXPORT n=2 正常）；带上 codes 便于区分是指数还是个股缺数。
            print('[StockAnalysis][MDATA] [补下载后仍无数据] GMD2_AFTER_DL_EMPTY '
                  'period=%s codes=%d first=%s' %
                  (period, len(codes) if codes else 0, codes[0] if codes else '-'))
    except Exception as _de:
        print('[StockAnalysis][MDATA] [补下载失败] DL_FAIL %s' % str(_de)[:100])
    return {}

def _get_mdata_range(ContextInfo, fields, codes, period, start=None, end=None):
    """Get ~120 daily bars via get_market_data2 with explicit date range."""
    ctx = getattr(ContextInfo, 'context', None)
    import pandas as pd
    import datetime as _dt
    if ctx is None:
        return {}
    # 2026-11-26: 用户要求全历史从2008起（本地kline_store已有2009起，这里做QMT交叉验证）
    _end = _dt.date.today().strftime('%Y%m%d')
    _start = start or '20080101'
    if end:
        _end = end
    try:
        # 全历史取本地已下载数据：subscribe=False, fill_data=True
        ori = ctx.get_market_data2(fields, codes, period, _start, _end,
                                    -1, 'none', False, True)
    except Exception as _e:
        if not getattr(ContextInfo, '_range_err', False):
            print('[StockAnalysis][RANGE_ERR] [区间取数异常] %s' % str(_e)[:100])
            ContextInfo._range_err = True
        return {}
    result = {}
    ifield = 'stime'
    for sym in (ori or {}):
        rows = ori[sym]
        if not rows:
            continue
        if fields:
            fl2 = list(fields) if ifield in fields else [ifield] + list(fields)
            df = pd.DataFrame(rows, columns=fl2)
            df2 = df[list(fields)]
            df2.index = df[ifield]
        else:
            df = pd.DataFrame(rows)
            if ifield in df:
                df.index = df[ifield]
            df2 = df
        result[sym] = df2
    if result and not getattr(ContextInfo, '_range_logged', False):
        print('[StockAnalysis][KRANGE] [区间K线] n=%s bars=%s' %
              (len(result), len(next(iter(result.values())))))
        ContextInfo._range_logged = True
    return result


def _export_market_data(ContextInfo):
    """ QMT WBO2026-11-20WBO exe/PC WBO

     Python  xtquant WBO QMT WBO -> WBO
     ContextInfo.get_full_tickWBOget_market_data_ex WBOKWBO
    WBO data/_qmt_bridge/market_snapshot.json{ts,time,source,index_*,stock_*}
    WBO 10 WBO QMT WBO
    """
    now = time.time()
    if getattr(ContextInfo, '_last_export', 0) and now - ContextInfo._last_export < 10:
        return
    ContextInfo._last_export = now
    try:
        d = {'ts': now, 'time': time.strftime('%Y-%m-%d %H:%M:%S'), 'source': 'QMT'}
        #  WBO + WBO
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
                _stock_syms = ('600000', '000001SZ')  # WBO index_
                d[('stock_' if (sym in ('600000.SH',)) else 'index_') + key] = rec
        except Exception:
            pass
        #  KWBO2WBO
        try:
            data = _get_mdata(ContextInfo,
                ['close', 'open', 'high', 'low', 'volume'],
                ['000001.SH'], '1d', 2, True)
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
        # WBO10WBO QMT WBO
        _idx = d.get('index_000001') or {}
        if _idx.get('last'):
            print('[StockAnalysis][指数快照已写入] market_snapshot OK sh=%.2f @%s' % (_idx['last'], d['time']))
        # 2026-11-21 WBO PC WBO(pool_export.json)WBOK
        try:
            _pp = os.path.join(_bridge_dir(), 'pool_export.json')
            with open(_pp, "r", encoding="utf-8") as _f:
                _pool = json.load(_f)
            _codes = _pool.get("codes") or []
            # 2026-11-26: 主板过滤已由PC _qmt_pool_export根据exe「仅主板」开关完成
            # 2026-11-26: PC requested codes take priority (e.g. sh600103 not in pool)
            _req_codes = []
            try:
                _rp = os.path.join(_bridge_dir(), "kline_request.json")
                _rd = json.load(open(_rp, encoding="utf-8"))
                for _r in (_rd.get("requests") or []):
                    if _r.get("status") == "pending" and _r.get("code"):
                        _req_codes.append(_r["code"])
                if _req_codes:
                    _log("KLINE_REQUEST", n=len(_req_codes), codes=_req_codes[:5])
            except Exception:
                pass
            # 2026-11-28 全量改造：QMT 直接拉 2008 至今全历史 → qmt_kline_store.json
            # 断点续传：每轮 50 只，已导出(>=100根)的跳过，直到全池完成；PC 端 store_path() 按 DATA_SOURCE 分流。
            try:
                _hp = os.path.join(_bridge_dir(), "kline_history_request.json")
                _hd = json.load(open(_hp, encoding="utf-8"))
                _hcodes = [c for c in (_hd.get("codes") or []) if c]
                _hstart = str(_hd.get("start") or "20080101")
                _hend = time.strftime('%Y%m%d')
                if _hcodes and str(_hd.get("status")) in ("pending", "running"):
                    _qp = os.path.join(_bridge_dir(), "qmt_kline_store.json")
                    try:
                        _qdoc = json.load(open(_qp, encoding="utf-8"))
                    except Exception:
                        _qdoc = {"ts": now, "start": _hstart, "bars": {}}
                    _bars = _qdoc.setdefault("bars", {})
                    # P1修：连续无进展的票标 skipped，避免永久 running 死锁
                    _skipped = set(_qdoc.get("skipped") or [])
                    _todo = [c for c in _hcodes if c not in _skipped
                             and len(_bars.get(c) or []) < 20][:50]
                    _got = 0
                    for _hc in _todo:
                        try:
                            _hr = _get_mdata_range(ContextInfo,
                                ['close','open','high','low','volume'], [_hc], "1d", _hstart, _hend)
                            _df = (_hr or {}).get(_hc)
                            if _df is None and _hr:
                                # BUG5修：QMT 返回键可能是裸码/大小写差异，复用日线段的裸码兜底
                                _want = ''.join(ch for ch in _hc if ch.isdigit())[-6:]
                                for _k in _hr:
                                    if ''.join(ch for ch in _k if ch.isdigit())[-6:] == _want:
                                        _df = _hr[_k]
                                        break
                            if _df is not None and len(_df) > 0:
                                _rows = [{"date": str(_ix).replace("-", ""),
                                          "close": float(_r["close"]),
                                          "open": float(_r["open"]),
                                          "high": float(_r["high"]),
                                          "low": float(_r["low"]),
                                          "volume": float(_r["volume"])}
                                         for _ix, _r in _df.iterrows()]
                                _rows = [r for r in _rows if float(r["close"])>0 and float(r["volume"])>0]
                                if len(_rows) >= 20:
                                    _bars[_hc] = _rows
                                    _got += 1
                        except Exception:
                            continue
                    _qdoc["ts"] = now
                    _tmp = _qp + ".tmp"
                    json.dump(_qdoc, open(_tmp, "w", encoding="utf-8"), ensure_ascii=False)
                    os.replace(_tmp, _qp)
                    _done = sum(1 for c in _hcodes if len(_bars.get(c) or []) >= 20)
                    if not getattr(ContextInfo, '_hist_logged', False):
                        print('[StockAnalysis][QMT_HIST] [全历史进度] round_got=%d done=%d/%d first=%s' %
                              (_got, _done, len(_hcodes), (list(_bars)[:1] if _bars else 'none')))
                        ContextInfo._hist_logged = True
                    _log("QMT_HIST", got=_got, done=_done, total=len(_hcodes))
                    if _got == 0:
                        _qdoc["stall"] = int(_qdoc.get("stall") or 0) + 1
                        if _qdoc["stall"] >= 3 and _todo:
                            for _c in _todo:
                                _skipped.add(_c)
                            _qdoc["skipped"] = sorted(_skipped)
                            _qdoc["stall"] = 0
                    else:
                        _qdoc["stall"] = 0
                    _effective = len(_hcodes) - len(_skipped)
                    _hd["status"] = "done" if (_done + len(_skipped)) >= len(_hcodes) else "running"
                    _hd["done"] = _done   # BUG9修：独立 done 字段，n 保持总数语义
                    _hd["skipped"] = len(_skipped)
                    json.dump(_hd, open(_hp + ".tmp", "w", encoding="utf-8"), ensure_ascii=False)
                    os.replace(_hp + ".tmp", _hp)
            except Exception as e:
                if not getattr(ContextInfo, '_hist_err_logged', False):
                    print('[StockAnalysis][QMT_HIST_ERR] [全历史导出异常] %s' % str(e)[:120])
                    ContextInfo._hist_err_logged = True
            # WBO BATCH=8 WBO66WBO120WBOQMT
            _idx = int(getattr(ContextInfo, "_kline_cursor", 0))
            if _req_codes:
                _batch = _req_codes[:8]
                if not hasattr(ContextInfo, "_kline_cursor"):
                    ContextInfo._kline_cursor = 0
                # mark done after fetch (below)
            else:
                _batch = _codes[_idx:_idx+8]
                if not _batch and _codes:
                    _idx = 0; _batch = _codes[:8]
                ContextInfo._kline_cursor = (_idx + 8) % max(1, len(_codes))
            # 2026-11-26 P0修：_all必须在循环前读取（原来在循环后用，UnboundLocalError被except吞掉）
            _kp = os.path.join(_bridge_dir(), 'kline_export.json')
            _all = {}
            try:
                with open(_kp, "r", encoding="utf-8") as _f:
                    _all = (json.load(_f).get("bars") or {})
            except Exception:
                pass
            _kl = {}
            for _c in _batch:
                # 2026-11-26 用户定稿：QMT只取当日1根，历史由本地kline_store提供。
                # _qmt_store.sync() 每轮把这1根写回kline_store，选股只读kline_store。
                # 2026-11-27 根源防假K②：历史存量里的全0占位根也过滤（旧导出遗留，否则永远滚雪球）
                _existing = [r for r in (_all.get(_c) or []) if float(r.get("close") or 0)>0 and float(r.get("volume") or 0)>0]
                _d = _get_mdata(ContextInfo, ['close','open','high','low','volume'],
                                [_c], "1d", 1, False)
                _need_merge = True
                _df = (_d or {}).get(_c)
                if _df is None and _d:
                    # key 格式差异兜底：SZ/SH 后缀或裸码互换
                    for _k in _d:
                        if _k.replace('.SH', '').replace('.SZ', '') == _c.replace('.SH', '').replace('.SZ', ''):
                            _df = _d[_k]
                            break
                if not getattr(ContextInfo, "_kline_logged", False):
                    print('[StockAnalysis][KLINE_DBG] [K线调试] code=%s gotkeys=%s df=%s rows=%s' %
                          (_c, list((_d or {}).keys())[:3], type(_df).__name__,
                           (len(_df) if _df is not None else -1)))
                    ContextInfo._kline_logged = True
                if _df is not None and len(_df) > 0:
                    _new_rows = [{"date": str(_ix).replace("-", ""), "close": float(_r["close"]),
                                  "open": float(_r["open"]), "high": float(_r["high"]),
                                  "low": float(_r["low"]), "volume": float(_r["volume"])}
                                 for _ix, _r in _df.iterrows()]
                    # 2026-11-27 根源防假K①：过滤量=0 且 OHLC全0 的占位根
                    _new_rows = [r for r in _new_rows if float(r.get("volume") or 0) > 0 and float(r.get("close") or 0) > 0]
                    if _need_merge and _existing:
                        _by_date = {r["date"]: r for r in _existing}
                        for _r in _new_rows:
                            _by_date[_r["date"]] = _r
                        _merged = sorted(_by_date.values(), key=lambda r: r["date"])
                        _kl[_c] = _merged[-200:]
                    else:
                        _kl[_c] = _new_rows
            # WBO8
            _all.update(_kl)
            if _all:
                _tmp = _kp + ".tmp"
                with open(_tmp, "w", encoding="utf-8") as _f:
                    json.dump({"ts": now, "bars": _all}, _f, ensure_ascii=False)
                os.replace(_tmp, _kp)
                _log("KLINE_EXPORT", batch=len(_kl), total=len(_all), cursor=getattr(ContextInfo, "_kline_cursor", 0),
                     path=_kp, bytes=_fsize(_kp))
                # mark requested codes done
                if _req_codes and _kl:
                    try:
                        _rd = json.load(open(_rp, encoding="utf-8"))
                        for _r in (_rd.get("requests") or []):
                            if _r.get("code") in _kl:
                                _r["status"] = "done"
                                _r["have_bars"] = len(_kl[_r["code"]])
                                _r["done_ts"] = now
                        json.dump(_rd, open(_rp + ".tmp", "w", encoding="utf-8"), ensure_ascii=False)
                        os.replace(_rp + ".tmp", _rp)
                    except Exception:
                        pass
        except Exception as _e:
            try:
                import traceback as _tb
                _tbs = _tb.format_exc().replace('\n', ' | ')[-600:]
            except Exception:
                _tbs = 'no_tb'
            _log("KLINE_EXPORT_FAIL", err=(str(_e)[:80] + " || TB:" + _tbs[-400:]))
    except Exception as _e:
        _log("KLINE_EXPORT_OUTER_FAIL", err=str(_e)[:120])


def _export_auction(ContextInfo):
    """09:15~09:25 集合竞价全推快照 → data/qmt_bridge/auction_snapshot.json。

    QMT 内置策略调 ContextInfo.get_full_tick（零订阅、一次批量），PC 侧
    core.auction_feed.QmtBridgeAuctionSource 读这份文件做竞价龙头横截面。
    PC 写 auction_request.json：{asof, force, codes:[600000.SH, ...]}；
    force=true 可在非竞价时段做一次连通性演练（日志会标 FORCED，不进实盘统计）。
    只导出 L1 能拿到的：撮合价/昨收/累计量额/五档；L2 的撤单率/大单净额
    仍需 xtdata.get_l2_order 且 miniqmt 服务在线，本导出绝不假装有 L2。
    """
    now = time.time()
    lt = time.localtime(now)
    hm = lt.tm_hour * 60 + lt.tm_min
    try:
        rp = os.path.join(_bridge_dir(), 'auction_request.json')
        req = json.load(open(rp, encoding='utf-8'))
    except Exception:
        req = {}
    in_window = (9 * 60 + 15) <= hm <= (9 * 60 + 25)
    if not (in_window or req.get('force')):
        return
    if getattr(ContextInfo, '_last_auction', 0) and now - ContextInfo._last_auction < 10:
        return
    codes = [str(c) for c in (req.get('codes') or [])][:500]
    if not codes:
        return
    ContextInfo._last_auction = now
    ticks = {}
    for i in range(0, len(codes), 100):
        part = codes[i:i + 100]
        try:
            raw = ContextInfo.get_full_tick(part) or {}
        except Exception:
            raw = {}
        for c, t in (raw or {}).items():
            if not isinstance(t, dict):
                continue
            rec = {'last': float(t.get('lastPrice') or 0),
                   'open': float(t.get('open') or 0),
                   'pre_close': float(t.get('lastClose') or 0),
                   'high': float(t.get('high') or 0),
                   'low': float(t.get('low') or 0),
                   'volume': float(t.get('volume') or 0),
                   'amount': float(t.get('amount') or 0),
                   'time': str(t.get('time') or '')}
            for lv in range(1, 6):
                rec['bid%d' % lv] = float(t.get('bidPrice%d' % lv) or 0)
                rec['ask%d' % lv] = float(t.get('askPrice%d' % lv) or 0)
                rec['bidvol%d' % lv] = float(t.get('bidVol%d' % lv) or 0)
                rec['askvol%d' % lv] = float(t.get('askVol%d' % lv) or 0)
            ticks[str(c)] = rec
    if not ticks:
        return
    doc = {'ts': now,
           'time': time.strftime('%Y-%m-%d %H:%M:%S', lt),
           'asof': time.strftime('%Y-%m-%d', lt),
           'session': 'AUCTION_OPEN' if in_window else 'FORCED',
           'source': 'QMT', 'n': len(ticks), 'ticks': ticks,
           'capabilities': {'gap': True, 'price': True, 'amount': 'proxy',
                            'vol_ratio': 'proxy', 'bid_ask': True,
                            'big_net': False, 'cancel_rate': False,
                            'tail_jump': False, 'backtest': False}}
    path = os.path.join(_bridge_dir(), 'auction_snapshot.json')
    try:
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(doc, f, ensure_ascii=False)
        os.replace(tmp, path)
        # 2026-12-16 用户口径：导出类日志必须写明**详细保存到哪里**（绝对路径 + 字节数），
        # 否则只在 QMT 日志窗口看到 n=499 根本不知道文件落在哪。
        _log('AUCTION_EXPORT', n=len(ticks), session=doc['session'],
             path=path, bytes=_fsize(path))
    except Exception as e:
        _log('AUCTION_EXPORT_FAIL', err=str(e)[:100], path=path)


def _export_tick(ContextInfo):
    """全池逐票实时快照（2026-12-13）→ data/qmt_bridge/tick_export.json。

    背景：PC 的实时价一直走腾讯（外网）。要「有 QMT 就全走 QMT」，必须由 QMT 批量导出。
    只导出**目标股票**（PC 写 tick_request.json 下发的股池/持仓名单），不扫全市场：
      · 800 只 × 每 5 秒 ≈ 100KB/轮 ≈ 20KB/s，本地磁盘毫无压力；
      · 分批 100 只调 get_full_tick（与竞价导出同套路，零订阅）。
    交易时段才跑（09:25~15:05），非交易时段 PC 用上一份快照兜底。
    """
    now = time.time()
    lt = time.localtime(now)
    hm = lt.tm_hour * 60 + lt.tm_min
    if not ((9 * 60 + 25) <= hm <= (15 * 60 + 5)):
        return
    try:
        req = json.load(open(os.path.join(_bridge_dir(), 'tick_request.json'),
                             encoding='utf-8'))
    except Exception:
        return
    codes = [str(c) for c in (req.get('codes') or [])][:1000]
    if not codes:
        return
    # 2026-12-27 分级刷新：三账户持仓（priority_codes）每 hot_interval 秒（默认 5s），
    # 其他股票每 cold_interval 秒（默认 30s），合并写同一份 tick_export.json。
    hot_interval = float(req.get('hot_interval') or req.get('interval') or 5.0)
    cold_interval = float(req.get('cold_interval') or 30.0)
    hot = [str(c) for c in (req.get('priority_codes') or [])]
    hset = set(hot)
    cold = [c for c in codes if c not in hset]
    do_hot = (now - float(getattr(ContextInfo, '_last_tick_hot', 0) or 0)) >= hot_interval
    do_cold = (now - float(getattr(ContextInfo, '_last_tick_cold', 0) or 0)) >= cold_interval
    if not do_hot and not do_cold:
        return
    batch = (hot if do_hot else []) + (cold if do_cold else [])
    ContextInfo._last_tick = now
    if do_hot:
        ContextInfo._last_tick_hot = now
    if do_cold:
        ContextInfo._last_tick_cold = now
    ticks = {}
    t0 = time.time()
    for i in range(0, len(batch), 100):
        part = batch[i:i + 100]
        try:
            raw = ContextInfo.get_full_tick(part) or {}
        except Exception:
            raw = {}
        for c, t in (raw or {}).items():
            if not isinstance(t, dict):
                continue
            lp = float(t.get('lastPrice') or 0)
            if lp <= 0:
                continue
            ticks[str(c)] = {'price': lp,
                             'open': float(t.get('open') or 0),
                             'pre_close': float(t.get('lastClose') or 0),
                             'high': float(t.get('high') or 0),
                             'low': float(t.get('low') or 0),
                             'volume': float(t.get('volume') or 0),
                             'amount': float(t.get('amount') or 0),
                             'time': str(t.get('time') or '')}
    if not ticks:
        return
    doc = {'ts': now, 'time': time.strftime('%Y-%m-%d %H:%M:%S', lt),
           'source': 'qmt_tick', 'n': len(ticks), 'elapsed_ms': round((time.time() - t0) * 1000, 1),
           'priority': hot, 'n_hot': len(hot), 'n_cold': len(cold),
           'ticks': ticks}
    try:
        path = os.path.join(_bridge_dir(), 'tick_export.json')
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(doc, f, ensure_ascii=False)
        os.replace(tmp, path)
        _log('TICK_EXPORT', n=len(ticks), ms=doc['elapsed_ms'],
             path=path, bytes=_fsize(path))
    except Exception as e:
        _log('TICK_EXPORT_FAIL', err=str(e)[:100])


def init(ContextInfo):
    # 版本横幅：日志里没有这一行 = QMT 里跑的还是旧代码。
    # 处理：QMT 模型编辑器 Ctrl+A 粘贴最新 core/qmt/WBO.py → 重新编译 → 在「模型交易」运行。
    print('[StockAnalysis][WBO_BUILD] %s | 中文日志版 | 下单执行器 + 双实例CAS + 竞价/合约/持仓导出 + 自动回报/撤单映射修复' % WBO_VERSION)
    ContextInfo.accid = ACCOUNT_ID
    if ACCOUNT_ID:
        ContextInfo.set_account(ACCOUNT_ID)
    # 2026-12-16 修复：开启**自动交易回报**。
    # 之前只 set_account，从没开回报开关 → QMT 不推送 order/deal 回报 →
    # order_callback / deal_callback 永远不触发 → ORDER_ID_MAP 恒空
    # → 撤单永远 mapped=0（2026-12-14 日志实证）→ 20 次重试后 CANCEL_TIMEOUT。
    # set_auto_trade_callback 只开**回报**，不放开任何下单安全闸。
    try:
        ContextInfo.set_auto_trade_callback(True)
        print('[StockAnalysis][自动回报] 已开启 set_auto_trade_callback(True)')
    except Exception as _e:
        print('[StockAnalysis][自动回报] 开启失败（撤单映射将走委托查询兜底）: %s' % str(_e)[:100])
    ContextInfo.bridge_dir = _bridge_dir()
    ContextInfo.processed = set()      # WBO
    ContextInfo.token = ''
    if not os.path.isdir(ContextInfo.bridge_dir):
        print('[StockAnalysis][桥接目录缺失] %s → 请确认 data/qmt_bridge 存在，'
              '或用环境变量 STOCKANALYSIS_ROOT 指定仓库根目录' % ContextInfo.bridge_dir)
        return
    # 注册 run_time 定时器：部分 QMT 版本要求带 'SH' 参数，失败则退回三参数形式。
    try:
        ContextInfo.run_time('resonance_poll', '{}nSecond'.format(max(1, CHECK_INTERVAL_SEC)),
                             '2020-01-01 00:00:00', 'SH')
    except Exception:
        # WBO3WBOQMT
        ContextInfo.run_time('resonance_poll', '{}nSecond'.format(max(1, CHECK_INTERVAL_SEC)),
                             '2020-01-01 00:00:00')
    # 实际模型周期由 QMT 注入 ContextInfo.period / cycle。
    period = getattr(ContextInfo, 'period', None) or getattr(ContextInfo, 'cycle', None) or ''
    _log('INIT', account=ACCOUNT_ID, bridge=ContextInfo.bridge_dir)
    print('[StockAnalysis][初始化完成] 桥接目录=%s 账号=%s 定时器=正常 周期=%s '
          '｜提示：WBO 是唯一下单实例，必须在「模型交易」界面运行（编辑器点运行不产生委托）'
          % (ContextInfo.bridge_dir, ACCOUNT_ID or '(未设置)', period))
    # 导出状态由 handlebar / after_init 驱动，init 内不取实时行情。


def _mark_consumed(ContextInfo, path, doc, keys):
    """WBO consumed=TrueWBO QMT WBO

    2026-11-23 P1-4WBO docWBO
    WBO PC WBO->WBO[WBO -> WBO keys -> WBO]
    """
    try:
        with open(path, 'r', encoding='utf-8') as f:
            latest = json.load(f)
    except Exception:
        latest = doc          # WBO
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


def _probe_cancel_capability():
    """2026-12-16：实测本策略环境到底能不能撤单（一次，结果缓存）。

    候选通道：
      ① 策略全局 cancel(order_id, account, ContextInfo) —— 内置策略命名空间
         （xtquant/qmttools/functions.py 的 42 个导出）里**没有** cancel；
      ② 进程内 xttrader.cancel_order_stock —— 需连 xtquantservice，
         极简版未启用 → connect() 返回 -1 → 不可用。
    两条都不通时如实返回 None，让上层落 CANCEL_UNSUPPORTED（不伪装成功）。
    """
    cached = getattr(_CANCEL_CAP, 'fn', None)
    if cached is not None:
        return cached
    # 2026-12-21：QMT 公式函数表里是 CANCEL(orderId, accountID, accountType)，
    # 之前只找小写 cancel 且第 3 参传 ContextInfo → C++ 签名不匹配（日志实证
    # "did not match C++"）。优先取内置 CANCEL/cancel，第 3 参传 'STOCK'。
    fn = globals().get('CANCEL') or globals().get('cancel')
    if fn is None:
        try:
            from xtquant import xttrader as _XT
            _t = _XT.XtQuantTrader('127.0.0.1', 58610, STRATEGY_NAME)
            _t.start()
            if _t.connect() == 0:
                fn = lambda oid, acct, ctx=None: _t.cancel_order_stock(  # noqa: E731
                    _XT.StockAccount(acct, 'STOCK'), int(oid))
        except Exception as e:
            _log('CANCEL_PROBE_FAIL', err=str(e)[:100])
    _CANCEL_CAP.fn = fn
    _log('CANCEL_PROBE', ok=bool(fn))
    return fn


def _resolve_cancel_fn():
    """取可用的撤单函数（无则 None）。"""
    fn = globals().get('CANCEL') or globals().get('cancel')
    if fn is not None:
        return fn
    return _probe_cancel_capability()


def _call_cancel_fn(fn, order_id, ctx):
    """按 QMT 内置 LuaFormula::cancel(str, str, str, int) 四参调用。

    2026-12-25：从 datacenter_shared.dll 实测 C++ 签名为
      int cancel(const string& orderID, const string& accountID,
                 const string& accountType, int bar)
    旧代码只试了三参/两参 → Boost.Python 持续报
      "None.None(str, str) did not match C++ signature"，48168 旧卖单撤不掉。
    四参优先，失败再兼容旧三参/两参（xttrader 直连 lambda 等）。
    """
    oid = str(order_id)
    bar = int(getattr(ctx, 'barpos', 0) or 0)
    # 2026-12-29 实测修复：本机极简版 cancel 第 4 参**不能传 int bar**，
    # 传 int 会触发 QMT 内部 `'int' object has no attribute 'request_id'`
    # （wrapper 把第 4 参当带 request_id 的上下文对象用），导致
    # fills.json 反复写 CANCEL_FAILED、自动撤单队列消费不掉。
    # 改为按「三参 → 四参带 ctx → 四参带 bar → 旧签名」逐个实测，
    # 首个返回 0 / 请求对象即成功；非 0 返回码或异常才试下一组。
    attempts = (
        (oid, ACCOUNT_ID, 'STOCK'),
        (oid, ACCOUNT_ID, 'STOCK', ctx),
        (oid, ACCOUNT_ID, 'STOCK', bar),
        (oid, ACCOUNT_ID, ctx),
        (oid, ACCOUNT_ID),
    )
    last = None
    for args in attempts:
        try:
            ret = fn(*args)
        except (TypeError, AttributeError) as e:
            last = e
            continue
        if ret == 0 or ret is True or hasattr(ret, 'request_id'):
            return ret
        last = ret
    if isinstance(last, Exception):
        raise last
    return last


def _refresh_order_id_map(ContextInfo):
    """2026-12-16：用 QMT 委托查询补 remark -> order_id 映射。

    背景：ORDER_ID_MAP 只在 order_callback 里被填，而 order_callback 需要
    set_auto_trade_callback(True) 才有回报（此前从未开启 → 映射恒空 → 撤单超时）。
    这里再加一层兜底：直接问 QMT 当前委托（get_trade_detail_data(...,'order')），
    按 remark 反查 order_id，回报被清缓存时也能映射上。

    只读查询，不下单、不撤单、不放宽任何闸门。
    """
    if ORDER_ID_MAP:
        return
    _fn = globals().get('get_trade_detail_data')
    if _fn is None:
        return
    try:
        rows = _fn(ACCOUNT_ID, 'stock', 'order') or []
    except Exception as e:
        _log('CANCEL_MAP_FAIL', err=str(e)[:80])
        return
    n = 0
    for d in rows:
        try:
            remark = getattr(d, 'm_strRemark', '') or ''
            oid = (getattr(d, 'm_strOrderSysID', '') or '') or (getattr(d, 'm_strOrderID', '') or '')
            if remark and oid and remark not in ORDER_ID_MAP:
                ORDER_ID_MAP[remark] = oid
                n += 1
        except Exception:
            continue
    if n:
        _log('CANCEL_MAP', added=n, total=len(ORDER_ID_MAP))


def process_cancels(ContextInfo):
    """WBO PC WBO2026-11-20WBO cancel_orders.jsonWBO remark WBO ORDER_ID_MAP -> WBO order_id 
    WBO MAX_CANCEL_RETRY WBO CANCEL_FAILED WBO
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
    # 2026-12-16：ORDER_ID_MAP 为空时用 QMT 委托查询兜底建映射
    # （order_callback 没触发 / 回报被清缓存时仍能拿到 remark→order_id）。
    if any(not c.get('order_id') for c in pending):
        _refresh_order_id_map(ContextInfo)
    _log('CANCEL_REQ', n=len(pending), mapped=len(ORDER_ID_MAP))
    changed = False
    for c in pending:
        remark = str(c.get('remark') or c.get('id') or '')
        # 2026-12-21：支持按 QMT 委托号直接撤单（orders_export 中 remark 为空的委托）
        order_id = str(c.get('order_id') or '') or ORDER_ID_MAP.get(remark)
        if not order_id:
            # WBO -> WBO
            retry = int(c.get('retry') or 0) + 1
            c['retry'] = retry
            changed = True
            if retry <= 20:   # WBO20WBO10WBO@1mWBO
                _log('CANCEL_WAIT', remark=remark, retry=retry)
                continue
            # WBO order_id -> WBO
            _log('CANCEL_TIMEOUT', remark=remark)
            _append_fill({'status': 'CANCEL_FAILED', 'remark': remark,
                          'reason': 'WBO(order_callbackWBO)WBO'})
            c['consumed'] = True
            continue
        _cancel_fn = _resolve_cancel_fn()
        if _cancel_fn is None:
            # 2026-12-16：撤单能力**实测探测**（不靠猜）。
            # ① 策略全局 cancel()：内置策略命名空间（xtquant/qmttools/functions.py）无此函数；
            # ② 进程内 xttrader.cancel_order_stock：需连 xtquantservice，
            #    极简版未启用该服务 → connect() 返回 -1 → 不可用。
            # 以前这里直接 NameError → 被 except 吞掉写成 CANCEL_FAILED，
            # 看起来像"撤单失败"，实际是"这条通道根本不存在"。如实上报。
            _log('CANCEL_UNSUPPORTED', remark=remark, order_id=order_id)
            _append_fill({'status': 'CANCEL_UNSUPPORTED', 'remark': remark,
                          'order_id': order_id,
                          'reason': 'QMT模型交易无撤单API（策略全局无cancel；xtquantservice未启用）'})
            c['consumed'] = True
            changed = True
            continue
        try:
            ret = _call_cancel_fn(_cancel_fn, order_id, ContextInfo)
            _log('CANCEL_RESULT', remark=remark, order_id=order_id, ret=ret)
            if ret != 0:
                _log('CANCEL_FAIL', remark=remark, ret=ret)
                c['retry'] = int(c.get('retry') or 0) + 1
                changed = True   # 2026-12-21：重试计数必须落盘，否则每轮从0重试
                continue   # WBO
            _append_fill({'status': 'CANCELLED', 'remark': remark,
                          'order_id': order_id, 'ret': ret})
            c['consumed'] = True
            changed = True
        except Exception as e:
            _log('CANCEL_ERROR', remark=remark, err=str(e)[:200])
            _append_fill({'status': 'CANCEL_FAILED', 'remark': remark, 'reason': str(e)[:300]})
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


def _block_alert(ContextInfo, reason):
    """2026-11-30: rate-limit BLOCKED records (one per reason per 60s).
    QMT calls resonance_poll every few seconds; without this a single stuck
    condition writes hundreds of identical rows and drowns real fills."""
    try:
        now = time.time()
        marks = getattr(ContextInfo, 'block_alert_ts', None)
        if not isinstance(marks, dict):
            marks = {}
        if now - float(marks.get(reason) or 0) < 60:
            return
        marks[reason] = now
        ContextInfo.block_alert_ts = marks
    except Exception:  # noqa: BLE001
        pass
    _append_fill({'status': 'BLOCKED', 'reason': reason})



def _export_financial(ContextInfo):
    """Export fundamentals (ROE/net profit/PB/shareholders) once per day.
    QMT get_financial_data is available only inside QMT process;
    PC reads data/_qmt_bridge/financial_export.json.
    """
    now = time.time()
    _today = time.strftime('%Y%m%d')
    if getattr(ContextInfo, '_fin_day', '') == _today:
        return
    ContextInfo._fin_day = _today
    try:
        ctx = getattr(ContextInfo, 'context', None)
        if ctx is None or not hasattr(ctx, 'get_financial_data'):
            return
        # QMT standard field names (English); try common set
        # 2026-11-26: 多组字段名探测（QMT各版本字段名不同，nan说明字段不对）
        field_sets = [
            ['ROE','NetProfit','PB','PE','TotalOperateIncome','GrossProfitMargin','HolderNum','AvgHoldNum'],
            ['roe','net_profit','pb','pe','total_operate_income','gross_profit_margin','holder_num'],
            ['净资产收益率','净利润','市净率','市盈率','营业收入','毛利率','股东户数'],
            ['f_roe','f_netprofit','f_pb','f_pe','f_totalincome','f_grossprofit','f_holdernum'],
        ]
        fields = field_sets[0]
        codes = []
        try:
            pool = json.load(open(os.path.join(_bridge_dir(), 'pool_export.json'), encoding='utf-8'))
            codes = (pool.get('codes') or [])[:100]
        except Exception:
            pass
        if not codes:
            return
        # QMT内置get_financial_data只接受str字段/单票(list会报argument types错)
        out = {}
        for _c in codes[:30]:
            for _fs in field_sets:
                for _f in _fs:
                    try:
                        raw = ctx.get_financial_data(_f, _c, '20200101', _today, 'report_time', -1)
                        val = (raw.iloc[-1].to_dict() if hasattr(raw, 'iloc') else str(raw)[:200])
                        vs = str(val)
                        if vs and 'nan' not in vs.lower() and 'none' not in vs.lower():
                            out.setdefault(_c, {})[_f] = val
                    except Exception:
                        continue
        def _default(o):
            try: return float(o)
            except Exception: return str(o)
        fp = os.path.join(_bridge_dir(), 'financial_export.json')
        tmp = fp + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump({'ts': now, 'date': _today, 'fields': fields, 'data': out},
                      f, ensure_ascii=False, default=_default)
        os.replace(tmp, fp)
        _log('FINANCIAL_EXPORT', n=len(out))
    except Exception as _e:
        if not getattr(ContextInfo, '_fin_err', False):
            print('[StockAnalysis][FIN_ERR] [财务导出异常] %s' % str(_e)[:100])
            ContextInfo._fin_err = True

def _export_positions(ContextInfo):
    """2026-11-23 WBOget_trade_detail_data  QMT **WBO**WBO ContextInfo WBO

    WBOget_trade_detail_data(accountid, accounttype, datatype)
      accounttype: 'stock'/'credit'/'future'
      datatype:    'position'/'order'/'deal'/'account'
    WBO
    """
    now=time.time()
    if getattr(ContextInfo,"_last_pos",0) and now-ContextInfo._last_pos<60: return
    ContextInfo._last_pos=now
    rows=[]
    try:
        # WBOQMT WBO Python WBO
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
        # 2026-12-30 修「早间账户管理持仓偶发为空」：
        # get_trade_detail_data 在 QMT 账号/连接瞬时刷新时会返回空集，若直接写入会把
        # 已稳定的真实持仓覆盖成 n=0（12-29 日志实证一次 n=0），exe 下一轮即显示空仓。
        # 连续 3 次（约 3 分钟）都查空才认定真的清仓并落空文件；单次/双次瞬时空只记日志。
        if not rows:
            _streak = int(getattr(ContextInfo, '_pos_empty_streak', 0) or 0) + 1
            ContextInfo._pos_empty_streak = _streak
            if _streak < 3:
                _log('POSITIONS_SKIP', reason='查询返回空持仓第%d次，暂不覆盖上次导出' % _streak,
                     streak=_streak)
                return
        else:
            ContextInfo._pos_empty_streak = 0
        p=os.path.join(_bridge_dir(),"positions_export.json")
        tmp=p+".tmp"
        with open(tmp,"w",encoding="utf-8") as f:
            json.dump({'ts':now,'positions':rows},f,ensure_ascii=False)
        os.replace(tmp,p)
        # 2026-12-16 用户口径：导出日志写明详细保存位置（绝对路径 + 字节数）
        _log('POSITIONS_EXPORT', n=len(rows), path=p, bytes=_fsize(p))
    except Exception as e:
        # 2026-11-23WBO/WBO
        _log('POSITIONS_SKIP', err=str(e)[:80])


def _export_account(ContextInfo):
    """2026-12-23：导出账户资金口径 → data/qmt_bridge/account.json。

    PC 仓位额度模块（smalltools/live/position_quota.py）下单前读它校验总资产/可用资金/市值。
    QMT 公式取 get_trade_detail_data(ACCOUNT_ID, 'stock', 'account')；字段名兜底多种写法，
    另把全部数值型属性写入 raw 便于以后核对映射。10 秒节流，只读查询不下单。
    """
    now = time.time()
    if getattr(ContextInfo, '_last_acct', 0) and now - ContextInfo._last_acct < 10:
        return
    ContextInfo._last_acct = now
    try:
        _fn = globals().get('get_trade_detail_data')
        if _fn is None:
            _log('ACCOUNT_SKIP', reason='no get_trade_detail_data in globals')
            return
        data = _fn(ACCOUNT_ID, 'stock', 'account')
        if not data:
            _log('ACCOUNT_SKIP', reason='empty account data')
            return
        d = data[0] if isinstance(data, (list, tuple)) else data

        def _g(*names):
            for n in names:
                try:
                    v = getattr(d, n, None)
                except Exception:
                    v = None
                if isinstance(v, (int, float)):
                    return float(v)
            return 0.0

        raw = {}
        try:
            for k in dir(d):
                if k.startswith('_'):
                    continue
                if not (k.startswith('m_d') or k.startswith('m_n')):
                    continue
                v = getattr(d, k, None)
                if isinstance(v, (int, float)):
                    raw[k] = float(v)
        except Exception:
            pass
        available = _g('m_dAvailable', 'm_dAvailableCash', 'm_dCashAvailable')
        balance = _g('m_dBalance', 'm_dCash', 'm_dTotalAsset')
        frozen = _g('m_dFrozenCash', 'm_dFrozenBalance')
        market_value = _g('m_dInstrumentValue', 'm_dMarketValue', 'm_dStockValue')
        total_asset = _g('m_dTotalAsset', 'm_dBalance', 'm_dTotalEquity')
        if total_asset <= 0:
            total_asset = max(available + market_value, market_value, balance)
        profit = _g('m_dPositionProfit', 'm_dPositionProfitBalance')
        out = {
            'ts': now,
            'date': time.strftime('%Y-%m-%d %H:%M:%S'),
            'total_asset': round(total_asset, 2),
            'available_cash': round(available, 2),
            'cash': round(available, 2),
            'frozen_cash': round(frozen, 2),
            'market_value': round(market_value, 2),
            'balance': round(balance, 2),
            'position_profit': round(profit, 2),
            'raw': raw,
        }
        p = os.path.join(_bridge_dir(), 'account.json')
        tmp = p + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(out, f, ensure_ascii=False)
        os.replace(tmp, p)
        _log('ACCOUNT_EXPORT', total_asset=out['total_asset'],
             available=out['available_cash'], mv=out['market_value'], path=p)
    except Exception as e:  # noqa: BLE001
        _log('ACCOUNT_SKIP', err=str(e)[:120])


def _export_deals(ContextInfo):
    """真实成交明细导出（2026-12-13，持仓归因/巡诊用）。

    写 `deals_export.json`：{ts, deals:[{code,time,price,qty,side,order_id}]}，
    只读 QMT（get_trade_detail_data(..., 'deal')）+ 写桥接文件，不下单、不改持仓。
    用途：回答「这笔仓是什么时候/什么价买的、是哪个周期选股/信号触发的、现在盈亏」。
    """
    now=time.time()
    if getattr(ContextInfo,"_last_deal",0) and now-ContextInfo._last_deal<60: return
    ContextInfo._last_deal=now
    rows=[]
    try:
        _fn=globals().get('get_trade_detail_data')
        if _fn is None:
            _log('DEALS_SKIP', reason='no get_trade_detail_data in globals')
            return
        data=_fn(ACCOUNT_ID, 'stock', 'deal')
        for d in (data or []):
            try:
                code=getattr(d,'m_strInstrumentID','') or ''
                mkt=getattr(d,'m_strExchangeID','') or ''
                vol=int(getattr(d,'m_nVolume',0) or 0)
                px=float(getattr(d,'m_dPrice',0) or 0)
                raw=getattr(d,'m_nOffsetFlag',0)
                try:
                    raw=int(raw)
                except Exception:
                    raw=-1
                # QMT 股票买卖标志：'0'/48=买入，'1'/49=卖出（不同版本其一）
                side='buy' if raw in (0,48) else ('sell' if raw in (1,49) else str(raw))
                t=getattr(d,'m_strTradeTime','') or ''
                oid=(getattr(d,'m_strOrderSysID','') or getattr(d,'m_strOrderRef','') or '')
                if code and vol>0:
                    rows.append({'code':(mkt.lower() if mkt else '')+code,
                                 'time':str(t),'price':round(px,3),'qty':vol,
                                 'side':side,'order_id':str(oid),
                                 # 2026-12-21：remark 带策略单号（AUTO|/STEXIT|/BS|…），
                                 # PC 端据此区分「策略触发」与「客户手动操作」。
                                 'remark':str(getattr(d,'m_strRemark','') or '')})
            except Exception:
                pass
        p=os.path.join(_bridge_dir(),"deals_export.json")
        tmp=p+".tmp"
        with open(tmp,"w",encoding="utf-8") as f:
            json.dump({'ts':now,'deals':rows},f,ensure_ascii=False)
        os.replace(tmp,p)
        # 2026-12-27：get_trade_detail_data(...,'deal') 只返回「当日成交」，
        # 次日/周末会被 n=0 覆盖（12-25 的 8 笔含 588170 即为如此）。
        # 成交发生时按 (code,time,price,qty,side,order_id,remark) 去重累积到
        # deals_history.json（滚动 2000 条），供 exe「真实成交」在当日为空时回退显示。
        if rows:
            try:
                hp=os.path.join(_bridge_dir(),"deals_history.json")
                try:
                    with open(hp,"r",encoding="utf-8") as f:
                        hdoc=json.load(f) or {}
                except Exception:
                    hdoc={}
                old=list(hdoc.get('deals') or [])
                seen=set()
                for d in old:
                    if isinstance(d,dict):
                        seen.add(tuple(str(d.get(k) or '') for k in
                                       ('code','time','price','qty','side','order_id','remark')))
                for d in rows:
                    k=tuple(str(d.get(kk) or '') for kk in
                            ('code','time','price','qty','side','order_id','remark'))
                    if k not in seen:
                        seen.add(k); old.append(d)
                hdoc={'updated':now,'deals':old[-2000:]}
                htmp=hp+".tmp"
                with open(htmp,"w",encoding="utf-8") as f:
                    json.dump(hdoc,f,ensure_ascii=False)
                os.replace(htmp,hp)
                _log('DEALS_HISTORY', n=len(hdoc['deals']), added=len(hdoc['deals'])-len(old)+len(rows))
            except Exception as _he:
                _log('DEALS_HISTORY_SKIP', err=str(_he)[:80])
        _log('DEALS_EXPORT', n=len(rows), path=p, bytes=_fsize(p))
    except Exception as e:
        _log('DEALS_SKIP', err=str(e)[:80])


def _order_status_text(status):
    """QMT 委托状态码 → 中文（2026-12-21 挂单监控用）。"""
    try:
        st = int(status)
    except Exception:
        return str(status)
    return {
        48: '未报', 49: '待报', 50: '已报', 51: '已报待撤', 52: '部成待撤',
        53: '部撤', 54: '已撤', 55: '部成', 56: '已成', 57: '废单',
        255: '未知',
    }.get(st, '状态%s' % st)


def _append_order_event(rec):
    """追加委托状态事件到 order_events.jsonl（挂单监控审计用）。"""
    try:
        p = os.path.join(_bridge_dir(), 'order_events.jsonl')
        with open(p, 'a', encoding='utf-8') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')
    except Exception:
        pass


def _export_orders(ContextInfo):
    """导出当前委托列表 + 状态到 orders_export.json（2026-12-21 挂单实时监控用）。

    只读查询 get_trade_detail_data(ACCOUNT_ID,'stock','order') + 写桥接文件，
    不下单、不撤单、不改任何闸门。字段：order_id/remark/code/side/qty/traded/
    price/status/status_text/time/can_cancel。
    """
    now = time.time()
    try:
        if getattr(ContextInfo, '_last_orders_exp', 0) and now - ContextInfo._last_orders_exp < 2:
            return
        ContextInfo._last_orders_exp = now
        _fn = globals().get('get_trade_detail_data')
        if _fn is None:
            return
        data = _fn(ACCOUNT_ID, 'stock', 'order')
        rows = []
        for d in (data or []):
            try:
                oid = (getattr(d, 'm_strOrderSysID', '') or '') or (getattr(d, 'm_strOrderID', '') or '')
                remark = str(getattr(d, 'm_strRemark', '') or '')
                code = getattr(d, 'm_strInstrumentID', '') or ''
                mkt = getattr(d, 'm_strExchangeID', '') or ''
                raw = getattr(d, 'm_nOffsetFlag', 0)
                try:
                    raw = int(raw)
                except Exception:
                    raw = -1
                side = 'buy' if raw in (0, 48) else ('sell' if raw in (1, 49) else str(raw))
                qty = int(getattr(d, 'm_nVolumeTotalOriginal', 0) or getattr(d, 'm_nVolume', 0) or 0)
                traded = int(getattr(d, 'm_nVolumeTraded', 0) or 0)
                price = float(getattr(d, 'm_dLimitPrice', 0) or 0)
                status = getattr(d, 'm_nOrderStatus', None)
                try:
                    status = int(status)
                except Exception:
                    pass
                t = getattr(d, 'm_strInsertTime', '') or getattr(d, 'm_strOrderTime', '') or ''
                can_cancel = getattr(d, 'm_nCanCancel', None)
                rows.append({
                    'order_id': str(oid), 'remark': remark,
                    'code': (mkt.lower() if mkt else '') + code,
                    'side': side, 'qty': qty, 'traded': traded,
                    'price': round(price, 3), 'status': status,
                    'status_text': _order_status_text(status),
                    'time': str(t), 'can_cancel': can_cancel,
                })
            except Exception:
                continue
        p = os.path.join(_bridge_dir(), 'orders_export.json')
        tmp = p + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump({'ts': now, 'time': time.strftime('%Y-%m-%d %H:%M:%S'),
                       'orders': rows}, f, ensure_ascii=False)
        os.replace(tmp, p)
        _log('ORDERS_EXPORT', n=len(rows), path=p, bytes=_fsize(p))
    except Exception as e:
        _log('ORDERS_SKIP', err=str(e)[:80])


def _export_extended(ContextInfo):
    """2026-11-22 WBO/WBO/WBO120WBO"""
    now=time.time()
    if getattr(ContextInfo,"_last_ext",0) and now-ContextInfo._last_ext<120: return
    ContextInfo._last_ext=now
    out={}
    #  WBOget_sector_listWBO
    try:
        _gsl=globals().get('get_sector_list')
        secs=_gsl() if _gsl else None
        if secs is None:
            # 2026-11-23QMTWBO get_sector_list
            # WBOdata/params/wave_profiles/index.json  sector WBO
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
    #  WBOget_full_tick WBO+WBO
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
    #  WBOquery WBO
    try:
        acct=getattr(ContextInfo,"account",None) or ACCOUNT_ID
        # WBO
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


# ── 2026-12-06：ContextInfo 合约/状态元数据导出（手册 §13.5） ──────────────
# 手册 §13.1 盘点出 ContextInfo 有 117 个公开接口、本仓只引用 21 个。这里把对生产
# 链路明确有用的 23 个接进桥接：ST/停牌/次新/涨跌停（竞价排除）、市值/换手/股本
# （缩量低市值链）、除权因子（修 kline_store 加法复权负收盘）、股东/龙虎榜/板块
# 成分/指数权重（机构保送与板块联动）、订阅数（500 上限自查）。
# 全部 fail-soft：任何 API 缺失/报错只记 api_fail，绝不影响心跳与下单。
META_EXPORT_SEC = 600        # 10 分钟一轮，避免拖慢 70~140s 的 resonance_poll
META_MAX_CODES = 40          # 每票 12 次调用；PC 可用 meta_request.json 指定票池


def _brief(v, cap=260):
    """把 QMT 返回的对象/DataFrame/字典收敛成可 json 序列化的短值。"""
    try:
        if v is None:
            return None
        if isinstance(v, bool) or isinstance(v, (int, float)):
            return v
        if isinstance(v, str):
            return v[:cap]
        if isinstance(v, dict):
            return {str(k): _brief(x, cap) for k, x in list(v.items())[:20]}
        if isinstance(v, (list, tuple, set)):
            return [_brief(x, cap) for x in list(v)[:20]]
        if hasattr(v, 'to_dict'):
            return _brief(v.to_dict(), cap)
        return str(v)[:cap]
    except Exception:
        return None


def _ci_call(ContextInfo, name, *args):
    """→ (值, 'ok' | 'missing' | 'err:...')；所有异常都吞掉。"""
    try:
        fn = getattr(ContextInfo, name, None)
        if fn is None:
            return None, 'missing'
        return _brief(fn(*args)), 'ok'
    except Exception as e:
        return None, 'err:' + str(e)[:70]


def _export_contract_meta(ContextInfo):
    """导出 contract_meta.json（QMT 独占写）：合约/状态/股东/板块元数据。

    票池默认取 pool_export.json 前 META_MAX_CODES 只；PC 可写
    data/qmt_bridge/meta_request.json = {"codes":[...], "limit":N} 精确指定。
    api_ok/api_fail 会告诉你这个 QMT build 上哪些接口真的能用。
    """
    now = time.time()
    if getattr(ContextInfo, '_last_meta', 0) and now - ContextInfo._last_meta < META_EXPORT_SEC:
        return
    ContextInfo._last_meta = now
    t0 = time.time()
    bd = _bridge_dir()
    codes = []
    try:
        rp = os.path.join(bd, 'meta_request.json')
        req = json.load(open(rp, encoding='utf-8')) if os.path.isfile(rp) else {}
        limit = max(1, min(int(req.get('limit') or META_MAX_CODES), 300))
        codes = [str(x) for x in (req.get('codes') or []) if x][:limit]
        if not codes:
            d = json.load(open(os.path.join(bd, 'pool_export.json'), encoding='utf-8'))
            codes = [str(x) for x in (d.get('codes') or []) if x][:limit]
    except Exception as e:
        _log('META_EXPORT_SKIP', reason=str(e)[:100])
        return
    if not codes:
        return

    ok, fail = {}, {}
    def call(name, *args):
        v, st = _ci_call(ContextInfo, name, *args)
        if st == 'ok' and v is not None:
            ok[name] = ok.get(name, 0) + 1
        else:
            fail[name] = st if st != 'ok' else 'empty'
        return v

    # 逐票 12 项：竞价排除 / 市值排序 / 除权因子 / 快照校验
    per = (('instrument_detail', 'get_instrument_detail'),
           ('st_history', 'get_his_st_data'),
           ('suspended', 'is_suspended_stock'),
           ('open_date', 'get_open_date'),
           ('stock_type', 'get_stock_type'),
           ('stock_name', 'get_stock_name'),
           ('float_cap', 'get_float_caps'),
           ('total_share', 'get_total_share'),
           ('last_close', 'get_last_close'),
           ('last_volume', 'get_last_volume'),
           ('divid_factors', 'get_divid_factors'),
           ('finance', 'get_finance'))
    rows = {}
    for c in codes:
        row = {}
        for key, fn in per:
            v = call(fn, c)
            if v is not None:
                row[key] = v
        rows[c] = row

    # 批量 5 项：换手率 / 股东户数 / 十大流通股东 / 龙虎榜 / 北向
    bulk = {}
    for key, fn, args in (
            ('turnover_rate', 'get_turnover_rate', (codes,)),
            ('holder_num', 'get_holder_num', (codes,)),
            ('top10_holder', 'get_top10_share_holder',
             (codes, 'HOLDER_NAME', '20250101', '20261231')),
            ('longhubang', 'get_longhubang', (codes, '', '', 20)),
            ('north_finance', 'get_north_finance_change', ('1d',))):
        v = call(fn, *args)
        if v is not None:
            bulk[key] = v

    # 板块成分 / 行业 / 指数权重 / 指数历史 / 订阅数自查
    extra = {}
    secs = []
    try:
        _gsl = globals().get('get_sector_list')
        secs = [str(x) for x in (_gsl() if _gsl else [])][:8]
    except Exception:
        pass
    for s in secs:
        v = call('get_stock_list_in_sector', s)
        if v is not None:
            extra.setdefault('sector_members', {})[s] = v
    for key, fn, args in (
            ('index_weight', 'get_weight_in_index', ('000300.SH', codes[0])),
            ('index_history', 'get_his_index_data', ('000001.SH',)),
            ('subscription', 'get_all_subscription', ()),
            ('sector_of', 'get_sector', (secs[0] if secs else '沪深A股',)),
            ('industry', 'get_industry', ('房地产',))):
        v = call(fn, *args)
        if v is not None:
            extra[key] = v

    out = {'ts': now, 'asof': time.strftime('%Y-%m-%d %H:%M:%S'),
           'count': len(codes), 'codes': rows, 'bulk': bulk, 'extra': extra,
           'api_ok': ok, 'api_fail': fail, 'elapsed_sec': round(time.time() - t0, 2)}
    try:
        p = os.path.join(bd, 'contract_meta.json')
        tmp = p + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(out, f, ensure_ascii=False, default=str)
        os.replace(tmp, p)
        _log('META_EXPORT', codes=len(codes), ok=len(ok), fail=len(fail),
             sec=out['elapsed_sec'])
    except Exception as e:
        _log('META_EXPORT_FAIL', reason=str(e)[:100])


def _fetch_minute_history(ContextInfo):
    """QMT 1m bars -> data/minute_history/YYYYMMDD.json (PC-side strict sanitize afterwards)."""
    try:
        _rp = os.path.join(_bridge_dir(), "minute_history_request.json")
        if not os.path.exists(_rp):
            return
        _rd = json.load(open(_rp, encoding="utf-8"))
        if _rd.get("status") != "pending":
            return
        _codes = [c for c in (_rd.get("codes") or []) if c]
        _start = str(_rd.get("start") or "")
        _end = str(_rd.get("end") or time.strftime("%Y%m%d"))
        if not _codes or not _start:
            return
        _ctx = getattr(ContextInfo, "context", None)
        if _ctx is None:
            return
        _dir = os.path.join(os.path.dirname(_bridge_dir()), "minute_history")
        if not os.path.isdir(_dir):
            os.makedirs(_dir)
        _fields = ["close", "open", "high", "low", "volume"]
        _done = 0
        # 2026-12-24：download=true 时用 QMT 内置全局 download_history_data 补 1m 历史，
        # 再用区间 get_market_data2 读取；未下载成功仍回落 count=240 当日模式。
        do_download = bool(_rd.get("download"))
        download_fn = globals().get("download_history_data")
        for _c in _codes[:int(_rd.get("limit", 50))]:
            try:
                _rows = None
                if do_download and download_fn:
                    try:
                        download_fn(_c, "1m", _start, _end)
                    except Exception as _de:
                        print("[StockAnalysis][MINUTE_DL_ERR] [分钟历史下载异常] %s %s" % (_c, str(_de)[:80]))
                    try:
                        _gmd = getattr(getattr(ContextInfo, "context", None), "get_market_data2", None)
                        if _gmd:
                            _range_data = _gmd(_fields, [_c], "1m", _start, _end, -1, "none", False, False)
                            _rows = (_range_data or {}).get(_c)
                    except Exception as _re:
                        print("[StockAnalysis][MINUTE_RANGE_ERR] [分钟区间读取异常] %s %s" % (_c, str(_re)[:80]))
                if _rows is None:
                    # 2026-12-23：区间(start/end)模式在极简版返回空 → 改用已验证的 count 模式
                    # _get_mdata(count=240, subscribe=False)（_export_minute 同款，实测可取当日 1m）
                    _d = _get_mdata(ContextInfo, _fields, [_c], "1m", 240, False)
                    _rows = (_d or {}).get(_c)
                if _rows is None:
                    continue
                _iter = []
                if hasattr(_rows, "iterrows"):
                    _iter = [(str(_ix), _r) for _ix, _r in _rows.iterrows()]
                elif isinstance(_rows, (list, tuple)):
                    for _r in _rows:
                        if isinstance(_r, dict):
                            _iter.append((str(_r.get("stime") or _r.get("time") or ""), _r))
                        elif isinstance(_r, (list, tuple)) and len(_r) >= len(_fields):
                            _iter.append((str(_r[0]), dict(zip(_fields, _r[1:]))))
                _byday = {}
                for _st, _r in _iter:
                    _digits = "".join(ch for ch in _st if ch.isdigit())
                    if len(_digits) < 12:
                        continue
                    _day = _digits[:8]
                    _hhmm = int(_digits[8:12])
                    if _hhmm < 930 or _hhmm > 1500:
                        continue
                    try:
                        _px = float(_r["close"])
                    except Exception:
                        continue
                    if _px <= 0:
                        continue
                    if _start and _day < _start: continue
                    if _end and _day > _end: continue
                    _byday.setdefault(_day, []).append({
                        "t": _digits[:12] + "00",
                        "c": _px, "o": float(_r.get("open") or _px),
                        "h": float(_r.get("high") or _px), "l": float(_r.get("low") or _px),
                        "v": float(_r.get("volume") or 0)})
                for _day, _seq in _byday.items():
                    if len(_seq) < 100:
                        continue
                    _fp = os.path.join(_dir, _day + ".json")
                    _doc = {"date": _day, "ts": time.time(), "bars": {}}
                    if os.path.exists(_fp):
                        try:
                            _doc = json.load(open(_fp, encoding="utf-8"))
                        except Exception:
                            pass
                    _doc.setdefault("bars", {})[_c] = sorted(_seq, key=lambda x: x["t"])
                    _tmp = _fp + ".tmp"
                    json.dump(_doc, open(_tmp, "w", encoding="utf-8"), ensure_ascii=False)
                    os.replace(_tmp, _fp)
                    _done += 1
            except Exception as _e:
                if not getattr(ContextInfo, "_mh_err", False):
                    print("[StockAnalysis][MINUTE_HIST_ERR] [分钟历史异常] " + str(_e)[:100])
                    ContextInfo._mh_err = True
        _rd["status"] = "done"
        _rd["n_days"] = _done
        json.dump(_rd, open(_rp + ".tmp", "w", encoding="utf-8"), ensure_ascii=False)
        os.replace(_rp + ".tmp", _rp)
        _log("MINUTE_HISTORY_FETCH", n=_done)
    except Exception:
        pass


def _fetch_period_history(ContextInfo):
    """2026-12-19：高周期历史请求（60m/1h/30m/5m/1d/etfiopv1d）→ data/qmt_bridge/period_history_export.json。

    请求文件 period_history_request.json（兼容单任务与 jobs 队列）:
      {status:'pending', jobs:[{period:'1h', codes:['600000.SH',...], start:'20240101', end:'', limit:200}, ...]}
      或旧单任务 {status:'pending', period:'1h', codes:[...], ...}
    输出：{ts, periods: {'1h': {'600000.SH': [{'t':'YYYYMMDDHHMM'|'YYYYMMDD', o,h,l,c,v}, ...]}}}
    QMT get_market_data2 支持周期：1m/5m/15m/30m/1h/1d/1w/1mon（无原生120m → PC 由 1h 合成）；
    ETF IOPV：etfiopv1d/etfiopv1m（meta 4011，OHLC=IOPV）。
    """
    try:
        _rp = os.path.join(_bridge_dir(), "period_history_request.json")
        if not os.path.exists(_rp):
            return
        _rd = json.load(open(_rp, encoding="utf-8"))
        if _rd.get("status") != "pending":
            return
        _jobs = _rd.get("jobs")
        if not isinstance(_jobs, list) or not _jobs:
            _jobs = [{"period": _rd.get("period") or "1h",
                      "codes": _rd.get("codes") or [],
                      "start": _rd.get("start") or "20240101",
                      "end": _rd.get("end") or "",
                      "limit": _rd.get("limit", 200)}]
        _ctx = getattr(ContextInfo, "context", None)
        _ep = os.path.join(_bridge_dir(), "period_history_export.json")
        try:
            _doc = json.load(open(_ep, encoding="utf-8"))
        except Exception:
            _doc = {"ts": time.time(), "periods": {}}
        _total = 0
        for _job in _jobs:
            if not isinstance(_job, dict) or _job.get("done"):
                continue
            _codes = [c for c in (_job.get("codes") or []) if c]
            _period = str(_job.get("period") or "1h")
            _start = str(_job.get("start") or "20240101")
            _end = str(_job.get("end") or time.strftime("%Y%m%d"))
            if not _codes or _ctx is None:
                continue
            _fields = ["close", "open", "high", "low", "volume"]
            _pstore = _doc.setdefault("periods", {}).setdefault(_period, {})
            _done = 0
            for _c in _codes[:int(_job.get("limit", 200))]:
                try:
                    _ori = _ctx.get_market_data2(
                        _fields, [_c], _period, _start, _end, -1, "none", False, True)
                    _rows = (_ori or {}).get(_c)
                    # 2026-12-21：QMT 本地未下载 1h 等周期历史时首次返回空 → subscribe_quote 兜底重试
                    if _rows is None or (hasattr(_rows, "__len__") and len(_rows) == 0):
                        try:
                            _sub = getattr(_ctx, "subscribe_quote", None)
                            if _sub:
                                _sub(_c, _period, "none", None)
                                _ori = _ctx.get_market_data2(
                                    _fields, [_c], _period, _start, _end, -1, "none", True, True)
                                _rows = (_ori or {}).get(_c)
                        except Exception:
                            _rows = None
                    if _rows is None:
                        continue
                    if hasattr(_rows, "iterrows"):
                        _it = [(str(_ix), _r) for _ix, _r in _rows.iterrows()]
                    elif isinstance(_rows, (list, tuple)):
                        _it = []
                        for _r in _rows:
                            if isinstance(_r, dict):
                                _it.append((str(_r.get("stime") or _r.get("time") or ""), _r))
                            elif isinstance(_r, (list, tuple)) and len(_r) >= len(_fields):
                                _it.append((str(_r[0]), dict(zip(_fields, _r[1:]))))
                    else:
                        _it = []
                    _bars = []
                    for _st, _r in _it:
                        _dg = "".join(ch for ch in _st if ch.isdigit())
                        if len(_dg) < 8:
                            continue
                        try:
                            _c0 = float(_r["close"])
                        except Exception:
                            continue
                        if _c0 <= 0:
                            continue
                        _bars.append({
                            "t": _dg[:14] if len(_dg) >= 14 else _dg[:8],
                            "o": float(_r.get("open") or _c0),
                            "h": float(_r.get("high") or _c0),
                            "l": float(_r.get("low") or _c0),
                            "c": _c0,
                            "v": float(_r.get("volume") or 0),
                        })
                    if _bars:
                        _pstore[_c] = sorted(_bars, key=lambda x: x["t"])[-3000:]
                        _done += 1
                except Exception:
                    continue
            _job["done"] = True
            _job["done_ts"] = time.time()
            _job["n"] = _done
            _total += _done
            _log("PERIOD_HISTORY", period=_period, n=_done)
        _doc["ts"] = time.time()
        _tmp = _ep + ".tmp"
        json.dump(_doc, open(_tmp, "w", encoding="utf-8"), ensure_ascii=False)
        os.replace(_tmp, _ep)
        _rd["jobs"] = _jobs
        _rd["status"] = "done"
        _rd["n"] = _total
        _rd["done_ts"] = time.time()
        _tmp = _rp + ".tmp"
        json.dump(_rd, open(_tmp, "w", encoding="utf-8"), ensure_ascii=False)
        os.replace(_tmp, _rp)
    except Exception as _e:
        _log("PERIOD_HISTORY_ERR", err=str(_e)[:100])


def _export_minute(ContextInfo):
    """分时导出：持仓（三账户）高频 60s，其余股票低频 300s（2026-12-27）。

    优先级：QMT 真实持仓 → tick_request.priority_codes（PC/APK/模拟持仓）→ pool_export。
    分级间隔由 tick_request.json 的 minute_interval / minute_cold_interval 控制。
    """
    now=time.time()
    try:
        _req={}
        try:
            _req=json.load(open(os.path.join(_bridge_dir(),"tick_request.json"),encoding="utf-8")) or {}
        except Exception:
            pass
        _hot_sec=float(_req.get("minute_interval") or 60.0)
        _cold_sec=float(_req.get("minute_cold_interval") or 300.0)
        _cap=int(_req.get("minute_limit") or 20)
        do_hot=(now-float(getattr(ContextInfo,"_last_min",0) or 0))>=_hot_sec
        do_cold=(now-float(getattr(ContextInfo,"_last_min_cold",0) or 0))>=_cold_sec
        if not do_hot and not do_cold:
            return
        # 2026-11-26: holdings FIRST (T needs holdings minute bars), then pool fill.
        hot=[]
        def _norm_full(_raw):
            _s=str(_raw or "").upper()
            if "." in _s:
                _c,_ex=_s.split(".",1)
                _c="".join(ch for ch in _c if ch.isdigit())[-6:]
                if len(_c)==6:
                    return _c+("."+_ex if _ex in ("SH","SZ","BJ") else
                               (".SH" if _c[0] in "569" else (".BJ" if _c[0] in "48" else ".SZ")))
                return ""
            _c="".join(ch for ch in _s if ch.isdigit())[-6:]
            if len(_c)!=6: return ""
            # 2026-12-23修：沪市 5xxxxx ETF/基金（如 588170）原按 "69" 判成 .SZ
            return _c+(".SH" if _c[0] in "569" else (".BJ" if _c[0] in "48" else ".SZ"))
        try:
            pos_path=os.path.join(_bridge_dir(),"positions_export.json")
            pos=json.load(open(pos_path,encoding="utf-8"))
            rows=pos.get("positions") or pos.get("rows") or (pos if isinstance(pos,list) else [])
            for _r in rows:
                _full=_norm_full((_r or {}).get("code") or (_r or {}).get("stock_code"))
                if _full and _full not in hot: hot.append(_full)
        except Exception:
            pass
        for _c in (_req.get("priority_codes") or []):
            _full=_norm_full(_c)
            if _full and _full not in hot: hot.append(_full)
        cold=[]
        try:
            pool_path=os.path.join(_bridge_dir(),"pool_export.json")
            for _raw in (json.load(open(pool_path,encoding="utf-8")).get("codes") or []):
                _full=_norm_full(_raw)
                if _full and _full not in hot and _full not in cold: cold.append(_full)
        except Exception:
            pass
        hot=hot[:_cap]
        cold=cold[:max(0,_cap-len(hot))]
        hset=set(hot)
        if do_hot: ContextInfo._last_min=now
        if do_cold: ContextInfo._last_min_cold=now
        mp=os.path.join(_bridge_dir(),"minute_export.json")
        _cold_kl=getattr(ContextInfo,"_min_cold_kl",None)
        if _cold_kl is None:
            # 进程重启后从上一份导出回填冷队列，避免低频票分时突然消失
            _cold_kl={}
            try:
                _prev=json.load(open(mp,encoding="utf-8")).get("bars") or {}
                for k in cold:
                    if k in _prev and k not in hset: _cold_kl[k]=_prev[k]
            except Exception:
                pass
        def _fetch(_codes):
            _out={}
            for code in _codes:
                d=_get_mdata(ContextInfo,
                    ["close","open","high","low","volume"],
                    [code],"1m",240,False)
                df=(d or {}).get(code)
                if df is not None and len(df)>0:
                    _mins = [{"t":str(ix),"c":float(r["close"]),"o":float(r["open"]),
                              "h":float(r["high"]),"l":float(r["low"]),"v":float(r["volume"])}
                             for ix,r in df.iterrows()]
                    # 2026-11-28：分时版 volume>0 过滤（日K同款）。非交易时段 QMT 返回
                    # OHLC全等、volume=0 的占位分钟根，写回会污染做T/分时分析。
                    _mins = [m for m in _mins if m["v"] > 0 and m["c"] > 0]
                    if _mins:
                        _out[code] = _mins
            return _out
        if do_cold:
            _cold_kl=_fetch(cold)
            ContextInfo._min_cold_kl=_cold_kl
        min_kl={k:v for k,v in (_cold_kl or {}).items() if k not in hset}
        if do_hot:
            min_kl.update(_fetch(hot))
        if min_kl:
            tmp=mp+".tmp"
            with open(tmp,"w",encoding="utf-8") as f:
                json.dump({"ts":now,"bars":min_kl,"priority":hot,
                           "cold":cold,"hot_sec":_hot_sec,"cold_sec":_cold_sec},
                          f,ensure_ascii=False)
            os.replace(tmp,mp)
            _log("MINUTE_EXPORT", n=len(min_kl), hot=len(hot), cold=len(cold),
                 path=mp, bytes=_fsize(mp))
    except Exception:
        pass


def resonance_poll(ContextInfo):
    """WBO ->  orders.json -> WBO live+token -> passorder"""
    _export_financial(ContextInfo)
    _fetch_minute_history(ContextInfo)
    _fetch_period_history(ContextInfo)
    process_cancels(ContextInfo)
    _export_minute(ContextInfo)
    _export_market_data(ContextInfo)   # 2026-11-22 P0WBOhandlebarWBO(WBO10sWBO)
    _export_auction(ContextInfo)       # 2026-12-06：09:15~09:25 竞价全推（PC 请求驱动）
    _export_extended(ContextInfo)
    _export_contract_meta(ContextInfo)  # 2026-12-06：合约/状态/股东/板块元数据（10 分钟节流）
    _export_positions(ContextInfo)
    _export_account(ContextInfo)       # 2026-12-23：账户资金口径（PC 仓位额度校验用）
    _export_deals(ContextInfo)         # 2026-12-13：真实成交明细（持仓归因/巡诊用）
    _export_orders(ContextInfo)        # 2026-12-21：当前委托+状态（挂单实时监控/自动撤单用）
    _export_tick(ContextInfo)          # 2026-12-13：全池逐票实时快照（PC 实时价优先读它）
    path = os.path.join(ContextInfo.bridge_dir, 'orders.json')
    try:
        with open(path, 'r', encoding='utf-8') as f:
            doc = json.load(f)
    except Exception:
        return
    meta = doc.get('meta') or {}
    #  2026-11-19 WBO
    #    meta.live=True   WBO live=True WBO   HMACWBO   WBO/WBO
    if not meta.get('live') or not meta.get('token'):
        return
    # 2026-11-30 short-circuit: nothing pending -> return before any gate logging.
    # Gates used to run BEFORE the per-order consumed/processed filter, so a stale
    # orders.json (all orders consumed) wrote one BLOCKED per poll and flooded
    # fills.json (500-row ring buffer), pushing real DEAL records out of the window.
    _processed = getattr(ContextInfo, 'processed', None)
    if _processed is None:
        _processed = set()
        ContextInfo.processed = _processed
    _pending = False
    for _o in (doc.get('orders') or []):
        _k = str(_o.get('id') or (str(_o.get('qmt_code')) + str(_o.get('price')) + str(_o.get('qty'))))
        if _k in _processed or _o.get('consumed'):
            continue
        _pending = True
        break
    if not _pending:
        return
    #  WBOPC WBO live=FalseQMT WBO
    try:
        hb_path = os.path.join(ContextInfo.bridge_dir, 'live_heartbeat.json')
        with open(hb_path, 'r', encoding='utf-8') as f:
            hb = json.load(f)
        if not hb.get('live') or (time.time() - float(hb.get('ts', 0))) > 30:
            _block_alert(ContextInfo, 'WBO/WBO(>30s)WBO')
            return
    except Exception:
        _block_alert(ContextInfo, 'WBO/WBOfail-closed WBO')
        return
    # -b 2026-11-20 WBOmeta.sim / WBO.sim WBO = WBO
    #   WBO"WBO"user_order_id WBO
    #   sim 标记来自 PC 侧账号属性 sim_account（meta.sim / hb.sim / sim_mode.flag），非本地开关
    sim_mode = bool(meta.get('sim')) or bool(hb.get('sim'))
    try:
        with open(os.path.join(ContextInfo.bridge_dir, 'sim_mode.flag'), 'r', encoding='utf-8') as f:
            sim_mode = sim_mode or bool(json.load(f).get('sim'))
    except Exception:
        pass
    token = str(meta['token'])
    #  HMAC WBOtoken = ts|account|strategy|sigQMT WBO
    parts = token.split('|')
    if len(parts) != 4:
        _append_fill({'status': 'BLOCKED', 'reason': 'tokenWBO'})
        return
    ts, tacc, tst, sig = parts
    try:
        if abs(time.time() - float(ts)) > 30:
            _append_fill({'status': 'BLOCKED', 'reason': 'tokenWBO(>30s)'})
            return
    except Exception:
        _append_fill({'status': 'BLOCKED', 'reason': 'tokenWBO'})
        return
    # WBO2026-11-20 WBO
    #   (a) qmt_hmac.key = PC WBO sha256(secret) 32WBO -> WBO key
    #   (b) WBO .secret_pass WBO -> WBO sha256  key
    try:
        with open(os.path.join(ContextInfo.bridge_dir, 'qmt_hmac.key'), 'rb') as f:
            raw = f.read().strip()
    except Exception:
        _append_fill({'status': 'BLOCKED', 'reason': 'qmt_hmac.key WBOfail-closed'})
        return
    body_bytes = ('|'.join(parts[:3])).encode('utf-8')
    key_candidates = [raw, hashlib.sha256(raw).digest()]
    ok_sig = any(hmac.compare_digest(sig, hmac.new(k, body_bytes, hashlib.sha256).hexdigest())
                 for k in key_candidates)
    if not ok_sig:
        _append_fill({'status': 'BLOCKED', 'reason': 'tokenWBO'})
        return
    if tacc != ACCOUNT_ID or tst != STRATEGY_NAME:
        _append_fill({'status': 'BLOCKED', 'reason': 'tokenWBO/WBO'})
        return
    #  token WBO = WBO ID WBO3WBO
    batch = '|'.join(parts[:3])
    if not hasattr(ContextInfo, 'batch') or ContextInfo.batch != batch:
        ContextInfo.batch = batch
        # WBO processed -- WBO"WBO"WBO id WBO
    #  WBO meta WBOGUI WBO
    limit = float(meta.get('max_order_amount') or MAX_ORDER_AMOUNT)
    _log('POLL_ORDERS', n=len(doc.get('orders') or []), sim=sim_mode, limit=limit)
    consumed_now = set()

    # 2026-12-07：双 WBO 下单实例防护（PC 侧无 SDK 可停运行中实例，只能fail-closed到数据层）。
    # 两个模型交易实例各有独立的 ContextInfo.processed，若同一轮各读到同一份
    # orders.json，同一笔会被 passorder 两次。报单前二次读盘做 CAS 前置确认：
    # 另一实例已经 _mark_consumed 写回则本实例跳过（不写 fills，避免污染状态统计）。
    def _still_pending(_key):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                _d2 = json.load(f)
            for _x in (_d2.get('orders') or []):
                if str(_x.get('id') or '') == _key:
                    return not _x.get('consumed')
        except Exception:
            pass
        return True  # 读不到不阻断，live/token/心跳/HMAC 等安全闸一个都不放宽

    for o in (doc.get('orders') or []):
        key = str(o.get('id') or (str(o.get('qmt_code')) + str(o.get('price')) + str(o.get('qty'))))
        if key in ContextInfo.processed or o.get('consumed'):
            continue
        # 2026-12-25 用户定稿：WBO.py 只是策略执行器，不添加任何业务限制；
        # 账户筛选（仅 QMT 账户信号推 QMT）在 PC 侧完成。
        # 2026-11-23 P1-5WBO--WBO
        _ots = str(o.get('ts') or '')
        if _ots:
            _today = time.strftime('%Y-%m-%d')
            if _ots[:10] != _today:
                _append_fill({'id': key, 'status': 'EXPIRED', 'reason': 'WBO(%s)' % _ots[:10],
                              'code': o.get('qmt_code') or '', 'qty': 0, 'price': 0})
                ContextInfo.processed.add(key); consumed_now.add(key)
                continue
        code = o.get('qmt_code') or ''
        side = str(o.get('side') or 'buy').lower()
        qty = int(o.get('qty') or 0)
        price = float(o.get('price') or 0)
        amount = qty * price
        if not code or qty <= 0 or price <= 0 or not ACCOUNT_ID:
            _append_fill({'id': key, 'status': 'REJECTED', 'reason': 'WBO/WBO',
                          'code': code, 'qty': qty, 'price': price})
            ContextInfo.processed.add(key); consumed_now.add(key); continue
        _tag = str(o.get('tag') or '')
        _cb_allowed = _tag.startswith('CB|') and _is_convertible_bond(code)
        if MAIN_BOARD_ONLY and not is_buyable(code) and not _cb_allowed:
            _append_fill({'id': key, 'status': 'REJECTED', 'reason': 'WBOUI WBO',
                          'code': code, 'qty': qty, 'price': price})
            ContextInfo.processed.add(key); consumed_now.add(key); continue
        if amount > limit:
            _append_fill({'id': key, 'status': 'REJECTED',
                          'reason': 'WBO%.0f>WBO%.0f' % (amount, limit),
                          'code': code, 'qty': qty, 'price': price})
            ContextInfo.processed.add(key); consumed_now.add(key); continue
        # 双实例 CAS：另一实例已消费 → 本实例静默跳过，绝不重复报单
        if not _still_pending(key):
            ContextInfo.processed.add(key)
            continue
        # opType: 23  / 24 WBOorderType 1101 WBOprType 11 WBOquickTrade 2 WBO
        op = 23 if side == 'buy' else 24
        # 2026-11-19WBO userOrderIdWBO dealInfo.m_strRemark WBO
        # PC WBO/WBO qmt_live WBO
        # 2026-11-20 WBO tag/keyWBO remark WBORDER_ID_MAP WBO
        # 2026-12-21：逐票实盘/模拟——订单可带 sim 字段覆盖全局账号属性
        #   （实盘 B|/S|，模拟 BS|/SS|；未带则沿用 sim_mode）
        _osim = o.get('sim')
        _sim = sim_mode if _osim is None else bool(_osim)
        _pfx = ('BS|' if side == 'buy' else 'SS|') if _sim else (('B|' if side == 'buy' else 'S|'))
        user_order_id = _pfx + str(o.get('tag') or key)
        try:
            _log('SUBMIT', code=code, side=side, qty=qty, price=price,
                 user_order_id=user_order_id, sim=_sim)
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
        # 2026-11-19WBO consumed=falseWBO processed
    if consumed_now:
        try:
            _mark_consumed(ContextInfo, path, doc, consumed_now)
        except Exception as e:
            _append_fill({'status': 'WARN', 'reason': 'consumedWBO: %s' % e})


def deal_callback(ContextInfo, dealInfo):
    """WBO-> WBO fills.jsonWBO PC WBO"""
    try:
        code = dealInfo.m_strInstrumentID + '.' + dealInfo.m_strExchangeID
        remark = getattr(dealInfo, 'm_strRemark', '') or ''
        #  userOrderId WBOB| buy / S| sellWBO
        side = ''
        for p in ('BS|', 'B|'):
            if remark.startswith(p):
                side = 'buy'; break
        if not side:
            for p in ('SS|', 'S|'):
                if remark.startswith(p):
                    side = 'sell'; break
        if not side and dealInfo.m_nVolume < 0:
            side = 'sell'  # WBO
        _log('DEAL', code=code, qty=int(dealInfo.m_nVolume),
             price=float(dealInfo.m_dPrice), side=side, remark=remark)
        _append_fill({'status': 'DEAL', 'code': code,
                      'qty': int(dealInfo.m_nVolume), 'price': float(dealInfo.m_dPrice),
                      'side': side, 'remark': remark})
        # 2026-11-27：模拟成交持久台账（fills 500条会滚动丢失，positions_export 只有真实账户）
        if side in ('buy', 'sell') and str(remark).startswith(('BS|','SS|','B|','S|')):
            try:
                _sp = os.path.join(_bridge_dir(), 'sim_positions.json')
                _doc = {'ts': time.time(), 'positions': {}}
                if os.path.exists(_sp):
                    _doc = json.load(open(_sp, encoding='utf-8'))
                _bare = code.split('.')[0]
                _q = abs(int(dealInfo.m_nVolume)); _px = float(dealInfo.m_dPrice)
                _h = (_doc.get('positions') or {}).setdefault(_bare,
                      {'code': code, 'qty': 0, 'cost': 0.0, 'trades': 0})
                if side == 'buy':
                    _h['cost'] = (_h['cost']*_h['qty'] + _px*_q) / (_h['qty']+_q)
                    _h['qty'] += _q
                else:
                    _h['qty'] = max(0, _h['qty'] - _q)
                _h['trades'] += 1
                _doc['ts'] = time.time()
                _tmp = _sp + '.tmp'
                json.dump(_doc, open(_tmp, 'w', encoding='utf-8'), ensure_ascii=False)
                os.replace(_tmp, _sp)
                _log('SIM_POSITION', code=code, side=side, qty=_q)
            except Exception:
                pass
    except Exception:
        pass


def order_callback(ContextInfo, orderInfo):
    """WBO50WBO/55WBO/56WBO/57WBO"""
    try:
        # 2026-11-20WBO remark->order_id WBO
        remark = getattr(orderInfo, 'm_strRemark', '') or ''
        oid = getattr(orderInfo, 'm_strOrderSysID', '') or getattr(orderInfo, 'm_strOrderID', '')
        status = int(orderInfo.m_nOrderStatus)
        if remark and oid:
            ORDER_ID_MAP[remark] = oid
        _log('ORDER_STATUS', remark=remark, oid=oid, status=status)
        try:
            _append_order_event({
                'ts': time.time(), 'time': time.strftime('%Y-%m-%d %H:%M:%S'),
                'remark': remark, 'order_id': str(oid), 'status': status,
                'status_text': _order_status_text(status),
                'code': (getattr(orderInfo, 'm_strExchangeID', '') or '').lower() +
                        (getattr(orderInfo, 'm_strInstrumentID', '') or ''),
                'qty': int(getattr(orderInfo, 'm_nVolumeTotalOriginal', 0) or 0),
                'traded': int(getattr(orderInfo, 'm_nVolumeTraded', 0) or 0),
                'price': float(getattr(orderInfo, 'm_dLimitPrice', 0) or 0),
            })
        except Exception:
            pass
        if status == 57:
            _append_fill({'status': 'INVALID',
                          'code': getattr(orderInfo, 'm_strInstrumentID', ''),
                          'reason': getattr(orderInfo, 'm_strErrorMsg', '')})
    except Exception:
        pass


def handlebar(ContextInfo):
    """WBOrun_time WBOhandlebar WBO

    2026-11-20WBO[WBO]WBO [quote]start simulation mode
    fills.json WBO--run_time WBOhandlebar WBO/WBO
    WBOprocessed WBO run_time WBO
    """
    try:
        resonance_poll(ContextInfo)
        _export_market_data(ContextInfo)
    except Exception:
        pass

# ===== END OF WBO =====
