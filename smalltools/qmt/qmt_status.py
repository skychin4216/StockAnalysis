# -*- coding: utf-8 -*-
"""QMT 全景状态汇总（2026-11-28）：CLI + exe UI 单一事实源。

把此前要靠多条命令/翻日志才能看到的信息收敛成一个 status dict：
  · QMT 策略版本 banner / 日志心跳 / 最近关键工作（KLINE_EXPORT / MINUTE_EXPORT /
    POSITIONS_EXPORT / QMT_HIST / SUBMIT / PASSORDER / DEAL）
  · 历史全历史导出进度 qmt_kline_store.json（只数/日期范围/根数）
  · 桥接文件新鲜度（orders/fills/kline_export/heartbeat/sim_positions）
  · 模拟盘对账（已报未成交 / 已成交）
  · 数据源开关 DATA_SOURCE 当前档位

用法：
  python smalltools/qmt/qmt_status.py            # 终端表格
  python smalltools/qmt/qmt_status.py --json     # 机器可读（exe UI 调用）
"""
from __future__ import print_function
import re
import argparse, datetime, glob, io, json, os, sys, time

# 2026-12-02：搬到 qmt/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_SRC_ROOT = os.path.dirname(_TOOLS)


def _find_root():
    """冻结 exe 时 __file__ 在 _internal/smalltools，ROOT 会错指 _internal。

    优先找真实仓库根（含 core/qmt/WBO.py + data/qmt_bridge），否则回退源码根。
    """
    cands = [os.environ.get('STOCKANALYSIS_ROOT', ''), _SRC_ROOT]
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    cands += [os.path.abspath(os.path.join(exe_dir, '..', '..', '..')),
              os.path.abspath(os.path.join(exe_dir, '..', '..', '..', '..')),
              r'E://Android//StockAnalysis', r'D://StockAnalysis']
    def _ok(c):
        if not c or not os.path.isdir(os.path.join(c, 'data')):
            return False
        if os.path.isfile(os.path.join(c, 'core', 'qmt', 'WBO.py')):
            return True
        # 2026-12-26 兜底：缺 core 时用 smalltools+data+AutoQuant 识别仓库根
        return (os.path.isdir(os.path.join(c, 'smalltools'))
                and os.path.isdir(os.path.join(c, 'AutoQuant')))
    for c in cands:
        if _ok(c):
            return c
    return _SRC_ROOT


ROOT = _find_root()
# 2026-12-12：冻结包不把源码路径塞进 sys.path（PYZ 已含全部模块；
# 混载仓库 .py 会让 exe 首帧渲染 Qt5Core 0xc0000409）。
if not getattr(sys, 'frozen', False):
    for _p in (_TOOLS, ROOT):
        if _p not in sys.path:
            sys.path.insert(0, _p)
HERE = _TOOLS
BR = os.path.join(ROOT, 'data', 'qmt_bridge')
try:
    from util import bootstrap as _bsq
    _QMT_LOG_DIR = os.path.join(_bsq.qmt_root(), 'userdata', 'log')
except Exception:  # noqa: BLE001
    _QMT_LOG_DIR = r'D:\QMT\userdata\log'
QMT_LOG_GLOB = os.path.join(_QMT_LOG_DIR, 'XtClient_FormulaOutput_*.log')

KEYWORDS = ('QMT_HIST', 'KLINE_EXPORT', 'MINUTE_EXPORT', 'POSITIONS_EXPORT',
            'HISTORY_EXPORT', 'WBO_BUILD', 'SUBMIT', 'SUBMIT_RESULT',
            'PASSORDER', 'DEAL', 'BLOCKED', 'FINANCIAL_EXPORT', 'EXTENDED_EXPORT',
            'AUCTION_EXPORT', 'META_EXPORT', 'META_EXPORT_FAIL',
            'META_FULL_EXPORT', 'CB_EXPORT', 'WBO_META_BUILD')

# 2026-12-16 用户口径：「[AUCTION_EXPORT] n=499」这类日志必须能查到**保存到哪里**。
# WBO.py 侧的日志已加 path=/bytes=（需在 QMT 里重新粘贴才生效），
# 这里做 PC 侧的**旁路映射**：不依赖 QMT 重编译，直接把导出 TAG → 落盘文件对上。
EXPORT_FILES = (
    ('AUCTION_EXPORT', 'auction_snapshot.json', '集合竞价快照'),
    ('POSITIONS_EXPORT', 'positions_export.json', '真实持仓'),
    ('DEALS_EXPORT', 'deals_export.json', '成交明细'),
    ('KLINE_EXPORT', 'kline_export.json', '当日K线'),
    ('MINUTE_EXPORT', 'minute_export.json', '分钟线'),
    ('TICK_EXPORT', 'tick_export.json', '全池实时快照'),
    ('EXTENDED_EXPORT', 'extended_export.json', '扩展信息(板块/涨跌家数)'),
    ('FINANCIAL_EXPORT', 'financial_export.json', '财务数据'),
    ('META_EXPORT', 'meta_full_export.json', '合约元数据'),
    ('MARKET_SNAPSHOT', 'market_snapshot.json', '指数快照'),
)


_JLOAD_CACHE = {}    # 绝对路径 -> ((mtime, size), doc)


def _jload(p, default=None):
    """读 JSON（带 mtime/size 缓存）。

    2026-12-13 性能修：一次 collect() 会重复读同一批桥接文件 **226 次**，
    其中 kline_history_export.json 6MB，光重复 json.loads 就 10s（QMT 页刷新卡死主因）。
    这里按 (mtime, size) 缓存，文件被 QMT 改写才重解析。
    """
    try:
        st = os.stat(p)
        key = (st.st_mtime, st.st_size)
        hit = _JLOAD_CACHE.get(p)
        if hit is not None and hit[0] == key:
            return hit[1]
        doc = json.load(io.open(p, encoding='utf-8'))
        _JLOAD_CACHE[p] = (key, doc)
        return doc
    except Exception:
        return {} if default is None else default


def _age(ts):
    try:
        return round(time.time() - float(ts), 1)
    except Exception:
        return None


