# -*- coding: utf-8 -*-
"""做T参数「系统自算」单一事实源（收盘后自动重算，用户当日设置优先）。

设计口径（2026-12-28 用户确认）：
  · 收盘后（>=15:00）按最新已收日线、近120日差价回测、T-1 区间/分档自动重算单票参数，
    落 `data/t_auto_params.json`（as_of=最新K线日期，calc_at=计算时刻）；
  · UI 默认展示最新系统自算结论；用户**当天**在参数窗手动改过的值优先（user_set_date==今日）；
  · UI 提供「系统自算 ⇄ 用户设置」切换控件，同一组输入框切换显示两套值；
  · 保存时把当前生效值写回 `data/t_stock_profiles.json`（算法运行时单一事实源），
    并记录 `user_fields` / `user_set_date`，次日若不重设则自动回落新的系统自算。

全部为本地统计，仅用已收日线（无未来函数）。
"""
import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, 'smalltools')
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)

AUTO_PATH = os.path.join(ROOT, 'data', 't_auto_params.json')
# 2026-12-29：588170 QMT 1m | A 单档固定定稿方案（单一事实源）
SCHEME_PATH = os.path.join(ROOT, 'data', 'records', 't_588170_scheme.json')
# 可被 UI「系统自算 / 用户设置」切换的字段（与 t_stock_profiles.DEFAULTS 对齐）
USER_FIELDS = (
    'spread', 'lot', 'lotMode', 'rebuy', 'dir_bias',
    'min_sell_price', 'sell_price_hi', 'sell_qty_range', 'daily_max_sell_qty',
    'buyback_target_price', 'rebuy_step',
    'fwd_buy_below', 'fwd_qty', 'fwd_sell_price', 'max_buy_price',
)


def _load_json(p, default=None):
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def _load_auto():
    return _load_json(AUTO_PATH, {})


