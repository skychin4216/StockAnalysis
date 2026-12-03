import sys
import os
TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(TOOLS)
HERE = TOOLS
sys.path.insert(0, TOOLS)
# -*- coding: utf-8 -*-
"""GSP 图信号扩散引擎（移植自 origin/maosheng `strategy/gsp/GspEngine.kt` + `SectorResonanceEngine.kt`）

为什么移植
----------
maosheng 分支已有一套「板块共振 + 龙头扩散」的量化实现，dev 侧没有。本模块把它搬成
**纯标准库**（不依赖 numpy，与 `ssa.py` 同风格），作为选股四相架构里 Phase A/C 的
板块与龙头特征源。

核心口径（与原 Kotlin 逐行对齐，改动会破坏可比性）
--------------------------------------------------
1. 残差化：个股收益 - 大盘收益；板块锚（市值加权指数）收益 - 大盘收益
   → 去掉 β，只留「相对板块/大盘的超额结构」。
2. 邻接 W[i][j] = max(pearson(残差_i, 残差_j, window=40), 0)
3. 归一化拉普拉斯 L = I - D^{-1/2} W D^{-1/2}
4. 热核 e^{-tL} 用切比雪夫多项式 order=5/6 近似（256 点采样求系数）
5. 共模/特异分解：common = e^{-L}x，specific = x - common
6. 板块状态：先看锚趋势（20 日 ln 斜率 > 0.0004 且价 > EMA20），再看
   breadth（共模斜率为正的成分占比）与 tau（扩散衰减时间）
   - 趋势不向上            → 衰竭 DECAYING
   - breadth < 0.40        → 分化 DIVERGING
   - breadth < 0.60 或 tau < 1.5 → 萌芽 BOOTING
   - 其余                  → 共振 RESONATING
7. 扩散类型（判龙头是不是「孤龙」）：
   - leadShare = |f[leader]| / Σ|f| > 0.45        → 恶性孤龙 MALIGNANT
   - 活跃节点数(>0.2*max) >= max(2, 35%)          → 良性扩散 BENIGN
   - 其余                                          → 混乱分歧 CHAOTIC
8. 个股补涨/接力排序：
   score      = 0.40*slopeRank + 0.35*(1-specPct) + 0.25*(1-pos)
   relayScore = 0.50*(1-energy) + 0.30*(1-pos) + 0.20*(1-specPct)

用法
----
    from signals.gsp_diffusion import analyze_board
    res = analyze_board("BK0447", "半导体", stocks, bench_close, dates)
    res["state"], res["breadth"], res["tau"], res["diffusion"], res["leader"]["code"]

stocks 结构：[{"code","name","close":[...],"marketCap":float}]，close 与 dates 对齐。
"""
import math

# ── 板块状态 ──
DECAYING = "衰竭"
DIVERGING = "分化"
BOOTING = "萌芽"
RESONATING = "共振"

# ── 扩散类型 ──
BENIGN = "良性扩散"
MALIGNANT = "恶性孤龙"
CHAOTIC = "混乱分歧"

# 状态 -> 对个股打分的层级修正（供 Phase C 直接用，值按「共振最强、衰竭最弱」单调）
STATE_BONUS = {RESONATING: 1.00, BOOTING: 0.85, DIVERGING: 0.45, DECAYING: 0.10}
# 扩散类型 -> 龙头溢价系数（恶性孤龙不给溢价，因为它把能量吸干了）
DIFFUSION_BONUS = {BENIGN: 1.00, CHAOTIC: 0.55, MALIGNANT: 0.20}


def _last(arr, n):
    return arr[-n:] if len(arr) > n else arr[:]


def log_returns(p):
    out = []
    for i in range(1, len(p)):
        a = p[i - 1]
        b = p[i]
        if a and a > 0 and b and b > 0:
            out.append(math.log(b / a))
        else:
            out.append(0.0)
    return out


def residual_returns(r, m):
    n = min(len(r), len(m))
    return [r[len(r) - n + i] - m[len(m) - n + i] for i in range(n)]


