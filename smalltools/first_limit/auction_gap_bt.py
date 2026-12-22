# -*- coding: utf-8 -*-
"""竞价高开 → 连板/后续强度回测（2026-12-05）。

用户问题：能否用 9:25~9:30 竞价涨停（开盘价即集合竞价结果）挑龙头备选，
再根据后面几天判断谁是真龙头？

口径（无未来函数）：
  · 事件：首板（涨停且前 20 日无涨停）
  · 次日 open（= 集合竞价成交价）相对首板收盘的 gap
  · 分组：竞价涨停(gap≥+9%) / 高开5~9% / 高开2~5% / 平开(-2~2%) / 低开<-2%
  · 结果：次日是否涨停（连板）、后续 5 日收益、5 日内最高涨幅
"""
import json, os, sys, statistics, time
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS); sys.path.insert(0, ROOT)
from kline import kline_store as K
from leader import leader_score as LS

def bucket(g):
    if g >= 0.09: return 'A竞价涨停(≥9%)'
    if g >= 0.05: return 'B高开5~9%'
    if g >= 0.02: return 'C高开2~5%'
    if g >= -0.02: return 'D平开'
    return 'E低开(<-2%)'

def main():
    store = K.load_store_sanitized()[0] if hasattr(K,'load_store_sanitized') else K.load_store()
    grp = {}
    for code, ent in store.items():
        sn = ent.get('snaps') or []
        if len(sn) < 60: continue
        c = [float(s.get('close') or 0) for s in sn]
        o = [float(s.get('open') or 0) or float(s.get('close') or 0) for s in sn]
        h = [float(s.get('high') or 0) or float(s.get('close') or 0) for s in sn]
        for i in range(30, len(sn)-10):
            if str(sn[i].get('date'))[:10] < '2016-01-01' or c[i] <= 0 or c[i-1] <= 0: continue
            if not LS._is_limit(sn[i], c[i-1], code): continue
            if any(c[j-1] > 0 and LS._is_limit(sn[j], c[j-1], code) for j in range(i-20, i)): continue
            g = o[i+1]/c[i] - 1 if c[i] > 0 else 0
            r5 = c[i+5]/o[i+1] - 1 if o[i+1] > 0 and i+5 < len(sn) else None
            hi5 = max(h[i+1:i+6])/o[i+1] - 1 if o[i+1] > 0 and i+5 < len(sn) else None
            cont = 1.0 if LS._is_limit(sn[i+1], c[i], code) else 0.0
            ma_now = sum(c[i-19:i+1])/20
            ma_prev = sum(c[i-24:i-4])/20 if i >= 24 else ma_now
            plain = ma_now <= ma_prev
            grp.setdefault(bucket(g), []).append((cont, r5, hi5))
            if bucket(g).startswith('A'):
                grp.setdefault('A1竞价涨停+plain', []).append((cont, r5, hi5))
            elif bucket(g).startswith('A') is False and bucket(g).startswith('B'):
                if plain:
                    grp.setdefault('B1高开5~9%+plain', []).append((cont, r5, hi5))
    print('%-14s %7s %9s %9s %9s' % ('竞价分组', 'n', '次日连板率', '5日均收益', '5日最高'))
    out = {}
    for k in sorted(grp):
        v = grp[k]
        n = len(v)
        cont = sum(x[0] for x in v)/n*100
        r5 = [x[1] for x in v if x[1] is not None]
        hi5 = [x[2] for x in v if x[2] is not None]
        out[k] = {'n': n, 'cont%': round(cont,1),
                  'r5%': round(sum(r5)/len(r5)*100,2) if r5 else None,
                  'hi5%': round(sum(hi5)/len(hi5)*100,2) if hi5 else None}
        print('%-14s %7d %8.1f%% %8s %8s' % (k, n, cont,
              ('%.2f%%' % out[k]['r5%']) if r5 else '—',
              ('%.2f%%' % out[k]['hi5%']) if hi5 else '—'))
    p = os.path.join(ROOT,'data','stats','auction_gap_bt.json')
    json.dump({'generated': time.strftime('%Y-%m-%d %H:%M:%S'),'groups':out}, open(p,'w',encoding='utf-8'), ensure_ascii=False, indent=1)
    print('->', p)

if __name__ == '__main__':
    main()
