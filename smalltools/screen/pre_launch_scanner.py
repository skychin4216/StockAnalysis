# -*- coding: utf-8 -*-
import os, sys, json, datetime
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from util import bootstrap as _bootstrap # noqa: E402
_bootstrap.ensure_path()  # 2026-12-02：_phase_trace 迁入 trace/ 后仍需裸名可解析
from kline.kline_store import load_store
import phase_trace as pt

PRE_PHASES = set([u"游资试盘", u"洗盘", u"基金锁仓", u"机构接力", u"拉升"])
PRE_STAGES = set([u"BUILD", u"PULL", u"WASH"])
RANK = {u"游资试盘":0, u"洗盘":1, u"基金锁仓":2, u"机构接力":3, u"拉升":4}

def _n_pl_load(ctx, node, inputs):
    st = load_store()
    ctx.stage(u"pl_store", st)
    ctx.stage(u"pl_codes", list(st.keys()))
    return {u"pool": len(st)}

def _n_pl_compute(ctx, node, inputs):
    st = ctx.stage_outputs.get(u"pl_store") or load_store()
    pt._load()
    cands = []
    for secid, ent in st.items():
        snaps = ent.get(u"snaps") or []
        if len(snaps) < pt.MIN_LOOK:
            continue
        win = snaps[-pt.MIN_LOOK:]
        name = ent.get(u"name", u"")
        closes = [float(b[u"close"]) for b in win]
        dates = [b[u"date"] for b in win]
        mvn = (pt.SNAP.get(secid) or {}).get(u"mv_total_yi")
        try:
            ctrl, mstage = pt._classify_window(win, secid, mvn)
        except Exception:
            continue
        if not ctrl:
            continue
        try:
            mf = pt.morph_features(win)
        except Exception:
            continue
        if not mf:
            continue
        ushare = pos60 = inst = trapped = None
        try:
            au, ad, ushare = pt.vol_profile(win)
            pos60 = pt.pos60_of(win)
            inst, trapped, cost, typ = pt.fund_state(secid, dates[-1][:10], closes[-1])
        except Exception:
            pass
        try:
            phase, advice = pt.phase_of(ctrl, mstage, pos60, mf.get(u"gain20", 0.0), mf.get(u"pull", 0.0), mf.get(u"volr", 1.0), ushare, trapped, inst)
        except Exception:
            phase, advice = u"震荡", u"观望"
        is_pre = phase in PRE_PHASES or (mstage in PRE_STAGES)
        if not is_pre:
            continue
        cands.append({u"code": secid, u"name": name, u"phase": phase, u"stage": mstage,
                      u"ctrl": ctrl, u"advice": advice,
                      u"pos60": (round(pos60, 1) if pos60 is not None else None),
                      u"gain20": round(mf.get(u"gain20", 0.0), 1), u"volr": round(mf.get(u"volr", 1.0), 2),
                      u"price": round(closes[-1], 2),
                      u"mv_yi": (round(mvn, 0) if mvn else None)})
    cands.sort(key=lambda x: (RANK.get(x[u"phase"], 9), x[u"gain20"]))
    ctx.stage(u"pl_cands", cands)
    return {u"candidates": len(cands)}

def _n_pl_output(ctx, node, inputs):
    cands = ctx.stage_outputs.get(u"pl_cands") or []
    lines = []
    for r in cands:
        lines.append(u"{0}({1}) 相位={2} 主力={3} 控盘={4} 建议={5} 价={6} pos60={7} 20日涨={8} 量比={9} 市值={10}亿".format(
            r[u"name"], r[u"code"], r[u"phase"], r[u"stage"], r[u"ctrl"], r[u"advice"],
            r[u"price"], r[u"pos60"], r[u"gain20"], r[u"volr"], r[u"mv_yi"]))
    ctx.stage(u"pl_lines", lines)
    try:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        asof = getattr(ctx, u"asof", None) or datetime.date.today().isoformat()
        data = {u"date": asof, u"candidates": cands}
        with open(os.path.join(root, u"data", u"pre_launch_candidates.json"), u"w", encoding=u"utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        sys.stderr.write(u"pl_output save failed: " + str(e) + u"\n")
    return {u"lines": len(lines)}

def register_pre_launch_modules(target=None):
    import usecase_pipeline as up
    reg = target if target is not None else (getattr(up, u"NODE_IMPLS", None) or {})
    reg[u"pre_launch_load"] = _n_pl_load
    reg[u"pre_launch_compute"] = _n_pl_compute
    reg[u"pre_launch_output"] = _n_pl_output
    up.NODE_IMPLS = reg
    return reg

def run_pre_launch(asof=None):
    here = os.path.abspath(__file__)
    root = os.path.dirname(os.path.dirname(here))
    udir = os.path.join(root, u"app", u"src", u"main", u"assets", u"usecases")
    for d in (udir, os.path.dirname(here)):
        if d not in sys.path:
            sys.path.insert(0, d)
    import usecase_pipeline as up
    register_pre_launch_modules(getattr(up, u"NODE_IMPLS", None))
    if asof:
        try: up.RUN_ASOF = asof
        except Exception: pass
    return up.UseCaseRunner(u"pre_launch").run()

def push_pre_launch(log=print, dry=False, force=False):
    try:
        run_pre_launch()
    except Exception as e:
        log(u"启动前扫描失败: " + str(e)); return False
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = os.path.join(root, u"data", u"pre_launch_candidates.json")
    d = json.load(open(p, encoding=u"utf-8")) if os.path.exists(p) else {u"candidates": []}
    cands = d.get(u"candidates", [])
    if not cands:
        log(u"启动前候选：本轮 0 只"); return False
    text = u"启动前候选（试盘/洗盘/建仓/机构接力，主力即将启动） 共 " + str(len(cands)) + u" 只\n"
    for r in cands:
        text += u"- {0}({1}) 相位={2} 主力={3} 建议={4} 价={5} 20日涨={6}%\n".format(
            r[u"name"], r[u"code"], r[u"phase"], r[u"stage"], r[u"advice"], r[u"price"], r[u"gain20"])
    if dry:
        log(u"[dry] 启动前候选推送（不发送）:\n" + text); return True
    try:
        import publish_candidates as PC
        cfg = PC.load_notify_cfg()
        return PC._push_wechat(u"启动前候选 " + str(d.get(u"date", u"")), text, cfg)
    except Exception as e:
        log(u"启动前推送失败: " + str(e)); return False

try:
    register_pre_launch_modules()
except Exception:
    pass

if __name__ == u"__main__":
    run_pre_launch()
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = os.path.join(root, u"data", u"pre_launch_candidates.json")
    if os.path.exists(p):
        d = json.load(open(p, encoding=u"utf-8"))
        print(u"启动前候选 " + str(len(d.get(u"candidates", []))) + u" 只:")
        for r in d[u"candidates"]:
            print(u"- {0}({1}) 相位={2} 主力={3} 建议={4} 价={5} 20日涨={6}%".format(
                r[u"name"], r[u"code"], r[u"phase"], r[u"stage"], r[u"advice"], r[u"price"], r[u"gain20"]))