def _save_auto(doc):
    os.makedirs(os.path.dirname(AUTO_PATH), exist_ok=True)
    tmp = AUTO_PATH + '.tmp'
    json.dump(doc, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    os.replace(tmp, AUTO_PATH)


def _r(x, nd=3):
    try:
        return round(float(x), nd)
    except Exception:  # noqa: BLE001
        return None


def _full(c6):
    return ("sh" if c6[0] in "569" else ("bj" if c6[0] in "48" else "sz")) + c6


def _rt_anchor(c6, fallback):
    """取实时行情锚点价（盘中优先）；不可用则回落日线收盘。"""
    try:
        from market.rt_quote import rt_quote
        full = _full(c6)
        q = rt_quote([full]) or {}
        rec = q.get(full) or {}
        px = float(rec.get('price') or 0)
        if px > 0:
            return px, "实时%s@%s" % (rec.get('src') or '', str(rec.get('time') or '')[:12])
    except Exception:  # noqa: BLE001
        pass
    return float(fallback or 0), "日线"


def _scheme_params(scheme, px, src):
    """把 QMT 1m | A 单档固定 entry/tgt/qty 映射为生产参数（实时锚点按 tick 对齐）。"""
    r = scheme.get('rule') or {}
    entry, tgt, qty = float(r['entry']), float(r['tgt']), int(r['qty'])
    nd = 3 if px < 1 else 2
    tick = 0.001 if px < 1 else 0.01
    step = max(2 * tick, round(px * (entry + tgt) / tick) * tick)
    rstep = max(tick, round(px * tgt / tick) * tick)
    gap = 0.002
    return {
        'spread': round(step, nd),
        'lot': qty, 'lotMode': 'static',
        'rebuy': 'always', 'dir_bias': 'auto',
        'min_sell_price': None, 'sell_price_hi': None,
        'sell_qty_range': [qty, qty], 'daily_max_sell_qty': qty,
        'buyback_target_price': None, 'rebuy_step': round(rstep, nd),
        'fwd_buy_below': round(px * (1 - gap), nd),
        'fwd_qty': qty, 'fwd_sell_price': round(px * (1 + entry), nd),
        'max_buy_price': None,
        'min_spread_pct': 0.5, 'dynamic_tier': False,
        'fwd_offset_ticks': max(1, int(round(px * entry / tick))),
        'entry_pct': entry * 100, 'target_pct': tgt * 100,
        'price_anchor': round(px, nd), 'price_src': src,
        'chosen': scheme.get('chosen') or 'QMT 1m | A 单档固定',
    }


def compute(code):
    """按最新已收日线计算单票系统自算参数；588170 采用 QMT 1m 定稿 + 实时锚点。"""
    from t import stock_t_profile as STP
    from t import t_range as TR
    c6 = str(code)[-6:]
    full = STP._snaps(c6) and _full(c6)
    snaps = STP._snaps(full)
    if len(snaps) < 25:
        return {}
    asof = str(snaps[-1].get('date') or '')
    close = float(snaps[-1].get('close') or 0)
    if close <= 0:
        return {}
    anchor, px_src = _rt_anchor(c6, close)
    scheme = _load_json(SCHEME_PATH, {}) or {}
    if c6 == str(scheme.get('code') or '') and (scheme.get('rule') or {}).get('entry'):
        r = scheme['rule']
        pr = TR.predict_range(snaps) or {}
        rec = {
            'code': c6, 'as_of': asof, 'close': _r(close),
            'calc_at': time.strftime('%Y-%m-%d %H:%M:%S'),
            'params': _scheme_params(scheme, anchor, px_src),
            'basis': ('%s｜entry %.1f%%/tgt %.1f%%/%d股｜锚点 %.3f(%s)｜区间 %.3f~%.3f（振幅 %.2f%%）'
                      % (scheme.get('chosen') or 'QMT 1m | A 单档固定',
                         float(r['entry']) * 100, float(r['tgt']) * 100, int(r['qty']),
                         anchor, px_src, float(pr.get('pred_low') or 0),
                         float(pr.get('pred_high') or 0), float(pr.get('amp_pct') or 0))),
        }
        try:
            from qmt import qmt_order_monitor as QM
            ab = QM.adaptive_abandon_threshold(c6, anchor, {'full_roll_abandon_mode': 'auto'})
            rec['abandon_stat'] = {k: ab.get(k) for k in ('ticks', 'pct', 'cap_ticks')}
        except Exception:  # noqa: BLE001
            rec['abandon_stat'] = {}
        try:
            from t import t_common as TC
            tm = TC.effective_timing() or {}
            rec['timing_stat'] = {k: tm.get(k) for k in (
                'best_start_hm', 'best_profit', 'best_pf', 'bucket_min', 'cutoff_time', 'auto_source')}
        except Exception:  # noqa: BLE001
            rec['timing_stat'] = {}
        return rec
    bt = STP.backtest_best(c6, lookback=120) or {}
    spread = float(bt.get('spread') or 0.01)
    # §257 双档：0.01×20000 稳健 / 0.02×40000 激进
    lot = 20000 if spread <= 0.011 else 40000
    pr = TR.predict_range(snaps) or {}
    tr = TR.tiers(pr) or {}
    s_tiers = tr.get('sell_tiers') or []
    b_tiers = tr.get('buy_tiers') or []
    nd = 3 if close < 1 else 2
    sell_lo = _r(s_tiers[0], nd) if s_tiers else None
    sell_hi = _r(s_tiers[-1], nd) if s_tiers else None
    buy_trig = _r(b_tiers[0], nd) if b_tiers else None
    step_half = _r(spread / 2.0, nd)
    dyn = STP.derive(c6) or {}
    out = {
        'code': c6,
        'as_of': asof,
        'close': _r(close, nd),
        'calc_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'params': {
            'spread': spread,
            'lot': lot,
            'lotMode': STP.default_roll_mode(c6),
            'rebuy': 'auto',
            'dir_bias': 'auto',
            'min_sell_price': sell_lo,
            'sell_price_hi': sell_hi,
            'sell_qty_range': [lot, lot * 2],
            'daily_max_sell_qty': lot * 2,
            'buyback_target_price': None,
            'rebuy_step': step_half,
            'fwd_buy_below': buy_trig,
            'fwd_qty': lot,
            'fwd_sell_price': sell_lo,
            'max_buy_price': None,
        },
        'basis': ('近120日回测最优差价 %.3f×%d股｜区间 %.3f~%.3f（振幅 %.2f%%）｜趋势 %s'
                  % (spread, lot, float(pr.get('pred_low') or 0),
                     float(pr.get('pred_high') or 0), float(pr.get('amp_pct') or 0),
                     dyn.get('trend') or 'FLAT')),
    }
    try:
        from qmt import qmt_order_monitor as QM
        rec = QM.adaptive_abandon_threshold(c6, close, {'full_roll_abandon_mode': 'auto'})
        out['abandon_stat'] = {k: rec.get(k) for k in ('ticks', 'pct', 'cap_ticks')}
    except Exception:  # noqa: BLE001
        out['abandon_stat'] = {}
    try:
        from t import t_common as TC
        tm = TC.effective_timing() or {}
        out['timing_stat'] = {k: tm.get(k) for k in (
            'best_start_hm', 'best_profit', 'best_pf', 'bucket_min', 'cutoff_time', 'auto_source')}
    except Exception:  # noqa: BLE001
        out['timing_stat'] = {}
    return out