def pearson(a, b, window):
    n = min(len(a), len(b), window)
    if n < 5:
        return 0.0
    xs = a[len(a) - n:]
    ys = b[len(b) - n:]
    mx = sum(xs) / n
    my = sum(ys) / n
    sxy = 0.0
    sxx = 0.0
    syy = 0.0
    for i in range(n):
        dx = xs[i] - mx
        dy = ys[i] - my
        sxy += dx * dy
        sxx += dx * dx
        syy += dy * dy
    if sxx < 1e-18 or syy < 1e-18:
        return 0.0
    return sxy / math.sqrt(sxx * syy)


def slope(series):
    """最小二乘斜率（x 用下标 0..n-1）。"""
    n = len(series)
    if n < 2:
        return 0.0
    mx = (n - 1) / 2.0
    my = sum(series) / n
    sxy = 0.0
    sxx = 0.0
    for i, y in enumerate(series):
        dx = i - mx
        sxy += dx * (y - my)
        sxx += dx * dx
    return sxy / sxx if sxx > 1e-12 else 0.0


def ema_series(p, span):
    if not p:
        return []
    k = 2.0 / (span + 1.0)
    out = [p[0]]
    for i in range(1, len(p)):
        out.append(p[i] * k + out[-1] * (1 - k))
    return out


def rank_normalize(arr):
    """把数组映射到 0~1 的排名（并列取平均位次）。"""
    n = len(arr)
    if n == 0:
        return []
    order = sorted(range(n), key=lambda i: arr[i])
    out = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and arr[order[j + 1]] == arr[order[i]]:
            j += 1
        avg = (i + j) / 2.0
        r = avg / (n - 1) if n > 1 else 0.5
        for k in range(i, j + 1):
            out[order[k]] = r
        i = j + 1
    return out


def rolling_percentile(series, window):
    """末值在最近 window 个取值中的历史分位（0~1，越小越"未兑现"）。"""
    if not series:
        return 0.5
    w = _last(series, window)
    cur = sum(w)
    hist = []
    for t in range(len(series)):
        lo = max(0, t - window + 1)
        hist.append(sum(series[lo:t + 1]))
    if not hist:
        return 0.5
    below = sum(1 for h in hist if h < cur)
    return below / float(len(hist))

# ======================== 图构造与滤波 ========================

def build_adjacency(residuals, window=40, min_corr=0.0):
    """W[i][j] = max(pearson(残差_i, 残差_j, window), min_corr)，保留下三角对称。"""
    n = len(residuals)
    w = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            c = pearson(residuals[i], residuals[j], window)
            val = c if c > min_corr else 0.0
            w[i][j] = val
            w[j][i] = val
    return w


def degrees(w):
    return [sum(row) for row in w]


def normalized_laplacian(w):
    """L = I - D^{-1/2} W D^{-1/2}"""
    n = len(w)
    deg = degrees(w)
    l = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(n):
            if i == j:
                l[i][j] = 1.0
            elif deg[i] > 1e-12 and deg[j] > 1e-12:
                l[i][j] = -w[i][j] / math.sqrt(deg[i] * deg[j])
            else:
                l[i][j] = 0.0
    return l


def mat_vec(m, v):
    n = len(m)
    return [sum(m[i][j] * v[j] for j in range(n)) for i in range(n)]


def lambda_max(l, iterations=60):
    """幂迭代求谱半径。"""
    n = len(l)
    if n == 0:
        return 1.0
    v = [1.0 / math.sqrt(n)] * n
    lam = 1.0
    for _ in range(iterations):
        w = mat_vec(l, v)
        lam = sum(v[i] * w[i] for i in range(n))
        norm = math.sqrt(sum(x * x for x in w))
        if norm < 1e-12:
            continue
        v = [x / norm for x in w]
    return max(abs(lam), 1e-9)


def cheb_coeffs(order, lmax, g):
    """256 点采样求切比雪夫系数。"""
    m = 256
    c = [0.0] * (order + 1)
    for k in range(order + 1):
        s = 0.0
        for j in range(m):
            th = math.pi * (j + 0.5) / m
            lam = lmax / 2.0 * (math.cos(th) + 1.0)
            s += g(lam) * math.cos(k * th)
        c[k] = 2.0 * s / m
    return c


