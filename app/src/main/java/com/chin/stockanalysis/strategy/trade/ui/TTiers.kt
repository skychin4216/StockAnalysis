package com.chin.stockanalysis.strategy.trade.ui

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity

/**
 * 做T 档位 **唯一事实源**（2026-11-14 用户口径）。
 *
 * 用户问题：「目前所有做T 的地方是否用同一个算法？低吸 2.44~2.48、高抛 2.48~2.52，中间价格一样」。
 * 根因：解套页/信号页按「区间中点对分」切低吸/高抛，两条区间的接缝落在同一个价（中点），
 *      于是低吸上沿 == 高抛下沿 == 2.48 —— 按这个价挂单等于「买 2.48 卖 2.48」，价差为 0。
 * 修法：中点两侧各留一段**空档（dead zone）**，让 低吸上沿 < 高抛下沿 恒成立，价差至少覆盖双边成本。
 *
 * 与 PC 的分工（PC = 算法源）：
 *  · `smalltools/_t_range.predict_range`  → 本文件 [predictRange]（区间 + 振幅 + 上行占比）
 *  · `smalltools/_t_range.live_levels`    → 本文件 [levels]（盘中按实时价 + 三态偏置重算）
 *  · `smalltools/_t_range.tiers`          → 本文件 [tiers]（三点挂单档）
 *  · 本文件新增 [split]（低吸/高抛区间 + 空档），是**所有页面的区间切分入口**。
 *
 * 调用方（改口径请只改这里）：
 *  解套页 UnwindWorkbenchFragment.TRange · 自动做T AutoTradeExecutor · 信号页区间展示
 */
object TTiers {

    /** 空档占区间跨度的比例（10% ≈ 振幅 4% 的票留出 0.4% 价差） */
    const val DEAD_ZONE_RATIO = 0.10

    /** 空档下限：中点价的 0.25%（覆盖双边成本 0.16% 后仍有薄利） */
    const val DEAD_ZONE_MIN_PCT = 0.25

    /** 振幅低于该值不建议做T（与 `_t_range.MIN_AMP_T` 一致） */
    const val MIN_AMP_FOR_T = 2.5

    /** 双边成本（%），用于判断价差是否够本 */
    const val COST_PCT = 0.16

    /**
     * 一个完整档位。
     * low/high = 全区间；buyLo~buyHi = 低吸区间；sellLo~sellHi = 高抛区间（与低吸之间有 [gapPct] 空档）。
     */
    data class Levels(
        val base: Double,
        val ampPct: Double,
        val label: String,
        val low: Double,
        val high: Double,
        val mid: Double,
        val buyLo: Double,
        val buyHi: Double,
        val sellLo: Double,
        val sellHi: Double,
        val gapPct: Double
    ) {
        /** 低吸上沿 → 高抛下沿的价差（%），必须 > 2×COST_PCT 才值得挂 */
        val spreadPct: Double
            get() = if (buyHi > 1e-9) (sellLo / buyHi - 1) * 100 else 0.0

        /** 做T空间是否够（振幅够 + 价差覆盖成本） */
        val tOk: Boolean
            get() = ampPct >= MIN_AMP_FOR_T && spreadPct > COST_PCT * 2

        fun buyText(): String = "%.2f~%.2f".format(buyLo, buyHi)
        fun sellText(): String = "%.2f~%.2f".format(sellLo, sellHi)
    }

    /** 三态偏置系数（与 PC `_t_range.live_levels` / `_t_position` 一致）：(kLow, kHigh) */
    fun kOf(label: String): Pair<Double, Double> = when (label) {
        "跌透" -> 0.55 to 0.38
        "强势" -> 0.38 to 0.55
        else -> 0.46 to 0.46
    }

    private fun median(xs: List<Double>): Double {
        if (xs.isEmpty()) return 0.0
        val s = xs.sorted()
        val n = s.size
        return if (n % 2 == 0) (s[n / 2 - 1] + s[n / 2]) / 2.0 else s[n / 2]
    }

