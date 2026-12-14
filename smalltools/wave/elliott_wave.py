# -*- coding: utf-8 -*-
"""艾略特波浪：ZigZag 摆动段 → 5 浪推动 / ABC 调整 → 买点（2026-12-14）。

用户口径：「短线 A 档改成波浪理论，按 ABCDE 波浪买卖；C 浪末端低吸 + 1/3 浪突破追都用；
ZigZag 阈值按波动率看看」。

## 定义（单一事实源，APK 镜像 `ElliotWave.kt`）
1. ZigZag 摆动点：保留**有序** `(idx, price, 'H'/'L')`，反转阈值固定 5% 或波动率自适应。
2. 自适应阈值（逐 bar，无未来函数）：`thr_i = clamp(ATR20_i / close_i * 100 * K, 3, 12)`，K 默认 3.0。
3. **5 浪推动**：连续 6 个摆动点 `L1,H1,L2,H3,L4,H5` 满足
   `H3 > H1`、`H5 > H3`、`L2 > L1`、`L4 > L2`（2/4 浪不重叠）、`H3-L1` 非最短。
4. **ABC 调整**：连续 4 个摆动点 `H_A, L_A, H_B, L_C` 满足
   `H_B < H_A`（B 反弹不过 A 顶）、`L_C < L_A`（C 浪新低）。
5. 买点：
   - **C 末端低吸** = `L_C` 那根收盘；
   - **1/3 浪突破追** = `H1` 突破 `L1→H1` 前高那根、`H3` 突破 `H1` 那根收盘。
6. 卖点：**5 浪完成** = `H5` 那根收盘（用于持有期上限，回测另给固定持有）。

⚠ 本模块**不默认替换 A 档**（A=分形5，129 笔 PF1.46）：先用 `smalltools/bt/elliott_bt.py`
对比两种买点 × 两种阈值，数据赢了再切。
"""
import math

DEFAULT_K = 3.0
DEFAULT_THR = 5.0
MIN_THR, MAX_THR = 3.0, 12.0


def atr_series(high, low, close, n=20):
    """真实波幅 ATR(n) 序列（首根用 H−L）；返回与输入等长的 list。"""
    n = max(2, int(n))
    tr = []
    for i in range(len(close)):
        if i == 0:
            tr.append(max(high[i] - low[i], 0.0))
        else:
            tr.append(max(high[i] - low[i], abs(high[i] - close[i - 1]),
                          abs(low[i] - close[i - 1])))
    out, s = [], 0.0
    for i, v in enumerate(tr):
        s += v
        if i >= n:
            s -= tr[i - n]
        out.append(s / min(i + 1, n))
    return out


def adaptive_thresholds(high, low, close, k=DEFAULT_K, lo=MIN_THR, hi=MAX_THR):
    """逐 bar 自适应阈值：ATR20/close*100*K，clamp [lo, hi]。"""
    atr = atr_series(high, low, close)
    out = []
    for i in range(len(close)):
        px = close[i] if close[i] > 0 else (high[i] + low[i]) / 2
        v = (atr[i] / px * 100.0 * k) if px > 0 else DEFAULT_THR
        out.append(max(lo, min(hi, v)))
    return out


def zigzag_pivots(high, low, threshold=DEFAULT_THR, thresholds=None):
    """有序摆动点 [(idx, price, 'H'/'L', confirm_idx)]。

    ⚠ **confirm_idx 才是可执行买点**：pivot 极值要等后续反转达标才确认，
    直接用极值 idx 的收盘价买入 = 未来函数（回测会出现 PF>10 的假收益）。
    2026-12-14 实测修正前 C末端自适应K3 是 +5.70%/PF11.86，修正后见 elliott_bt.json。
    """
    n = min(len(high), len(low))
    if n < 10:
        return []
    def _thr(i):
        return float(thresholds[i]) if thresholds else float(threshold)

    piv = []
    direction = 1
    ext_i, ext_v = 0, high[0]
    for i in range(1, n):
        th = _thr(i)
        if direction >= 0:
            if high[i] > ext_v:
                ext_i, ext_v = i, high[i]
            if ext_v > 0 and (ext_v - low[i]) / ext_v * 100.0 >= th:
                if not piv or piv[-1][2] != 'H':
                    piv.append((ext_i, ext_v, 'H', i))     # i = 确认日
                direction = -1
                ext_i, ext_v = i, low[i]
        else:
            if low[i] < ext_v:
                ext_i, ext_v = i, low[i]
            if ext_v > 0 and (high[i] - ext_v) / ext_v * 100.0 >= th:
                if not piv or piv[-1][2] != 'L':
                    piv.append((ext_i, ext_v, 'L', i))     # i = 确认日
                direction = 1
                ext_i, ext_v = i, high[i]
    if not piv or piv[-1][0] != ext_i:
        piv.append((ext_i, ext_v, 'H' if direction >= 0 else 'L', n - 1))
    return piv


