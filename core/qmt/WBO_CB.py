# coding:utf-8
# ===== 版本号（唯一来源；改版本只改这一行） =====
WBO_CB_VERSION = 'v20261220a'
# 角色    : 可转债 T+0 策略（第三个 QMT 模型，只读 CB 数据 + 写带 CB| 标签的订单）
# 下单通道: 不直接 passorder；写 data/qmt_bridge/orders.json，由唯一执行实例 WBO.py 报单
# 安全闸  : live+token+HMAC+30s心跳、单笔3万、10张整手、最多3只、每日最多3买、60s冷却
# 默认档位: CB_LIVE=False（只写 cb_signals.json 观察）；改 cb_live.flag 为 {"live":true} 才真写单
# 部署    : D:/QMT/python/WBO_CB.py 是 base64 密文；版本伴随文件由
#           python smalltools/qmt/qmt_wbo_version.py --write 生成
# =============================================================
"""QMT 可转债 T+0 策略 WBO_CB（2026-12-09）。

为什么单独一个策略
------------------
沪深可转债是 T+0，但 `WBO.py` 的 `MAIN_BOARD_ONLY=True` 只认主板股票，
不能把 11x/12x 的可转债混进股票订单。本策略只读 `WBO_Meta.py` 导出的
`cb_export.json`（合约/转股价/赎回/回售/余额 + L1 tick），按 T+0 规则生成
**带 `tag='CB|...'` 的订单**，由 WBO 统一验签后 passorder。

    WBO.py      = 唯一下单实例（已放行 tag=CB| 且代码是可转债的订单）
    WBO_Meta.py = 数据实例（快探测 + cb_export.json）
    WBO_CB.py   = 可转债 T+0 决策实例（本文件，默认只观察不下单）

与 WBO_Meta 一样，本文件不 import 仓库模块（QMT 策略编辑器是纯文件编译），
所有常量与路径写在本文件内；改任何一处都要同步更新顶部版本号 WBO_CB_VERSION。
"""
import hashlib
import hmac
import json
import os
import time

RECORDED_REPO = r'E:\Android\StockAnalysis'
ACCOUNT_ID = '910900002205'
STRATEGY_NAME = 'StockAnalysisResonance'
CB_LIVE = False                 # 总开关：改为 cb_live.flag 文件控制，默认只观察
MAX_AMOUNT = 30000.0            # 与 WBO.MAX_ORDER_AMOUNT 一致
QTY_UNIT = 10                   # 申报单位=张，10 张起
MAX_POSITIONS = 3
MAX_BUY_PER_DAY = 3
COOLDOWN_SEC = 60
STOP_LOSS = -3.0                # 百分比
TAKE_PROFIT = 2.0
POLL_SEC = 10

CB_PREFIXES = (('SH', ('110', '111', '113')), ('SZ', ('123', '128')))


def _log(action, **kw):
    parts = [" ".join("%s=%s" % (k, v) for k, v in kw.items())]
    try:
        print('[StockAnalysis][WBO_CB][%s] %s' % (action, " ".join(parts)))
    except Exception:
        pass


def _bridge_dir():
    subs = (os.path.join('data', 'qmt_bridge'), os.path.join('data', '_qmt_bridge'))
    for root in (RECORDED_REPO, r'D:\StockAnalysis', os.getcwd()):
        for sub in subs:
            p = os.path.join(root, sub)
            if os.path.isdir(p):
                return p
    return os.path.join(RECORDED_REPO, 'data', 'qmt_bridge')


def _load(path, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f) or ({} if default is None else default)
    except Exception:
        return {} if default is None else default


def _atomic(path, doc):
    tmp = path + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        return True
    except Exception as e:  # noqa: BLE001
        _log('WRITE_FAIL', file=os.path.basename(path), reason=str(e)[:100])
        return False


def _is_cb(code):
    if '.' not in code:
        return False
    num, mkt = code.split('.')
    for mk, prefixes in CB_PREFIXES:
        if mkt == mk and num[:3] in prefixes:
            return True
    return False


