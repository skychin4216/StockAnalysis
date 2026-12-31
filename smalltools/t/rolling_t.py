# -*- coding: utf-8 -*-
"""个股/ETF 统一小仓位滚动做T算法（2026-12-24 由 etf_t.py 更名定稿）。

用户口径：ETF 与个股共用同一套框架（plan_t / stock_t_profile / qmt_order_monitor），
  仅数值按当时股价、最小报价单位(tick 0.001/0.01)、双边费(个股含印花税)自适应；
  满仓时先反T（高抛 → 回落接回或近价买回），每次只用小仓位滚动，
  高抛/低吸价完全由算法给出，不硬编码。

安全设计：
  · 默认 report（--apply 才走桥接下单），卖出单带 REVT/NET_REDUCE 标记 →
    qmt_order_monitor 接管深回落回补 / step/2 近价买回 / 差价不足只记录不追高。
  · 小仓位 = min(动态档位 lot, 持仓×20%, 可卖)，向下取整到 100 股。
  · 差价下限 = 双边费 + 最低净利，低于则不动。

用法：
  python smalltools/t/rolling_t.py --dry                 # 看计划
  python smalltools/t/rolling_t.py --apply               # 走桥接下反T卖单（REVT）
  python smalltools/t/rolling_t.py --apply --live        # 实盘（TRADE_LIVE=1）
"""
import argparse, glob, json, os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, 'smalltools')
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

HOLDINGS = os.path.join(ROOT, 'data', 'holdings.json')
PLAN = os.path.join(ROOT, 'data', 't_plans', 'etf_t_plan.json')
PLAN_DIR = os.path.join(ROOT, 'data', 't_plans')   # T-1 做T区间计划（15:20 守护批跑）
STATE = os.path.join(ROOT, 'data', 'cache', 'etf_t_state.json')
LOT = 20000          # 每次固定小仓位（股/份）
MAX_RATIO = 0.20     # 单次不超过持仓 20%
MIN_SPREAD_PCT = 1.2 # 高抛-低吸最小差价%(覆盖费用+缓冲)


def _load(p, default=None):
    """安全读 JSON：文件缺失/损坏时返回 default，不让单次守护轮询中断。"""
    try:
        return json.load(open(p, encoding='utf-8'))
    except Exception:  # noqa: BLE001
        return default


def _dump(p, obj):
    """原子写 JSON：先写同目录 .tmp 再 os.replace，避免读方撞上半截文件。"""
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + '.tmp'
    json.dump(obj, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False)
    os.replace(tmp, p)


def _snaps(code):
    """按票分片读取近 400 根日线（kline_store.load_store_for），绝不静默回退全量库。"""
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


def _t_plan_of(code):
    """读最近一份 T-1 区间计划（与计划书/推送同一份），没有则返回 None 由调用方回退。

    2026-12-24 用户口径：预测区间档位与实盘挂单价统一成一条链路。
    """
    c6 = str(code)[-6:]
    try:
        # 只读最新一份计划文件：若该票在最新计划中缺失，应回退本机 T-1 预测，
        # 绝不能拿 3 天前的旧区间（如 588170 的 0.778~0.815）当今日基准。
        files = sorted(glob.glob(os.path.join(PLAN_DIR, '20??-??-??.json')), reverse=True)[:1]
    except Exception:  # noqa: BLE001
        return None
    for p in files:
        try:
            doc = json.load(open(p, encoding='utf-8')) or {}
        except Exception:  # noqa: BLE001
            continue
        pl = doc.get('plans') or {}
        e = pl.get(str(code)) or pl.get(c6)
        if not e:
            for k, v in pl.items():
                if str(k)[-6:] == c6:
                    e = v
                    break
        if isinstance(e, dict) and not e.get('error') and float(e.get('amp_pct') or 0) > 0:
            return e
    return None


def _sold_today(c6):
    """当日该票已成交卖出股数（fills.json，轻量读，用于「当日最多卖出」硬上限）。"""
    try:
        p = os.path.join(ROOT, 'data', 'qmt_bridge', 'fills.json')
        doc = json.load(open(p, encoding='utf-8')) or {}
        rows = doc.get('fills') if isinstance(doc, dict) else doc
        today = time.strftime('%Y-%m-%d')
        out = 0
        for r in rows or []:
            if not isinstance(r, dict):
                continue
            if today not in str(r.get('ts') or ''):
                continue
            if str(r.get('code') or r.get('id') or '')[-6:] != str(c6)[-6:]:
                continue
            if str(r.get('side') or '').lower() == 'sell' or 'SELL' in str(r.get('status') or ''):
                out += int(r.get('qty') or 0)
        return out
    except Exception:  # noqa: BLE001
        return 0


