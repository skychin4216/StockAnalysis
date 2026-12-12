# -*- coding: utf-8 -*-
"""A 方案回测：低位反转 + 事件驱动三重过滤（2026-12-04）。

三重过滤（全部无未来函数）：
  ① 低位：锚点日 20 日涨幅处于全池最低 30% 分位
  ② 事件：近 10 日内出现「首板」（涨停且前 20 日无涨停），且首板前 MA20 **不上行**（plain）
  ③ 确认：首板后 3 日良性震荡（不破实体 0.96 / 三日均量 ≤ 首板量 0.7 / T0+3 收盘 ≥ MA5）
买入：确认日次日开盘（T0+4），持有 fwd 日收盘卖出。

对照：全部近 10 日首板（不加三重过滤）。
产物：data/stats/low_rev_event_bt.json
"""
import argparse, json, os, sys, statistics, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS); sys.path.insert(0, ROOT)
from kline import kline_store as K
from leader import leader_score as LS


def _ma(c, i, n):
    if i < n - 1 or i >= len(c):
        return None
    return sum(c[i - n + 1:i + 1]) / n


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start', default='2010-01-01')
    ap.add_argument('--fwd', default='10,20')
    a = ap.parse_args()
    fwds = [int(x) for x in a.fwd.split(',') if x.strip()]
    store = K.load_store_sanitized()[0] if hasattr(K, 'load_store_sanitized') else K.load_store()

    # 预计算：每个交易日的 20 日涨幅横截面
    dates = sorted({str(s.get('date'))[:10] for v in store.values() for s in (v.get('snaps') or [])})
    r20_by_date = {}
    for code, ent in store.items():
        sn = ent.get('snaps') or []
        c = [float(s.get('close') or 0) for s in sn]
        for i in range(20, len(sn)):
            if c[i] > 0 and c[i-20] > 0:
                r20_by_date.setdefault(str(sn[i].get('date'))[:10], []).append(c[i]/c[i-20]-1.0)

    groups = {'triple': {f: [] for f in fwds}, 'first_only': {f: [] for f in fwds}}
    t0 = time.time()
    for code, ent in store.items():
        sn = ent.get('snaps') or []
        if len(sn) < 80:
            continue
        c = [float(s.get('close') or 0) for s in sn]
        o = [float(s.get('open') or 0) or float(s.get('close') or 0) for s in sn]
        v = [float(s.get('volume') or 0) for s in sn]
        d = [str(s.get('date') or '')[:10] for s in sn]
        for i in range(30, len(sn) - 40):
            if d[i] < a.start or c[i] <= 0 or c[i-1] <= 0:
                continue
            if not LS._is_limit(sn[i], c[i-1], code):
                continue
            prior = any(c[j-1] > 0 and LS._is_limit(sn[j], c[j-1], code) for j in range(i-20, i))
            if prior:
                continue
            # 首板后 3 日确认
            if i + 4 >= len(sn):
                continue
            buy = o[i+4]
            if buy <= 0:
                continue
            for f in fwds:
                j = i + 4 + f
                if j < len(sn) and c[j] > 0:
                    groups['first_only'][f].append(c[j]/buy - 1.0)
            # ① 低位分位
            pool = r20_by_date.get(d[i], [])
            if len(pool) < 100:
                continue
            cur = c[i]/c[i-20]-1.0 if c[i-20] > 0 else 0
            rank = sum(1 for x in pool if x < cur)/len(pool)
            if rank > 0.30:
                continue
            # ② plain：首板前 MA20 不上行
            m_now, m_prev = _ma(c, i, 20), _ma(c, i-5, 20)
            if not (m_now and m_prev):
                continue
            if m_now > m_prev:
                continue
            # ③ 良性震荡
            low3 = min(float(sn[k].get('low') or 0) or c[k] for k in (i+1, i+2, i+3))
            vol3 = sum(v[i+1:i+4])/3
            ma5 = _ma(c, i+3, 5)
            if low3 < c[i]*0.96 or v[i] <= 0 or vol3 > v[i]*0.7 or not ma5 or c[i+3] < ma5:
                continue
            for f in fwds:
                j = i + 4 + f
                if j < len(sn) and c[j] > 0:
                    groups['triple'][f].append(c[j]/buy - 1.0)

    def agg(arr):
        if len(arr) < 20:
            return {'n': len(arr)}
        return {'n': len(arr), 'mean': round(sum(arr)/len(arr)*100, 2),
                'win': round(sum(1 for x in arr if x > 0)/len(arr)*100, 1),
                'median': round(statistics.median(arr)*100, 2)}

    out = {'generated': time.strftime('%Y-%m-%d %H:%M:%S'), 'fwd': fwds,
           'groups': {g: {f: agg(v[f]) for f in fwds} for g, v in groups.items()}}
    print('%-11s %8s %9s %8s %8s' % ('组', 'n', '均值', '胜率', '中位'))
    for g in ('triple', 'first_only'):
        r = out['groups'][g][fwds[0]]
        print('%-11s %8d %9s %8s %8s' % (g, r.get('n', 0),
              ('%.2f%%' % r['mean']) if 'mean' in r else '—',
              ('%.1f%%' % r['win']) if 'win' in r else '—',
              ('%.2f%%' % r['median']) if 'median' in r else '—'))
    print('耗时 %.0fs' % (time.time()-t0))
    p = os.path.join(ROOT, 'data', 'stats', 'low_rev_event_bt.json')
    json.dump(out, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('->', p)


if __name__ == '__main__':
    main()
