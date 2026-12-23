# -*- coding: utf-8 -*-
"""588170 做T成功率回测 + 最优参数配置（2026-12-23 用户诉求）。

数据（全本地，QMT 优先）：
  · 日线 418 根 = QMT datadir 86400 DAT + kline_store 分片合并；
  · 分钟 2 天 = QMT datadir 60s DAT（UTC+8 校准）辅助看时段分布。

回测口径（保守、无未来函数）：
  满仓反T（先卖后买）：在基准价 P 上方挂高抛价 P+step/2，成交后回落到高抛价-step 接回；
    仅当当日 high ≥ 高抛价 且 low ≤ 接回价 才算完成一轮（否则记为「未触发」或「卖飞」）；
  每次 lot 股，双边费 FEE（ETF 免印花税，约 0.15% 单边佣金 → 每次 round(lot*px*0.0003, 2) 向上取 ≥6 元）。
  成功率 = 完成轮数 / 可尝试交易日数；净利 = Σ(step*lot - fee)。

参数网格：step ∈ {0.005,0.01,0.015,0.02,0.025,0.03} × lot ∈ {10000,20000,30000,40000}
输出：
  data/stats_archive/etf_t_backtest_588170.json
  并给出最优参数建议（写入 stock_t_profile 的候选，不自动改生产）。
用法：python smalltools/bt/etf_t_backtest.py
"""
import json, os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, 'smalltools')
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
OUT = os.path.join(ROOT, 'data', 'stats_archive', 'etf_t_backtest_588170.json')
CODE = 'sh588170'
FEE_RATE = 0.0003      # 单边佣金万3（ETF 免印花税）
FEE_MIN = 6.0          # 单轮双边最低费


def bars_daily():
    from qmt import qmt_dat_import as Q
    from kline import kline_store as KS
    by = {}
    for r in Q.parse_dat(CODE):
        by[str(r['date'])[:10]] = r
    st = KS.load_store_for([CODE], bars=400) or {}
    for k, v in st.items():
        if str(k)[-6:] == CODE[-6:]:
            for r in (v or {}).get('snaps') or []:
                by[str(r['date'])[:10]] = r
    return [by[d] for d in sorted(by)]


def bars_minute():
    """QMT 60s DAT，UTC+8 校准，返回 [(day, HHMM, o,h,l,c,v)]。"""
    import struct, datetime
    p = os.path.join(os.environ.get('QMT_HOME', r'D:/QMT'), 'datadir', 'SH', '60', '588170.DAT')
    if not os.path.isfile(p):
        return []
    d = open(p, 'rb').read()
    n = (len(d) - 8) // 64
    EPOCH = datetime.date(1970, 1, 1)   # 2026-12-23校准：原 1970-01-02 +8h 会把日期整体多算1天
    out = []
    for i in range(n):
        t, o, h, l, c = struct.unpack_from('<5i', d, 8 + i * 64)
        v = struct.unpack_from('<i', d, 8 + i * 64 + 24)[0]
        dt = datetime.datetime(EPOCH.year, EPOCH.month, EPOCH.day) + datetime.timedelta(seconds=t + 8 * 3600)
        hhmm = dt.hour * 100 + dt.minute
        if 930 <= hhmm <= 1500:
            out.append((dt.strftime('%Y-%m-%d'), hhmm, o / 1000, h / 1000, l / 1000, c / 1000, v))
    return out


