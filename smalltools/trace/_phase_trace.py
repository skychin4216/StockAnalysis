# -*- coding: utf-8 -*-
"""战役相位 + 机构锁仓/死扛 判别（Task C, 2026-10-02）
在 _control_identify / _main_force 之上，把单窗口快照升级为：
 1) 相位判别：吸筹/洗盘/拉升/主升(合力)/机构接力/游资试盘/出货/套牢
 2) 多主力轨迹：游资试盘 -> 机构接力 -> 合力主升 的相位切换
 3) 基金被套：用 _holder_hist 判定机构在场 + 是否水下；用反弹量能区分
    锁仓(价升量缩) vs 死扛(反弹放量出逃)
用法：
  python smalltools/trace/_phase_trace.py --phase                # 全池相位 x 前向收益
  python smalltools/trace/_phase_trace.py --lock                 # 基金被套：锁仓 vs 死扛 前向对比
  python smalltools/trace/_phase_trace.py --traj --code sz300502 # 单票相位轨迹
"""
import argparse, json, os, sys
from collections import defaultdict
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
plt.rcParams['font.sans-serif'] = ['SimHei', 'Microsoft YaHei', 'Arial']
plt.rcParams['axes.unicode_minus'] = False

# 2026-12-02：搬到 trace/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT

import _control_identify as ci
import _main_force as mf

MIN_LOOK = 120
FWD = (5, 20, 60)

FUND_KW = ('证券投资基金', '基金', '资管', '信托', '年金', '保险', '社保', '养老金', '证金', '汇金')
NB_NAME = '香港中央结算'

STORE = {}
SNAP = {}

def _load():
    global STORE, SNAP
    STORE = json.load(open(os.path.join(ROOT, 'data', 'kline_store.json'), encoding='utf-8'))
    p = os.path.join(ROOT, 'data', '_market_snapshot.json')
    if os.path.exists(p):
        try:
            SNAP = json.load(open(p, encoding='utf-8'))
        except Exception:
            SNAP = {}
    return [c for c in STORE if not c.startswith(('sh000', 'sz399'))]

def _bare(code):
    return code[2:] if code[:2] in ('sh', 'sz') else code

SS, NB = {}, {}
def _load_holders():
    global SS, NB
    p = os.path.join(ROOT, 'data', '_holder_hist.json')
    if os.path.exists(p):
        d = json.load(open(p, encoding='utf-8'))
        SS, NB = d.get('ss', {}), d.get('nb', {})
_load_holders()

def close_at(code, date):
    s = STORE.get(code, {}).get('snaps')
    if not s:
        return None
    c = None
    for b in s:
        if b['date'][:10] <= date:
            c = float(b['close'])
        else:
            break
    return c

def fund_state(code, date, cur_close):
    """机构在场 + 是否被套 + 近似成本 + 机构类型集合"""
    bare = _bare(code)
    recs = SS.get(bare)
    if not recs:
        return False, False, None, set()
    cur = None
    for r in recs:
        if r.get('end', '') <= date:
            if cur is None or r['end'] > cur['end']:
                cur = r
    if not cur:
        return False, False, None, set()
    name = cur.get('name', '')
    typ = set()
    for kw in FUND_KW:
        if kw in name:
            typ.add(kw)
    if NB_NAME in name:
        typ.add('北向')
    inst = len(typ) > 0
    cost = close_at(code, cur['end'])
    trapped = bool(cost and cur_close < cost * 0.98)
    return inst, trapped, cost, typ