def _fmt_time(ts):
    try:
        return datetime.datetime.fromtimestamp(float(ts)).strftime('%Y-%m-%d %H:%M:%S')
    except Exception:
        return '-'


def _norm_code(c):
    """统一成 sh600905 / sz000001 形式（取价与去重用）。

    兼容三种写法：`sh600905`（WBO 持仓导出）/ `600905.SH`（orders.json）/ `600905`。
    """
    s = str(c or '').strip().lower().replace(' ', '')
    if not s:
        return ''
    if '.' in s:
        a, b = s.split('.', 1)
        if a.isdigit() and b in ('sh', 'sz', 'bj'):
            return b + a
        s = s.replace('.', '')
    if len(s) == 8 and s[:6].isdigit() and s[6:] in ('sh', 'sz', 'bj'):
        return s[6:] + s[:6]
    if s.startswith(('sh', 'sz', 'bj')):
        return s
    if len(s) == 6 and s.isdigit():
        return ('sh' if s[0] in '659' else 'bj' if s[0] == '8' else 'sz') + s
    return s


def _deal_time(raw_time, deal_day):
    """QMT deals_export 的 HHMMSS 时间 → 完整 `YYYY-MM-DD HH:MM:SS`。

    2026-12-17：QMT 写时间时小时不补零——09:59:34 写成 `95934`（5 位），
    10:47:10 写成 `104710`（6 位）。原来 `len>=6` 判断会把 5 位的漏掉，
    成交页/持仓归因出现「95934」这种裸数字。左补零到 6 位即可。
    """
    t = str(raw_time or '').strip()
    if not deal_day:
        return t
    if t.isdigit() and 4 <= len(t) <= 6:
        t = t.zfill(6)
        return '%s %s:%s:%s' % (deal_day, t[:2], t[2:4], t[4:6])
    return t


def _code_name(code):
    """代码 → 中文名（data/code_names.json，缺失时回落 candidate_universe.names）。"""
    s = _norm_code(code)
    bare = s[2:] if s[:2] in ('sh', 'sz', 'bj') else s
    try:
        d = _jload(os.path.join(ROOT, 'data', 'code_names.json'), {}) or {}
        nm = str(d.get(bare) or d.get(s) or '')
        if nm:
            return nm
        # 2026-12-21：名表只从 kline_store 抽（~1700 只），持仓/成交里常有表外票
        # （如 sz003021 兆威机电）→ 名称列退化成代码；用全池 names 兜底。
        cu = _jload(os.path.join(ROOT, 'data', 'picks', 'candidate_universe.json'), {}) or {}
        names = cu.get('names') if isinstance(cu, dict) else None
        if isinstance(names, dict):
            return str(names.get(s) or names.get(bare) or '')
        return ''
    except Exception:  # noqa: BLE001
        return ''


def _order_source(o):
    """执行主体：选股 / 做T / 远程命令 / 可转债T+0 / 未标注。

    2026-12-25：QMT 报单的 remark / user_order_id 带方向前缀（实盘 B|/S|、模拟 BS|/SS|），
    如 588170 成交 remark='S|STEXIT|ETF反T|NET_REDUCE|...'。旧实现只判
    remark.startswith('STEXIT|')，被前缀挡住后落到 S| 分支误标成「选股」。
    现先剥前缀再分类，STEXIT（做T/解套/波段 pipeline）统一归「做T」。
    """
    tag = str((o or {}).get('tag') or '')
    oid = str((o or {}).get('id') or '')
    remark = str((o or {}).get('remark') or '')

    def strip_pfx(s):
        for p in ('BS|', 'SS|', 'B|', 'S|'):
            if s.startswith(p):
                return s[len(p):], p
        return s, ''

    rmp, pfx = strip_pfx(remark)
    idp, _ = strip_pfx(oid)
    tagp, _ = strip_pfx(tag)
    if any(x.startswith('CB|') for x in (tag, oid, rmp, idp, tagp)):
        return '可转债T+0'
    if any('FORCE' in x or x.startswith('FORCE|') for x in (tag, oid, remark, rmp, idp)):
        return '远程命令'
    if (any(x.startswith(('STEXIT', 'T|')) or 'STEXIT|' in x for x in (tagp, idp, rmp, tag, oid, remark))
            or 'T_' in tag or '做T' in tag or '做T' in remark):
        return '做T'
    if (any(x.startswith('AUTO|') for x in (oid, remark, idp, rmp))
            or tag in ('WBO主循环', 'dag', '选股') or pfx):
        return '选股'
    return '未标注'