def run_grid(bars, steps, lots, window_days=120):
    recent = bars[-window_days:]
    grid = {}
    for step in steps:
        for lot in lots:
            n_try = 0; n_hit = 0; n_miss = 0; n_nohigh = 0
            gross = 0.0
            for b in recent:
                o, h, l = float(b['open']), float(b['high']), float(b['low'])
                if o <= 0:
                    continue
                n_try += 1
                sell = round(o + step / 2.0, 3)
                buy = round(sell - step, 3)
                if h < sell:
                    n_nohigh += 1         # 没冲到高抛价
                    continue
                if l <= buy:
                    n_hit += 1            # 完整一轮
                    fee = max(FEE_MIN, round(lot * sell * FEE_RATE * 2, 2))
                    gross += step * lot - fee
                else:
                    n_miss += 1           # 卖了没接回（需按收盘/追回处理，保守计 0）
            grid['%.3f|%d' % (step, lot)] = {
                'step': step, 'lot': lot, 'days': n_try,
                'hit': n_hit, 'hit_rate_pct': round(n_hit / max(1, n_try) * 100, 1),
                'no_high': n_nohigh, 'sell_no_rebuy': n_miss,
                'profit': round(gross, 1),
                'profit_per_day': round(gross / max(1, n_try), 2)}
    return grid


def minute_session(mins):
    """分钟数据看各时段的高/低出现分布（辅助定最佳做T时段）。"""
    by_day = {}
    for day, hhmm, o, h, l, c, v in mins:
        by_day.setdefault(day, []).append((hhmm, h, l, c))
    buckets = {}
    segs = [('09:30-10:30', 930, 1030), ('10:30-11:30', 1030, 1130),
            ('13:00-14:00', 1300, 1400), ('14:00-15:00', 1400, 1500)]
    for name, lo, hi in segs:
        hi_cnt = lo_cnt = 0
        for day, arr in by_day.items():
            if not arr:
                continue
            dh = max(a[1] for a in arr); dl = min(a[2] for a in arr)
            sh = max((a[1] for a in arr if lo <= a[0] <= hi), default=None)
            sl = min((a[2] for a in arr if lo <= a[0] <= hi), default=None)
            if sh is not None and abs(sh - dh) < 1e-6:
                hi_cnt += 1
            if sl is not None and abs(sl - dl) < 1e-6:
                lo_cnt += 1
        buckets[name] = {'days': len(by_day), 'high_here': hi_cnt, 'low_here': lo_cnt}
    return buckets


def main():
    bars = bars_daily()
    mins = bars_minute()
    steps = (0.005, 0.010, 0.015, 0.020, 0.025, 0.030)
    lots = (10000, 20000, 30000, 40000)
    grid = run_grid(bars, steps, lots)
    best = max(grid.values(), key=lambda x: x['profit'])
    best_rate = max(grid.values(), key=lambda x: (x['hit_rate_pct'], x['profit']))
    # 固定 lot=20000 看各 step 的成功率/收益
    by_step = [grid['%.3f|20000' % s] for s in steps]
    doc = {
        'code': '588170', 'name': '科创半导体ETF华夏',
        'daily_window': '%s~%s(%d日)' % (bars[-120]['date'], bars[-1]['date'], 120),
        'minute_days': sorted(set(m[0] for m in mins)),
        'fee': '单边万3，单轮最低6元，ETF免印花税',
        'caliber': '保守：高抛=开盘+step/2，回落至高抛-step接回；当日high≥高抛且low≤接回才算完成',
        'by_step_lot20000': by_step,
        'grid': grid,
        'best_profit': best,
        'best_hit_rate': best_rate,
        'minute_session': minute_session(mins),
        'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
    }
    json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('窗口', doc['daily_window'], '分钟', doc['minute_days'])
    print('== lot=20000 各差价 ==')
    for x in by_step:
        print('  step %.3f: 完成%d/%d日(%.1f%%) 未冲高%d 卖飞%d 净利%.0f元'
              % (x['step'], x['hit'], x['days'], x['hit_rate_pct'],
                 x['no_high'], x['sell_no_rebuy'], x['profit']))
    print('最优收益参数:', best['step'], best['lot'], '完成率', best['hit_rate_pct'], '净利', best['profit'])
    print('最优成功率参数:', best_rate['step'], best_rate['lot'], best_rate['hit_rate_pct'], '%')
    print('分钟时段分布:', doc['minute_session'])
    print('->', OUT)


if __name__ == '__main__':
    main()