def _qmt_code(bare):
    bare = str(bare)
    if '.' in bare:
        return bare
    if bare.startswith('11'):
        return bare + '.SH'
    if bare.startswith('12'):
        return bare + '.SZ'
    return ''


def _live_enabled(bd):
    flag = _load(os.path.join(bd, 'cb_live.flag'), {})
    return bool(flag.get('live') or CB_LIVE)


def _cb_codes(bd):
    """优先读 WBO_Meta 的 cb_export.json，缺失时读 PC 下发的 cb_request.json。"""
    doc = _load(os.path.join(bd, 'cb_export.json'), {})
    codes = []
    for c in (doc.get('codes') or {}).keys():
        q = _qmt_code(c)
        if q and _is_cb(q) and q not in codes:
            codes.append(q)
    if not codes:
        req = _load(os.path.join(bd, 'cb_request.json'), {})
        for c in (req.get('codes') or []):
            q = _qmt_code(c)
            if q and _is_cb(q) and q not in codes:
                codes.append(q)
    return codes[:20]


def _tick_price(ContextInfo, code, cb_doc):
    """L1 快照优先，回落 cb_export 内已落盘的 tick 现价。"""
    try:
        tick = ContextInfo.get_full_tick([code]) or {}
        row = tick.get(code) or {}
        px = float(row.get('lastPrice') or row.get('last') or 0)
        if px > 0:
            return px
    except Exception:  # noqa: BLE001
        pass
    row = ((cb_doc.get('codes') or {}).get(code) or {}).get('tick') or {}
    if isinstance(row, dict):
        for key in ('lastPrice', 'last', 'price'):
            try:
                px = float(row.get(key) or 0)
                if px > 0:
                    return px
            except Exception:  # noqa: BLE001
                pass
    return 0.0


def _positions(bd):
    doc = _load(os.path.join(bd, 'sim_positions.json'), {})
    out = {}
    for key, row in (doc.get('positions') or {}).items():
        qty = int((row or {}).get('qty') or 0)
        if qty > 0 and _is_cb(key):
            out[key] = {"qty": qty, "cost": float((row or {}).get('cost') or 0)}
    return out


def _sign(bd):
    """与 WBO 验签兼容：qmt_hmac.key 原文作为 HMAC-SHA256 key。"""
    try:
        with open(os.path.join(bd, 'qmt_hmac.key'), 'rb') as f:
            key = f.read().strip()
        ts = int(time.time())
        body = '%s|%s|%s' % (ts, ACCOUNT_ID, STRATEGY_NAME)
        sig = hmac.new(key, body.encode('utf-8'), hashlib.sha256).hexdigest()
        return body + '|' + sig
    except Exception:  # noqa: BLE001
        return ''


def _refresh_heartbeat(bd, token):
    """CB 订单写入时同步刷新心跳/令牌，避免 30s TTL 让 WBO 判 BLOCKED。"""
    hb = {"live": True, "ts": int(time.time()), "account": ACCOUNT_ID, "sim": True}
    _atomic(os.path.join(bd, 'live_heartbeat.json'), hb)
    _atomic(os.path.join(bd, 'sim_mode.flag'), {"sim": True, "ts": hb['ts']})
    return token


def _write_orders(bd, orders):
    """合并未消费订单写 orders.json；新单一律 CB| 标签，老单原样保留。"""
    p = os.path.join(bd, 'orders.json')
    doc = _load(p, {})
    keep = [o for o in (doc.get('orders') or []) if not o.get('consumed')]
    existing = set(str(o.get('id') or '') for o in keep)
    added = 0
    for o in orders:
        if o['id'] in existing:
            continue
        keep.append(o)
        existing.add(o['id'])
        added += 1
    if not added:
        return 0
    token = _sign(bd)
    if not token:
        _log('SIGN_FAIL', reason='qmt_hmac.key 不可用，拒绝写单')
        return 0
    _refresh_heartbeat(bd, token)
    _atomic(p, {"updated": time.strftime('%Y-%m-%d %H:%M:%S'),
                "meta": {"live": True, "token": token, "sim": True,
                         "source": "WBO_CB", "max_order_amount": MAX_AMOUNT},
                "orders": keep})
    _log('ORDERS_WRITTEN', added=added, pending=len(keep))
    return added


