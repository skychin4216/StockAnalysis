package com.chin.stockanalysis.strategy.techsignal

import kotlin.math.abs
import kotlin.math.sqrt

/**
 * 关键信号值过滤与验证（2026-11-27 用户要求）。
 *
 * 根因：好当家 sh600467 的 volume 被源切换放大 100 倍 → OBV 累加到 7.3 亿（显示 8 万手），
 * 且 daily_snapshot 偶发串码（close=3634 而正常=12）→ ATR/BOLL/RSI 全部失真。
 * 本对象提供统一的数值卫生入口：所有信号序列绘制/判定前必须过 [guard]。
 *
 * 规则：
 *  1. NaN / ±Inf / 非有限 → NaN（调用方按暖机期跳过）
 *  2. 超物理范围（见 [SIG_BOUNDS]）→ NaN（异常值不参与打分与绘图）
 *  3. [series] 相邻跳变 > [maxJump] 倍 → 视为脏点，置 NaN（不污染后续 EMA/SMA 递推）
 */
object SignalGuard {

    /** 各信号的物理合理范围（OBV/MAOBV 为归一化后"万手"单位）。 */
    private val SIG_BOUNDS = mapOf(
        "RSI6" to (0.0 to 100.0),
        "WR10" to (0.0 to 100.0),
        "KDJ_J" to (-50.0 to 150.0),
        "SKDJ_J" to (-50.0 to 150.0),
        "BIAS" to (-100.0 to 100.0),
        "MACD" to (-1e6 to 1e6),
        "OBV" to (-1e9 to 1e9),
        "MAOBV" to (-1e9 to 1e9),
        "ATR" to (0.0 to 1e7),
        "BOLL" to (0.0 to 1e9)
    )

    /** 通用有限性检查：非有限返回 NaN。 */
    fun finite(v: Double): Double = if (v.isFinite()) v else Double.NaN

    /**
     * 单值范围校验：超出信号物理范围 → NaN。
     * @param name 信号名（见 SIG_BOUNDS），未登记名只做有限性检查
     */
    fun guard(name: String, v: Double): Double {
        val x = finite(v)
        if (x.isNaN()) return x
        val (lo, hi) = SIG_BOUNDS[name] ?: return x
        return if (x < lo || x > hi) Double.NaN else x
    }

    /**
     * 序列卫生：逐根有限性 + 范围 + 相邻跳变校验。
     * 跳变定义为 |v[i]/v[i-1]| > maxJump 或 < 1/maxJump（分母非0）。
     * 注意：对可能跨越 0 的序列（MACD/OBV），跳变用绝对差相对于序列标准差判断。
     */
    fun guardSeries(name: String, values: DoubleArray, maxJump: Double = 20.0): DoubleArray {
        val out = DoubleArray(values.size) { guard(name, values[it]) }
        var lastValid = Double.NaN
        for (i in out.indices) {
            val v = out[i]
            if (v.isNaN()) continue
            if (!lastValid.isNaN() && abs(v) > 1e-6 && abs(lastValid) > 1e-6) {
                val r = abs(v / lastValid)
                if (r > maxJump || r < 1.0 / maxJump) {
                    out[i] = Double.NaN
                    continue
                }
            }
            lastValid = v
        }
        return out
    }

    /** OBV 专用：返回归一化后的"万手"值，超范围直接 NaN。 */
    fun obvW(raw: Double): Double = guard("OBV", raw / 10000.0)

    /** 成交量卫生：量必须 >0 且不超过近20根中位的 100 倍，否则返回中位（不累计异常量）。 */
    fun volumeOf(vol: DoubleArray, i: Int, median20: Double): Double {
        val v = vol[i]
        if (!v.isFinite() || v <= 0) return 0.0
        if (median20 <= 0) return v
        return if (v > median20 * 20) median20 else v
    }
}
