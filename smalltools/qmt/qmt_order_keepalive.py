# -*- coding: utf-8 -*-
"""QMT 订单心跳续期（2026-12-07，公共单一事实源）。

为什么需要：QMT 内置的 `resonance_poll` 实测 70~140s 一轮（全历史 + 分钟 + 竞价导出拖慢），
而 `live_heartbeat.json` 与 orders.meta.token 的 TTL 只有 30s。一次性 `write_orders()`
签发的 token 在 QMT 下一轮读到之前必然过期 → 每轮写 `BLOCKED(>30s)`、passorder 为 0。

本模块只做一件事：在**已有未消费订单**期间每 8s 重签 token + 刷新心跳/令牌，
最长 300s（覆盖 ≥2 轮轮询），订单被消费即提前结束。
只调用 `qmt_inner_config.refresh_orders_meta()`：**不改 orders/consumed、不放宽任何安全闸**。

调用方：
  * `smalltools/qmt/qmt_force_select.py --push` / `--keepalive`（同步调用，保持原行为）
  * `smalltools/live/auto_orders.py` 写单成功后 `start_keepalive_bg()`（后台线程，
    在 publish_candidates 常驻守护进程里自然存活；独立脚本 __main__ 会 join 等待）
"""
from __future__ import print_function

import collections
import glob
import json
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

BR = os.path.join(ROOT, 'data', 'qmt_bridge')
ORDERS = os.path.join(BR, 'orders.json')
FILLS = os.path.join(BR, 'fills.json')
SIM_POS = os.path.join(BR, 'sim_positions.json')
HEARTBEAT = os.path.join(BR, 'live_heartbeat.json')
try:
    from util import bootstrap as _bsq
    _QMT_LOG_DIR = os.path.join(_bsq.qmt_root(), 'userdata', 'log')
except Exception:  # noqa: BLE001
    _QMT_LOG_DIR = r'D:\QMT\userdata\log'
QMT_LOG_GLOB = os.path.join(_QMT_LOG_DIR, 'XtClient_FormulaOutput_*.log')
QMT_TRADE_LOG_GLOB = os.path.join(_QMT_LOG_DIR, 'XtClient_Formula_*.log')

KEEPALIVE_SEC = 300          # 覆盖 ≥2 轮 QMT 轮询（实测 70~140s/轮）
KEEPALIVE_INTERVAL = 8       # 远小于 30s 心跳/token TTL


def _load(p, default=None):
    try:
        return json.load(open(p, encoding='utf-8')) or ({} if default is None else default)
    except Exception:
        return {} if default is None else default


def _fills_since(since_epoch):
    fl = _load(FILLS).get('fills') or []
    return [x for x in fl if float(x.get('ts_epoch') or 0) >= float(since_epoch)]


def qmt_log_since(since_epoch):
    """本次推送之后 QMT 两类日志里的关键动作（Formula=passorder / FormulaOutput=策略打印）。"""
    cnt = collections.Counter()
    pats = (QMT_LOG_GLOB, QMT_TRADE_LOG_GLOB)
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
    """一屏回答「选的票到底有没有进 QMT 模拟盘」。"""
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
    """推送后持续续签心跳/token，直到订单被 QMT 消费或超时（同步阻塞版）。"""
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
            # 文件占用/瞬时 IO 错误不立即停保活（QMT 与 PC 同时写 orders.json）。
            consecutive_fail = globals().get('_consecutive_fail', 0) + 1
            globals()['_consecutive_fail'] = consecutive_fail
            print('[keepalive] 续签异常(%d/5)：%s' % (consecutive_fail, str(e)[:100]), flush=True)
            if consecutive_fail >= 5:
                print('[keepalive] ❌ 连续 5 次续签失败，停止保活。', flush=True)
                break
            time.sleep(interval)
            continue
        globals()['_consecutive_fail'] = 0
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


_TH_LOCK = threading.Lock()
_THREAD = None


def start_keepalive_bg(seconds=KEEPALIVE_SEC, interval=KEEPALIVE_INTERVAL, since_epoch=None):
    """自动推单接入点：后台线程续期；已有活线程时不重复启动。

    在 publish_candidates 常驻守护进程里调用，线程随进程存活；
    独立 `python auto_orders.py` 场景由 __main__ join 等待。
    """
    global _THREAD
    with _TH_LOCK:
        if _THREAD is not None and _THREAD.is_alive():
            print('[keepalive] 已有续期线程在跑，跳过重复启动', flush=True)
            return _THREAD
        _THREAD = threading.Thread(
            target=keep_orders_alive,
            kwargs={'seconds': seconds, 'interval': interval,
                    'since_epoch': since_epoch or time.time()},
            name='qmt-keepalive', daemon=True)
        _THREAD.start()
        return _THREAD


def wait_keepalive(timeout=None):
    """独立脚本用：等后台续期线程结束（守护进程里不要调用）。"""
    t = _THREAD
    if t is not None and t.is_alive():
        t.join(timeout)
    return t
