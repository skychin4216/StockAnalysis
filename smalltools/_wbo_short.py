# -*- coding: utf-8 -*-
"""WBO 短线选股（Wave + BB + OBV 波谷共振，2026-11-26 用户定稿）。

用户口径：
- 短线删除三态，只保留主战场：波谷 + BB/OBV 谷拐上买，波峰 + BB/OBV 峰拐下卖。
- 让短线选股调用埋伏（股池四页候选），满足条件直接生成订单。
- 中长线保持三态/四相不变。

本模块是 PC 单一事实源，APK 端 WaveMainBattleNode.kt 镜像同判据。
名字 WBO = Wave-BB-OBV Confluence（浪底三合）。

买点：近 3 日内出现 [底分型/缠论谷 或 ZigZag5% 转折] + BB/OBV 谷拐上 + 可选动态连跌
卖点：波峰形态 + BB/OBV 峰拐下 → 清仓
"""
from __future__ import print_function
import os, sys, json, statistics

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
from _wave_main_battle import is_buy as _mb_buy, is_sell as _mb_sell, mark as _mb_mark
from _wave_system_bt import build_turn_maps
from _resonance_pool import pool_codes


def _mid_ma_bull(snaps, i):
    """中军：MA5>MA10>MA20（趋势多头）。"""
    if i < 20:
        return False
    c = [float(s['close']) for s in snaps[:i+1]]
    return sum(c[-5:])/5 > sum(c[-10:])/10 > sum(c[-20:])/20


def _obv_not_down(snaps, i, n=5):
    """OBV 近 n 日不拐头向下（用户硬口径）。"""
    if i < n:
        return False
    obv, seq = 0.0, []
    for k in range(i-n+1, i+1):
        if k <= 0:
            break
        pc, cc = float(snaps[k-1]['close']), float(snaps[k]['close'])
        v = float(snaps[k].get('volume') or 0)
        if cc > pc:
            obv += v
        elif cc < pc:
            obv -= v
        seq.append(obv)
    return len(seq) >= n and seq[-1] >= seq[0]


def _amp_ge3(snaps, i, thr=3.0):
    """振幅>=3%（消融回测最优单因子）。"""
    if i < 20:
        return False
    amps = []
    for k in range(i-19, i+1):
        if k <= 0:
            continue
        pc = float(snaps[k-1]['close'])
        if pc > 0:
            amps.append((float(snaps[k]['high']) - float(snaps[k]['low'])) / pc * 100)
    return statistics.median(amps) >= thr if amps else False