def morph_features(snaps):
    bars = snaps[-60:]
    n = len(bars)
    if n < 21:
        return None
    c = [float(b['close']) for b in bars]
    if min(c) <= 0:
        return None
    h = [float(b['high']) for b in bars]
    l = [float(b['low']) for b in bars]
    v = [float(b['volume']) for b in bars]
    pc = [float(bars[i-1]['close']) if i > 0 else c[i] for i in range(n)]
    gain20 = (c[-1] / c[-21] - 1) * 100
    v1 = sum(v[-20:]) / 20.0
    v2 = sum(v[-60:-20]) / 20.0
    volr = v1 / v2 if v2 > 0 else 1.0
    amp = sum((h[i]-l[i]) / max(pc[i], 1e-9) for i in range(n-20, n)) / 20.0 * 100
    hi = max(c[-20:]); lo = min(c[-20:]); rng = (hi - lo) if hi > lo else 1e-9
    pull = (hi - c[-1]) / rng
    return dict(gain20=gain20, volr=volr, amp=amp, pull=pull)

def vol_profile(snaps):
    bars = snaps[-20:]
    up = [float(b['volume']) for b in bars if float(b.get('changePct',0)) > 0]
    dn = [float(b['volume']) for b in bars if float(b.get('changePct',0)) < 0]
    au = sum(up)/len(up) if up else 0.0
    ad = sum(dn)/len(dn) if dn else 0.0
    share = len(up)/(len(up)+len(dn)) if (up or dn) else 0.5
    return au, ad, share

def pos60_of(win):
    hi = max(float(b['high']) for b in win[-60:])
    c0 = float(win[-1]['close'])
    return (c0 / hi - 1) * 100 if hi else 0.0

CTRL_YOUZI = '游资主导'
CTRL_GK = '高控盘(单主力)'
CTRL_JG = '机构票'
CTRL_MULTI = '多主力博弈'

def phase_of(ctrl, mf_stage, pos60, gain20, pull, volr, up_share, trapped, inst):
    """返回 (相位, 操作建议)"""
    # 1 出货：真派发=高位滞涨放量 / DUMP（排除上升途中的震仓）
    if mf_stage == 'DUMP' or (pos60 > -5 and gain20 < 4 and volr > 1.3 and up_share < 0.5):
        return '出货', '卖出/回避'
    # 2 基金锁仓：机构在场+被套+缩量蓄势（价不跌、量缩）
    if inst and trapped and volr < 0.9 and pos60 < -3:
        return '基金锁仓', '持有/做T降成本'
    # 3 洗盘/震仓：控盘票回调（缩量洗盘 或 放量震仓均算），不崩溃即可持有做T
    if ctrl in (CTRL_GK, CTRL_YOUZI) and -30 < pos60 < -3 and pull > 0.4:
        return '洗盘', '持有/做T降成本'
    # 4 主升/合力：控盘票突破+价升量增
    if ctrl in (CTRL_GK, CTRL_YOUZI) and pos60 > -12 and gain20 > 6 and volr > 1.05 and up_share > 0.55:
        return '主升', '顺势持有'
    # 5 拉升：刚启动
    if ctrl in (CTRL_GK, CTRL_YOUZI) and -12 < pos60 < 0 and gain20 > 3 and volr > 1.0:
        return '拉升', '跟进'
    # 6 机构接力：机构票温和放量吸筹
    if ctrl == CTRL_JG and 0.85 < volr < 1.6 and gain20 > -3:
        return '机构接力', '关注/低吸'
    # 7 游资试盘：游资+低位宽振幅
    if ctrl == CTRL_YOUZI and pos60 < -8:
        return '游资试盘', '观察/试仓'
    # 8 套牢下跌
    if pos60 < -30:
        return '套牢', '回避'
    return '震荡', '观望'


import _chip_dist

def _classify_window(win, code, mv_t):
    fstore = {code: {'snaps': win, 'name': STORE.get(code, {}).get('name', '')}}
    fsnap = {code: {'mv_total_yi': mv_t}} if mv_t else {}
    try:
        r = ci.classify(code, fstore, fsnap, {})
    except Exception:
        r = None
    ctrl = r['label'] if r else None
    try:
        chip = _chip_dist.compute(win[-120:])
    except Exception:
        chip = None
    try:
        md = mf.detect(win[-60:], chip, None)
        mstage = md.get('stage')
    except Exception:
        mstage = None
    return ctrl, mstage

