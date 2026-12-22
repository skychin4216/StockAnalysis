# -*- coding: utf-8 -*-
"""QMT 模拟盘对账可视化（2026-11-27 用户要求：PC 侧从 fills/日志重建模拟持仓台账）。

三源合并：
  1. orders.json          —— PC 下发给 QMT 的订单（含 consumed 状态）
  2. fills.json           —— QMT 回执（SENT/BLOCKED/DEAL/FAILED）
  3. QMT XtClient_Formula_YYYYMMDD.log —— passorder 实际执行记录（最权威，不滚动）
  4. sim_positions.json   —— deal_callback 持久台账（QMT 端写入，只有真成交才有）

输出：
  - 终端表格：每笔订单的下发→执行→成交三段状态
  - data/qmt_bridge/sim_audit.json（机器可读）

关键事实（2026-11-27 实测）：
  QMT 日志 passorder 共 5 次（11-20 ×3 / 11-26 ×1 / 11-27 ×1），DEAL 回调 0 次
  → 模拟单全部「已报未成交」，故任何持仓台账都为空，这是正常的。
"""
from __future__ import print_function
import argparse, glob, io, json, os, re, sys, time

# 2026-12-02：搬到 qmt/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
BR = os.path.join(ROOT, 'data', 'qmt_bridge')
try:
    from util import bootstrap as _bsq
    QMT_LOG_DIR = os.path.join(_bsq.qmt_root(), 'userdata', 'log')
except Exception:  # noqa: BLE001
    QMT_LOG_DIR = r'D:\QMT\userdata\log'
OUT = os.path.join(BR, 'sim_audit.json')


def _jload(p, default):
    try:
        return json.load(io.open(p, encoding='utf-8'))
    except Exception:
        return default


def parse_qmt_logs(days=10):
    """从 QMT 策略日志提取 passorder 执行记录（不滚动，最权威）。"""
    out = []
    pat = re.compile(r'^([\d\-]+ [\d:,]+).*PYTHON PASSORDER.*accountID:(\d+), orderCode:(\S+?), prType:\d+, modelPrice:([\d.]+), modelVolume:([\d.]+)')
    logs = sorted(glob.glob(os.path.join(QMT_LOG_DIR, 'XtClient_Formula_*.log')))[-days:]
    for p in logs:
        try:
            lines = io.open(p, encoding='utf-8', errors='ignore').read().splitlines()
        except Exception:
            continue
        for ln in lines:
            if 'PYTHON PASSORDER' not in ln:
                continue
            m = pat.search(ln)
            if m:
                out.append({'time': m.group(1)[:19], 'account': m.group(2),
                            'code': m.group(3), 'price': float(m.group(4)),
                            'qty': int(float(m.group(5))), 'log': os.path.basename(p)})
    return out


def audit():
    orders_doc = _jload(os.path.join(BR, 'orders.json'), {})
    orders = orders_doc.get('orders') or []
    fills_doc = _jload(os.path.join(BR, 'fills.json'), {})
    fills = fills_doc.get('fills') or []
    sim = _jload(os.path.join(BR, 'sim_positions.json'), {})
    executed = parse_qmt_logs()

    # 按裸码匹配 orders 与日志执行
    exec_codes = {}
    for e in executed:
        bare = e['code'].split('.')[0]
        exec_codes.setdefault(bare, []).append(e)

    rows = []
    for o in orders:
        bare = str(o.get('qmt_code') or o.get('code') or '').split('.')[0]
        side = o.get('side')
        ex = [e for e in exec_codes.get(bare, []) if abs(e['price'] - float(o.get('price') or 0)) < 0.01]
        row = {'id': o.get('id'), 'code': bare, 'name': o.get('name'),
               'side': side, 'qty': o.get('qty'), 'price': o.get('price'),
               'ts': o.get('ts'), 'consumed': bool(o.get('consumed')),
               'executed': bool(ex), 'exec_time': ex[-1]['time'] if ex else None,
               'in_sim_positions': bare in (sim.get('positions') or {}),
               'stage': ('成交' if bare in (sim.get('positions') or {}) else
                         '已报未成交' if ex else
                         '已下发未执行' if o.get('consumed') else '待下发')}
        rows.append(row)

    # 日志里有但 orders 已滚出的历史执行
    seen = {(r['code']) for r in rows}
    for bare, exs in exec_codes.items():
        if bare not in seen:
            rows.append({'id': 'LOG_ONLY', 'code': bare, 'name': '', 'side': 'buy',
                         'qty': exs[-1]['qty'], 'price': exs[-1]['price'], 'ts': exs[-1]['time'],
                         'consumed': True, 'executed': True, 'exec_time': exs[-1]['time'],
                         'in_sim_positions': bare in (sim.get('positions') or {}),
                         'stage': '成交' if bare in (sim.get('positions') or {}) else '历史已报(订单已滚出)'})

    doc = {'ts': time.time(), 'source': 'orders+fills+QtLog+sim_positions',
           'qmt_passorder_total': len(executed),
           'fills_status': {s: sum(1 for f in fills if f.get('status') == s)
                            for s in set(str(f.get('status')) for f in fills)},
           'sim_positions': sim.get('positions') or {}, 'rows': rows}
    json.dump(doc, io.open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    return doc


def show(doc):
    print('=== QMT 模拟盘对账 ===')
    print('QMT日志 passorder 累计 %d 次 | fills状态 %s' % (
        doc['qmt_passorder_total'], doc['fills_status']))
    print('%-28s %-8s %-6s %-7s %-7s %-12s %s' % ('ID', '代码', '方向', '数量', '价格', '执行时间', '阶段'))
    for r in doc['rows']:
        print('%-28s %-8s %-6s %-7s %-7s %-12s %s' % (
            str(r['id'])[:28], r['code'], r['side'], r['qty'], r['price'],
            r.get('exec_time') or '-', r['stage']))
    pos = doc['sim_positions']
    if pos:
        print('--- 模拟持仓台账 ---')
        for k, p in pos.items():
            print('  %s qty=%s cost=%.2f trades=%s' % (k, p['qty'], p['cost'], p['trades']))
    else:
        print('--- 模拟持仓台账：空（所有单均未成交，符合预期）---')


if __name__ == '__main__':
    show(audit())
