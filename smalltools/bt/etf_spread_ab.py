# -*- coding: utf-8 -*-
"""ETF 小差价滚动做T 可达率与收益统计（2026-12-23 用户口径：0.01 差价就有利润）。

数据：588170 近 120 日日线（QMT DAT + kline_store 分片合并，2025-04~2026-12-23）。
口径（保守）：以当日 open 为基准价 P，反T「高抛 P+step → 回落买 P」，
  仅当 high ≥ P+step 且 low ≤ P 才算成交；每次 20000 股，双边费 6 元（ETF 免印花税）。
输出：data/stats_archive/etf_spread_ab.json
"""
import json, os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, 'smalltools')
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
OUT = os.path.join(ROOT, 'data', 'stats_archive', 'etf_spread_ab.json')
LOT = 20000
FEE = 6.0


def bars_of(code):
    from qmt import qmt_dat_import as Q
    from kline import kline_store as KS
    by = {}
    for r in Q.parse_dat(code):
        by[r['date'][:10]] = r
    st = KS.load_store_for([code], bars=400) or {}
    for k, v in st.items():
        if str(k)[-6:] == code[-6:]:
            for r in (v or {}).get('snaps') or []:
                by[str(r['date'])[:10]] = r
    return [by[d] for d in sorted(by)]


def main():
    bars = bars_of('sh588170')[-120:]
    steps = (0.005, 0.010, 0.015, 0.020, 0.030)
    out = {'code': '588170', 'name': '科创半导体ETF华夏', 'window': '%s~%s(%d日)'
           % (bars[0]['date'], bars[-1]['date'], len(bars)),
           'lot': LOT, 'fee_per_round': FEE, 'steps': {}}
    for step in steps:
        n_hit = 0
        gross = 0.0
        for b in bars:
            o, h, l = float(b['open']), float(b['high']), float(b['low'])
            # 反T：高抛 o+step，回落到 o 买回（保守：买回价=开盘价，不给更低）
            sell = o + step
            if h >= sell and l <= o:
                n_hit += 1
                gross += (step * LOT) - FEE
        out['steps']['%.3f' % step] = {
            'hit_days': n_hit, 'hit_rate_pct': round(n_hit / len(bars) * 100, 1),
            'profit_per_round': round(step * LOT - FEE, 1),
            'total_profit': round(gross, 1),
            'avg_profit_per_day': round(gross / len(bars), 1)}
    json.dump(out, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('窗口', out['window'], '每次', LOT, '股')
    for k, v in out['steps'].items():
        print('  差价%s: 触发%d日(%.0f%%) 单次净利%.0f元 累计%.0f元'
              % (k, v['hit_days'], v['hit_rate_pct'], v['profit_per_round'], v['total_profit']))
    print('->', OUT)


if __name__ == '__main__':
    main()
