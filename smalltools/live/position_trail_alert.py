# -*- coding: utf-8 -*-
"""持仓「冲高回落」提醒（2026-12-31 重写，PC 端 1m/3m/5m 分时因果判定）。

用户口径（推翻旧「日内涨幅≥5% 且回落≥1.5% / 趋势转弱」的粗阈值）：
  · 必须**放量拉出阳线 + 股价斜率突然拉升**（1m/3m/5m 分时量比≥1.5、斜率≥+0.6%）；
  · 随后 **OBV / BOLL / 股价斜率均突然向下拐**（OBV 自尖峰回落、%b 自上轨区回落、
    3m/5m 斜率转负）且自峰值回撤 ≥1.0%；
  · 峰值相对**买入成本**必须已有 ≥+2% 浮盈，且**持有 ≥1 个交易日**（建仓当天不提醒）；
  · 仅用建仓日之后的分时/日线，绝不纳入买入前高点；每票每日**不限次**，满足即提醒，
    仅按 600s 节流防刷屏（参考做T信号 cooldown）。

只发提醒、不自动下单；入口 `run(push=True)` 由 holdings_flow_daemon 调用。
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

OUT = os.path.join(ROOT, 'data', 'positions_alert.json')
PEAK = os.path.join(ROOT, 'data', 'positions_peak.json')
SENT = os.path.join(ROOT, 'data', 'records', 'trail_alert_daily.json')

MIN_HOLD_DAYS = 1      # 建仓当天不发，次日起可发
ALERT_COOLDOWN = 600   # 每票节流秒数（不限每日次数，参考做T cooldown）
MIN_PEAK_PNL = 2.0     # 峰值相对成本浮盈 ≥ +2%
MIN_PULLBACK = 1.0     # 自峰值回撤 ≥ 1.0%
RALLY_SLOPE = 0.6      # 放量拉升段 3m/5m 斜率下限 %
RALLY_VR = 1.5         # 放量拉升段量比下限
TURN_SLOPE = -0.30     # 拐头后 3m/5m 斜率上限 %


def _norm(c):
    c = str(c or '').strip().lower()
    if len(c) == 6 and c.isdigit():
        if c[0] in '569':
            return 'sh' + c
        if c[0] in '031':
            return 'sz' + c
        return 'bj' + c
    return c


def _load(p, default=None):
    try:
        with open(p, encoding='utf-8') as f:
            return json.load(f) or default
    except Exception:  # noqa: BLE001
        return default


def load_peaks():
    return _load(PEAK, {}) or {}


def save_peaks(peaks):
    try:
        os.makedirs(os.path.dirname(PEAK), exist_ok=True)
        json.dump(peaks, open(PEAK, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass


def load_holdings():
    rows = _load(os.path.join(ROOT, 'data', 'holdings.json'), []) or []
    out = []
    for h in rows:
        c = _norm(h.get('code'))
        qty = int(h.get('qty') or h.get('shares') or 0)
        cost = float(h.get('avg') or h.get('cost') or 0)
        if c and qty > 0:
            out.append({'code': c, 'name': h.get('name') or c,
                        'qty': qty, 'cost': cost, 'account': h.get('account') or '',
                        'entered_date': str(h.get('entered_date') or '')[:10],
                        'mode': str(h.get('mode') or 'manual').strip().lower()})
    return out


def holding_days(code, entered):
    """按交易日计数：建仓日后经过的日线根数（今天不算满 1 天时返回 0/1）。"""
    if not entered:
        return 999
    try:
        from kline import kline_store as KS
        st = KS.load_store_for([code], bars=400) or {}
        sn = next(iter(st.values())).get('snaps') or []
        dates = sorted(str(s.get('date') or '')[:10] for s in sn)
        return sum(1 for d in dates if entered < d)
    except Exception:  # noqa: BLE001
        return 999


def _bars(code):
    """读当日 1m bar（旧→新）：优先 minute_export.json，再 minute_history/今日.json。"""
    c6 = code[-6:]
    key = c6 + '.SH' if code.startswith('sh') else c6 + '.SZ'
    for p in (os.path.join(ROOT, 'data', 'qmt_bridge', 'minute_export.json'),
              os.path.join(ROOT, 'data', 'minute_history', time.strftime('%Y%m%d') + '.json')):
        d = _load(p, None)
        if not isinstance(d, dict):
            continue
        bars = (d.get('bars') or {}).get(key) or (d.get('bars') or {}).get(code) or []
        if len(bars) >= 20:
            return [b for b in bars if float(b.get('c') or 0) > 0]
    return []


def _intraday_signal(bars, cost):
    """放量阳线拉升→OBV/BB/斜率拐头 因果判定（返回 dict 或 None）。"""
    n = len(bars)
    if n < 25:
        return None
    cl = [float(b.get('c') or 0) for b in bars]
    hi = [float(b.get('h') or c) for b, c in zip(bars, cl)]
    lo = [float(b.get('l') or c) for b, c in zip(bars, cl)]
    vol = [float(b.get('v') or 0) for b in bars]
    # OBV 序列（1m 收盘方向）
    obv = [0.0] * n
    for i in range(1, n):
        obv[i] = obv[i - 1] + (vol[i] if cl[i] > cl[i - 1] else (-vol[i] if cl[i] < cl[i - 1] else 0))
    # BOLL(20,2) 中轨/%b
    boll_b, pctb = [], []
    for i in range(n):
        w = cl[max(0, i - 19):i + 1]
        mid = sum(w) / len(w)
        var = sum((x - mid) ** 2 for x in w) / len(w)
        sd = var ** 0.5
        boll_b.append(mid + 2 * sd)
        pctb.append(((cl[i] - mid) / (2 * sd) * 100) if sd > 0 else 0.0)
    # 在全日 1m 中寻找「放量阳线拉升」的局部尖峰：
    # 要求此前 3m 斜率≥RALLY_SLOPE、3m 量比≥RALLY_VR、且该 bar 为阳线/创近 5 根新高
    peaks = []
    for i in range(12, n - 4):
        slope_up = (cl[i] / cl[i - 3] - 1) * 100
        vr = vol[i] / (sum(vol[i - 13:i - 3]) / 10.0) if sum(vol[i - 13:i - 3]) > 0 else 0
        is_rally = (slope_up >= RALLY_SLOPE and vr >= RALLY_VR
                    and cl[i] >= cl[i - 1] and hi[i] >= max(hi[i - 5:i]))
        if is_rally and (not peaks or i - peaks[-1] >= 6):
            peaks.append(i)
    if not peaks:
        return None
    # 取最近一次满足「峰值有 ≥+2% 浮盈 + 随后 OBV/BB/斜率三者均拐头 + 回撤≥1%」的尖峰
    px = cl[-1]
    for pi in reversed(peaks):
        peak = hi[pi]
        if cost <= 0 or (peak / cost - 1) * 100 < MIN_PEAK_PNL:
            continue
        pull = (px / peak - 1) * 100
        if pull > -MIN_PULLBACK:
            continue
        # 拐头确认：OBV 自尖峰回落、%b 自上轨区回落、3m/5m 斜率转负
        obv_peak = max(obv[pi:min(n, pi + 4)])
        obv_turn = obv[-1] < obv_peak
        pb_peak = max(pctb[pi:min(n, pi + 4)])
        bb_turn = pb_peak > 30 and pctb[-1] < pb_peak - 8
        slope3 = (cl[-1] / cl[-4] - 1) * 100 if n >= 5 else 0.0
        slope5 = (cl[-1] / cl[-6] - 1) * 100 if n >= 6 else 0.0
        slope_turn = slope3 <= TURN_SLOPE or slope5 <= TURN_SLOPE
        if obv_turn and bb_turn and slope_turn:
            return {
                "kind": "冲高回落(放量阳线→OBV/BB/斜率拐头)",
                "peak": round(peak, 3), "pullback_pct": round(pull, 2),
                "peak_pnl_pct": round((peak / cost - 1) * 100, 2),
                "obv_turn": True, "bb_turn": True, "slope_turn": True,
                "slope3_pct": round(slope3, 2),
                "rally_t": str(bars[pi].get('t') or '')[-6:],
            }
    return None


def eval_alerts(holds, quotes, peak_map=None):
    """返回冲高回落提醒列表（PC 1m 分时因果，每票每日不限次、600s 节流）。"""
    peak_map = {} if peak_map is None else peak_map
    sent = _load(SENT, {}) or {}
    now = time.time()
    out = []
    for h in holds:
        code = h['code']
        try:
            last_ts = float(sent.get(code) or 0)
        except (TypeError, ValueError):  # 兼容旧 {date: {code: time}} 结构
            last_ts = 0.0
        if now - last_ts < ALERT_COOLDOWN:
            continue
        q = quotes.get(code) or {}
        px = float(q.get('price') or 0)
        cost = h['cost'] or px
        days = holding_days(code, h.get('entered_date'))
        if days < MIN_HOLD_DAYS or px <= 0 or cost <= 0:
            continue   # 昨天才买入 / 无成本 → 不发冲高回落提醒
        sig = _intraday_signal(_bars(code), cost)
        if not sig:
            continue
        sent[code] = now
        msg = ("⚠ %s %s：放量阳线冲高 %.3f（峰值浮盈 %+.2f%%）后 OBV/BOLL/斜率同步拐头，"
               "自高点回撤 %.2f%% → 现价 %.3f，建议寻找机会卖出" %
               (h['name'], code, sig['peak'], sig['peak_pnl_pct'],
                sig['pullback_pct'], px))
        out.append({'code': code, 'name': h['name'], 'account': h['account'],
                    'kind': sig['kind'], 'price': round(px, 3), 'cost': round(cost, 3),
                    'pnl_pct': round((px / cost - 1) * 100, 2), 'hold_days': days,
                    **sig, 'msg': msg})
    try:
        os.makedirs(os.path.dirname(SENT), exist_ok=True)
        json.dump(sent, open(SENT, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass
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
    doc = {'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'n_holdings': len(holds), 'alerts': alerts}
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
                push_channel.push('持仓冲高回落提醒',
                                  '\n'.join('⚠ ' + a['msg'] for a in alerts),
                                  push_channel.load_notify_cfg(), kind="signal")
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
