# -*- coding: utf-8 -*-
"""个股专属做T参数库（2026-12-23 用户诉求：每只股操作不一样，单独算法+动态参数）。

把每只持仓票的「时间区间 / 涨跌规律 / 涨跌幅度 / 关联大盘 / 最小差价 / 仓位 / 买回策略」
整合成一份档案，落 `data/t_stock_profiles.json`：
  · 静态覆盖（用户/UI 可改）：spread(最小差价)、lot(每次股数)、rebuy(买回策略)、
    window(允许做T时段)、bench(关联指数)、dir_bias(方向偏置)、enabled；
  · 动态自适应（近期走势自动算，随行情更新）：amp_med(近20日振幅中位)、
    trend(近20日涨跌/MA20斜率)、vol_ratio(量比)、best_spread(近60日最优差价回测)、
    bench_corr(与候选指数相关性 → 自动选关联最重的大盘)、updated_at。

操作某只票时 `profile(code)` 返回合并后的参数 → 供 etf_t / t_decision / UI 使用，
提高逐票正确率。全部为本地计算，无未来函数（动态量只用 T-1 及之前收盘）。
"""
import argparse, json, math, os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, 'smalltools')
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
DB = os.path.join(ROOT, 'data', 't_stock_profiles.json')
BENCHES = ('sh000001', 'sz399006', 'sh000688', 'sz399001')

DEFAULTS = {
    'enabled': True,
    'spread': None,          # 最小差价(元)，None=由动态 best_spread / 振幅决定
    'lot': None,             # 每次股数，None=按持仓比例
    'lot_ratio': 0.05,       # 默认每次占持仓 5%
    'rebuy': 'auto',         # auto=按趋势决定 / always=必买回 / never=不强制买回（看空可净减）
    'window': ['09:45', '14:30'],   # 允许做T时段
    'bench': None,           # 关联大盘，None=自动按相关性选
    'dir_bias': 'auto',      # auto / rts(先卖) / tbuy(先买)
    'min_spread_pct': 1.0,   # 差价下限%（防止费用吃掉）
    'lotMode': 'static',     # static=固定 lot / dynamic=分仓滚动(上限20%持仓) / full_roll=满仓滚动(有卖必买回)
    # 2026-12-27 用户自定义价位/股数覆盖（UI 可编辑，优先于模型档位）
    'min_sell_price': None,  # 用户最低卖出价：仅作 QMT 下单前硬闸（信号照发，低于此价不成交）
    'max_buy_price': None,   # 用户最高买入价：仅作 QMT 下单前硬闸（信号照发，高于此价不成交）
    'sell_price_hi': None,   # 高档卖价：卖价达到本价时按 sell_qty_range 高档股数卖出（如 0.750）
    'sell_qty_range': None,  # [低档卖量, 高档卖量]，按卖价在 min_sell_price~sell_price_hi 间插值，非强制最低卖出量
    'daily_max_sell_qty': None,  # 当日累计最多卖出股数（含反T+正T）
    'buyback_target_price': None,  # 绝对买回目标价（优先于 rebuy_step 算出的买回价）
    'rebuy_step': None,      # 卖后近价买回差价(元)，None=沿用 step
    'fwd_buy_below': None,   # 低开正T触发价：现价低于本价且 2min 斜率不下行→先买后卖
    'fwd_qty': None,         # 正T买入股数（如 20000）
    'fwd_sell_price': None,  # 正T预期卖出价（区间如 0.710~0.715 取 0.712）
}


ETF_PREFIXES = ('51', '52', '56', '58', '15', '16')
_DIVIDEND_POOL = None


def is_etf_code(code):
    """ETF/LOF 代码口径（588/589/51x/15x/56x/16x）。"""
    c6 = str(code)[-6:]
    return c6.startswith(ETF_PREFIXES)


