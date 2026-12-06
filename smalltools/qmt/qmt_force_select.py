# -*- coding: utf-8 -*-
"""QMT「强制选择」+ 模拟盘链路自检（2026-12-06，运维/exe 控件的单一事实源）。

用户口径：QMT 已经打开，要能**强制把选出来的票选定为 QMT 模拟盘标的**，
并一眼看到「选的股票到底有没有进模拟盘」。默认链有三道闸会挡住它：
  ① auto_orders._in_trade_window()        —— 非 09:25~15:05 不写单
  ② auto_orders asof == 今天              —— 周末/盘后拿不到当日推送
  ③ WBO 30s 心跳 / token / meta.live      —— 过期全部 BLOCKED
本脚本 `--push` 保留 ③（安全闸绝不绕），只按用户授权绕开 ①②，并对过期候选
用实时行情重取价格，避免拿 T-1 的低吸档价格去报单。

用法（exe 运维页「QMT 强制选择」就是这几条命令）：
  python smalltools/qmt/qmt_force_select.py                    # 全链路状态
  python smalltools/qmt/qmt_force_select.py --source-show
  python smalltools/qmt/qmt_force_select.py --source QMT      # 持久强制 QMT 数据源
  python smalltools/qmt/qmt_force_select.py --source AUTO     # 恢复自动
  python smalltools/qmt/qmt_force_select.py --preview         # 预览将要强制选择的票
  python smalltools/qmt/qmt_force_select.py --leaders         # 集合竞价龙头（QMT源优先）
  python smalltools/qmt/qmt_force_select.py --push --dry      # 只预览订单
  python smalltools/qmt/qmt_force_select.py --push            # 强制写 orders.json + 自动续期保活
  python smalltools/qmt/qmt_force_select.py --keepalive 300   # 只对已下单的单续期（不重新推）
  python smalltools/qmt/qmt_force_select.py --all             # 竞价龙头 + 强制推送 + 保活

⚠ 强制推送是「模拟盘」：账号属性 sim_account=True，QMT 端 user_order_id 用 BS| 前缀。
  仍受 WBO 的 live/token/心跳/HMAC、主板、单笔 3 万上限、价格>0 五道安全闸约束。

★ 2026-12-06 心跳续期（为什么 --push 会多跑几分钟）：
  WBO.resonance_poll 每轮要导出全历史K线/分钟线/竞价全推，实测 70~140s 一轮；
  而 live_heartbeat + token 的 TTL 只有 30s。一次性 write_orders 签发的令牌，
  在 QMT 下一轮读到之前必然过期 → 每轮写 BLOCKED(>30s)、passorder 永远 0。
  所以 --push 之后默认启动 keepalive：每 8s 重新签发 token + 刷新心跳，
  最长 300s（覆盖 ≥2 轮 QMT 轮询），订单被消费即提前结束并回显 SENT/DEAL。
  续期只改 meta，不改 orders/consumed，三道安全闸一个都没放宽。
  QMT 端 WBO.py **无需重编译**；想彻底免保活可把 WBO 的订单轮询拆成独立 10s 定时器。
"""
from __future__ import print_function

import argparse
import glob
import json
import os
import re
import sys
import time
import collections
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from util import bootstrap as _bootstrap  # noqa: E402
_bootstrap.ensure_path()

BR = os.path.join(ROOT, 'data', 'qmt_bridge')
FLAG = os.path.join(BR, 'data_source.flag')
PUSH = os.path.join(ROOT, 'data', 'push_latest.json')
ORDERS = os.path.join(BR, 'orders.json')
FILLS = os.path.join(BR, 'fills.json')
SIM_POS = os.path.join(BR, 'sim_positions.json')
POOL = os.path.join(BR, 'pool_export.json')
AUCTION_REQ = os.path.join(BR, 'auction_request.json')
AUCTION_SNAP = os.path.join(BR, 'auction_snapshot.json')
LEADERS = os.path.join(BR, 'auction_leaders.json')
HEARTBEAT = os.path.join(BR, 'live_heartbeat.json')
QMT_LOG_GLOB = r'D:\QMT\userdata\log\XtClient_FormulaOutput_*.log'
# 真实 `PYTHON PASSORDER` 写在另一份日志里，只看 FormulaOutput 会误报「报单 0 次」。
QMT_TRADE_LOG_GLOB = r'D:\QMT\userdata\log\XtClient_Formula_*.log'
MAX_ORDER_AMOUNT = 30000.0
KEEPALIVE_SEC = 300          # 覆盖 ≥2 轮 QMT 轮询（实测 70~140s/轮）
KEEPALIVE_INTERVAL = 8       # 远小于 30s 心跳/token TTL


