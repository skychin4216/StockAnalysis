# -*- coding: utf-8 -*-
"""奇异谱分析（SSA）原型（2026-10-11）。

对单变量时间序列：嵌入(trajectory matrix) → 协方差 SVD(幂迭代/Jacobi) → 取前 k 主成分
Hankel 平均重构趋势分量 → 用其斜率判定 上行/下行/震荡。

纯标准库实现，无 numpy 依赖。用于「上证/科创50 走势判断」试验节点。
"""
import math


def embed(series, lag):
    """嵌入为轨迹矩阵（list of lag 长度窗口）。"""
    n = len(series)
    if n < lag + 1:
        return []
    return [series[i:i + lag] for i in range(n - lag + 1)]


def _cov_top_eigvec(mat, lag, k=1, iters=200):
    """lag×lag 协方差矩阵 Jacobi 对角化，返回按特征值降序的 top-k 特征向量。"""
    m = len(mat)
    if m == 0:
        return [[0.0] * lag]
    C = [[0.0] * lag for _ in range(lag)]
    for a in mat:
        for i in range(lag):
            for j in range(lag):
                C[i][j] += a[i] * a[j]
    for i in range(lag):
        for j in range(lag):
            C[i][j] /= max(1, m - 1)
    V = [[1.0 if i == j else 0.0 for j in range(lag)] for i in range(lag)]
    for _ in range(iters):
        p, q, maxv = 0, 1, 0.0
        for i in range(lag):
            for j in range(i + 1, lag):
                if abs(C[i][j]) > maxv:
                    maxv = abs(C[i][j])
                    p, q = i, j
        if maxv < 1e-9:
            break
        theta = (C[q][q] - C[p][p]) / (2 * C[p][q]) if C[p][q] != 0 else 0.0
        t = math.copysign(1.0, theta) / (abs(theta) + math.sqrt(theta * theta + 1)) if theta != 0 else 1.0
        c, s = 1.0 / math.sqrt(t * t + 1), t * (1.0 / math.sqrt(t * t + 1))
        for i in range(lag):
            pi, qi = C[i][p], C[i][q]
            C[i][p], C[i][q] = c * pi - s * qi, s * pi + c * qi
        for i in range(lag):
            pi, qi = C[p][i], C[q][i]
            C[p][i], C[q][i] = c * pi - s * qi, s * pi + c * qi
        for i in range(lag):
            pi, qi = V[i][p], V[i][q]
            V[i][p], V[i][q] = c * pi - s * qi, s * pi + c * qi
    eig = [(C[i][i], [V[r][i] for r in range(lag)]) for i in range(lag)]
    eig.sort(key=lambda x: -x[0])
    return [vec for _, vec in eig[:k]]


def ssa_trend(series, lag=None, k=1):
    """SSA 重构趋势分量（前 k 主成分）。返回 (trend_list, direction)。"""
    n = len(series)
    if n < 6:
        return list(series), "样本不足"
    lag = lag or max(2, n // 3)
    lag = min(lag, n - 1)
    X = embed(series, lag)
    if not X:
        return list(series), "样本不足"
    vecs = _cov_top_eigvec(X, lag, k=k)
    recon = [0.0] * n
    cnt = [0] * n
    for vec in vecs:
        for r, row in enumerate(X):
            coeff = sum(row[i] * vec[i] for i in range(lag))
            comp = [coeff * v for v in vec]
            for i, v in enumerate(comp):
                idx = r + i
                if idx < n:
                    recon[idx] += v
                    cnt[idx] += 1
    trend = [recon[i] / cnt[i] if cnt[i] else series[i] for i in range(n)]
    # 方向：对重构趋势做最小二乘斜率，按整体水位归一（避免正弦相位导致的端点误判）
    mean_y = sum(trend) / n
    num = 0.0
    den = 0.0
    for i in range(n):
        d = i - (n - 1) / 2.0
        num += d * (trend[i] - mean_y)
        den += d * d
    slope_per = num / den if den else 0.0
    rel = slope_per / (abs(mean_y) + 1e-9)
    if rel > 0.0006:
        direction = "上行"
    elif rel < -0.0006:
        direction = "下行"
    else:
        direction = "震荡"
    return trend, direction


def index_trend(snaps, code, lag=None):
    """对指数 snaps（list[{close,...}]）做 SSA 走势判断。返回 (direction, last, slope_pct)。"""
    closes = [float(s.get("close") or 0) for s in (snaps or []) if s.get("close")]
    if len(closes) < 6:
        return ("样本不足", 0.0, 0.0)
    trend, direction = ssa_trend(closes, lag=lag)
    last = closes[-1]
    first = closes[0]
    slope_pct = (last / first - 1) * 100 if first else 0.0
    return (direction, last, slope_pct)
