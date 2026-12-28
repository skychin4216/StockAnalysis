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
# 可被 UI「系统自算 / 用户设置」切换的字段（与 t_stock_profiles.DEFAULTS 对齐）
USER_FIELDS = (
    'spread', 'lot', 'lotMode', 'rebuy', 'dir_bias',
    'min_sell_price', 'sell_price_hi', 'sell_qty_range', 'daily_max_sell_qty',
    'buyback_target_price', 'rebuy_step',
    'fwd_buy_below', 'fwd_qty', 'fwd_sell_price', 'max_buy_price',
)


def _load_auto():
    try:
        return json.load(open(AUTO_PATH, encoding='utf-8')) or {}
    except Exception:  # noqa: BLE001
        return {}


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


def compute(code):
    """按最新已收日线计算单票系统自算参数；返回 dict（数据不足返回 {}）。"""
    from t import stock_t_profile as STP
    from t import t_range as TR
    c6 = str(code)[-6:]
    full = STP._snaps(c6) and (
        c6 if str(code).startswith(('sh', 'sz', 'bj')) else
        ('sh' if c6[0] in '569' else ('bj' if c6[0] in '48' else 'sz')) + c6)
    snaps = STP._snaps(full)
    if len(snaps) < 25:
        return {}
    asof = str(snaps[-1].get('date') or '')
    close = float(snaps[-1].get('close') or 0)
    if close <= 0:
        return {}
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


def refresh(codes=None, force=False, after_close_only=True):
    """收盘后批量重算；as_of 未推进则跳过（守护2分钟轮询几乎零开销）。"""
    hhmm = time.strftime('%H%M')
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


def main():
    ap = argparse.ArgumentParser(description='做T参数系统自算（收盘后重算）')
    ap.add_argument('codes', nargs='*', help='6位代码，留空=全部档案+持仓')
    ap.add_argument('--force', action='store_true', help='盘中强制重算')
    ap.add_argument('--json', action='store_true')
    a = ap.parse_args()
    upd = refresh(a.codes or None, force=a.force, after_close_only=not a.force)
    if a.json:
        print(json.dumps({k: v for k, v in upd.items()}, ensure_ascii=False, indent=1))
        return
    for c, v in upd.items():
        print('[系统自算] %s as_of=%s %s' % (c, v['as_of'], v['basis']))
    if not upd:
        print('[系统自算] 无更新（as_of 未推进或未到 15:00）')


if __name__ == '__main__':
    main()
