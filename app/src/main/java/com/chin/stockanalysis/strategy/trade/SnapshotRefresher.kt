package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.data.HistoricalDataFetcher
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.time.LocalDate
import java.time.format.DateTimeFormatter

/**
 * 2026-10-23 修复「主力成本/主力价格 钉死在陈旧值(如170/179)不更新」：
 * daily_snapshot 此前只由守护按「最新快照日+1」补新K线（AppBackgroundRunner），
 * 而守护只刷新 real_positions 里的票 —— 自选 · AI精选 · 解套目标 均不在刷新集，
 * 其 120 根快照冻结 → CostMetrics.mainCost 算死，UI 上看着像卡在 170/179。
 * 这里在渲染前（做T页 / 解套页）对展示票做一次「陈旧才补拉」
 * (start=最新快照日+1 → 最近交易日)，保证主力成本基于最新日K。节流 60s 避免逐帧网络请求。
 */
object SnapshotRefresher {
    private var lastMs = 0L
    private val DATE_FMT = DateTimeFormatter.ofPattern("yyyy-MM-dd")

    suspend fun refresh(ctx: Context, codes: List<String>) = withContext(Dispatchers.IO) {
        val now = System.currentTimeMillis()
        if (now - lastMs < 60_000) return@withContext
        lastMs = now
        val appCtx = ctx.applicationContext
        val db = StockDatabase.getInstance(appCtx)
        val fetcher = HistoricalDataFetcher(appCtx)
        val target = try {
            com.chin.stockanalysis.ui.TradingDayPickerView.recentTradingDay()
        } catch (_: Exception) { LocalDate.now() }
        var refreshed = 0
        for (code in codes.distinct()) {
            if (code.isBlank()) continue
            try {
                val lastBar = db.dailySnapshotDao().getByCode(code, 1).firstOrNull()
                val lastDate = lastBar?.date?.let { runCatching { LocalDate.parse(it, DATE_FMT) }.getOrNull() }
                val start = (lastDate ?: LocalDate.now().minusDays(120)).plusDays(1)
                if (!start.isAfter(target)) {
                    val (records, _) = fetcher.fetchOneStock(code, start, target)
                    if (records.isNotEmpty()) {
                        db.dailySnapshotDao().insertAll(records)
                        refreshed++
                    }
                }
            } catch (e: Exception) {
                Log.w("SnapshotRefresher", "refresh $code failed: ${e.message}")
            }
        }
        Log.i("SnapshotRefresher", "refreshed $refreshed/${codes.size} codes (target=$target)")
    }
}
