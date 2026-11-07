package com.chin.stockanalysis.strategy.topology.nodes

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * ## 叠加宽基指数算高低点（item4，2026-11-08）
 *
 * 个股的「52 周高/低」「60 日区间」是**纯价格**算的，没剥离大盘牛熊。
 * 当大盘（上证）在个股创新高时处于 5000、现在只有 3500，纯价格口径会误判
 * 「离高点很远 = 很便宜」，而实际上把指数β剥离后，等效高点被下修，并不那么低。
 *
 * 本工具把个股高/低点按「当前指数 / 当时指数」归一化，得到**指数等效高/低点**：
 *   adjHigh = high × I_now / I_atHigh
 *   adjLow  = low  × I_now / I_atLow
 *   dist52w_adj = price / adjHigh − 1
 *   pos60_adj  = (price − adjLow) / (adjHigh − adjLow)
 *
 * 基准默认用 **上证指数 sh000001**（全市场β，daily_snapshot 必含）。
 * 注：不同板块本应参考不同基准（红利股看中证红利、大盘股看上证），但中证红利等行业指数
 * 当前未进 APK daily_snapshot，故先用上证统一归一化；后续若把行业指数推进 daily_snapshot，
 * 可在 [BENCHMARK] 处按板块切换。
 */
object IndexBeta {
    const val BENCHMARK = "sh000001"   // 上证指数（全市场β基准）

    /** 基准指数日线 date→close（升序）。失败返回空 map。 */
    suspend fun series(ctx: Context): Map<String, Double> = withContext(Dispatchers.IO) {
        try {
            StockDatabase.getInstance(ctx).dailySnapshotDao().getByCode(BENCHMARK, 2000)
                .sortedBy { it.date }
                .mapNotNull { if (it.close > 0) it.date to it.close else null }
                .toMap()
        } catch (e: Exception) {
            emptyMap()
        }
    }

    data class Bar(val date: String, val high: Double, val low: Double, val close: Double)

    data class AdjResult(
        val high52Adj: Double,
        val low52Adj: Double,
        val dist52wAdj: Double,
        val pos60Adj: Double,
        val idxNow: Double,
        val idxAtHigh52: Double,
        val idxAtLow52: Double
    )

    /** 在 idx（date→close，已升序）里取「≤ date 的最近一个收盘」，找不到返回 null。 */
    private fun idxAt(idx: Map<String, Double>, date: String): Double? {
        var best: Double? = null
        for ((d, c) in idx) {        // LinkedHashMap 保序（升序）
            if (d <= date) best = c else break
        }
        return best
    }

    fun compute(bars: List<Bar>, idx: Map<String, Double>): AdjResult? {
        if (bars.isEmpty() || idx.isEmpty()) return null
        val last = bars.last()
        val idxNow = idxAt(idx, last.date) ?: idx.values.lastOrNull() ?: return null
        // ── 52 周 ──
        val seg52 = if (bars.size >= 250) bars.takeLast(250) else bars
        if (seg52.size < 60) return null
        val hi52 = seg52.maxByOrNull { it.high } ?: return null
        val lo52 = seg52.minByOrNull { it.low } ?: return null
        val iH = idxAt(idx, hi52.date) ?: return null
        val iL = idxAt(idx, lo52.date) ?: return null
        val high52Adj = hi52.high * idxNow / iH
        val low52Adj = lo52.low * idxNow / iL
        val dist52wAdj = if (high52Adj > 0) last.close / high52Adj - 1.0 else return null
        // ── 60 日区间 ──
        val seg60 = bars.takeLast(60)
        val hi60 = seg60.maxByOrNull { it.high } ?: return null
        val lo60 = seg60.minByOrNull { it.low } ?: return null
        val iH60 = idxAt(idx, hi60.date) ?: return null
        val iL60 = idxAt(idx, lo60.date) ?: return null
        val high60Adj = hi60.high * idxNow / iH60
        val low60Adj = lo60.low * idxNow / iL60
        if (high60Adj <= low60Adj) return null
        val pos60Adj = (last.close - low60Adj) / (high60Adj - low60Adj)
        return AdjResult(high52Adj, low52Adj, dist52wAdj, pos60Adj, idxNow, iH, iL)
    }
}