def scan_phase(step, start, limit):
    codes = _load()
    if limit:
        codes = codes[:limit]
    g = defaultdict(list)
    ne = 0
    for idx, code in enumerate(codes):
        ent = STORE.get(code) or {}
        snaps = ent.get('snaps') or []
        if len(snaps) < MIN_LOOK + max(FWD) + 1:
            continue
        name = ent.get('name') or ''
        closes = [float(b['close']) for b in snaps]
        dates = [b['date'] for b in snaps]
        mvn = (SNAP.get(code) or {}).get('mv_total_yi')
        cnow = closes[-1] or 1.0
        for t in range(MIN_LOOK - 1, len(snaps) - max(FWD), step):
            if start and dates[t][:10] < start:
                continue
            win = snaps[t - MIN_LOOK + 1:t + 1]
            mv_t = (mvn * closes[t] / cnow) if mvn else None
            ctrl, mstage = _classify_window(win, code, mv_t)
            if not ctrl:
                continue
            mf_feat = morph_features(win)
            if not mf_feat:
                continue
            au, ad, ushare = vol_profile(win)
            pos60 = pos60_of(win)
            inst, trapped, cost, typ = fund_state(code, dates[t][:10], closes[t])
            phase, advice = phase_of(ctrl, mstage, pos60, mf_feat['gain20'],
                                     mf_feat['pull'], mf_feat['volr'], ushare, trapped, inst)
            c0 = closes[t] or 1e-9
            f = [(closes[t + k] / c0 - 1) * 100 for k in FWD]
            g[phase].append((f[0], f[1], f[2]))
            ne += 1
        if (idx + 1) % 50 == 0:
            print('  ...%d/%d | %d' % (idx + 1, len(codes), ne), flush=True)
    print('\n=== 相位 x 前向收益 ===')
    print('%-10s %7s %6s %7s %7s %7s' % ('相位', 'N', '胜5%', '均5%', '均20%', '均60%'))
    rows = []
    for ph, vals in g.items():
        n = len(vals)
        if n < 20:
            continue
        win5 = sum(1 for x in vals if x[0] > 0) / n * 100
        m5 = sum(x[0] for x in vals) / n
        m20 = sum(x[1] for x in vals) / n
        m60 = sum(x[2] for x in vals) / n
        rows.append((ph, n, win5, m5, m20, m60))
    rows.sort(key=lambda x: -x[5])
    for ph, n, w5, m5, m20, m60 in rows:
        print('%-10s %7d %6.1f %7.2f %7.2f %7.2f' % (ph, n, w5, m5, m20, m60))
    print('total windows', ne)
    return g

