# -*- coding: utf-8 -*-
"""共振信号「有效期」回测（2026-12-05）。

用户疑问：选出来的票常常是「共振信号已经出现几天了」，是不是买晚了？
本脚本按「共振发生后第几天买入」分组，看前向收益衰减。

口径：共振 = 当日 MACD 多头 + RSI6<35 + MA5>MA10 + 阳包阴，命中≥3 个（与 ambush_bt 同）
     买入 = 信号后第 N 日收盘；前向 3/5 日
"""
import json, os, sys, time
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS); sys.path.insert(0, ROOT)
from kline import kline_store as K

def rsi6(c, i):
    if i < 7: return 50.0
    g = l = 0.0
    for k in range(i-5, i+1):
        d = c[k]-c[k-1]
        g += max(d, 0); l += max(-d, 0)
    return 100.0 if l == 0 else 100 - 100/(1 + (g/6)/(l/6))

def ema(arr, span):
    k = 2.0/(span+1); e = arr[0]
    for x in arr[1:]: e = x*k + e*(1-k)
    return e

def reso(c, i):
    if i < 27: return 0
    n = 0
    if ema(c[i-25:i+1], 12) > ema(c[i-25:i+1], 26): n += 1
    if rsi6(c, i) < 35: n += 1
    if sum(c[i-4:i+1])/5 > sum(c[i-9:i+1])/10: n += 1
    if c[i] > c[i-1] and c[i-2] > c[i-1]: n += 1
    return n

def main():
    store = K.load_store_sanitized()[0] if hasattr(K,'load_store_sanitized') else K.load_store()
    buckets = {0: [], 1: [], 2: [], 3: [], 4: []}   # 信号后第 N 日买入（0=当日）
    for code, ent in store.items():
        sn = ent.get('snaps') or []
        if len(sn) < 90: continue
        c = [float(s.get('close') or 0) for s in sn]
        d = [str(s.get('date') or '')[:10] for s in sn]
        for i in range(40, len(sn)-12):
            if d[i] < '2018-01-01' or c[i] <= 0: continue
            if reso(c, i) < 3: continue
            if i >= 1 and reso(c, i-1) >= 3: continue      # 只取信号第一天
            for n in range(0, 5):
                b = i + n
                if b + 1 >= len(sn) or c[b] <= 0: continue
                j = b + 5
                if j >= len(sn) or c[j] <= 0: continue
                buckets[n].append(c[j]/c[b] - 1.0)
    out = {}
    print('%-12s %7s %9s %8s' % ('买入时点', 'n', '均值(5日)', '胜率'))
    for n, v in buckets.items():
        if len(v) < 30:
            out[str(n)] = {'n': len(v)}; continue
        m = sum(v)/len(v)*100
        w = sum(1 for x in v if x > 0)/len(v)*100
        out[str(n)] = {'n': len(v), 'mean': round(m, 2), 'win': round(w, 1)}
        print('%-12s %7d %8.2f%% %7.1f%%' % ('信号第%d日' % (n+1), len(v), m, w))
    p = os.path.join(ROOT, 'data', 'stats', 'resonance_age_bt.json')
    json.dump({'generated': time.strftime('%Y-%m-%d %H:%M:%S'), 'groups': out}, open(p,'w',encoding='utf-8'), ensure_ascii=False, indent=1)
    print('->', p)

if __name__ == '__main__':
    main()