def positions_detail():
    """持仓明细（2026-12-01 用户口径：QMT 持仓信息上 exe UI）。

    合并两路：
      · positions_export.json = QMT 真实账户（WBO._export_positions 每 60s 导出）
      · sim_positions.json    = 模拟成交累计（deal_callback 写的持久台账）
    真实账户优先，模拟只补它没有的票。现价走腾讯实时（rt_quote 一次批量），
    取不到就用成本价（市值=成本，浮亏 0），绝不显示 0 元假装有价。
    """
    rows = {}
    # 2026-12-13：优先读 SQLite 镜像（bridge_db 按 mtime 增量导入，读单表比反复 json.load 快一个量级）
    real = []
    try:
        from qmt import bridge_db as _bdb
        _bdb.sync()
        real = _bdb.positions()
    except Exception:  # noqa: BLE001
        real = []
    if not real:
        real = (_jload(os.path.join(BR, 'positions_export.json'), {}).get('positions') or [])
    for p in real:
        c = _norm_code(p.get('code'))
        qty = int(p.get('qty') or 0)
        if not c or qty <= 0:
            continue
        rows[c] = {'code': c, 'source': '真实(QMT)', 'real': True, 'qty': qty,
                   'can_use': int(p.get('can_use') if p.get('can_use') is not None else qty),
                   'avg': float(p.get('avg') or 0)}
    sim = (_jload(os.path.join(BR, 'sim_positions.json'), {}).get('positions') or {})
    for c, h in (sim or {}).items():
        cc = _norm_code(c)
        qty = int((h or {}).get('qty') or 0)
        if not cc or qty <= 0 or cc in rows:
            continue
        rows[cc] = {'code': cc, 'source': '模拟台账', 'real': False, 'qty': qty, 'can_use': qty,
                    'avg': float((h or {}).get('cost') or 0)}

    # 2026-12-30 修「早间打开 exe 账户管理持仓为空」：PC账户已移除后，
    # data/holdings.json 现在只存 qmt_live 真实持仓镜像（由 qmt_live.merge_into_view 维护）。
    # 早间 QMT 策略尚未导出 positions_export.json / bridge_db 为空时，用它兜底；
    # 严格标注 real=True + source='QMT本地镜像'，不再出现「PC台账(未成交)/real=False」。
    for h in (_jload(os.path.join(ROOT, 'data', 'holdings.json'), []) or []):
        if not isinstance(h, dict):
            continue
        if str(h.get('account') or 'qmt_live') != 'qmt_live':
            continue
        cc = _norm_code(h.get('code'))
        qty = int(h.get('qty') or 0)
        if not cc or qty <= 0 or cc in rows:
            continue
        rows[cc] = {'code': cc, 'source': 'QMT本地镜像', 'real': True, 'qty': qty,
                    'can_use': int(h.get('can_use') if h.get('can_use') is not None else qty),
                    'avg': float(h.get('avg') or h.get('cost') or 0)}

    codes = list(rows)
    q = {}
    if codes:
        try:
            from market.rt_quote import rt_quote
            q = rt_quote(codes) or {}
        except Exception:  # noqa: BLE001
            q = {}
    # 2026-12-31 用户口径：盘中用实时价，收盘后用当日收盘价；
    # 实时行情缺价/零涨跌时也用日线最近收盘与昨收补算，禁止回落成本价导致盈亏恒 0。
    now_hm = datetime.datetime.now().hour * 100 + datetime.datetime.now().minute
    closed = datetime.datetime.now().weekday() >= 5 or now_hm >= 1500
    daily = {}
    try:
        from kline import kline_store as KS
        fulls = [('sh' if c[0] in '569' else ('bj' if c[0] in '48' else 'sz')) + c for c in codes]
        st = KS.load_store_for(fulls, bars=5) or {}
        for k, v in st.items():
            sn = (v or {}).get('snaps') or []
            if len(sn) >= 2:
                pair = (float(sn[-1].get('close') or 0), float(sn[-2].get('close') or 0))
                daily[str(k)] = pair
                daily[str(k)[-6:]] = pair
    except Exception:  # noqa: BLE001
        pass
    # 名称兜底：委托/成交里带的 name（避免只显示裸代码）
    names = {}
    for o in (_jload(os.path.join(BR, 'orders.json'), {}).get('orders') or []):
        if o.get('name'):
            names[_norm_code(o.get('qmt_code') or o.get('code'))] = o['name']
    for f in (_jload(os.path.join(BR, 'fills.json'), {}).get('fills') or []):
        if f.get('name'):
            names[_norm_code(f.get('code'))] = f['name']

    out = []
    for c, r in rows.items():
        d = q.get(c) or {}
        rt_px = float(d.get('price') or 0)
        dc, dp = daily.get(c) or daily.get(str(c)[-6:]) or (0.0, 0.0)
        px = dc if (closed and dc > 0) else (rt_px if (not closed and rt_px > 0) else (dc or r['avg']))
        mv = r['qty'] * px
        pnl = (px - r['avg']) * r['qty'] if r['avg'] else 0.0
        chg = float(d.get('chg_pct') or 0)
        if abs(chg) < 1e-9 and dp > 0 and dc > 0:
            chg = (dc / dp - 1) * 100
        out.append(dict(r, name=d.get('name') or names.get(c) or _code_name(c) or c,
                        price=round(px, 3), mkt_val=round(mv, 2),
                        pnl=round(pnl, 2),
                        quote_time=str(d.get('time') or ''),  # 2026-12-17：行情时间透传，exe 状态栏显示
                        pnl_pct=round((px / r['avg'] - 1) * 100, 2) if r['avg'] else 0.0,
                        chg_pct=round(chg, 2)))
    out.sort(key=lambda x: -x['mkt_val'])
    return out


