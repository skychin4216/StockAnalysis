package com.chin.stockanalysis.strategy.trade

import com.chin.stockanalysis.stock.database.StockDatabase

/**
 * 大盘支撑位计算 + 市场偏向（2026-10-14，与 PC `smalltools/_market_support.py` 同口径）。
 *
 * 用户需求：预测日线均价也要看大盘支撑位——大盘走向很大概率决定个股/板块走势，
 * 例如「3741 国家队下场」就是强支撑位；需要每日计算支撑位。
 *
 * 支撑位来源（按强度）：国家队护盘痕迹(长下影+放量+收阳) > 筹码密集区(成交量分布峰值)
 * > 前20/60/120/250日低 > MA5/10/20/60/120/250 > 整数关口。
 *
 * 偏向 bias ∈ [-1,1]：贴近强支撑(<1.5%) → +0.4；1.5%~4% → +0.15；下方无支撑 → -0.5；
 * 再叠加 MA20 vs MA60 趋势 ±0.1。
 */
object MarketSupport {

    data class Level(val price: Double, val type: String, val strength: Double)

    data class MarketState(
        val cur: Double = 0.0,
        val nearest: Level? = null,
        val distPct: Double? = null,
        val bias: Double = 0.0,
        val trend: String = "",
        val levels: List<Level> = emptyList()
    ) {
        fun note(): String = if (nearest != null && distPct != null) {
            "大盘%.0f·支撑%.0f(%s)·距%.1f%%·偏向%+.2f".format(cur, nearest.price, nearest.type, distPct, bias)
        } else "大盘%.0f·下方无支撑·偏向%+.2f".format(cur, bias)
    }

    private fun median(xs: List<Double>): Double =
        if (xs.isEmpty()) 0.0 else xs.sorted()[xs.size / 2]

    fun compute(snaps: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>): MarketState {
        if (snaps.size < 20) return MarketState()
        val closes = snaps.map { it.close }
        val highs = snaps.map { it.high }
        val lows = snaps.map { it.low }
        val vols = snaps.map { it.volume.toDouble() }
        val n = snaps.size
        val cur = closes.last()
        val out = ArrayList<Level>()

        // ① 国家队护盘痕迹：长下影(≥实体2倍) + 放量(≥1.5倍5日均量) + 收阳/十字
        if (n >= 6) {
            val v5 = vols.takeLast(6).dropLast(1).average()
            val s = snaps.last()
            val body = Math.abs(s.close - s.open)
            val lower = Math.min(s.open, s.close) - s.low
            if (v5 > 0 && vols.last() >= 1.5 * v5 &&
                lower >= 2 * Math.max(body, 1e-9) && s.close >= s.open) {
                out.add(Level(s.low, "国家队护盘位", 1.0))
            }
        }

        // ② 筹码密集区：近250日成交量价格分布（20桶）峰值
        if (n >= 60) {
            val lo = lows.min(); val hi = highs.max()
            if (hi > lo) {
                val buckets = DoubleArray(20)
                for (i in 0 until n) {
                    val p = (highs[i] + lows[i] + closes[i]) / 3.0
                    val idx = ((p - lo) / (hi - lo) * 20).toInt().coerceIn(0, 19)
                    buckets[idx] += vols[i]
                }
                var peak = 0
                for (i in 1 until 20) if (buckets[i] > buckets[peak]) peak = i
                out.add(Level(lo + (peak + 0.5) / 20.0 * (hi - lo), "筹码密集区", 0.85))
            }
        }

        // ③ 前期低点
        for ((k, w) in listOf(20 to 0.5, 60 to 0.7, 120 to 0.75, 250 to 0.8)) {
            if (n >= k) out.add(Level(lows.takeLast(k).min(), "前${k}日低", w))
        }
        // ④ 均线
        for ((k, w) in listOf(5 to 0.3, 10 to 0.4, 20 to 0.6, 60 to 0.7, 120 to 0.75, 250 to 0.8)) {
            if (n >= k) out.add(Level(closes.takeLast(k).average(), "MA$k", w))
        }
        // ⑤ 整数关口
        val step = if (cur >= 2000) 50.0 else 5.0
        out.add(Level(Math.floor(cur / step) * step, "整数关口", 0.35))

        // 去重（同价位±0.3%合并，保留高强度）
        val sorted = out.sortedByDescending { it.strength }
        val merged = ArrayList<Level>()
        for (lv in sorted) {
            if (merged.any { Math.abs(it.price - lv.price) / Math.max(it.price, 1e-9) < 0.003 }) continue
            merged.add(lv)
        }

        val below = merged.filter { it.price <= cur }
        val nearest = below.firstOrNull()
        var bias: Double
        val dist: Double?
        if (nearest != null) {
            dist = (cur - nearest.price) / cur * 100
            bias = if (dist < 1.5) 0.4 else if (dist < 4.0) 0.15 else 0.0
        } else {
            dist = null
            bias = -0.5
        }
        var trend = ""
        if (n >= 60) {
            val m20 = closes.takeLast(20).average()
            val m60 = closes.takeLast(60).average()
            trend = if (m20 > m60) "多头" else "空头"
            bias += if (m20 > m60) 0.1 else -0.1
        }
        return MarketState(cur, nearest, dist, bias.coerceIn(-1.0, 1.0), trend, merged.take(6))
    }

    /** 把大盘偏向折算到个股预测日均价（贴近支撑→重心上移；破位→重心下移）。 */
    fun applyBias(center: Double, bias: Double, ampPct: Double): Double =
        if (center <= 0) center else center * (1.0 + bias * (ampPct / 100.0) * 0.4)

    /** 取上证指数快照并计算（IO 线程调用）。 */
    suspend fun ofIndex(ctx: android.content.Context): MarketState {
        return try {
            val db = StockDatabase.getInstance(ctx)
            val snaps = db.dailySnapshotDao().getByCode("sh000001", 260)
                .sortedBy { it.date }
            compute(snaps)
        } catch (_: Exception) {
            MarketState()
        }
    }
}
