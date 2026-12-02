# -*- coding: utf-8 -*-
import os, sys, json, datetime
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _bootstrap  # noqa: E402
_bootstrap.ensure_path()  # 2026-12-02：_phase_trace 迁入 trace/ 后仍需裸名可解析
from _kline_store import load_store
import _phase_trace as pt

RUNUP = 2.0
CRASH_DROP = 0.35
W = 250

def _crash_of(snaps):
    n = len(snaps)
    if n < W + 20:
        return None
    closes = [s[u"close"] for s in snaps]
    i = n - 1
    pre = closes[i - W]
    if pre <= 0:
        return None
    pk = max(closes[i - W:i])
    if pk < RUNUP * pre:
        return None
    drop = (pk - closes[i]) / pk if pk > 0 else 0
    if drop < CRASH_DROP:
        return None
    jmin = i - W
    for k in range(i - W, i + 1):
        if closes[k] < closes[jmin]:
            jmin = k
    bottom = closes[jmin]
    recovery = closes[i] / pk if pk > 0 else 0
    days_since_bottom = i - jmin
    return dict(peak=round(pk,2), drop=round(drop*100,1), bottom=round(bottom,2),
                recovery=round(recovery,3), days_since_bottom=days_since_bottom)

def _n_cr_load(ctx, node, inputs):
    st = load_store()
    ctx.stage(u"cr_store", st)
    return {u"pool": len(st)}

def _n_cr_compute(ctx, node, inputs):
    st = ctx.stage_outputs.get(u"cr_store") or load_store()
    pt._load()
    cands = []
    for secid, ent in st.items():
        snaps = ent.get(u"snaps") or []
        if len(snaps) < W + 20:
            continue
        cr = _crash_of(snaps)
        if not cr:
            continue
        win = snaps[-pt.MIN_LOOK:]
        name = ent.get(u"name", u"")
        closes = [float(b[u"close"]) for b in win]
        dates = [b[u"date"] for b in win]
        mvn = (pt.SNAP.get(secid) or {}).get(u"mv_total_yi")
        try:
            ctrl, mstage = pt._classify_window(win, secid, mvn)
        except Exception:
            ctrl, mstage = None, u"NONE"
        if not ctrl:
            ctrl = u"未知"
        try:
            mf = pt.morph_features(win)
        except Exception:
            mf = None
        ushare = pos60 = inst = trapped = None
        try:
            au, ad, ushare = pt.vol_profile(win)
            pos60 = pt.pos60_of(win)
            inst, trapped, cost, typ = pt.fund_state(secid, dates[-1][:10], closes[-1])
        except Exception:
            pass
        try:
            phase, advice = pt.phase_of(ctrl, mstage, pos60,
                (mf or {}).get(u"gain20", 0.0), (mf or {}).get(u"pull", 0.0),
                (mf or {}).get(u"volr", 1.0), ushare, trapped, inst)
        except Exception:
            phase, advice = u"震荡", u"观望"
        PRE_PHASES = set([u"洗盘", u"基金锁仓", u"机构接力", u"拉升", u"游资试盘"])
        PRE_STAGES = set([u"BUILD", u"PULL"])
        is_pre = phase in PRE_PHASES or (mstage in PRE_STAGES)
        upside = 1.0 - cr[u"recovery"]
        if not is_pre:
            if not (cr[u"recovery"] > 0.6 and cr[u"days_since_bottom"] <= 60):
                continue
        cands.append({u"code": secid, u"name": name, u"phase": phase, u"stage": mstage,
                      u"ctrl": ctrl, u"advice": advice,
                      u"peak": cr[u"peak"], u"drop_pct": cr[u"drop"], u"bottom": cr[u"bottom"],
                      u"recovery": cr[u"recovery"], u"upside_pct": round(upside*100,1),
                      u"days_since_bottom": cr[u"days_since_bottom"],
                      u"price": round(closes[-1],2), u"pos60": (round(pos60,1) if pos60 is not None else None)})
    cands.sort(key=lambda x: (-x[u"upside_pct"], x[u"days_since_bottom"]))
    ctx.stage(u"cr_cands", cands)
    return {u"candidates": len(cands)}