def positions_patrol(positions=None):
    """持仓归因巡诊（2026-12-13 用户口径）：每只持仓回答四件事——

      ① 具体到分钟时间点买入（QMT 委托 orders.json；没有则回落选股台账时刻）
      ② 现在盈亏多少（现价来自 positions_detail 的实时价）
      ③ 什么周期选股/什么信号满足的买入（pick_round_ledger → period/source）
      ④ 持有几天

    数据源优先级：QMT 委托（真实报单） > 选股轮台账（信号时刻） > 无记录。
    """
    pos = positions if positions is not None else positions_detail()
    # ① 真实成交优先（deals_export.json，2026-12-13 新增；QMT 策略需更新后才有）
    buys = {}
    _deals_doc = _jload(os.path.join(BR, 'deals_export.json'), {})
    _deal_ts = float(_deals_doc.get('ts') or 0)
    _deal_day = datetime.datetime.fromtimestamp(_deal_ts).strftime('%Y-%m-%d') if _deal_ts else ''
    for d in (_deals_doc.get('deals') or []):
        if str(d.get('side') or 'buy').lower() not in ('buy', 'b'):
            continue
        c = _norm_code(d.get('code'))
        if not c:
            continue
        rec = {'time': _deal_time(d.get('time'), _deal_day),
               'price': float(d.get('price') or 0),
               'qty': int(d.get('qty') or 0), 'tag': 'QMT成交', 'reason': ''}
        old = buys.get(c)
        if old is None or (rec['time'] and rec['time'] < old['time']):
            buys[c] = rec
    # ② 没有成交导出时回落买入委托（orders.json）
    for o in ([] if buys else (_jload(os.path.join(BR, 'orders.json'), {}).get('orders') or [])):
        if str(o.get('side') or 'buy').lower() not in ('buy', 'b'):
            continue
        c = _norm_code(o.get('qmt_code') or o.get('code'))
        if not c:
            continue
        rec = {'time': str(o.get('ts') or ''), 'price': float(o.get('price') or 0),
               'qty': int(o.get('qty') or 0), 'tag': str(o.get('tag') or ''),
               'reason': str(o.get('reason') or '')}
        old = buys.get(c)
        if old is None or (rec['time'] and rec['time'] < old['time']):
            buys[c] = rec
    # ③ 选股时刻/周期（挑每只票最近一次入选）
    picks = {}
    lp = os.path.join(ROOT, 'data', 'selection_records', 'engine_live', 'pick_round_ledger.jsonl')
    try:
        with io.open(lp, encoding='utf-8') as f:
            for ln in f:
                try:
                    d = json.loads(ln)
                except Exception:  # noqa: BLE001
                    continue
                for p in (d.get('picks') or []):
                    c = _norm_code(p.get('code'))
                    if not c:
                        continue
                    rec = {'picked_at': str(p.get('picked_at') or d.get('ts') or ''),
                           'period': str(p.get('period') or ''), 'source': str(p.get('source') or ''),
                           'price': float(p.get('price') or 0)}
                    old = picks.get(c)
                    if old is None or rec['picked_at'] > old['picked_at']:
                        picks[c] = rec
    except Exception:  # noqa: BLE001
        pass

    today = time.strftime('%Y-%m-%d')
    rows = []
    for p in pos:
        c = p['code']
        b = buys.get(c) or {}
        k = picks.get(c) or {}
        buy_price = float(b.get('price') or 0) or p.get('avg') or 0
        px = float(p.get('price') or 0) or buy_price
        buy_time = b.get('time') or k.get('picked_at') or ''
        hold_days = None
        if buy_time:
            try:
                d0 = datetime.datetime.strptime(buy_time[:10], '%Y-%m-%d').date()
                hold_days = max(0, (datetime.date.today() - d0).days)
            except Exception:  # noqa: BLE001
                pass
        pnl_pct = ((px / buy_price - 1) * 100) if buy_price > 0 else 0.0
        src_kind = ('真实' if str(p.get('source', '')).startswith('真实')
                    else ('模拟信号' if '模拟' in str(p.get('source', '')) else '台账'))
        rows.append({
            'code': c, 'name': p.get('name') or c,
            'source': p.get('source') or '-', 'kind': src_kind,
            'qty': p.get('qty'), 'buy_time': buy_time or '—',
            'buy_price': round(buy_price, 3), 'price': round(px, 3),
            'pnl_pct': round(pnl_pct, 2), 'hold_days': hold_days,
            'period': k.get('period') or '—', 'pick_source': k.get('source') or '—',
            'order_tag': b.get('tag') or '—', 'order_reason': b.get('reason') or '',
            'has_order': bool(b),
        })
    rows.sort(key=lambda r: (r['kind'] != '真实', -abs(r['pnl_pct'])))
    return rows


def _positions_meta(rows):
    """持仓来源/新鲜度（2026-12-29）：QMT 账户口径。

    PC账户已移除，data/holdings.json 仅存 qmt_live 真实持仓；positions_export.json
    可能因模拟账号/收盘为空，这里标清账号、快照时间与各来源条数。
    """
    doc = _jload(os.path.join(BR, 'positions_export.json'), {})
    ts = float(doc.get('ts') or 0) if isinstance(doc, dict) else 0
    hb = _jload(os.path.join(BR, 'live_heartbeat.json'), {}) or {}
    by = {}
    for r in rows or []:
        s = str(r.get('source') or '?')
        by[s] = by.get(s, 0) + 1
    return {
        'snapshot_ts': _fmt_time(ts) if ts else '-',
        'snapshot_age_min': round((time.time() - ts) / 60, 1) if ts else None,
        'account': str(hb.get('account') or '') if isinstance(hb, dict) else '',
        'sim': bool(hb.get('sim')) if isinstance(hb, dict) else None,
        'sources': by,
    }


def orders_detail():
    """委托明细（orders.json 全量，含 QMT 是否已消费）。"""
    doc = _jload(os.path.join(BR, 'orders.json'), {})
    meta = doc.get('meta') or {}
    rows = []
    _rows_src = None
    try:
        from qmt import bridge_db as _bdb
        _rows_src = _bdb.orders()
    except Exception:  # noqa: BLE001
        _rows_src = None
    for o in (_rows_src if _rows_src else (doc.get('orders') or [])):
        qty = int(o.get('qty') or 0)
        px = float(o.get('price') or 0)
        rows.append({
            'code': _norm_code(o.get('qmt_code') or o.get('code')),
            'name': o.get('name') or _code_name(o.get('qmt_code') or o.get('code')),
            'source': _order_source(o),
            'side': '买入' if str(o.get('side') or 'buy').lower() == 'buy' else '卖出',
            'price': px, 'qty': qty, 'amount': round(qty * px, 2),
            'status': '已消费' if o.get('consumed') else '待执行',
            'time': o.get('ts') or '', 'tag': o.get('tag') or '',
            'reason': o.get('reason') or ''})
    return {'updated': doc.get('updated') or '-', 'sim': bool(meta.get('sim')),
            'live': bool(meta.get('live')), 'rows': rows}


_FILL_STATUS_CN = {
    'DEAL': '已成交',
    'SENT': '已报（待成交）',
    'BLOCKED': '已拦截',
    'EXPIRED': '跨日过期',
    'FAILED': '下单失败',
    'ERROR': '异常',
    'REJECTED': '被拒',
    'WARN': '提示',
    'CANCELLED': '已撤',
    'CANCEL_FAILED': '撤单失败',
}

_FILL_REASON_CN = {
    'BLOCKED': 'PC 未在 30s 内刷新授权心跳/令牌，QMT fail-closed，未下单',
    'EXPIRED': '订单日期不是今天，QMT 判跨日过期，未执行',
}


def _clean_reason(status, raw):
    """回执原因统一可读化：把 C++ 签名堆栈压成一句中文，避免「全是统一错误」刷屏。"""
    k = str(status or '')
    if k in _FILL_REASON_CN:
        return _FILL_REASON_CN[k]
    s = ' '.join(str(raw or '').split()).strip()
    if not s:
        return '—'
    if 'C++ signature' in s or 'did not match' in s or 'None.None' in s:
        return 'xtquant 撤单接口 C++ 签名不匹配（历史批量撤单失败，非策略信号）'
    return s[:100]


