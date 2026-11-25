# coding:gbk
"""QMT 内置 Python 策略：共振交易文件桥接执行器（2026-11-18）。

部署方法：
  1. QMT 客户端 -> 模型研究 -> Python 模型 -> 新建策略 -> 粘贴本文件；
  2. 在 init() 里把 ACCOUNT_ID 改成你的资金账号（或从界面参数读）；
  3. 启动策略（模拟/实盘均可）。PC exe[共振交易]页下单时写 data/_qmt_bridge/orders.json，
     本策略 run_time 每 CHECK_INTERVAL_SEC 秒读一次 -> passorder -> 成交回调写回 fills.json。

安全：
  - 本脚本只读 orders.json，不改 PC 配置；账号只从 UI/常量来，密码不落盘（QMT 客户端登录态）。
  - prType=11（指定价）、quickTrade=2（定时器回调必须传 2，传 0/1 会被丢弃）。
  - 主板限制由 PC 侧负责（main_board_only），本脚本再兜底校验一次。
"""
import json
import os
import time
import hashlib
import hmac

# ── 用户在 UI 填好后会同步到这些常量；也可在 QMT 模型参数界面直接改 ──
ACCOUNT_ID = '910900002205'           # 银泰证券资金账号（2026-11-19 已填）
STRATEGY_NAME = 'StockAnalysisResonance'
# 2026-11-20：委托号映射 remark->order_id（由 order_callback 填充，供撤单用）
ORDER_ID_MAP = {}
CHECK_INTERVAL_SEC = 10
MAX_ORDER_AMOUNT = 30000.0
MAIN_BOARD_ONLY = True
# 2026-11-19：BRIDGE_DIR 改为智能探测（见 _bridge_dir），无需手填绝对路径。
# RECORDED_REPO = 当前仓库根（自动探测失败时的首选），换机后脚本会扫描各盘。
RECORDED_REPO = r'E:\Android\StockAnalysis'

# QMT 内置全局：ContextInfo 由客户端注入


def _bridge_dir():
    """智能探测 PC 仓库的 data/_qmt_bridge（2026-11-19）。

    脚本粘贴进 QMT 后 __file__ 指向 QMT 模型目录，无法推断仓库位置；旧版硬编码
    D:\\StockAnalysis 换机/改路径就失效。现按优先级探测，找到含 data\\_qmt_bridge 的仓库：
      ① 环境变量 STOCKANALYSIS_ROOT
      ② RECORDED_REPO（部署时记录的仓库根）
      ③ 遍历本机所有盘符 X:\\Android\\StockAnalysis
      ④ 遍历所有盘符根下 StockAnalysis
    全部找不到时回退 RECORDED_REPO（init 会打印醒目错误提示）。
    """
    import os
    sub = os.path.join('data', '_qmt_bridge')

    def ok(root):
        return bool(root) and os.path.isdir(os.path.join(root, sub))

    cands = [os.environ.get('STOCKANALYSIS_ROOT', ''), RECORDED_REPO]
    # 扫描所有盘符（Windows），找 X:\Android\StockAnalysis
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
    """600/601/603/605.SH + 000/001/002/003.SZ；排除科创/创业/北交。"""
    if '.' not in code:
        return False
    num, mkt = code.split('.')
    return (mkt == 'SH' and num[:3] in ('600', '601', '603', '605')) or \
           (mkt == 'SZ' and num[:3] in ('000', '001', '002', '003'))


def _log(action, **kw):
    """关键操作统一日志（2026-11-20）：QMT 日志窗口可直接看到选股/下单/撤单/轮询。"""
    try:
        parts = ["[StockAnalysis][%s]" % action]
        for k, v in kw.items():
            parts.append("%s=%s" % (k, v))
        print(" ".join(parts))
    except Exception:
        pass


