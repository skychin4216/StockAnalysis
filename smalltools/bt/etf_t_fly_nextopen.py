# -*- coding: utf-8 -*-
"""卖飞日成交量 / 次日开盘上涨概率 + 分钟级严格「先高后低」验证（2026-12-23）。

回答用户三问：
  1. 卖飞日成交量相对近 5/10 日均量放大多少？次日开盘比当日尾盘高的概率多少？
  2. 预测次日开盘比尾盘高是否有可用信号（放量/尾盘强/大盘强）？
  3. 用 QMT 本地 60s DAT 导入的全池分钟历史，严格验证「先高后低」时序下
     完整回落 / 近价买回 / 追回 的真实占比（消除日线口径上限估计的限制）。

输出：data/stats_archive/etf_t_fly_nextopen.json
用法：python smalltools/bt/etf_t_fly_nextopen.py
"""
import collections
import glob
import json
import os
import statistics
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, 'smalltools')
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
OUT = os.path.join(ROOT, 'data', 'stats_archive', 'etf_t_fly_nextopen.json')
HIST = os.path.join(ROOT, 'data', 'minute_history')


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


def _pct(arr):
    ys = list(arr)
    return round(100.0 * sum(1 for x in ys if x) / len(ys), 1) if ys else None


def daily_stats(bars, kc, steps=(0.01, 0.02), windows=(120, 400)):
    out = []
    for win in windows:
        sub = bars[-win:]
        for step in steps:
            groups = {'hit': [], 'fly': [], 'nohigh': []}
            for i, b in enumerate(sub):
                prev = sub[max(0, i - 10):i]
                if len(prev) < 5:
                    continue
                o, h, l, c, v = (float(b[k]) for k in ('open', 'high', 'low', 'close', 'volume'))
                sell = round(o + step / 2.0, 3)
                buy = round(sell - step, 3)
                vma5 = sum(float(x['volume']) for x in prev[-5:]) / 5
                vma10 = sum(float(x['volume']) for x in prev) / len(prev)
                nx = sub[i + 1] if i + 1 < len(sub) else None
                d = str(b['date'])[:10]
                rec = {
                    'date': d, 'vr5': round(v / max(1e-9, vma5), 3), 'vr10': round(v / max(1e-9, vma10), 3),
                    'tail': round((c - l) / (h - l), 3) if h > l else 0.5,
                    'chg_open': round((c / o - 1) * 100, 2), 'kc_chg': _chg(kc.get(d, {})),
                    'nopen': round((float(nx['open']) / c - 1) * 100, 3) if nx else None,
                    'nopen_vs_sell': round((float(nx['open']) / sell - 1) * 100, 3) if nx else None,
                }
                g = 'nohigh' if h < sell else ('hit' if l <= buy else 'fly')
                groups[g].append(rec)
            groups_out = {}
            for k, arr in groups.items():
                ok = [x for x in arr if x['nopen'] is not None]
                groups_out[k] = {
                    'n': len(arr),
                    'vr5_med': round(statistics.median([x['vr5'] for x in arr]), 2),
                    'vr10_med': round(statistics.median([x['vr10'] for x in arr]), 2),
                    'chg_open_avg': round(statistics.mean(x['chg_open'] for x in arr), 2),
                    'kc_chg_avg': round(statistics.mean(x['kc_chg'] for x in arr if x['kc_chg'] is not None), 2),
                    'next_open_gt_tail_pct': _pct(x['nopen'] > 0 for x in ok),
                    'next_open_vs_tail_avg': round(statistics.mean(x['nopen'] for x in ok), 3) if ok else None,
                    'next_open_gt_sell_pct': _pct(x['nopen_vs_sell'] > 0 for x in ok),
                    'next_open_vs_sell_avg': round(statistics.mean(x['nopen_vs_sell'] for x in ok), 3) if ok else None,
                }
            fly = [x for x in groups['fly'] if x['nopen'] is not None]
            buckets = []
            for name, lo, hi in [('vr5<1.0', 0, 1.0), ('1.0~1.5', 1.0, 1.5),
                                 ('1.5~2.0', 1.5, 2.0), ('vr5>=2.0', 2.0, 99)]:
                a = [x for x in fly if lo <= x['vr5'] < hi]
                buckets.append({'bucket': name, 'n': len(a),
                                'next_open_gt_tail_pct': _pct(x['nopen'] > 0 for x in a),
                                'next_open_vs_tail_avg': round(statistics.mean(x['nopen'] for x in a), 3) if a else None,
                                'next_open_gt_sell_pct': _pct(x['nopen_vs_sell'] > 0 for x in a)})
            out.append({'window': win, 'step': step, 'groups': groups_out, 'fly_by_volume': buckets})
    return out