def cheb_apply(l, x, order, g):
    """用切比雪夫多项式逼近 g(L)·x（A = (2/λmax)L - I，T_k = 2A T_{k-1} - T_{k-2}）。"""
    n = len(l)
    if n == 0:
        return []
    lmax = lambda_max(l)
    coef = cheb_coeffs(order, lmax, g)
    t_cur = list(x)
    t_prev = [0.0] * n
    out = [coef[0] / 2.0 * x[i] for i in range(n)]
    for k in range(1, order + 1):
        lx = mat_vec(l, t_cur)
        if k == 1:
            nxt = [2.0 / lmax * lx[i] - t_cur[i] for i in range(n)]
        else:
            nxt = [2.0 * (2.0 / lmax * lx[i] - t_cur[i]) - t_prev[i] for i in range(n)]
        for i in range(n):
            out[i] += coef[k] * nxt[i]
        t_prev = t_cur
        t_cur = nxt
    return out


def diffuse(l, s, t, order=5, lmax=None):
    """f = e^{-tL}·e_s：从节点 s 出发、扩散时间 t 后各节点收到的能量。

    lmax 可预传（analyze_board 已算过一次），否则每次会重跑 60 次幂迭代。
    """
    n = len(l)
    if n == 0:
        return []
    delta = [1.0 if i == s else 0.0 for i in range(n)]
    if lmax is None:
        lmax = lambda_max(l)
    coef = cheb_coeffs(order, lmax, lambda lam: math.exp(-t * lam))
    return _apply_with_coef(l, delta, order, lmax, coef)


def decay_tau(l, s, order=5, lmax=None):
    """扩散衰减时间 τ：ln(||f||²) 对 t 回归，τ = -1/slope；斜率不显著为负时返回 99。"""
    ts = [0.5, 1.0, 1.5, 2.0, 3.0, 4.0]
    ys = []
    if lmax is None:
        lmax = lambda_max(l)
    for t in ts:
        f = diffuse(l, s, t, order, lmax)
        e = max(sum(x * x for x in f), 1e-12)
        ys.append(math.log(e))
    mt = sum(ts) / len(ts)
    my = sum(ys) / len(ys)
    sxy = 0.0
    sxx = 0.0
    for i in range(len(ts)):
        dx = ts[i] - mt
        sxy += dx * (ys[i] - my)
        sxx += dx * dx
    sl = sxy / sxx if sxx > 1e-12 else -1.0
    if sl < -1e-4:
        return min(max(-1.0 / sl, 0.01), 99.0)
    return 99.0


def split(l, x, order=5):
    """共模/特异分解：common = e^{-L}x，specific = x - common。"""
    common = cheb_apply(l, x, order, lambda lam: math.exp(-lam))
    specific = [x[i] - common[i] for i in range(len(x))]
    return common, specific


def classify_diffusion(f, leader):
    """判扩散类型：能量是不是被龙头一个人吃掉。"""
    total = max(sum(abs(x) for x in f), 1e-9)
    lead_share = abs(f[leader] if leader < len(f) else 0.0) / total
    if lead_share > 0.45:
        return MALIGNANT, lead_share
    others = [abs(f[i]) for i in range(len(f)) if i != leader]
    mx = max(others) if others else 0.0
    if mx < 1e-12:
        return MALIGNANT, lead_share
    active = sum(1 for x in others if x > 0.2 * mx)
    need = max(2, int(len(others) * 0.35))
    return (BENIGN if active >= need else CHAOTIC), lead_share


def leader_scores(deg, turning):
    """龙头判定：度中心（网络位置）× 拐点型/动量型。
    turning=True 时给"底部拐点"加权，否则按度数单独排。"""
    n = len(deg)
    if n == 0:
        return []
    mx = max(deg) if max(deg) > 1e-9 else 1.0
    out = []
    for i in range(n):
        base = deg[i] / mx
        out.append(base * 1.4 + (0.6 if turning[i] else 0.0))
    return out