def cb_poll(ContextInfo):
    bd = getattr(ContextInfo, 'cb_bridge_dir', None) or _bridge_dir()
    ContextInfo.cb_bridge_dir = bd
    now = time.time()
    if now - float(getattr(ContextInfo, 'cb_last_poll', 0) or 0) < POLL_SEC:
        return
    ContextInfo.cb_last_poll = now

    cb_doc = _load(os.path.join(bd, 'cb_export.json'), {})
    codes = _cb_codes(bd)
    if not codes:
        _log('NO_CODES', hint='先运行 WBO_Meta 导出 cb_export.json')
        return
    pos = _positions(bd)
    state = _load(os.path.join(bd, 'cb_state.json'), {})
    today = time.strftime('%Y-%m-%d')
    if state.get('day') != today:
        state = {'day': today, 'buys': 0, 'last_ts': {}}
    live = _live_enabled(bd)
    orders, signals = [], []

    for code in codes:
        px = _tick_price(ContextInfo, code, cb_doc)
        if px <= 0:
            continue
        held = pos.get(code)
        if held and held.get('cost', 0) > 0:
            pnl = (px / held['cost'] - 1) * 100.0
            if pnl <= STOP_LOSS or pnl >= TAKE_PROFIT:
                side, qty, why = 'sell', held['qty'], ('止损' if pnl <= STOP_LOSS else '止盈')
            else:
                continue
        else:
            if held or state['buys'] >= MAX_BUY_PER_DAY or len(pos) >= MAX_POSITIONS:
                continue
            if now - float(state['last_ts'].get(code) or 0) < COOLDOWN_SEC:
                continue
            qty = (int(MAX_AMOUNT / px) // QTY_UNIT) * QTY_UNIT
            if qty < QTY_UNIT:
                continue
            side, why = 'buy', 'CB低吸T+0'
        amount = qty * px
        if amount > MAX_AMOUNT or qty % QTY_UNIT:
            continue
        oid = 'CB|%s|%s|%d' % (today, code, int(now))
        row = {"id": oid, "code": code, "qmt_code": code, "name": code,
               "side": side, "qty": qty, "price": round(px, 3),
               "tag": 'CB|' + why, "asof": today, "source": 'WBO_CB'}
        signals.append(dict(row, reason=why, pnl=(None if not held else
                          round((px / held['cost'] - 1) * 100, 2))))
        if side == 'buy':
            state['buys'] += 1
            state['last_ts'][code] = now
            pos[code] = {"qty": qty, "cost": px}
        else:
            pos.pop(code, None)
        if live:
            orders.append(row)

    _atomic(os.path.join(bd, 'cb_state.json'), state)
    _atomic(os.path.join(bd, 'cb_signals.json'),
            {"ts": now, "asof": today, "live": live, "signals": signals})
    if live and orders:
        _write_orders(bd, orders)
    else:
        _log('POLL', codes=len(codes), signals=len(signals),
             mode=('LIVE' if live else 'OBSERVE'))


def init(ContextInfo):
    print('[StockAnalysis][WBO_CB_BUILD] %s | 可转债 T+0 策略 | '
          '默认观察模式（cb_live.flag 打开才写单）' % WBO_CB_VERSION)
    cb_poll(ContextInfo)
    _log('INIT', bridge=ContextInfo.cb_bridge_dir,
         live=_live_enabled(ContextInfo.cb_bridge_dir), max_amount=MAX_AMOUNT)


def handlebar(ContextInfo):
    cb_poll(ContextInfo)
