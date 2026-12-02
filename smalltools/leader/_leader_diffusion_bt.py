# -*- coding: utf-8 -*-
"""龙头扩散 → 板块内选股 验证脚本（2026-11-01）

## 要回答的问题

用户提出的分层思路：**不要全市场 700 只建图**，而是
  ① 先看哪些板块的龙头在涨
  ② 在该板块的扩散网络里找"还没涨"的票
  ③ 剔除已经涨起来的（扩散已到位）

本脚本用真实日线验证：
  · 「板块已启动 → 滞涨票」是否真的优于「板块已启动 → 已跟涨票」（即剔除扩散相关对不对）
  · 「与板块的相关度」高 = 扩散已到位？该剔除还是该买？
  · α（去β残差）/ β（对大盘敏感度）/ pos20（价格位置）/ 流动性 各维度的增益

## 口径（严格无未来函数：交易日 t 只用 <= t 的数据）

  · 收益一律用 **close 对数收益**。⚠️ 不用 changePct：kline_store 的 changePct
    只有最近几个交易日有效，历史大面积为 0，用它回测等于把大半样本当停牌。
  · 板块 = data/_hot_sector_pool.json 的 ETF 主题（成员数 >= 8 且有日线）
  · 领涨龙头组 = 板块内 20 日涨幅 Top 15%（最少 2 只）
  · 板块启动 = 龙头组 20 日均涨幅 >= +8% 且 板块等权 20 日涨幅 − 沪深300 >= +3pp
  · 板块内剩余成员按 20 日涨幅排名分三档：已扩散(上1/3) / 中间 / 滞涨(下1/3)
  · corr60 = 与板块等权指数的 60 日收益率相关系数（"扩散相关"的严格定义）
  · β = 对沪深300 的 60 日滚动回归斜率；α残差 = 剥离 β 后的残差，近 20 日累计
  · pos20 = 累计收益曲线在近 20 日区间的位置（0=区间最低）
  · 流动性 = 近 20 日日均成交额（close × volume），过滤 < 5000 万的僵尸票
  · 前向收益 = 未来 5/10/20 个交易日的累计涨幅

## 用法

  python smalltools/leader/_leader_diffusion_bt.py
  python smalltools/leader/_leader_diffusion_bt.py --start 2020-01-01 --step 10

产出：data/_stats/leader_diffusion_bt.json
"""
import argparse
import json
import os
import sys

import numpy as np

# 2026-12-02：搬到 leader/ 后 HERE 固定 smalltools 根，ROOT 固定仓库根。
_HERE = os.path.dirname(os.path.abspath(__file__))
_TOOLS = os.path.dirname(_HERE)
_ROOT = os.path.dirname(_TOOLS)
for _p in (_TOOLS, _ROOT):
    if _p not in sys.path:
        sys.path.insert(0, _p)
HERE = _TOOLS
ROOT = _ROOT
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import _kline_store as K

HERE = _TOOLS
ROOT = _ROOT
DATA = os.path.join(ROOT, "data")
OUT_DIR = os.path.join(DATA, "_stats")
OUT_JSON = os.path.join(OUT_DIR, "leader_diffusion_bt.json")

BENCH = "sh000300"
W_MOM = 20
W_BETA = 60
MIN_MEMBERS = 8
LEADER_FRAC = 0.15
MIN_LEADER = 2
LEADER_MOM = 0.08
EXCESS = 0.03
MIN_AMOUNT = 5e7      # 近 20 日日均成交额下限（元）
MIN_VALID60 = 50      # 近 60 日至少有 50 根真实 bar


def _aligned(snaps, pos, N):
    """把一只票对齐到基准日历：返回 (rs, msk, amt)"""
    ii, cc, vv = [], [], []
    for s in snaps:
        k = pos.get(s["date"])
        if k is None:
            continue
        c = s.get("close")
        if c is None or c <= 0:
            continue
        ii.append(k)
        cc.append(float(c))
        vv.append(float(s.get("volume") or 0.0))
    rs = np.zeros(N)
    msk = np.zeros(N, dtype=bool)
    amt = np.zeros(N)
    if len(ii) < 2:
        return rs, msk, amt
    ii = np.asarray(ii)
    cc = np.asarray(cc)
    vv = np.asarray(vv)
    r = np.clip(np.log(cc[1:] / cc[:-1]), -0.5, 0.5)
    rs[ii[1:]] = r
    msk[ii] = True
    amt[ii] = cc * vv * 100.0     # volume 单位=手 → ×100 股
    return rs, msk, amt


