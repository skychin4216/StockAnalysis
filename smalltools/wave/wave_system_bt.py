# -*- coding: utf-8 -*-
"""波浪系统回测（2026-11-25 用户定稿口径）—— 六维 × 共振 × 波浪 三者叠加。

用户定稿：
1) 波谷走向 = 相邻波谷回归斜率：UP 斜率>+0.5% / DOWN <-0.5% / 其余 FLAT
2) 向下波谷：卖出必须清仓或只留一手（不做 T 留仓）
3) 六维打分保留（OBV 波谷 + MACD 绿柱缩短 硬条件，历史准确率高）
4) BB/OBV 谷拐上买入、峰拐下卖出 = 必选的买卖触发（像扫描股票池找高低点）
5) 其它共振（MAOBV/MABB/KDJ/MACD/量/资金）作加分项
6) 指数口径：上证为总基准 + 板块指数（科创=上证+科创50 / 创业=上证+创业板 / 深主板=上证+深证）

策略对比（同数据/成本0.3%/ATR出场）：
  B0 任意日买（基线）
  B1 BB/OBV谷拐上买（仅拐头硬条件）
  B2 波谷抬高UP + 六维 + 谷拐上
  B3 波谷平移FLAT + 谷拐上（瑞芯微箱体）
  B4 波谷下移DOWN + 谷拐上（反弹波段，卖出清仓）
  B5 波谷抬高UP + 六维 + 谷拐上 + 共振>=3
  B6 B5 + 指数双闸（上证总基准 + 板块指数）
  B7 波谷下移DOWN + 谷拐上 + 六维（向下也叠加六维验证）
  B8 B2但卖出用BB/OBV峰拐下（用户要求的高点卖出）

输出 data/_stats/wave_system_bt.json
"""
from __future__ import print_function
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
import argparse, json, os, sys, statistics

HERE = TOOLS
sys.path.insert(0, HERE)
ROOT = os.path.dirname(HERE)
from kline import kline_store as K 
from wave import wave_trough_bt as WT 
from wave.wave_point6 import compute_all as P6_compute, buy_point as P6_buy

OUT = os.path.join(ROOT, 'data', '_stats', 'wave_system_bt.json')
COST = 0.3
POLICIES = ('B0_base', 'B1_turn', 'B2_up6d', 'B3_flat', 'B4_down',
            'B5_up6d_res', 'B6_up6d_res_idx', 'B7_down6d', 'B8_up6d_peak',
            'B9_down_peak', 'B10_up6d_only', 'B11_flat_peak', 'B12_down_peak_res')


def sma(v, n):
    if len(v) < n: return None
    return float(sum(v[-n:])) / n


def ma_of(code):
    b = code[-6:]
    if b.startswith('688'): return 'kcb'
    if b.startswith(('300', '301')): return 'cyb'
    if b.startswith(('8', '4')): return 'bj'
    if b.startswith('6'): return 'sh'
    return 'sz'


IDX_OF = {'sh': 'sh000001', 'sz': 'sz399001', 'cyb': 'sz399006',
          'kcb': 'sh000688', 'bj': 'bj899050'}


def index_dev(store, market, idx_snaps_cache, date):
    """截至 date 的对应指数距 MA20%（只用 date 之前数据）。总基准单独取。"""
    code = IDX_OF.get(market)
    if not code: return None, None
    sn = idx_snaps_cache.get(code) or []
    bars = [s for s in sn if s.get('date', '') <= date and s.get('close')]
    if len(bars) < 22: return None, None
    close = float(bars[-1]['close'])
    ma20 = sum(float(b['close']) for b in bars[-20:]) / 20.0
    dev = (close / ma20 - 1) * 100 if ma20 > 0 else None
    # 总基准=上证
    sh_bars = [s for s in (idx_snaps_cache.get('sh000001') or [])
               if s.get('date', '') <= date and s.get('close')]
    sh_dev = None
    if len(sh_bars) >= 22:
        shc = float(sh_bars[-1]['close'])
        shma = sum(float(b['close']) for b in sh_bars[-20:]) / 20.0
        sh_dev = (shc / shma - 1) * 100 if shma > 0 else None
    return dev, sh_dev