def abc_bottoms(piv):
    """ABC 调整末端：返回 C 浪低点的 idx 列表。形态 H_A→L_A→H_B→L_C。"""
    out = []
    for i in range(len(piv) - 3):
        ha, la, hb, lc = piv[i:i + 4]
        if not (ha[2] == 'H' and la[2] == 'L' and hb[2] == 'H' and lc[2] == 'L'):
            continue
        if hb[1] >= ha[1]:                 # B 反弹不过 A 顶
            continue
        if lc[1] >= la[1]:                 # C 必须创新低
            continue
        if lc[0] - hb[0] < 2 or hb[0] - la[0] < 2:
            continue
        out.append(lc[3])          # 确认日买入，不用极值日（防未来函数）
    return out


def impulse_breakouts(piv, close):
    """1/3 浪突破追：买点 = **实时可判**的「3 浪首次收盘突破 1 浪高点」那天。

    ⚠ 不能先用「已走完 5 浪」筛样本再回头挑买点 —— 那是事后选择偏差（实测会假高到 PF6.6）。
    这里只用 L1→H1→L2→H3 四段（当时都能看到），且要求 H1 已确认（confirm < 买点）。
    """
    out = []
    for i in range(len(piv) - 3):
        l1, h1, l2, h3 = piv[i:i + 4]
        if not (l1[2] == 'L' and h1[2] == 'H' and l2[2] == 'L' and h3[2] == 'H'):
            continue
        if h3[1] <= h1[1] or l2[1] <= l1[1]:     # 必须创新高、回撤不破起点
            continue
        for j in range(l2[0], min(h3[0], len(close) - 1) + 1):
            if j > h1[3] and close[j] > h1[1]:   # H1 已确认 + 收盘突破
                out.append(j)
                break
    return out


def wave_signals(high, low, close, mode="c_end", threshold=DEFAULT_THR,
                 k=DEFAULT_K, adaptive=False):
    """统一入口。mode: 'c_end' | 'impulse' | 'both'。返回买点 idx 列表（去重排序）。"""
    ths = adaptive_thresholds(high, low, close, k) if adaptive else None
    piv = zigzag_pivots(high, low, threshold, ths)
    out = []
    if mode in ("c_end", "both"):
        out += abc_bottoms(piv)
    if mode in ("impulse", "both"):
        out += impulse_breakouts(piv, close)
    return sorted(set(i for i in out if 30 <= i < len(close) - 1))


def wave_sell_points(high, low, close, threshold=DEFAULT_THR, k=DEFAULT_K, adaptive=False):
    """5 浪完成卖点（H5 idx）。"""
    ths = adaptive_thresholds(high, low, close, k) if adaptive else None
    piv = zigzag_pivots(high, low, threshold, ths)
    out = []
    for i in range(len(piv) - 5):
        l1, h1, l2, h3, l4, h5 = piv[i:i + 6]
        kinds = [x[2] for x in (l1, h1, l2, h3, l4, h5)]
        if kinds != ['L', 'H', 'L', 'H', 'L', 'H']:
            continue
        if h3[1] > h1[1] and h5[1] > h3[1] and l2[1] > l1[1] and l4[1] > l2[1]:
            out.append(h5[3])
    return sorted(set(out))
