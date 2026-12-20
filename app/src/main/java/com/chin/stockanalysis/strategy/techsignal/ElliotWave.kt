package com.chin.stockanalysis.strategy.techsignal

/**
 * 艾略特波浪买点（2026-12-14，PC 镜像 `smalltools/wave/elliott_wave.py`，改必须两端同改）。
 *
 * 用户口径：「A 档改成波浪理论，C 浪末端低吸 + 1/3 浪突破追都用，ZigZag 阈值按波动率」。
 *
 * ## 口径（与 PC 同式）
 * - 自适应阈值 `thr_i = clamp(ATR20_i / close_i * 100 * K, 3, 12)`，K=3.0；
 * - ZigZag 摆动点保留有序 `(idx, price, kind, confirmIdx)`；
 * - **买点一律用确认日**，不用极值日（否则是未来函数，回测假 PF>10）；
 * - 「突破」必须是**实时可判**的「收盘首次突破已确认的 1 浪高点」，不能事后用走完 5 浪筛样本。
 *
 * 回测（2012-2026 全池 845 只 / `smalltools/bt/elliott_bt.py`，确认日买入、−5% 止损）：
 * ```
 * A档分形5(同口径) n=236472  fwd5 +0.85% 胜47.5% PF1.49  兑现≥3% 40.0%
 * C末端·自适应K3    n=19879   fwd5 +1.35% 胜48.1% PF1.75  兑现≥3% 42.9% fwd20 +3.28%/PF2.22
 * 都用·自适应K3     n=41461   fwd5 +1.38% 胜45.3% PF1.67  兑现≥3% 45.5% fwd20 +2.90%/PF1.97
 * 固定5% 全面不如自适应；用极值日/事后形态会假高到 PF6.6（已修正，勿回退）
 * ```
 */
object ElliotWave {

    const val K = 3.0
    const val MIN_THR = 3.0
    const val MAX_THR = 12.0

    data class Pivot(val idx: Int, val price: Double, val kind: Char, val confirm: Int)

    private fun atr(h: List<Double>, l: List<Double>, c: List<Double>, n: Int = 20): DoubleArray {
        val nn = maxOf(2, n)
        val tr = DoubleArray(c.size) { i ->
            if (i == 0) maxOf(h[i] - l[i], 0.0)
            else maxOf(h[i] - l[i], kotlin.math.abs(h[i] - c[i - 1]),
                kotlin.math.abs(l[i] - c[i - 1]))
        }
        val out = DoubleArray(c.size)
        var s = 0.0
        for (i in tr.indices) {
            s += tr[i]
            if (i >= nn) s -= tr[i - nn]
            out[i] = s / minOf(i + 1, nn)
        }
        return out
    }

    fun thresholds(h: List<Double>, l: List<Double>, c: List<Double>, k: Double = K): DoubleArray {
        val a = atr(h, l, c)
        return DoubleArray(c.size) { i ->
            val px = if (c[i] > 0) c[i] else (h[i] + l[i]) / 2.0
            val v = if (px > 0) (a[i] / px * 100.0 * k) else 5.0
            maxOf(MIN_THR, minOf(MAX_THR, v))
        }
    }

    fun pivots(h: List<Double>, l: List<Double>, ths: DoubleArray): List<Pivot> {
        val n = minOf(h.size, l.size)
        if (n < 10) return emptyList()
        val out = mutableListOf<Pivot>()
        var dir = 1
        var extI = 0
        var extV = h[0]
        for (i in 1 until n) {
            val th = ths[i]
            if (dir >= 0) {
                if (h[i] > extV) { extI = i; extV = h[i] }
                if (extV > 0 && (extV - l[i]) / extV * 100.0 >= th) {
                    if (out.isEmpty() || out.last().kind != 'H') out.add(Pivot(extI, extV, 'H', i))
                    dir = -1; extI = i; extV = l[i]
                }
            } else {
                if (l[i] < extV) { extI = i; extV = l[i] }
                if (extV > 0 && (h[i] - extV) / extV * 100.0 >= th) {
                    if (out.isEmpty() || out.last().kind != 'L') out.add(Pivot(extI, extV, 'L', i))
                    dir = 1; extI = i; extV = h[i]
                }
            }
        }
        if (out.isEmpty() || out.last().idx != extI) {
            out.add(Pivot(extI, extV, if (dir >= 0) 'H' else 'L', n - 1))
        }
        return out
    }

    /** C 浪末端低吸：买点=C 低点被确认反弹那天（confirm）。 */
    fun cEnds(p: List<Pivot>): Set<Int> {
        val out = mutableSetOf<Int>()
        for (i in 0 until p.size - 3) {
            val (ha, la, hb, lc) = p.subList(i, i + 4)
            if (ha.kind != 'H' || la.kind != 'L' || hb.kind != 'H' || lc.kind != 'L') continue
            if (hb.price >= ha.price) continue         // B 反弹不过 A 顶
            if (lc.price >= la.price) continue         // C 必须创新低
            if (lc.idx - hb.idx < 2 || hb.idx - la.idx < 2) continue
            out.add(lc.confirm)
        }
        return out
    }

    /** 1/3 浪突破追：买点=收盘首次突破「已确认的 1 浪高点」那天（实时可判）。 */
    fun impulse(p: List<Pivot>, close: List<Double>): Set<Int> {
        val out = mutableSetOf<Int>()
        for (i in 0 until p.size - 3) {
            val (l1, h1, l2, h3) = p.subList(i, i + 4)
            if (l1.kind != 'L' || h1.kind != 'H' || l2.kind != 'L' || h3.kind != 'H') continue
            if (h3.price <= h1.price || l2.price <= l1.price) continue
            for (j in l2.idx..minOf(h3.idx, close.size - 1)) {
                if (j > h1.confirm && close[j] > h1.price) { out.add(j); break }
            }
        }
        return out
    }

    /** 统一入口（用户口径：两种买点都用 + 自适应阈值）。 */
    fun signals(h: List<Double>, l: List<Double>, c: List<Double>): Set<Int> {
        if (c.size < 80) return emptySet()
        val ths = thresholds(h, l, c)
        val p = pivots(h, l, ths)
        return (cEnds(p) + impulse(p, c))
            .filter { it >= 30 && it < c.size - 1 }.toSet()
    }
}
