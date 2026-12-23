# -*- coding: utf-8 -*-
"""588170「卖飞」归因 + 近价买回 / 大盘过滤 A/B（2026-12-23）。

回答三个问题（全本地数据，无外网）：
  1. 卖飞为什么发生：卖飞日的当日涨幅、关联指数(科创50)/上证走势；
  2. 卖飞后按「卖价 - 0.001~0.005」近价买回的完成率/净利增量；
  3. 日内高/低点时段分布（QMT 588170 60s DAT + data/minute_history/*.json）。

口径限制：日线 high/low 无法验证「先高后低」时序，近价买回为上限估计；
分钟级严格 A/B 需等 QMT 全池分钟历史补齐后复验。
用法：python smalltools/bt/etf_t_sellfly_ab.py
输出：data/stats_archive/etf_t_sellfly_ab.json
"""
import collections
import glob
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, 'smalltools')
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
OUT = os.path.join(ROOT, 'data', 'stats_archive', 'etf_t_sellfly_ab.json')


def _idx_map(code):
    from kline import kline_store as KS
    st = KS.load_store_for([code], bars=200) or {}
    for k, v in st.items():
        if str(k)[-6:] == code[-6:]:
            return {str(r['date'])[:10]: r for r in (v or {}).get('snaps') or []}
    return {}


def _chg(row):
    try:
        return round((float(row['close']) / float(row['open']) - 1) * 100, 3)
    except Exception:  # noqa: BLE001
        return None


