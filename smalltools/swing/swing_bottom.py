# -*- coding: utf-8 -*-
# 波段底线扫描器（DAG pipeline 版，2026-10-22）：全池扫描找「当前价贴可预测支撑带下沿+支撑上升/走平」的票，
# 且历史回测(贴下沿+支撑上升)的 未来5日收盘超当前 命中率 >= HIT_GATE(55%)。
# 模型：对数空间回归 滚动最低收盘(floor,窗口10) 与 BOLL下轨(boll,20,2) 互补 -> 支撑带[min,max]。
# 与 APK SwingBottomNodes.kt 同公式（dual-end 共享，exe/apk 共用同一 XML）。
import os, sys, math, datetime, json
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
sys.path.insert(0, TOOLS)
from kline.kline_store import load_store

BUF = 0.015
LOW_BUF = 0.02
W = 60
SIG_MAX = 1.5
AMP_MIN = 2.0
HZ_LIST = [3, 5]
HIT_GATE = 55.0

def linreg(xs, ys):
    n = len(xs); sx = sum(xs); sy = sum(ys)
    sxx = sum(x*x for x in xs); sxy = sum(x*y for x,y in zip(xs,ys))
    d = n*sxx - sx*sx
    if d == 0: return 0.0, 0.0
    m = (n*sxy - sx*sy)/d; return m, (sy - m*sx)/n

def support_model(c, h, l, d, W=W):
    lo = d - W + 1
    if lo < 0: return None
    win = c[lo:d+1]
    floor = [min(win[max(0,i-9):i+1]) for i in range(W)]
    bl = []
    for i in range(W):
        s = win[max(0,i-19):i+1]; mid = sum(s)/len(s)
        sd = math.sqrt(sum((x-mid)**2 for x in s)/len(s))
        bl.append(mid - 2*sd)
    lf = [math.log(x) for x in floor]; lb = [math.log(x) for x in bl]; xs = list(range(W))
    mf,bf = linreg(xs, lf); mb,bb = linreg(xs, lb)
    rf = [lf[i]-(mf*i+bf) for i in range(W)]; rb = [lb[i]-(mb*i+bb) for i in range(W)]
    sig_f = math.sqrt(sum(x*x for x in rf)/W); sig_b = math.sqrt(sum(x*x for x in rb)/W)
    price = win[-1]; nf = math.exp(mf*W+bf); nb = math.exp(mb*W+bb)
    slo = min(nf,nb); shi = max(nf,nb)
    pc = [win[i-1] if i>0 else win[i] for i in range(W)]
    amp = sum((h[lo+i]-l[lo+i])/max(pc[i],1e-9) for i in range(W-20,W))/20.0*100
    return dict(price=price, slo=slo, shi=shi, sig=max(sig_f,sig_b)*100,
                drift_f=(math.exp(mf)-1)*100, drift_b=(math.exp(mb)-1)*100, amp=amp)

def low_zone(m):
    return (m['price'] >= m['slo']*(1-BUF)) and (m['price'] <= m['slo']*(1+LOW_BUF))

def rising(m):
    return (m['drift_f'] >= 0) or (m['drift_b'] >= 0)

def eval_current(c, h, l, d):
    m = support_model(c, h, l, d)
    if not m or not low_zone(m) or not rising(m): return None
    if m['sig'] > SIG_MAX or m['amp'] < AMP_MIN: return None
    m['score'] = m['amp']/m['sig'] if m['sig'] > 0 else 0
    m['buy'] = m['slo']*(1+0.003); m['sell'] = m['slo'] + m['price']*m['amp']/100*0.5
    return m

def backtest(c, h, l, N):
    if N < W + max(HZ_LIST) + 1: return None
    w = {hz:0 for hz in HZ_LIST}; tot = 0; errs = []
    start = max(W-1, N-120)
    for d in range(start, N-max(HZ_LIST)):
        m = support_model(c, h, l, d)
        if not m or not low_zone(m) or not rising(m): continue
        entry = m['price']; tot += 1
        for hz in HZ_LIST:
            if c[d+hz] > entry: w[hz] += 1
        errs.append(abs(l[d+1]-m['slo'])/entry*100)
    if tot < 3: return None
    return dict(hit={hz: w[hz]*100.0/tot for hz in HZ_LIST}, n=tot, err=sum(errs)/len(errs) if errs else 0.0)

def load_cash_cows(root=None):
    if root is None:
        root = ROOT
    p = os.path.join(root, "data", "cash_cows.json")
    try:
        d = json.load(open(p, encoding="utf-8"))
        m = {}
        for it in d.get("stocks", []):
            m[str(it.get("code"))] = it.get("category", "")
        return m
    except Exception:
        return {}

def _n_sb_load(ctx, node, inputs):
    st = load_store()
    ctx.stage("sb_store", st)
    ctx.stage("sb_codes", list(st.keys()))
    return {"pool": len(st)}

