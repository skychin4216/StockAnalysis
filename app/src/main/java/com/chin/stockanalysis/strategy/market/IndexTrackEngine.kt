package com.chin.stockanalysis.strategy.market

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.data.HistoricalDataFetcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.time.LocalDate

/**
 * 大盘五指数起点归一化跟踪 + 偏离度 + 选股/做T/解套指导（APK 本地版，2026-10-12）。
 *
 * 与 PC 端 smalltools/_index_track.py 同算法；数据来自本地 dailySnapshotDao（上证/深证/科创50/创业板
 * 通常已入库），不足时自动联网补充（HistoricalDataFetcher，沪深300/中证A500 亦可现抓）。
 * → 做T/解套 tab 的「大盘偏离」卡可完全本地自算，无需云端同步。
 */
object IndexTrackEngine {
    private const val TAG = "IndexTrack"
    private const val THRESH_HOT = 10.0
    private const val THRESH_COLD = -8.0
    private const val MAX_BARS = 600

    data class IndexInfo(
        val code: String, val name: String,
        val bars: Int, val lastClose: Double, val normPct: Double
    )
    data class Guidance(val selection: String, val ttrade: String, val unwind: String)
    data class Result(
        val asof: String,
        val window: Int,
        val indices: List<IndexInfo>,
        val deviationVsSh: Map<String, Double>,
        val techDevPct: Double?,
        val broadDevPct: Double?,
        val regimeTech: String,
        val regimeBroad: String,
        val sh20Pct: Double,
        val shAmpPct: Double,
        val guidance: Guidance,
        // 折线图：对齐后的日期 + 各指数归一化值(0~100)，按 code
        val chartDates: List<String>,
        val chartSeries: Map<String, List<Float>>
    ) {
        val ok: Boolean get() = indices.isNotEmpty() && chartDates.size >= 10
    }

    private val TARGET = listOf(
        "sh000001" to "上证指数",
        "sh000510" to "中证A500",
        "sh000688" to "科创50",
        "sz399006" to "创业板指",
        "sh000300" to "沪深300"
    )