    /**
     * PC `_t_range.predict_range` 的镜像（无未来函数，bars 需按 date 升序、≥ lookback+2 根）。
     * 返回 [pLow, pHigh, ampPct, upShare]，数据不足返回 null。
     */
    fun predictRange(bars: List<DailySnapshotEntity>, lookback: Int = 20): DoubleArray? {
        if (bars.size < lookback + 2) return null
        val amps = ArrayList<Double>()
        val ups = ArrayList<Double>()
        for (i in bars.size - lookback until bars.size) {
            if (i <= 0) continue
            val prev = bars[i - 1].close
            val h = bars[i].high
            val l = bars[i].low
            val o = bars[i].open
            if (prev <= 0 || h <= 0 || l <= 0 || h <= l) continue
            amps.add((h - l) / prev * 100)
            ups.add(if (o > 0) (h - o) / (h - l) else 0.5)
        }
        if (amps.isEmpty()) return null
        val amp = median(amps)
        val up = (ups.average()).coerceIn(0.15, 0.85)
        val base = bars.last().close
        if (base <= 0) return null
        val pLow = base * (1 - amp * (1 - up) / 100)
        val pHigh = base * (1 + amp * up / 100)
        return doubleArrayOf(pLow, pHigh, amp, up)
    }

    /** 中点两侧留空档后切出 (buyLo, buyHi, sellLo, sellHi)。保证 buyHi < sellLo。 */
    fun split(low: Double, high: Double): DoubleArray {
        if (low <= 0 || high <= low) return doubleArrayOf(low, low, high, high)
        val mid = (low + high) / 2.0
        val dz = maxOf((high - low) * DEAD_ZONE_RATIO, mid * DEAD_ZONE_MIN_PCT / 100.0)
        var buyHi = mid - dz
        var sellLo = mid + dz
        // 极窄区间兜底：至少保证买上沿 = low、卖下沿 = high 不翻转
        if (buyHi <= low) buyHi = low + (mid - low) * 0.5
        if (sellLo >= high) sellLo = mid + (high - mid) * 0.5
        return doubleArrayOf(low, buyHi, sellLo, high)
    }

    /** 用「区间 + 振幅」组装档位（解套页/信号页走这里）。 */
    fun ofRange(pLow: Double, pHigh: Double, ampPct: Double, label: String = ""): Levels {
        val z = split(pLow, pHigh)
        val mid = (pLow + pHigh) / 2.0
        return Levels(
            base = mid, ampPct = ampPct, label = label,
            low = pLow, high = pHigh, mid = mid,
            buyLo = z[0], buyHi = z[1], sellLo = z[2], sellHi = z[3],
            gapPct = if (mid > 0) (z[2] / z[1] - 1) * 100 else 0.0
        )
    }

    /**
     * 盘中动态档位：PC `_t_range.live_levels` 同式 —— 以实时价为中枢，叠加三态偏置与当日缺口。
     *
     * @param base   中枢价（实时价优先，其次昨收）
     * @param ampPct 预期振幅%（来自 [predictRange] 或 PC 落盘计划）
     * @param label  大盘三态 跌透/中线/强势
     * @param gapPct 当日缺口%（实时价/昨收-1），高开→低吸上移、高抛更高
     */
    fun levels(base: Double, ampPct: Double, label: String, gapPct: Double = 0.0): Levels {
        val amp = if (ampPct > 0) ampPct else 3.0
        var (kLow, kHigh) = kOf(label)
        val g = gapPct.coerceIn(-3.0, 3.0) / 100.0
        kLow *= (1 + 0.35 * g)
        kHigh *= (1 - 0.35 * g)
        var low = base * (1 - amp * kLow / 100)
        var high = base * (1 + amp * kHigh / 100)
        if (low >= base) low = base * (1 - maxOf(0.3, amp * 0.2) / 100)
        if (high <= base) high = base * (1 + maxOf(0.3, amp * 0.2) / 100)
        if (high <= low) high = low * 1.01
        val z = split(low, high)
        return Levels(
            base = base, ampPct = amp, label = label,
            low = low, high = high, mid = (low + high) / 2.0,
            buyLo = z[0], buyHi = z[1], sellLo = z[2], sellHi = z[3],
            gapPct = if (z[1] > 1e-9) (z[2] / z[1] - 1) * 100 else 0.0
        )
    }

    /** 三点挂单档（PC `_t_range.tiers` 同式；低吸落下半部、高抛落上半部，天然不重叠）。 */
    fun tiers(pLow: Double, pHigh: Double, n: Int = 3): Pair<List<Double>, List<Double>> {
        val mid = (pLow + pHigh) / 2.0
        val spanB = (mid - pLow) / (n + 1)
        val spanS = (pHigh - mid) / (n + 1)
        val buys = (1..n).map { pLow + spanB * it }
        val sells = (1..n).map { mid + spanS * it }
        return buys to sells
    }
}