def _n_sb_compute(ctx, node, inputs):
    st = ctx.stage_outputs.get("sb_store") or load_store()
    cands = []
    for secid, ent in st.items():
        snaps = ent.get("snaps") or []
        if len(snaps) < W + max(HZ_LIST) + 1: continue
        c = [float(b['close']) for b in snaps]; h = [float(b['high']) for b in snaps]; l = [float(b['low']) for b in snaps]
        if min(c[-W:]) <= 0: continue
        m = eval_current(c, h, l, len(c)-1)
        if not m: continue
        bt = backtest(c, h, l, len(c))
        if not bt: continue
        if bt['hit'][5] < HIT_GATE: continue
        # 2026-12-17：MACD 绿区过滤 —— 波段链（本链天然只服务波段，无 period 分支）。
        # 回测 §194：20日绿区 PF 0.97(负期望) vs 红区 1.37；剔除 HIST<0 的候选。
        try:
            from signals.indicators import macd as _macd
            if _macd(c, 12, 26, 9)[2][-1] < 0:
                continue
        except Exception:  # noqa: BLE001
            pass
        cands.append(dict(code=secid, name=ent.get('name',''), price=m['price'],
                          drift_f=m['drift_f'], sig=m['sig'], amp=m['amp'], score=m['score'],
                          buy=m['buy'], sell=m['sell'], slo=m['slo'], shi=m['shi'],
                          hit3=bt['hit'][3], hit5=bt['hit'][5], n=bt['n'], err=bt['err']))
    cc = load_cash_cows()
    for c in cands:
        ck = ''.join(ch for ch in c['code'] if ch.isdigit())
        c['cash_cow'] = cc.get(ck, "")
    # 现金奶牛（长期持有标的）贴可预测支撑下沿时优先展示
    cands.sort(key=lambda x: (not x['cash_cow'], -x['hit5']))
    ctx.stage("sb_cands", cands)
    return {"candidates": len(cands)}

def _n_sb_output(ctx, node, inputs):
    cands = ctx.stage_outputs.get("sb_cands") or []
    lines = []
    for r in cands:
        tag = (" 🐄" + r['cash_cow']) if r.get('cash_cow') else ""
        lines.append("%s(%s)%s 价%.2f 漂移%.3f%% 残差%.3f%% 振幅%.2f%% 买%.2f 卖%.2f 命中3d=%.1f%% 命中5d=%.1f%%(n=%d)" % (
            r['name'], r['code'], tag, r['price'], r['drift_f'], r['sig'], r['amp'], r['buy'], r['sell'],
            r['hit3'], r['hit5'], r['n']))
    ctx.stage("sb_lines", lines)
    try:
        import json
        root = ROOT
        asof = getattr(ctx, "asof", None) or datetime.date.today().isoformat()
        data = {"date": asof, "gate": HIT_GATE, "candidates": cands}
        with open(os.path.join(root, "data", "picks", "swing_bottom_candidates.json"), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        sys.stderr.write("sb_output save failed: " + str(e) + "\n")
    return {"lines": len(lines)}

def register_swing_bottom_modules(target=None):
    import usecase_pipeline as up
    reg = target if target is not None else (getattr(up, "NODE_IMPLS", None) or {})
    reg["swing_bottom_load"] = _n_sb_load
    reg["swing_bottom_compute"] = _n_sb_compute
    reg["swing_bottom_output"] = _n_sb_output
    up.NODE_IMPLS = reg
    return reg

def run_swing_bottom(asof=None):
    here = os.path.abspath(__file__)
    root = os.path.dirname(os.path.dirname(here))
    udir = os.path.join(root, "app", "src", "main", "assets", "usecases")
    for d in (udir, os.path.dirname(here)):
        if d not in sys.path: sys.path.insert(0, d)
    import usecase_pipeline as up
    register_swing_bottom_modules(getattr(up, "NODE_IMPLS", None))
    if asof:
        try: up.RUN_ASOF = asof
        except Exception: pass
    return up.UseCaseRunner("swing_bottom").run()

def push_swing_bottom(log=print, dry=False, force=False):
    try:
        run_swing_bottom()
    except Exception as e:
        log("波段底线扫描失败: " + str(e)); return False
    import json
    root = ROOT
    p = os.path.join(root, "data", "picks", "swing_bottom_candidates.json")
    d = json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {"candidates": []}
    cands = d.get("candidates", [])
    if not cands:
        log("波段底线候选：本轮 0 只（无贴可预测支撑下沿+支撑上升的票）"); return False
    text = "波段底线候选（贴可预测支撑下沿 + 支撑上升/走平，未来5日收盘超当前 命中率>=%.0f%%）\n" % d.get("gate", HIT_GATE)
    for r in cands:
        tag = (" 🐄" + r.get('cash_cow',"")) if r.get('cash_cow') else ""
        text += "- %s(%s)%s 价%.2f 漂移%.3f%% 残差%.3f%% 振幅%.2f%% 买%.2f 卖%.2f 命中5d=%.1f%%\n" % (
            r['name'], r['code'], tag, r['price'], r['drift_f'], r['sig'], r['amp'], r['buy'], r['sell'], r['hit5'])
    if dry:
        log("[dry] 波段底线候选推送（不发送）:\n" + text); return True
    try:
        import publish_candidates as PC
        cfg = PC.load_notify_cfg()
        return PC._push_wechat("波段底线候选 %s" % d.get("date",""), text, cfg)
    except Exception as e:
        log("波段底线推送失败: " + str(e)); return False

try:
    register_swing_bottom_modules()
except Exception:
    pass

if __name__ == "__main__":
    run_swing_bottom()
    import json
    root = ROOT
    p = os.path.join(root, "data", "picks", "swing_bottom_candidates.json")
    if os.path.exists(p):
        d = json.load(open(p, encoding="utf-8"))
        print("波段底线候选 %d 只 (闸门=%.0f%%):" % (len(d.get("candidates",[])), d.get("gate", HIT_GATE)))
        for r in d["candidates"]:
            tag = (" 🐄" + r.get('cash_cow',"")) if r.get('cash_cow') else ""
            print("- %s(%s)%s 价%.2f 漂移%.3f%% 残差%.3f%% 振幅%.2f%% 买%.2f 卖%.2f 命中3d=%.1f%% 命中5d=%.1f%%(n=%d)" % (
                r['name'], r['code'], tag, r['price'], r['drift_f'], r['sig'], r['amp'], r['buy'], r['sell'], r['hit3'], r['hit5'], r['n']))
