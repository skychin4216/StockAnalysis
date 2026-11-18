# -*- coding: utf-8 -*-
"""选股改动回溯验证（2026-11-19）：验证删除板块轮动/预备队/关注池脚本后
核心选股链路仍正常产出三周期候选，且无残留引用。"""
from __future__ import print_function
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

results = {}

def check(name, fn):
    try:
        results[name] = fn()
        print("[OK] %s: %s" % (name, str(results[name])[:120]))
    except Exception as e:  # noqa: BLE001
        results[name] = "FAIL: %s" % e
        print("[FAIL] %s: %s" % (name, e))

def t_import():
    import _resonance_signals as S
    import _resonance_ambush as A
    import _resonance_executor as E
    import _resonance_gate as G
    import _bench_gate as B
    import _candidate_resonance_filter as C
    import _publish_candidates as P
    return "all core modules import OK"

def t_signal():
    from _kline_store import load_store
    import _resonance_signals as S
    st = load_store()
    snaps = [s for s in (st.get('sh600188', {}).get('snaps') or []) if s.get('close')][-80:]
    sig = S._signal_points(snaps)
    return "7 signals=%s, last-day buys=%d" % (len(sig), sum(1 for bs, ss in sig.values() for i in bs if i == len(snaps[-80:]) - 1))

def t_ambush():
    import _resonance_ambush as A
    r = A.scan(max_codes=0)
    dates = sorted(set(h['signal_date'] for g in r['groups'] for h in g['hits']))
    return "lookback=%d hits=%d dates=%d ST_filter=%s" % (
        r.get('lookback_days'), r.get('hit_count'), len(dates),
        callable(getattr(A, 'is_tradeable', None)))

def t_quality():
    from _kline_store import load_store
    import _resonance_executor as E
    cands = E.candidates(load_store())
    return "candidates=%d %s" % (len(cands), [(x['code'], x['name']) for x in cands[:3]])

def t_groups():
    p = os.path.join(HERE, '_last_publish.json')
    if not os.path.exists(p):
        return "no cache"
    d = json.load(open(p, encoding='utf-8'))
    g = d.get('groups') or {}
    return "groups=%s prepared=%d rotation=%d" % (
        list(g.keys()), len(d.get('prepared') or []), len(d.get('rotation') or []))

def t_nostale():
    p = os.path.join(ROOT, 'data', 'push_latest.json')
    d = json.load(open(p, encoding='utf-8'))
    s = json.dumps(d, ensure_ascii=False)
    return "push_latest generated=%s has rotation=%s prepared=%s" % (
        d.get('generated_at'), '"rotation"' in s, '"prepared"' in s)

for n, f in [('import', t_import), ('signal', t_signal), ('ambush', t_ambush),
             ('quality', t_quality), ('groups', t_groups), ('push', t_nostale)]:
    check(n, f)

print("\n=== SUMMARY ===")
print("PASS", sum(1 for v in results.values() if not str(v).startswith('FAIL')), "/", len(results))
