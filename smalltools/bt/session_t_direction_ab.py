# -*- coding: utf-8 -*-
"""A/B：用「前几日行情 + 开盘缺口(代理开盘30分钟)」判早盘正T/反T 方向（2026-12-23）。

用户诉求：能否根据最近几个交易日行情 + 开盘前30分钟，判早盘反T还是正T；
再据早盘行情判下午方向。先 A/B 验证有无稳定区分度，再决定是否接入生产。

口径（与 breadth_t_direction_ab.py 完全一致，日线近似）：
  · 正T = 开盘*(1-1%) 买入，触及 +1.5% 卖，否则收盘卖；
  · 反T = 开盘*(1+1%) 卖出，触及 -1.5% 接回，否则收盘接回；cost 0.15%/腿。
特征（t 日盘前可得，无未来函数）：
  · gap  = open[t]/close[t-1] - 1       —— 开盘缺口，代理开盘前30分钟强弱
  · prev5 = close[t-1]/close[t-6] - 1   —— 前5日趋势
  · prev20 = close[t-1]/close[t-21] - 1 —— 前20日趋势
输出：data/stats_archive/session_t_direction_ab.json
用法：python smalltools/bt/session_t_direction_ab.py
"""
import json, os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, 'smalltools')
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from bt.breadth_t_direction_ab import leg_ret, stats

OUT = os.path.join(ROOT, 'data', 'stats_archive', 'session_t_direction_ab.json')


def bucket_gap(g):
    if g <= -0.015: return '低开>1.5%'
    if g <= -0.003: return '低开0.3~1.5%'
    if g < 0.003:   return '平开±0.3%'
    if g < 0.015:   return '高开0.3~1.5%'
    return '高开>1.5%'


def bucket_prev(p):
    if p <= -0.05: return '前5日跌>5%'
    if p <= -0.01: return '前5日跌1~5%'
    if p < 0.01:   return '前5日震荡'
    if p < 0.05:   return '前5日涨1~5%'
    return '前5日涨>5%'


def main():
    from kline import kline_store as K
    t0 = time.time()
    store = K.load_store()
    # 汇总：按 gap 分桶、按 prev5 分桶、按 (gap×prev5) 组合
    by_gap, by_prev, by_combo = {}, {}, {}
    all_buy, all_sell = [], []
    n_stocks = 0
    for code, item in store.items():
        snaps = (item or {}).get('snaps') or []
        if len(snaps) < 30:
            continue
        n_stocks += 1
        for i in range(21, len(snaps)):
            o = float(snaps[i].get('open') or 0)
            h = float(snaps[i].get('high') or 0)
            l = float(snaps[i].get('low') or 0)
            c = float(snaps[i].get('close') or 0)
            pc = float(snaps[i - 1].get('close') or 0)
            c5 = float(snaps[i - 6].get('close') or 0)
            if min(o, h, l, c, pc, c5) <= 0:
                continue
            gap = o / pc - 1
            prev5 = pc / c5 - 1
            b = leg_ret(o, h, l, c, 'buy_first')
            s = leg_ret(o, h, l, c, 'sell_first')
            if b is None or s is None:
                continue
            all_buy.append(b); all_sell.append(s)
            for d, key in ((by_gap, bucket_gap(gap)), (by_prev, bucket_prev(prev5)),
                           (by_combo, bucket_prev(prev5) + ' | ' + bucket_gap(gap))):
                e = d.setdefault(key, {'buy': [], 'sell': []})
                e['buy'].append(b); e['sell'].append(s)

    def _fmt(d):
        out = {}
        for k, v in sorted(d.items()):
            bs, ss = stats(v['buy']), stats(v['sell'])
            out[k] = {'n': bs['n'], '正T': bs, '反T': ss,
                      '正T-反T': round(bs['mean'] - ss['mean'], 4),
                      '胜率差': round(bs['win'] - ss['win'], 2)}
        return out

    res = {
        'window': '2010-2026 日线近似', 'stocks': n_stocks,
        'samples': len(all_buy), 'elapsed_sec': round(time.time() - t0, 1),
        '全样本': {'正T': stats(all_buy), '反T': stats(all_sell),
                 '正T-反T': round(stats(all_buy)['mean'] - stats(all_sell)['mean'], 4)},
        '按开盘缺口': _fmt(by_gap),
        '按前5日趋势': _fmt(by_prev),
        '按前5日×开盘缺口': _fmt(by_combo),
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump(res, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('窗口', res['window'], 'stocks', n_stocks, 'samples', res['samples'], 'sec', res['elapsed_sec'])
    print('全样本 正T-反T', res['全样本']['正T-反T'])
    for title, d in (('按开盘缺口', by_gap), ('按前5日趋势', by_prev)):
        print('==', title)
        for k, v in sorted(res[title].items()):
            print('  %-14s n=%6d 正T %+.4f(%.1f%%) 反T %+.4f(%.1f%%) 差 %+.4f'
                  % (k, v['n'], v['正T']['mean'], v['正T']['win'],
                     v['反T']['mean'], v['反T']['win'], v['正T-反T']))
    print('->', OUT)


if __name__ == '__main__':
    main()