def _qmt_minute_bars(c6):
    """读当日 QMT 1m 导出（bar 键 588170.SH），无则回落当日 DAT 归档；只用当日已过 bar。"""
    c6 = str(c6 or '')[-6:]
    today = time.strftime('%Y%m%d')
    p = os.path.join(ROOT, 'data', 'qmt_bridge', 'minute_export.json')
    doc = _load_json(p, {}) or {}
    rows = ((doc.get('bars') or {}).get(c6 + '.SH')
            or (doc.get('bars') or {}).get(c6)
            or [])
    if not rows:
        alt = os.path.join(ROOT, 'data', 'minute_history', today + '.json')
        alt_doc = _load_json(alt, {}) or {}
        rows = (alt_doc.get('bars') or {}).get(c6 + '.SH') or alt_doc.get('bars') or []
    out = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        t = str(r.get('t') or '')
        if t[:8] != today:
            continue
        try:
            o, h, l, c = float(r.get('o') or 0), float(r.get('h') or 0), \
                         float(r.get('l') or 0), float(r.get('c') or 0)
        except (TypeError, ValueError):
            continue
        if o <= 0 or c <= 0:
            continue
        out.append({'t': t, 'o': o, 'h': max(h, o, c), 'l': min(l or o, o, c),
                    'c': c, 'v': float(r.get('v') or 0)})
    return out


def intraday_stats(c6, bar_min=3):
    """按当日 1m bar 聚合成 N 分钟分时桶，选命中率/均幅最优桶（无未来函数）。"""
    bars = _qmt_minute_bars(c6)
    if not bars:
        return {}
    bar_min = max(1, min(15, int(bar_min or 3)))
    tick = 0.001 if float(bars[0].get("o") or 0) < 10 else 0.01
    buckets = []
    for i in range(0, len(bars), bar_min):
        chunk = bars[i:i + bar_min]
        if not chunk:
            continue
        op, hi = float(chunk[0]['o']), max(float(b['h']) for b in chunk)
        cl = float(chunk[-1]['c'])
        vol = sum(float(b.get('v') or 0) for b in chunk)
        gain_tick = (hi - op) / tick
        hit = hi >= op + 4 * tick          # 对应 +0.004 做T止盈档
        buckets.append({
            'start': str(chunk[0]['t'])[8:12], 'end': str(chunk[-1]['t'])[8:12],
            'n': len(chunk), 'open': _r(op), 'high': _r(hi), 'close': _r(cl),
            'avg_inc_tick': _r(gain_tick, 2), 'hit_rate': 100.0 if hit else 0.0,
            'up_rate': 100.0 if cl >= op else 0.0, 'vol': round(vol, 0),
        })
    if not buckets:
        return {}
    best = max(buckets, key=lambda b: (b['hit_rate'], b['avg_inc_tick'], -abs(int(b['start']) - 1330)))
    # 当日 1m export 每 10s 刷新，比 rt_quote 的 qmt_kline_today 日线快照更实时；
    # 仅当实时源是带时间的腾讯行情且确实更新时才覆盖最后一根 1m bar。
    last_px = float(bars[-1]['c'])
    anchor, src = _rt_anchor(c6, last_px)
    if 'tencent' not in str(src or '') and last_px > 0:
        anchor, src = last_px, '当日QMT1m@%s' % str(bars[-1]['t'])[8:12]
    vsum = sum(float(b.get('v') or 0) for b in bars)
    vwap = sum(float(b['c']) * float(b.get('v') or 0) for b in bars) / vsum if vsum > 0 else anchor
    return {
        'bar_min': bar_min, 'n_bars': len(bars), 'n_buckets': len(buckets),
        'window_hm': '%s:%s~%s:%s' % (best['start'][:2], best['start'][2:],
                                     best['end'][:2], best['end'][2:]),
        'best_bucket': best, 'buckets': buckets[-20:],
        'cur_px': _r(anchor), 'price_src': src,
        'vwap': _r(vwap), 'day_high': _r(max(float(b['h']) for b in bars)),
        'day_low': _r(min(float(b['l']) for b in bars)),
        'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
    }