def build_frames(store, pos, N):
    bret, _, _ = _aligned(store[BENCH]["snaps"], pos, N)
    prm = np.concatenate([[0.0], np.cumsum(bret)])
    prw = np.arange(N) + 1
    pst = np.clip(prw - W_BETA, 0, None)
    pmw = np.arange(N) + 1
    pmst = np.clip(pmw - 20, 0, None)

    frames = {}
    for code, v in store.items():
        if code == BENCH or not code.startswith(("sh", "sz", "bj")):
            continue
        snaps = v.get("snaps") or []
        if len(snaps) < 150:
            continue
        rs, msk, amt = _aligned(snaps, pos, N)
        if int(msk.sum()) < 150:
            continue
        cum = np.cumsum(rs)

        m = msk.astype(float)
        prs = np.concatenate([[0.0], np.cumsum(rs)])
        prss = np.concatenate([[0.0], np.cumsum(rs * rs)])
        p11 = np.concatenate([[0.0], np.cumsum(rs * bret)])
        pmm = np.concatenate([[0.0], np.cumsum(bret * bret)])
        pc = np.concatenate([[0.0], np.cumsum(m)])
        pa = np.concatenate([[0.0], np.cumsum(amt)])

        sx, sy = prs[prw] - prs[pst], prm[prw] - prm[pst]
        sxy, sxx = p11[prw] - p11[pst], prss[prw] - prss[pst]
        n = np.maximum(pc[prw] - pc[pst], 1.0)
        num = sxy - sx * sy / n
        den = sxx - sx * sx / n
        beta = np.clip(np.where(den > 1e-12, num / np.maximum(den, 1e-12), 1.0), -3.0, 3.0)
        resid = (rs - sx / n) - beta * (bret - sy / n)
        rescum = np.cumsum(resid)

        n60 = pc[prw] - pc[pst]
        liq = (pa[pmw] - pa[pmst]) / np.maximum(pc[pmw] - pc[pmst], 1.0)

        frames[code] = dict(cum=cum, beta=beta, rescum=rescum, msk=msk,
                            rs=rs, liq=liq, n60=n60)
    return frames, bret


def load_groups(store):
    hs = json.load(open(os.path.join(DATA, "_hot_sector_pool.json"), encoding="utf-8"))["stocks"]
    bare2full = {}
    for k in store:
        if k.startswith(("sh", "sz", "bj")):
            bare2full.setdefault(k[-6:], k)
    g = {}
    for code, info in hs.items():
        full = bare2full.get(code)
        if not full:
            continue
        for sec in info.get("sectors", []) or []:
            g.setdefault(sec, set()).add(full)
    return {k: sorted(v) for k, v in g.items() if len(v) >= MIN_MEMBERS}


def pct_rank(x):
    n = len(x)
    if n <= 1:
        return np.full(n, 0.5)
    return np.argsort(np.argsort(x)) / (n - 1.0)