def _load(p, default=None):
    try:
        return json.load(open(p, encoding='utf-8')) or ({} if default is None else default)
    except Exception:
        return {} if default is None else default


def _atomic(p, doc):
    # 唯一临时名：QMT 内置策略也会写 orders.json.tmp / *.json.tmp，
    # 固定 tmp 名会和它撞车（2026-12-06 曾报 market_snapshot.json.tmp 占用）。
    os.makedirs(os.path.dirname(p), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='qmt_force_', suffix='.tmp',
                               dir=os.path.dirname(p))
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(doc, f, ensure_ascii=False, indent=1, default=str)
        os.replace(tmp, p)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def _fmt(ts):
    try:
        return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(float(ts)))
    except Exception:
        return '-'


# ══════════════════════════ 数据源档位 ══════════════════════════

def read_source():
    return str(_load(FLAG).get('mode') or 'AUTO').strip().upper()


def set_source(mode):
    mode = str(mode or '').strip().upper()
    if mode not in ('AUTO', 'QMT', 'OFFLINE'):
        print('❌ 档位只能是 AUTO / QMT / OFFLINE')
        return 1
    _atomic(FLAG, {'mode': mode, 'ts': time.time(),
                   'by': 'qmt_force_select', 'note': 'exe 运维页强制选择；环境变量 DATA_SOURCE 可单次覆盖'})
    print('✅ 数据源档位 = %s（落盘 %s）' % (mode, FLAG))
    if mode == 'QMT':
        print('   ⚠ QMT 档 fail-closed：桥接不新鲜会直接抛错，不静默回退离线库。')
    return 0


# ══════════════════════════ 链路状态 ══════════════════════════

def qmt_log_diag():
    fs = sorted(glob.glob(QMT_LOG_GLOB), key=os.path.getmtime)
    if not fs:
        return {'log': '未找到 QMT 策略日志（QMT 未启动？）'}
    f = fs[-1]
    try:
        s = open(f, encoding='utf-8', errors='replace').read()
    except Exception as e:
        return {'log': os.path.basename(f), 'err': str(e)}
    banner = ''
    for line in s.splitlines():
        if 'WBO_BUILD' in line:
            banner = line.split('WBO_BUILD]')[-1].strip()[:90]
    # 2026-12-06：用户「运行策略没有 log」根因 = 看错日志文件 + 手动停止被当成崩溃。
    # 这里把「策略 print 在哪 / 跑了几个实例 / 最近是不是手动停的」直接算出来。
    # 实例判定以当天主日志 doRun / doStop 配对为准，不数一整天出现过的 reqid
    # （同一模型反复启停会有 _00030030/33/36/46 一堆历史 reqid，会误报成多实例）。
    active, reqids, last_stop, last_run = set(), set(), '', ''
    main_glob = r'D:\QMT\userdata\log\XtClient_%s.log' % time.strftime('%Y%m%d')
    mfs = sorted(glob.glob(main_glob), key=os.path.getmtime)
    if mfs:
        try:
            ml = open(mfs[-1], encoding='utf-8', errors='replace').read().splitlines()
            for l in ml:
                if 'doRun' in l and 'm_requestID:' in l:
                    m = re.search(r'm_requestID:([^,\s]+)', l)
                    if m:
                        active.add(m.group(1))
                        last_run = l[:19]
                if 'doStop' in l and 'm_qsRequestID:' in l:
                    m = re.search(r'm_qsRequestID:([^,\s]+)', l)
                    if m:
                        active.discard(m.group(1))
                if 'user click btn stop' in l:
                    last_stop = l[:19]
            reqids = set(re.findall(
                r'(0?[A-Za-z]:[^,\s]*WBO(?:_META)?\.py_[A-Za-z0-9]+)', '\n'.join(ml)))
        except Exception:
            pass
    # FormulaOutput 里最近一次 print 的 reqid = 当前真正在输出的实例（含 WBO_META）
    last_print = ''
    for line in reversed(s.splitlines()):
        m = re.search(r'reqid\s*=\s*([^,\s]+)', line)
        if m and 'WBO' in m.group(1).upper():
            last_print = m.group(1)
            break
    editor = [r for r in active if '_SH000300' in r or '_SZ399' in r]
    model = [r for r in active if r not in editor]
    # 2026-12-06：WBO(下单) 与 WBO_Meta(纯数据) 按设计就该各一个实例；
    # 旧逻辑按 model_instances>1 一律告警会误报，按文件名分开计数。
    by_model = {'WBO': 0, 'WBO_Meta': 0}
    for r in model:
        by_model['WBO_Meta' if 'WBO_META' in r.upper() else 'WBO'] += 1
    po = 0
    fs2 = sorted(glob.glob(QMT_TRADE_LOG_GLOB), key=os.path.getmtime)
    if fs2:
        try:
            po = open(fs2[-1], encoding='utf-8', errors='replace').read().count('PYTHON PASSORDER')
        except Exception:
            pass
    return {'log': os.path.basename(f), 'log_path': f,
            'mtime': _fmt(os.path.getmtime(f)),
            'age_min': round((time.time() - os.path.getmtime(f)) / 60, 1),
            'banner': banner or '（无 banner，QMT 跑的是旧代码）',
            'editor_instances': len(editor), 'model_instances': len(model),
            'active_by_model': by_model,
            'last_stop': last_stop, 'last_run': last_run,
            'active_reqids': sorted(active), 'last_print_reqid': last_print,
            'known_instances': len(reqids),
            'outer_fail': s.count('KLINE_EXPORT_OUTER_FAIL'),
            'passorder': s.count('PASSORDER') + po, 'deal': s.count('[DEAL]'),
            'auction_export': s.count('AUCTION_EXPORT'),
            'meta_export': s.count('META_EXPORT'),
            'meta_full_export': s.count('META_FULL_EXPORT'),
            'cb_export': s.count('CB_EXPORT')}


