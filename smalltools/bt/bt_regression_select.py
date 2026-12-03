# -*- coding: utf-8 -*-
"""选股改动回溯验证（2026-11-19）：验证删除板块轮动/预备队/关注池脚本后
核心选股链路仍正常产出三周期候选，且无残留引用。"""
from __future__ import print_function
import json
import os
import sys
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)

HERE = TOOLS
TOOLS = os.path.dirname(HERE)
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, HERE)
sys.path.insert(0, TOOLS)

results = {}

def check(name, fn):
    """2026-11-19 审查修：旧版只捕获异常就报PASS（假阳性），改为必须返回 bool 或 (bool, msg)。"""
    try:
        r = fn()
        if isinstance(r, tuple):
            ok, msg = bool(r[0]), r[1]
        elif isinstance(r, bool):
            ok, msg = r, "assertion"
        else:
            ok, msg = False, "回归函数未返回断言(bool)！结果=%s" % str(r)[:80]
        results[name] = "PASS" if ok else "FAIL: %s" % msg
        print("[%s] %s: %s" % ("PASS" if ok else "FAIL", name, msg))
    except Exception as e:  # noqa: BLE001
        results[name] = "FAIL: %s" % e
        print("[FAIL] %s: %s" % (name, e))

def t_import():
    from resonance import resonance_signals as S 
    from resonance import resonance_ambush as A 
    from resonance import resonance_executor as E 
    from resonance import resonance_gate as G 
    from screen import bench_gate as B 
    from screen import candidate_resonance_filter as C 
    import publish_candidates as P
    return True, "all core modules import OK"

def t_signal():
    from kline.kline_store import load_store
    from resonance import resonance_signals as S 
    st = load_store()
    snaps = [s for s in (st.get('sh600188', {}).get('snaps') or []) if s.get('close')][-80:]
    sig = S._signal_points(snaps)
    n_buy = sum(1 for bs, ss in sig.values() for i in bs if i == len(snaps[-80:]) - 1)
    # 2026-11-20：新增第8路 TREND（经典多头排列），预期从7改8
    return len(sig) == 8, "8 signals=%s, last-day buys=%d (need 8 signals; TREND added)" % (len(sig), n_buy)

def t_ambush():
    from resonance import resonance_ambush as A 
    r = A.scan(max_codes=0)
    dates = sorted(set(h['signal_date'] for g in r['groups'] for h in g['hits']))
    ok = (r.get('lookback_days') == 5 and r.get('hit_count', 0) > 0
          and callable(getattr(A, 'is_tradeable', None)))
    return ok, "lookback=%d hits=%d dates=%d ST_filter=%s" % (
        r.get('lookback_days'), r.get('hit_count'), len(dates),
        callable(getattr(A, 'is_tradeable', None)))

def t_quality():
    from kline.kline_store import load_store
    from resonance import resonance_executor as E 
    cands = E.candidates(load_store())
    return len(cands) > 0, "candidates=%d %s (need >0)" % (
        len(cands), [(x['code'], x['name']) for x in cands[:3]])

def t_groups():
    # 2026-11-19：改验**新产出**（build_candidates 实时结果），不再用可能陈旧的 _last_publish 缓存
    try:
        import publish_candidates as P
        from kline import kline_store as K 
        import io as _io
        industry = {}
        try:
            industry = json.load(_io.open(os.path.join(ROOT, 'data', 'board_index.json'), encoding='utf-8'))
        except Exception:
            pass
        d = P.build_candidates(cache=K.load_store(), industry=industry)
        g = d.get('groups') or {}
        ok = ('板块轮动' not in g and not d.get('prepared') and not d.get('rotation'))
        return ok, "LIVE groups=%s prepared=%d rotation=%d" % (
            list(g.keys()), len(d.get('prepared') or []), len(d.get('rotation') or []))
    except Exception as e:
        return False, "build_candidates 失败: %s" % e

def t_nostale():
    p = os.path.join(ROOT, 'data', 'push_latest.json')
    d = json.load(open(p, encoding='utf-8'))
    s = json.dumps(d, ensure_ascii=False)
    return ('"rotation"' not in s and '"prepared"' not in s,
            "push_latest generated=%s has rotation=%s prepared=%s (must both False)" % (
                d.get('generated_at'), '"rotation"' in s, '"prepared"' in s))

for n, f in [('import', t_import), ('signal', t_signal), ('ambush', t_ambush),
             ('quality', t_quality), ('groups', t_groups), ('push', t_nostale)]:
    check(n, f)

print("\n=== SUMMARY ===")
print("PASS", sum(1 for v in results.values() if not str(v).startswith('FAIL')), "/", len(results))
