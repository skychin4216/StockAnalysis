# -*- coding: utf-8 -*-
"""持仓「冲高回落」提醒（含 ETF/LOF —— 2026-12-13）

背景：`short_t_exit` 按用户口径把 ETF/LOF/可转债（5/1/9 开头）排除在短T之外，
结果像 588170 这种「几天内冲到 0.938 又回落」的持仓完全没有信号。本模块用**实时价**
（腾讯 rt_quote 的 price/high/pre_close，不需要日线，ETF 也能算）补一个提醒：

  ① 高位回撤：浮盈 ≥ RET_MIN（默认 8%）且 当前价距「持仓期最高」回撤 ≥ PULLBACK（默认 2%）
  ② 日内冲高：今日最高涨幅 ≥ DAY_SPIKE（默认 5%）且 当前距今日最高回撤 ≥ DAY_PULL（默认 1.5%）

只输出提醒（写 data/positions_alert.json + 打印），**不自动下单**；
需要自动卖时另接 orders.json（默认不做，ETF 属趋势持有）。

用法：python smalltools/live/position_trail_alert.py [--push]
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

from market.rt_quote import rt_quote  # noqa: E402

RET_MIN = float(os.environ.get('TRAIL_RET_MIN', '8'))        # 浮盈阈值 %
PULLBACK = float(os.environ.get('TRAIL_PULLBACK', '2'))      # 自持仓高点回撤 %
DAY_SPIKE = float(os.environ.get('TRAIL_DAY_SPIKE', '5'))    # 日内最高涨幅 %
DAY_PULL = float(os.environ.get('TRAIL_DAY_PULL', '1.5'))    # 自日内高点回撤 %
OUT = os.path.join(ROOT, 'data', 'positions_alert.json')
PEAK = os.path.join(ROOT, 'data', 'positions_peak.json')   # 持仓期最高价（跨日累积）


def _norm(c):
    """裸码 → 带前缀。⚠ 5 开头是**上交所 ETF**（sh5xxxxx），不能落 bj
    （2026-12-13 修：原来 588170 被写成 bj588170，行情取不到、提醒直接漏掉）。"""
    c = str(c or '').strip().lower()
    if len(c) == 6 and c.isdigit():
        if c[0] in '569':          # 6 沪股 / 5 沪 ETF·基金 / 9 B股
            return 'sh' + c
        if c[0] in '031':          # 0 深主板 / 3 创业 / 1 深 ETF·基金
            return 'sz' + c
        return 'bj' + c
    return c


def load_peaks():
    try:
        return json.load(open(PEAK, encoding='utf-8')) or {}
    except Exception:
        return {}


def save_peaks(peaks):
    try:
        json.dump(peaks, open(PEAK, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass


def hist_peak(code, days=60, since=None):
    """持仓期最高价 + 趋势判断（2026-12-31 修正）。

    ⚠ 2026-12-31 bug 修复：原实现取近 60 根日线最高价（含**买入之前**的高点），
      导致 588170  bought@0.868 却报「距持仓高点 1.035 回撤 −32.7%」，
      金健米业 bought@8.63 报「距高点 17.05 回撤 −54%」——全是买入前历史高点。
    现按 `since=entered_date` 截断，只统计**建仓之后**的高点；无建仓日则不放历史峰值。
    返回 (peak, ma20, ma20_prev, ma60)。数据不足返回 (0, None, None, None)。
    """
    try:
        from kline import kline_store as KS
        est = KS.load_store_for([code]) or {}
        sn = ((est.get(code) or {}).get('snaps') or [])
        if since:
            sn = [s for s in sn if str(s.get('date') or '')[:10] >= str(since)[:10]]
        else:
            sn = sn[-max(days, 60):]
    except Exception:  # noqa: BLE001
        return 0.0, None, None, None
    if len(sn) < 25:
        return (max((float(x.get('high') or 0) for x in sn), default=0.0) if since else 0.0), None, None, None
    closes = [float(x['close']) for x in sn]
    peak = max(float(x.get('high') or 0) for x in sn)
    ma20 = sum(closes[-20:]) / 20.0
    ma20_prev = sum(closes[-25:-5]) / 20.0 if len(closes) >= 25 else ma20
    ma60 = (sum(closes[-60:]) / 60.0) if len(closes) >= 60 else None
    return peak, ma20, ma20_prev, ma60


def load_holdings():
    p = os.path.join(ROOT, 'data', 'holdings.json')
    try:
        rows = json.load(open(p, encoding='utf-8'))
    except Exception:
        return []
    out = []
    for h in rows or []:
        c = _norm(h.get('code'))
        qty = int(h.get('qty') or h.get('shares') or 0)
        # 2026-12-31：多数台账把成本写在 avg（cost 为空），原只读 cost→cost=0 导致假报警
        cost = float(h.get('avg') or h.get('cost') or 0)
        if c and qty > 0:
            out.append({'code': c, 'name': h.get('name') or c,
                        'qty': qty, 'cost': cost, 'account': h.get('account') or '',
                        'entered_date': str(h.get('entered_date') or '')[:10],
                        'mode': str(h.get('mode') or 'manual').strip().lower()})
    return out


def eval_alerts(holds, quotes, peak_map=None):
    """返回 [{code,name,kind,price,cost,pnl%,high,day_high%,from_high%,msg}]。"""
    peak_map = {} if peak_map is None else peak_map
    out = []
    for h in holds:
        q = quotes.get(h['code']) or {}
        px = float(q.get('price') or 0)
        if px <= 0:
            continue
        day_high = float(q.get('high') or 0) or px
        pre = float(q.get('pre_close') or 0) or px
        cost = h['cost'] or px
        pnl = (px / cost - 1) * 100
        # 持仓期高点：仅建仓日之后的历史峰值 ∪ 建仓后跨日累积 ∪ 今日最高（绝不纳入买入前高点）
        since = h.get('entered_date') or ''
        _hp, _ma20, _ma20p, _ma60 = hist_peak(h['code'], since=since)
        _prev = peak_map.get(h['code'])
        _stored_peak = 0.0
        if isinstance(_prev, dict):
            if str(_prev.get('since') or '') == since:
                _stored_peak = float(_prev.get('peak') or 0)
        else:
            _stored_peak = 0.0   # 旧格式无建仓日污染值（如 588170=1.035/金健米业=17.05）一律丢弃
        # 建仓后日线高点为准；仅当无日线时才回落跨日累积值，避免旧污染 peak 永久残留
        peak = max(_hp, day_high, px, (_stored_peak if _hp <= 0 else 0.0))
        peak_map[h['code']] = {'peak': peak, 'since': since, 'cost': cost}
        from_peak = (px / peak - 1) * 100 if peak > 0 else 0.0
        day_gain = (day_high / pre - 1) * 100 if pre > 0 else 0.0
        day_pull = (px / day_high - 1) * 100 if day_high > 0 else 0.0
        # 用「持仓期最高点对应的浮盈」判定，而不是当前浮盈 —— 否则利润回吐光就永远不报警
        # 成本缺失（holdings 里 cost=0/空）时不能用峰值算浮盈，否则全是假报警
        _has_cost = float(h.get('cost') or 0) > 0
        peak_pnl = ((peak / cost - 1) * 100) if _has_cost else pnl
        kind = None
        # 趋势转弱（ETF 是趋势持有口径 → 破 MA20 且 MA20 走平/下行才是卖点，2026-12-13）
        trend_weak = bool(_ma20 and _ma20p and px < _ma20 and _ma20 <= _ma20p)
        if _has_cost and peak_pnl >= RET_MIN and from_peak <= -PULLBACK:
            kind = '高位回撤'
        elif day_gain >= DAY_SPIKE and day_pull <= -DAY_PULL:
            kind = '日内冲高回落'
        elif trend_weak and pnl <= 0:
            kind = '趋势转弱（破MA20且MA20不走高）'
        if not kind:
            continue
        out.append({
            'code': h['code'], 'name': h['name'], 'account': h['account'], 'kind': kind,
            'price': round(px, 3), 'cost': round(cost, 3), 'pnl_pct': round(pnl, 2),
            'day_high': round(day_high, 3), 'day_gain_pct': round(day_gain, 2),
            'from_peak_pct': round(from_peak, 2), 'peak': round(peak, 3),
            'ma20': round(_ma20, 3) if _ma20 else None,
            'trend_weak': bool(_ma20 and _ma20p and px < _ma20 and _ma20 <= _ma20p),
            'peak_pnl_pct': round(peak_pnl, 2),
            'msg': ('%s %s：现价 %.3f，浮盈 %+.1f%%（最高浮盈 %+.1f%%），距持仓高点 %.3f 回撤 %.1f%%（%s）'
                    % (h['name'], h['code'], px, pnl, peak_pnl, peak, from_peak, kind)),
        })
    return out


def run(push=False):
    holds = load_holdings()
    if not holds:
        print('无持仓')
        return []
    q = rt_quote([h['code'] for h in holds]) or {}
    peaks = load_peaks()
    alerts = eval_alerts(holds, q, peaks)
    save_peaks(peaks)
    doc = {'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'n_holdings': len(holds),
           'alerts': alerts}
    try:
        json.dump(doc, open(OUT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass
    if alerts:
        for a in alerts:
            print('⚠ ' + a['msg'])
        if push:
            try:
                from push import push_channel
                # 2026-12-16 修：push_channel 无 send()（重构后统一入口是
                # push(title, content, cfg)）→ 旧调用恒抛 AttributeError，
                # 持仓「冲高回落提醒」通道全丢（只在日志里看到「推送失败」）。
                push_channel.push('持仓冲高回落提醒',
                                  '\n'.join('⚠ ' + a['msg'] for a in alerts),
                                  push_channel.load_notify_cfg(),
                                  kind="signal")
            except Exception as e:  # noqa: BLE001
                print('推送失败:', str(e)[:100])
    else:
        print('无冲高回落提醒（持仓 %d 只）' % len(holds))
    return alerts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--push', action='store_true', help='同时推送到手机')
    a = ap.parse_args()
    run(push=a.push)


if __name__ == '__main__':
    main()