def _sim_fills(limit=300):
    """模拟盘成交（做T / 条件单）：orders_history.jsonl 中 consumed=True 的委托。

    QMT 客户端未运行时 deals_export 为空，但模拟盘成交已由守护写进历史委托台账；
    合并进「成交」页，避免「昨天做T成功却显示成交 0」。
    """
    out = []
    hist = os.path.join(BR, 'orders_history.jsonl')
    if os.path.isfile(hist):
        try:
            with io.open(hist, encoding='utf-8') as f:
                for ln in f.readlines()[-1000:]:
                    try:
                        o = json.loads(ln)
                    except Exception:  # noqa: BLE001
                        continue
                    if not (o.get('consumed') or o.get('filled')):
                        continue
                    code = _norm_code(o.get('qmt_code') or o.get('code'))
                    if not code:
                        continue
                    src = _order_source(o)
                    out.append({
                        'time': str(o.get('ts') or ''), 'code': code,
                        'name': o.get('name') or _code_name(code),
                        'source': src or '模拟盘', 'origin': '策略触发',
                        'subject': src or '模拟做T',
                        'status': 'DEAL_SIM', 'status_cn': '模拟成交',
                        'side': str(o.get('side') or '').lower(),
                        'price': float(o.get('price') or 0),
                        'qty': int(o.get('qty') or 0),
                        'reason': '模拟盘成交（%s）' % (src or '条件单'),
                    })
        except Exception:  # noqa: BLE001
            pass
    out.sort(key=lambda x: str(x.get('time') or ''), reverse=True)
    return out[:limit]


def _deal_sig(row):
    """DEAL 去重签名：时间(到秒)+代码+方向+价+量（同笔成交只保留一条）。"""
    ts = str(row.get('ts') or row.get('time') or '')[:19]
    side = str(row.get('side') or '').lower()
    try:
        px = round(float(row.get('price') or 0), 3)
    except Exception:  # noqa: BLE001
        px = 0.0
    try:
        qty = int(row.get('qty') or 0)
    except Exception:  # noqa: BLE001
        qty = 0
    return (ts, _norm_code(row.get('code')), side, px, qty)