def scan_lock(step, start, limit):
    codes = _load()
    if limit:
        codes = codes[:limit]
    buckets = {'锁仓': [], '死扛': [], '被套未动': []}
    ne = 0
    for idx, code in enumerate(codes):
        ent = STORE.get(code) or {}
        snaps = ent.get('snaps') or []
        if len(snaps) < MIN_LOOK + 40 + 1:
            continue
        closes = [float(b['close']) for b in snaps]
        dates = [b['date'] for b in snaps]
        for t in range(MIN_LOOK - 1, len(snaps) - 40, step):
            if start and dates[t][:10] < start:
                continue
            win = snaps[t - MIN_LOOK + 1:t + 1]
            inst, trapped, cost, typ = fund_state(code, dates[t][:10], closes[t])
            if not (inst and trapped):
                continue
            # 未来20日量能结构
            fwin = snaps[t + 1:t + 21]
            if len(fwin) < 20:
                continue
            au, ad, ushare = vol_profile(fwin)
            rec = (closes[t + 20] / closes[t] - 1) * 100
            c0 = closes[t] or 1e-9
            f = [(closes[t + k] / c0 - 1) * 100 for k in (5, 20, 60) if t + k < len(closes)]
            while len(f) < 3:
                f.append(f[-1] if f else 0.0)
            if rec > 0 and ushare < 0.45:
                buckets['锁仓'].append(f)
            elif rec > 0 and ushare > 0.55:
                buckets['死扛'].append(f)
            else:
                buckets['被套未动'].append(f)
            ne += 1
        if (idx + 1) % 50 == 0:
            print('  ...%d/%d | %d' % (idx + 1, len(codes), ne), flush=True)
    print('\n=== 基金被套：锁仓 vs 死扛（前向收益） ===')
    print('%-10s %7s %6s %7s %7s %7s' % ('类型', 'N', '胜5%', '均5%', '均20%', '均60%'))
    for k, vals in buckets.items():
        n = len(vals)
        if n < 10:
            print('%-10s %7d (样本不足)' % (k, n))
            continue
        w5 = sum(1 for x in vals if x[0] > 0) / n * 100
        m5 = sum(x[0] for x in vals) / n
        m20 = sum(x[1] for x in vals) / n
        m60 = sum(x[2] for x in vals) / n
        print('%-10s %7d %6.1f %7.2f %7.2f %7.2f' % (k, n, w5, m5, m20, m60))
    print('total 被套窗口', ne)
    return buckets

def traj(code, step=5):
    _load()
    ent = STORE.get(code) or {}
    snaps = ent.get('snaps') or []
    if len(snaps) < MIN_LOOK + max(FWD) + 1:
        print('数据不足', code)
        return
    name = ent.get('name') or ''
    closes = [float(b['close']) for b in snaps]
    dates = [b['date'] for b in snaps]
    mvn = (SNAP.get(code) or {}).get('mv_total_yi')
    cnow = closes[-1] or 1.0
    print('=== %s %s 相位轨迹 ===' % (code, name))
    seq = []
    for t in range(MIN_LOOK - 1, len(snaps) - max(FWD), step):
        win = snaps[t - MIN_LOOK + 1:t + 1]
        mv_t = (mvn * closes[t] / cnow) if mvn else None
        ctrl, mstage = _classify_window(win, code, mv_t)
        if not ctrl:
            continue
        mf_feat = morph_features(win)
        if not mf_feat:
            continue
        au, ad, ushare = vol_profile(win)
        pos60 = pos60_of(win)
        inst, trapped, cost, typ = fund_state(code, dates[t][:10], closes[t])
        phase, advice = phase_of(ctrl, mstage, pos60, mf_feat['gain20'],
                                 mf_feat['pull'], mf_feat['volr'], ushare, trapped, inst)
        seq.append((dates[t][:10], phase, ctrl, round(pos60, 1), round(mf_feat['gain20'], 1), advice))
    for d, ph, ctrl, p60, g20, adv in seq[-60:]:
        print('%s %-8s %-10s p60=%6.1f g20=%6.1f %s' % (d, ph, ctrl, p60, g20, adv))
    # 检测 游资试盘->机构接力->主升 切换
    seen = set()
    for d, ph, ctrl, p60, g20, adv in seq:
        if ph in ('游资试盘', '机构接力', '主升') and ph not in seen:
            seen.add(ph)
    if {'游资试盘', '机构接力', '主升'}.issubset(seen):
        print('>>> 检测到完整多主力轨迹：游资试盘->机构接力->主升')

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--phase', action='store_true')
    ap.add_argument('--lock', action='store_true')
    ap.add_argument('--traj', action='store_true')
    ap.add_argument('--code')
    ap.add_argument('--step', type=int, default=5)
    ap.add_argument('--start')
    ap.add_argument('--limit', type=int, default=0)
    a = ap.parse_args()
    if a.phase:
        scan_phase(a.step, a.start, a.limit)
    elif a.lock:
        scan_lock(a.step, a.start, a.limit)
    elif a.traj:
        traj(a.code or 'sz300502')
    else:
        ap.print_help()

if __name__ == '__main__':
    main()