def _levels(code, px, snaps):
    """ETF/个股滚动做T档位（2026-12-24 改为与 T-1 区间计划/盘中修正同源）。

    优先读 T-1 计划（`data/t_plans/YYYY-MM-DD.json`），经 `t_range.live_tiers`
    按实时价 + 当日缺口 + 大盘三态重算三档低吸/高抛；实盘挂单价再从这些档位取。
    无计划文件时回退本机 `predict_range(snaps)`；再不行才用旧的 half_pct 对称档。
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
    _plan = _t_plan_of(code)
    _src = 'T-1计划'
    if not _plan:
        _plan = TR.predict_range(snaps)
        _src = '本机预测'
    _label = '中线'
    try:
        from market import market_env as ME
        _label = ME.state3(TR.bench_snaps() or []).get('label') or '中线'
    except Exception:  # noqa: BLE001
        pass
    lt = TR.live_tiers(_plan, px, label=_label) if _plan else None
    return {'sell': sell, 'buy': buy, 'amp_pct': round(amp, 2),
            'half_pct': round(half_pct, 2),
            'pred_low': (_plan or {}).get('pred_low'), 'pred_high': (_plan or {}).get('pred_high'),
            'buy_tiers': (lt or {}).get('buy_tiers') or [],
            'sell_tiers': (lt or {}).get('sell_tiers') or [],
            'low': (lt or {}).get('low'), 'high': (lt or {}).get('high'),
            'tier_src': _src if lt else '本机对称档'}


def _daily_allowed(code6, state):
    """单日轮次上限闸：同一只票一天最多 3 轮反T，防过度交易。

    state 落盘在 data/cache/etf_t_state.json，按 `days[今天][code6]` 累计已开轮次；
    返回 (是否允许开新轮, 当日计数 dict)。
    """
    today = time.strftime('%Y-%m-%d')
    d = state.setdefault('days', {}).setdefault(today, {})
    return int(d.get(code6) or 0) < 3, d


def _in_window(window):
    """按单票档案 window=['09:45','14:30'] 判断当前 HHMM 是否落在允许做T时段。

    解析失败时保守放行（True），由其它闸（截止/轮次/价差）继续约束。
    """
    try:
        hhmm = int(time.strftime('%H%M'))
        lo = int(str(window[0]).replace(':', ''))
        hi = int(str(window[1]).replace(':', ''))
        return lo <= hhmm <= hi
    except Exception:  # noqa: BLE001
        return True


def _rebuy_decision(prof, dyn, pre=None):
    """买回策略（用户 2026-12-23 口径 + 2026-12-26 强次日买回）：
    auto   = 趋势 DOWN 且近5日跌幅>3% → 不强制当天买回（net_reduce，可净减仓）；
             否则 always 买回；
    always = 始终 REVT 保证当天买回；
    never  = 不强制买回（高抛即减仓）。
    2026-12-26 预检：T-1 板块涨>+0.3（强次日）→ 强制 REVT 当天买回，覆盖 auto 的 net_reduce。
    """
    if str(prof.get('lotMode') or '').lower() in ('full', 'full_roll'):
        return 'REVT', '满仓滚动·有卖必买回(总股数不变，只赚当天高低差；尾盘放弃需显式开启full_roll_abandon_pct)'
    if pre and pre.get('strong_next'):
        return 'REVT', '强次日(板块涨)·强制当天买回防卖飞'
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


def plan_t(h, state=None, lot=LOT, diag=None):
    """单只持仓（ETF 或个股统一）的小仓位滚动做T计划（读取专属参数库，返回 dict 或 None）。

    2026-12-23 用户定稿：所有 mode=做T 持仓共用同一套框架；
      · 动态档位 pick_tier() 按上证+关联指数+个股实时走势选 稳健 0.01×20000 / 激进 0.02×40000；
        ETF(<1元)沿用绝对元差价，高价股按 px/0.75 比例换算并取 tick 整数倍（个股印花税+佣金更高）；
      · 手设 profile['dynamic_tier']=False 可退回静态 spread/lot。
    2026-12-26：先走 `t_preflight.analyze()` 做T前预检（T-1板块/上证 + MA5/10 + 当日缺口）：
      · 只允许 高开(>=+0.3%) 且 (T-1板块/上证异动 或 MA5走弱) 时做反T；
      · 低开→反T 禁止（改做正T，由独立正T流程处理）；平开/缺失→观望；
      · 强次日(板块T-1涨>+0.3%)→ 计划带 strong_next/stop_up_pct=0.5，要求当天买回不延后；
      · 低价 ETF step 夹在 0.01~0.02。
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
    try:
        from t import t_preflight as TPF
        pre = TPF.analyze(full, snaps=snaps, price=px)
    except Exception:  # noqa: BLE001
        pre = None
    if pre is not None and not pre.get('allow_reverse_t'):
        if diag is not None:
            diag.append({'code': c6, 'mode': pre.get('mode'),
                         'gap': pre.get('gap'), 't1': pre.get('t1'),
                         'reasons': pre.get('reasons')})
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
    # 2026-12-26 预检：动态档低价 ETF 的 step 统一限定 0.01~0.02（0.005 提频不提胜率）；
    # 2026-12-29：用户确认的 QMT 1m | A 单档固定静态档案（dynamic_tier=False）不再夹到 0.01，
    # 否则 588170 entry0.3%/tgt0.6% 映射出的 0.006 step 会被强制放大。
    if prof.get('dynamic_tier', True):
        try:
            from t import t_preflight as TPF
            step = TPF.clamp_step(full, px, step)
        except Exception:  # noqa: BLE001
            pass
    if step and step > 0:
        # 高抛=现价+step/2，低吸=高抛-step，按最小报价单位对齐
        sell = round(round(px + step / 2.0, nd) / tick) * tick
        sell = round(sell, nd)
        buy = round(round(sell - step, nd) / tick) * tick
        buy = round(buy, nd)
        # 2026-12-24：挂单价对齐到 T-1 区间 + 盘中修正后的卖档（与计划书同一份 live_tiers）。
        # 高抛 = 不低于「现价+step/2」的最小卖档；低吸仍 = 高抛-step，保留已回测最优的
        # step/2 近价买回差价（§233/§234），不把差价拉成全幅区间。
        _st = lv.get('sell_tiers') or []
        _above = [x for x in _st if x >= sell]
        if _above:
            sell = min(_above)
            buy = round(round(sell - step, nd) / tick) * tick
            buy = round(buy, nd)
        if buy <= 0:
            sell, buy = lv['sell'], lv['buy']
    else:
        sell, buy = lv['sell'], lv['buy']
        step = sell - buy
    # 2026-12-28 §275：用户手设价不再覆盖模型建议价、不再压掉信号；
    # 模型价照常出信号（sell/buy），用户条件只作为 user_gate 元数据附上，
    # 真正写 QMT orders.json 之前由 t_order_gate.filter_orders 决定是否拦截。
    _floor = prof.get('min_sell_price')
    _mxb = prof.get('max_buy_price')
    _bt = prof.get('buyback_target_price')
    _floor_v = float(_floor) if _floor else 0.0
    _mxb_v = float(_mxb) if _mxb else 0.0
    _user_gate = {
        'min_sell_price': _floor_v or None, 'max_buy_price': _mxb_v or None,
        'buyback_target_price': float(_bt) if _bt else None,
        'sell_blocked': bool(_floor_v > 0 and sell < _floor_v),
        'buy_blocked': bool(_mxb_v > 0 and buy > _mxb_v),
        'note': '信号照发；下单前按用户价格条件拦截' if (_floor_v or _mxb_v) else '未设用户价格闸',
    }
    spread = (sell - buy) / px * 100.0
    # 费用下限：个股双边印花税+佣金约 0.11%，至少留 1% 空间
    can_use_raw = h.get('can_use')
    can_use = qty if can_use_raw is None else int(can_use_raw)
    dyn_lot = None
    full_roll = str(prof.get('lotMode') or 'static').lower() in ('full', 'full_roll')
    if full_roll:
        # 已有 FULL_ROLL_DEFER 待补回标记 → 暂停新开卖单，避免叠加空头敞口
        if any(x.get('status') == 'pending' and str(x.get('code') or '')[-6:] == c6
               for x in (state.get('full_roll_defers') or [])):
            if diag is not None:
                diag.append({'code': c6, 'mode': 'FULL_ROLL_DEFER_WAIT',
                             'reasons': ['满仓滚动已有FULL_ROLL_DEFER待补回标记→暂停新开卖单']})
            return None
        # 满仓滚动：单次高抛/低吸 = 全部可卖持仓，有卖必买回，总股数不变；
        # 不调用 dynamic_position_lot（不受三类买点 5% 封顶与当日盈亏缩仓影响）。
        q = can_use
    elif str(prof.get('lotMode') or 'static').lower() == 'dynamic':
        try:
            from t import dynamic_position_lot as DPL
            dyn_lot = DPL.decide(c6, qty, snaps)
            q = dyn_lot['qty']
        except Exception:  # noqa: BLE001
            dyn_lot = None
            q = q_pref or int(lot or (qty * float(prof.get('lot_ratio') or 0.05)))
    else:
        q = q_pref or int(lot or (qty * float(prof.get('lot_ratio') or 0.05)))
    q = min(q, can_use) if full_roll else min(q, int(qty * MAX_RATIO), can_use)
    # 用户手设「按卖价分档」卖出量（低档卖量~高档卖量，非强制最低卖量）：
    # 例 min_sell_price=0.735 / sell_price_hi=0.750 / sell_qty_range=[20000,40000]：
    # 卖价 0.735 → 20000 股，0.750 → 40000 股，区间内线性插值；防 full_roll 一次卖光底仓。
    _qr = prof.get('sell_qty_range')
    if _qr and len(_qr) == 2:
        _qlo, _qhi = int(_qr[0] or 0), int(_qr[1] or 0)
        if _qhi > 0:
            _plo = float(prof.get('min_sell_price') or 0)
            _phi = float(prof.get('sell_price_hi') or 0)
            if _plo > 0 and _phi > _plo:
                _f = max(0.0, min(1.0, (sell - _plo) / (_phi - _plo)))
                q = _qlo + (_qhi - _qlo) * _f
            else:
                q = _qhi
            q = min(q, can_use)
    _dmax = int(prof.get('daily_max_sell_qty') or 0)
    if _dmax > 0:
        q = min(q, max(0, _dmax - _sold_today(c6)))
    q = (q // 100) * 100
    if q < 100:
        return None
    fee = max(6.0, q * px * (0.0003 if px < 1 else 0.0006))
    min_sp = max(float(prof.get('min_spread_pct') or 1.0), (2 * fee + 2.0) / (q * px) * 100)
    if spread < min_sp or sell <= px:
        return None
    tag, rebuy_why = _rebuy_decision(prof, dyn, pre)
    tier_why = ('动态档%s(上证%s/关联%s%s)' % (
        tier['tier'], tier.get('sh_chg'), tier.get('bench'), tier.get('bench_chg'))) if tier else '静态档案'
    vp_tag = None
    try:
        from t import vp_quadrant_gate as VQ
        vp_tag = VQ.quadrant(c6)
    except Exception:  # noqa: BLE001
        pass
    vp_text = ('量价%s·%s(量比%.2f)' % (vp_tag['bucket'], vp_tag['label'], vp_tag['vr'])) if vp_tag else ''
    pre_text = ''
    try:
        from t import t_preflight as TPF
        pre_text = TPF.text_of(pre) if pre else ''
    except Exception:  # noqa: BLE001
        pass
    return {
        'code': c6, 'name': h.get('name') or c6, 'qty': q,
        'price': px, 'price_src': src, 'cost': cost,
        'sell_price': sell, 'buy_price': buy, 'spread_pct': round(spread, 2),
        'spread_yuan': round(sell - buy, nd),
        'action': 'ETF_REV', 'tag': tag, 'rebuy': prof.get('rebuy', 'auto'),
        'tier': (tier or {}).get('tier') or 'static', 'tier_why': tier_why,
        'bench': dyn.get('bench'), 'trend': dyn.get('trend'),
        'tier_src': lv.get('tier_src'), 'sell_tiers': lv.get('sell_tiers'),
        'buy_tiers': lv.get('buy_tiers'), 'low': lv.get('low'), 'high': lv.get('high'),
        'lotMode': 'full_roll' if full_roll else ('dynamic' if dyn_lot else 'static'),
        'full_roll': full_roll,
        'dynamic_lot': dyn_lot,
        'vp_quadrant': vp_tag,
        'preflight': pre,
        'strong_next': bool((pre or {}).get('strong_next')),
        'stop_up_pct': max(float((pre or {}).get('stop_up_pct') or 0.0), 0.5 if full_roll else 0.0),
        'no_defer': bool((pre or {}).get('strong_next') or full_roll),
        'abandon_enabled': False,   # FULL_ROLL_DEFER 尾盘放弃由 qmt_order_monitor.full_roll_abandon_pct 控制(默认关)
        'user_gate': _user_gate,
        'why': ('%s%s[%s]：现价%.3f 高抛%.3f→低吸%.3f(差价%.3f元/%.2f%%) 每次%d股(占底仓%.1f%%)；'
                '%s；%s；%s；%s%s' % (c6,
                                   '满仓滚动反T(有卖必买回)' if full_roll else '小仓位滚动反T',
                                   tier_why, px, sell, buy, sell - buy, spread, q,
                                   q / qty * 100, rebuy_why,
                                   (dyn_lot or {}).get('why') or '', vp_text, pre_text,
                                   ('；⚠ 下单前闸：%s' % (
                                       '卖价<最低卖价%.3f' % _floor_v if _user_gate['sell_blocked']
                                       else ('买价>最高买价%.3f' % _mxb_v if _user_gate['buy_blocked']
                                             else '条件满足可成交'))) if (_floor_v or _mxb_v) else '')),
        'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
    }


def plan_forward_t(h, state=None, diag=None):
    """低开正T信号（先买后卖）：2026-12-27 用户口径。

    条件：档案设 fwd_buy_below（如 0.700），当前价低于该价，且近 2min 斜率不再下行
    （用实时分钟桥 3 根 1m 收盘判斜率，与 t_common.SLOPE_WINDOW_MIN=2.0 同口径）；
    买 fwd_qty 股（如 20000，缺省取 sell_qty_range 低档卖量），卖目标 fwd_sell_price（如 0.712）。
    真实买卖闭环由 t.etf_forward_t.run_once() 驱动（WAIT_BUY→WAIT_SELL→DONE）。
    """
    c6 = str(h.get('code') or '')[-6:]
    full = ('sh' if c6[0] in '569' else ('bj' if c6[0] in '48' else 'sz')) + c6
    try:
        from t import stock_t_profile as STP
        prof = STP.profile(c6)
    except Exception:  # noqa: BLE001
        return None
    trig = float(prof.get('fwd_buy_below') or 0)
    tgt = float(prof.get('fwd_sell_price') or 0)
    if trig <= 0 or tgt <= 0:
        return None
    px, src = _price(full)
    if px <= 0 or px >= trig:
        return None
    # 2min 斜率确认（3 根 1m 收盘；取不到分钟线时保守不做）
    try:
        import io as _io
        import json as _json
        _mp = os.path.join(ROOT, 'data', 'qmt_bridge', 'minute_export.json')
        _bm = _json.load(_io.open(_mp, encoding='utf-8')).get('bars') or {}
        _bars = _bm.get(full + '.SH') or _bm.get(c6 + '.SH')
    except Exception:  # noqa: BLE001
        _bars = None
    if not _bars or len(_bars) < 3:
        return None
    cl = [float(b.get('c') or 0) for b in _bars[-3:]]
    if min(cl) <= 0:
        return None
    slope_pct = (cl[-1] / cl[0] - 1.0) * 100.0
    if slope_pct < -0.30:
        return None   # 2min 仍持续下行 → 不接飞刀
    # 2026-12-31 方向分流：快速上冲且站上 VWAP 时反T高抛，禁止用目标卖价反推低吸单
    try:
        from t import t_timing_split as TS
        _jd = TS.judge(c6, bars=_bars, price=px)
        if _jd.get("action") == "ETF_REV":
            return None
        if _jd.get("action") == "HOLD":
            return None
    except Exception:  # noqa: BLE001
        pass
    if tgt <= px:
        return None
    _qr = prof.get('sell_qty_range') or [20000, 40000]
    qty = int(prof.get('fwd_qty') or _qr[0] or 20000)
    qty = min(qty, int(h.get('can_use') or h.get('qty') or 0))
    qty = (qty // 100) * 100
    if qty < 100:
        return None
    try:
        from t import t_common as _TC
        from t import t_volume_profile as _VP
        _off = int(_TC.FWD_BUY_OFFSET_TICKS)
        _vr = _VP.intraday_vr(c6, n=int(_TC.FWD_VR_WINDOW))
        _off, _vol_note = _VP.adjust_offset(_off, _vr)
        _snap = _VP.live_snapshot(c6, int(_TC.T_VOL_BUCKET_MIN))
        _amt = _snap.get("amount_yi") or 0.0
        _bk = _snap.get("bucket") or ""
        _bk_amp = _snap.get("hist_vol_mult")
    except Exception:  # noqa: BLE001
        _off, _vr, _vol_note, _amt, _bk, _bk_amp = 3, 1.0, "", 0.0, "", 0.0
    _limit = round(min(trig, px) - _off * 0.001, 3)
    _mxb = float(prof.get('max_buy_price') or 0)
    _msp = float(prof.get('min_sell_price') or 0)
    _ug = {'min_sell_price': _msp or None, 'max_buy_price': _mxb or None,
           'buy_blocked': bool(_mxb > 0 and _limit > _mxb),
           'sell_blocked': bool(_msp > 0 and tgt < _msp),
           'note': '信号照发；下单前按用户价格条件拦截' if (_msp or _mxb) else '未设用户价格闸'}
    return {'code': c6, 'action': 'ETF_FWD', 'price': px, 'sell_price': tgt,
            'buy_limit': _limit, 'qty': qty, 'buy_below': trig, 'slope_2min_pct': round(slope_pct, 3),
            'vr_1m': _vr, 'offset_ticks': _off, 'amount_yi': _amt, 'vol_note': _vol_note,
            'bucket': _bk, 'bucket_amp': _bk_amp, 'user_gate': _ug,
            'price_src': src, 'why': ('低开%.3f<%.3f 且2min斜率%+.2f%%不再下行→低吸挂买%d@%.3f/卖%.3f'
                                     '（%s，%s桶%.2fx，额%.2f亿）%s'
                                     % (px, trig, slope_pct, qty, _limit, tgt, _vol_note,
                                        _bk or "-", _bk_amp or 0, _amt,
                                        ('；⚠ 下单前闸：%s' % (
                                            '买价>最高买价%.3f' % _mxb if _ug['buy_blocked']
                                            else ('卖价<最低卖价%.3f' % _msp if _ug['sell_blocked']
                                                  else '条件满足可成交'))) if (_msp or _mxb) else ''))}


plan_etf = plan_t   # 兼容旧调用名


def make_plan(lot=LOT):
    """遍历 data/holdings.json 中为 tt/t（或未设操作模式）的持仓生成当日反T计划。

    逐只调用 plan_t()；异常单独吞掉不影响其它票；诊断原因写入 preflight_skips；
    最终落盘 data/t_plans/etf_t_plan.json（submit() 与计划书共用）。
    """
    holds = _load(HOLDINGS, []) or []
    state = _load(STATE) or {}
    rows = []
    skips = []
    for h in holds:
        c6 = str(h.get('code') or '')[-6:]
        mode = str(h.get('mode') or '').strip().lower()
        if mode not in ('', 'tt', 't'):
            continue
        try:
            p = plan_t(h, state, lot=lot, diag=skips)
            if p:
                rows.append(p)
        except Exception:  # noqa: BLE001
            continue
    doc = {'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'lot': lot, 'rows': rows,
           'preflight_skips': skips}
    _dump(PLAN, doc)
    return doc


def submit(rows, live=False):
    """走文件桥接下反T卖单（带 REVT 标记 → qmt_order_monitor 自动回补）。"""
    from live import qmt_bridge_order as QBO
    orders = []
    for r in rows:
        _tag = r.get('tag') or 'REVT'
        if r.get('full_roll'):
            _tag = '%s|FULL_ROLL' % _tag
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