    suspend fun compute(ctx: Context, win: Int = 120): Result = withContext(Dispatchers.IO) {
        val db = StockDatabase.getInstance(ctx)
        val dao = db.dailySnapshotDao()
        val fetcher = HistoricalDataFetcher(ctx)
        val raw = LinkedHashMap<String, Pair<String, List<DailySnapshotEntity>>>()
        for ((code, name) in TARGET) {
            try {
                var snaps = dao.getByCode(code, MAX_BARS).sortedBy { it.date }
                if (snaps.size < 30) {
                    val end = LocalDate.now()
                    val start = end.minusDays(540)
                    val (fetched, _) = fetcher.fetchOneStock(code, start, end)
                    if (fetched.size > snaps.size) {
                        dao.insertAll(fetched)
                        snaps = dao.getByCode(code, MAX_BARS).sortedBy { it.date }
                    }
                }
                if (snaps.size >= 20) raw[code] = name to snaps.takeLast(win)
            } catch (e: Exception) {
                Log.w(TAG, "指数获取失败 $code: ${e.message}")
            }
        }
        if (raw.isEmpty()) {
            return@withContext Result("", 0, emptyList(), emptyMap(), null, null,
                "N/A", "N/A", 0.0, 0.0, Guidance("", "", ""), emptyList(), emptyMap())
        }
        // 对齐到共同交易日
        var common = raw.values.first().second.map { it.date }.toSet()
        for ((_, s) in raw.values) common = common.intersect(s.map { it.date }.toSet())
        val dates = common.sorted()
        if (dates.size < 10) {
            return@withContext Result(dates.lastOrNull() ?: "", dates.size, emptyList(), emptyMap(), null, null,
                "N/A", "N/A", 0.0, 0.0, Guidance("", "", ""), dates, emptyMap())
        }
        val norm = LinkedHashMap<String, List<Double>>()
        val lastClose = LinkedHashMap<String, Double>()
        for ((code, pair) in raw) {
            val (_, snaps) = pair
            val m = snaps.associate { it.date to it.close }
            val c0 = m[dates.first()] ?: 0.0
            if (c0 <= 0) continue
            norm[code] = dates.map { (m[it] ?: c0) / c0 - 1.0 }
            lastClose[code] = snaps.last().close
        }
        val sh = norm["sh000001"]
        fun dev(c: String): Double? = if (c in norm && sh != null) norm[c]!!.last() - sh.last() else null
        val techCodes = listOf("sh000688", "sz399006").filter { it in norm }
        val broadCodes = listOf("sh000300", "sh000510").filter { it in norm }
        val techDev = if (techCodes.isNotEmpty()) techCodes.mapNotNull { dev(it) }.average() else null
        val broadDev = if (broadCodes.isNotEmpty()) broadCodes.mapNotNull { dev(it) }.average() else null
        fun regime(x: Double?): String = when {
            x == null -> "N/A"
            x > THRESH_HOT -> "REDUCE(科技超买)"
            x < THRESH_COLD -> "ADD(科技超卖)"
            else -> "NEUTRAL"
        }
        val sh20 = if (sh != null && sh.size >= 20) (sh.last() - sh[sh.size - 20]) else 0.0
        val tail20 = sh?.takeLast(20)
        val shAmp = if (tail20 != null && tail20.isNotEmpty()) (tail20.maxOrNull() ?: 0.0) - (tail20.minOrNull() ?: 0.0) else 0.0
        val indices = raw.map { (code, pair) ->
            IndexInfo(code, pair.first, pair.second.size, lastClose[code] ?: 0.0,
                (norm[code]?.last() ?: 0.0) * 100.0)
        }
        val devMap = norm.keys.associateWith { (dev(it) ?: 0.0) * 100.0 }
        val guidance = buildGuidance(techDev, broadDev, sh20)
        val chartSeries = norm.mapValues { (_, v) -> v.map { (it * 100.0).toFloat() } }
        Result(dates.last(), dates.size, indices, devMap,
            techDev?.times(100), broadDev?.times(100), regime(techDev), regime(broadDev),
            sh20 * 100.0, shAmp * 100.0, guidance, dates, chartSeries)
    }

    private fun buildGuidance(techDev: Double?, broadDev: Double?, sh20: Double): Guidance {
        val sel = StringBuilder()
        val tt = StringBuilder()
        val uw = StringBuilder()
        if (techDev == null) {
            sel.append("大盘风格数据不足（沪深300/中证A500 本地缺失），暂按中性；优先主板权重/红利。")
            tt.append("做T 以顺向(跟随)为主，反T(抄底) 仓位减半。")
            uw.append("解套优先顺向降成本，逆势博反弹暂缓。")
        } else {
            when {
                techDev > THRESH_HOT -> {
                    sel.append("科技/小盘相对上证超买 +%.1f%% → 选股回避高位科技，转向主板权重/红利/能源化工。".format(techDev))
                    tt.append("做T：科技股反T(抄底)风险极高（托底后低位买入者易砸盘），改顺向跟随；主板权重可正常做T。")
                    uw.append("解套：套牢科技票反弹即减仓，不逆势加仓博反转。")
                }
                techDev < THRESH_COLD -> {
                    sel.append("科技/小盘相对上证超卖 %.1f%% → 选股可左侧埋伏超跌科技/双创，但控仓位。".format(techDev))
                    tt.append("做T：科技超卖区可小仓反T博反弹，但仍顺向为主、快进快出。")
                    uw.append("解套：超卖区暂缓割肉，顺向网格降成本。")
                }
                else -> {
                    sel.append("科技/上证偏离中性(%.1f%%) → 选股均衡，科技与权重各半。".format(techDev))
                    tt.append("做T：中性区双向均可，但单笔顺向优先、反T 轻仓。")
                    uw.append("解套：顺向降成本为主，反弹减仓节奏不变。")
                }
            }
        }
        if (sh20 < -3) {
            tt.append("上证近20日走弱 %.1f%% → 整体降做T频率，等企稳。".format(sh20))
            uw.append("上证走弱期解套以保流动性为先。")
        }
        return Guidance(sel.toString(), tt.toString(), uw.toString())
    }
}
