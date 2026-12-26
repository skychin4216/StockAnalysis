# -*- coding: utf-8 -*-
"""选股硬门槛：共振买信号≥3 + K线必须到当日 + 记录信号时间/价格（2026-12-23）。

用户口径（2026-12-23）：
  「选出来的股票，共振信号数目必须大于等于 3，并且 K 线数据一定要更新到当日。
   并且你要记录买入信号（或者卖出信号）的时间点和价格。」

用户口径（2026-12-25 收紧）：「不能出现卖信号吧，必须只有买入信号，且买入信号 ≥ 3」。
用户口径（2026-12-26 信号日细化）：信号日当天「买信号>=3 且 当天无卖点」；同日出现卖点→买点失效；
  次日出现卖点信号且价格下跌（次日收盘<信号日收盘）→前一日买点失效。K线末根=当日。

单一事实源，PC 选股（wbo_short / push_bundle）与 APK 消费共用：
  · check(code, asof)：合并主库分片 + 短线库 + QMT 当日 kline_export，取最新日线；
    末根日期必须等于 asof（最近交易日），且 resonance_gate.state_of_snaps 满足
    信号日口径 + active_buy=True。
  · filter_rows(doc)：过滤 push_latest.items.picks.rows，并把每只入选票的
    「信号时间 + 信号价 + 买卖共振数 + K线日期」写进 data/records/resonance_signals.jsonl
    与 doc['pick_meta']['items'][c6]，供 APK 落表/展示。

用法：
  python smalltools/push/pick_quality_gate.py --check 300674,003021,002432
"""
import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOOLS = os.path.join(ROOT, 'smalltools')
for _p in (TOOLS, ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
BR = os.path.join(ROOT, 'data', 'qmt_bridge')
LEDGER = os.path.join(ROOT, 'data', 'records', 'resonance_signals.jsonl')
MIN_BUY = 3
_CACHE = {}
_CACHE_AT = {}
_CACHE_TTL = 60.0   # 秒：常驻进程里当日 K 线盘中会更新，不能一次缓存管一整天


def full_code(code):
    s = str(code or '').strip().lower()
    d = ''.join(ch for ch in s if ch.isdigit())[-6:]
    if len(d) != 6:
        return ''
    if s.startswith('sh') or s.endswith('.sh'):
        return 'sh' + d
    if s.startswith('sz') or s.endswith('.sz'):
        return 'sz' + d
    if s.startswith('bj') or s.endswith('.bj'):
        return 'bj' + d
    return ('sh' if d[0] in '569' else ('bj' if d[0] in '48' else 'sz')) + d


def _iso(d):
    s = str(d or '').replace('-', '')[:8]
    return '%s-%s-%s' % (s[:4], s[4:6], s[6:8]) if len(s) == 8 else ''


def _merge_snaps(code, asof):
    """主库分片 + 短线库 + QMT 当日导出，按日期取并集（最新优先），日期统一 YYYY-MM-DD。"""
    key = (code, _iso(asof))
    if key in _CACHE and time.time() - _CACHE_AT.get(key, 0.0) < _CACHE_TTL:
        return _CACHE[key]
    by = {}

    def _add(r, prefer_new=False):
        d = _iso((r or {}).get('date'))
        if not d:
            return
        if prefer_new:
            if d not in by or d > max(by):
                by[d] = r
        else:
            by[d] = r

    try:
        from kline import kline_store as KS
        st = KS.load_store_for([code], bars=400) or {}
        for k, v in st.items():
            if str(k)[-6:] == code[-6:]:
                for r in (v or {}).get('snaps') or []:
                    _add(r)
    except Exception:  # noqa: BLE001
        pass
    try:
        from ingest import dynamic_kline as DK
        sh = DK.load_short_store() or {}
        for k, v in sh.items():
            if str(k)[-6:] == code[-6:]:
                for r in (v or {}).get('snaps') or []:
                    _add(r, prefer_new=True)
    except Exception:  # noqa: BLE001
        pass
    try:
        p = os.path.join(BR, 'kline_export.json')
        if os.path.isfile(p):
            q = json.load(open(p, encoding='utf-8')) or {}
            sym = code[-6:] + ('.SH' if code.startswith('sh') else ('.BJ' if code.startswith('bj') else '.SZ'))
            for r in (q.get('bars') or {}).get(sym) or []:
                if not asof or _iso(r.get('date')) <= _iso(asof):
                    _add(r)
    except Exception:  # noqa: BLE001
        pass
    snaps = []
    for d in sorted(by):
        r = dict(by[d])
        r['date'] = d
        if float(r.get('close') or 0) > 0:
            snaps.append(r)
    _CACHE[key] = snaps
    _CACHE_AT[key] = time.time()
    return snaps


def check(code, asof=None, min_buy=MIN_BUY, snaps=None):
    """返回硬门槛判定 + 买卖共振数 + K线日期 + 信号价。

    2026-12-26：新增可选 `snaps`（调用方传入 asof 切片日线）。生产不传时仍走
    `_merge_snaps` 最新合并口径；回测传 asof 切片，杜绝读最新全量库造成未来函数/全灭。
    """
    full = full_code(code)
    if not full:
        return {'ok': False, 'reason': '代码非法', 'buy_strength': 0, 'sell_strength': 0}
    snaps = list(snaps) if snaps is not None else _merge_snaps(full, asof)
    if asof:
        snaps = [r for r in snaps if _iso(r.get('date')) <= _iso(asof)]
    if len(snaps) < 40:
        return {'ok': False, 'reason': '日线不足(%d根)' % len(snaps), 'buy_strength': 0, 'sell_strength': 0}
    last = _iso(snaps[-1].get('date')) or str(snaps[-1].get('date') or '')[:10]
    asof = _iso(asof) or last
    if last != asof:
        return {'ok': False, 'reason': 'K线未更新到当日(%s<%s)' % (last, asof),
                'kline_date': last, 'buy_strength': 0, 'sell_strength': 0}
    try:
        from resonance import resonance_gate as RG
        st = RG.state_of_snaps(snaps, min_strong=min_buy)
    except Exception as e:  # noqa: BLE001
        return {'ok': False, 'reason': '共振计算失败:%s' % str(e)[:60],
                'kline_date': last, 'buy_strength': 0, 'sell_strength': 0}
    if not st:
        return {'ok': False, 'reason': '共振数据不足', 'kline_date': last,
                'buy_strength': 0, 'sell_strength': 0}
    buy, sell = int(st.get('buy_strength') or 0), int(st.get('sell_strength') or 0)
    active = bool(st.get('active_buy'))
    sig_buy = int(st.get('signal_buy') or 0)
    sig_sell = int(st.get('signal_sell') or 0)
    # 2026-12-26 信号日口径（细化）：当天卖=0且买>=3，且次日未出现「有卖点且收盘下跌」→ 失效。
    # active_buy 已按同口径判定「近 fresh 日内存在合格信号日」（只看信号日当天，后视镜不检查）。
    ok = active and RG.signal_day_ok(sig_buy, sig_sell, min_buy)
    if ok:
        reason = ('OK买共振%d/卖0' % sig_buy) if sig_sell == 0 else (
            'OK买%d-卖%d=%d' % (sig_buy, sig_sell, sig_buy - sig_sell))
    elif not active:
        if sell > 0:
            reason = '当日窗口含卖点(卖%d)→同日买点失效' % sell
        elif buy < min_buy:
            reason = '买共振%d<%d' % (buy, min_buy)
        else:
            reason = '买共振已过期或次日卖点+下跌失效(active_buy=False)'
    else:
        reason = '信号日共振未达口径(买%d/卖%d)' % (sig_buy, sig_sell)
    return {'ok': ok, 'reason': reason,
            'code': full, 'kline_date': last, 'buy_strength': buy, 'sell_strength': sell,
            'active_buy': active, 'freshness': st.get('freshness'),
            'signal_date': snaps[-1].get('date'),
            'signal_price': float(snaps[-1].get('close') or 0)}


def record_signal(code, side, price, ts, buy_strength, sell_strength,
                  signal_date='', src='pick_quality_gate'):
    """落盘买卖信号时间+价格台账（data/records/resonance_signals.jsonl）。"""
    os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
    rec = {'ts': ts, 'date': str(signal_date or ts)[:10], 'code': full_code(code),
           'side': side, 'price': float(price or 0), 'buy_strength': int(buy_strength or 0),
           'sell_strength': int(sell_strength or 0), 'src': src}
    line = json.dumps(rec, ensure_ascii=False)
    if os.path.isfile(LEDGER):
        with open(LEDGER, encoding='utf-8') as f:
            if line in f.read():
                return rec
    with open(LEDGER, 'a', encoding='utf-8') as f:
        f.write(line + '\n')
    return rec


def filter_rows(doc):
    """对 push_latest 19列主表做硬门槛过滤 + 追加信号台账 + 补 pick_meta。"""
    sec = ((doc.get('items') or {}).get('picks') or {})
    hdr = sec.get('header') or []
    rows = sec.get('rows') or []
    try:
        ci = hdr.index('代码')
    except ValueError:
        ci = 1
    try:
        pi = hdr.index('入选价')
    except ValueError:
        pi = 10
    asof = str(doc.get('asof') or '')[:10]
    kept, rejects, metas = [], [], {}
    for r in rows:
        if not isinstance(r, list) or len(r) <= ci:
            continue
        c6 = str(r[ci] or '')[-6:]
        chk = check(c6, asof)
        if not chk['ok']:
            rejects.append({'code': c6, 'name': r[0] if r else '', 'reason': chk['reason']})
            continue
        kept.append(r)
        meta = (doc.get('pick_meta') or {}).get('items') or {}
        old = meta.get(c6) or {}
        ts = old.get('picked_at') or time.strftime('%Y-%m-%d %H:%M:%S')
        try:
            px = float(r[pi]) if len(r) > pi else 0
        except (TypeError, ValueError):
            px = 0
        px = px or old.get('picked_price') or chk.get('signal_price') or 0
        metas[c6] = {'signal_time': ts, 'signal_price': px,
                     'buy_resonance': chk['buy_strength'], 'sell_resonance': chk['sell_strength'],
                     'kline_date': chk['kline_date'], 'signal_date': chk.get('signal_date')}
        record_signal(c6, 'buy', px, ts, chk['buy_strength'], chk['sell_strength'],
                      signal_date=chk.get('signal_date'), src='push_latest')
    sec['rows'] = kept
    sec['note'] = (str(sec.get('note') or '') +
                   ' ｜ 硬门槛：信号日买≥3且同日卖点=0（次日卖点+下跌则前日失效）、K线末根=当日；过滤 %d 只' % len(rejects))
    doc.setdefault('pick_meta', {}).setdefault('items', {}).update(metas)
    doc['pick_quality'] = {'asof': asof, 'kept': len(kept), 'rejected': rejects,
                           'ts': time.strftime('%Y-%m-%d %H:%M:%S')}
    return doc, rejects


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--check', help='逗号分隔代码')
    a = ap.parse_args()
    if a.check:
        for c in a.check.split(','):
            print(c, json.dumps(check(c.strip()), ensure_ascii=False))
        return
    print(json.dumps(filter_rows(json.load(open(os.path.join(ROOT, 'data', 'push_latest.json'),
                                              encoding='utf-8')))[1], ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main()
