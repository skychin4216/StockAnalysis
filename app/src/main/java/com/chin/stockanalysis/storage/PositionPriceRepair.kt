package com.chin.stockanalysis.storage

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * 模拟持仓「零成本」回填（2026-12-05）。
 *
 * 现象：推送建仓时本机还没有该票日线（例如刚装 App / K 线还没导入），
 * `SimulatedPickEngine` 的 lastClose 兜底拿到 0 → `avgBuyPrice=0`，
 * 账户页显示「没有数据 / 盈亏为空」。
 *
 * 本类在启动（K 线导入之后）执行一次：对 `avgBuyPrice<=0` 的活动持仓，
 * 用最近收盘价回填成本与现价。
 */
object PositionPriceRepair {

    private const val TAG = "PosPriceRepair"

    suspend fun repair(ctx: Context): Int = withContext(Dispatchers.IO) {
        try {
            val db = StockDatabase.getInstance(ctx.applicationContext)
            val dao = db.realPositionDao()
            val snapDao = db.dailySnapshotDao()
            var n = 0
            for (p in dao.activePositions()) {
                if (p.avgBuyPrice > 0.0) continue
                val code = if (p.stockCode.length > 6) p.stockCode else
                    (if (p.stockCode.startsWith("6")) "sh" + p.stockCode else "sz" + p.stockCode)
                val last = snapDao.getByCode(code, 1).firstOrNull() ?: continue
                if (last.close <= 0.0) continue
                dao.fixZeroCost(p.id, last.close)
                n++
            }
            if (n > 0) Log.i(TAG, "回填零成本持仓 $n 笔")
            n
        } catch (e: Exception) {
            Log.w(TAG, "回填失败: ${e.message}")
            0
        }
    }
}