def run(start, step, end=None):
    store = K.load_store()
    bdates = [s["date"] for s in store[BENCH]["snaps"]]
    pos = {d: i for i, d in enumerate(bdates)}
    N = len(bdates)
    frames, bret = build_frames(store, pos, N)
    groups = load_groups(store)

    # 板块等权日收益
    gret = {}
    for gname, members in groups.items():
        ms = [c for c in members if c in frames]
        if len(ms) < MIN_MEMBERS:
            continue
        gret[gname] = np.mean([frames[c]["rs"] for c in ms], axis=0)
    groups = {k: v for k, v in groups.items() if k in gret}
    print(f"板块(ETF主题) {len(groups)} 个，可用个股 {len(frames)} 只，交易日 {N} 根")

    t0 = bdates.index(start) if start in bdates else next(i for i, d in enumerate(bdates) if d >= start)
    t1 = N
    if end:
        t1 = bdates.index(end) if end in bdates else next((i for i, d in enumerate(bdates) if d > end), N)
    rebal = list(range(max(t0, W_BETA + W_MOM + 21), min(t1, N - 21), step))

    rows = []
    n_launch = 0
    for t in rebal:
        b20 = bret[t - W_MOM + 1:t + 1].sum()
        for gname, members in groups.items():
            ms = [c for c in members if c in frames and frames[c]["msk"][t]
                  and frames[c]["n60"][t] >= MIN_VALID60 and frames[c]["liq"][t] >= MIN_AMOUNT]
            if len(ms) < MIN_MEMBERS:
                continue
            mom = np.array([frames[c]["cum"][t] - frames[c]["cum"][t - W_MOM] for c in ms])
            nl = max(MIN_LEADER, int(round(len(ms) * LEADER_FRAC)))
            order = np.argsort(-mom)
            lead_idx = set(order[:nl].tolist())
            lead_mom = float(mom[list(lead_idx)].mean())
            grp_mom = float(mom.mean())
            launched = lead_mom >= LEADER_MOM and (grp_mom - b20) >= EXCESS
            if launched:
                n_launch += 1
            others = [i for i in range(len(ms)) if i not in lead_idx]
            if len(others) < 3:
                continue
            om = mom[others]
            rk = pct_rank(om)
            gw = gret[gname][t - W_BETA + 1:t + 1]
            gw = gw - gw.mean()
            gsd = float(np.sqrt((gw * gw).sum()))
            for k, i in enumerate(others):
                c = ms[i]
                f = frames[c]
                if t + 20 >= N or not (f["msk"][t + 5] and f["msk"][t + 10] and f["msk"][t + 20]):
                    continue
                cum = f["cum"]
                # 与板块的相关度（60 日）
                sw = f["rs"][t - W_BETA + 1:t + 1]
                sw = sw - sw.mean()
                ssd = float(np.sqrt((sw * sw).sum()))
                corr = float((sw * gw).sum() / (ssd * gsd)) if ssd > 1e-12 and gsd > 1e-12 else 0.0
                p20 = cum[t - W_MOM:t + 1]
                lo, hi_ = float(p20.min()), float(p20.max())
                pos20 = 0.5 if hi_ - lo < 1e-9 else (float(cum[t]) - lo) / (hi_ - lo)
                rows.append(dict(
                    date=bdates[t], group=gname, code=c, launched=bool(launched),
                    rank=float(rk[k]), beta=float(f["beta"][t]),
                    resid20=float(f["rescum"][t] - f["rescum"][t - W_MOM]),
                    corr60=corr, pos20=pos20, liq=float(f["liq"][t]),
                    f5=float(cum[t + 5] - cum[t]), f10=float(cum[t + 10] - cum[t]),
                    f20=float(cum[t + 20] - cum[t])))
    print(f"采样 {len(rebal)} 个交易日，板块-日 启动 {n_launch} 次，样本 {len(rows)} 条")
    return rows


def _stat(vals):
    a = np.array([x for x in vals if x is not None and np.isfinite(x)], dtype=float)
    if len(a) == 0:
        return dict(n=0, mean=0.0, win=0.0)
    return dict(n=int(len(a)), mean=float(a.mean() * 100), win=float((a > 0).mean() * 100))


