# -*- coding: utf-8 -*-
"""QMT 模拟盘持仓台账（2026-11-27 用户要求：模拟盘没有持仓怎么验证？应该有）。

现状：QMT 模拟单用 BS|/SS| 前缀走 passorder，成交回调 deal_callback 写 fills.json，
但 positions_export.json 是**真实账户**持仓，不含模拟单 → 手机/PC 看不到模拟持仓。

本模块从 fills.json 重建模拟持仓：
  - status=SENT/FILLED 且 (tag/user_order_id 带 BS|/SS| 前缀) 的成交视为模拟成交
  - 买入加仓/卖出减仓，按裸码聚合
  - 输出 data/_qmt_bridge/sim_positions.json（与 real positions_export.json 分开）
  - 当前价用腾讯实时，算浮盈

用法：python smalltools/qmt/qmt_sim_positions.py [--rebuild]
"""
from __future__ import print_function
import argparse, io, json, os, sys
# 2026-12-02：搬到 qmt/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
BR = os.path.join(ROOT, 'data', '_qmt_bridge')
FILLS = os.path.join(BR, 'fills.json')
OUT = os.path.join(BR, 'sim_positions.json')


def _prefix(x):
    s = str(x or '')
    return s.startswith(('BS|', 'SS|', 'B|', 'S|'))


def rebuild():
    d = json.load(open(FILLS, encoding='utf-8'))
    fills = d.get('fills') or []
    pos = {}
    for f in fills:
        st = str(f.get('status') or '').upper()
        if st not in ('SENT', 'FILLED', 'TRADE', 'DEAL'):
            continue
        uid = str(f.get('user_order_id') or f.get('tag') or '')
        if not _prefix(uid):
            continue
        code = str(f.get('code') or '')
        if not code:
            continue
        bare = code.split('.')[0]
        qty = int(f.get('qty') or 0)
        px = float(f.get('price') or 0)
        side_buy = uid.startswith(('BS|', 'B|'))
        if qty <= 0 or px <= 0:
            continue
        p = pos.setdefault(bare, {'code': code, 'qty': 0, 'cost': 0.0, 'trades': 0})
        if side_buy:
            p['cost'] = (p['cost']*p['qty'] + px*qty) / (p['qty']+qty)
            p['qty'] += qty
        else:
            p['qty'] = max(0, p['qty'] - qty)
        p['trades'] += 1
    pos = {k: v for k, v in pos.items() if v['qty'] > 0}
    # BUG7修：tmp + os.replace 原子写，与 QMT deal_callback 写同文件并发安全
    _tmp = OUT + '.tmp'
    json.dump({'ts': __import__('time').time(), 'positions': pos},
              io.open(_tmp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    os.replace(_tmp, OUT)
    return pos


def show():
    if not os.path.exists(OUT):
        rebuild()
    d = json.load(open(OUT, encoding='utf-8'))
    pos = d.get('positions') or {}
    if not pos:
        print('QMT 模拟盘当前空仓（fills 中无有效 BS|/SS| 成交）')
        return
    codes = [('sh' if k.startswith('6') else 'sz') + k for k in pos]
    sys.path.insert(0, HERE)
    from market.rt_quote import rt_quote
    q = rt_quote(codes)
    print('=== QMT 模拟盘持仓（重建自 fills）===')
    for k, p in pos.items():
        full = ('sh' if k.startswith('6') else 'sz') + k
        px = (q.get(full) or {}).get('price') or p['cost']
        pnl = (px/p['cost']-1)*100
        print('  %-9s %-10s qty=%d cost=%.2f last=%.2f pnl=%+.1f%% trades=%d' % (
            k, p.get('name',''), p['qty'], p['cost'], px, pnl, p['trades']))


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--rebuild', action='store_true')
    args = ap.parse_args()
    if args.rebuild:
        p = rebuild(); print('rebuilt', len(p), 'positions ->', OUT)
        # 2026-11-27：模拟成交落台账后自动桥接进 PC 银泰账户视图(qmt_live) + 推 APK
        try:
            from qmt import qmt_sim_to_view as bridge 
            bridge.bridge(dry=False, push=True)
        except Exception as e:
            print('[warn] sim_positions→qmt_live 桥接失败:', e)
    show()