def _apply_with_coef(l, x, order, lmax, coef):
    """用已算好的系数执行 chebApply（避免每次重算 lambda_max / 256 点采样）。"""
    n = len(l)
    t_cur = list(x)
    t_prev = [0.0] * n
    out = [coef[0] / 2.0 * x[i] for i in range(n)]
    for k in range(1, order + 1):
        lx = mat_vec(l, t_cur)
        if k == 1:
            nxt = [2.0 / lmax * lx[i] - t_cur[i] for i in range(n)]
        else:
            nxt = [2.0 * (2.0 / lmax * lx[i] - t_cur[i]) - t_prev[i] for i in range(n)]
        for i in range(n):
            out[i] += coef[k] * nxt[i]
        t_prev = t_cur
        t_cur = nxt
    return out


def propagation_matrix(l, order=5, t=1.0):
    """一次性构造传播矩阵 P = e^{-tL}（n 次滤波，替代逐日 chebApply）。

    analyze_board 里要对 D(~140) 天分别做共模分解，逐日调用 chebApply 会重复
    计算 λmax 与 256 点切比雪夫系数。这里先按基向量求出完整 P，再用 P·x 得到每天的
    共模分量，结果与逐日 chebApply 完全等价（线性算子）。
    """
    n = len(l)
    if n == 0:
        return []
    lmax = lambda_max(l)
    coef = cheb_coeffs(order, lmax, lambda lam: math.exp(-t * lam))
    cols = []
    for s in range(n):
        e = [1.0 if i == s else 0.0 for i in range(n)]
        cols.append(_apply_with_coef(l, e, order, lmax, coef))
    return [[cols[j][i] for j in range(n)] for i in range(n)]


def _mat_apply(p, x):
    n = len(p)
    return [sum(p[i][j] * x[j] for j in range(n)) for i in range(n)]


def _transpose(mat):
    if not mat:
        return []
    rows = len(mat)
    cols = len(mat[0])
    return [[mat[i][j] for i in range(rows)] for j in range(cols)]


def _turning_flags(closes, m, win=20):
    """拐点型龙头判据：前一交易日是近 win 日最低价（或收盘）且当日收阳回升。

    说明：原 Kotlin 实现用的是「prev 为局部最低 + 当日不再新低」的写法，这里做等价近似，
    并在 docs 里标注为移植近似点（不影响度中心主导项）。
    """
    out = [False] * len(closes)
    for i, c in enumerate(closes):
        if len(c) < m or m < win + 1:
            continue
        prev = c[m - 2]
        win_min = min(c[m - win - 1:m - 1])
        out[i] = (prev <= win_min * 1.0001) and (c[m - 1] > prev)
    return out