def show(title, rows, key, cuts, out, tag):
    print("\n" + "-" * 98)
    print(title)
    print("-" * 98)
    print(f"{'分档':<20}{'样本':>7}{'未来5日':>20}{'未来10日':>20}{'未来20日':>20}")
    out["tables"][tag] = {}
    for label, f in cuts:
        sub = [r for r in rows if f(r)]
        st = {k: _stat([r[k] for r in sub]) for k in ("f5", "f10", "f20")}
        out["tables"][tag][label] = {"n": len(sub), **st}
        print(f"{label:<20}{len(sub):>7}" + "".join(
            f"{st[k]['mean']:>9.2f}% /{st[k]['win']:>4.1f}%" if st[k]["n"] else f"{'—':>20}"
            for k in ("f5", "f10", "f20")))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2023-01-01")
    ap.add_argument("--end", default=None)
    ap.add_argument("--step", type=int, default=5)
    ap.add_argument("--no-save", action="store_true")
    ap.add_argument("--tag", default=None)
    args = ap.parse_args()

    rows = run(args.start, args.step, args.end)
    if not rows:
        print("无样本")
        return
    out = {"start": args.start, "end": args.end, "step": args.step,
           "n_samples": len(rows), "tables": {}}

    print("\n" + "=" * 98)
    print("A. 板块已启动（龙头先涨）→ 板块内不同涨幅档（核心问题：要不要剔除已扩散）")
    show("", [r for r in rows if r["launched"]], "rank",
         [("已扩散(涨幅上1/3)", lambda r: r["rank"] >= 2 / 3),
          ("中间", lambda r: 1 / 3 < r["rank"] < 2 / 3),
          ("滞涨(涨幅下1/3)", lambda r: r["rank"] <= 1 / 3)], out, "A_launched_by_mom")

    show("B. 板块未启动（对照组，同样分档）", [r for r in rows if not r["launched"]], "rank",
         [("已扩散(涨幅上1/3)", lambda r: r["rank"] >= 2 / 3),
          ("中间", lambda r: 1 / 3 < r["rank"] < 2 / 3),
          ("滞涨(涨幅下1/3)", lambda r: r["rank"] <= 1 / 3)], out, "B_idle_by_mom")

    lau = [r for r in rows if r["launched"]]
    q = np.quantile([r["corr60"] for r in lau], [0.33, 0.67])
    show("C. 板块已启动 × 与板块 60 日相关度（「扩散相关」的严格定义）", lau, "corr60",
         [(f"高相关(上1/3, ρ>={q[1]:.2f})", lambda r: r["corr60"] >= q[1]),
          ("中相关", lambda r: q[0] < r["corr60"] < q[1]),
          (f"低相关(下1/3, ρ<={q[0]:.2f})", lambda r: r["corr60"] <= q[0])], out, "C_launched_by_corr")

    show("D. 板块已启动 × 滞涨票 × β（对沪深300）", [r for r in lau if r["rank"] <= 1 / 3], "beta",
         [("高β(上1/3)", lambda r: r["beta"] >= np.quantile([x["beta"] for x in lau], 0.67)),
          ("中β", lambda r: np.quantile([x["beta"] for x in lau], 0.33) < r["beta"] < np.quantile([x["beta"] for x in lau], 0.67)),
          ("低β(下1/3)", lambda r: r["beta"] <= np.quantile([x["beta"] for x in lau], 0.33))],
         out, "D_lagged_by_beta")

    lag = [r for r in lau if r["rank"] <= 1 / 3]
    aq = np.quantile([r["resid20"] for r in lag], [0.33, 0.67])
    show("E. 板块已启动 + 滞涨 × α 残差（20日累计，越低=越未兑现）", lag, "resid20",
         [("α已兑现(上1/3)", lambda r: r["resid20"] >= aq[1]),
          ("α中间", lambda r: aq[0] < r["resid20"] < aq[1]),
          ("α未兑现(下1/3)", lambda r: r["resid20"] <= aq[0])], out, "E_lagged_by_alpha")

    show("F. 板块已启动 + 滞涨 × pos20 价格位置", lag, "pos20",
         [("低位(<0.3)", lambda r: r["pos20"] < 0.3),
          ("中位(0.3~0.7)", lambda r: 0.3 <= r["pos20"] < 0.7),
          ("高位(>=0.7)", lambda r: r["pos20"] >= 0.7)], out, "F_lagged_by_pos")

    # G. 组合最优格：已扩散 + 低相关 + 低β
    show("G. 组合验证（板块已启动内）", lau, "combo",
         [("滞涨(下1/3)", lambda r: r["rank"] <= 1 / 3),
          ("已扩散(上1/3)", lambda r: r["rank"] >= 2 / 3),
          ("已扩散 + 低β(下1/3)", lambda r: r["rank"] >= 2 / 3 and r["beta"] <= np.quantile([x["beta"] for x in lau], 0.33)),
          ("已扩散 + 低相关(下1/3)", lambda r: r["rank"] >= 2 / 3 and r["corr60"] <= np.quantile([x["corr60"] for x in lau], 0.33)),
          ("滞涨 + 低β", lambda r: r["rank"] <= 1 / 3 and r["beta"] <= np.quantile([x["beta"] for x in lau], 0.33))],
         out, "G_combo")

    show("H. 板块启动信号本身是否有用（全体成员，不含分档）", rows, "signal",
         [("板块已启动", lambda r: r["launched"]),
          ("板块未启动", lambda r: not r["launched"])], out, "H_signal")

    # I. 「与龙头高相关」× 「没涨」的交叉（用户原话的严格对应）
    cq = np.quantile([r["corr60"] for r in lau], 0.5)
    show("I. 板块已启动 × 相关度(以中位数切) × 涨幅档 —— 「相关但没涨」到底该买还是该剔除", lau, "cross",
         [("高相关 + 已扩散", lambda r: r["corr60"] >= cq and r["rank"] >= 2 / 3),
          ("高相关 + 中间", lambda r: r["corr60"] >= cq and 1 / 3 < r["rank"] < 2 / 3),
          ("高相关 + 滞涨(你说的情境)", lambda r: r["corr60"] >= cq and r["rank"] <= 1 / 3),
          ("低相关 + 已扩散", lambda r: r["corr60"] < cq and r["rank"] >= 2 / 3),
          ("低相关 + 滞涨", lambda r: r["corr60"] < cq and r["rank"] <= 1 / 3)], out, "I_cross")
    print("=" * 98)

    if not args.no_save:
        os.makedirs(OUT_DIR, exist_ok=True)
        path = OUT_JSON
        if args.tag:
            path = os.path.join(OUT_DIR, f"leader_diffusion_bt_{args.tag}.json")
        json.dump(out, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print("已落盘:", path)


if __name__ == "__main__":
    main()
