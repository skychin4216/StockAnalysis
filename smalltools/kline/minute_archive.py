# -*- coding: utf-8 -*-
"""归档QMT分时数据做历史（2026-11-26）。
每次publish轮次调用：把 minute_export.json 的当日数据存到 minute_history/YYYYMMDD.json，
按时间累积（同一天多次调用会合并去重）。攒够20天用于做T回测。
"""
import json, os, sys, time
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.join(ROOT, 'data', '_qmt_bridge', 'minute_export.json')
HIST = os.path.join(ROOT, 'data', 'minute_history')


def archive():
    try:
        d = json.load(open(SRC, encoding='utf-8'))
    except Exception:
        return None
    bars = d.get('bars') or {}
    if not bars: return None
    # 从第一根K线时间取日期
    first = next((v[0].get('t') for v in bars.values() if v), None)
    if not first: return None
    day = str(first)[:8]
    if len(day) != 8 or not day.isdigit(): return None
    os.makedirs(HIST, exist_ok=True)
    path = os.path.join(HIST, day + '.json')
    prev = {}
    if os.path.exists(path):
        try: prev = json.load(open(path, encoding='utf-8')).get('bars') or {}
        except Exception: pass
    # 合并（按 t 去重）
    merged = {}
    for code, seq in list(prev.items()) + list(bars.items()):
        seen = {b.get('t') for b in merged.get(code, [])}
        out = list(merged.get(code, []))
        for b in seq:
            if b.get('t') not in seen:
                out.append(b); seen.add(b.get('t'))
        merged[code] = sorted(out, key=lambda x: x.get('t') or '')
    json.dump({'date': day, 'ts': time.time(), 'bars': merged},
              open(path, 'w', encoding='utf-8'), ensure_ascii=False)
    n = sum(len(v) for v in merged.values())
    return path, len(merged), n


if __name__ == '__main__':
    r = archive()
    print('归档', r if r else '无数据')
    if os.path.isdir(HIST):
        fs = sorted(f for f in os.listdir(HIST) if f.endswith('.json'))
        print('历史天数', len(fs), fs[-5:])