def fills_detail(limit=500):
    """成交/执行回执（fills.json）：DEAL 才是真成交，BLOCKED/EXPIRED 是没执行。

    QMT 端 reason 是乱码（WBO.py 中文在导入时被破坏），这里按状态给可读中文说明，
    让 exe UI 能直接回答「委托了为什么没成交」。
    """
    doc = _jload(os.path.join(BR, 'fills.json'), {})
    # 2026-12-21 修：_jload 带缓存，原来直接 append 会把 deals_export 每轮重复塞进
    # 缓存列表（同一笔成交刷新一次多一行）→ 先拷贝再合并。
    fills = list(doc.get('fills') or [])
    # 2026-12-17：fills.json 是 QMT 端 500 条 ring buffer，旧 BLOCKED 会把今日真实成交挤出窗口。
    # deals_export.json 才是 QMT 每日真实成交（WBO _export_deals 每轮写全当天），合并进来按时间倒序。
    _deals_doc = _jload(os.path.join(BR, 'deals_export.json'), {})
    _deal_ts = float(_deals_doc.get('ts') or 0)
    _deal_day = datetime.datetime.fromtimestamp(_deal_ts).strftime('%Y-%m-%d') if _deal_ts else ''
    for d in (_deals_doc.get('deals') or []):
        _ts = _deal_time(d.get('time'), _deal_day)
        fills.append({'ts': _ts, 'code': _norm_code(d.get('code')), 'name': d.get('name'),
                      'status': 'DEAL', 'side': str(d.get('side') or 'buy').lower(),
                      'price': float(d.get('price') or 0), 'qty': int(d.get('qty') or 0),
                      'source': 'QMT成交', 'reason': 'QMT deals_export 真实成交',
                      'remark': str(d.get('remark') or ''),
                      'order_id': str(d.get('order_id') or '')})
    # 同笔成交去重（fills.json DEAL 与 deals_export 可能同时有）
    _seen_deal = set()
    _uniq = []
    for f in fills:
        if str(f.get('status') or '').startswith('DEAL'):
            sig = _deal_sig(f)
            if sig in _seen_deal:
                continue
            _seen_deal.add(sig)
        _uniq.append(f)
    fills = _uniq
    fills.sort(key=lambda x: str(x.get('ts') or ''), reverse=True)
    # 2026-12-18：BLOCKED/EXPIRED 回执常无 name，且 code_names.json 覆盖不全 → 名称列退化成代码。
    # 从委托台账与当日成交导出建 code→name 映射兜底（单一事实源仍在 qmt_status）。
    name_hint = {}
    for _o in (_jload(os.path.join(BR, 'orders.json'), {}).get('orders') or []):
        _c = _norm_code(_o.get('qmt_code') or _o.get('code'))
        if _c and _o.get('name'):
            name_hint[_c] = _o['name']
    for _d in (_deals_doc.get('deals') or []):
        _c = _norm_code(_d.get('code'))
        if _c and _d.get('name'):
            name_hint[_c] = _d['name']
    # 2026-12-21：策略委托索引（今日 orders.json + 历史 orders_history.jsonl），
    # 用来把成交分成「策略触发」还是「客户手动操作」。
    _strat_orders = []
    try:
        _strat_orders.extend(_jload(os.path.join(BR, 'orders.json'), {}).get('orders') or [])
    except Exception:  # noqa: BLE001
        pass
    _hist = os.path.join(BR, 'orders_history.jsonl')
    if os.path.isfile(_hist):
        try:
            with io.open(_hist, encoding='utf-8') as _hf:
                for _ln in _hf.readlines()[-400:]:
                    try:
                        _strat_orders.append(json.loads(_ln))
                    except Exception:  # noqa: BLE001
                        continue
        except Exception:  # noqa: BLE001
            pass

    def _classify_deal(f):
        """DEAL → (触发方式, 执行主体)。优先 remark，其次按日/代码/方向/量/价匹配策略单。"""
        remark = str(f.get('remark') or '')
        if remark:
            src = _order_source({'remark': remark, 'id': remark})
            return '策略触发', (src if src != '未标注' else '策略')
        day = str(f.get('ts') or '')[:10]
        code = _norm_code(f.get('code'))
        side = str(f.get('side') or '').lower()
        try:
            px = float(f.get('price') or 0)
            qty = int(f.get('qty') or 0)
        except Exception:  # noqa: BLE001
            return '手动操作', '手动'
        for o in _strat_orders:
            if str(o.get('ts') or '')[:10] != day:
                continue
            if _norm_code(o.get('qmt_code') or o.get('code')) != code:
                continue
            oside = str(o.get('side') or 'buy').lower()
            if oside in ('buy', 'sell') and side in ('buy', 'sell') and oside != side:
                continue
            try:
                oq = int(o.get('qty') or 0)
                op = float(o.get('price') or 0)
            except Exception:  # noqa: BLE001
                continue
            if oq != qty:
                continue
            if op > 0 and px > 0 and abs(op - px) > max(0.05, op * 0.01):
                continue
            src = _order_source(o)
            return '策略触发', (src if src != '未标注' else '策略')
        return '手动操作', '手动'

    counts = {}
    for f in fills:
        k = f.get('status') or '?'
        counts[k] = counts.get(k, 0) + 1
    rows = []
    # 2026-12-17：fills 已按时间降序 → 取前 limit 条（原来 [-limit:] 取尾部，把今日成交截掉了）
    for f in fills[:limit]:
        k = f.get('status') or ''
        raw_code = f.get('code') or f.get('id') or ''
        if not raw_code:
            # CANCEL_FAILED 等回执只在 remark 里留 FORCE|日期|裸码|时间
            for seg in str(f.get('remark') or '').split('|'):
                if len(seg) == 6 and seg.isdigit():
                    raw_code = seg
                    break
        _is_deal = str(k).startswith('DEAL')
        _code = _norm_code(raw_code)
        _rmk = str(f.get('remark') or '')
        # 2026-12-27：CANCEL_FAILED/SENT 等回执常缺代码/方向/价/量，按 remark 或时间从委托台账回填
        _ref = None
        if not _is_deal and _strat_orders:
            for _o in reversed(_strat_orders):
                if _rmk and (_rmk == str(_o.get('id') or '') or
                             _rmk in str(_o.get('id') or '') or
                             str(_o.get('id') or '') in _rmk):
                    _ref = _o
                    break
                if (_code and _norm_code(_o.get('qmt_code') or _o.get('code')) == _code
                        and str(_o.get('ts') or '')[:16] == str(f.get('ts') or '')[:16]):
                    _ref = _o
                    break
        if _ref:
            _code = _code or _norm_code(_ref.get('qmt_code') or _ref.get('code'))
        if _is_deal:
            _origin, _subject = _classify_deal(f)
        else:
            _origin, _subject = '', (_ref.get('source') if _ref else None) or _order_source(f)
        rows.append({'time': f.get('ts') or '',
                     'code': _code,
                     'name': f.get('name') or _code_name(raw_code or _code)
                     or name_hint.get(_code, '') or (_ref.get('name') if _ref else ''),
                     'source': _subject if _is_deal else _order_source(f),
                     'origin': _origin,
                     'subject': _subject,
                     'status': k,
                     'status_cn': _FILL_STATUS_CN.get(k, k or '?'),
                     'side': f.get('side') or ((_ref or {}).get('side') or ''),
                     'price': float(f.get('price') or (_ref or {}).get('price') or 0),
                     'qty': int(f.get('qty') or (_ref or {}).get('qty') or 0),
                     'reason': _clean_reason(k, f.get('reason') or (_ref or {}).get('reason'))})
    # 2026-12-27：合并模拟盘做T/条件单成交（与 QMT DEAL 去重）
    _sim = _sim_fills(limit=limit)
    _seen = {(str(r.get('time') or '')[:19], r.get('code'), str(r.get('side') or '').lower(),
              round(float(r.get('price') or 0), 3), int(r.get('qty') or 0)) for r in rows}
    for r in _sim:
        _sig = (str(r.get('time') or '')[:19], r.get('code'), str(r.get('side') or '').lower(),
                round(float(r.get('price') or 0), 3), int(r.get('qty') or 0))
        if _sig in _seen:
            continue
        _seen.add(_sig)
        rows.append(r)
        counts['DEAL_SIM'] = int(counts.get('DEAL_SIM') or 0) + 1
    rows.sort(key=lambda x: str(x.get('time') or ''), reverse=True)
    # 成交与回执各自保留最近 limit 条，避免 488 条同类撤单失败把做T成交挤出窗口
    _deals = [x for x in rows if str(x.get('status') or '').startswith('DEAL')][:limit]
    _recs = [x for x in rows if not str(x.get('status') or '').startswith('DEAL')][:limit]
    rows = _deals + _recs
    return {'rows': rows, 'counts': counts, 'n': len(fills) + len(_sim)}


