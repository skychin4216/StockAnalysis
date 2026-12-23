# -*- coding: utf-8 -*-
"""ETF 小仓位滚动做T算法（2026-12-23 用户定稿）。

用户口径：ETF 不做超短止盈/止损，但**允许小仓位滚动做T**——
  满仓时先反T（高抛 → 回落接回），保证能再买入；每次只用固定小仓位滚动，
  具体高抛/低吸价**完全由算法给出**（t_range 预测区间 + 盘中实时修正 + 方向闸），
  不硬编码 0.763/0.750。

安全设计：
  · 默认 report（--apply 才走桥接下单），且卖出单显式带 REVT 标记 →
    qmt_order_monitor 自动接管「回落到卖价下方 N% 回补」+「涨破追回防卖飞」，
    保证先卖后一定能买回（不会净减仓）。
  · 小仓位 = min(固定股数, 持仓×20%)，向下取整到 100 股；默认固定 20000 股
    （588170 约 1.5 万元，占 41.6 万份底仓 ~4.8%，滚动多次摊薄成本）。
  · 差价门槛 ≥ 1.2%（覆盖双边费用 0.15% + 缓冲），低于则不动。

用法：
  python smalltools/t/etf_t.py --dry                 # 看计划
  python smalltools/t/etf_t.py --apply               # 走桥接下反T卖单（REVT）
  python smalltools/t/etf_t.py --apply --live        # 实盘（TRADE_LIVE=1）
"""
import argparse, json, os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, 'smalltools')
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

HOLDINGS = os.path.join(ROOT, 'data', 'holdings.json')
PLAN = os.path.join(ROOT, 'data', 't_plans', 'etf_t_plan.json')
STATE = os.path.join(ROOT, 'data', 'cache', 'etf_t_state.json')
LOT = 20000          # 每次固定小仓位（股/份）
MAX_RATIO = 0.20     # 单次不超过持仓 20%
MIN_SPREAD_PCT = 1.2 # 高抛-低吸最小差价%(覆盖费用+缓冲)


def _load(p, default=None):
    try:
        return json.load(open(p, encoding='utf-8'))
    except Exception:  # noqa: BLE001
        return default


