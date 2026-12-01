# -*- coding: utf-8 -*-
"""主力建仓 + 机构资金 直达命中 短线回溯（近一年，离线无未来函数）。

策略「直达命中为主」：
  · 机构增持(instBuyHits) : 复用 _ibr_hist_cache.json 历史事件，
    买点=披露后首交易日(信号日)，保送命中(跳过三重拦截) → 直接作为选股。
  · 大阳线主力建仓(efDirectHits 个股层): 涨>=bigPct & 量比>=vr & 收盘处上30% &
    距60高<=-lowPos（即 etf_flow_leader 的个股层，去掉需实时 ETF 流的板块层）。
  · 主力行为分期(main_force_stage): _main_force.detect BUILD/WASH（建仓/洗盘，加分）。

每日掐 topN (maxHoldings=3)，优先级 机构增持 > 大阳线 > BUILD > WASH。
持有收益 fwd5/10/20 从信号日之后读取（无未来函数）。
资金流(ffDirectHits) 依赖实时东财/新浪、沙箱被墙，离线回测不了，留到线上 pipeline。
"""
import sys, os, json, bisect, argparse
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "app", "src", "main", "assets", "usecases"))

from _kline_store import load_store
import _main_force as MF
import usecase_pipeline as U

CACHE_F = os.path.join(ROOT, "data", "_ibr_hist_cache.json")
STORE = load_store()
print("K线池:", len(STORE), "只")

ap = argparse.ArgumentParser()
ap.add_argument("--days", type=int, default=252, help="回溯窗口交易日数(近一年≈252)")
ap.add_argument("--big-pct", dest="big", type=float, default=5.0, help="大阳线涨幅%%")
ap.add_argument("--vr", type=float, default=1.8, help="大阳线量比下限")
ap.add_argument("--low-pos", dest="lowpos", type=float, default=10.0, help="距60高上限%%")
ap.add_argument("--no-wash", action="store_true", help="不纳入 WASH(洗盘)")
ap.add_argument("--no-build", action="store_true", help="不纳入 BUILD(建仓)")
ap.add_argument("--top", type=int, default=3, help="每日掐上限(模拟 maxHoldings)")
a = ap.parse_args()

# ── 交易日窗口 ──
all_dates = set()
for ent in STORE.values():
    for s in (ent.get("snaps") or []):
        all_dates.add(s["date"])
all_dates = sorted(all_dates)
window_candidates = all_dates[-(a.days + 20):]
window = window_candidates[:-20]          # 这些日期之后还有 >=20 个交易日
wset = set(window)
LO_D = window[0]
HI_D = window[-1]
print("窗口:", LO_D, "~", HI_D, "共", len(window), "交易日")

# ── 机构增持信号(窗口内) ──
events = []
if os.path.exists(CACHE_F):
    cache = json.load(open(CACHE_F, encoding="utf-8"))
    for code6, recs in cache.items():
        if not recs:
            continue
        secid = ("sh" if code6[:1] in "569" else "sz") + code6
        snaps = (STORE.get(secid) or {}).get("snaps") or []
        if len(snaps) < 80:
            continue
        dates = [s["date"] for s in snaps]
        for r in recs:
            nd = r["NOTICE_DATE"] or r["END_DATE"]
            if not (LO_D <= nd <= "2026-06-30"):
                continue
            try:
                chg = float(r["HOLD_NUM_CHANGE"] or 0)
            except (TypeError, ValueError):
                continue
            if chg <= 0:
                continue
            holder = r["HOLDER_NAME"]
            if "代理人" in holder:          # H股登记处 ≠ 北向，剔除
                continue
            kind = U._ibr_holder_kind(holder)
            if not kind:
                continue
            idx = bisect.bisect_right(dates, nd)
            if idx < 60 or idx + 20 >= len(snaps):
                continue
            if dates[idx] not in wset:       # 信号日不在近一年窗口
                continue
            score = U._IBR_KIND_SCORE.get(kind, 70) + min(25.0, float(r.get("CHANGE_RATIO") or 0))
            events.append({"date": dates[idx], "code": code6, "secid": secid,
                           "idx": idx, "kind": kind, "score": score,
                           "name": (STORE.get(secid) or {}).get("name") or code6})
print("机构增持信号(窗口内):", len(events))

# ── 收集所有 picks ──
picks = []
for e in events:
    picks.append({**e, "src": "机构增持", "prio": 1000 + e["score"]})

