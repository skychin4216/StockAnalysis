# -*- coding: utf-8 -*-
"""卖点规则回测（2026-12-05）：雷达/抄底信号该在什么条件卖出。

背景：D+5 期间最高价胜率 90.3%、平均能摸 +5.39%，但拿到收盘只有 46%/+(-0.98)%。
所以「怎么卖」比「怎么选」更决定收益。

规则（每笔最多持有 5 个交易日，逐日判断）：
  · tp3 / tp5     固定止盈 +3% / +5%（当日最高价触及即卖，按触发价成交）
  · sl3           固定止损 -3%（当日最低价触及）
  · rsi80         RSI6 ≥ 80 收盘卖
  · wr80          WR10 ≤ 10（超买）收盘卖
  · bb90          BOLL %b ≥ 0.90 收盘卖
  · macd_dead     MACD DIF 下穿 DEA 收盘卖
  · obv_down      OBV 5 日均线拐头向下 收盘卖
  · mix           组合：tp5 优先 / sl3 / rsi80 或 macd_dead

产物：data/stats/exit_rule_bt.json
"""
import json, os, sys, statistics, time
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS); sys.path.insert(0, ROOT)
from kline import kline_store as K

HIST = os.path.join(ROOT, 'data', 'picks', '_radar_top10_hist.jsonl')


def ind(c, v):
    n = len(c)
    rsi = 50.0
    if n >= 7:
        g = l = 0.0
        for k in range(n - 6, n):
            d = c[k] - c[k - 1]
            g += max(d, 0); l += max(-d, 0)
        rsi = 100.0 if l == 0 else 100 - 100 / (1 + (g / 6) / (l / 6))
    wr = 50.0
    if n >= 10:
        hh = max(c[-10:]); ll = min(c[-10:])
        wr = 100 * (hh - c[-1]) / (hh - ll) if hh > ll else 50
    b = 0.5
    if n >= 20:
        ma = sum(c[-20:]) / 20
        sd = (sum((x - ma) ** 2 for x in c[-20:]) / 20) ** 0.5
        b = (c[-1] - (ma - 2 * sd)) / (4 * sd) if sd > 0 else 0.5
    macd_dead = False
    if n >= 27:
        def ema(arr, span):
            k = 2.0 / (span + 1); e = arr[0]
            for x in arr[1:]: e = x * k + e * (1 - k)
            return e
        dif1 = ema(c[-26:], 12) - ema(c[-26:], 26)
        dif2 = ema(c[-27:-1], 12) - ema(c[-27:-1], 26)
        macd_dead = dif1 < dif2
    obv_down = False
    if n >= 6 and v:
        obv = []
        for k in range(n - 6, n):
            obv.append(1 if c[k] >= c[k - 1] else -1)
        obv_down = sum(obv) < 0
    return {'rsi': rsi, 'wr': wr, 'bb': b, 'macd_dead': macd_dead, 'obv_down': obv_down}


def simulate(code, snaps, idx, rule):
    base = float(snaps[idx].get('close') or 0)
    if base <= 0:
        return None
    for d in range(1, 6):
        j = idx + d
        if j >= len(snaps):
            break
        hi = float(snaps[j].get('high') or 0) or float(snaps[j].get('close') or 0)
        lo = float(snaps[j].get('low') or 0) or float(snaps[j].get('close') or 0)
        cl = float(snaps[j].get('close') or 0)
        if cl <= 0:
            continue
        if rule in ('tp3', 'tp5', 'mix', 'tp3sl3', 'tp5sl3'):
            if rule in ('tp3sl3', 'tp5sl3') and lo <= base * 0.97:
                return -3.0
            tp = 0.03 if rule in ('tp3', 'tp3sl3') else 0.05
            if hi >= base * (1 + tp):
                return tp * 100
            if rule == 'mix' and lo <= base * 0.97:
                return -3.0
        if rule == 'sl3' and lo <= base * 0.97:
            return -3.0
        c = [float(x.get('close') or 0) for x in snaps[:j + 1]]
        v = [float(x.get('volume') or 0) for x in snaps[:j + 1]]
        it = ind(c, v)
        if rule == 'rsi80' and it['rsi'] >= 80:
            return (cl / base - 1) * 100
        if rule == 'wr80' and it['wr'] <= 10:
            return (cl / base - 1) * 100
        if rule == 'bb90' and it['bb'] >= 0.90:
            return (cl / base - 1) * 100
        if rule == 'macd_dead' and it['macd_dead']:
            return (cl / base - 1) * 100
        if rule == 'obv_down' and it['obv_down']:
            return (cl / base - 1) * 100
        if rule == 'mix' and (it['rsi'] >= 80 or it['macd_dead']):
            return (cl / base - 1) * 100
        if d == 5:
            return (cl / base - 1) * 100
    return None


def main():
    store = K.load_store_sanitized()[0] if hasattr(K, 'load_store_sanitized') else K.load_store()
    if os.path.isfile(HIST):
        recs = [json.loads(l) for l in open(HIST, encoding='utf-8') if l.strip()]
    else:
        # 无雷达历史时，用「抄底信号」现算样本（2018 起，每 10 个交易日采一次）
        recs = []
        for code, ent in store.items():
            sn = ent.get('snaps') or []
            if len(sn) < 80:
                continue
            c = [float(x.get('close') or 0) for x in sn]
            for i in range(60, len(sn) - 6, 10):
                if str(sn[i].get('date'))[:10] < '2018-01-01':
                    continue
                streak = 0
                for k in range(i, max(0, i - 15), -1):
                    if c[k] < c[k-1]: streak += 1
                    else: break
                if streak < 5:
                    continue
                recs.append({'date': str(sn[i].get('date'))[:10],
                             'items': [{'code': code}]})
    rules = ['tp3', 'tp5', 'tp3sl3', 'tp5sl3', 'sl3', 'rsi80', 'wr80', 'bb90', 'macd_dead', 'obv_down', 'mix', 'close5']
    out = {}
    for r in rules:
        rets = []
        for rec in recs:
            d0 = str(rec.get('date'))[:10]
            for it in (rec.get('items') or []):
                sn = (store.get(it.get('code')) or {}).get('snaps') or []
                idx = next((i for i, x in enumerate(sn) if str(x.get('date'))[:10] == d0), None)
                if idx is None:
                    continue
                x = simulate(it.get('code'), sn, idx, r if r != 'close5' else 'hold')
                if x is not None:
                    rets.append(x)
        if not rets:
            out[r] = {'n': 0}; continue
        w = [x for x in rets if x > 0]; l = [-x for x in rets if x <= 0]
        out[r] = {'n': len(rets), 'win%': round(len(w) / len(rets) * 100, 1),
                  'avg%': round(sum(rets) / len(rets), 2),
                  'pl': round((sum(w) / len(w)) / (sum(l) / len(l)), 2) if w and l else None,
                  'median%': round(statistics.median(rets), 2)}
    print('%-10s %6s %9s %9s %8s %8s' % ('规则', 'n', '胜率', '均收益', '盈亏比', '中位'))
    for r in rules:
        v = out[r]
        print('%-10s %6s %8s %9s %8s %8s' % (r, v.get('n'), v.get('win%'), v.get('avg%'), v.get('pl'), v.get('median%')))
    p = os.path.join(ROOT, 'data', 'stats', 'exit_rule_bt.json')
    json.dump({'generated': time.strftime('%Y-%m-%d %H:%M:%S'), 'rules': out}, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('->', p)


if __name__ == '__main__':
    main()
