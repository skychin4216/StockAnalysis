# -*- coding: utf-8 -*-
"""主力建仓+机构资金「加权流进所有 node」命中率对照回溯（离线无未来函数）。

回答用户 2026-09-27 三问：
 (1) 加权流进所有 node 是否比单独捷径更好？→ λ 扫描 + walk-forward 定参，多 horizon 验证。
 (4) 把 D+5 改成 D+10：选中票 D+1~D+10 各交易日正增长百分比是多少？→ 逐 k 曲线。

方法：在同样的候选宇宙上构造三种排序比较 top3 的 fwd 表现：
  · 基线 A(λ=0)   : 纯 5 日动量（代理「其他所有 node」趋势信号）
  · 加权 C(λ>0)   : 基线 + λ·mfFocusScore(0~100)   ← 「加权流进所有 node」
  · 纯加权 B(∞)   : 只按 mfFocusScore 排序（参照，看信号本身纯度）
信号（可离线复现，与 usecase_pipeline 同口径）：
  · 机构增持 instBuy : _ibr_hist_cache 历史事件，信号日=披露后首交易日
  · 大阳线建仓 efDirect : 涨>=5% & 量比>=1.8 & 收盘处上70% & 距60高<=-10%（纯K线）
  · 主力分期 BUILD/WASH : _main_force.detect（建仓/洗盘）
  （ffDirect 实时资金流沙箱被墙未纳入；上线 pipeline 自带 → 结论为下限）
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

W = {"super": 1000, "instBuy": 900, "ffDirect": 800, "efDirect": 500, "BUILD": 300, "WASH": 200}

def raw_of(source, score, days_ago=0):
    w = W.get(source, 300)
    rec = 0.0 if days_ago is None else max(0.0, 30.0 - float(days_ago)) / 30.0
    extra = 0.0 if source == "instBuy" else float(score or 0.0)
    return w + rec * 50.0 + extra

def norm_of(raw):
    return max(0.0, min(100.0, (raw - 500.0) / 6.0)) if raw > 0 else 0.0

CACHE_F = os.path.join(ROOT, "data", "_ibr_hist_cache.json")
STORE = load_store()
print("K线池:", len(STORE), "只")

ap = argparse.ArgumentParser()
ap.add_argument("--days", type=int, default=252)
ap.add_argument("--top", type=int, default=3)
ap.add_argument("--hmax", type=int, default=10, help="最长 horizon（交易日）")
a = ap.parse_args()
HMAX = a.hmax

all_dates = set()
for ent in STORE.values():
    for s in (ent.get("snaps") or []):
        all_dates.add(s["date"])
all_dates = sorted(all_dates)
window = all_dates[-(a.days + HMAX + 20):- (HMAX + 20)]
wset = set(window)
LO_D, HI_D = window[0], window[-1]
print("窗口:", LO_D, "~", HI_D, "共", len(window), "交易日, horizon<=", HMAX)

# ── 机构增持信号 → 信号日映射 ──
inst = defaultdict(float)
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
            if not (LO_D <= nd <= HI_D):
                continue
            try:
                chg = float(r["HOLD_NUM_CHANGE"] or 0)
            except (TypeError, ValueError):
                continue
            if chg <= 0 or "代理人" in (r["HOLDER_NAME"] or ""):
                continue
            if not U._ibr_holder_kind(r["HOLDER_NAME"] or ""):
                continue
            idx = bisect.bisect_right(dates, nd)
            if idx < 60 or idx + HMAX + 20 >= len(snaps):
                continue
            if dates[idx] not in wset:
                continue
            inst[(dates[idx], secid)] = max(inst[(dates[idx], secid)], norm_of(raw_of("instBuy", 0, 0)))
print("机构增持信号(窗口内):", len(inst))

# ── 逐股扫描：动量基线 + 主力建仓信号 + fwd1..HMAX ──
bydate = defaultdict(dict)
n_stock = 0
for secid, ent in STORE.items():
    snaps = ent.get("snaps") or []
    if len(snaps) < 140:
        continue
    dates = [s["date"] for s in snaps]
    closes = [float(s.get("close") or 0) for s in snaps]
    n_stock += 1
    for i in range(120, len(snaps) - HMAX - 20):
        d = dates[i]
        if d not in wset or i < 5:
            continue
        c = closes[i]
        if c <= 0:
            continue
        try:
            mom = (c / closes[i - 5] - 1) * 100.0
        except (TypeError, ValueError):
            continue
        raw = 0.0
        p = snaps[i - 1]
        try:
            pc = float(p["close"]); chg = c / pc - 1
            vols = [float(s.get("volume") or 0) for s in snaps[i - 20:i]]
            vmean = (sum(vols) / len(vols)) if vols else 0.0
            vr = (float(snaps[i].get("volume") or 0) / vmean) if vmean else 0.0
            hi = float(snaps[i].get("high") or c); lo = float(snaps[i].get("low") or c)
            upper = (c - lo) / ((hi - lo) or 1e-9)
            hi60 = max((float(s.get("high") or 0) for s in snaps[i - 59:i + 1]), default=c)
            pos60 = (c / hi60 - 1) * 100 if hi60 else 0.0
        except (TypeError, ValueError):
            chg = vr = upper = pos60 = 0.0
        if chg >= 0.05 and vr >= 1.8 and upper >= 0.7 and pos60 <= -10.0:
            raw = max(raw, raw_of("efDirect", chg * 100 + min(10.0, vr * 2), 0))
        try:
            res = MF.detect(snaps[i - 119:i + 1])
        except Exception:
            res = None
        if res and res["stage"] in ("BUILD", "WASH"):
            raw = max(raw, raw_of(res["stage"], res["conf"] * 100, 0))
        norm = norm_of(raw)
        norm = max(norm, inst.get((d, secid), 0.0))
        fwd = []
        ok = True
        for k in range(1, HMAX + 1):
            if i + k < len(snaps) and closes[i + k] > 0:
                fwd.append((closes[i + k] / c - 1) * 100.0)
            else:
                ok = False
                break
        if ok:
            bydate[d][secid] = (mom, norm, fwd)
print("扫描个股:", n_stock, "  有效事件日:", len(bydate))


def ranked_fwd(date_entries, lam, topn, hidx):
    """返回该日 top3 在 horizon hidx(0-based) 的收益率列表。"""
    order = sorted(date_entries.items(), key=lambda kv: -(kv[1][0] + lam * kv[1][1]))
    out = []
    for sid, (mom, norm, fwd) in order[:topn]:
        out.append(fwd[hidx])
    return out

def summarize(vals, tag):
    if not vals:
        print("%-26s n=0" % tag); return
    vals = sorted(vals)
    wr = 100.0 * sum(1 for v in vals if v > 0) / len(vals)
    mean = sum(vals) / len(vals)
    wins = [v for v in vals if v > 0]
    losses = [-v for v in vals if v < 0]
    win_avg = sum(wins) / len(wins) if wins else 0.0
    loss_avg = sum(losses) / len(losses) if losses else 0.0
    pl = (win_avg / loss_avg) if loss_avg else float('inf')
    pf = (sum(wins) / sum(losses)) if losses else float('inf')
    print("%-26s n=%-6d 胜率=%.1f%% 均=%+.2f%% | 盈亏比=%.2f PF=%.2f 赢均=%+.2f%% 输均=%.2f%%" % (
        tag, len(vals), wr, mean, pl, pf, win_avg, loss_avg))

LAMBDAS = [0, 5, 10, 15, 20, 30, 40, 50]
dates_sorted = sorted(bydate.keys())

# ── 全局 λ 扫描（fwd5）──
print("\n════════ λ 全局扫描（top%d, fwd5）════════" % a.top)
for lam in LAMBDAS:
    v = [x for d in dates_sorted for x in ranked_fwd(bydate[d], lam, a.top, 4)]
    summarize(v, "基线+λ·加权 λ=%d" % lam)
vB = [x for d in dates_sorted for x in ranked_fwd(bydate[d], 9999, a.top, 4)]
summarize(vB, "纯加权(只按信号)")

# ── walk-forward 定参：分块，块内用之前所有块调 λ，块内评估 ──
NB = 6
blocks = [dates_sorted[i::NB] for i in range(NB)] if False else [dates_sorted[j::NB] for j in range(NB)]
# 上面的切片会变成 NB 个交错块；改成连续切分：
import math
k = math.ceil(len(dates_sorted) / NB)
blocks = [dates_sorted[i * k:(i + 1) * k] for i in range(NB)]
blocks = [b for b in blocks if b]

print("\n════════ walk-forward 定参（块内用之前块调 λ，块内评估）════════")
roll_fwd5, roll_fwd10, roll_fwd20 = [], [], []
roll_pos = [[] for _ in range(HMAX)]   # 各 k 正增长百分比的计数
roll_lam = []
for bi in range(1, len(blocks)):
    train_dates = [d for b in blocks[:bi] for d in b]
    # 调 λ：在训练集上最大化 fwd5 胜率
    best_lam, best_wr = 0, -1
    for lam in LAMBDAS:
        v = [x for d in train_dates for x in ranked_fwd(bydate[d], lam, a.top, 4)]
        wr = 100.0 * sum(1 for x in v if x > 0) / len(v) if v else 0
        if wr > best_wr:
            best_wr, best_lam = wr, lam
    roll_lam.append(best_lam)
    # 评估当前块
    for d in blocks[bi]:
        ent = bydate[d]
        order = sorted(ent.items(), key=lambda kv: -(kv[1][0] + best_lam * kv[1][1]))
        for sid, (mom, norm, fwd) in order[:a.top]:
            roll_fwd5.append(fwd[4])
            if len(fwd) > 9:
                roll_fwd10.append(fwd[9])
            if len(fwd) > 19:
                roll_fwd20.append(fwd[19])
            for kk in range(HMAX):
                roll_pos[kk].append(fwd[kk])
    print("  块%d: 训练=%d日 选λ=%d  块内=%d日" % (bi, len(train_dates), best_lam, len(blocks[bi])))

print("\n── walk-forward 加权（λ 由前述块滚动选出，均值 λ=%.1f）──" % (sum(roll_lam) / len(roll_lam)))
summarize(roll_fwd5, "滚动加权 fwd5")
summarize(roll_fwd10, "滚动加权 fwd10")
if roll_fwd20:
    summarize(roll_fwd20, "滚动加权 fwd20(需--hmax>=20)")
# 基线对照（同块评估，λ=0）
base_fwd5 = [x for bi in range(1, len(blocks)) for d in blocks[bi] for x in ranked_fwd(bydate[d], 0, a.top, 4)]
summarize(base_fwd5, "基线(λ=0) fwd5 对照")

print("\n════════ 选中票 D+1~D+%d 各交易日正增长百分比（滚动加权）════════" % HMAX)
print("%-6s %8s" % ("D+k", "正增长%"))
for kk in range(HMAX):
    vals = roll_pos[kk]
    if vals:
        wr = 100.0 * sum(1 for v in vals if v > 0) / len(vals)
        print("%-6d %7.1f%%" % (kk + 1, wr))
