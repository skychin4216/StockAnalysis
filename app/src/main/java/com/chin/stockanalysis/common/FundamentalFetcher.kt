package com.chin.stockanalysis.common

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.config.DataConfig
import com.chin.stockanalysis.stock.data.HttpClientProvider
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.Request
import org.json.JSONObject

/**
 * APK 本地基本面抓取（2026-10-09 用户需求：推送表缺口列不再标"需基本面源"）。
 *
 * 填补 5 列：
 *  - 主力成本：复刻 PC `_chip_dist.compute` —— 本地 daily_snapshot 近120日典型价((H+L+C)/3)
 *    按换手衰减加权→平均成本，前30%大成交日金额加权→主力成本（纯本地，无网络）。
 *  - 营收同比% / 净利同比% / 加权ROE%：东方财富 datacenter RPT_LICO_FN_CPD（与 PC `_board_peg_report` 同源）。
 *  - PEG = PE(动态) / 营收同比%（PE≤0 或增速≤0 → null；>50 视为无效）。
 *
 * 注意：APK 实时行情只有动态PE（f9），故 PEG 用动态PE近似（PC 端用静态PE，数值略有差异，仅展示口径）。
 */
data class Fundamental(
    val code: String,
    val mainCost: Double? = null,     // 主力成本
    val revenueYoy: Double? = null,   // 营收同比%
    val profitYoy: Double? = null,    // 净利同比%
    val roe: Double? = null,          // 加权ROE%
    val peg: Double? = null           // PEG≈动态PE/营收增速
)

object FundamentalFetcher {

    private const val EM_DATA = "https://datacenter-web.eastmoney.com/api/data/v1/get"
    private const val TAG = "FundamentalFetcher"

    /**
     * 批量抓取。codes 为 sh/sz 前缀或 6 位裸码均可；peMap 为 {code: 动态PE}（来自 StockDataService.enrich）。
     * 返回以原始 code 为键。
     */
    suspend fun fetch(
        context: Context,
        codes: List<String>,
        peMap: Map<String, Double>
    ): Map<String, Fundamental> = withContext(Dispatchers.IO) {
        val out = mutableMapOf<String, Fundamental>()
        if (codes.isEmpty()) return@withContext out
        val bare = codes.map { it.takeLast(6) }
        val perf = fetchEmPerf(bare) // {code6: Triple(营收同比, 净利同比, ROE)}
        val db = StockDatabase.getInstance(context)
        codes.forEachIndexed { i, raw ->
            val c6 = bare[i]
            val (ystz, sjltz, roe) = perf[c6] ?: Triple(null, null, null)
            val pe = peMap[raw] ?: peMap[c6] ?: 0.0
            val peg = if (pe > 0 && ystz != null && ystz > 0) {
                val g = pe / ystz
                if (g <= 50) g else null
            } else null
            val cost = computeMainCost(db, raw)
            out[raw] = Fundamental(raw, cost, ystz, sjltz, roe, peg)
        }
        out
    }

    /** 东财全市场业绩报表（RPT_LICO_FN_CPD），按 code 批量 IN 过滤，每 code 取最新报告期。 */
    private fun fetchEmPerf(codes6: List<String>): Map<String, Triple<Double?, Double?, Double?>> {
        val result = mutableMapOf<String, Triple<Double?, Double?, Double?>>()
        if (codes6.isEmpty()) return result
        val inList = codes6.joinToString(",") { "'$it'" }
        val url = "$EM_DATA?reportName=RPT_LICO_FN_CPD" +
            "&columns=SECURITY_CODE,REPORTDATE,YSTZ,SJLTZ,WEIGHTAVG_ROE" +
            "&filter=(SECURITY_CODE%20IN%20($inList))" +
            "&pageSize=${codes6.size * 4}&pageNumber=1" +
            "&sortColumns=REPORTDATE&sortTypes=-1"
        return try {
            val req = Request.Builder().url(url)
                .header("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64)")
                .header("Referer", DataConfig.eastmoneyQuote)
                .build()
            val resp = HttpClientProvider.realtimeClient.newCall(req).execute()
            val txt = resp.body?.string().orEmpty()
            val json = JSONObject(txt)
            val data = json.optJSONObject("result")?.optJSONArray("data") ?: return result
            val byCode = mutableMapOf<String,JSONObject>()
            for (j in 0 until data.length()) {
                val row = data.optJSONObject(j) ?: continue
                val code = row.optString("SECURITY_CODE")
                if (code.isBlank()) continue
                val existing = byCode[code]
                if (existing == null || (row.optString("REPORTDATE") > existing.optString("REPORTDATE"))) {
                    byCode[code] = row
                }
            }
            byCode.forEach { (code, row) ->
                val ystz = row.optDoubleSafe("YSTZ")
                val sjltz = row.optDoubleSafe("SJLTZ")
                val roe = row.optDoubleSafe("WEIGHTAVG_ROE")
                result[code] = Triple(
                    if (ystz == 0.0) null else ystz,
                    if (sjltz == 0.0) null else sjltz,
                    if (roe == 0.0) null else roe
                )
            }
            result
        } catch (e: Exception) {
            Log.w(TAG, "东财业绩拉取失败: ${e.message}")
            result
        }
    }

    /** 本地日K复刻 PC _chip_dist.compute：近120日典型价按换手衰减加权→主力成本。 */
    private suspend fun computeMainCost(db: StockDatabase, code: String): Double? {
        return try {
            val snaps = db.dailySnapshotDao().getByCode(code, 120)
            if (snaps.size < 20) null else chipMainCost(snaps)
        } catch (e: Exception) {
            Log.w(TAG, "主力成本计算失败 $code: ${e.message}")
            null
        }
    }

    private fun chipMainCost(snaps: List<DailySnapshotEntity>): Double {
        val n = snaps.size
        // 换手率衰减权重：half_life=60 交易日前权重=0.5
        val weights = DoubleArray(n) { k -> Math.pow(0.5, (n - 1 - k) / 60.0) }
        val wsum = weights.sum().coerceAtLeast(1e-9)
        val norm = weights.map { it / wsum }
        val typical = snaps.map { (it.high + it.low + it.close) / 3.0 }
        // 平均成本（加权平均典型价）
        var avg = 0.0
        for (k in 0 until n) avg += typical[k] * norm[k]
        // 主力成本：前30%大成交日按金额加权
        val vols = snaps.map { it.volume.toDouble().coerceAtLeast(0.0) }
        val idx = vols.indices.sortedByDescending { vols[it] }
        val k = maxOf(1, (n * 0.3).toInt())
        val big = idx.take(k)
        val vsum = big.sumOf { vols[it] }
        return if (vsum > 0) big.sumOf { typical[it] * vols[it] } / vsum else avg
    }

    private fun JSONObject.optDoubleSafe(key: String): Double {
        val v = opt(key) ?: return 0.0
        return when (v) {
            is Number -> v.toDouble()
            is String -> v.toDoubleOrNull() ?: 0.0
            else -> 0.0
        }
    }
}
