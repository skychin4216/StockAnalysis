# -*- coding: utf-8 -*-
"""REG 监管闸 + 首板质量分的有效性回测（2026-12-04）。

事件：全池「当日涨停」的交易日（2016 起）
分组：REG（0/1/2，用 `leader/reg_gate.py` 同口径）→ 前向 20 日收益
目的：验证「REG2 禁新开」是否真的该禁。
"""
import argparse, json, os, sys, statistics, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS); sys.path.insert(0, ROOT)
from kline import kline_store as K
from leader import leader_score as LS
from leader import reg_gate as RG


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--start', default='2016-01-01')
    ap.add_argument('--fwd', type=int, default=20)
    a = ap.parse_args()
    store = K.load_store_sanitized()[0] if hasattr(K, 'load_store_sanitized') else K.load_store()
    buckets = {0: [], 1: [], 2: []}
    t0 = time.time()
    for code, ent in store.items():
        sn = ent.get('snaps') or []
        if len(sn) < 60:
            continue
        c = [float(s.get('close') or 0) for s in sn]
        for i in range(40, len(sn) - a.fwd - 1):
            if str(sn[i].get('date'))[:10] < a.start or c[i] <= 0 or c[i - 1] <= 0:
                continue
            if not LS._is_limit(sn[i], c[i - 1], code):
                continue
            reg, _ = RG.reg_of(sn[:i + 1], code)
            r = c[i + a.fwd] / c[i] - 1.0
            buckets[reg].append(r)
    out = {'generated': time.strftime('%Y-%m-%d %H:%M:%S'), 'fwd': a.fwd, 'groups': {}}
    print('涨停事件分组（fwd%d）' % a.fwd)
    print('%-5s %8s %9s %8s' % ('REG', 'n', '均值', '胜率'))
    for k, arr in buckets.items():
        if len(arr) < 30:
            out['groups'][str(k)] = {'n': len(arr)}
            print('%-5s %8d %9s %8s' % (k, len(arr), '—', '—'))
            continue
        mean = sum(arr) / len(arr) * 100
        win = sum(1 for x in arr if x > 0) / len(arr) * 100
        out['groups'][str(k)] = {'n': len(arr), 'mean': round(mean, 2), 'win': round(win, 1)}
        print('%-5s %8d %8.2f%% %7.1f%%' % (k, len(arr), mean, win))
    p = os.path.join(ROOT, 'data', 'stats', 'reg_gate_bt.json')
    json.dump(out, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('耗时 %.0fs -> %s' % (time.time() - t0, p))


if __name__ == '__main__':
    main()
