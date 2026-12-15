package com.chin.stockanalysis.strategy.techsignal

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

/**
 * WBO E 档：左侧低吸 + 右侧确认 双入口（2026-12-15 用户口径）。
 *
 * APK 端镜像 PC 端 `smalltools/wbo/wbo_rebound.py`（单一事实源在 PC，两端同式）。
 * 回测 `smalltools/bt/rebound_pattern_bt.py`（400 只 × 3000 根，锚点每 5 根，
 * 确认日买入、−5% 止损、fwd5/fwd10 收盘 + 期间最高）：
 *
 *   形态              n      fwd5    胜率    PF     兑现≥3%
 *   L1 长下影线     8661   +0.56%  44.3%  1.28   39.8%
 *   L2 长下影+放量   544   +0.36%  42.1%  1.16   43.0%  ← 放量单独看无增量
 *   L3 长下影+缩量  3791   +0.61%  44.2%  1.32   39.3%
 *   L4 地量十字星   2470   +0.19%  42.7%  1.10   35.8%
 *   L5 破位反包      450   +0.49%  42.4%  1.24   39.1%
 *   L6 长下影+超跌   836   +1.66%  47.5%  1.82   52.3%  ← 左侧低吸基准
 *   L7 长下影+站MA5 4590   +0.63%  45.0%  1.32   40.7%
 *   L8 近3日≥2根下影 2114  +0.61%  44.9%  1.31   38.2%
 *
 * 长下影按 pos60 分层：深跌(≤−30%) n=819 PF1.83 兑现53.1%；
 * 中跌(−30~−15%) PF1.23；浅跌(−15~0%) PF1.22；非跌 0 样本（长下影本身即下跌形态）。
 * → 超额几乎全部来自 **超跌**，不是「放量」。
 *
 * 右侧确认分层（L6 票 T+1 状态）：
 *   T+1涨+站MA5/10/20  n=120 f5=+6.05% 胜67.5% PF6.77 兑现82.5%  ← 主战场
 *   T+1涨+站MA5/10     n=102 f5=+4.61% 胜63.7% PF4.49 兑现78.4%
 *   T+1涨+站MA5        n=94  f5=+1.87% 胜54.3% PF2.18 兑现66.0%
 *   T+1涨(仅涨)        n=78  f5=+2.87% 胜61.5% PF3.16 兑现57.7%
 *   T+1跌(未确认)      n=314 f5=−0.81% 胜31.8% PF0.72 兑现33.4%  ← 负期望，硬排除
 *
 * → 双入口成立：左侧低吸（PF1.82，弱但正）+ 右侧确认（PF6.77，主战场）。
 *   未确认 = 负期望 → 硬排除，不是降权。
 */
object WboRebound {

    /** 下影线 ≥ 实体 × 2.0 */
    private const val SHADOW_BODY_RATIO = 2.0

    /** 下影线 ≥ 当根振幅 × 40% */
    private const val SHADOW_RANGE_RATIO = 0.40

    /** 超跌：收盘较 60 日高 ≤ −30% */
    private const val POS60_DEEP = -0.30

    /** 放量/缩量对照的前 N 日均量 */
    private const val VOL_MA_LEN = 5

    /** E 档命中信息 */
    data class Hit(
        val index: Int,
        val flag: String,
        val confirmed: Boolean,
        val confirmScore: Int,
        val confirmLabel: String?,
        val pos60: Double,
        val volRatio: Double?
    )

    private fun ma(vals: List<Double>, n: Int, i: Int): Double? {
        if (i + 1 < n) return null
        var s = 0.0
        for (k in i - n + 1..i) s += vals[k]
        return s / n
    }

    /** 长下影线判定（阳线 + 下影 ≥ 实体×2 + 下影 ≥ 振幅×40%）。 */
    fun longLowerShadow(bars: List<DailySnapshotEntity>, i: Int): Boolean {
        if (i < 0 || i >= bars.size) return false
        val b = bars[i]
        val h = if (b.high > 0) b.high else b.close
        val l = if (b.low > 0) b.low else b.close
        val c = b.close
        val o = if (b.open > 0) b.open else b.close
        if (h <= 0 || l <= 0 || c <= 0) return false
        val rng = h - l
        if (rng <= 0) return false
        val lower = minOf(o, c) - l
        val body = abs(c - o)
        if (c <= o) return false            // 必须阳线
        return lower >= body * SHADOW_BODY_RATIO && lower / rng >= SHADOW_RANGE_RATIO
    }