def status():
    print('=== QMT 强制选择 · 链路状态 ===')
    print('数据源档位 : %s（环境变量 DATA_SOURCE=%s）'
          % (read_source(), os.environ.get('DATA_SOURCE') or '未设'))
    d = qmt_log_diag()
    print('QMT 策略   : %s 更新 %s（%.1f 分钟前）｜版本 %s'
          % (d.get('log'), d.get('mtime', '-'), d.get('age_min', -1), d.get('banner', '-')))
    print('             导出失败 %s 次 / PASSORDER %s 次 / DEAL %s 次 / AUCTION_EXPORT %s 次'
          ' / META_EXPORT %s 次 / META_FULL_EXPORT %s 次 / CB_EXPORT %s 次'
          % (d.get('outer_fail', 0), d.get('passorder', 0),
             d.get('deal', 0), d.get('auction_export', 0),
             d.get('meta_export', 0), d.get('meta_full_export', 0),
             d.get('cb_export', 0)))
    # 2026-12-06：策略 print 只在 FormulaOutput，Formula 那份只有订阅/调度；
    # 「策略停止」多数是用户点停止按钮，且编辑器实例与模型交易实例会各占一个 reqid。
    print('             策略 print 日志 = %s' % d.get('log_path', '（未找到）'))
    print('             当前运行实例：编辑器 %s 个 / 模型交易 %s 个｜最近启动 %s｜手动停止 %s'
          % (d.get('editor_instances', 0), d.get('model_instances', 0),
             d.get('last_run') or '无', d.get('last_stop') or '无'))
    print('             活跃 reqid：%s｜最近 print：%s'
          % (', '.join(d.get('active_reqids') or []) or '无',
             d.get('last_print_reqid') or '无'))
    if d.get('last_stop') and not d.get('active_reqids'):
        print('             ⚠ 「策略停止」= 手动点停止（不是崩溃），且当前没有 WBO 实例在跑；'
              '请在「模型交易」界面重新点运行。')
    elif d.get('last_stop'):
        print('             ⚠ 最近一次「策略停止」= user click btn stop（手动停止，不是崩溃）；'
              '下单只在「模型交易」实例生效，编辑器点运行不产生委托。')
    if d.get('editor_instances', 0) and d.get('model_instances', 0):
        print('             ⚠ 同时存在编辑器 + 模型交易两个实例会抢 orders.json；'
              '请停掉编辑器实例，只在模型交易界面保留唯一一个 WBO。')
    elif d.get('active_by_model', {}).get('WBO', 0) > 1:
        print('             ⚠ 检测到 %d 个 WBO 下单实例同时在跑；请只保留唯一一个，'
              '否则 orders.json 会被重复消费（WBO_Meta 纯数据实例不在此列）。'
              % d.get('active_by_model', {}).get('WBO', 0))
    elif d.get('active_by_model', {}).get('WBO_Meta', 0):
        print('             ℹ 模型交易实例 = WBO %d + WBO_Meta %d（纯数据），'
              '按设计各一个，不是多实例冲突。'
              % (d.get('active_by_model', {}).get('WBO', 0),
                 d.get('active_by_model', {}).get('WBO_Meta', 0)))
    if d.get('outer_fail'):
        print('             ⚠ 日志累计 %d 次导出失败（多为 WBO 重编译前的历史记录）；'
              '若当前仍在增长，检查 QMT 里跑的是否旧版 WBO（仍写 data/_qmt_bridge）。'
              % d.get('outer_fail', 0))
    if (d.get('active_by_model', {}).get('WBO_Meta', 0)
            and not (d.get('meta_full_export') or d.get('cb_export'))):
        print('             ⚠ WBO_Meta 在跑但 META_FULL_EXPORT / CB_EXPORT 都是 0：'
              'QMT 模拟模式 run_time 不触发，旧版 handlebar 直接 return。'
              '请复制 v20261206d 源码重新粘贴并重新运行'
              '（exe「QMT 强制选择 → ⑥ 部署与源码」）。')

    hb = _load(HEARTBEAT)
    print('心跳       : live=%s ts=%s age=%.1fs（>30s 一律 BLOCKED）'
          % (hb.get('live'), _fmt(hb.get('ts')),
             time.time() - float(hb.get('ts') or 0)))
    od = _load(ORDERS)
    meta = od.get('meta') or {}
    ords = od.get('orders') or []
    pending = [o for o in ords if not o.get('consumed')]
    print('订单       : updated=%s live=%s sim=%s token=%s｜共 %d 笔 / 未消费 %d 笔'
          % (od.get('updated'), meta.get('live'), meta.get('sim'),
             '有' if meta.get('token') else '无', len(ords), len(pending)))
    for o in pending[:5]:
        print('             %s %s %s股 @%s  ts=%s'
              % (o.get('qmt_code'), o.get('name'), o.get('qty'),
                 o.get('price'), o.get('ts')))
    if pending and (time.time() - float(hb.get('ts') or 0) > 30):
        print('             ⚠ 心跳已过期（TTL 30s）→ 跑 --keepalive 300 续期到 QMT 下一轮轮询，'
              '否则每轮只会写 BLOCKED(>30s)。')
    fl = _load(FILLS).get('fills') or []
    cnt = collections.Counter(str(x.get('status')) for x in fl)
    print('成交回写   : %s' % (dict(cnt) or '空'))
    for x in fl[-3:]:
        print('             %s %s %s %s' % (x.get('ts'), x.get('status'),
                                            x.get('code'), str(x.get('reason') or '')[:60]))
    pos = (_load(SIM_POS).get('positions') or {})
    print('模拟盘持仓 : %d 只 %s' % (len(pos), list(pos)[:8]))
    push = _load(PUSH)
    rows = ((push.get('items') or {}).get('picks') or {}).get('rows') or []
    print('选股主表   : asof=%s（今天 %s）｜候选 %d 只'
          % (push.get('asof'), time.strftime('%Y-%m-%d'), len(rows)))
    snap = _load(AUCTION_SNAP)
    print('竞价快照   : %s' % (('%s session=%s n=%s age=%.0fs'
                              % (snap.get('time'), snap.get('session'), snap.get('n'),
                                 time.time() - float(snap.get('ts') or 0)))
                             if snap.get('ticks') else '无（09:15~09:25 由 QMT 策略导出）'))
    lead = _load(LEADERS)
    print('竞价龙头   : %s' % (('%s 源=%s %d 只' % (lead.get('generated_at'),
                                                  lead.get('source'),
                                                  len(lead.get('leaders') or [])))
                             if lead.get('leaders') else '无'))
    return d