def compute_intraday(code, bar_min=3):
    """按当日实时价 + 当日 N 分钟分时桶统计重算参数（昨收仅作参考）。"""
    c6 = str(code or '')[-6:]
    stat = intraday_stats(c6, bar_min=bar_min)
    if not stat:
        return {}
    base = compute(c6) or {}
    scheme = _load_json(SCHEME_PATH, {}) or {}
    if c6 != str(scheme.get('code') or ''):
        return {}      # 只对已定稿 QMT 1m 方案票启用当日实时统计，其余维持日线自算
    r = scheme.get('rule') or {}
    qty = int(r.get('qty') or 40000)
    anchor = float(stat['cur_px'] or 0)
    if anchor <= 0:
        return {}
    best = stat['best_bucket']
    tick = 0.001 if anchor < 1 else 0.01
    # 目标幅度取当日命中桶均幅中位数（抗单个尖峰极值），夹在 0.3%~0.8%
    hit_incs = [float(b.get('avg_inc_tick') or 0) for b in stat.get('buckets') or []
                if b.get('hit_rate', 0) > 0]
    import statistics as _st
    ref_tick = _st.median(hit_incs) if len(hit_incs) >= 2 else float(best.get('avg_inc_tick') or 4)
    tgt = max(0.003, min(0.008, ref_tick * tick / anchor))
    gap = max(0.002, min(0.005, tgt * 0.6))
    stat['ref_tick'] = round(ref_tick, 2)
    nd = 3 if anchor < 1 else 2
    spread = round(anchor * (gap + tgt), nd)
    rebuy_step = round(anchor * tgt, nd)
    buy_below = round(anchor * (1 + gap), nd)
    sell_px = round(anchor * (1 + tgt), nd)
    params = dict(base.get('params') or {})
    params.update({
        'spread': spread, 'lot': qty, 'lotMode': 'static', 'rebuy': 'always',
        'min_sell_price': None, 'sell_price_hi': None,
        'sell_qty_range': [qty, qty], 'daily_max_sell_qty': qty,
        'buyback_target_price': None, 'rebuy_step': rebuy_step,
        'fwd_buy_below': buy_below, 'fwd_qty': qty, 'fwd_sell_price': sell_px,
        'max_buy_price': None, 'min_spread_pct': 0.5, 'dynamic_tier': False,
        'fwd_offset_ticks': max(2, int(round(anchor * gap / tick))),
        'entry_pct': round(gap * 100, 2), 'target_pct': round(tgt * 100, 2),
        'price_anchor': round(anchor, nd),
        'price_src': '当日QMT1m实时@%s' % time.strftime('%H%M'),
        'chosen': scheme.get('chosen') or 'QMT 1m | A 单档固定',
    })
    return {
        'code': c6, 'as_of': time.strftime('%Y-%m-%d'),
        'calc_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'calc_mode': 'intraday_live', 'bar_min': stat['bar_min'],
        'window_hm': stat['window_hm'], 'intraday_stat': stat,
        'ref_prev_close': base.get('close'),
        'close': _r(anchor, nd),
        'params': params,
        'basis': ('当日分时 %s(%dm,最优桶命中%.0f%%)｜现价 %.3f(%s)｜命中桶均+%.1ftick｜'
                  '低开<%.3f 买/预期卖 %.3f｜%d股｜昨收 %.3f 仅参考'
                  % (stat['window_hm'], stat['bar_min'], best.get('hit_rate') or 0.0,
                     anchor, stat['price_src'], ref_tick, buy_below, sell_px, qty,
                     float(base.get('close') or 0))),
    }


