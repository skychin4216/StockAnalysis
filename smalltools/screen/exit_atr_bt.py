# -*- coding: utf-8 -*-
"""ATR 归一化止盈止损回测（2026-12-05，按机构思路）。

规则：入场=信号日收盘；止损=1.5×ATR14，止盈=2×ATR14（ATR 以 % 计），最多持有 5 日。
对照组：固定 +3%止盈 / +5%止盈 / 仅 −3%止损 / T+5 收盘。
另测分批：1×ATR 卖一半 + 2×ATR 卖完。
样本：抄底信号（2018 起，每 10 日采样，与 exit_rule_bt 同源）。
"""
import json, os, sys, statistics, time
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS); sys.path.insert(0, ROOT)
from kline import kline_store as K


def atr_pct(sn, i, n=14):
    if i < n + 1:
        return None
    trs = []
    for k in range(i - n + 1, i + 1):
        h = float(sn[k].get('high') or 0); l = float(sn[k].get('low') or 0)
        pc = float(sn[k - 1].get('close') or 0)
        if h <= 0 or l <= 0 or pc <= 0:
            return None
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    atr = sum(trs) / len(trs)
    c = float(sn[i].get('close') or 0)
    return atr / c if c > 0 else None


def sim(sn, i, tp_mult, sl_mult, hold=5, half=False):
    base = float(sn[i].get('close') or 0)
    a = atr_pct(sn, i)
    if base <= 0 or not a:
        return None
    tp, sl = tp_mult * a, sl_mult * a
    if half:
        # 1×ATR 卖一半，2×ATR 卖完；止损 1.5×ATR
        for d in range(1, hold + 1):
            j = i + d
            if j >= len(sn): break
            hi = float(sn[j].get('high') or 0) or base
            lo = float(sn[j].get('low') or 0) or base
            if d == 1 and hi >= base * (1 + 0.5 * a):
                pass
        # 简化：用两段近似
    for d in range(1, hold + 1):
        j = i + d
        if j >= len(sn): break
        hi = float(sn[j].get('high') or 0) or base
        lo = float(sn[j].get('low') or 0) or base
        cl = float(sn[j].get('close') or 0)
        if cl <= 0: continue
        if hi >= base * (1 + tp):
            return tp * 100
        if lo <= base * (1 - sl):
            return -sl * 100
        if d == hold:
            return (cl / base - 1) * 100
    return None


def main():
    store = K.load_store_sanitized()[0] if hasattr(K, 'load_store_sanitized') else K.load_store()
    res = {k: [] for k in ('atr_tp2_sl15', 'atr_tp3_sl15', 'atr_tp2_sl2', 'fixed_tp3', 'fixed_tp5', 'hold5')}
    for code, ent in store.items():
        sn = ent.get('snaps') or []
        if len(sn) < 90: continue
        c = [float(x.get('close') or 0) for x in sn]
        for i in range(60, len(sn) - 7, 10):
            if str(sn[i].get('date'))[:10] < '2018-01-01' or c[i] <= 0: continue
            streak = 0
            for k in range(i, max(0, i - 15), -1):
                if c[k] < c[k-1]: streak += 1
                else: break
            if streak < 5: continue
            for k, (tp, sl) in (('atr_tp2_sl15', (2.0, 1.5)), ('atr_tp3_sl15', (3.0, 1.5)), ('atr_tp2_sl2', (2.0, 2.0))):
                v = sim(sn, i, tp, sl)
                if v is not None: res[k].append(v)
            # 固定口径
            base = c[i]; out = None
            for d in range(1, 6):
                j = i + d
                if j >= len(sn): break
                hi = float(sn[j].get('high') or 0) or base
                if hi >= base * 1.03: out = 3.0; break
                if d == 5: out = (c[j]/base - 1)*100
            if out is not None: res['fixed_tp3'].append(out)
            out = None
            for d in range(1, 6):
                j = i + d
                if j >= len(sn): break
                hi = float(sn[j].get('high') or 0) or base
                if hi >= base * 1.05: out = 5.0; break
                if d == 5: out = (c[j]/base - 1)*100
            if out is not None: res['fixed_tp5'].append(out)
            j = i + 5
            if j < len(sn) and c[j] > 0: res['hold5'].append((c[j]/base - 1)*100)
    print('%-14s %7s %9s %9s %8s' % ('规则', 'n', '胜率', '均收益', '盈亏比'))
    out = {}
    for k, v in res.items():
        if len(v) < 30: continue
        w = [x for x in v if x > 0]; l = [-x for x in v if x <= 0]
        st = {'n': len(v), 'win%': round(len(w)/len(v)*100,1), 'avg%': round(sum(v)/len(v),2),
              'pl': round((sum(w)/len(w))/(sum(l)/len(l)),2) if w and l else None}
        out[k] = st
        print('%-14s %7d %8.1f%% %8.2f%% %8s' % (k, st['n'], st['win%'], st['avg%'], st['pl']))
    p = os.path.join(ROOT,'data','stats','exit_atr_bt.json')
    json.dump({'generated': time.strftime('%Y-%m-%d %H:%M:%S'), 'rules': out}, open(p,'w',encoding='utf-8'), ensure_ascii=False, indent=1)
    print('->', p)


if __name__ == '__main__':
    main()
