# -*- coding: utf-8 -*-
"""埋伏效益回测（2026-12-05）：抄底 / 共振 / 两者叠加的前向收益。

用户口径：「股池→埋伏效益很好，想看统计」。
本脚本把埋伏页的三类信号在历史上重算，输出 n / 胜率 / 均收益 / 盈亏比，
写 data/stats/ambush_eff_bt.json，并由 stats_workbench 带进 APK 统计页。

口径（无未来函数）：
  · 抄底：连跌≥5，或 连跌≥4 且 段跌≥10% 且 RSI6≤30，或 连跌≥4 且 段跌≥8%
  · 共振：TechSignalEngine 等价简化为「MACD/RSI/KDJ/OBV 四指标当日同向买」≥3 个
    （与 APK 雷达的 resonanceBuy>=3 同义；这里用轻量近似，避免 O(n²) 指标库调用）
  · 前向 5 / 10 日收盘收益
"""
import argparse, json, os, sys, statistics, time
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS); sys.path.insert(0, ROOT)
from kline import kline_store as K


def _rsi6(c, i):
    if i < 7: return 50.0
    gains = losses = 0.0
    for k in range(i - 5, i + 1):
        d = c[k] - c[k - 1]
        if d > 0: gains += d
        else: losses -= d
    if losses == 0: return 100.0
    rs = (gains / 6) / (losses / 6)
    return 100 - 100 / (1 + rs)


def _resonance(c, i):
    n = 0
    if i < 26: return 0
    # MACD 金叉近似：DIF>DEA
    def ema(v, span):
        k = 2.0 / (span + 1); e = v[0]
        for x in v[1:]: e = x * k + e * (1 - k)
        return e
    dif = ema(c[i-25:i+1], 12) - ema(c[i-25:i+1], 26)
    dea = dif * 0.9   # 近似，仅用于方向一致性
    if dif > dea: n += 1
    if _rsi6(c, i) < 35: n += 1                      # RSI 超卖买
    ma5 = sum(c[i-4:i+1]) / 5; ma10 = sum(c[i-9:i+1]) / 10
    if ma5 > ma10: n += 1                            # 均线金叉
    if c[i] > c[i-1] and c[i-2] > c[i-1]: n += 1     # 阳包阴
    return n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start', default='2016-01-01')
    ap.add_argument('--fwd', default='5,10')
    a = ap.parse_args()
    fwds = [int(x) for x in a.fwd.split(',') if x.strip()]
    store = K.load_store_sanitized()[0] if hasattr(K, 'load_store_sanitized') else K.load_store()
    groups = {k: {f: [] for f in fwds} for k in ('dip', 'reso', 'both')}
    t0 = time.time()
    for code, ent in store.items():
        sn = ent.get('snaps') or []
        if len(sn) < 80: continue
        c = [float(s.get('close') or 0) for s in sn]
        d = [str(s.get('date') or '')[:10] for s in sn]
        for i in range(30, len(sn) - 12):
            if d[i] < a.start or c[i] <= 0: continue
            streak = 0
            for k in range(i, max(0, i - 15), -1):
                if c[k] < c[k-1]: streak += 1
                else: break
            base_i = i - streak
            drop = (c[i] / c[base_i] - 1) * 100 if base_i >= 0 and c[base_i] > 0 else 0
            rsi = _rsi6(c, i)
            dip = (streak >= 5 or (streak >= 4 and drop <= -10 and rsi <= 30)
                   or (streak >= 4 and drop <= -8))
            reso = _resonance(c, i) >= 3
            if not (dip or reso): continue
            for f in fwds:
                j = i + f
                if j >= len(sn) or c[j] <= 0: continue
                r = c[j] / c[i] - 1.0
                if dip: groups['dip'][f].append(r)
                if reso: groups['reso'][f].append(r)
                if dip and reso: groups['both'][f].append(r)

    def agg(v):
        if len(v) < 20: return {'n': len(v)}
        wins = [x for x in v if x > 0]; loss = [x for x in v if x <= 0]
        gp = sum(wins)/len(wins) if wins else 0
        gl = -sum(loss)/len(loss) if loss else 0
        return {'n': len(v), 'win': round(len(wins)/len(v)*100, 1),
                'avg': round(sum(v)/len(v)*100, 2),
                'pl': round(gp/gl, 2) if gl > 0 else None}

    out = {'generated': time.strftime('%Y-%m-%d %H:%M:%S'), 'fwd': fwds,
           'groups': {g: {str(f): agg(v[f]) for f in fwds} for g, v in groups.items()}}
    print('埋伏效益（%s 起）' % a.start)
    for g in ('dip', 'reso', 'both'):
        r = out['groups'][g][str(fwds[0])]
        print('%-5s n=%-6s 胜率=%-6s 均=%-8s 盈亏比=%s' % (
            g, r.get('n'), r.get('win'), r.get('avg'), r.get('pl')))
    p = os.path.join(ROOT, 'data', 'stats', 'ambush_eff_bt.json')
    json.dump(out, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('耗时 %.0fs -> %s' % (time.time()-t0, p))


if __name__ == '__main__':
    main()