def index_gate(market, dev, sh_dev):
    """指数双闸：上证为总基准（不深跌>10%）+ 板块指数方向。"""
    if sh_dev is not None and sh_dev < -10.0:
        return False
    if dev is None:
        return market == 'sh'   # 无板块指数时仅上证票放行
    if market == 'sh':
        return dev >= -8.0
    if market in ('cyb', 'kcb'):
        return dev >= -10.0     # 创业/科创深跌超过10%不做
    if market == 'sz':
        return dev >= -12.0
    return True


def build_turn_maps(snaps):
    """BB/OBV 谷拐上买 / 峰拐下卖（像扫描股票池）。返回 (buy_set, sell_set)。"""
    c = [float(s.get('close') or 0) for s in snaps]
    v = [float(s.get('volume') or 0) for s in snaps]
    n = len(c)
    buy, sell = set(), set()
    obv = [0.0] * n
    for t in range(1, n):
        obv[t] = obv[t - 1] + (v[t] if c[t] > c[t - 1] else (-v[t] if c[t] < c[t - 1] else 0))
    # %B 序列
    pb = [None] * n
    for t in range(19, n):
        w = c[t - 19:t + 1]
        m = sum(w) / 20.0
        sd = (sum((x - m) ** 2 for x in w) / 20.0) ** 0.5
        if sd > 1e-9:
            pb[t] = (c[t] - (m - 2 * sd)) / (4 * sd) * 100.0
    # 2026-11-26 P0修：原来 range(22,n-1) 漏末根 → 生产 is_buy(末根) 永远 False
    for t in range(22, n):
        # 谷拐上：前一低点，今日抬升，且位置在低位
        win = [x for x in pb[max(0, t - 6):t + 1] if x is not None]
        if pb[t - 1] is not None and pb[t] is not None and win:
            if pb[t - 2] is not None and pb[t - 1] <= min(win) and pb[t] > pb[t - 1] and pb[t] <= 35:
                buy.add(t)
            # 峰拐下
            if pb[t - 2] is not None and pb[t - 1] >= max(win) and pb[t] < pb[t - 1] and pb[t] >= 65:
                sell.add(t)
        if obv[t - 1] <= min(obv[max(0, t - 6):t + 1]) and obv[t] > obv[t - 1] and obv[t] < sum(obv[t - 19:t + 1]) / 20.0:
            buy.add(t)
        if obv[t - 1] >= max(obv[max(0, t - 6):t + 1]) and obv[t] < obv[t - 1] and obv[t] > sum(obv[t - 19:t + 1]) / 20.0:
            sell.add(t)
    return buy, sell