# ══════════════════════════ 选票 ══════════════════════════

def _xt(code):
    s = str(code or '').strip().upper()
    if '.' in s and s.split('.')[-1] in ('SH', 'SZ', 'BJ'):
        return s
    bare = ''.join(ch for ch in s if ch.isdigit())[-6:]
    if len(bare) != 6:
        return ''
    return bare + ('.SH' if bare[0] in '69' else '.BJ' if bare[0] in '48' else '.SZ')


def _main_board(xt):
    if '.' not in xt:
        return False
    n, m = xt.split('.')
    return ((m == 'SH' and n[:3] in ('600', '601', '603', '605')) or
            (m == 'SZ' and n[:3] in ('000', '001', '002', '003')))


def _col(hdr, names, default):
    for n in names:
        if n in hdr:
            return hdr.index(n)
    return default


def picks_from_push():
    push = _load(PUSH)
    p = (push.get('items') or {}).get('picks') or {}
    hdr, rows = p.get('header') or [], p.get('rows') or []
    i_name = _col(hdr, ['名称'], 0)
    i_code = _col(hdr, ['代码', '股票代码'], 1)
    i_period = _col(hdr, ['周期'], 4)
    i_price = _col(hdr, ['低吸', '低吸区', '买入区', '现价'], 11)
    out = []
    for r in rows:
        if len(r) <= max(i_name, i_code, i_period):
            continue
        px = 0.0
        try:
            if len(r) > i_price and r[i_price]:
                px = float(str(r[i_price]).split('/')[0])
        except Exception:
            pass
        out.append({'name': str(r[i_name]), 'code': str(r[i_code]),
                    'period': str(r[i_period]), 'price': px,
                    'src': 'push_latest', 'asof': push.get('asof')})
    return out


