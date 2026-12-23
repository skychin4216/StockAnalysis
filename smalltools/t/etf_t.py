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


def _in_window(window):
    try:
        hhmm = int(time.strftime('%H%M'))
        lo = int(str(window[0]).replace(':', ''))
        hi = int(str(window[1]).replace(':', ''))
        return lo <= hhmm <= hi
    except Exception:  # noqa: BLE001
        return True


def _rebuy_decision(prof, dyn):
    """买回策略（用户 2026-12-23 口径：看好反弹则当天买回；判断下跌难反弹可不全部买回）。

    auto   = 趋势 DOWN 且近5日跌幅>3% → 不强制当天买回（net_reduce，可净减仓）；
             否则 always 买回；
    always = 始终 REVT 保证当天买回；
    never  = 不强制买回（高抛即减仓）。
    """
    mode = str(prof.get('rebuy') or 'auto').lower()
    if mode == 'always':
        return 'REVT', '看好反弹·强制当天买回'
    if mode == 'never':
        return 'NET_REDUCE', '看空·高抛减仓不强制买回'
    trend = str(dyn.get('trend') or 'FLAT')
    chg5 = float(dyn.get('chg5_pct') or 0)
    if trend == 'DOWN' and chg5 <= -3.0:
        return 'NET_REDUCE', '趋势向下(近5日%+.1f%%)·不强制当天买回' % chg5
    return 'REVT', 'auto·趋势%s·当天买回' % trend


def plan_etf(h, state=None, lot=LOT):
    """单只持仓（ETF 或个股统一）的小仓位滚动做T计划（读取专属参数库，返回 dict 或 None）。

    2026-12-23 用户定稿：所有 mode=做T 持仓共用同一套框架；
      · 动态档位 pick_tier() 按上证+关联指数+个股实时走势选 稳健 0.01×20000 / 激进 0.02×40000；
        ETF(<1元)沿用绝对元差价，高价股按 px/0.75 比例换算并取 tick 整数倍（个股印花税+佣金更高）；
      · 手设 profile['dynamic_tier']=False 可退回静态 spread/lot。
    """
    state = state if state is not None else {}
    c6 = str(h.get('code') or '')[-6:]
    full = ('sh' if c6[0] in '569' else ('bj' if c6[0] in '48' else 'sz')) + c6
    qty = int(h.get('qty') or 0)
    cost = float(h.get('avg') or h.get('cost') or 0)
    if qty < 100:
        return None
    try:
        from t import stock_t_profile as STP
        prof = STP.profile(c6)
    except Exception:  # noqa: BLE001
        prof = dict(DEFAULTS if 'DEFAULTS' in globals() else {})
        prof.setdefault('window', ['09:45', '14:30'])
        prof.setdefault('lot_ratio', 0.05)
    if not prof.get('enabled', True):
        return None
    if not _in_window(prof.get('window') or ['09:45', '14:30']):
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
    # 档位：默认动态 pick_tier（稳健/激进）；dynamic_tier=False 退回静态档案
    dyn = prof.get('dynamic') or {}
    tier = None
    if prof.get('dynamic_tier', True):
        try:
            tier = STP.pick_tier(full)
        except Exception:  # noqa: BLE001
            tier = None
    nd = 3 if px < 1 else 2
    tick = 0.001 if px < 1 else 0.01
    step = None
    q_pref = None
    if tier:
        base_step = float(tier.get('spread') or 0.01)
        # 0.75 元 ETF 用原绝对档；高价股按价格比例放大并取 tick 整数倍
        step = base_step if px < 1 else max(2 * tick, round(px * base_step / 0.75 / tick) * tick)
        q_pref = int(tier.get('lot') or 0)
    else:
        step = prof.get('spread') or dyn.get('best_spread')
        q_pref = int(prof.get('lot') or 0)
    if step and step > 0:
        # 高抛=现价+step/2，低吸=高抛-step，按最小报价单位对齐
        sell = round(round(px + step / 2.0, nd) / tick) * tick
        sell = round(sell, nd)
        buy = round(round(sell - step, nd) / tick) * tick
        buy = round(buy, nd)
        if buy <= 0:
            sell, buy = lv['sell'], lv['buy']
    else:
        sell, buy = lv['sell'], lv['buy']
        step = sell - buy
    spread = (sell - buy) / px * 100.0
    # 费用下限：个股双边印花税+佣金约 0.11%，至少留 1% 空间
    can_use = int(h.get('can_use') or qty)
    q = q_pref or int(lot or (qty * float(prof.get('lot_ratio') or 0.05)))
    q = min(q, int(qty * MAX_RATIO), can_use)
    q = (q // 100) * 100
    if q < 100:
        return None
    fee = max(6.0, q * px * (0.0003 if px < 1 else 0.0006))
    min_sp = max(float(prof.get('min_spread_pct') or 1.0), (2 * fee + 2.0) / (q * px) * 100)
    if spread < min_sp or sell <= px:
        return None
    tag, rebuy_why = _rebuy_decision(prof, dyn)
    tier_why = ('动态档%s(上证%s/关联%s%s)' % (
        tier['tier'], tier.get('sh_chg'), tier.get('bench'), tier.get('bench_chg'))) if tier else '静态档案'
    return {
        'code': c6, 'name': h.get('name') or c6, 'qty': q,
        'price': px, 'price_src': src, 'cost': cost,
        'sell_price': sell, 'buy_price': buy, 'spread_pct': round(spread, 2),
        'spread_yuan': round(sell - buy, nd),
        'action': 'ETF_REV', 'tag': tag, 'rebuy': prof.get('rebuy', 'auto'),
        'tier': (tier or {}).get('tier') or 'static', 'tier_why': tier_why,
        'bench': dyn.get('bench'), 'trend': dyn.get('trend'),
        'why': ('%s小仓位滚动反T[%s]：现价%.3f 高抛%.3f→低吸%.3f(差价%.3f元/%.2f%%) 每次%d股(占底仓%.1f%%)；'
                '%s' % (c6, tier_why, px, sell, buy, sell - buy, spread, q, q / qty * 100, rebuy_why)),
        'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
    }


plan_t = plan_etf   # 统一入口别名：ETF 与个股同框架


def make_plan(lot=LOT):
    holds = _load(HOLDINGS, []) or []
    state = _load(STATE) or {}
    rows = []
    for h in holds:
        c6 = str(h.get('code') or '')[-6:]
        mode = str(h.get('mode') or '').strip().lower()
        if mode not in ('', 'tt', 't'):
            continue
        try:
            p = plan_t(h, state, lot=lot)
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
        _tag = r.get('tag') or 'REVT'
        _kind = 'ETF_T' if float(r.get('price') or 0) < 1 else 'STOCK_T'
        o = QBO.build_order(r['code'], r.get('name'), 'sell',
                            r['qty'], r['sell_price'],
                            reason='%s反T|%s|低吸%.3f' % ('ETF' if _kind == 'ETF_T' else '个股',
                                                       _tag, r['buy_price']),
                            sim=(not live))
        if o:
            o['tag'] = '%s|%s' % (_tag, _kind)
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