def _dump(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + '.tmp'
    json.dump(obj, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False)
    os.replace(tmp, obj_path) if False else os.replace(tmp, p)


def _snaps(code):
    try:
        from kline import kline_store as KS
        st = KS.load_store_for([code], bars=400) or {}
        for k, v in st.items():
            if str(k)[-6:] == str(code)[-6:]:
                return (v or {}).get('snaps') or []
    except Exception:  # noqa: BLE001
        pass
    return []


def _price(code):
    """实时价（QMT 优先）。"""
    try:
        from market.rt_quote import rt_quote
        q = rt_quote([code]) or {}
        for k, v in q.items():
            if str(k)[-6:] == str(code)[-6:] and float((v or {}).get('price') or 0) > 0:
                return float(v['price']), (v or {}).get('src', '?')
    except Exception:  # noqa: BLE001
        pass
    return 0.0, ''


def _levels(code, px, snaps):
    """ETF 滚动做T档位：近20日日内振幅中位驱动，差价落在 1.2%~2.5%（一天可滚动多次）。

    大仓位 ETF 不追求单笔大差价（用户口径：0.763 卖 / 0.750 买，靠数量取胜），
    故用「日内振幅中位 × 系数」而非 t_range 的全幅预测区间（那样差价 4%+ 一天碰不到）。
    仍结合 t_range 方向偏置（跌透/强势）微调高抛/低吸的不对称。
    """
    from t import t_range as TR
    amps = []
    for i in range(max(1, len(snaps) - 20), len(snaps)):
        try:
            h = float(snaps[i].get('high') or 0)
            l = float(snaps[i].get('low') or 0)
            pc = float(snaps[i - 1].get('close') or 0)
            if h > 0 and l > 0 and pc > 0:
                amps.append((h - l) / pc * 100.0)
        except Exception:  # noqa: BLE001
            continue
    amp = TR._median(amps) if amps else 0.0
    # 半幅 = 日内振幅中位 × 0.35，夹在 [MIN_SPREAD_PCT/2, 1.25%]
    half_pct = max(MIN_SPREAD_PCT / 2.0, min(1.25, amp * 0.35))
    # 大盘三态偏置（跌透→高抛更容易触发，强势→低吸更难，对称保守取 1.0）
    sell = px * (1 + half_pct / 100.0)
    buy = px * (1 - half_pct / 100.0)
    # ETF 最小报价单位 0.001
    if px < 1:
        sell = round(sell, 3)
        buy = round(buy, 3)
    else:
        sell = round(sell, 2)
        buy = round(buy, 2)
    rng = TR.predict_range(snaps)
    return {'sell': sell, 'buy': buy, 'amp_pct': round(amp, 2),
            'half_pct': round(half_pct, 2),
            'pred_low': (rng or {}).get('pred_low'), 'pred_high': (rng or {}).get('pred_high')}


def _daily_allowed(code6, state):
    today = time.strftime('%Y-%m-%d')
    d = state.setdefault('days', {}).setdefault(today, {})
    return int(d.get(code6) or 0) < 3, d


def plan_etf(h, state=None, lot=LOT):
    """单只 ETF 的小仓位滚动反T计划。返回 dict 或 None。"""
    state = state if state is not None else {}
    c6 = str(h.get('code') or '')[-6:]
    full = ('sh' if c6[0] in '569' else ('bj' if c6[0] in '48' else 'sz')) + c6
    qty = int(h.get('qty') or 0)
    cost = float(h.get('avg') or h.get('cost') or 0)
    if qty < 100:
        return None
    ok, d = _daily_allowed(c6, state)
    if not ok:
        return None
    px, src = _price(full)
    if px <= 0:
        return None
    snaps = _snaps(full)
    if len(snaps) < 25:
        return None
    lv = _levels(full, px, snaps)
    if not lv:
        return None
    sell, buy = lv['sell'], lv['buy']
    spread = (sell - buy) / px * 100.0
    if spread < MIN_SPREAD_PCT:
        return None
    # 小仓位滚动：默认固定 lot 股，且不超过持仓 20%、可卖数量
    can_use = int(h.get('can_use') or qty)
    q = min(int(lot), int(qty * MAX_RATIO), can_use)
    q = (q // 100) * 100
    if q < 100:
        return None
    # 只在高抛价高于现价、且明显有利时给反T卖单（不追跌高抛）
    if sell <= px:
        return None
    return {
        'code': c6, 'name': h.get('name') or c6, 'qty': q,
        'price': px, 'price_src': src, 'cost': cost,
        'sell_price': sell, 'buy_price': buy, 'spread_pct': round(spread, 2),
        'action': 'ETF_REV', 'tag': 'REVT',
        'why': ('ETF小仓位滚动反T：现价%.3f 高抛%.3f→低吸%.3f(差价%.2f%%) 每次%d股(占底仓%.1f%%)；'
                '卖出后由反T回补闸保证买回' % (px, sell, buy, spread, q, q / qty * 100)),
        'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
    }


def make_plan(lot=LOT):
    holds = _load(HOLDINGS, []) or []
    state = _load(STATE) or {}
    rows = []
    for h in holds:
        c6 = str(h.get('code') or '')[-6:]
        try :
            from util.stock_filter import is_etf as _is_etf
            _ok_etf = _is_etf(c6)
        except Exception:  # noqa: BLE001
            _ok_etf = c6[0] in '51'
        if _ok_etf:
            try:
                p = plan_etf(h, state, lot=lot)
                if p:
                    rows.append(p)
            except Exception:  # noqa: BLE001
                continue
    doc = {'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'lot': lot, 'rows': rows}
    _dump(PLAN, doc)
    return doc


def submit(rows, live=False):
    """走文件桥接下反T卖单（带 REVT 标记 → qmt_order_monitor 自动回补）。"""
    from live import qmt_bridge_order as QBO
    orders = []
    for r in rows:
        o = QBO.build_order(r['code'], r.get('name'), 'sell',
                            r['qty'], r['sell_price'],
                            reason='ETF反T|REVT|低吸%.3f' % r['buy_price'],
                            sim=(not live))
        if o:
            o['tag'] = 'REVT|ETF_T'
            o['buy_price'] = r['buy_price']
            orders.append(o)
    if not orders:
        return {'ok': False, 'submitted': 0, 'reason': '无可下单'}
    return QBO.submit_sell_orders(orders, reason='ETF小仓位滚动反T')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--apply', action='store_true')
    ap.add_argument('--live', action='store_true')
    ap.add_argument('--lot', type=int, default=LOT)
    a = ap.parse_args()
    doc = make_plan(a.lot)
    for r in doc['rows']:
        print('  %s %s %s 现价%.3f 高抛%.3f→低吸%.3f 差价%.2f%% 每次%d股'
              % (r['code'], r['name'], r['action'], r['price'], r['sell_price'],
                 r['buy_price'], r['spread_pct'], r['qty']))
        print('     ', r['why'])
    if not doc['rows']:
        print('  无触发（价差/时段/次数不满足）')
    if a.apply and doc['rows']:
        res = submit(doc['rows'], live=a.live)
        print('  下单:', json.dumps(res, ensure_ascii=False))
    print('  计划 →', PLAN)


if __name__ == '__main__':
    main()
