package com.chin.stockanalysis.strategy.techsignal

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * WBO 短线选股（Wave + BB + OBV 波谷共振，2026-11-26）。
 * PC 单一事实源 = smalltools/_wbo_short.py，本文件为 Kotlin 镜像（同判据）。
 *
 * 用户定稿：短线删除三态，只保留主战场：
 *   买 = 波谷形态 + BB/OBV 谷拐上；卖 = 波峰形态 + BB/OBV 峰拐下清仓。
 */
object WboShort {

    data class Pick(
        val code: String,
        val name: String,
        val score: Int,
        val reason: String,
        val scheme: String,
        val flag: String,
        val signalDate: String
    )

    /** 从本机日线扫描近 lookback 日的主战场买点。 */
    suspend fun scan(ctx: Context, codes: List<String>, asof: String? = null,
                     lookback: Int = 3, maxItems: Int = 5): List<Pick> = withContext(Dispatchers.IO) {
        // 2026-11-26 P0修：双端判据必须一致 → APK 优先消费 PC 下发的 WBO 候选
        // （PC _wbo_short.py 用缠论/分形/ZigZag+BB/OBV，本机 WaveDirection 是简化镜像，
        //  两者会选出不同票）。PC 推送缺失/过期时才走本机兜底。
        val pcPicks = com.chin.stockanalysis.daemon.PcCandidateBridge.readToday(ctx.applicationContext)
        if (!pcPicks.isNullOrEmpty()) {
            return@withContext pcPicks.filter { p ->
                // PC主算候选 = 短线周期（WBO）；中长线不进短线池
                p.period == "短线" || p.period.equals("short", true) ||
                    (codes.isEmpty() || p.code in codes)
            }.take(maxItems).map { p ->
                Pick(code = p.code, name = p.name, score = p.score,
                     reason = "WBO主战场(PC主算·${p.period})", scheme = "PC", flag = "PC主算",
                     signalDate = asof ?: "")
            }
        }
        val dao = StockDatabase.getInstance(ctx.applicationContext).dailySnapshotDao()
        val out = mutableListOf<Pick>()
        for (code in codes) {
            if (code.startsWith("sh000") || code.startsWith("sz399")) continue
            val bars = try {
                dao.getByCode(code, 120).sortedBy { it.date }
                    .filter { asof == null || it.date <= asof }
            } catch (_: Exception) { emptyList() }
            if (bars.size < 90) continue
            var hit: Int? = null
            var state: WaveDirection.State? = null
            for (k in 1..lookback) {
                val i = bars.size - k
                if (i < 30) break
                val st = WaveDirection.state(bars, i)
                // 主战场买：下行/平移波段 + BB/OBV 谷拐上（LOW_BUY）或上行回补（T_BUY_BACK）
                if (st.action == "LOW_BUY" || st.action == "T_BUY_BACK") {
                    hit = i
                    state = st
                    break
                }
            }
            if (hit == null || state == null) continue
            val scheme = if (state.dir == "DOWN") "C" else if (state.dir == "FLAT") "B" else "A"
            out.add(Pick(
                code = code,
                name = code,   // APK 本机无名称表时由调用方补
                score = if (scheme == "C") 80 else if (scheme == "B") 70 else 60,
                reason = "WBO主战场买($scheme) ${bars[hit].date} ${state.why}",
                scheme = scheme,
                flag = state.why,
                signalDate = bars[hit].date
            ))
        }
        out.sortByDescending { it.score }
        out.take(maxItems)
    }

    /** 卖出检查：波峰 + BB/OBV 峰拐下。 */
    suspend fun sellCheck(ctx: Context, code: String): Pair<Boolean, String> = withContext(Dispatchers.IO) {
        val bars = try {
            StockDatabase.getInstance(ctx.applicationContext).dailySnapshotDao()
                .getByCode(code, 120).sortedBy { it.date }
        } catch (_: Exception) { emptyList() }
        if (bars.size < 90) return@withContext false to ""
        val st = WaveDirection.state(bars, bars.size - 1)
        if (st.action == "T_SELL" || st.action == "HIGH_SELL_KEEP") {
            true to "WBO主战场卖：${st.why}→清仓"
        } else false to ""
    }
}
