# -*- coding: utf-8 -*-
"""分形维度因子（Katz / Higuchi）
============================================
两条「粗糙度」度量，输入一段序列，输出分形维度 D ∈ [1, 2]：

  D ≈ 1 → 路径光滑、单边、效率高（趋势态）
  D ≈ 2 → 路径曲折、来回震荡（噪声态）

两种实现严格因果：调用方负责只传入截至 t 的历史切片（rolling_fd 已按此实现）。

Katz (1988) 长度比值法
    D = log10(n) / (log10(n) + log10(d / L))
      n = 采样点数, L = 路径总长 Σ|Δx|, d = 首尾直线距离
      直线路径 L=d → D=1；路径越曲折 L/d 越大 → D 越大
      缺陷：对离群点敏感（一根跳空会把 L 抬高），实盘建议对 log 价格计算

Higuchi (1988) 路径长度法
    对 k = 1..kmax 按间隔 k 抽 k 组子序列，路径长度 L(k) ∝ k^(-D)
    D = -slope( ln L(k) ~ ln k )
      比盒计数法稳健，采样稀疏时路径自然缩短，斜率即维度

用法示例
    from _fractal_dim import rolling_fd, katz_fd, higuchi_fd
    fd = rolling_fd(np.log(closes), w=60, method="katz")
"""
import numpy as np


def katz_fd(x, planar_extent=True):
    """Katz 分形维度。x: 一维序列（建议 log 价格）。

    planar_extent=True（默认，Katz 原始定义）→ d = max|x - x[0]| 平面延展
        ——抗端点噪声：60 根窗口下饱和率仅 ~15%，中位 ~1.66，可用
    planar_extent=False → d = |x[-1] - x[0]|（短视频口径，首尾直线距离）
        ——缺陷：首尾恰好回到同一位置时 d≈0，D 被顶到 2.0；
          实测本池 45~52% 的窗口饱和，因子退化，不建议用
    """
    x = np.asarray(x, dtype=float)
    n = x.size
    if n < 4:
        return np.nan
    L = float(np.abs(np.diff(x)).sum())
    if not np.isfinite(L) or L <= 1e-12:
        return 1.0
    if planar_extent:
        d = float(np.max(np.abs(x - x[0])))
    else:
        d = float(abs(x[-1] - x[0]))
    if d <= 1e-12:
        return 2.0  # 首尾重合但路径非零 → 闭环，最粗糙
    D = np.log10(n) / (np.log10(n) + np.log10(d / L))
    return float(np.clip(D, 1.0, 2.0))


def higuchi_fd(x, kmax=8):
    """Higuchi 分形维度。kmax 一般取 4~10，越大越稳但需要更长窗口。
    经验：窗口 W 至少 8*kmax 才能保证每个 k 有足够子样。
    """
    x = np.asarray(x, dtype=float)
    N = x.size
    if N < 8:
        return np.nan
    kmax = int(min(kmax, max(2, N // 4)))
    Lk, ks = [], []
    for k in range(1, kmax + 1):
        Lm_sum = 0.0
        for m in range(k):
            idx = np.arange(m, N, k)
            if idx.size < 2:
                continue
            seg = x[idx]
            nmax = idx.size - 1
            # Higuchi: L_m(k) = Σ|Δ| · (N-1) / (nmax · k) / k
            Lm_sum += np.abs(np.diff(seg)).sum() * (N - 1) / (nmax * k) / k
        if Lm_sum <= 0:
            continue
        Lk.append(Lm_sum / k)
        ks.append(k)
    if len(ks) < 3:
        return np.nan
    lk = np.log(np.asarray(Lk, dtype=float))
    lkk = np.log(np.asarray(ks, dtype=float))
    if not np.all(np.isfinite(lk)):
        return np.nan
    slope = float(np.polyfit(lkk, lk, 1)[0])
    return float(np.clip(-slope, 1.0, 2.0))


def rolling_fd(x, w=60, method="katz", **kw):
    """滚动分形维度（严格因果）：out[t] 只用 x[t-w+1 .. t]，前 w-1 根为 NaN。

    method: "katz" | "higuchi"
    """
    x = np.asarray(x, dtype=float)
    n = x.size
    out = np.full(n, np.nan)
    if n < w:
        return out
    fn = katz_fd if method == "katz" else higuchi_fd
    for t in range(w - 1, n):
        out[t] = fn(x[t - w + 1: t + 1], **kw)
    return out


if __name__ == "__main__":
    # 自检：直线→1，正弦→~1.1-1.3，白噪声→~2
    rng = np.random.default_rng(7)
    line = np.arange(240, dtype=float)
    sine = np.sin(np.arange(240) * 2 * np.pi / 40) + 0.05 * rng.standard_normal(240)
    noise = rng.standard_normal(240).cumsum()
    for name, s in (("直线", line), ("正弦", sine), ("随机游走", noise)):
        print(f"{name:6s} Katz={katz_fd(s):.3f}  Higuchi={higuchi_fd(s):.3f}")