    /** 收盘较近 60 日最高价的相对位置（负 = 距高点跌幅）。 */
    fun pos60(bars: List<DailySnapshotEntity>, i: Int): Double {
        if (i < 0 || i >= bars.size) return 0.0
        var hi = 0.0
        for (k in maxOf(0, i - 59)..i) hi = maxOf(hi, bars[k].high)
        val c = bars[i].close
        if (hi <= 0 || c <= 0) return 0.0
        return c / hi - 1.0
    }

    /** 当日量 / 前 N 日均量（无历史返回 null）。 */
    fun volumeRatio(bars: List<DailySnapshotEntity>, i: Int): Double? {
        if (i < VOL_MA_LEN || i >= bars.size) return null
        var vma = 0.0
        for (k in maxOf(0, i - VOL_MA_LEN) until i) vma += bars[k].volume.toDouble()
        vma /= VOL_MA_LEN
        if (vma <= 0) return null
        return bars[i].volume.toDouble() / vma
    }

    /**
     * 左侧低吸判据：深跌 + 长下影线。返回 true/false。
     */
    fun leftEntry(bars: List<DailySnapshotEntity>, i: Int): Boolean {
        if (i < 60 || i >= bars.size) return false
        if (!longLowerShadow(bars, i)) return false
        return pos60(bars, i) <= POS60_DEEP
    }

    /**
     * 右侧确认判据：信号日(i)之后 T+1 站回 MA5/MA10/MA20。
     * 用的是 i+1 这根**已收盘**的 K 线 → 调用方在 i+1 收盘后才用它下单 = 无未来函数。
     * 返回 confirmScore（1=只站MA5 / 2=+MA10 / 3=+MA20），未确认返回 0。
     */
    fun rightConfirm(bars: List<DailySnapshotEntity>, i: Int): Pair<Int, String?> {
        val j = i + 1
        if (j < 20 || j >= bars.size) return 0 to null
        val cl = bars.map { it.close.toDouble() }
        if (cl[j] <= 0) return 0 to null
        if (cl[j] <= cl[i]) return 0 to null       // T+1 必须涨，否则未确认 = 负期望
        val m5 = ma(cl, 5, j) ?: return 0 to null
        val m10 = ma(cl, 10, j) ?: return 0 to null
        val m20 = ma(cl, 20, j) ?: return 0 to null
        if (cl[j] < m5) return 0 to null            // 没站回 MA5 → 未确认
        var score = 1
        val labels = mutableListOf("MA5")
        if (cl[j] >= m10) { score++; labels.add("MA10") }
        if (cl[j] >= m20) { score++; labels.add("MA20") }
        return score to labels.joinToString("/")
    }

    /**
     * 在最近 lookback 根内找「左侧低吸 + 可选右侧确认」的候选。
     * rightOnly=true → 只返回已确认的（默认口径，与 PC WBO_E_RIGHT_CONFIRM=on 同式）。
     */
    fun scan(bars: List<DailySnapshotEntity>, lookback: Int = 3, rightOnly: Boolean = true): Hit? {
        val n = bars.size
        for (k in 1..maxOf(1, lookback)) {
            val i = n - k
            if (i < 60) break
            if (!leftEntry(bars, i)) continue
            val (score, label) = rightConfirm(bars, i)
            val confirmed = score > 0
            if (rightOnly && !confirmed) continue
            val p60 = pos60(bars, i)
            val vr = volumeRatio(bars, i)
            val flag = if (confirmed) "🅴E·右侧确认(确认站$label)" else "🅴E·左侧低吸(深跌长下影)"
            return Hit(i, flag, confirmed, score, label, p60, vr)
        }
        return null
    }

    /** 右侧确认额外加分（站MA5/10/20 → +5/+10/+15），与 PC 同式。 */
    fun confirmBonus(hit: Hit): Int = if (hit.confirmed) hit.confirmScore * 5 else 0

    /** 只做右侧确认（默认 on；prefs wbo_e_right_confirm=off 可关）。 */
    fun rightOnly(ctx: android.content.Context): Boolean {
        // prefs 名与 WboShort.wboSchemes 同源（quant_strategy），勿另起名字
        val v = ctx.getSharedPreferences("quant_strategy", android.content.Context.MODE_PRIVATE)
            .getString("wbo_e_right_confirm", "on") ?: "on"
        return v.lowercase() !in setOf("0", "off", "false", "no")
    }
}
