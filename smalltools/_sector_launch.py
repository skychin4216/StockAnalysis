# -*- coding: utf-8 -*-
"""板块「龙头启动」判定 —— 板块层（β 层）的单一事实源（2026-11-01）。

## 定位

四相选股 Phase A 的板块层。**只出系数，不筛票**（与 `_phase_core` 的设计原则一致）。

## 为什么不是纯当天线性

用户指出：单看「当天龙头涨幅」只能算「已经发生的事情」，纯线性、纯实时，
不确定性大。因此本模块的产出**不是二值启动信号，而是 0~1 的连续分**，
并明确要求与两样东西融合后再用：

  1. `_gsp_diffusion.board_features()` 的 GSP 状态 / relScore（板块内结构）；
  2. 三态 链的经验因子（`_phase_factors`：主力阶段/控盘/筹码/振幅）。

`board_coef()` 会把三者乘成一个 0.90~1.12 的**排序系数**，而不是硬筛。
（依据 `docs/大盘环境与节日统计手册.md` §29：板块启动信号两段同向但只有
+0.6~0.7pp/20日、胜率≈50%，够不上硬筛资格。）

## 口径（与 `_leader_diffusion_bt.py` 回测完全一致，勿各自改）

  · 领涨龙头组 = 板块内 20 日涨幅 Top 15%（最少 2 只）
  · 板块启动 = 龙头组 20 日均涨幅 >= +8% 且 板块等权 20 日涨幅 − 基准 >= +3pp
  · 收益一律用 close 对数收益（**不用 changePct**：kline_store 里它只有最近几天有效）
"""
import math

W_MOM = 20
LEADER_FRAC = 0.15
MIN_LEADER = 2
LEADER_MOM = 8.0        # %
EXCESS = 3.0            # pp
MIN_MEMBERS = 5

# board_coef 的取值范围：只改排序，不改候选集合
COEF_LO = 0.90
COEF_HI = 1.12


def _chg(closes, n):
    """近 n 日涨幅（%），用 close 比值（不是 changePct）。"""
    if not closes or len(closes) <= n:
        return 0.0
    a, b = closes[-n - 1], closes[-1]
    if a is None or b is None or a <= 0 or b <= 0:
        return 0.0
    try:
        return (float(b) / float(a) - 1.0) * 100.0
    except Exception:
        return 0.0


def judge(members, bench_closes):
    """板块启动判定。

    members: [{'code','name','close':[...]}]（close 按日期升序，尾部对齐）
    bench_closes: 基准指数 close 序列

    返回 dict 或 None（成员不足）：
      leaderMom  龙头组 20 日均涨幅%
      groupMom   板块等权 20 日涨幅%
      excess     超额（groupMom - benchMom）pp
      launched   是否达到启动阈值
      score      0~1 连续分（0.5=中性）
      leaderCodes/leaderNames
    """
    if not members or not bench_closes or len(bench_closes) <= W_MOM:
        return None
    moms, valid = [], []
    for m in members:
        cl = m.get("close") or []
        if len(cl) < W_MOM + 2:
            continue
        c = cl[-1]
        if c is None or c <= 0:
            continue
        moms.append(_chg(cl, W_MOM))
        valid.append(m)
    n = len(moms)
    if n < MIN_MEMBERS:
        return None

    order = sorted(range(n), key=lambda i: -moms[i])
    nl = max(MIN_LEADER, int(round(n * LEADER_FRAC)))
    lead = order[:nl]
    lead_mom = sum(moms[i] for i in lead) / float(nl)
    grp_mom = sum(moms) / float(n)
    bench_mom = _chg(bench_closes, W_MOM)
    excess = grp_mom - bench_mom

    launched = lead_mom >= LEADER_MOM and excess >= EXCESS
    # 连续分：龙头动量与超额各占一半，0.5 为中性
    s1 = _squash((lead_mom - LEADER_MOM * 0.5) / (LEADER_MOM * 1.5))
    s2 = _squash((excess - EXCESS * 0.5) / (EXCESS * 1.5))
    score = 0.5 + 0.25 * s1 + 0.25 * s2

    return {
        "leaderMom": round(lead_mom, 2),
        "groupMom": round(grp_mom, 2),
        "benchMom": round(bench_mom, 2),
        "excess": round(excess, 2),
        "launched": bool(launched),
        "score": round(max(0.0, min(1.0, score)), 4),
        "nMembers": n,
        "leaderCodes": [valid[i].get("code") for i in lead],
        "leaderNames": [valid[i].get("name") for i in lead],
    }


def _squash(x):
    """把无界量压到 (-1, 1)，避免单个极端票主导。"""
    try:
        x = float(x)
    except Exception:
        return 0.0
    return math.tanh(x)


def board_coef(launch, rel_rank=None, gsp_state=None, w_launch=1.0, w_rank=1.0,
               sign=1.0):
    """板块排序系数（0.90~1.12）：龙头启动 + GSP 横向排名 + 绝对状态。

    launch     : judge() 的返回，或 None
    rel_rank   : GSP relScore 归一排名 0~1（None=不参与）
    gsp_state  : '共振'/'萌芽'/'分化'/'衰竭'（None=不参与）
    sign       : **默认 +1 = 启动加分**（与 `_phase_core.PERIOD_DEF` 主链一致）；
                 -1 = 启动降分，**仅用于回测对照**，不要接到生产调用方。

    ── sign 方向的最终口径（2026-11-01 复测，本文件此前写反了）──────────
    历史上有过「sign 要取 -1」的结论，那是在**行业映射覆盖率仅 30.8%** 时测出来的：
    板块层系数只落到三成候选上，等于随机扰动，所以当时看到「+1 全部 -2pp、
    0% 锚点跑赢」。覆盖率补到 98.3%（`_phase_core._industry_ext`）后复测，
    同一配置变成 **-0.09 ~ +1.21pp**，即方向翻正、幅度落进噪声。

    `_phase_factor_bt.py` 全锚点复测（81 锚点 / 短线 / k=1,2,3），20 日配对差：
        k=1  launch(sign=+1) +0.60pp (t=+0.76) vs launchI(sign=-1) -0.85pp (t=-1.04)
        k=2  launch          +0.80pp (t=+1.24) vs launchI         +0.34pp (t=+0.52)
        k=3  launch          +0.37pp (t=+0.97) vs launchI         -0.30pp (t=-0.64)
    → 三个 k 上 +1 均优于 -1，但 |t| < 1.3，**方向可信、强度不足以硬筛**。

    结论：sign=+1 为唯一默认；板块层只当 0.90~1.12 的排序微调，
    强度用 w_launch 调（短线 0.5 / 中长线 1.0），不要改 sign 方向。

    ⚠️ 只乘分不改候选集：§29 回测里板块启动 +0.6~0.7pp/20日，不足以硬筛。
    """
    c = 1.0
    if launch and w_launch:
        dev = (launch["score"] - 0.5) * sign
        c *= 1.0 + w_launch * dev * 0.16
        if launch.get("launched"):
            c *= 1.0 + 0.02 * w_launch * sign
    if rel_rank is not None and w_rank:
        c *= 1.0 + w_rank * (float(rel_rank) - 0.5) * 0.10
    if gsp_state:
        c *= {"共振": 1.04, "萌芽": 1.02, "分化": 0.98, "衰竭": 0.96}.get(gsp_state, 1.0)
    return max(COEF_LO, min(COEF_HI, c))
