# -*- coding: utf-8 -*-
"""斜率 / 放量 / 低位 过滤对 WBO 买点「D+1~D+5 峰值达标率」的 A/B（2026-12-13）

口径（用户 2026-11-03 定）：合格 = 买入后 D+1~D+5 任一日最高价 ≥ 买入价 × (1+0.2%)；
兑现 = 同期最高价 ≥ 买入价 × 1.03。
买入假设：信号次日开盘。

对比：base（现役 is_buy） / +斜率（is_buy 的 slope=True） / +放量（量 ≥1.5×前5日均量）
      / +低位（BB %b ≤0.3 或 pos60 ≤0.25） / 三者叠加。

用法：python smalltools/bt/slope_volume_gate_bt.py [--stocks 300] [--bars 120]
"""
import argparse
import json
import os
import statistics
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, 'smalltools'))
os.chdir(ROOT)

from kline import kline_store as KS               # noqa: E402
from wave.wave_main_battle import is_buy as wbo_buy  # noqa: E402


def bb_pctb(closes, n=20, k=2):
    if len(closes) < n:
        return None
    win = closes[-n:]
    ma = sum(win) / n
    sd = statistics.pstdev(win)
    if sd <= 0:
        return None
    up, lo = ma + k * sd, ma - k * sd
    return (closes[-1] - lo) / (up - lo)


def pos60(closes):
    if len(closes) < 60:
        return None
    lo, hi = min(closes[-60:]), max(closes[-60:])
    return (closes[-1] - lo) / (hi - lo) if hi > lo else None


def hi5(snaps, i):
    """信号在 i，次日开盘买入，返回 D+1~D+5 最高涨幅%。"""
    if i + 1 >= len(snaps):
        return None
    entry = float(snaps[i + 1].get('open') or 0) or float(snaps[i + 1].get('close') or 0)
    if entry <= 0:
        return None
    hi = None
    for s in snaps[i + 1:i + 6]:
        h = float(s.get('high') or 0)
        if h > 0:
            v = (h / entry - 1) * 100
            hi = v if hi is None else max(hi, v)
    return hi


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--stocks', type=int, default=300)
    ap.add_argument('--bars', type=int, default=120)
    a = ap.parse_args()
    print('加载行情库…')
    store = KS.load_store_sanitized()[0] if hasattr(KS, 'load_store_sanitized') else KS.load_store()
    codes = [c for c in store
             if not c.startswith(('sh000', 'sz399')) and (store.get(c) or {}).get('snaps')]
    codes = codes[:a.stocks]
    print('股票 %d 只，每只扫末 %d 根' % (len(codes), a.bars))

    groups = {k: [] for k in ('base', 'slope', 'vol', 'low', 'all3')}
    t0 = time.time()
    n_sig = 0
    for ci, code in enumerate(codes):
        snaps = [s for s in (store.get(code) or {}).get('snaps') or []
                 if float(s.get('close') or 0) > 0]
        if len(snaps) < 100:
            continue
        start = max(35, len(snaps) - a.bars)
        for i in range(start, len(snaps) - 1):
            try:
                if not wbo_buy(snaps[:i + 1], i):
                    continue
            except Exception:
                continue
            h = hi5(snaps, i)
            if h is None:
                continue
            n_sig += 1
            groups['base'].append(h)
            closes = [float(s['close']) for s in snaps[:i + 1]]
            vols = [float(s.get('volume') or 0) for s in snaps[:i + 1]]
            # 斜率：MA5 近 5 日抬升
            slope_ok = len(closes) >= 10 and \
                (sum(closes[-5:]) / 5) > (sum(closes[-10:-5]) / 5)
            # 放量：当日量 ≥ 1.5×前 5 日均量
            vol_ok = len(vols) >= 6 and vols[-1] >= 1.5 * (sum(vols[-6:-1]) / 5)
            b = bb_pctb(closes)
            p = pos60(closes)
            low_ok = (b is not None and b <= 0.30) or (p is not None and p <= 0.25)
            if slope_ok:
                groups['slope'].append(h)
            if vol_ok:
                groups['vol'].append(h)
            if low_ok:
                groups['low'].append(h)
            if slope_ok and vol_ok and low_ok:
                groups['all3'].append(h)
        if (ci + 1) % 50 == 0:
            print('  %d/%d 已扫，信号 %d，%.0fs' % (ci + 1, len(codes), n_sig, time.time() - t0),
                  flush=True)

    print('\n信号数 %d，耗时 %.0fs' % (n_sig, time.time() - t0))
    print('%-8s %6s %9s %9s %9s' % ('组', 'n', '合格%', '兑现3%', '均值hi%'))
    out = {}
    for k, v in groups.items():
        if not v:
            continue
        ok = 100.0 * sum(1 for x in v if x >= 0.2) / len(v)
        hit = 100.0 * sum(1 for x in v if x >= 3.0) / len(v)
        avg = sum(v) / len(v)
        out[k] = dict(n=len(v), qual=round(ok, 1), hit3=round(hit, 1), avg_hi=round(avg, 2))
        print('%-8s %6d %9.1f %9.1f %+9.2f' % (k, len(v), ok, hit, avg))
    p = os.path.join(ROOT, 'data', 'stats', 'slope_volume_gate_bt.json')
    os.makedirs(os.path.dirname(p), exist_ok=True)
    json.dump({'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'stocks': len(codes),
               'bars': a.bars, 'groups': out}, open(p, 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    print('已写', p)


if __name__ == '__main__':
    main()
