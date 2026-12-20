# -*- coding: utf-8 -*-
"""把「需要实时的股票清单」下发给 QMT（2026-12-13）

PC 写 `data/qmt_bridge/tick_request.json`：{codes:[sh600000,...], interval:5}
QMT 侧 `WBO._export_tick` 读它，按批 get_full_tick，写 `tick_export.json`。
PC 的 `rt_quote` 优先读 tick_export（QMT 源），过期/缺票再回落腾讯。

为什么只下发「目标票」而不是全市场：
  800 只 × 5 秒 ≈ 100KB/轮；全市场 5000 只会让 QMT 每轮多 5 倍 IPC + 写盘。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)

BR = os.path.join(ROOT, 'data', 'qmt_bridge')
REQ = os.path.join(BR, 'tick_request.json')


def _norm(c):
    c = str(c or '').strip().lower()
    if len(c) == 6 and c.isdigit():
        if c[0] in '569':
            return 'sh' + c
        if c[0] in '031':
            return 'sz' + c
        return 'bj' + c
    return c


def collect_codes():
    """持仓 + 雷达 TOP10 + 关注池 + 最近选股（去重）。"""
    out = []

    def _add(c):
        c = _norm(c)
        if c and c not in out:
            out.append(c)

    try:
        for h in json.load(open(os.path.join(ROOT, 'data', 'holdings.json'),
                                encoding='utf-8')) or []:
            _add(h.get('code'))
    except Exception:  # noqa: BLE001
        pass
    try:
        d = json.load(open(os.path.join(ROOT, 'data', 'picks', 'ambush_top5.json'),
                           encoding='utf-8'))
        for it in (d.get('items') or []):
            _add(it.get('code'))
    except Exception:  # noqa: BLE001
        pass
    try:
        d = json.load(open(os.path.join(ROOT, 'data', 'picks', 'watch_pool.json'),
                           encoding='utf-8'))
        for it in (d.get('items') or []):
            _add(it.get('code'))
    except Exception:  # noqa: BLE001
        pass
    try:
        p = os.path.join(ROOT, 'data', 'selection_records', 'engine_live',
                         'pick_round_ledger.jsonl')
        lines = open(p, encoding='utf-8').read().strip().splitlines()[-12:]
        for ln in lines:
            try:
                d = json.loads(ln)
            except Exception:  # noqa: BLE001
                continue
            for it in (d.get('picks') or []):
                _add(it.get('code'))
    except Exception:  # noqa: BLE001
        pass
    # 候选宇宙 / 板块取样（股池口径，约 400~600 只）
    for fn in ('candidate_universe.json', 'sector_pool.json'):
        try:
            d = json.load(open(os.path.join(ROOT, 'data', 'picks', fn), encoding='utf-8'))
            for it in (d.get('items') or d.get('codes') or []):
                _add(it.get('code') if isinstance(it, dict) else it)
        except Exception:  # noqa: BLE001
            pass
    return out


def sync_request(codes=None, interval=5.0):
    codes = codes or collect_codes()
    os.makedirs(BR, exist_ok=True)
    doc = {'ts': None, 'interval': float(interval), 'n': len(codes), 'codes': codes}
    tmp = REQ + '.tmp'
    json.dump(doc, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False)
    os.replace(tmp, REQ)
    return len(codes)


if __name__ == '__main__':
    n = sync_request()
    print('已下发 %d 只到 tick_request.json' % n)