def is_dividend_code(code):
    """高息周期股池（dividend_watch.POOL_GROUPS），用于满仓滚动默认对象。"""
    global _DIVIDEND_POOL
    c6 = str(code)[-6:]
    if _DIVIDEND_POOL is None:
        pool = set()
        try:
            from dividend import dividend_watch as DW
            for grp in (DW.POOL_GROUPS or {}).values():
                for c in str(grp or "").split():
                    pool.add(str(c)[-6:])
        except Exception:  # noqa: BLE001
            pass
        _DIVIDEND_POOL = pool
    return c6 in _DIVIDEND_POOL


def default_roll_mode(code):
    """2026-12-26 用户口径：满仓滚动专用于 ETF 与高息股票；其余默认分仓/静态。"""
    return 'full_roll' if (is_etf_code(code) or is_dividend_code(code)) else 'static'


def roll_mode(code):
    """返回有效滚动模式 full_roll / dynamic / static（档案显式优先，否则按品种默认）。"""
    try:
        rec = dict((_load().get(str(code)[-6:]) or {}))
    except Exception:  # noqa: BLE001
        rec = {}
    m = str(rec.get('lotMode') or '').strip().lower()
    if m in ('full', 'full_roll', '满仓滚动'):
        return 'full_roll'
    if m in ('dynamic', '分仓滚动'):
        return 'dynamic'
    if m in ('static', '固定股数'):
        return 'static'
    return default_roll_mode(code)


_CACHE = {"mtime": None, "doc": None}


def _load():
    """进程内 mtime 缓存：单 JSON 全池约 0.5MB，无需 DB；同一进程只读盘一次。"""
    try:
        mt = os.path.getmtime(DB)
    except OSError:
        return {}
    if _CACHE["mtime"] == mt and _CACHE["doc"] is not None:
        return _CACHE["doc"]
    try:
        doc = json.load(open(DB, encoding='utf-8')) or {}
    except Exception:  # noqa: BLE001
        doc = {}
    _CACHE["mtime"], _CACHE["doc"] = mt, doc
    return doc