def scan_short(store, asof=None, max_items=5, lookback_days=3, main_board=True):
    """短线主战场扫描：从股池四页候选里挑近 lookback_days 日出现买点的票。

    返回 [(dict item)]，字段与 usecase_screen 的订单 item 对齐：
      code/name/score/reason/extra/limit_up
    """
    # 2026-11-26 用户任务6：共振埋伏信号接入短线加权
    # 近期回溯 n=9 D+1~D+5 胜率100%/均+14.85%（样本小，仅作加分不当硬门槛）
    resonance_bonus = {}
    try:
        _rp = os.path.join(ROOT, 'data', '_resonance_ambush.json')
        _rd = json.load(open(_rp, encoding='utf-8'))
        for _grp in (_rd.get('groups') or []):
            for _it in (_grp.get('items') or _grp.get('hits') or []):
                _code = _it.get('code') or ''
                if _code:
                    resonance_bonus[_code] = resonance_bonus.get(_code, 0) + 20
    except Exception:
        pass
    c = []
    for code, source in pool_codes(store):
        item = store.get(code) or {}
        if code.startswith(('sh000', 'sz399')):
            continue
        if main_board:
            from _resonance_executor import is_main_board
            if not is_main_board(code):
                continue
        snaps = [s for s in (item.get('snaps') or [])
                 if s.get('close') and (asof is None or s.get('date', '') <= asof)]
        if len(snaps) < 90:
            continue
        # 近 N 日内任意一天出现主战场买点（不是只看末根）
        hit = None
        mark = {}
        for k in range(1, lookback_days + 1):
            i = len(snaps) - k
            if i < 30:
                break
            if _mb_buy(snaps, i):
                hit = i
                mark = _mb_mark(snaps, i)
                break
        if hit is None:
            continue
        # 2026-11-28 方法论修正（§120）：WBO 买点本身已含 OBV谷拐上（build_turn_maps），
        # 「MA多头」「OBV近5日不下降」与谷拐互斥（重叠仅3.6%/17.6%），必须移除。
        # 只保留经全池验证的【正向补充】振幅>=3%（重叠65.7%，均值+0.394pp/胜率+0.81pp）。
        # WBO_AMP_FILTER=0 可关闭作对照
        if str(os.environ.get('WBO_AMP_FILTER', '1')).strip().lower() not in ('0', 'off', 'false', 'no'):
            if not _amp_ge3(snaps, hit):
                continue
        last = snaps[-1]
        _bonus = resonance_bonus.get(code, 0)
        # 2026-11-28 §122：pos60<=-30% 深跌强加分（全池 +3.332%/胜63.84%/盈亏比1.16），
        # -30~-15% 半吊子区间降权（盈亏比仅1.02、亏本率28.3%）。
        _hi60 = max(float(x.get('high') or 0) for x in snaps[max(0, hit-59):hit+1])
        _pos = (float(snaps[hit]['close']) / _hi60 - 1) if _hi60 else 0
        _deep_bonus = 0
        _pos_note = ''
        if _pos <= -0.30:
            _deep_bonus = 12; _pos_note = ' +深跌优先(pos60%.0f%%)' % (_pos*100)
        elif _pos <= -0.15:
            _deep_bonus = -5; _pos_note = ' ⚠半吊子下跌(pos60%.0f%%)' % (_pos*100)
        # 2026-11-29 §126：详情页信号共振≥3 加分（全池四档正向 +0.22pp均值/+1.7pp胜率，
        # 重叠36.9%不互斥）。用 state_of_snaps 末根买共振档（与 APK TechChartKit 同口径）。
        # 不删票、只加分+排序优先（历史教训：filter 删票伤 top3/5 覆盖）。
        # WBO_RES_GATE=0 可关闭作对照
        _res_bonus, _res_note = 0, ''
        if str(os.environ.get('WBO_RES_GATE', '1')).strip().lower() not in ('0', 'off', 'false', 'no'):
            try:
                from _resonance_gate import state_of_snaps as _state_of
                _st = _state_of(snaps[:hit+1], min_strong=3, fresh=10)
                if _st and _st.get('buy_strength', 0) >= 3 and _st.get('active_buy'):
                    _res_bonus = 8
                    _res_note = ' +共振%d' % _st['buy_strength']
            except Exception:
                pass
        # 2026-11-29 §126：市场分档补充（熊市KDJ超卖/已涨缩量，震荡已涨缩量+波峰，牛市不加）
        # WBO_REGIME_BOOST=0 可关闭
        _rg_bonus, _rg_note, _rg = 0, '', ''
        if str(os.environ.get('WBO_REGIME_BOOST', '1')).strip().lower() not in ('0', 'off', 'false', 'no'):
            try:
                from _market_regime_boost import regime_boost as _rg_fn
                _mkt = [x for x in (store.get('sh000001', {}).get('snaps') or [])
                        if str(x.get('date') or '') <= str(last.get('date') or '')]
                _rb, _rn, _rg = _rg_fn(snaps, hit, _mkt)
                _rg_bonus = _rb
                _rg_note = (' +' + _rn) if _rn else ''
            except Exception:
                pass
        c.append({
            'code': code, 'name': item.get('name') or code,
            'score': (80 if mark.get('scheme') == 'C' else (70 if mark.get('scheme') == 'B' else 60))
                     + _bonus + _deep_bonus + _res_bonus + _rg_bonus,
            'reason': 'WBO主战场买(%s) %s %s%s%s%s%s' % (
                mark.get('scheme', 'A'), snaps[hit]['date'], mark.get('flag', ''),
                ' +共振埋伏' if _bonus else '', _pos_note, _res_note, _rg_note),
            'extra': {
                'wbo_scheme': mark.get('scheme'), 'wbo_flag': mark.get('flag'),
                'wbo_signal_date': snaps[hit]['date'], 'pool_source': source,
                'resonance_bonus': _bonus, 'pos60': round(_pos*100, 1), 'deep_bonus': _deep_bonus,
                'res_strong': _res_bonus > 0, 'res_bonus': _res_bonus,
                'regime': _rg, 'regime_bonus': _rg_bonus,
            },
            'limit_up': False,
        })
    c.sort(key=lambda x: (-x['score'], x['code']))
    # 2026-11-26 用户任务1：龙头+WBO+六维 接入短线（回测 L3 18笔 胜77.8%/均+13.54%）
    # 从用户点名龙头池里找「近3日涨停 + WBO买 + 六维买」的票，加 🐲龙头 特殊标记
    try:
        from _resonance_pool import USER_LEADERS
        from _wave_point6 import compute_all as _P6c, buy_point as _P6b
        for _lc, _ln in USER_LEADERS.items():
            # 2026-11-26 P1修：跟随main_board开关（机器人sz300024是创业板要排除）
            if main_board:
                try:
                    from _resonance_executor import is_main_board
                    if not is_main_board(_lc): continue
                except Exception:
                    pass
            _sn = [s for s in (store.get(_lc, {}).get('snaps') or [])
                   if s.get('close') and (asof is None or s.get('date','') <= asof)]
            if len(_sn) < 90: continue
            _cl = [float(s['close']) for s in _sn]
            _i = len(_sn) - 1
            # 近3日涨停?
            _lu = any(_cl[k]/_cl[k-1]-1 >= 0.095 for k in range(max(1,_i-2), _i+1))
            if not _lu: continue
            _wbo = any(_mb_buy(_sn, k) for k in range(max(0,_i-2), _i+1))
            if not _wbo: continue
            _ind = _P6c(_sn)
            _six = bool(_P6b(_sn, _i, ind=_ind).get('ok')) if _ind else False
            if not _six: continue
            c.append({
                'code': _lc, 'name': _ln, 'score': 95,
                'reason': '🐲龙头·WBO+六维 TripleConfluence（回测胜77.8%）',
                'extra': {'wbo_scheme': 'LEADER_L3', 'main_flag': '🐲龙头L3',
                          'buy_type': '龙头+WBO+六维', 'win_backtest': 77.8},
                'limit_up': True,
            })
    except Exception:
        pass
    c.sort(key=lambda x: (-x['score'], x['code']))
    return c[:max_items]


