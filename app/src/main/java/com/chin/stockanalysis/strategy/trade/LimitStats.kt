package com.chin.stockanalysis.strategy.trade

import android.content.Context
import com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource.LeaderStock
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.dragon.DragonHeadEngine
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * 涨停 / 连板统一校正（APK 单一来源）。
 *
 * 东财 clist 的 f192 是**北向持股变动比例**，不是连板数；旧代码把它当 limitDays，
 * 导致多数票返回 -1 显示「-」、少数票返回 116 显示「116 板」。
 * 这里统一用本机 daily_snapshot + FirstLimitGate 的板块阈值重算：
 * 主板 9.7 / 双创 19.5 / 北交 29.5。
 */
object LimitStats {

    suspend fun correct(ctx: Context, leaders: List<LeaderStock>): List<LeaderStock> =
        withContext(Dispatchers.IO) {
            if (leaders.isEmpty()) return@withContext leaders
            val dao = StockDatabase.getInstance(ctx.applicationContext).dailySnapshotDao()
            leaders.map { l ->
                val full = DragonHeadEngine.fullCode(l.code)
                val bars = runCatching { dao.getByCode(full, 130) }
                    .getOrDefault(emptyList())
                    .sortedBy { it.date }
                if (bars.size >= 2) {
                    val li = DragonHeadEngine.limitInfo(bars, full)
                    l.copy(isBoard = li.isBoard, limitDays = li.limitDays)
                } else {
                    l.copy(
                        isBoard = DragonHeadEngine.isBoardByChange(l.code, l.changePercent),
                        limitDays = 0,
                    )
                }
            }
        }

    suspend fun correctOne(ctx: Context, leader: LeaderStock): LeaderStock =
        correct(ctx, listOf(leader)).first()
}