def analyze_board(board_code, board_name, stocks, bench_close, dates,
                  window=40, order=5, diffuse_t=2.0, lookback=140,
                  leader_mode=0, min_corr=0.0):
    """板块共振分析（对齐 SectorResonanceEngine.analyze）。

    返回 dict；数据不足返回 None。
    """
    def _closes(arr):
        """容错：允许传 snaps(dict 列表) 或 float 列表。"""
        if not arr:
            return []
        if isinstance(arr[0], dict):
            return [float(x.get("close") or 0) for x in arr]
        return [float(x or 0) for x in arr]

    bench_close = _closes(bench_close)
    stocks = [dict(s, close=_closes(s.get("close"))) for s in stocks]
    valid = [s for s in stocks
             if s.get("close") and len(s["close"]) >= 60
             and "ST" not in (s.get("name") or "").upper()]
    if len(valid) < 5 or not bench_close or len(bench_close) < 60 or len(dates) < 60:
        return None

    m = min([lookback] + [len(s["close"]) for s in valid] + [len(bench_close), len(dates)])
    if m < 60:
        return None
    m = min(m, lookback)

    closes = [s["close"][-m:] for s in valid]
    caps = [float(s.get("marketCap") or 0.0) for s in valid]
    wsum = sum(caps)
    if wsum <= 0:
        caps = [1.0] * len(valid)
        wsum = float(len(valid))
    anchor = [sum(caps[i] * closes[i][t] for i in range(len(valid))) / wsum for t in range(m)]

    anchor_ret = log_returns(anchor)
    market_ret = log_returns(bench_close[-m:])
    n_s = len(valid)
    big_n = n_s + 1

    d_len = min(len(anchor_ret), len(market_ret))
    if d_len < 40:
        return None
    anchor_ret = anchor_ret[-d_len:]
    market_ret = market_ret[-d_len:]

    resid = [residual_returns(anchor_ret, market_ret)]
    for i in range(n_s):
        resid.append(residual_returns(log_returns(closes[i]), market_ret))

    w = build_adjacency(resid, window=window, min_corr=min_corr)
    l = normalized_laplacian(w)
    lmax = lambda_max(l)
    tau = decay_tau(l, 0, order, lmax)

    d = len(resid[0])
    k_days = min(20, d - 1)
    p_common = propagation_matrix(l, order, 1.0)

    common = []
    for t in range(d):
        vec = [resid[i][t] for i in range(big_n)]
        common.append(_mat_apply(p_common, vec))
    common_t = _transpose(common)          # [node][day]

    common_last = [[common_t[i + 1][d - k_days + k] for k in range(k_days)] for i in range(n_s)]
    common_slope = [slope(common_last[i]) for i in range(n_s)]

    spec = [[resid[i + 1][t] - common[t][i + 1] for t in range(d)] for i in range(n_s)]
    spec_pct = [rolling_percentile(spec[i], k_days) for i in range(n_s)]

    pos = []
    for i in range(n_s):
        c = closes[i]
        seg = c[-20:] if len(c) >= 20 else c
        lo = min(seg)
        hi = max(seg)
        pos.append((c[-1] - lo) / (hi - lo) if hi - lo > 1e-9 else 0.5)

    slope_rank = rank_normalize(common_slope)
    breadth = sum(1 for x in common_slope if x > 0) / float(n_s)

    ln_anchor = [math.log(x) if x > 0 else 0.0 for x in anchor]
    anchor_slope = slope(ln_anchor[-20:])
    ema20 = ema_series(anchor, 20)[-1]
    trend_up = anchor_slope > 0.0004 and anchor[-1] > ema20

    if not trend_up:
        state = DECAYING
    elif breadth < 0.40:
        state = DIVERGING
    elif breadth < 0.60 or tau < 1.5:
        state = BOOTING
    else:
        state = RESONATING

    return {
        "boardCode": board_code, "boardName": board_name,
        "state": state, "tau": tau, "lambdaMax": lmax, "breadth": breadth,
        "anchorSlope": anchor_slope, "anchorTrendUp": trend_up,
        "nStocks": n_s, "nBars": m,
        "valid": valid, "closes": closes, "pos": pos,
        "commonSlope": common_slope, "specPct": spec_pct, "slopeRank": slope_rank,
        "w": w, "l": l, "order": order, "diffuseT": diffuse_t,
        "leaderMode": leader_mode,
    }