def picks_from_leaders(doc):
    out = []
    for r in (doc.get('leaders') or []):
        out.append({'name': r.get('name') or '', 'code': r.get('code') or '',
                    'period': '竞价龙头', 'price': float(r.get('auction_price') or 0),
                    'src': 'auction_leader', 'asof': doc.get('asof')})
    return out


def _live_prices(codes):
    try:
        from market.rt_quote import rt_quote
        q = rt_quote(codes) or {}
        return {k: float((v or {}).get('price') or 0) for k, v in q.items()}
    except Exception:
        return {}


def build_orders(picks, max_n=5):
    """把候选变成合法 QMT 订单；保留价格/主板/单笔上限三道硬闸。"""
    today = time.strftime('%Y-%m-%d')
    skips = []
    for p in picks:
        p['stale'] = str(p.get('asof') or '') != today
    live = {}
    stale_codes = []
    for p in picks:
        if not p['stale']:
            continue
        xt = _xt(p['code'])
        if xt:
            stale_codes.append(xt.split('.')[1].lower() + xt.split('.')[0])
    if stale_codes:
        live = _live_prices(stale_codes)
        if live:
            print('[force] 候选非当日(%s)，已用实时行情重取 %d 只价格'
                  % (picks[0].get('asof'), len(live)))
    try:
        from live.auto_orders import qty_for
    except Exception:
        qty_for = lambda px: 100  # noqa: E731
    orders, stamp = [], time.strftime('%H%M%S')
    for p in picks:
        xt = _xt(p['code'])
        if not xt or not _main_board(xt):
            skips.append('%s %s（非主板）' % (p['name'], p['code']))
            continue
        bare, mkt = xt.split('.')
        px = p.get('price') or 0
        if p['stale']:
            px = live.get(mkt.lower() + bare) or px
        if px <= 0:
            skips.append('%s %s（无有效价）' % (p['name'], p['code']))
            continue
        qty = int(qty_for(px) or 100)
        cap = int((MAX_ORDER_AMOUNT / px) // 100) * 100
        qty = max(100, min(qty, cap))
        orders.append({
            'id': 'FORCE|%s|%s|%s' % (today, bare, stamp),
            'code': xt, 'name': p['name'], 'side': 'buy', 'qty': qty,
            'price': round(px, 2), 'order_type': 'limit',
            'reason': '运维强制选择 → QMT模拟盘（%s%s）'
                      % (p['src'], '·回放' if p['stale'] else ''),
            'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
            'source': 'qmt_force_select', 'tag': 'FORCE_SELECT',
            'pick_asof': p.get('asof'), 'forced': True,
        })
        if len(orders) >= max_n:
            break
    return orders, skips


def preview(picks, max_n):
    orders, skips = build_orders(picks, max_n)
    print('=== 强制选择预览（%d 笔） ===' % len(orders))
    for o in orders:
        print('  %-10s %-8s %5d股 @%8.2f  金额 %.0f  %s'
              % (o['code'], o['name'], o['qty'], o['price'],
                 o['qty'] * o['price'], o['reason']))
    for s in skips:
        print('  ⨯ 跳过 %s' % s)
    if not orders:
        print('  ⚠ 没有可下単的票：检查主板过滤 / 实时行情 / 候选价')
    return orders


def push_orders(picks, max_n=5, dry=False, keep_sec=KEEPALIVE_SEC):
    orders, skips = build_orders(picks, max_n)
    if dry:
        return preview(picks, max_n)
    if not orders:
        print('❌ 没有合法订单，未写 orders.json')
        return []
    since = time.time() - 2
    try:
        from qmt import qmt_inner_config as QC
        doc = QC.write_orders(orders, meta={'source': 'qmt_force_select',
                                            'sim': True, 'forced': True}, live=True)
    except Exception as e:
        print('❌ write_orders 失败：%s' % e)
        return []
    hb = _load(HEARTBEAT)
    print('✅ 已写 %d 笔模拟订单 → %s' % (len(orders), ORDERS), flush=True)
    print('   meta.live=%s token=%s 心跳 age=%.1fs'
          % (doc['meta'].get('live'), '有' if doc['meta'].get('token') else '无',
             time.time() - float(hb.get('ts') or 0)), flush=True)
    for s in skips:
        print('   ⨯ 跳过 %s' % s, flush=True)
    if keep_sec > 0:
        keep_orders_alive(seconds=keep_sec, since_epoch=since)
    else:
        print('   ⚠ 未启动续期保活：QMT 轮询 70~140s/轮、token TTL 30s，'
              '大概率 BLOCKED(>30s)。请跑 --keepalive 300。', flush=True)
    return orders


def _fills_since(since_epoch):
    fl = _load(FILLS).get('fills') or []
    return [x for x in fl if float(x.get('ts_epoch') or 0) >= float(since_epoch)]


def qmt_log_since(since_epoch):
    """本次推送之后 QMT 两类日志里的关键动作（Formula=passorder / FormulaOutput=策略打印）。"""
    cnt = collections.Counter()
    pats = (QMT_LOG_GLOB, r'D:\QMT\userdata\log\XtClient_Formula_*.log')
    keys = ('POLL_ORDERS', 'SUBMIT', 'SUBMIT_RESULT', 'PASSORDER', '[DEAL]')
    for pat in pats:
        fs = sorted(glob.glob(pat), key=os.path.getmtime)
        if not fs:
            continue
        try:
            lines = open(fs[-1], encoding='utf-8', errors='replace').read().splitlines()
        except Exception:
            continue
        for ln in lines:
            try:
                t = time.mktime(time.strptime(ln[:19], '%Y-%m-%d %H:%M:%S'))
            except Exception:
                continue
            if t < since_epoch - 2:
                continue
            for k in keys:
                if k in ln:
                    cnt[k] += 1
    return dict(cnt)


def verify_outcome(since_epoch):
    """一屏回答用户最关心的问题：选的票到底有没有进 QMT 模拟盘。"""
    new = _fills_since(since_epoch)
    cnt = collections.Counter(str(x.get('status')) for x in new)
    od = _load(ORDERS)
    pending = [o for o in (od.get('orders') or []) if not o.get('consumed')]
    pos = (_load(SIM_POS).get('positions') or {})
    logs = qmt_log_since(since_epoch)
    print('=== 模拟盘结果核验 ===', flush=True)
    print('  新增回执 %d 条 %s｜QMT日志 %s' % (len(new), dict(cnt) or '无', logs or '无'), flush=True)
    for x in new[-8:]:
        print('    %s %-9s %-11s %s' % (x.get('ts'), x.get('status'),
                                        x.get('code') or '-', str(x.get('reason') or '')[:48]),
              flush=True)
    print('  未消费订单 %d 笔｜模拟持仓 %d 只 %s' % (len(pending), len(pos), list(pos)[:8]), flush=True)
    hit = ('SENT' in cnt or 'DEAL' in cnt or bool(pos) or
           bool(logs.get('PASSORDER')) or not pending)
    if hit and 'BLOCKED' not in cnt:
        print('  ✅ 订单已被 QMT 读取并报出（SENT/PASSORDER），未再出现 BLOCKED。', flush=True)
    elif hit:
        print('  ⚠ 已报出但仍夹杂 BLOCKED：QMT 有轮询落在续期窗口外，可加大 --keepalive。',
              flush=True)
    else:
        print('  ❌ QMT 仍未消费订单：检查 QMT「模型交易」是否在运行、WBO 是否新版、'
              '以及心跳续期是否覆盖到它的下一轮轮询。', flush=True)
    return hit


def keep_orders_alive(seconds=KEEPALIVE_SEC, interval=KEEPALIVE_INTERVAL, since_epoch=None):
    """推送后持续续签心跳/token，直到订单被 QMT 消费或超时。

    只调用 qmt_inner_config.refresh_orders_meta()：重签 HMAC token + 刷 live_heartbeat，
    二次读取 orders 保留 QMT 刚写的 consumed=True，绝不重放、绝不降低 fail-closed。
    """
    try:
        from qmt import qmt_inner_config as QC
    except Exception as e:
        print('❌ 无法导入 qmt_inner_config：%s' % e, flush=True)
        return False
    since = float(since_epoch or time.time())
    t0 = time.time()
    last_report = 0.0
    print('[keepalive] 启动：每 %ds 续签心跳/token，最长 %ds（QMT 轮询 70~140s/轮）'
          % (interval, seconds), flush=True)
    while time.time() - t0 < seconds:
        doc = _load(ORDERS)
        pending = [o for o in (doc.get('orders') or []) if not o.get('consumed')]
        if not pending:
            print('[keepalive] ✅ 全部订单已消费（t+%.0fs）' % (time.time() - t0), flush=True)
            verify_outcome(since)
            return True
        ok = False
        try:
            ok = QC.refresh_orders_meta()
        except Exception as e:
            print('[keepalive] 续签异常：%s' % e, flush=True)
        if not ok:
            print('[keepalive] ❌ 续签失败（总闸/账号/心跳被关或 orders.meta.live=False），停止保活。',
                  flush=True)
            break
        if time.time() - last_report >= 24:
            hb = _load(HEARTBEAT)
            fresh = _fills_since(since)
            c = collections.Counter(str(x.get('status')) for x in fresh)
            print('[keepalive] t+%.0fs 待消费 %d 笔｜心跳 age=%.1fs｜新回执 %s'
                  % (time.time() - t0, len(pending),
                     time.time() - float(hb.get('ts') or 0), dict(c) or '无'), flush=True)
            last_report = time.time()
        time.sleep(interval)
    print('[keepalive] ⏰ 结束（t+%.0fs）' % (time.time() - t0), flush=True)
    return verify_outcome(since)


def clear_orders():
    """清空残留未消费单（不写 live=False，避免 QMT 重启后把旧单当新单重放/记 EXPIRED）。"""
    try:
        from qmt import qmt_inner_config as QC
        QC.write_orders([], meta={'source': 'qmt_force_select', 'sim': True,
                                  'cleared': True}, live=True)
        print('✅ 已清空 orders.json（保留 fresh token/心跳；QMT 重启不会重放旧单）')
    except Exception as e:
        print('❌ 清空失败：%s' % e)


# ══════════════════════════ 集合竞价龙头 ══════════════════════════

def _auction_codes():
    pool = _load(POOL).get('codes') or []
    if pool:
        return [str(c) for c in pool][:500]
    uni = _load(os.path.join(ROOT, 'data', 'picks', 'candidate_universe.json'))
    out = []
    for c in (uni.get('midcap') or []):
        xt = _xt(c)
        if xt:
            out.append(xt)
    return out[:500]


def leaders(top=10, force=False):
    now = time.localtime()
    in_window = (9 * 60 + 15) <= (now.tm_hour * 60 + now.tm_min) <= (9 * 60 + 25)
    codes = _auction_codes()
    _atomic(AUCTION_REQ, {'asof': time.strftime('%Y-%m-%d'),
                          'force': bool(force or not in_window),
                          'codes': codes, 'n': len(codes),
                          'by': 'qmt_force_select', 'ts': time.time()})
    print('[leaders] 已下发竞价请求 %d 只 → %s（force=%s，QMT 策略 10s 内导出）'
          % (len(codes), os.path.basename(AUCTION_REQ), force or not in_window))
    from core.auction_feed import AuctionFeed
    # 2026-12-06：这是**诊断命令**，非交易时段也要能看 QMT 导出的 FORCED 快照，
    # 所以显式开 AUCTION_QMT_FORCE；生产 DEFAULT_CHAIN 不开，FORCED 一律降级。
    os.environ.setdefault('AUCTION_QMT_FORCE', '1')
    feed = AuctionFeed(('qmt_l1', 'eastmoney', 'tencent_l1', 'offline'))
    snap = feed.fetch()
    try:
        from screen import auction_leader as AL
        rows = AL.score_quotes(snap.quotes, asof=snap.asof, enrich=False)
    except Exception as e:
        print('[leaders] 打分失败：%s' % e)
        rows = []
    doc = {'asof': snap.asof, 'source': snap.source,
           'capabilities': snap.capabilities, 'degraded': snap.degraded,
           'errors': snap.errors, 'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
           'leaders': rows[:top]}
    _atomic(LEADERS, doc)
    print('=== 竞价龙头 %s ｜源=%s ｜有效 %d 只 ===' % (snap.asof, snap.source or '无', len(rows)))
    print('   能力位 %s' % snap.capabilities)
    if snap.degraded:
        print('   降级：%s' % '；'.join(snap.degraded))
    for i, r in enumerate(rows[:top], 1):
        print('  %2d. %-9s %-10s gap%+6.2f%% 分%2d %s'
              % (i, r.get('name'), r.get('code'), r.get('gap_pct') or 0,
                 r.get('score') or 0, r.get('sector') or ''))
    if snap.source != 'qmt_l1':
        print('   ⚠ 当前不是 QMT 竞价快照（QMT 策略需粘贴新版 core/qmt/WBO.py 重编译，'
              '且只在 09:15~09:25 或 force 请求下导出）。')
    return doc


# ══════════════════════════ CLI ══════════════════════════

def main():
    ap = argparse.ArgumentParser(description='QMT 强制选择 + 模拟盘链路自检')
    ap.add_argument('--source', choices=['AUTO', 'QMT', 'OFFLINE', 'auto', 'qmt', 'offline'])
    ap.add_argument('--source-show', action='store_true')
    ap.add_argument('--preview', action='store_true', help='只预览将要强制选择的票')
    ap.add_argument('--leaders', action='store_true', help='集合竞价龙头（QMT 源优先）')
    ap.add_argument('--use-leaders', action='store_true', help='--push 时用已保存的竞价龙头')
    ap.add_argument('--push', action='store_true', help='强制写 orders.json 到 QMT 模拟盘')
    ap.add_argument('--all', action='store_true', help='竞价龙头 + 强制推送')
    ap.add_argument('--dry', action='store_true', help='配合 --push：只预览不写单')
    ap.add_argument('--clear', action='store_true', help='清空残留未消费单')
    ap.add_argument('--keepalive', type=int, default=None, metavar='SEC',
                    help='保活秒数：单独用=只对已下单续期；配合 --push/--all = 推送后续期（默认 300）')
    ap.add_argument('--no-keepalive', action='store_true', help='推送后不续期（仅调试）')
    ap.add_argument('--max', type=int, default=5)
    ap.add_argument('--top', type=int, default=10)
    a = ap.parse_args()
    keep_sec = 0 if a.no_keepalive else (
        a.keepalive if a.keepalive is not None else KEEPALIVE_SEC)

    did = False
    if a.source_show:
        print('DATA_SOURCE 档位 = %s（落盘 %s）' % (read_source(), FLAG))
        did = True
    if a.clear:
        clear_orders()
        return 0
    if a.source:
        return set_source(a.source)

    lead_doc = None
    if a.leaders or a.all:
        lead_doc = leaders(top=a.top)
        did = True
    if a.push or a.all or a.preview or a.dry:
        if a.use_leaders or a.all:
            lead_doc = lead_doc or _load(LEADERS)
            picks = picks_from_leaders(lead_doc)
            if not picks:
                print('⚠ 无竞价龙头，回退 push_latest 主表')
                picks = picks_from_push()
        else:
            picks = picks_from_push()
        if a.preview or a.dry:
            preview(picks, a.max)
        if (a.push or a.all) and not a.dry:
            push_orders(picks, max_n=a.max, keep_sec=keep_sec)
        did = True
    if a.keepalive is not None and not (a.push or a.all):
        # 不重新推单，只把已有 pending 单的心跳/token 续到 QMT 下一轮
        keep_orders_alive(seconds=keep_sec, since_epoch=time.time() - 60)
        did = True
    if not did:
        status()
    return 0


if __name__ == '__main__':
    sys.exit(main())