def _save(doc):
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    tmp = DB + '.tmp'
    json.dump(doc, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    os.replace(tmp, DB)
    _CACHE["mtime"], _CACHE["doc"] = os.path.getmtime(DB), doc


def _snaps(code, n=120):
    try:
        from kline import kline_store as KS
        st = KS.load_store_for([code], bars=n) or {}
        for k, v in st.items():
            if str(k)[-6:] == str(code)[-6:]:
                return (v or {}).get('snaps') or []
    except Exception:  # noqa: BLE001
        pass
    return []


def _median(xs):
    xs = sorted(xs)
    if not xs:
        return 0.0
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2.0


def _corr(a, b):
    n = min(len(a), len(b))
    if n < 10:
        return 0.0
    a, b = a[-n:], b[-n:]
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((x - mb) ** 2 for x in b)
    if va <= 0 or vb <= 0:
        return 0.0
    return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (va * vb) ** 0.5


def _best_spread(bars, lot=20000, fee=6.0, steps=(0.005, 0.01, 0.015, 0.02, 0.03)):
    """近60日各差价档保守净利，取累计最高档（无未来函数：仅用历史收盘）。"""
    best, best_profit = steps[0], -1e9
    for step in steps:
        gross = 0.0
        for b in bars[-60:]:
            o, h, l = float(b['open']), float(b['high']), float(b['low'])
            if h >= o + step and l <= o:
                gross += step * lot - fee
        if gross > best_profit:
            best_profit, best = gross, step
    return best, round(best_profit, 1)


def derive(code):
    """近期走势动态计算专属参数（全部 T-1 及之前收盘）。"""
    full = code if code.startswith(('sh', 'sz', 'bj')) else (
        'sh' if str(code)[0] in '569' else ('bj' if str(code)[0] in '48' else 'sz')) + str(code)
    snaps = _snaps(full)
    out = {'code': full[-6:], 'n_bars': len(snaps), 'updated_at': time.strftime('%Y-%m-%d %H:%M:%S')}
    if len(snaps) < 25:
        return out
    cl = [float(s.get('close') or 0) for s in snaps]
    amps = []
    for i in range(max(1, len(snaps) - 20), len(snaps)):
        h, l, pc = float(snaps[i].get('high') or 0), float(snaps[i].get('low') or 0), cl[i - 1]
        if h > 0 and l > 0 and pc > 0:
            amps.append((h - l) / pc * 100)
    out['amp_med'] = round(_median(amps), 2)
    out['chg5_pct'] = round((cl[-1] / cl[-6] - 1) * 100, 2) if len(cl) >= 6 else 0.0
    out['chg20_pct'] = round((cl[-1] / cl[-21] - 1) * 100, 2) if len(cl) >= 21 else 0.0
    ma5 = sum(cl[-5:]) / 5
    ma20 = sum(cl[-20:]) / 20
    out['trend'] = 'UP' if (cl[-1] > ma5 > ma20) else ('DOWN' if (cl[-1] < ma5 < ma20) else 'FLAT')
    # 关联最重的大盘（用近60日收益相关性）
    rets = [(cl[i] / cl[i - 1] - 1) for i in range(max(1, len(cl) - 60), len(cl))]
    best_b, best_c = None, -2.0
    for b in BENCHES:
        bs = _snaps(b)
        bc = [float(s.get('close') or 0) for s in bs]
        brets = [(bc[i] / bc[i - 1] - 1) for i in range(max(1, len(bc) - 60), len(bc))]
        c = _corr(rets, brets)
        if c > best_c:
            best_c, best_b = c, b
    out['bench'] = best_b
    out['bench_corr'] = round(best_c, 3)
    bs, profit = _best_spread(snaps[-60:])
    out['best_spread'] = bs
    out['best_spread_profit60'] = profit
    # 分钟级时段统计（若 data/minute_history 有该票）
    return out


def profile(code, refresh=False):
    """返回合并后的专属参数（静态覆盖 + 动态自适应）。"""
    doc = _load()
    c6 = str(code)[-6:]
    rec = dict(doc.get(c6) or {})
    dyn = derive(c6)
    merged = dict(DEFAULTS)
    merged.update(dyn)
    merged.update({k: v for k, v in rec.items() if k != 'dynamic'})
    merged['dynamic'] = dyn
    merged['code'] = c6
    merged['is_etf'] = is_etf_code(c6)
    merged['is_dividend'] = is_dividend_code(c6)
    if 'lotMode' not in rec:
        merged['lotMode'] = default_roll_mode(c6)
    return merged


def update(code, patch):
    """UI/用户覆盖静态参数。"""
    doc = _load()
    c6 = str(code)[-6:]
    rec = dict(doc.get(c6) or {})
    rec.update(patch or {})
    rec['updated_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    doc[c6] = rec
    _save(doc)
    return profile(c6)


def refresh_all(codes=None):
    doc = _load()
    if codes is None:
        try:
            codes = [str(h.get('code') or '')[-6:] for h in
                     json.load(open(os.path.join(ROOT, 'data', 'holdings.json'), encoding='utf-8')) or []]
        except Exception:  # noqa: BLE001
            codes = []
    out = {}
    for c in codes:
        if c:
            d = derive(c)
            doc.setdefault(c, {})['dynamic'] = d
            out[c] = d
    _save(doc)
    return out


def backtest_best(code, lookback=120, lot=20000, steps=(0.005, 0.01, 0.015, 0.02, 0.025, 0.03)):
    """单股近 lookback 日做T回测 → 推荐 {spread, lot, hit_rate, profit, session}。

    保守口径：高抛=开盘+step/2，回落高抛-step 接回；high≥高抛且 low≤接回才算完成；
    双边费=max(6, lot*px*0.0006)。无未来函数。
    """
    c6 = str(code)[-6:]
    full = c6 if str(code).startswith(('sh', 'sz', 'bj')) else (
        'sh' if c6[0] in '569' else ('bj' if c6[0] in '48' else 'sz')) + c6
    snaps = _snaps(full)[-lookback:]
    if len(snaps) < 25:
        return {'error': '日线不足(%d根)' % len(snaps)}
    best, best_p, best_hr = steps[0], -1e9, None
    for step in steps:
        hit = 0; gross = 0.0
        for b in snaps:
            o, h, l = float(b.get('open') or 0), float(b.get('high') or 0), float(b.get('low') or 0)
            if o <= 0:
                continue
            sell = round(o + step / 2.0, 3) if o < 1 else round(o + step / 2.0, 2)
            buy = round(sell - step, 3) if o < 1 else round(sell - step, 2)
            if h >= sell and l <= buy:
                hit += 1
                gross += step * lot - max(6.0, lot * sell * 0.0006)
        if gross > best_p:
            best_p, best, best_hr = gross, step, round(hit / len(snaps) * 100, 1)
    return {'code': c6, 'spread': best, 'lot': lot, 'hit_rate_pct': best_hr,
            'profit_120d': round(best_p, 1), 'days': len(snaps)}


def near_rebuy_delta(px, lot=20000, step=None, fee_rate=None, fee_min=6.0,
                     max_ticks=10, min_profit_yuan=50.0):
    """反T「卖飞」后的近价买回折价（2026-12-23 回测定稿：目标=step/2，且净利≥阈值）。

    实证（588170 120/400 日 + 分钟级先高后低）：近价买回折价在 step/2 时累计净利最大
      · step 0.01×20000：0.005 → 净利/轮 91 元、完成 98%（0.001 仅 11 元/轮）；
      · step 0.02×40000：0.010 → 净利/轮 382 元、完成 100%（0.001 仅 22 元/轮）。
    规则：目标折价 = step/2（无 step 取 ≥3 tick），下限 = 覆盖双边费 + min_profit_yuan，
    上限 = min(max_ticks×tick, step/2)，并按 tick（ETF 0.001 / 个股 0.01）取整。
    若目标折价连下限都达不到（如高价股 20000 股双边费 240 元而 1 tick 仅 200 元），
    返回 0 → 不买回并做记录（避免「赚不到手续费还承担波动」）。
    返回 (delta, rebuy_price, why)。
    """
    px = float(px or 0)
    if px <= 0:
        return 0.0, 0.0, '无有效价格'
    if fee_rate is None:
        from t import t_common as TC
        fee_rate = TC.FEE_RATE
    tick = 0.001 if px < 1 else 0.01
    lot = max(100, int(lot or 20000))
    fee = max(float(fee_min), round(lot * px * float(fee_rate) * 2, 2))
    min_profit = float(min_profit_yuan)
    min_ticks = int(math.ceil(((fee + min_profit) / lot - 1e-9) / tick))
    target = float(step) / 2.0 if step and float(step) > 0 else max(3 * tick, min_ticks * tick)
    cap_ticks = min(int(max_ticks), int(math.floor(target / tick + 1e-9)))
    if cap_ticks < min_ticks:
        return 0.0, 0.0, ('折价上限%.3f元不足以覆盖双边费%.2f元+目标净利%.0f元→不买回并记录'
                          % (cap_ticks * tick, fee, min_profit))
    n_ticks = max(min_ticks, cap_ticks)
    d = round(n_ticks * tick, 3)
    nd = 3 if tick < 0.01 else 2
    return d, round(px - d, nd), ('近价折价%.3f元(%d tick, 目标半差价%.3f) 净利≈%.1f元(双边费%.2f)'
                                  % (d, n_ticks, target, d * lot - fee, fee))


def pick_tier(code, quotes=None):
    """按大盘(上证)+关联指数+个股实时走势，在稳健 0.01×20000 / 激进 0.02×40000 间给建议。

    全部为当前实时价，无未来函数；只产出建议档位，不自动改档案（待用户确认后接线）。
    稳健 = 0.01×20000（120日完成率72.5%/净利16429元）；
    激进 = 0.02×40000（120日完成率44.2%/净利41171元）。
    """
    prof = profile(code)
    dyn = prof.get('dynamic') or {}
    bench = prof.get('bench') or 'sh000001'
    c6 = str(code)[-6:]
    full = code if str(code).startswith(('sh', 'sz', 'bj')) else (
        'sh' if c6[0] in '569' else ('bj' if c6[0] in '48' else 'sz')) + c6
    q = quotes if quotes is not None else {}
    if not q:
        try:
            from market.rt_quote import rt_quote
            q = rt_quote([full, bench, 'sh000001']) or {}
        except Exception:  # noqa: BLE001
            q = {}

    def _chg(key):
        r = q.get(key) or {}
        try:
            pc = float(r.get('pre_close') or 0)
            o = float(r.get('open') or 0)
            p = float(r.get('price') or 0)
            if p <= 0:
                return None
            if pc > 0:
                return round((p / pc - 1) * 100, 2)
            if o > 0:
                return round((p / o - 1) * 100, 2)
        except Exception:  # noqa: BLE001
            pass
        return None

    sh, bc, sc = _chg('sh000001'), _chg(bench), _chg(full)
    amp = float(dyn.get('amp_med') or 0)
    trend = str(dyn.get('trend') or 'FLAT')
    strong = (sh is not None and bc is not None and sc is not None
              and sh >= -0.3 and bc >= 0.5 and sc >= 1.0
              and trend != 'DOWN' and amp >= 3.0)
    weak = (sh is not None and sh <= -1.0) or (bc is not None and bc <= -1.0) or trend == 'DOWN'
    tier = 'aggressive' if strong and not weak else 'steady'
    out = {'code': c6, 'tier': tier,
           'spread': 0.02 if tier == 'aggressive' else 0.01,
           'lot': 40000 if tier == 'aggressive' else 20000,
           'sh_chg': sh, 'bench': bench, 'bench_chg': bc, 'stock_chg': sc,
           'trend': trend, 'amp_med': amp,
           'why': ('大盘强(上证%+.2f%%/%s%+.2f%%)+个股%+.2f%%+振幅%.2f%%→激进0.02×40000'
                   if tier == 'aggressive' else
                   '大盘弱或振幅不足(上证%s%%/%s%s%%/个股%s%%/振幅%.2f%%)→稳健0.01×20000')
                  % ((sh if sh is not None else 0), bench, (bc if bc is not None else 0),
                     (sc if sc is not None else 0), amp),
           'ts': time.strftime('%Y-%m-%d %H:%M:%S')}
    return out


def chase_cost_limit(sell_px, qty=20000, fee_rate=None, fee_min=6.0,
                     buffer_pct=0.05, cap_pct=0.0):
    """高于卖价买回的动态上浮上限（按本次股数×单价×双边费计算，而非统一比例）。

    盈亏平衡上浮比例 = 双边费 / (股数×卖价) × 100%；再留 buffer_pct 个点余量，
    并受 cap_pct 总闸约束（cap_pct<=0 表示禁止高于卖价买回）。
    例：588170 40000×0.759 ETF 双边费 18.22 元 → 0.06%+0.05%=0.11%（≈33 元）；
        002123 40000×6.74 个股双边费 296.6 元 → 0.11%+0.05%=0.16%（≈432 元）。
    """
    sell_px, qty = float(sell_px or 0), max(100, int(qty or 20000))
    if sell_px <= 0:
        return {'limit_pct': 0.0, 'limit_yuan': 0.0, 'fee': 0.0, 'breakeven_pct': 0.0,
                'max_buy_px': 0.0}
    if fee_rate is None:
        fee_rate = 0.0006 if sell_px < 1 else 0.0011   # ETF 万3双边；个股含印花税约0.11%
    notional = qty * sell_px
    fee = max(float(fee_min), round(notional * float(fee_rate), 2))
    breakeven = fee / notional * 100.0
    limit = breakeven + float(buffer_pct)
    if cap_pct and float(cap_pct) > 0:
        limit = min(limit, float(cap_pct))
    limit = round(limit, 4)
    return {'limit_pct': limit, 'limit_yuan': round(notional * limit / 100.0, 2),
            'fee': fee, 'breakeven_pct': round(breakeven, 4),
            'max_buy_px': round(sell_px * (1 + limit / 100.0), 3 if sell_px < 1 else 2)}


def predict_next_open(code=None, snaps=None):
    """卖飞后「次日开盘是否高于当日尾盘」概率预测 + 60 MACD/OBV/BB/KDJ 趋势确认。

    统计证据（588170 400 日）：次日开盘>当日尾盘基线 39.2%（均值 -0.27%）；
    单指标 MACD/OBV/BB/KDJ/MA60 均未过 50%，仅 `MACD死叉+BB下轨` n=37 达 56.8%
    （小样本，仅参考）。故默认 'down'：不高于卖价买回；仅当统计桶 n≥30 且 >55%
    且 5 项趋势确认中至少 4 项偏多时才切 'up'。
    """
    p = os.path.join(ROOT, 'data', 'stats_archive', 'etf_t_fly_nextopen.json')
    try:
        doc = json.load(open(p, encoding='utf-8')) or {}
        pred = doc.get('next_open_predictor') or {}
        base = float(pred.get('base_next_open_gt_tail_pct') or 38.0)
        hits = [s for s in (pred.get('signals') or [])
                if int(s.get('n') or 0) >= 30 and float(s.get('next_open_gt_tail_pct') or 0) >= 55.0]
    except Exception:  # noqa: BLE001
        base, hits = 38.0, []
    bars = snaps if snaps is not None else (_snaps(code) if code else [])
    votes = {}
    if bars and len(bars) >= 61:
        cl = [float(s.get('close') or 0) for s in bars]
        hi = [float(s.get('high') or 0) for s in bars]
        lo = [float(s.get('low') or 0) for s in bars]
        vol = [float(s.get('volume') or 0) for s in bars]
        if min(cl) > 0:
            def _ema(xs, n):
                a, e, out = 2.0 / (n + 1), xs[0], []
                for x in xs:
                    e = x * a + e * (1 - a)
                    out.append(e)
                return out
            dif = [a - b for a, b in zip(_ema(cl, 12), _ema(cl, 26))]
            dea = _ema(dif, 9)
            macd_up = dif[-1] > dea[-1] and (dif[-1] - dea[-1]) > (dif[-2] - dea[-2])
            obv = [0.0] * len(cl)
            for i in range(1, len(cl)):
                obv[i] = obv[i - 1] + (vol[i] if cl[i] > cl[i - 1] else (-vol[i] if cl[i] < cl[i - 1] else 0))
            obv_up = obv[-1] > sum(obv[-11:]) / 10.0 and obv[-1] > obv[-6]
            w = cl[-20:]
            m = sum(w) / 20
            sd = (sum((x - m) ** 2 for x in w) / 20) ** 0.5
            pb = (cl[-1] - m) / (2 * sd) if sd > 1e-9 else 0
            hh, ll = max(hi[-9:]), min(lo[-9:])
            kdj_j = (cl[-1] - ll) / (hh - ll) * 100 if hh > ll else 50
            votes = {
                'macd60': 'up' if macd_up else 'down',
                'obv': 'up' if obv_up else 'down',
                'bb': 'up' if pb >= 0 else 'down',
                'kdj': 'up' if kdj_j <= 50 else 'down',
                'ma60': 'up' if cl[-1] > sum(cl[-60:]) / 60 else 'down',
            }
    bull = sum(1 for v in votes.values() if v == 'up')
    up = bool(hits) and bull >= 4
    return {'pred': 'up' if up else 'down', 'p_up': base,
            'signals_hit': [s.get('signal') for s in hits], 'votes': votes,
            'bull_votes': bull, 'source': 'data/stats_archive/etf_t_fly_nextopen.json'}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--code', help='查看某只票的专属参数')
    ap.add_argument('--set', nargs='*', default=None, help='k=v 覆盖静态参数，如 --set 588170 spread=0.01 rebuy=always')
    ap.add_argument('--refresh', action='store_true', help='刷新全部持仓动态参数')
    a = ap.parse_args()
    if a.set and a.code:
        patch = {}
        for kv in a.set:
            k, _, v = kv.partition('=')
            try:
                v = json.loads(v)
            except Exception:  # noqa: BLE001
                pass
            patch[k] = v
        print(json.dumps(update(a.code, patch), ensure_ascii=False, indent=1))
    elif a.refresh:
        print(json.dumps(refresh_all(), ensure_ascii=False, indent=1))
    elif a.code:
        print(json.dumps(profile(a.code), ensure_ascii=False, indent=1))
    else:
        print(json.dumps(_load(), ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