def run_policy(snaps, code, policy, min_sig, buy_map, sell_map, ts, low,
               ind, sh_snaps, reg_snaps):
    c = [float(s.get('close') or 0) for s in snaps]
    h = [float(s.get('high') or 0) for s in snaps]
    op = [float(s.get('open') or 0) for s in snaps]
    n = len(c)
    if n < 150: return []
    atr = [0.0] * n
    for i in range(14, n):
        atr[i] = sum(h[k] - low[k] for k in range(i - 13, i + 1)) / 14.0
    buy_t, sell_t = build_turn_maps(snaps)
    idx_cache = {'sh000001': sh_snaps, IDX_OF.get(ma_of(code), ''): reg_snaps}
    out = []
    i = 60
    while i < n - WT.MAX_HOLD - 2:
        direction = WT.trough_direction(ts, low, i)
        r = WT.resonance_at(buy_map, sell_map, i, min_sig)
        s6 = P6_buy(snaps, i, ind=ind)
        six_ok = bool(s6.get('ok'))
        turn_buy = i in buy_t
        # 各策略条件
        ok = False
        if policy == 'B0_base':
            ok = True
        elif policy == 'B1_turn':
            ok = turn_buy
        elif policy == 'B2_up6d':
            ok = direction == 'UP' and six_ok and turn_buy
        elif policy == 'B3_flat':
            ok = direction == 'FLAT' and turn_buy
        elif policy == 'B4_down':
            ok = direction == 'DOWN' and turn_buy
        elif policy == 'B5_up6d_res':
            ok = direction == 'UP' and six_ok and turn_buy and r >= min_sig
        elif policy == 'B6_up6d_res_idx':
            ok = direction == 'UP' and six_ok and turn_buy and r >= min_sig
            if ok:
                dt = snaps[i].get('date', '')
                dev, sh_dev = index_dev(None, ma_of(code), idx_cache, dt)
                ok = index_gate(ma_of(code), dev, sh_dev)
        elif policy == 'B7_down6d':
            ok = direction == 'DOWN' and six_ok and turn_buy
        elif policy == 'B8_up6d_peak':
            ok = direction == 'UP' and six_ok and turn_buy
        elif policy == 'B9_down_peak':
            ok = direction == 'DOWN' and turn_buy
        elif policy == 'B10_up6d_only':
            ok = direction == 'UP' and six_ok
        elif policy == 'B11_flat_peak':
            ok = direction == 'FLAT' and turn_buy
        elif policy == 'B12_down_peak_res':
            ok = direction == 'DOWN' and turn_buy and r >= 3
        if not ok or i + 1 >= n:
            i += 1
            continue
        entry_px = op[i + 1] if op[i + 1] > 0 else c[i]
        if entry_px <= 0:
            i += 1; continue
        # 出场：B8 用峰拐下卖（若出现），其余 ATR
        if policy in ('B8_up6d_peak', 'B9_down_peak', 'B11_flat_peak', 'B12_down_peak_res'):
            exit_i = next((k for k in range(i + 2, min(i + 1 + WT.MAX_HOLD, n)) if k in sell_t), None)
            if exit_i:
                pnl = (c[exit_i] / entry_px - 1) * 100
                d = exit_i - i - 1
            else:
                pnl, d = WT.atr_exit(c, atr, i + 1, entry_px)
        else:
            pnl, d = WT.atr_exit(c, atr, i + 1, entry_px)
        out.append((pnl - COST, d, {'dir': direction, 'res': r, 'six': int(s6.get('score') or 0)}))
        i = i + 1 + d + 1
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--min-sig', type=int, default=2)
    ap.add_argument('--since', default='2018-01-01')
    a = ap.parse_args()
    store = K.load_store()
    codes = [k for k in store if not k.startswith(('sh000', 'sz399', 'bj899'))]
    if a.limit:
        codes = codes[:a.limit]
    print('波浪系统回测：%d 只票，策略 %s' % (len(codes), '/'.join(POLICIES)))
    agg = {p: [] for p in POLICIES}
    done = 0
    sh_snaps = list(store.get('sh000001', {}).get('snaps') or [])
    reg_snaps = {}
    for key in ('sz399001', 'sz399006', 'sh000688', 'bj899050'):
        reg_snaps[key] = list(store.get(key, {}).get('snaps') or [])
    for code in codes:
        snaps = [s for s in (store.get(code, {}).get('snaps') or [])
                 if s.get('close') and s.get('date', '') >= a.since]
        if len(snaps) < 200:
            continue
        done += 1
        buy_map, sell_map = WT.resonance_maps(snaps)
        h = [float(s.get('high') or 0) for s in snaps]
        l = [float(s.get('low') or 0) for s in snaps]
        ts = WT.troughs(h, l, [float(s.get('close') or 0) for s in snaps])
        ind = P6_compute(snaps)
        if not ind:
            continue
        market = ma_of(code)
        idx_key = IDX_OF.get(market, '')
        reg = reg_snaps.get(idx_key, [])
        for pol in POLICIES:
            agg[pol] += run_policy(snaps, code, pol, a.min_sig, buy_map, sell_map,
                                   ts, l, ind, sh_snaps, reg)
        if done % 100 == 0:
            print('  ...%d 只' % done)
    res = {p: WT.stat(agg[p]) for p in POLICIES}
    meta = {'stocks': done, 'since': a.since, 'min_sig': a.min_sig,
            'cost': COST, 'max_hold': WT.MAX_HOLD,
            'note': '六维(OBV+MACD硬)+波浪(回归斜率>0.5%)+共振(BB/OBV谷拐上必选,其它加分)+指数双闸。'}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'meta': meta, 'strategies': res}, open(OUT, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=2)
    print('\n%-18s %6s %7s %8s %6s' % ('策略', '笔数', '胜率', '均值', '盈亏比'))
    for p in POLICIES:
        s = res[p]
        print('%-18s %6d %6.1f%% %+7.2f%% %6.2f' % (
            p, s.get('n', 0), s.get('win', 0), s.get('avg', 0), s.get('pl', 0)))
    print('\n落盘', OUT)


if __name__ == '__main__':
    main()