def _append_fill(rec):
    """成交/拒单写回 fills.json（供 PC GUI 显示）。"""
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
    """把 QMT 内置策略的实时行情导出到桥接目录（2026-11-20，供 exe/PC 间接取实时数据）。

    外部 Python 的 xtquant 连不上客户端，但 QMT 内置策略能取数 -> 由本策略桥接导出。
    用 ContextInfo.get_full_tick（实时快照）拿最新价；get_market_data_ex 拿日K补充。
    导出 data/_qmt_bridge/market_snapshot.json：{ts,time,source,index_*,stock_*}。
    失败静默（不影响下单主链）。每 10 秒写一次；成功时打印指数价到 QMT 日志便于诊断。
    """
    now = time.time()
    if getattr(ContextInfo, '_last_export', 0) and now - ContextInfo._last_export < 10:
        return
    ContextInfo._last_export = now
    try:
        d = {'ts': now, 'time': time.strftime('%Y-%m-%d %H:%M:%S'), 'source': 'QMT'}
        # ① 实时快照（首选）：指数 + 常用基准股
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
                _stock_syms = ('600000', '000001SZ')  # 个股清单（指数用 index_）
                d[('stock_' if (sym in ('600000.SH',)) else 'index_') + key] = rec
        except Exception:
            pass
        # ② 日K最近2根（补充，非必须）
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
        # 诊断：每10秒打一行指数价，用户可从 QMT 日志确认实时数据是否取到
        _idx = d.get('index_000001') or {}
        if _idx.get('last'):
            print('[StockAnalysis] market_snapshot OK sh=%.2f @%s' % (_idx['last'], d['time']))
        # 2026-11-21 反转桥接：读 PC 导出的股池(pool_export.json)，分批遍历取K线
        try:
            _pp = os.path.join(_bridge_dir(), 'pool_export.json')
            with open(_pp, "r", encoding="utf-8") as _f:
                _pool = json.load(_f)
            _codes = _pool.get("codes") or []
            # 分批：每轮处理 BATCH=8 只，轮询覆盖全池（避免单次66只×120根卡住QMT）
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
            # 合并到本地缓存（跨轮累积），避免每轮覆盖只留8只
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
        except Exception:
            pass
    except Exception:
        pass


def init(ContextInfo):
    ContextInfo.accid = ACCOUNT_ID
    if ACCOUNT_ID:
        ContextInfo.set_account(ACCOUNT_ID)
    ContextInfo.bridge_dir = _bridge_dir()
    ContextInfo.processed = set()      # 防重复消费
    ContextInfo.token = ''
    if not os.path.isdir(ContextInfo.bridge_dir):
        print('[StockAnalysis] [X] 桥接目录不存在，策略不会工作：', ContextInfo.bridge_dir,
              '-> 请确认 PC 仓库存在 data/_qmt_bridge，或设环境变量 STOCKANALYSIS_ROOT=仓库根路径')
        return
    # 2026-11-20 修：run_time 官方签名含第4参市场代码('SH')，旧版3参在部分QMT版本注册失败。
    # 起始时间用过去时间，确保立即生效。
    try:
        ContextInfo.run_time('resonance_poll', '{}nSecond'.format(max(1, CHECK_INTERVAL_SEC)),
                             '2020-01-01 00:00:00', 'SH')
    except Exception:
        # 兼容只接受3参的旧版QMT
        ContextInfo.run_time('resonance_poll', '{}nSecond'.format(max(1, CHECK_INTERVAL_SEC)),
                             '2020-01-01 00:00:00')
    # 2026-11-20 周期自检提示：日线周期盘中 handlebar 不触发，必须分笔线
    period = getattr(ContextInfo, 'period', None) or getattr(ContextInfo, 'cycle', None) or '未知'
    _log('INIT', account=ACCOUNT_ID, bridge=ContextInfo.bridge_dir)
    print('[StockAnalysis] init ok, bridge=', ContextInfo.bridge_dir,
          'account=', ACCOUNT_ID or '(未设置)', 'timer=OK',
          '| period=', period,
          '| 若周期为日线,盘中不会轮询!请在QMT策略运行界面选[分笔]周期')
    # 2026-11-20 修：init 取不到实时数据(手册§二)，且会霸占_last_export节流时间戳；只由 handlebar/after_init 导出