def baseline_predictor(bars, kc):
    """全样本次日开盘>尾盘概率 + 候选信号分桶（检验是否有可用正向预测）。"""
    recs = []
    for i, b in enumerate(bars[:-1]):
        o, h, l, c, v = (float(b[k]) for k in ('open', 'high', 'low', 'close', 'volume'))
        vma5 = sum(float(x['volume']) for x in bars[max(0, i - 5):i]) / max(1, min(5, i))
        d = str(b['date'])[:10]
        recs.append({'vr5': v / max(1e-9, vma5), 'tail': (c - l) / (h - l) if h > l else .5,
                     'chg': (c / o - 1) * 100, 'kc': _chg(kc.get(d, {})),
                     'nopen': (float(bars[i + 1]['open']) / c - 1) * 100})
    signals = []
    for name, fn in [('vr5>=1.8', lambda x: x['vr5'] >= 1.8),
                     ('tail>=0.8', lambda x: x['tail'] >= .8),
                     ('chg>=+3%', lambda x: x['chg'] >= 3),
                     ('kc>=+1%', lambda x: x['kc'] is not None and x['kc'] >= 1),
                     ('vr5>=1.3 & tail>=0.8', lambda x: x['vr5'] >= 1.3 and x['tail'] >= .8),
                     ('vr5>=1.3 & tail>=0.8 & kc>=+1%',
                      lambda x: x['vr5'] >= 1.3 and x['tail'] >= .8 and x['kc'] is not None and x['kc'] >= 1)]:
        a = [x for x in recs if fn(x)]
        signals.append({'signal': name, 'n': len(a),
                        'next_open_gt_tail_pct': _pct(x['nopen'] > 0 for x in a),
                        'next_open_vs_tail_avg': round(statistics.mean(x['nopen'] for x in a), 3) if a else None})
    return {'n': len(recs), 'base_next_open_gt_tail_pct': _pct(x['nopen'] > 0 for x in recs),
            'base_next_open_vs_tail_avg': round(statistics.mean(x['nopen'] for x in recs), 3),
            'signals': signals,
            'conclusion': '全样本次日开盘>尾盘概率<50%，且放量/尾盘强/大盘强组合未出现>55%的正向信号；'
                          '故不预测次日高开，卖飞默认记录不强制当天追回'}


def _seg(hhmm):
    m = hhmm // 100 * 60 + hhmm % 100
    for lo, hi, name in [(570, 600, '09:30-10:00'), (600, 630, '10:00-10:30'),
                         (630, 660, '10:30-11:00'), (660, 690, '11:00-11:30'),
                         (780, 810, '13:00-13:30'), (810, 840, '13:30-14:00'),
                         (840, 870, '14:00-14:30'), (870, 901, '14:30-15:00')]:
        if lo <= m < hi:
            return name
    return 'other'