def _finalize(res):
    """算龙头 + 扩散类型 + 候选排序（对应 SectorResonanceEngine.analyze 的后半段）。"""
    valid = res["valid"]
    closes = res["closes"]
    w = res["w"]
    l = res["l"]
    order = res["order"]
    n_s = res["nStocks"]
    m = res["nBars"]

    deg = degrees(w)
    mx_deg = max(deg) if deg and max(deg) > 1e-9 else 1.0

    if res["leaderMode"] == 1:
        # 动量型：度中心 0.7 + 近 5 日涨幅排名 0.3（原实现为 deg + ret5，此处归一化后加权）
        ret5 = []
        for c in closes:
            if len(c) >= 6 and c[-6] > 0:
                ret5.append(c[-1] / c[-6] - 1.0)
            else:
                ret5.append(0.0)
        r5_rank = rank_normalize(ret5)
        leader_sc = [0.7 * (deg[i + 1] / mx_deg) + 0.3 * r5_rank[i] for i in range(n_s)]
    else:
        turning = _turning_flags(closes, m)
        leader_sc = leader_scores([deg[i + 1] for i in range(n_s)], turning)

    leader_idx = max(range(n_s), key=lambda i: leader_sc[i]) if n_s else 0
    f = diffuse(l, leader_idx + 1, res["diffuseT"], order, res.get("lambdaMax"))
    diff_type, lead_share = classify_diffusion(f, leader_idx + 1)
    f_max = max([f[i] for i in range(1, n_s + 1)] or [1e-9])
    f_max = max(f_max, 1e-9)

    cands = []
    for i in range(n_s):
        energy = min(max(f[i + 1] / f_max, 0.0), 1.0)
        sr = res["slopeRank"][i]
        sp = res["specPct"][i]
        po = res["pos"][i]
        score = 0.40 * sr + 0.35 * (1.0 - sp) + 0.25 * (1.0 - po)
        relay = 0.50 * (1.0 - energy) + 0.30 * (1.0 - po) + 0.20 * (1.0 - sp)
        if energy < 0.35 and po < 0.55:
            tag = "未扩散·可埋伏"
        elif energy >= 0.70:
            tag = "已扩散·追高"
        else:
            tag = "跟随中"
        c = closes[i]
        chg = (c[-1] / c[-2] - 1.0) * 100 if len(c) >= 2 and c[-2] > 0 else 0.0
        cands.append({
            "code": valid[i].get("code", ""),
            "name": valid[i].get("name", ""),
            "price": c[-1],
            "changePct": round(chg, 2),
            "commonFollow": round(res["commonSlope"][i] * 100, 3),
            "specPercentile": round(sp, 4),
            "position": round(po, 4),
            "score": round(score, 4),
            "relayScore": round(relay, 4),
            "energy": round(energy, 4),
            "tag": tag,
        })

    res["leaderIdx"] = leader_idx
    res["leaderCode"] = valid[leader_idx].get("code", "") if n_s else ""
    res["leaderName"] = valid[leader_idx].get("name", "") if n_s else ""
    res["diffusion"] = diff_type
    res["leadShare"] = round(lead_share, 4)
    res["candidates"] = cands
    res["ranked"] = sorted(cands, key=lambda x: -x["score"])
    res["relay"] = sorted(cands, key=lambda x: -x["relayScore"])
    res["stateBonus"] = STATE_BONUS.get(res["state"], 0.5)
    res["diffusionBonus"] = DIFFUSION_BONUS.get(diff_type, 0.5)
    # 相对强弱分：普跌市里所有板块都会被判「衰竭」(trendUp=False)，stateBonus 无区分度，
    # 所以板块间横向比较必须用这个「不吃绝对方向」的分：广度 x 扩散持续性 x (1-孤龙度)。
    # 用途区分：state/stateBonus = 该不该进攻（绝对）；relScore = 选哪几个板块（横向）。
    rel = res["breadth"] * min(res["tau"] / 3.0, 1.0) * (1.0 - 0.5 * lead_share)
    res["relScore"] = round(rel * (1.0 if res["anchorTrendUp"] else 0.7), 4)
    for k in ("w", "l", "valid", "closes", "slopeRank", "commonSlope", "specPct", "pos"):
        res.pop(k, None)
    return res


def board_features(board_code, board_name, stocks, bench_close, dates, **kw):
    """对外主入口：返回板块共振 + 龙头 + 扩散 + 候选排序（不含大矩阵，便于落库/逐票传递）。"""
    res = analyze_board(board_code, board_name, stocks, bench_close, dates, **kw)
    if res is None:
        return None
    return _finalize(res)


def summary_line(res):
    """一行摘要，供推送/日志用。"""
    if not res:
        return "板块数据不足"
    return "[%s] %s | breadth=%.2f tau=%.2f | %s(lead=%s %.2f) 龙头=%s | 共振系数=%.2f" % (
        res["boardCode"], res["state"], res["breadth"], res["tau"],
        res["diffusion"], res["leaderCode"], res["leadShare"],
        res["leaderName"], res["stateBonus"] * res["diffusionBonus"])


