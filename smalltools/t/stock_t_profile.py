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
import argparse, json, os, sys, time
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
}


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
