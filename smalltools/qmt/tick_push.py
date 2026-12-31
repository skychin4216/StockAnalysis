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


def collect_priority_codes():
    """2026-12-29：QMT 账户（含 holdings.json qmt_live + 导出真实/模拟持仓）与 APK 账户最高优先级。

    QMT 侧据此做分级刷新：持仓 5s tick + 60s 分时；其他股票 30s tick + 更长分时。
    """
    out = []

    def _add(c):
        c = _norm(c)
        if c and c not in out:
            out.append(c)

    # ① QMT 账户视图持仓（data/holdings.json 现为 qmt_live 真实持仓，归 QMT 而非独立 PC 账户）
    try:
        for h in json.load(open(os.path.join(ROOT, 'data', 'holdings.json'),
                                encoding='utf-8')) or []:
            if str(h.get('account') or 'qmt_live') == 'qmt_live':
                _add(h.get('code'))
    except Exception:  # noqa: BLE001
        pass
    # ② APK 账户（COS 手机镜像 real_positions，market_context.load_real_positions）
    try:
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from market import market_context as _mc
        for h in (_mc.load_real_positions() or [{}])[0]:
            _add((h or {}).get('code') or (h or {}).get('symbol'))
    except Exception:  # noqa: BLE001
        pass
    # ③ QMT 账户（真实持仓 + 模拟持仓）
    for fn in ('positions_export.json', 'sim_positions.json'):
        try:
            d = json.load(open(os.path.join(BR, fn), encoding='utf-8')) or {}
            rows = d.get('positions') or d.get('rows') or (d if isinstance(d, list) else [])
            for r in rows:
                _add((r or {}).get('code') or (r or {}).get('stock_code'))
        except Exception:  # noqa: BLE001
            pass
    return out


def sync_request(codes=None, interval=5.0, hot_interval=5.0, cold_interval=30.0,
                 minute_interval=60.0, minute_cold_interval=300.0, priority_codes=None):
    """下发分级刷新清单。

    priority_codes（默认三账户持仓）→ 高频：tick 每 hot_interval 秒、分时每 minute_interval 秒；
    其余 codes → 低频：tick 每 cold_interval 秒、分时每 minute_cold_interval 秒。
    """
    codes = codes or collect_codes()
    hot = [c for c in (priority_codes if priority_codes is not None
                       else collect_priority_codes()) if c]
    hset = set(hot)
    ordered = hot + [c for c in codes if c not in hset]
    os.makedirs(BR, exist_ok=True)
    doc = {'ts': None,
           'interval': float(hot_interval or interval),
           'hot_interval': float(hot_interval or interval),
           'cold_interval': float(cold_interval),
           'minute_interval': float(minute_interval),
           'minute_cold_interval': float(minute_cold_interval),
           'priority_codes': hot,
           'n': len(ordered), 'codes': ordered}
    tmp = REQ + '.tmp'
    json.dump(doc, open(tmp, 'w', encoding='utf-8'), ensure_ascii=False)
    os.replace(tmp, REQ)
    return len(ordered)


if __name__ == '__main__':
    n = sync_request()
    d = json.load(open(REQ, encoding='utf-8'))
    print('已下发 %d 只到 tick_request.json（持仓优先 %d 只 @%ss，其他 @%ss）'
          % (n, len(d.get('priority_codes') or []),
             d.get('hot_interval'), d.get('cold_interval')))