def refresh(codes=None, force=False, after_close_only=True,
            live_intraday=False, bar_min=3, interval_min=3):
    """盘中按 `interval_min` 分钟实时重算定稿方案票；收盘后按日线 as_of 重算全池。"""
    hhmm = time.strftime('%H%M')
    intraday_ok = live_intraday and ('0930' <= hhmm <= '1457')
    if intraday_ok:
        from t import stock_t_profile as STP
        scheme = _load_json(SCHEME_PATH, {}) or {}
        want = [str(x or '')[-6:] for x in (codes or ([scheme.get('code')] if scheme.get('code') else []))]
        doc = _load_auto()
        updated = {}
        now = time.time()
        for c in dict.fromkeys(want):
            if len(c) != 6:
                continue
            old = doc.get(c) or {}
            if old.get('calc_mode') == 'intraday_live' and not force:
                try:
                    prev = time.mktime(time.strptime(old.get('calc_at'), '%Y-%m-%d %H:%M:%S'))
                    if (now - prev) < int(interval_min) * 60:
                        continue
                except Exception:  # noqa: BLE001
                    pass
            rec = compute_intraday(c, bar_min=bar_min)
            if rec:
                doc[c] = rec
                updated[c] = rec
        if updated:
            _save_auto(doc)
        return updated
    if after_close_only and not force and hhmm < '1500':
        return {}
    from t import stock_t_profile as STP
    if codes is None:
        codes = list((STP._load() or {}).keys())
        try:
            codes += [str(h.get('code') or '')[-6:] for h in
                      json.load(open(os.path.join(ROOT, 'data', 'holdings.json'), encoding='utf-8')) or []]
        except Exception:  # noqa: BLE001
            pass
    doc = _load_auto()
    updated = {}
    for c in dict.fromkeys(str(x or '')[-6:] for x in codes if x):
        try:
            rec = compute(c)
            if not rec:
                continue
            old = doc.get(c) or {}
            if force or old.get('as_of') != rec['as_of']:
                doc[c] = rec
                updated[c] = rec
        except Exception:  # noqa: BLE001
            continue
    if updated or force:
        _save_auto(doc)
    return updated


def _user_meta(rec):
    """兼容历史 profile：未记 user_set_date 时用 updated_at 的日期初始化。"""
    rec = dict(rec or {})
    if 'user_set_date' not in rec:
        rec['user_set_date'] = str(rec.get('updated_at') or '')[:10]
    return rec


def effective(code, today=None):
    """返回 {auto, user, active, source, as_of, user_set_date, user_fields}。

    当日用户设置优先；旧于今日的用户设置不覆盖最新系统自算（仍保留在 user 里供切换查看）。
    """
    from t import stock_t_profile as STP
    c6 = str(code)[-6:]
    doc = _load_auto()
    auto_rec = doc.get(c6) or {}
    if not auto_rec.get('params'):
        auto_rec = compute(c6) or {}
        if auto_rec.get('params'):
            doc[c6] = auto_rec
            _save_auto(doc)
    auto = dict(auto_rec.get('params') or {})
    rec = _user_meta(STP._load().get(c6))
    user = {k: rec.get(k) for k in USER_FIELDS}
    declared = rec.get('user_fields')
    if isinstance(declared, list):
        user_fields = [k for k in declared if k in USER_FIELDS]
    else:
        user_fields = [k for k in USER_FIELDS if user.get(k) not in (None, '', 0, [], {})]
    today = today or time.strftime('%Y-%m-%d')
    user_set_date = str(rec.get('user_set_date') or '')
    active_fields = [k for k in user_fields if user_set_date >= today]
    active = dict(auto)
    for k in active_fields:
        active[k] = user[k]
    return {
        'auto': auto, 'user': user, 'active': active,
        'source': '用户设置' if active_fields else '系统自算',
        'as_of': auto_rec.get('as_of') or '',
        'calc_at': auto_rec.get('calc_at') or '',
        'calc_mode': auto_rec.get('calc_mode') or 'daily_close',
        'bar_min': auto_rec.get('bar_min') or 0,
        'window_hm': auto_rec.get('window_hm') or '',
        'intraday_stat': auto_rec.get('intraday_stat') or {},
        'ref_prev_close': auto_rec.get('ref_prev_close'),
        'basis': auto_rec.get('basis') or '',
        'user_set_date': user_set_date,
        'user_fields': user_fields,
        'active_fields': active_fields,
    }


