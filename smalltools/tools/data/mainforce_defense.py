import json, os
# --- 目录重构引导块（自动注入，勿删）---
import os as _os, sys as _sys
import os, sys
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_TOOLS = _os.path.dirname(_os.path.dirname(_HERE))   # smalltools 根（本文件在深度2子目录）
_ROOT = _os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in _sys.path:
        _sys.path.insert(0, _p)
# --- 引导块结束 ---

from collections import defaultdict

BASE = r'E:\Android\StockAnalysis'
KS = os.path.join(BASE, 'data', 'kline_store.json')
IM = os.path.join(BASE, 'smalltools', 'data', '_index_market.json')

def load_index(code, source):
    if source == 'ks':
        d = json.load(open(KS, encoding='utf-8'))
        v = d.get(code)
    else:
        d = json.load(open(IM, encoding='utf-8'))
        v = d['codes'].get(code)
    if not v:
        return None
    rows = []
    for s in v['snaps']:
        rows.append({'date': s['date'], 'close': s['close'],
                     'open': s.get('open', s['close']), 'high': s.get('high', s['close']),
                     'low': s.get('low', s['close']), 'vol': s.get('volume', 0.0)})
    return rows

def fwd_ret(rows, i, n):
    if i + n >= len(rows):
        return None
    return rows[i + n]['close'] / rows[i]['close'] - 1.0

def vol_ratio(rows, i, win=20):
    if i < win:
        return 1.0
    m = sum(r['vol'] for r in rows[i - win:i]) / win
    return rows[i]['vol'] / m if m > 0 else 1.0

def stats_for(code, source, label):
    rows = load_index(code, source)
    if not rows or len(rows) < 30:
        print(label + ': 数据不足')
        return
    base, condB, condA = [], [], []
    for i in range(20, len(rows)):
        chg = rows[i]['close'] / rows[i - 1]['close'] - 1.0
        vr = vol_ratio(rows, i)
        prior10 = rows[i]['close'] / rows[i - 10]['close'] - 1.0 if i >= 10 else 0.0
        for n in (1, 3, 5, 10, 20):
            fr = fwd_ret(rows, i, n)
            if fr is None:
                continue
            base.append((n, fr))
            if vr >= 1.5 and chg > 0:
                condB.append((n, fr))
            if vr >= 1.5 and chg > 0 and prior10 < 0:
                condA.append((n, fr))
    def summ(tag, lst):
        if not lst:
            print('  ' + tag + ': 样本0')
            return
        byn = defaultdict(list)
        for n, fr in lst:
            byn[n].append(fr)
        parts = []
        for n in (1, 3, 5, 10, 20):
            v = byn.get(n)
            if not v:
                parts.append('+%dd n=0' % n)
                continue
            mean = sum(v) / len(v)
            med = sorted(v)[len(v) // 2]
            win = sum(1 for x in v if x > 0) / len(v)
            parts.append('+%dd 均%.2f%% 中位%.2f%% 胜%.0f%% (n=%d)' % (n, mean * 100, med * 100, win * 100, len(v)))
        print('  ' + tag + ': ' + ' / '.join(parts))
    print('【%s】 %s~%s 共%d日' % (label, rows[0]['date'], rows[-1]['date'], len(rows)))
    summ('基线(所有日)', base)
    summ('放量上涨(vr>=1.5与阳)', condB)
    summ('护盘日(vr>=1.5与阳与前10日跌)', condA)

print('=== 主力护盘后走势统计 ===')
for code, src, lbl in [('sh000001', 'ks', '上证指数'), ('sh000688', 'ks', '科创50'), ('sh000300', 'im', '沪深300')]:
    stats_for(code, src, lbl)

def yesterday_record(code, source, label):
    rows = load_index(code, source)
    idx = None
    for i, r in enumerate(rows):
        if r['date'] == '2026-10-09':
            idx = i
            break
    if idx is None:
        return None
    r = rows[idx]
    vr = vol_ratio(rows, idx)
    chg = r['close'] / rows[idx - 1]['close'] - 1.0
    prior10 = r['close'] / rows[idx - 10]['close'] - 1.0
    ls_ratio = (min(r['open'], r['close']) - r['low']) / (r['high'] - r['low']) if (r['high'] - r['low']) > 0 else 0.0
    sig = '护盘日' if (vr >= 1.5 and chg > 0 and prior10 < 0) else ('放量上涨' if (vr >= 1.5 and chg > 0) else ('放量下跌' if vr >= 1.5 else '常态'))
    return {'date': '2026-10-09', 'index': label, 'code': code, 'close': r['close'],
            'chg_pct': round(chg * 100, 3), 'open': r['open'], 'high': r['high'], 'low': r['low'],
            'volume': int(r['vol']), 'vol_ratio_20d': round(vr, 2), 'prior10d_pct': round(prior10 * 100, 2),
            'lower_shadow_ratio': round(ls_ratio, 3), 'amount_yi': None, 'signal': sig}

print('=== 昨日(2026-10-09)主力进场参数 ===')
recs = [yesterday_record(c, s, l) for c, s, l in [('sh000001', 'ks', '上证指数'), ('sh000688', 'ks', '科创50'), ('sh000300', 'im', '沪深300')]]
out = os.path.join(BASE, 'data', '_records', '_mainforce_defense.jsonl')
os.makedirs(os.path.dirname(out), exist_ok=True)
with open(out, 'a', encoding='utf-8') as f:
    for rec in recs:
        if rec:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')
            print(json.dumps(rec, ensure_ascii=False))
print('已追加到 ' + out)
