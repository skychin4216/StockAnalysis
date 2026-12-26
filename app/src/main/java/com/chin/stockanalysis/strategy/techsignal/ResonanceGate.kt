package com.chin.stockanalysis.strategy.techsignal

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.trade.ui.TechChartKit

/**
 * 统一共振准入闸（2026-12-06）：高息 / ETF / 因子 / 雷达TOP10 / 抄底 的「埋伏」tab 共用。
 *
 * 口径与 PC `screen/ambush_pool.reso_score` 一致：
 *   TechChartKit.barsOf + TechSignalEngine.evaluate + resonanceOf
 *   当日买共振 >=3 且当天无卖点才放行（同日卖点→买点失效）；
 *   近 3 日涨停的龙头豁免（v3.0 口径）。
 *
 * 用法（各页埋伏模式的数据过滤处）：
 *   rows = rows.filter { ResonanceGate.pass(ctx, it.code) }
 */
object ResonanceGate {

    fun pass(context: Context, codeRaw: String): Boolean {
        val code = if (codeRaw.length > 6) codeRaw else
            (if (codeRaw.startsWith("6")) "sh$codeRaw" else "sz$codeRaw")
        return try {
            val bars = kotlinx.coroutines.runBlocking {
                StockDatabase.getInstance(context.applicationContext).dailySnapshotDao().getByCode(code, 90)
            }.sortedBy { it.date }
            if (bars.size < 30) return false
            val recent = bars.takeLast(3)
            val limitPct = if (code.takeLast(6).startsWith("6")) 9.5 else 19.0
            if (recent.any { it.changePct >= limitPct }) return true   // 龙头豁免
            val tb = TechChartKit.barsOf(bars)
            val outcome = TechSignalEngine.evaluate(tb, TechSignalEngine.Sig.values().toSet()) ?: return false
            val (bm, sm) = TechChartKit.rawResonanceCounts(outcome, tb.size)
            val i = tb.size - 1
            val b = bm[i] ?: 0
            val s = sm[i] ?: 0
            // 2026-12-26 信号日细化：当日买共振>=3 且 当天无卖点（同日卖点→买点失效）
            s == 0 && b >= 3
        } catch (_: Exception) {
            false
        }
    }
}