def sell_check(store, code, asof=None):
    """卖出检查：波峰 + BB/OBV 峰拐下 → 清仓。"""
    item = store.get(code) or {}
    snaps = [s for s in (item.get('snaps') or [])
             if s.get('close') and (asof is None or s.get('date', '') <= asof)]
    if len(snaps) < 90:
        return False, ''
    if _mb_sell(snaps):
        return True, 'WBO主战场卖：波峰+BB/OBV峰拐下→清仓'
    return False, ''


# ── DAG 节点（XML 注册用，2026-11-26）─────────────────────────────
def _n_wbo_load(ctx, node, inputs):
    """加载股池四页 + K线（store 从 ctx 或全局取）。"""
    store = getattr(ctx, 'store', None) or getattr(ctx, 'cache', None)
    if not store:
        try:
            from _kline_store import load_store
            store = load_store()
        except Exception:
            store = {}
    cfg = getattr(node, 'config', {}) or {}
    return {'store': store, 'lookback': int(cfg.get('lookbackDays') or 3),
            'main_board': str(cfg.get('mainBoardOnly', 'true')).lower() != 'false'}


def _n_wbo_scan(ctx, node, inputs):
    src = inputs.get('wbo_load') if isinstance(inputs, dict) else None
    if not src:
        src = {'store': {}, 'lookback': 3, 'main_board': True}
    cfg = getattr(node, 'config', {}) or {}
    rows = scan_short(src.get('store') or {}, lookback_days=int(cfg.get('lookbackDays') or src.get('lookback') or 3),
                      max_items=int(cfg.get('maxItems') or 5), main_board=src.get('main_board', True))
    return {'picks': rows, 'count': len(rows)}


def _n_wbo_output(ctx, node, inputs):
    src = inputs.get('wbo_scan') if isinstance(inputs, dict) else None
    picks = (src or {}).get('picks') or []
    # 转成 usecase_pipeline 通用 orders 结构（secid/score/reason）
    orders = [{'secid': p['code'], 'score': p['score'],
               'reason': p['reason'], 'extra': p.get('extra') or {}} for p in picks]
    # 2026-11-28 修回测口径：把 WBO 候选提升到顶层 ctx.orders（=选到就下单）。
    # 之前只 return dict 不写 ctx.orders → RunResult.orders 为空 → 短线回测 n=0/假亏损。
    try:
        ctx.orders = orders
    except Exception:
        pass
    return {'orders': orders, 'rows': [(p['code'], p['name'], p['score']) for p in picks]}


if __name__ == '__main__':
    from _kline_store import load_store
    st = load_store()
    rows = scan_short(st)
    print('WBO 短线候选 %d 只' % len(rows))
    for r in rows:
        print(' ', r['code'], r['name'], r['score'], r['reason'])
