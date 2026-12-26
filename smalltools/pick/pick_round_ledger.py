# -*- coding: utf-8 -*-
"""每轮选股的「具体时刻 + 分钟 + 价格」台账（2026-12-07 用户要求）。

此前 `pick_ledger.jsonl` 只在 15:00 自检时写一条（asof=日期、recorded_at 秒、
picks[].close 常为 null），无法回答「这票是哪一轮、几点几分、什么价入选」。
本模块在 `push_bundle.publish_push_bundle()` 统一出口记录**每一轮推送**：

  data/selection_records/engine_live/pick_round_ledger.jsonl
    {"ts":"2026-12-07 09:35:12","minute":"09:35","asof":"2026-12-07",
     "reason":"round","picks":[{"code":"sh600048","name":"保利发展",
     "period":"短线","source":"dag+round","price":5.03,"price_src":"rt_quote",
     "picked_at":"2026-12-07 09:35:12"}]}

同时把 `pick_meta`（按代码查 picked_at/picked_price）挂到 `push_latest.json` 顶层，
APK `PcCandidateBridge` 读取后用真实入选时刻/价格落 `ai_selected_stock`
（created_at/buy_price），避免 APK 只拿到「当天」和表里的占位价。
"""
from __future__ import annotations

import datetime
import io
import json
import os
import re
import sys

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

LEDGER = os.path.join(ROOT, 'data', 'selection_records', 'engine_live',
                      'pick_round_ledger.jsonl')
PUSH_LATEST = os.path.join(ROOT, 'data', 'push_latest.json')
_DEDUP = set()


def _norm(code):
    c = str(code or '').strip().lower().replace(' ', '')
    m = re.search(r'(\d{6})', c)
    if not m:
        return ''
    d = m.group(1)
    if c.startswith(('sh', 'sz', 'bj')):
        return c[:2] + d
    return ('sh' if d[0] in '69' else 'bj' if d[0] == '8' else 'sz') + d


def _price_map(codes):
    """实时价优先（腾讯 qt.gtimg，10s 超时）；失败时返回空，由调用方回退。"""
    try:
        from market.rt_quote import rt_quote
        q = rt_quote(list(codes)) or {}
        return {k: float(v.get('price') or 0) for k, v in q.items()
                if isinstance(v, dict) and float(v.get('price') or 0) > 0}
    except Exception:
        return {}


def _parse_num(s):
    m = re.search(r'\d+(?:\.\d+)?', str(s or ''))
    try:
        v = float(m.group(0)) if m else 0.0
        return v if v > 0 else 0.0
    except Exception:
        return 0.0


def record(doc=None, reason='', log=print):
    """把本次推送的 picks 落成一条带时刻/价格的轮次记录，返回 pick_meta。"""
    try:
        if doc is None:
            if not os.path.isfile(PUSH_LATEST):
                return None
            doc = json.load(io.open(PUSH_LATEST, encoding='utf-8'))
        picks = (((doc.get('items') or {}).get('picks') or {}).get('rows') or [])
        hdr = [str(h).strip() for h in (((doc.get('items') or {}).get('picks') or {}).get('header') or [])]
        if not picks or not hdr:
            return None
        idx = {h: i for i, h in enumerate(hdr)}
        generated = str(doc.get('generated_at') or '')
        now = datetime.datetime.now()
        ts = generated if len(generated) >= 19 else now.strftime('%Y-%m-%d %H:%M:%S')
        # 推包可能是几小时前的缓存；真实「入选时刻」用本次落账时刻，缓存时刻另存
        stale = False
        try:
            stale = (now - datetime.datetime.strptime(ts[:19], '%Y-%m-%d %H:%M:%S')).total_seconds() > 600
        except Exception:
            stale = True
        if stale:
            ts = now.strftime('%Y-%m-%d %H:%M:%S')
        key = (ts, reason, tuple(str(r)[:80] for r in picks[:3]))
        if key in _DEDUP:
            return None
        _DEDUP.add(key)
        if len(_DEDUP) > 200:
            _DEDUP.clear()

        def cell(r, *names):
            for n in names:
                i = idx.get(n)
                if i is not None and i < len(r):
                    v = str(r[i] or '').strip()
                    if v and v != '—':
                        return v
            return ''

        raw = []
        for r in picks:
            if not isinstance(r, (list, tuple)):
                continue
            code = _norm(cell(r, '代码', '股票代码', 'secid'))
            if not code:
                continue
            raw.append({
                'code': code,
                'name': cell(r, '名称', '股票名称'),
                'period': cell(r, '周期', '持仓周期') or '短线',
                'source': cell(r, '分段/来源', '来源', '信号来源'),
                'entry_col': cell(r, '入选价', '买点', '现价', '收盘'),
            })
        if not raw:
            return None
        rt = _price_map([x['code'] for x in raw])
        out = []
        meta = {}
        for x in raw:
            price = rt.get(x['code'], 0.0)
            src = 'rt_quote' if price > 0 else ''
            if price <= 0:
                price = _parse_num(x['entry_col'])
                src = 'push_column' if price > 0 else ''
            out.append({'code': x['code'], 'name': x['name'], 'period': x['period'],
                        'source': x['source'], 'price': round(price, 4),
                        'price_src': src, 'picked_at': ts})
            meta[x['code'][-6:]] = {'picked_at': ts, 'picked_price': round(price, 4),
                                    'minute': ts[11:16]}
        row = {'ts': ts, 'minute': ts[11:16], 'asof': str(doc.get('asof') or ts[:10]),
               'bundle_generated_at': generated, 'reason': reason, 'picks': out}
        os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
        with io.open(LEDGER, 'a', encoding='utf-8') as f:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')
        if log:
            log('[pick_round_ledger] %s %s 记录 %d 只（有价 %d）' %
                (ts, reason or 'round', len(out), sum(1 for x in out if x['price'] > 0)))
        return {'updated': ts, 'items': meta}
    except Exception as e:  # 台账失败绝不能阻塞推送
        if log:
            log('[pick_round_ledger] 跳过: %s' % str(e)[:120])
        return None


def attach(doc, meta):
    """把 pick_meta 挂到推包（APK 端据此取真实入选时刻/价格）。

    2026-12-25：必须 **合并** 而非覆盖 —— pick_quality_gate.filter_rows 已先写入
    buy_resonance/sell_resonance/kline_date/signal_time/signal_price，直接
    doc['pick_meta'] = meta 会抹掉共振字段，导致 APK 读到 buyResonance=-1。
    """
    if not meta or not isinstance(doc, dict):
        return doc
    old = doc.get('pick_meta')
    if not isinstance(old, dict):
        old = {}
        doc['pick_meta'] = old
    items = old.get('items')
    if not isinstance(items, dict):
        items = {}
        old['items'] = items
    for k, v in (meta.get('items') or {}).items():
        if not isinstance(v, dict):
            continue
        cur = items.get(k)
        if not isinstance(cur, dict):
            cur = {}
            items[k] = cur
        cur.update(v)
    if meta.get('updated'):
        old['updated'] = meta['updated']
    return doc