big = a.big / 100.0
n_stock = 0
for secid, ent in STORE.items():
    snaps = ent.get("snaps") or []
    if len(snaps) < 140:
        continue
    dates = [s["date"] for s in snaps]
    start = bisect.bisect_left(dates, LO_D)
    if start < 120:
        start = 120
    nm = ent.get("name") or secid
    for i in range(start, len(snaps) - 20):
        if dates[i] not in wset:
            continue
        if i < 120:
            continue
        c = snaps[i]
        p = snaps[i - 1]
        try:
            close = float(c["close"]); pc = float(p["close"])
        except (TypeError, ValueError):
            continue
        if close <= 0 or pc <= 0:
            continue
        chg = close / pc - 1
        vols = [float(s.get("volume") or 0) for s in snaps[i - 20:i]]
        vmean = (sum(vols) / len(vols)) if vols else 0.0
        vlast = float(c.get("volume") or 0)
        vr = (vlast / vmean) if vmean else 0.0
        hi = float(c.get("high") or close)
        lo = float(c.get("low") or close)
        upper = (close - lo) / ((hi - lo) or 1e-9)
        hi60 = max((float(s.get("high") or 0) for s in snaps[i - 59:i + 1]), default=close)
        pos60 = (close / hi60 - 1) * 100 if hi60 else 0.0
        if chg >= big and vr >= a.vr and upper >= 0.7 and pos60 <= -a.lowpos:
            picks.append({"date": dates[i], "code": secid[2:], "secid": secid, "idx": i,
                          "name": nm, "src": "大阳线建仓",
                          "prio": 500 + (chg * 100 + min(10.0, vr * 2))})
        if (not a.no_build) or (not a.no_wash):
            seg = snaps[i - 119:i + 1]
            try:
                res = MF.detect(seg)
            except Exception:
                res = None
            if res:
                st = res["stage"]
                if (st == "BUILD" and not a.no_build) or (st == "WASH" and not a.no_wash):
                    base = 300 if st == "BUILD" else 200
                    picks.append({"date": dates[i], "code": secid[2:], "secid": secid, "idx": i,
                                  "name": nm, "src": "分期" + st,
                                  "prio": base + res["conf"] * 100})
    n_stock += 1
print("扫描个股:", n_stock, " | 总 picks:", len(picks))


def fwd(snaps, i, n):
    j = i + n
    if j < len(snaps):
        try:
            return (float(snaps[j]["close"]) / float(snaps[i]["close"]) - 1) * 100
        except (TypeError, ValueError):
            return None
    return None


for p in picks:
    snaps = (STORE.get(p["secid"]) or {}).get("snaps") or []
    p["fwd5"] = fwd(snaps, p["idx"], 5)
    p["fwd10"] = fwd(snaps, p["idx"], 10)
    p["fwd20"] = fwd(snaps, p["idx"], 20)


def stat(rs, tag):
    if not rs:
        print("%-22s n=0" % tag)
        return
    line = "%-22s n=%-5d" % (tag, len(rs))
    for n in (5, 10, 20):
        vs = [r["fwd%d" % n] for r in rs if r.get("fwd%d" % n) is not None]
        if vs:
            vs = sorted(vs)
            line += " | fwd%d:胜%.0f%% 均%+.1f%% 中位%+.1f%%" % (
                n, 100 * sum(1 for v in vs if v > 0) / len(vs),
                sum(vs) / len(vs), vs[len(vs) // 2])
    print(line)


# ── 各信号源(不掐上限) ──
print("\n════════ 各信号源(不掐上限) ════════")
for src in ("机构增持", "大阳线建仓", "分期BUILD", "分期WASH"):
    stat([p for p in picks if p["src"] == src], src)

# ── 每日 topN 合并(模拟 maxHoldings) ──
byday = defaultdict(list)
for p in picks:
    byday[p["date"]].append(p)
cap = []
days_with = 0
for d, ps in byday.items():
    ps.sort(key=lambda x: -x["prio"])
    if ps:
        days_with += 1
    for p in ps[:a.top]:
        cap.append(p)
print("\n有信号的交易日: %d/%d，日均 picks ≈ %.2f" % (days_with, len(window), len(picks) / max(1, len(window))))
print("════════ 每日 top%d 合并(直达命中为主) ════════" % a.top)
stat(cap, "合并top%d" % a.top)

# ── 基线: 窗口内全样本 fwd 胜率 ──
base = {"fwd5": [], "fwd10": [], "fwd20": []}
for secid, ent in STORE.items():
    snaps = ent.get("snaps") or []
    if len(snaps) < 140:
        continue
    dates = [s["date"] for s in snaps]
    start = bisect.bisect_left(dates, LO_D)
    if start < 1:
        start = 1
    for i in range(start, len(snaps) - 20):
        if dates[i] not in wset:
            continue
        for n in (5, 10, 20):
            v = fwd(snaps, i, n)
            if v is not None:
                base["fwd%d" % n].append(v)
print("\n════════ 基线(窗口内全样本随机) ════════")
for n in (5, 10, 20):
    vs = sorted(base["fwd%d" % n])
    if vs:
        print("fwd%d: 胜%.0f%% 均%+.1f%% 中位%+.1f%% (n=%d)" % (
            n, 100 * sum(1 for v in vs if v > 0) / len(vs),
            sum(vs) / len(vs), vs[len(vs) // 2], len(vs)))
print("\n(对比基准: 现有 短线·震荡 拟合正确率 20.3%% —— 注意那是方向正确率, 非 fwd5>0 胜率)")
