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
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
from util import bootstrap as _bootstrap # noqa: E402
_bootstrap.ensure_path()  # 2026-12-02：QMT 子目录迁入 qmt/ 后仍需裸名可解析
PUSH = os.path.join(ROOT, 'data', 'push_latest.json')
ORDERS = os.path.join(ROOT, 'data', 'qmt_bridge', 'orders.json')
FILLS = os.path.join(ROOT, 'data', 'qmt_bridge', 'fills.json')
STATE = os.path.join(ROOT, 'data', '_records', '_auto_orders_state.json')


def _load(p, default):
    try: return json.load(open(p, encoding='utf-8')) or default
    except Exception: return default


def _equity():
    """账户权益（元）：优先 qmt_bridge/account.json 的 total_asset，其次环境变量，最后 10 万默认。"""
    for name in ('account.json', 'asset.json'):
        try:
            d = _load(os.path.join(os.path.dirname(ORDERS), name), {})
            for k in ('total_asset', 'totalAsset', 'asset', 'equity'):
                v = d.get(k) if isinstance(d, dict) else None
                if v:
                    return float(v)
        except Exception:  # noqa: BLE001
            pass
    try:
        return float(os.environ.get('QMT_EQUITY', '100000'))
    except ValueError:
        return 100000.0


def qty_for(price, equity=None, risk_pct=0.005, stop_pct=0.05, max_pos_pct=0.10):
    """风险预算 sizing（2026-12-04）：按「单笔风险 0.5% / 止损 5%」和「单票不超 10%」取小。

    原来固定 100 股：300 元票只有 3 万分之一仓位，5 元票却过重。改为：
      风险预算 = 权益 × risk_pct，可承受股数 = 风险预算 / (价 × stop_pct)
      仓位上限 = 权益 × max_pos_pct / 价
    取两者较小值，向下取整到 100 股，最少 100。
    """
    if not price or price <= 0:
        return 100
    eq = float(equity if equity is not None else _equity())
    by_risk = (eq * risk_pct) / (price * stop_pct)
    by_pos = (eq * max_pos_pct) / price
    lots = int(min(by_risk, by_pos) // 100)
    return max(100, lots * 100)


def _in_trade_window():
    """交易日 09:25~15:05 才允许下单。

    2026-11-30：夜间/周末跑轮生成的订单价格是当日收盘前快照，QMT 端 `ts[:10]` 日期闸
    次日必判 EXPIRED（`WBO.EXPIRED`），等于白写一份 orders.json 并可能覆盖有效文件。
    需要预演时用 AUTO_ORDERS_ANYTIME=1 强制放行。
    """
    if os.environ.get('AUTO_ORDERS_ANYTIME', '').strip().lower() in ('1', 'true', 'yes', 'on'):
        return True
    lt = time.localtime()
    if lt.tm_wday >= 5:
        return False
    hm = lt.tm_hour * 60 + lt.tm_min
    return (9 * 60 + 25) <= hm <= (15 * 60 + 5)


def generate(max_orders=5, qty=None, require_wbo=False, dry=False, return_orders=False):
    """从今日候选生成 orders.json。返回生成的订单数。

    dry=True：只返回订单清单，不写 orders.json / 不改 state（exe「预览订单」用），
    且不受交易时段闸限制（预览随时可看）。
    """
    if not dry and not _in_trade_window():
        print('[auto_orders] 非交易时段，跳过下单（需预演设 AUTO_ORDERS_ANYTIME=1）')
        return 0
    push = _load(PUSH, {})
    # 2026-11-26 P1修：只处理当日候选，绝不拿T-1的push下单
    asof = str(push.get('asof') or '')
    if not asof or asof != time.strftime('%Y-%m-%d'):
        print('[auto_orders] push asof=%s 非今日，跳过' % asof)
        return 0
    rows = ((push.get('items') or {}).get('picks') or {}).get('rows') or []
    # 2026-12-04：按表头定位列，避免主表列序调整后索引错位导致「永远不下单」
    _hdr = ((push.get('items') or {}).get('picks') or {}).get('header') or []
    def _ci(names, default):
        for _n in names:
            if _n in _hdr:
                return _hdr.index(_n)
        return default
    I_NAME, I_CODE, I_SRC, I_BOARD, I_PERIOD = (
        _ci(['名称'], 0), _ci(['代码', '股票代码'], 1), _ci(['来源', '信号'], 2),
        _ci(['板块'], 3), _ci(['周期'], 4))
    I_PRICE = _ci(['低吸区', '买入区', '现价'], 11)
    # 允许的周期白名单（默认只做短线；AUTO_ORDERS_PERIODS=短线,中线 可放开）
    _periods = os.environ.get('AUTO_ORDERS_PERIODS', '短线').strip() or '短线'
    allowed_periods = {x.strip() for x in _periods.split(',') if x.strip()}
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
        _mx = max(I_NAME, I_CODE, I_SRC, I_BOARD, I_PERIOD)
        if len(row) <= _mx: continue
        name, code = row[I_NAME], row[I_CODE]
        src, board, period = row[I_SRC], row[I_BOARD], row[I_PERIOD]
        if period not in allowed_periods: continue
        if require_wbo and 'WBO' not in str(src): continue
        bare = str(code).replace('.SH','').replace('.SZ','')
        if bare in sent: continue
        full = bare + ('.SH' if bare.startswith(('6','5','9')) else '.SZ')
        # QMT策略读 qmt_code + price(必须>0)；价格取候选低吸档首位或实时快照
        px = 0.0
        try:
            if len(row) > I_PRICE and row[I_PRICE]:
                px = float(str(row[I_PRICE]).split('/')[0])
        except Exception:
            pass
        if px <= 0:
            try:
                from qmt.qmt_snapshot import last_of, is_fresh
                px = float(last_of(full) or 0) if is_fresh() else 0
            except Exception:
                pass
        if px <= 0:
            print('[auto_orders] %s 无有效价，跳过' % full)
            continue
        orders.append({
            'id': 'AUTO|%s|%s' % (today, bare),
            'qmt_code': full, 'code': full, 'name': name, 'side': 'buy',
            'qty': qty if qty else qty_for(px),
            'price': round(px, 2), 'order_type': 'limit', 'reason': 'WBO短线候选自动模拟下单',
            'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'source': 'auto_orders',
            'tag': 'WBO_AUTO',
        })
        sent.add(bare)
        if len(orders) >= max_orders: break
    if not orders:
        return 0
    if dry:
        print('[auto_orders] 预览 %d 笔（未写盘）' % len(orders))
        for o in orders:
            print('   %s %s %s %d @ %.2f' % (o['code'], o['name'], o['side'], o['qty'], o['price']))
        return orders if return_orders else len(orders)
    # 2026-11-26 P0修：必须用官方write_orders签发 live+token+心跳，
    # 否则QMT策略 meta.live 检查直接return，订单永远不执行。
    # live=True + 账号属性 sim_account=True = 模拟下单(sim=true)，不会真买。
    try:
        from qmt import qmt_inner_config as _QC 
        meta = {'source': 'auto_orders', 'sim': True}
        n = _QC.write_orders(orders, meta=meta, live=True)
        print('[auto_orders] write_orders ->', n)
    except Exception as e:
        print('[auto_orders] write_orders失败: %s' % str(e)[:100])
        return 0
    state['sent'] = sorted(sent)
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    json.dump(state, open(STATE, 'w', encoding='utf-8'), ensure_ascii=False)
    print('[auto_orders] 写入 %d 笔模拟订单 -> orders.json' % len(orders))
    for o in orders: print('  ', o['code'], o['name'], o['side'], o['qty'])
    return len(orders)


if __name__ == '__main__':
    n = generate()
    print('generated', n)