def mark_user_set(code, fields, today=None):
    """把本次用户显式修改的字段记为「当日用户设置」。"""
    from t import stock_t_profile as STP
    c6 = str(code)[-6:]
    doc = STP._load()
    rec = _user_meta(doc.get(c6))
    rec['user_set_date'] = today or time.strftime('%Y-%m-%d')
    rec['user_fields'] = sorted(set(str(k) for k in (fields or []) if k in USER_FIELDS))
    rec['updated_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    doc[c6] = rec
    STP._save(doc)
    return rec


def clear_user_set(code):
    """切回「系统自算」并清除用户设置标记。"""
    from t import stock_t_profile as STP
    c6 = str(code)[-6:]
    doc = STP._load()
    rec = dict(doc.get(c6) or {})
    rec['user_set_date'] = ''    # 空串 = 明确取消用户标记，不再从 updated_at 回推
    rec['user_fields'] = []
    doc[c6] = rec
    STP._save(doc)
    return rec


def sync_runtime_profile(code, params):
    """把系统自算参数同步到运行时单一事实源 data/t_stock_profiles.json。"""
    from t import stock_t_profile as STP
    c6 = str(code)[-6:]
    doc = STP._load()
    rec = dict(doc.get(c6) or {})
    rec.update(params or {})
    rec['user_set_date'] = ''    # 清除旧用户标记 → UI 显示「系统自算」
    rec['user_fields'] = []
    rec['updated_at'] = time.strftime('%Y-%m-%d %H:%M:%S')
    doc[c6] = rec
    STP._save(doc)
    return rec


def main():
    ap = argparse.ArgumentParser(description='做T参数系统自算（收盘后重算 / 实时覆写）')
    ap.add_argument('codes', nargs='*', help='6位代码，留空=全部档案+持仓（--live 默认仅定稿方案票）')
    ap.add_argument('--force', action='store_true', help='盘中强制重算')
    ap.add_argument('--live', action='store_true',
                    help='盘中取实时行情重算并覆写 t_auto_params.json + t_stock_profiles.json')
    ap.add_argument('--intraday', action='store_true',
                    help='按当日 QMT 1m 实时分时桶重算（仅定稿方案票，不写静态 profile）')
    ap.add_argument('--bar-min', type=int, default=3, help='分时桶粒度分钟（默认3，支持1/3/5）')
    ap.add_argument('--interval', type=int, default=3, help='重算间隔分钟（默认3）')
    ap.add_argument('--json', action='store_true')
    a = ap.parse_args()
    if a.intraday:
        upd = refresh(a.codes or None, force=a.force, live_intraday=True,
                      bar_min=a.bar_min, interval_min=a.interval)
        if a.json:
            print(json.dumps(upd, ensure_ascii=False, indent=1))
            return
        for c, v in upd.items():
            print('[当日实时分时] %s %s %s' % (c, v['calc_at'], v['basis']))
        if not upd:
            print('[当日实时分时] 无更新（非交易时段或间隔未到）')
        return
    if a.live:
        scheme = _load_json(SCHEME_PATH, {}) or {}
        codes = [str(x)[-6:] for x in a.codes] if a.codes else (
            [str(scheme.get('code'))[-6:]] if scheme.get('code') else [])
        doc = _load_auto()
        upd = {}
        for c in dict.fromkeys(codes):
            rec = compute(c)
            if rec.get('params'):
                doc[c] = rec
                sync_runtime_profile(c, rec['params'])
                upd[c] = rec
        _save_auto(doc)
    else:
        upd = refresh(a.codes or None, force=a.force, after_close_only=not a.force)
    if a.json:
        print(json.dumps({k: v for k, v in upd.items()}, ensure_ascii=False, indent=1))
        return
    for c, v in upd.items():
        print('[系统自算] %s as_of=%s %s' % (c, v['as_of'], v['basis']))
        if a.live:
            p = v['params']
            print('  生产参数：spread=%.3f lot=%d lotMode=%s rebuy=%s min_spread_pct=%s dynamic_tier=%s '
                  'entry=%.3f%% tgt=%.3f%% 锚点=%.3f(%s)'
                  % (p.get('spread') or 0, p.get('lot') or 0, p.get('lotMode'), p.get('rebuy'),
                     p.get('min_spread_pct'), p.get('dynamic_tier'),
                     p.get('entry_pct') or 0, p.get('target_pct') or 0,
                     p.get('price_anchor') or 0, p.get('price_src')))
    if not upd:
        print('[系统自算] 无更新（as_of 未推进或未到 15:00）')


if __name__ == '__main__':
    main()
