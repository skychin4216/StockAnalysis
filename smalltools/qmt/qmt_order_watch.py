# -*- coding: utf-8 -*-
"""QMT 订单生成链路监控（2026-12-07）。

轮询桥接与 QMT 日志，回答一个问题：**QMT 到底有没有生成/执行订单**。
每轮输出一行到 stdout + 日志文件（默认 output/qmt_order_watch_YYYYMMDD.log）：
  orders.json 更新时刻/未消费笔数/新订单 id
  fills.json 新增回执（SENT/DEAL/BLOCKED...）
  live_heartbeat age（>30s 时订单会被 fail-closed BLOCKED）
  QMT FormulaOutput + Formula 两类日志的 POLL_ORDERS / SUBMIT / PASSORDER / DEAL 计数

用法：
  python smalltools/qmt/qmt_order_watch.py --minutes 80 --interval 20
  python smalltools/qmt/qmt_order_watch.py --minutes 5 --interval 5 --log output/watch_smoke.log
"""
from __future__ import print_function

import argparse
import collections
import datetime
import glob
import io
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)
BR = os.path.join(ROOT, 'data', 'qmt_bridge')
try:
    from util import bootstrap as _bsq
    _QMT_LOG_DIR = os.path.join(_bsq.qmt_root(), 'userdata', 'log')
except Exception:  # noqa: BLE001
    _QMT_LOG_DIR = r'D:\QMT\userdata\log'
QMT_LOG = os.path.join(_QMT_LOG_DIR, 'XtClient_FormulaOutput_*.log')
QMT_TRADE_LOG = os.path.join(_QMT_LOG_DIR, 'XtClient_Formula_*.log')
KEYS = ('POLL_ORDERS', 'SUBMIT', 'SUBMIT_RESULT', 'PASSORDER', '[DEAL]')


def _load(path):
    try:
        return json.load(io.open(path, encoding='utf-8'))
    except Exception:
        return {}


def _log_counts(since_epoch):
    cnt = collections.Counter()
    for pat in (QMT_LOG, QMT_TRADE_LOG):
        for p in sorted(glob.glob(pat), key=os.path.getmtime)[-2:]:
            try:
                lines = io.open(p, encoding='utf-8', errors='ignore').read().splitlines()
            except OSError:
                continue
            for ln in lines:
                try:
                    t = time.mktime(time.strptime(ln[:19], '%Y-%m-%d %H:%M:%S'))
                except Exception:
                    continue
                if t < since_epoch - 2:
                    continue
                for k in KEYS:
                    if k in ln:
                        cnt[k] += 1
    return dict(cnt)


def snapshot(t0):
    od = _load(os.path.join(BR, 'orders.json'))
    fl = _load(os.path.join(BR, 'fills.json'))
    hb = _load(os.path.join(BR, 'live_heartbeat.json'))
    orders = od.get('orders') or []
    fills = fl.get('fills') or []
    new_fills = [x for x in fills if float(x.get('ts_epoch') or 0) >= t0]
    new_orders = [o for o in orders if str(o.get('ts') or '') >=
                  datetime.datetime.fromtimestamp(t0).strftime('%Y-%m-%d %H:%M:%S')]
    hb_age = round(time.time() - float(hb.get('ts') or 0), 1)
    return {
        'orders_updated': od.get('updated') or '-',
        'orders_n': len(orders),
        'unconsumed': sum(0 if o.get('consumed') else 1 for o in orders),
        'new_orders': len(new_orders),
        'new_order_ids': [o.get('id') for o in new_orders][:5],
        'fills_total': len(fills),
        'new_fills': len(new_fills),
        'new_fill_status': dict(collections.Counter(str(x.get('status')) for x in new_fills)),
        'hb_age': hb_age,
        'hb_live': bool(hb.get('live')),
        'log': _log_counts(t0),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--minutes', type=float, default=80.0)
    ap.add_argument('--interval', type=float, default=20.0)
    ap.add_argument('--log', default='')
    a = ap.parse_args()
    out = a.log or os.path.join(ROOT, 'output', 'qmt_order_watch_%s.log' %
                                datetime.datetime.now().strftime('%Y%m%d'))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    t0 = time.time()
    end = t0 + a.minutes * 60
    first = snapshot(t0)
    print('=== QMT 订单监控启动 %s → %s（%s 分钟 / 每 %ss）===' %
          (datetime.datetime.now().strftime('%H:%M:%S'),
           datetime.datetime.fromtimestamp(end).strftime('%H:%M:%S'),
           a.minutes, a.interval), flush=True)
    print('基线 orders=%s unconsumed=%d fills=%d hb_age=%.1fs' %
          (first['orders_updated'], first['unconsumed'], first['fills_total'],
           first['hb_age']), flush=True)
    with io.open(out, 'a', encoding='utf-8') as f:
        f.write('=== START %s ===\n' % datetime.datetime.now().isoformat(timespec='seconds'))
        f.write(json.dumps({'baseline': first}, ensure_ascii=False) + '\n')
    last_sig = None
    while time.time() < end:
        s = snapshot(t0)
        sig = (s['orders_updated'], s['unconsumed'], s['fills_total'],
               s['hb_live'], json.dumps(s['log'], sort_keys=True))
        flag = ''
        if s['new_orders'] or s['new_fills'] or any(s['log'].get(k) for k in ('PASSORDER', '[DEAL]')):
            flag = '  <<< 订单/执行有变化'
        if s['unconsumed'] and s['hb_age'] > 30:
            flag += '  ⚠ 未消费单 + 心跳过期（会 BLOCKED）'
        line = ('%s orders=%s n=%d unconsumed=%d new=%d fills+%d%s hb_age=%.0fs '
                'log=%s%s') % (
            datetime.datetime.now().strftime('%H:%M:%S'), s['orders_updated'],
            s['orders_n'], s['unconsumed'], s['new_orders'], s['new_fills'],
            s['new_fill_status'] or '', s['hb_age'], s['log'] or '-', flag)
        if sig != last_sig or flag:
            print(line, flush=True)
            with io.open(out, 'a', encoding='utf-8') as f:
                f.write(line + '\n')
            last_sig = sig
        time.sleep(a.interval)
    print('=== 监控结束 %s，日志 %s ===' %
          (datetime.datetime.now().strftime('%H:%M:%S'), out), flush=True)


if __name__ == '__main__':
    main()
