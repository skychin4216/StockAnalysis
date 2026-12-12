package com.chin.stockanalysis.strategy.pick

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * 本机选股成绩单（2026-12-05）。
 *
 * 用户口径：「APK 也想看自己选股的准确率/成功率」。
 * 结论：**这不需要额外算力** —— APK 本来就有 `ai_selected_stock`（选了什么）
 * 和 `daily_snapshot`（之后的收盘价），一次 SQL join 就能算 D+1/3/5/10。
 *
 * 口径（与 PC `pick/week_pick_bt.py` 对齐）：
 *  · 基准价 = 建仓价 buy_price（>0 时），否则选中日收盘
 *  · D+N = 选中日之后第 N 个交易日收盘
 *  · 胜率 = 收益 > 0 的占比；合格 = 收益 ≥ +1%（宽松版，避免单票权重过高）
 */
object LocalPickStats {

    data class Horizon(val n: Int, val win: Double, val avg: Double, val ok: Double)

    data class Summary(
        val total: Int,
        val rows: Map<Int, Horizon>,
        val bySource: Map<String, Int>,
    ) {
        fun line(): String {
            if (total == 0) return "本机选股统计：暂无已结算样本"
            val h = rows[5] ?: rows[3] ?: rows[1]
            return if (h == null || h.n == 0) {
                "本机选股 $total 笔（暂无足够后续日线，等 D+5 结算）"
            } else {
                "本机选股 $total 笔 · D+5 胜率 %.0f%% / 均 %+.2f%% / 合格 %.0f%%（n=%d）"
                    .format(h.win, h.avg, h.ok, h.n)
            }
        }
    }

    suspend fun compute(ctx: Context): Summary = withContext(Dispatchers.IO) {
        val db = StockDatabase.getInstance(ctx.applicationContext)
        val rows = runCatching { db.aiSelectedStockDao().getAll() }.getOrDefault(emptyList())
        val snapDao = db.dailySnapshotDao()

        val acc = mutableMapOf<Int, MutableList<Double>>()
        val src = mutableMapOf<String, Int>()
        for (r in rows) {
            val s = r.source.ifBlank { "unknown" }
            src[s] = (src[s] ?: 0) + 1
            val code = if (r.stockCode.length > 6) r.stockCode else
                (if (r.stockCode.startsWith("6")) "sh${r.stockCode}" else "sz${r.stockCode}")
            val tail = runCatching { snapDao.getClosesAfter(code, r.selectedDate, 14) }
                .getOrDefault(emptyList())
            if (tail.size < 2) continue
            val base = if (r.buyPrice > 0) r.buyPrice else tail.first().close
            if (base <= 0) continue
            // tail[0] 是选中日或之后的第一个交易日；D+N 取 tail[N]
            for (n in listOf(1, 3, 5, 10)) {
                if (tail.size <= n) continue
                val px = tail[n].close
                if (px <= 0) continue
                acc.getOrPut(n) { mutableListOf() }.add(px / base - 1.0)
            }
        }

        val rowsOut = acc.mapValues { (_, v) ->
            val win = if (v.isEmpty()) 0.0 else v.count { it > 0 } * 100.0 / v.size
            val ok = if (v.isEmpty()) 0.0 else v.count { it >= 0.01 } * 100.0 / v.size
            Horizon(v.size, win, v.average() * 100.0, ok)
        }
        Summary(rows.size, rowsOut, src)
    }
}