# ======================== CLI：全板块扩散快照 ========================

def _load_universe():
    """读 kline_store + 行业映射，按行业聚成分股。"""
    import os
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    from kline.kline_store import load_store
    from util.industry_map import build_industry
    store = load_store()
    ind = build_industry()
    groups = {}
    for code, ent in (store or {}).items():
        if code.startswith("sh000") or code.startswith("sz399"):
            continue
        snaps = (ent or {}).get("snaps") or []
        if len(snaps) < 160:
            continue
        sec = ind.get(code[-6:], "")
        if not sec:
            continue
        closes = [float(s.get("close") or 0) for s in snaps]
        if closes[-1] <= 0:
            continue
        groups.setdefault(sec, []).append({
            "code": code, "name": ent.get("name", ""),
            "close": closes, "marketCap": 0.0})
    bench = ((store or {}).get("sh000001") or {}).get("snaps") or []
    return groups, bench, [s.get("date") for s in bench]


def snapshot_all(min_stocks=5, max_stocks=40):
    """全板块扩散快照，按 relScore 降序返回列表（落 data/_board_diffusion.json）。"""
    groups, bench, dates = _load_universe()
    out = []
    for sec, stocks in groups.items():
        if len(stocks) < min_stocks:
            continue
        r = board_features(sec, sec, stocks[:max_stocks], bench, dates)
        if not r:
            continue
        out.append({
            "board": sec, "state": r["state"], "breadth": round(r["breadth"], 3),
            "tau": round(r["tau"], 2), "leadShare": r["leadShare"],
            "diffusion": r["diffusion"], "relScore": r["relScore"],
            "leaderCode": r["leaderCode"], "leaderName": r["leaderName"],
            "nStocks": r["nStocks"],
            "topRelay": [(c["name"], c["code"], c["relayScore"], c["energy"])
                         for c in r["relay"][:3]],
            "topScore": [(c["name"], c["code"], c["score"]) for c in r["ranked"][:3]],
        })
    out.sort(key=lambda x: -x["relScore"])
    return out


def _main():
    import argparse
    import datetime
    import json
    import os
    ap = argparse.ArgumentParser(description="GSP 板块扩散快照")
    ap.add_argument("--all", action="store_true", help="扫全部行业并落 data/_board_diffusion.json")
    ap.add_argument("--board", default=None, help="只看单个行业（名称，如 半导体）")
    ap.add_argument("--save", action="store_true", help="与 --all 搭配：写盘")
    args = ap.parse_args()

    if args.board:
        groups, bench, dates = _load_universe()
        stocks = groups.get(args.board) or []
        if not stocks:
            print("没有该行业的成分股:", args.board)
            return
        r = board_features(args.board, args.board, stocks[:40], bench, dates)
        if not r:
            print("数据不足")
            return
        print(summary_line(r))
        print("  接力:", [(c["name"], c["relayScore"], c["energy"]) for c in r["relay"][:5]])
        print("  补涨:", [(c["name"], c["score"], c["tag"]) for c in r["ranked"][:5]])
        return

    rows = snapshot_all()
    print("%-12s %-5s %6s %6s %8s %-8s %8s  %s" % (
        "板块", "状态", "广度", "tau", "孤龙度", "扩散", "relScore", "龙头"))
    print("-" * 96)
    for x in rows:
        print("%-12s %-5s %6.2f %6.2f %8.2f %-8s %8.3f  %s" % (
            x["board"], x["state"], x["breadth"], x["tau"], x["leadShare"],
            x["diffusion"], x["relScore"], x["leaderName"]))
    if args.all and args.save:
        dst = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "_board_diffusion.json")
        dst = os.path.abspath(dst)
        payload = {"as_of": datetime.date.today().strftime("%Y-%m-%d"), "boards": rows}
        with open(dst, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
        print("已落盘:", dst)


if __name__ == "__main__":
    _main()
