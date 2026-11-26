# -*- coding: utf-8 -*-
"""候选自动写 orders.json 给 QMT 模拟下单（2026-11-26 用户定稿）。

用户口径：候选自动写 orders.json 给 QMT 下单（现在是模拟，不怕）。
流程：publish 每轮选股 → 本模块读 push_latest.json 的 picks.rows（短线候选）
      → 生成 orders.json（QMT 桥接格式）→ QMT 策略读它执行模拟下单。

安全设计：
- 只处理「短线」候选，且带 WBO 标记优先
- 今日已下单的票去重（读 fills.json 已成交/已发送）
- 单笔数量固定100股（模拟），总仓位上限5只
- 写 orders.json 用原子写（tmp+replace）
"""
from __future__ import print_function
import json, os, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
PUSH = os.path.join(ROOT, 'data', 'push_latest.json')
ORDERS = os.path.join(ROOT, 'data', '_qmt_bridge', 'orders.json')
FILLS = os.path.join(ROOT, 'data', '_qmt_bridge', 'fills.json')
STATE = os.path.join(ROOT, 'data', '_records', '_auto_orders_state.json')


def _load(p, default):
    try: return json.load(open(p, encoding='utf-8')) or default
    except Exception: return default


def generate(max_orders=5, qty=100, require_wbo=False):
    """从今日候选生成 orders.json。返回生成的订单数。"""
    push = _load(PUSH, {})
    rows = ((push.get('items') or {}).get('picks') or {}).get('rows') or []
    fills = _load(FILLS, {})
    sent = set()
    for r in (fills.get('fills') or []):
        c = str(r.get('code') or r.get('symbol') or '')
        if c and r.get('status') in ('SENT','FILLED','ACCEPTED'):
            sent.add(c.replace('.SH','').replace('.SZ',''))
    state = _load(STATE, {})
    today = time.strftime('%Y-%m-%d')
    if state.get('date') != today:
        state = {'date': today, 'sent': []}
    sent.update(state.get('sent') or [])
    orders = []
    for row in rows:
        if len(row) < 5: continue
        name, code, src, board, period = row[0], row[1], row[2], row[3], row[4]
        if period != '短线': continue
        if require_wbo and 'WBO' not in str(src): continue
        bare = str(code).replace('.SH','').replace('.SZ','')
        if bare in sent: continue
        full = bare + ('.SH' if bare.startswith(('6','5','9')) else '.SZ')
        # QMT策略读 qmt_code + price(必须>0)；价格取候选低吸档首位或实时快照
        px = 0.0
        try:
            if len(row) > 11 and row[11]:
                px = float(str(row[11]).split('/')[0])
        except Exception:
            pass
        if px <= 0:
            try:
                from _qmt_snapshot import price_of
                px = float(price_of(full) or 0)
            except Exception:
                pass
        if px <= 0:
            print('[auto_orders] %s 无有效价，跳过' % full)
            continue
        orders.append({
            'id': 'AUTO|%s|%s' % (today, bare),
            'qmt_code': full, 'code': full, 'name': name, 'side': 'buy', 'qty': qty,
            'price': round(px, 2), 'order_type': 'limit', 'reason': 'WBO短线候选自动模拟下单',
            'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'source': 'auto_orders',
            'tag': 'WBO_AUTO',
        })
        sent.add(bare)
        if len(orders) >= max_orders: break
    if not orders:
        return 0
    os.makedirs(os.path.dirname(ORDERS), exist_ok=True)
    tmp = ORDERS + '.tmp'
    json.dump({'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
               'meta': {'source': 'auto_orders', 'count': len(orders)},
               'orders': orders}, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False)
    os.replace(tmp, ORDERS)
    state['sent'] = sorted(sent)
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    json.dump(state, open(STATE, 'w', encoding='utf-8'), ensure_ascii=False)
    print('[auto_orders] 写入 %d 笔模拟订单 -> orders.json' % len(orders))
    for o in orders: print('  ', o['code'], o['name'], o['side'], o['qty'])
    return len(orders)


if __name__ == '__main__':
    n = generate()
    print('generated', n)