def collect(light=False):
    """light=True：后台自动刷新轻量档，不解析 90MB qmt_kline_store.json（避免 +459MB 峰值）。"""
    out = {'collect_light': bool(light)}

    # 1. DATA_SOURCE 档位（2026-11-29：周末backup显式标注，避免误判为QMT在线）
    out['data_source'] = os.environ.get('DATA_SOURCE', 'AUTO').upper()
    out['weekend_backup'] = os.environ.get('QMT_WEEKEND_BACKUP', '0').strip().lower() in ('1','true','yes','on')

    # 2. 桥接文件新鲜度
    files = {}
    for name in ('live_heartbeat.json', 'orders.json', 'fills.json', 'kline_export.json',
                 'minute_export.json', 'positions_export.json', 'sim_positions.json',
                 'kline_history_request.json', 'qmt_kline_store.json',
                 'meta_full_export.json', 'cb_export.json'):
        p = os.path.join(BR, name)
        if not os.path.isfile(p):
            files[name] = {'exists': False, 'size': 0, 'mtime': '-', 'age_min': None}
            continue
        if light and name == 'qmt_kline_store.json':
            ts = os.path.getmtime(p)
        else:
            doc = _jload(p, {})
            ts = doc.get('ts') if isinstance(doc, dict) else None
        if ts is None:
            ts = os.path.getmtime(p)
        age = _age(ts)
        files[name] = {'exists': True, 'size': os.path.getsize(p),
                       'mtime': _fmt_time(os.path.getmtime(p)),
                       'age_min': round(age / 60, 1) if age is not None else None}
    out['bridge_files'] = files

    # 2a-0. 导出落盘位置对照表（2026-12-16 用户口径：看到 [AUCTION_EXPORT] n=499 就要知道存哪）
    exp = []
    for tag, fname, desc in EXPORT_FILES:
        p = os.path.join(BR, fname)
        if not os.path.isfile(p):
            p2 = os.path.join(os.path.dirname(BR), fname)
            if os.path.isfile(p2):
                p = p2
        row = {'tag': tag, 'desc': desc, 'file': fname, 'path': p,
               'exists': os.path.isfile(p)}
        if row['exists']:
            st = os.stat(p)
            row['size'] = st.st_size
            row['mtime'] = _fmt_time(st.st_mtime)
            row['age_min'] = round((time.time() - st.st_mtime) / 60, 1)
        else:
            row['size'] = 0
            row['mtime'] = '-'
            row['age_min'] = None
        exp.append(row)
    out['export_paths'] = exp

    # 2a. QMT 策略是否真的在跑：看 QMT 自己写的导出文件，而不是 PC 心跳。
    # 2026-12-10：用户 QMT 实际在跑，但 PC 守护停了 → heartbeat 9 小时没刷新，
    # exe 就报「心脏停止」。两者必须分开：QMT alive != PC 授权心跳新鲜。
    alive = []
    for name in ('kline_export.json', 'positions_export.json',
                 'minute_export.json', 'market_snapshot.json'):
        p = os.path.join(BR, name)
        if not os.path.isfile(p):
            p = os.path.join(os.path.dirname(BR), name)
        if os.path.isfile(p):
            alive.append((os.path.getmtime(p), name))
    if alive:
        ts_alive, src_alive = max(alive)
        out['qmt_alive'] = {'age_sec': round(time.time() - ts_alive, 1),
                            'source': src_alive,
                            'time': _fmt_time(ts_alive)}
    else:
        out['qmt_alive'] = {'age_sec': None, 'source': '-', 'time': '-'}

    hb = _jload(os.path.join(BR, 'live_heartbeat.json'), {})
    out['heartbeat'] = {'live': bool(hb.get('live')), 'sim': bool(hb.get('sim')),
                        'account': hb.get('account'), 'age_sec': _age(hb.get('ts')),
                        'time': _fmt_time(hb.get('ts'))}

    # 2b. WBO_Meta 元数据导出新鲜度（续导出方案的可观测入口，2026-12-07）
    # 本机第二个独立模型的 handlebar 实测不触发，只有 init 首导出可靠；
    # 一旦超过 60 分钟没新导出，就说明续跑驱动失效，需要人工重跑模型。
    meta = _jload(os.path.join(BR, 'meta_full_export.json'), {})
    cb = _jload(os.path.join(BR, 'cb_export.json'), {})
    mage = _age(meta.get('ts'))
    mage_min = round(mage / 60, 1) if mage is not None else None
    stale = mage_min is None or mage_min > 60
    out['meta_export'] = {
        'asof': meta.get('asof') or '-',
        'age_min': mage_min,
        'probes': meta.get('probes') or 0,
        'counts': meta.get('counts') or {},
        'cb_count': cb.get('count') or 0,
        'stale': stale,
        'recommend': (
            '导出已陈旧：① QMT 编辑器重新粘贴 core/qmt/WBO_Meta.py v20261207a、重编译并在'
            '「模型交易」运行（init 首导出是本机唯一稳定来源）；② PC 侧 '
            '`python smalltools/qmt/qmt_meta_sim.py --runs 2 --cb-codes 113050.SH` '
            '只验证逻辑、不刷新真实桥接数据；③ `python smalltools/qmt/qmt_contract_meta.py '
            '--full` 复算已导出的探测结果' if stale else
            '元数据导出新鲜（init 首导出已生效）'),
    }

    # 3. 历史导出进度
    req = _jload(os.path.join(BR, 'kline_history_request.json'), {})
    qp = os.path.join(BR, 'qmt_kline_store.json')
    if light:
        out['history'] = {
            'req_status': req.get('status'), 'req_total': len(req.get('codes') or []) or req.get('n'),
            'exported': 0, 'bars_median': 0,
            'light_note': '后台轻量刷新未解析 90MB qmt_kline_store.json；点「🔄 刷新」全量统计',
            'first_date': '-', 'last_date': '-', 'exists': os.path.isfile(qp),
        }
    else:
        qdoc = _jload(qp, {}) if os.path.isfile(qp) else {}
        qbars = qdoc.get('bars') or {}
        good = [(c, len(v)) for c, v in qbars.items() if len(v) >= 20]
        out['history'] = {
            'req_status': req.get('status'), 'req_total': len(req.get('codes') or []) or req.get('n'),
            'exported': len(good), 'bars_median': sorted(v for _, v in good)[len(good)//2] if good else 0,
            'first_date': min((v[0].get('date', '') for v in qbars.values() if v), default='-'),
            'last_date': max((v[-1].get('date', '') for v in qbars.values() if v), default='-'),
            'exists': os.path.isfile(qp),
        }

    # 4. 模拟盘对账
    try:
        from qmt import qmt_sim_audit as QA 
        audit_doc = QA.parse_qmt_logs()  # 只取 QMT 日志 passorder，避免写文件
        out['sim'] = {'passorder_total': len(audit_doc),
                      'sim_positions': len((_jload(os.path.join(BR, 'sim_positions.json'), {}).get('positions') or {}))}
        out['sim']['last_orders'] = [
            {'time': e['time'], 'code': e['code'], 'price': e['price'], 'qty': e['qty']}
            for e in audit_doc[-5:]]
    except Exception as e:
        out['sim'] = {'error': str(e)}

    # 5. QMT 日志关键工作（当天 + 昨天兜底）
    logs = sorted(glob.glob(QMT_LOG_GLOB))[-2:]
    counts = {}
    recent = []
    recent_seen = set()
    last_mtime = 0
    banner = '-'
    for p in logs:
        try:
            last_mtime = max(last_mtime, os.path.getmtime(p))
            lines = io.open(p, encoding='utf-8', errors='ignore').read().splitlines()
        except Exception:
            continue
        for ln in lines:
            if 'output = [StockAnalysis]' in ln or '[StockAnalysis]' in ln:
                for kw in KEYWORDS:
                    if '[' + kw + ']' in ln:
                        counts[kw] = counts.get(kw, 0) + 1
                if 'WBO_BUILD' in ln:
                    banner = ln.split('WBO_BUILD]', 1)[-1].strip()
                if any('[' + kw + ']' in ln for kw in ('QMT_HIST', 'DEAL', 'SUBMIT', 'PASSORDER', 'BLOCKED')):
                    txt = ln.split('output = ', 1)[-1][:160].strip()
                    # 2026-12-18 用户口径：QMT 每轮重打同一句（如「13:01 挂单 科创半导体ETF华夏」）
                    # → 最近关键日志按「事件」去重：去行首时间戳/毫秒，同一事件只显示一次。
                    key = re.sub(r"^\d{1,2}:\d{2}:\d{2}(?:[.,]\d+)?\s*", "", txt)
                    _tag = next((kw for kw in ('QMT_HIST', 'DEAL', 'SUBMIT', 'PASSORDER', 'BLOCKED')
                                 if '[' + kw + ']' in key), '')
                    _m = re.search(r"code=([A-Za-z0-9.]+)", key)
                    if _m:
                        # 同一次挂单/成交：按 (事件, 股票) 去重，忽略价格/数量/时间微差
                        key = "%s|%s" % (_tag, _m.group(1)[-6:])
                    else:
                        key = re.sub(r"\d+", "#", re.sub(r"\s+", " ", key)).strip()
                    if not key or key in recent_seen:
                        continue
                    recent_seen.add(key)
                    recent.append(txt)
    out['log'] = {'file': os.path.basename(logs[-1]) if logs else '-',
                  'last_mtime': _fmt_time(last_mtime), 'age_min': round((time.time()-last_mtime)/60, 1) if last_mtime else None,
                  'banner': banner, 'counts': counts, 'recent': recent[-12:],
                  'recent_note': '按事件去重（剥时间戳）；每轮重打同一事件只显示一次'}

    # 6. 持仓/委托/成交明细（2026-12-01 用户口径：QMT 持仓信息上 exe UI，不再靠命令行自查）
    try:
        out['positions'] = positions_detail()
        out['positions_meta'] = _positions_meta(out['positions'])
        out['pos_patrol'] = positions_patrol(out['positions'])
    except Exception as e:  # noqa: BLE001
        out['positions'] = []
        out['positions_error'] = str(e)
    try:
        out['orders'] = orders_detail()
    except Exception as e:  # noqa: BLE001
        out['orders'] = {'rows': [], 'error': str(e)}
    try:
        out['fills'] = fills_detail()
    except Exception as e:  # noqa: BLE001
        out['fills'] = {'rows': [], 'counts': {}, 'n': 0, 'error': str(e)}
    return out


def show(d):
    print('=== QMT 全景状态 ===')
    print('数据源 DATA_SOURCE = %s' % d['data_source'])
    hb = d['heartbeat']
    print('心跳: live=%s sim=%s account=%s age=%ss @%s' % (
        hb['live'], hb['sim'], hb['account'], hb['age_sec'], hb['time']))
    lg = d['log']
    print('策略版本: %s' % lg['banner'])
    print('日志: %s 最后更新 %s (%.1f分钟前)' % (lg['file'], lg['last_mtime'], lg['age_min'] or 0))
    print('关键工作计数: %s' % ', '.join('%s=%d' % (k, v) for k, v in sorted(lg['counts'].items())))
    me = d.get('meta_export') or {}
    print('WBO_Meta 元数据导出: asof=%s (%.1f分钟前) probes=%s counts=%s cb=%s | %s' % (
        me.get('asof', '-'), me.get('age_min') or 0, me.get('probes', 0),
        me.get('counts', {}), me.get('cb_count', 0),
        '陈旧' if me.get('stale') else '新鲜'))
    if me.get('stale'):
        print('  ↳ 建议: %s' % me.get('recommend', ''))
    hs = d['history']
    print('全历史导出: status=%s %d/%d 只 | 中位%d根 | %s~%s | 文件=%s' % (
        hs['req_status'], hs['exported'], hs['req_total'], hs['bars_median'],
        hs['first_date'], hs['last_date'], hs['exists']))
    sm = d['sim']
    print('模拟盘: QMT日志passorder %s 次 | 台账持仓 %s 只' % (sm.get('passorder_total'), sm.get('sim_positions')))
    print('--- 桥接文件 ---')
    for n, info in d['bridge_files'].items():
        print('  %-28s %8d B  %s (%.1f分钟前)' % (
            n, info['size'], info['mtime'] or '-', info['age_min'] or 0))
    print('--- 导出落盘位置（日志 TAG → 文件）---')
    for r in d.get('export_paths') or []:
        print('  %-18s %-26s %8d B  %s' % (
            r['tag'], r['file'], r['size'], r['path'] if r['exists'] else '(未生成) ' + r['path']))
    if lg['recent']:
        print('--- 最近关键日志 ---')
        for ln in lg['recent']:
            print('  ' + ln[:150])


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--json', action='store_true')
    ap.add_argument('--brief', action='store_true',
                    help='精简 JSON（去掉 150KB 级 fills 明细，用于 exe 运维结果卡）')
    a = ap.parse_args()
    d = collect()
    if a.brief:
        brief = {k: v for k, v in d.items() if k not in ('fills', 'pos_patrol')}
        f = d.get('fills') or {}
        brief['fills_counts'] = {k: len(v or []) if isinstance(v, list) else v
                                 for k, v in f.items() if k in ('rows', 'sent', 'deal', 'blocked', 'rejected')}
        print(json.dumps(brief, ensure_ascii=False, indent=1))
    elif a.json:
        print(json.dumps(d, ensure_ascii=False, indent=1))
    else:
        show(d)