def _mark_consumed(ContextInfo, path, doc, keys):
    """消费后原子回写 consumed=True，防止 QMT 模型重启重放历史真单。

    2026-11-23 P1-4修：原实现用【轮询开始时的旧 doc】整体覆盖，
    会吞掉 PC 在本轮读取->回写之间新写入的订单（静默漏单）。
    改为[重读最新文件 -> 只标记 keys -> 原子回写]。
    """
    try:
        with open(path, 'r', encoding='utf-8') as f:
            latest = json.load(f)
    except Exception:
        latest = doc          # 重读失败才退回旧快照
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
    """处理 PC 侧撤单请求（2026-11-20）：读 cancel_orders.json，按 remark 撤单。

    修复竞态：撤单请求可能早于报单回调填充 ORDER_ID_MAP -> 找不到 order_id 时
    不硬撤、标记等待下一轮重试（最多 MAX_CANCEL_RETRY 轮），避免 CANCEL_FAILED 误报。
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
            # 委托回调还没到 -> 等下一轮（报单必然紧随其后）
            retry = int(c.get('retry') or 0) + 1
            c['retry'] = retry
            changed = True
            if retry <= 20:   # 最多等20轮（约10分钟@1m周期）
                _log('CANCEL_WAIT', remark=remark, retry=retry)
                continue
            # 超时仍未拿到 order_id -> 记失败并消费，避免永久堆积
            _log('CANCEL_TIMEOUT', remark=remark)
            _append_fill({'status': 'CANCEL_FAILED', 'remark': remark,
                          'reason': '等不到委托号(order_callback未回报)，可能未报单或已成交'})
            c['consumed'] = True
            continue
        try:
            ret = cancel(order_id, ACCOUNT_ID, ContextInfo)
            _log('CANCEL_RESULT', remark=remark, order_id=order_id, ret=ret)
            if ret != 0:
                _log('CANCEL_FAIL', remark=remark, ret=ret)
                c['retry'] = int(c.get('retry') or 0) + 1
                continue   # 不消费，下一轮重试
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
    """2026-11-23 修：get_trade_detail_data 是 QMT **全局函数**，不是 ContextInfo 的方法。

    正确签名：get_trade_detail_data(accountid, accounttype, datatype)
      accounttype: 'stock'/'credit'/'future'
      datatype:    'position'/'order'/'deal'/'account'
    若版本不支持或权限不足，静默跳过（不影响主链路）。
    """
    now=time.time()
    if getattr(ContextInfo,"_last_pos",0) and now-ContextInfo._last_pos<60: return
    ContextInfo._last_pos=now
    rows=[]
    try:
        # 全局函数（QMT 内置 Python 的全局命名空间）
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
        # 2026-11-23：任何异常都不影响主链路（下单/行情导出）
        _log('POSITIONS_SKIP', err=str(e)[:80])


def _export_extended(ContextInfo):
    """2026-11-22 丰富化：导出板块成分/市场情绪/账户资金（均用文档明确接口，节流120秒）。"""
    now=time.time()
    if getattr(ContextInfo,"_last_ext",0) and now-ContextInfo._last_ext<120: return
    ContextInfo._last_ext=now
    out={}
    # ① 板块列表（get_sector_list，文档§）
    try:
        _gsl=globals().get('get_sector_list')
        secs=_gsl() if _gsl else None
        if secs is None:
            # 2026-11-23：QMT部分版本全局命名空间无 get_sector_list，
            # 回退读本地板块映射（data/params/wave_profiles/index.json 的 sector 键）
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
    # ② 全市场情绪：get_full_tick 遍历主要指数+权重股统计涨跌家数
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
    # ③ 账户资金（query 类接口，若版本支持）
    try:
        acct=getattr(ContextInfo,"account",None) or ACCOUNT_ID
        # 不同版本接口名不同，逐个尝试；失败不影响主链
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
    """2026-11-22 任务2：导出1分钟K线供PC做T/分时分析（每轮10只，节流60秒）。"""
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
    """定时器回调：先处理撤单 -> 读 orders.json -> 校验 live+token -> passorder。"""
    process_cancels(ContextInfo)
    _export_minute(ContextInfo)
    _export_market_data(ContextInfo)   # 2026-11-22 P0修：日线周期下handlebar不触发，定时器兜底(内部10s节流)
    _export_extended(ContextInfo)
    _export_positions(ContextInfo)
    path = os.path.join(ContextInfo.bridge_dir, 'orders.json')
    try:
        with open(path, 'r', encoding='utf-8') as f:
            doc = json.load(f)
    except Exception:
        return
    meta = doc.get('meta') or {}
    # ★ 2026-11-19 安全加固：四重校验，全部通过才报单
    #   ① meta.live=True  ② 三闸心跳 live=True 且未过期  ③ HMAC验签  ④ 账号/策略名匹配
    if not meta.get('live') or not meta.get('token'):
        return
    # ① 闸状态心跳（PC 关闸后立即写 live=False，QMT 下轮即停报，撤回旧指令）
    try:
        hb_path = os.path.join(ContextInfo.bridge_dir, 'live_heartbeat.json')
        with open(hb_path, 'r', encoding='utf-8') as f:
            hb = json.load(f)
        if not hb.get('live') or (time.time() - float(hb.get('ts', 0))) > 30:
            _append_fill({'status': 'BLOCKED', 'reason': '三闸心跳关闭/过期(>30s)，拒绝报单'})
            return
    except Exception:
        _append_fill({'status': 'BLOCKED', 'reason': '三闸心跳文件缺失/损坏，fail-closed 拒绝报单'})
        return
    # ①-b 2026-11-20 模拟桥接标记：meta.sim / 心跳.sim 为真 = 模拟闸签发，
    #   仅用于给成交回填标"模拟"、user_order_id 加前缀；不改变放行判定
    #   （放行仍由四重校验 + PC 闸决定，真闸 LIVE_RESONANCE 与模拟闸 QMT_SIM_BRIDGE 都签发合法 token）。
    sim_mode = bool(meta.get('sim')) or bool(hb.get('sim'))
    try:
        with open(os.path.join(ContextInfo.bridge_dir, 'sim_mode.flag'), 'r', encoding='utf-8') as f:
            sim_mode = sim_mode or bool(json.load(f).get('sim'))
    except Exception:
        pass
    token = str(meta['token'])
    # ② HMAC 验签（token = ts|account|strategy|sig，QMT 无法自造）
    parts = token.split('|')
    if len(parts) != 4:
        _append_fill({'status': 'BLOCKED', 'reason': 'token格式非法'})
        return
    ts, tacc, tst, sig = parts
    try:
        if abs(time.time() - float(ts)) > 30:
            _append_fill({'status': 'BLOCKED', 'reason': 'token过期(>30s)'})
            return
    except Exception:
        _append_fill({'status': 'BLOCKED', 'reason': 'token时间戳非法'})
        return
    # 密钥兼容两种部署（2026-11-20 修）：
    #   (a) qmt_hmac.key = PC 生成的 sha256(secret) 原始32字节 -> 直接当 key；
    #   (b) 旧部署复制的是 .secret_pass 原文 -> 对内容 sha256 得 key。
    try:
        with open(os.path.join(ContextInfo.bridge_dir, 'qmt_hmac.key'), 'rb') as f:
            raw = f.read().strip()
    except Exception:
        _append_fill({'status': 'BLOCKED', 'reason': 'qmt_hmac.key 缺失，无法验签，fail-closed'})
        return
    body_bytes = ('|'.join(parts[:3])).encode('utf-8')
    key_candidates = [raw, hashlib.sha256(raw).digest()]
    ok_sig = any(hmac.compare_digest(sig, hmac.new(k, body_bytes, hashlib.sha256).hexdigest())
                 for k in key_candidates)
    if not ok_sig:
        _append_fill({'status': 'BLOCKED', 'reason': 'token签名不匹配（伪造？）'})
        return
    if tacc != ACCOUNT_ID or tst != STRATEGY_NAME:
        _append_fill({'status': 'BLOCKED', 'reason': 'token账号/策略名不匹配'})
        return
    # ③ token 相同 = 同一批次，不重置去重集；只有批次 ID 变化才重置（用签名前3段做批次键）
    batch = '|'.join(parts[:3])
    if not hasattr(ContextInfo, 'batch') or ContextInfo.batch != batch:
        ContextInfo.batch = batch
        # 注意：不再清空 processed -- 防止"换批次重放旧订单"，去重集按订单 id 永久保留（进程内）
    # ④ 单笔上限从 meta 读取（GUI 改限额即时生效，不再用硬编码常量）
    limit = float(meta.get('max_order_amount') or MAX_ORDER_AMOUNT)
    _log('POLL_ORDERS', n=len(doc.get('orders') or []), sim=sim_mode, limit=limit)
    consumed_now = set()
    for o in (doc.get('orders') or []):
        key = str(o.get('id') or (str(o.get('qmt_code')) + str(o.get('price')) + str(o.get('qty'))))
        if key in ContextInfo.processed or o.get('consumed'):
            continue
        # 2026-11-23 P1-5：当日有效性校验--拒绝跨日旧单（防策略重启重放历史真单）
        _ots = str(o.get('ts') or '')
        if _ots:
            _today = time.strftime('%Y-%m-%d')
            if _ots[:10] != _today:
                _append_fill({'id': key, 'status': 'EXPIRED', 'reason': '非当日订单(%s)' % _ots[:10],
                              'code': o.get('qmt_code') or '', 'qty': 0, 'price': 0})
                ContextInfo.processed.add(key); consumed_now.add(key)
                continue
        code = o.get('qmt_code') or ''
        side = str(o.get('side') or 'buy').lower()
        qty = int(o.get('qty') or 0)
        price = float(o.get('price') or 0)
        amount = qty * price
        if not code or qty <= 0 or price <= 0 or not ACCOUNT_ID:
            _append_fill({'id': key, 'status': 'REJECTED', 'reason': '参数不全/账号未设置',
                          'code': code, 'qty': qty, 'price': price})
            ContextInfo.processed.add(key); consumed_now.add(key); continue
        if MAIN_BOARD_ONLY and not _is_main_board(code):
            _append_fill({'id': key, 'status': 'REJECTED', 'reason': '非主板标的（UI 主板开关）',
                          'code': code, 'qty': qty, 'price': price})
            ContextInfo.processed.add(key); consumed_now.add(key); continue
        if amount > limit:
            _append_fill({'id': key, 'status': 'REJECTED',
                          'reason': '单笔金额%.0f>上限%.0f' % (amount, limit),
                          'code': code, 'qty': qty, 'price': price})
            ContextInfo.processed.add(key); consumed_now.add(key); continue
        # opType: 23 买 / 24 卖；orderType 1101 按股；prType 11 指定价；quickTrade 2 定时器必须
        op = 23 if side == 'buy' else 24
        # 2026-11-19：把买卖方向编码进 userOrderId，成交回调 dealInfo.m_strRemark 可带回，
        # PC 侧据此判断加仓/减仓（否则成交记录无方向，无法回写 qmt_live 持仓）。
        # 2026-11-20 修：模拟单也带 tag/key（否则所有模拟单 remark 相同，ORDER_ID_MAP 互相覆盖）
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
        # 2026-11-19：失败单保持 consumed=false，下轮可重试（不计入 processed）
    if consumed_now:
        try:
            _mark_consumed(ContextInfo, path, doc, consumed_now)
        except Exception as e:
            _append_fill({'status': 'WARN', 'reason': 'consumed回写失败: %s' % e})


def deal_callback(ContextInfo, dealInfo):
    """成交回调（仅实盘）-> 写回 fills.json，带买卖方向供 PC 回写持仓。"""
    try:
        code = dealInfo.m_strInstrumentID + '.' + dealInfo.m_strExchangeID
        remark = getattr(dealInfo, 'm_strRemark', '') or ''
        # 从 userOrderId 前缀解析方向（B| buy / S| sell）；无前缀时按成交数量符号兜底
        side = ''
        for p in ('BS|', 'B|'):
            if remark.startswith(p):
                side = 'buy'; break
        if not side:
            for p in ('SS|', 'S|'):
                if remark.startswith(p):
                    side = 'sell'; break
        if not side and dealInfo.m_nVolume < 0:
            side = 'sell'  # 兜底：负成交量为卖
        _log('DEAL', code=code, qty=int(dealInfo.m_nVolume),
             price=float(dealInfo.m_dPrice), side=side, remark=remark)
        _append_fill({'status': 'DEAL', 'code': code,
                      'qty': int(dealInfo.m_nVolume), 'price': float(dealInfo.m_dPrice),
                      'side': side, 'remark': remark})
    except Exception:
        pass


def order_callback(ContextInfo, orderInfo):
    """委托状态回调（50已报/55部成/56已成/57废单）。"""
    try:
        # 2026-11-20：捕获 remark->order_id 映射供撤单；关键状态打日志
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
    """兜底驱动：run_time 定时器在部分环境未注册时，handlebar 也调一次轮询。

    2026-11-20：用户实测编辑器[模拟模式]日志只有 [quote]start simulation mode、
    fills.json 不生成--run_time 在该模式不触发。handlebar 在实盘/模拟运行下会触发，
    作为兜底保证至少能轮询（processed 去重，与 run_time 重复调用安全）。
    """
    try:
        resonance_poll(ContextInfo)
        _export_market_data(ContextInfo)
    except Exception:
        pass
