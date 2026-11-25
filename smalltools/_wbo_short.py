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
import os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
from _wave_main_battle import is_buy as _mb_buy, is_sell as _mb_sell, mark as _mb_mark
from _wave_system_bt import build_turn_maps
from _resonance_pool import pool_codes


def scan_short(store, asof=None, max_items=5, lookback_days=3, main_board=True):
    """短线主战场扫描：从股池四页候选里挑近 lookback_days 日出现买点的票。

    返回 [(dict item)]，字段与 usecase_screen 的订单 item 对齐：
      code/name/score/reason/extra/limit_up
    """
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
        last = snaps[-1]
        c.append({
            'code': code, 'name': item.get('name') or code,
            'score': 80 if mark.get('scheme') == 'C' else (70 if mark.get('scheme') == 'B' else 60),
            'reason': 'WBO主战场买(%s) %s %s' % (
                mark.get('scheme', 'A'), snaps[hit]['date'], mark.get('flag', '')),
            'extra': {
                'wbo_scheme': mark.get('scheme'), 'wbo_flag': mark.get('flag'),
                'wbo_signal_date': snaps[hit]['date'], 'pool_source': source,
            },
            'limit_up': False,
        })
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


if __name__ == '__main__':
    from _kline_store import load_store
    st = load_store()
    rows = scan_short(st)
    print('WBO 短线候选 %d 只' % len(rows))
    for r in rows:
        print(' ', r['code'], r['name'], r['score'], r['reason'])