def _n_cr_output(ctx, node, inputs):
    cands = ctx.stage_outputs.get(u"cr_cands") or []
    lines = []
    for r in cands:
        lines.append(u"{0}({1}) 相位={2} 主力={3} 距前高跌={4}% 已反弹={5} 埋伏空间={6}% 价={7}".format(
            r[u"name"], r[u"code"], r[u"phase"], r[u"stage"], r[u"drop_pct"],
            r[u"recovery"], r[u"upside_pct"], r[u"price"]))
    ctx.stage(u"cr_lines", lines)
    try:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        asof = getattr(ctx, u"asof", None) or datetime.date.today().isoformat()
        data = {u"date": asof, u"candidates": cands}
        with open(os.path.join(root, u"data", u"crash_recovery_candidates.json"), u"w", encoding=u"utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        sys.stderr.write(u"cr_output save failed: " + str(e) + u"\n")
    return {u"lines": len(lines)}

def register_crash_recovery_modules(target=None):
    import usecase_pipeline as up
    reg = target if target is not None else (getattr(up, u"NODE_IMPLS", None) or {})
    reg[u"crash_recovery_load"] = _n_cr_load
    reg[u"crash_recovery_compute"] = _n_cr_compute
    reg[u"crash_recovery_output"] = _n_cr_output
    up.NODE_IMPLS = reg
    return reg

def run_crash_recovery(asof=None):
    here = os.path.abspath(__file__)
    root = os.path.dirname(os.path.dirname(here))
    udir = os.path.join(root, u"app", u"src", u"main", u"assets", u"usecases")
    for d in (udir, os.path.dirname(here)):
        if d not in sys.path:
            sys.path.insert(0, d)
    import usecase_pipeline as up
    register_crash_recovery_modules(getattr(up, u"NODE_IMPLS", None))
    if asof:
        try: up.RUN_ASOF = asof
        except Exception: pass
    return up.UseCaseRunner(u"crash_recovery").run()

def push_crash_recovery(log=print, dry=False, force=False):
    try:
        run_crash_recovery()
    except Exception as e:
        log(u"暴跌恢复扫描失败: " + str(e)); return False
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = os.path.join(root, u"data", u"crash_recovery_candidates.json")
    d = json.load(open(p, encoding=u"utf-8")) if os.path.exists(p) else {u"candidates": []}
    cands = d.get(u"candidates", [])
    if not cands:
        log(u"暴跌恢复候选：本轮 0 只"); return False
    text = u"暴跌后龙头恢复候选（埋伏/解套思路） 共 " + str(len(cands)) + u" 只\n"
    for r in cands:
        text += u"- {0}({1}) 相位={2} 距前高跌={3}% 已反弹={4} 埋伏空间={5}% 价={6}\n".format(
            r[u"name"], r[u"code"], r[u"phase"], r[u"drop_pct"], r[u"recovery"], r[u"upside_pct"], r[u"price"])
    if dry:
        log(u"[dry] 暴跌恢复候选推送（不发送）:\n" + text); return True
    try:
        import _publish_candidates as PC
        cfg = PC.load_notify_cfg()
        return PC._push_wechat(u"暴跌恢复候选 " + str(d.get(u"date", u"")), text, cfg)
    except Exception as e:
        log(u"暴跌恢复推送失败: " + str(e)); return False

try:
    register_crash_recovery_modules()
except Exception:
    pass

if __name__ == u"__main__":
    run_crash_recovery()
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = os.path.join(root, u"data", u"crash_recovery_candidates.json")
    if os.path.exists(p):
        d = json.load(open(p, encoding=u"utf-8"))
        print(u"暴跌恢复候选 " + str(len(d.get(u"candidates", []))) + u" 只:")
        for r in d[u"candidates"]:
            print(u"- {0}({1}) 相位={2} 主力={3} 距前高跌={4}% 已反弹={5} 埋伏空间={6}%".format(
                r[u"name"], r[u"code"], r[u"phase"], r[u"stage"], r[u"drop_pct"], r[u"recovery"], r[u"upside_pct"]))
