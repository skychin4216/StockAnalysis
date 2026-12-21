# -*- coding: utf-8 -*-
"""ETF/LOF 专用做T信号（2026-12-13 用户口径：不再一律跳过）

个股那套 ±% 分档对 ETF 不合适（波动小、容易被噪声打掉），改用**趋势 + 回撤**三条件：

  ① 趋势转弱（卖）：close < MA20 且 MA20 不再走高
  ② 峰值回撤（高抛）：持仓期最高价回撤 ≥ 2.5%（且最高浮盈 ≥ 5%）
  ③ 回踩不破 + 放量（低吸/回补）：low ≤ MA20×1.01 且 close ≥ MA20 且 量 ≥1.5×5日均量

动作：
  - `ETF_T_MODE=report`（默认）只输出信号到 data/etf_t_signals.json + 打印
  - `ETF_T_MODE=on` 且 `TRADE_LIVE=1`（模拟盘）时，把信号写进
    `data/qmt_bridge/orders.json`（tag=ETF_T，数量=持仓的 25%，不追价），由 QMT 执行
  - 任何情况下都不改 QMT 策略文件

用法：python smalltools/live/etf_t_signal.py [--push]
"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

PULLBACK = float(os.environ.get('ETF_T_PULLBACK', '2.5'))   # 峰值回撤 %
PEAK_MIN = float(os.environ.get('ETF_T_PEAK_MIN', '5'))     # 最高浮盈门槛 %
VOL_MULT = float(os.environ.get('ETF_T_VOL_MULT', '1.5'))
OUT = os.path.join(ROOT, 'data', 'etf_t_signals.json')
PEAK = os.path.join(ROOT, 'data', 'positions_peak.json')
ORDERS = os.path.join(ROOT, 'data', 'qmt_bridge', 'orders.json')


def is_fund_like(code):
    c = str(code or '')
    c6 = c[-6:]
    return c6[:1] in ('5', '1', '9')


def _norm(c):
    c = str(c or '').strip().lower()
    if len(c) == 6 and c.isdigit():
        if c[0] in '569':
            return 'sh' + c
        if c[0] in '031':
            return 'sz' + c
        return 'bj' + c
    return c


def _ind(code):
    """近 2 年日线 → MA20/MA20 前值/近 60 根最高/量比。"""
    from kline import kline_store as KS
    st = KS.load_store_for([code]) or {}
    sn = ((st.get(code) or {}).get('snaps') or [])[-120:]
    if len(sn) < 25:
        return None
    cl = [float(x['close']) for x in sn]
    vol = [float(x.get('volume') or 0) for x in sn]
    ma20 = sum(cl[-20:]) / 20.0
    ma20_prev = sum(cl[-25:-5]) / 20.0 if len(cl) >= 25 else ma20
    peak = max(float(x.get('high') or 0) for x in sn[-60:])
    vma = (sum(vol[-6:-1]) / 5.0) if len(vol) >= 6 else 0
    return {'close': cl[-1], 'low': float(sn[-1].get('low') or cl[-1]),
            'ma20': ma20, 'ma20_prev': ma20_prev, 'peak': peak,
            'vr': (vol[-1] / vma) if vma > 0 else 0.0}


def run(push=False, exec_orders=False):
    from live.position_trail_alert import load_holdings, load_peaks
    def _is_manual(h):
        try:
            from t.t_range import mode_of_holding as _mo
            return _mo(h) == 'manual'
        except Exception:
            return str((h or {}).get('mode') or 'manual').strip().lower() not in ('tt', 'un', 'swing')
    holds = [h for h in load_holdings() if is_fund_like(h['code']) and not _is_manual(h)]
    peaks = load_peaks()
    sigs = []
    for h in holds:
        d = _ind(h['code'])
        if not d:
            continue
        peak = max(float(peaks.get(h['code']) or 0), d['peak'], d['close'])
        peaks[h['code']] = peak
        cost = h['cost'] or d['close']
        pnl = (d['close'] / cost - 1) * 100
        peak_pnl = (peak / cost - 1) * 100
        from_peak = (d['close'] / peak - 1) * 100 if peak > 0 else 0.0
        side = None
        why = ''
        if d['close'] < d['ma20'] and d['ma20'] <= d['ma20_prev'] and pnl <= 0:
            side, why = 'sell', '趋势转弱(破MA20且MA20不走高)'
        elif peak_pnl >= PEAK_MIN and from_peak <= -PULLBACK:
            side, why = 'sell', '峰值回撤%.1f%%(最高浮盈%+.1f%%)' % (from_peak, peak_pnl)
        elif d['low'] <= d['ma20'] * 1.01 and d['close'] >= d['ma20'] and d['vr'] >= VOL_MULT:
            side, why = 'buy', '回踩MA20不破+放量%.1f×' % d['vr']
        if not side:
            continue
        qty = int(h['qty'] * 0.25 // 100 * 100) if side == 'sell' else int(h['qty'] * 0.25 // 100 * 100)
        sigs.append({'code': h['code'], 'name': h['name'], 'side': side, 'qty': qty,
                     'price': round(d['close'], 3), 'why': why,
                     'pnl_pct': round(pnl, 2), 'ma20': round(d['ma20'], 3)})
    doc = {'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'mode': os.environ.get('ETF_T_MODE', 'report'),
           'signals': sigs}
    try:
        json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass
    for s in sigs:
        print('ETF %s %s %s 数量%d 价%.3f ← %s' % (
            s['side'].upper(), s['name'], s['code'], s['qty'], s['price'], s['why']))
    if not sigs:
        print('ETF 做T：无信号（ETF 持仓 %d 只）' % len(holds))
    # 写订单（仅模拟盘 + 显式开启）
    mode = os.environ.get('ETF_T_MODE', 'report').lower()
    if exec_orders and mode == 'on' and str(os.environ.get('TRADE_LIVE', '0')) == '1' and sigs:
        try:
            doc = json.load(open(ORDERS, encoding='utf-8'))
        except Exception:  # noqa: BLE001
            doc = {'meta': {'live': True, 'sim': True}, 'orders': []}
        for s in sigs:
            doc.setdefault('orders', []).append({
                'ts': time.strftime('%Y-%m-%d %H:%M:%S'),
                'qmt_code': s['code'][-6:] + ('.SH' if s['code'].startswith('sh') else '.SZ'),
                'code': s['code'], 'name': s['name'], 'side': s['side'],
                'price': s['price'], 'qty': s['qty'], 'tag': 'ETF_T',
                'reason': 'ETF做T：' + s['why'], 'consumed': False})
        doc['updated'] = time.strftime('%Y-%m-%d %H:%M:%S')
        tmp = ORDERS + '.tmp'
        json.dump(doc, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False)
        os.replace(tmp, ORDERS)
        print('已写入 %d 笔 ETF_T 订单（模拟盘）' % len(sigs))
    if push and sigs:
        try:
            from push import push_channel
            # 2026-12-16 修：push_channel 无 send()，统一入口是 push(title, content, cfg)
            push_channel.push('ETF 做T信号',
                              '\n'.join(
                                  'ETF %s %s %s ← %s' % (s['side'], s['name'], s['code'], s['why'])
                                  for s in sigs),
                              push_channel.load_notify_cfg(),
                              kind="signal")
        except Exception as e:  # noqa: BLE001
            print('推送失败:', str(e)[:100])
    return sigs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--push', action='store_true')
    ap.add_argument('--exec', action='store_true', help='ETF_T_MODE=on 且 TRADE_LIVE=1 时写订单')
    a = ap.parse_args()
    run(push=a.push, exec_orders=a.exec)


if __name__ == '__main__':
    main()
