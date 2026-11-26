package com.chin.stockanalysis.strategy.techsignal

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * WBO 短线选股（Wave + BB + OBV 波谷共振，2026-11-26）。
 * APK 本机算法 = PC _wave_main_battle.py 的 Kotlin 镜像（WboCore.kt），
 * 不再消费 PC 推送候选（用户定稿：APK 端实现一样算法，双端口径一致）。
 *
 * WaveDirection 仅供详情页显示，不参与选股。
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

    /** 从本机日线扫描近 lookback 日的主战场买点（同PC算法）。 */
    suspend fun scan(ctx: Context, codes: List<String>, asof: String? = null,
                     lookback: Int = 3, maxItems: Int = 5): List<Pick> = withContext(Dispatchers.IO) {
        val dao = StockDatabase.getInstance(ctx.applicationContext).dailySnapshotDao()
        val out = mutableListOf<Pick>()
        for (code in codes) {
            if (code.startsWith("sh000") || code.startsWith("sz399")) continue
            val bars = try {
                dao.getByCode(code, 120).sortedBy { it.date }
                    .filter { asof == null || it.date <= asof }
            } catch (_: Exception) { emptyList() }
            if (bars.size < 90) continue
            // 主板过滤（与PC main_board_only默认开一致）
            val bare = code.replace("sh", "").replace("sz", "")
            if (!(bare.startsWith("600") || bare.startsWith("601") || bare.startsWith("603") ||
                  bare.startsWith("605") || bare.startsWith("000") || bare.startsWith("001") ||
                  bare.startsWith("002") || bare.startsWith("003"))) continue
            var hit: Int? = null
            var flag = ""
            for (k in 1..lookback) {
                val i = bars.size - k
                if (i < 30) break
                val mk = WboCore.mark(bars, i)
                if (mk.isNotBlank() && !mk.contains("卖")) {
                    hit = i; flag = mk; break
                }
            }
            if (hit == null) continue
            val scheme = when { flag.contains("C") -> "C"; flag.contains("B") -> "B"; else -> "A" }
            out.add(Pick(
                code = code, name = code,
                score = if (scheme == "C") 80 else if (scheme == "B") 70 else 60,
                reason = "WBO主战场买($scheme) ${bars[hit].date} $flag",
                scheme = scheme, flag = flag, signalDate = bars[hit].date
            ))
        }
        out.sortByDescending { it.score }
        out.take(maxItems)
    }

    /** 卖出检查：波峰 + BB/OBV 峰拐下（同PC清仓口径）。 */
    suspend fun sellCheck(ctx: Context, code: String): Pair<Boolean, String> = withContext(Dispatchers.IO) {
        val bars = try {
            StockDatabase.getInstance(ctx.applicationContext).dailySnapshotDao()
                .getByCode(code, 120).sortedBy { it.date }
        } catch (_: Exception) { emptyList() }
        if (bars.size < 30) return@withContext false to "数据不足"
        if (WboCore.isSell(bars)) true to "主战场卖：波峰+BB/OBV峰拐下→清仓"
        else false to "无卖点"
    }
}
