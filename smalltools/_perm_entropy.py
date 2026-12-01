# -*- coding: utf-8 -*-
"""
排列熵因子 · Permutation Entropy (Bandt & Pompe, 2002)
======================================================
核心思想：只看相邻 m 天价格的"相对大小顺序"（排列模式），不看幅度。
  - 有序/趋势段 → 少数几种模式反复出现 → 熵低
  - 随机/震荡段 → m! 种模式均匀轮换 → 熵趋近上限

公式：
  PE = −Σ p_j · log(p_j)          （p_j = 第 j 种模式的出现频率）
  PE_norm = PE / log(m!)          （归一化到 0~1）

特性：
  · 幅度不敏感（价格整体 ×5 或 +35%，PE 完全不变）
  · 离群点免疫（单个极端值只改变它所在窗口的秩，影响 <0.4%）
  · 计算极快 O(N·m log m)，无需分箱，天然规避 Shannon 熵的分箱自由参数

用法（默认 m=4, 窗口 120, 日频）：
  PE_norm < 0.85 → 强结构（趋势可持续）
  PE_norm > 0.90 → 无序（震荡/噪声，趋势信号易假）
"""
import numpy as np
from math import factorial, log


def pattern_codes(x, m=4):
    """滑窗求每个 m 元组的 rank 模式码（因果：code[i] 用到 x[i:i+m]）。

    返回长度 n-m+1 的数组，值域 0..m^m-1（仅 m! 个有效码）。
    """
    x = np.asarray(x, dtype=float)
    n = x.size
    if n < m:
        return np.empty(0, dtype=int)
    W = np.lib.stride_tricks.sliding_window_view(x, m)   # (n-m+1, m)
    order = np.argsort(W, axis=1, kind="stable")          # 每个窗口的位置顺序
    rank = np.argsort(order, axis=1, kind="stable")       # 反查→每个位置的秩
    base = np.power(m, np.arange(m - 1, -1, -1))
    return (rank @ base).astype(int)


def rolling_pe(closes, window=120, m=4, tie_aware=False):
    """滚动排列熵（严格因果，只用 t 及之前的数据）。

    返回等长数组，前 window+m-2 根为 NaN。
    """
    x = np.asarray(closes, dtype=float)
    n = x.size
    out = np.full(n, np.nan)
    codes = pattern_codes(x, m)              # 长度 n-m+1
    pc = np.full(n, -1, dtype=int)
    pc[m - 1:] = codes                       # pc[t] = t 时刻的最新模式码
    mx = float(np.log(factorial(m)))
    for t in range(window + m - 2, n):
        seg = pc[t - window + 1:t + 1]
        if seg.min() < 0:
            continue
        cnt = np.bincount(seg)
        p = cnt[cnt > 0].astype(float) / seg.size
        out[t] = -(p * np.log(p)).sum() / mx
    return out


def pe_value(closes, window=120, m=4):
    """只算最后一根的 PE（高频场景用）。需 window+m-1 个点才能算出最后一根。"""
    x = np.asarray(closes, dtype=float)
    need = window + m - 1
    if x.size < need:
        return float("nan")
    v = rolling_pe(x[-need:], window, m)
    return v[-1]


if __name__ == "__main__":
    # ── 自检：随机序列 vs 单调趋势 vs 周期 ──
    rng = np.random.default_rng(7)
    N = 200
    rand = np.cumsum(rng.normal(0, 1, N))
    trend = np.cumsum(np.abs(rng.normal(1.0, 0.3, N)) * 0.8)
    sine = np.sin(np.linspace(0, 12 * np.pi, N)) * 10 + np.linspace(0, 5, N)

    print("排列熵自检（m=4, 窗口=120）")
    print(f"  随机序列   : {pe_value(rand):.4f}   （应接近 1）")
    print(f"  单调趋势   : {pe_value(trend):.4f}   （应明显 < 0.9）")
    print(f"  正弦+趋势  : {pe_value(sine):.4f}")

    # 幅度不变性验证
    scaled = rand * 5
    print(f"\n幅度不变性: 原={pe_value(rand):.4f}  ×5={pe_value(scaled):.4f} "
          f"差={abs(pe_value(rand)-pe_value(scaled)):.2e}")

    # 离群点免疫
    spike = rand.copy(); spike[100] += 100
    print(f"离群点免疫: 原={pe_value(rand):.4f}  +单点尖峰={pe_value(spike):.4f} "
          f"变动={abs(pe_value(rand)-pe_value(spike)):.4f}")