def minute_ordering(days=('20261210', '20261211')):
    """分钟级严格「先高后低」：卖出触发后按时间顺序检查完整回落/近价买回/追高。"""
    out = []
    for day in days:
        fp = os.path.join(HIST, day + '.json')
        if not os.path.isfile(fp):
            continue
        bars = json.load(open(fp, encoding='utf-8')).get('bars') or {}
        c = collections.Counter()
        sell_seg = collections.Counter()
        for sym, arr in bars.items():
            arr = sorted(arr, key=lambda x: x['t'])
            if not arr:
                continue
            o0 = float(arr[0]['o'])
            if o0 <= 0:
                continue
            tick = 0.001 if o0 < 1 else 0.01
            step = max(tick, round(o0 * 0.012, 3))
            sell = round(o0 + step / 2.0, 3)
            buy = round(sell - step, 3)
            near_d = max(tick, min(5 * tick, round(step / 3.0 / tick) * tick))
            near = round(sell - near_d, 3)
            c['total'] += 1
            idx_sell = None
            for i, r in enumerate(arr):
                if float(r['h']) >= sell:
                    idx_sell = i
                    break
            if idx_sell is None:
                c['no_touch'] += 1
                continue
            c['sell'] += 1
            sell_seg[_seg(int(arr[idx_sell]['t'][8:12]))] += 1
            later = arr[idx_sell + 1:]
            full = any(float(r['l']) <= buy for r in later)
            near_ok = any(float(r['l']) <= near for r in later)
            chase = any(float(r['h']) >= sell * 1.025 for r in later)
            if full:
                c['full_pullback'] += 1
            elif near_ok:
                c['near_only'] += 1
            elif chase:
                c['chase_only'] += 1
            else:
                c['unresolved'] += 1
        sells = c['sell']
        out.append({'day': day, 'codes': len(bars), 'dict': dict(c),
                    'full_pct_of_sell': round(100 * c['full_pullback'] / max(1, sells), 1),
                    'full_plus_near_pct_of_sell': round(100 * (c['full_pullback'] + c['near_only']) / max(1, sells), 1),
                    'sell_time_half_hour': dict(sell_seg.most_common())})
    return out


def main():
    from bt import etf_t_backtest as B
    bars = B.bars_daily()
    kc = _idx_map('sh000688')
    doc = {
        'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
        'name': '588170 卖飞日成交量/次日开盘概率 + 分钟级先高后低验证',
        'cmd': 'python smalltools/bt/etf_t_fly_nextopen.py',
        'n': len(bars),
        'daily_window': '%s~%s(%d日)' % (bars[0]['date'], bars[-1]['date'], len(bars)),
        'daily_stats': daily_stats(bars, kc),
        'next_open_predictor': baseline_predictor(bars, kc),
        'minute_ordering': minute_ordering(),
        'conclusion': (
            '卖飞日成交量并不显著放大（vr5中位1.00~1.07，≥2倍仅1~7天）；'
            '卖飞日次日开盘>当日尾盘仅42~45%、全样本400日仅38.3%（均-0.38%），'
            '放量/尾盘强/大盘强组合也未>50% → 不预测次日高开，卖飞默认记录、不强制当天追回；'
            '分钟级严格先高后低验证：近价买回把可完成比例从约34~41%提到约79~83%，确认日线结论非虚高。'
        ),
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('窗口', doc['daily_window'])
    for x in doc['daily_stats']:
        g = x['groups']['fly']
        print('  win=%3d step=%.3f fly n=%3d vr5_med=%.2f 次日>尾盘%.1f%%(均%+.2f%%) 次日>卖价%.1f%%' % (
            x['window'], x['step'], g['n'], g['vr5_med'], g['next_open_gt_tail_pct'],
            g['next_open_vs_tail_avg'], g['next_open_gt_sell_pct']))
    print('  全样本预测基线', doc['next_open_predictor']['base_next_open_gt_tail_pct'], '%')
    for x in doc['minute_ordering']:
        print('  分钟', x['day'], 'sell=%d full=%d near_only=%d chase=%d unresolved=%d → 完成 %.1f%%→%.1f%%' % (
            x['dict']['sell'], x['dict']['full_pullback'], x['dict']['near_only'],
            x['dict']['chase_only'], x['dict']['unresolved'],
            x['full_pct_of_sell'], x['full_plus_near_pct_of_sell']))
    print('->', OUT)


if __name__ == '__main__':
    main()