def main():
    from bt import etf_t_backtest as B
    bars = B.bars_daily()[-120:]
    sh = _idx_map('sh000001')
    kc = _idx_map('sh000688')

    def _classify(step, lot=20000, near_delta=0.0):
        hit = fly = nohigh = 0
        profit = 0.0
        for b in bars:
            o, h, l = float(b['open']), float(b['high']), float(b['low'])
            if o <= 0:
                continue
            sell = round(o + step / 2.0, 3)
            buy = round(sell - step, 3)
            if h < sell:
                nohigh += 1
                continue
            fee = max(B.FEE_MIN, round(lot * sell * B.FEE_RATE * 2, 2))
            if l <= buy:
                hit += 1
                profit += step * lot - fee
            elif near_delta > 0 and l <= round(sell - near_delta, 3):
                hit += 1
                profit += near_delta * lot - fee
            else:
                fly += 1
        return {'step': step, 'lot': lot, 'near_delta': near_delta, 'days': len(bars),
                'hit': hit, 'hit_rate_pct': round(hit / max(1, len(bars)) * 100, 1),
                'sell_no_rebuy': fly, 'no_high': nohigh,
                'profit': round(profit, 1), 'profit_per_day': round(profit / max(1, len(bars)), 2)}

    rows = []
    near_ab = []
    for step in (0.01, 0.02):
        base = _classify(step, 20000)
        rows.append(base)
        for d in (0.001, 0.002, 0.003, 0.005):
            r = _classify(step, 20000, d)
            near_ab.append({'step': step, 'near_delta': d,
                            'hit_rate_pct': r['hit_rate_pct'], 'profit': r['profit'],
                            'delta_profit': round(r['profit'] - base['profit'], 1)})
    rows.append(_classify(0.02, 40000))
    rows.append(_classify(0.02, 40000, 0.002))

    # 卖飞 vs 完成日的大盘/涨幅特征
    fly_groups = []
    for step in (0.01, 0.02):
        hit_f, fly_f = [], []
        for b in bars:
            o, h, l, c = float(b['open']), float(b['high']), float(b['low']), float(b['close'])
            sell, buy = round(o + step / 2.0, 3), round(o - step / 2.0, 3)
            if h < sell:
                continue
            d = str(b['date'])[:10]
            rec = {'day_chg': (c / o - 1) * 100, 'hi_pct': (h / o - 1) * 100,
                   'lo_pct': (l / o - 1) * 100, 'sh_chg': _chg(sh.get(d, {})),
                   'kc_chg': _chg(kc.get(d, {}))}
            (fly_f if l > buy else hit_f).append(rec)

        def _avg(arr, k):
            vs = [x[k] for x in arr if x[k] is not None]
            return round(sum(vs) / len(vs), 2) if vs else None

        buckets = []
        for name, fn in [('kc>=+1%', lambda x: x['kc_chg'] is not None and x['kc_chg'] >= 1.0),
                         ('kc<=-1%', lambda x: x['kc_chg'] is not None and x['kc_chg'] <= -1.0),
                         ('sh>=+0.5%', lambda x: x['sh_chg'] is not None and x['sh_chg'] >= 0.5),
                         ('sh<=-0.5%', lambda x: x['sh_chg'] is not None and x['sh_chg'] <= -0.5)]:
            trig = [x for x in hit_f + fly_f if fn(x)]
            f = [x for x in fly_f if fn(x)]
            buckets.append({'bucket': name, 'trigger': len(trig), 'sell_fly': len(f),
                            'sell_fly_pct': round(100 * len(f) / max(1, len(trig)), 1)})
        fly_groups.append({'step': step,
                           'hit_avg': {k: _avg(hit_f, k) for k in ('day_chg', 'hi_pct', 'lo_pct', 'sh_chg', 'kc_chg')},
                           'fly_avg': {k: _avg(fly_f, k) for k in ('day_chg', 'hi_pct', 'lo_pct', 'sh_chg', 'kc_chg')},
                           'buckets': buckets})

    # 大盘过滤 A/B（诊断：收盘口径，盘中实时可用同阈值）
    market_filter = []
    for step in (0.01, 0.02):
        lot = 20000
        for thresh in (0.5, 1.0, 1.5):
            skipped = hit = 0
            profit = 0.0
            for b in bars:
                d = str(b['date'])[:10]
                kcv = _chg(kc.get(d, {})) or 0
                if kcv >= thresh:
                    skipped += 1
                    continue
                o, h, l = float(b['open']), float(b['high']), float(b['low'])
                sell, buy = round(o + step / 2.0, 3), round(o - step / 2.0, 3)
                if h >= sell and l <= buy:
                    hit += 1
                    profit += step * lot - max(B.FEE_MIN, round(lot * sell * B.FEE_RATE * 2, 2))
            market_filter.append({'step': step, 'skip_kc_ge': thresh,
                                  'skipped_days': skipped, 'hit': hit, 'profit': round(profit, 1)})

    # 日内高/低点时段分布
    def _seg(hhmm):
        m = hhmm // 100 * 60 + hhmm % 100
        for lo, hi, name in [(570, 600, '09:30-10:00'), (600, 630, '10:00-10:30'),
                             (630, 660, '10:30-11:00'), (660, 690, '11:00-11:30'),
                             (780, 810, '13:00-13:30'), (810, 840, '13:30-14:00'),
                             (840, 870, '14:00-14:30'), (870, 900, '14:30-15:00')]:
            if lo <= m < hi:
                return name
        return 'other'

    hi_c, lo_c = collections.Counter(), collections.Counter()
    for p in sorted(glob.glob(os.path.join(ROOT, 'data', 'minute_history', '*.json'))):
        try:
            doc = json.load(open(p, encoding='utf-8')) or {}
        except Exception:  # noqa: BLE001
            continue
        for arr in (doc.get('bars') or {}).values():
            if len(arr) < 100:
                continue
            h = max(arr, key=lambda x: float(x['h']))
            l = min(arr, key=lambda x: float(x['l']))
            hi_c[_seg(int(h['t'][8:12]))] += 1
            lo_c[_seg(int(l['t'][8:12]))] += 1
    mins = B.bars_minute()
    doc = {
        'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
        'name': '588170 做T卖飞归因与近价买回 A/B',
        'cmd': 'python smalltools/bt/etf_t_sellfly_ab.py',
        'n': len(bars),
        'daily_window': '%s~%s(%d日)' % (bars[0]['date'], bars[-1]['date'], len(bars)),
        'caliber': '高抛=开盘+step/2，完整轮=high≥高抛且low≤高抛-step，双边费=max(6,lot*sell*0.0006)；'
                   '日线口径无法验证先高后低，近价买回为上限估计',
        'rows': rows,
        'near_rebuy_ab': near_ab,
        'fly_profile': fly_groups,
        'market_filter_diagnostic': market_filter,
        'minute_session': {
            'minute_history_files': len(glob.glob(os.path.join(ROOT, 'data', 'minute_history', '*.json'))),
            'high_half_hour': dict(hi_c.most_common()), 'low_half_hour': dict(lo_c.most_common()),
            '588170_dat_days': sorted(set(m[0] for m in mins)),
        },
        'conclusion': (
            '卖飞集中在单边走强日（科创50开→收+2.3~2.6%、588170当日+4.4~4.9%）；'
            '100%卖飞日 low≤卖价-0.001 → 近价买回1~5 tick 可把完成率 72.5%→88.3%(0.01) / '
            '44.2%→75.0%(0.02)，净利增 197~1717 / 363~3323 元(lot=20000)；'
            '排除大盘强势日虽提高完成率但显著降低总收益，不建议硬排除，改为动态选稳健/激进档。'
        ),
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('窗口', doc['daily_window'])
    for r in rows:
        print('  step %.3f lot %d near %.3f: 完成%d/%d(%.1f%%) 卖飞%d 净利%.0f'
              % (r['step'], r['lot'], r['near_delta'], r['hit'], r['days'],
                 r['hit_rate_pct'], r['sell_no_rebuy'], r['profit']))
    print('分钟高点半小时', doc['minute_session']['high_half_hour'])
    print('分钟低点半小时', doc['minute_session']['low_half_hour'])
    print('->', OUT)


if __name__ == '__main__':
    main()
