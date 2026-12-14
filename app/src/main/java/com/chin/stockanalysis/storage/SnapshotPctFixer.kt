package com.chin.stockanalysis.storage

import android.content.Context
import androidx.sqlite.db.SupportSQLiteDatabase
import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase

/**
 * `daily_snapshot.change_pct` 一次性校正（2026-12-14）。
 *
 * ## 问题
 * 真机库实测 14.6% 行（107,758 / 739,949）的 `change_pct` 与「close / 前收 − 1」不符，
 * 例如 000521 在 2026-12-10 真实 −4.79% 却记 28.76%（写成了多日累计）。
 * 涨停/强势/回测都用 close 现算不受影响；但**展示与筛选**直接读该列（全仓 213 处），会显示错的涨跌幅。
 *
 * ## 做法
 * 不追单点写入源（历史导入链有多条），直接把**派生值按唯一真相 close 重算**：
 *   逐只票按日期升序，`change_pct = (close[i] / close[i-1] - 1) * 100`，
 *   跳过 close<=0 或 |涨跌|>21% 的脏点（脏点保持原值，不放大错误）。
 *
 * 幂等：完成后写 prefs 标记；`force=true` 可重跑（例如重导历史后）。
 */
object SnapshotPctFixer {

    private const val TAG = "SnapshotPctFixer"
    private const val PREF = "snapshot_pct_fix_v1"
    private const val CHUNK = 5000

    /** 返回实际修正的行数（0 = 已修过或无需修）。 */
    fun fix(ctx: Context, force: Boolean = false): Int {
        val sp = ctx.getSharedPreferences("quant_strategy", Context.MODE_PRIVATE)
        if (!force && sp.getBoolean(PREF, false)) return 0
        val db: SupportSQLiteDatabase = runCatching {
            StockDatabase.getInstance(ctx.applicationContext).openHelper.writableDatabase
        }.getOrNull() ?: return 0
        var fixed = 0
        try {
            val rows = ArrayList<LongArray>(1024)   // [id, closeBits]
            val lastClose = HashMap<String, Double>()
            val updates = ArrayList<Pair<Long, Double>>(4096)
            db.query("select id, code, close, change_pct from daily_snapshot order by code, date").use { c ->
                while (c.moveToNext()) {
                    val id = c.getLong(0)
                    val code = c.getString(1) ?: ""
                    val close = c.getDouble(2)
                    val old = if (c.isNull(3)) 0.0 else c.getDouble(3)
                    val prev = lastClose[code]
                    if (prev != null && prev > 0 && close > 0) {
                        val pct = (close / prev - 1.0) * 100.0
                        // 脏点（|涨跌|>21%，多为复权/串码坏行）不改，保持原值
                        if (pct in -21.0..21.0 && Math.abs(pct - old) > 0.05) {
                            updates.add(id to Math.round(pct * 10000.0) / 10000.0)
                        }
                    }
                    if (close > 0) lastClose[code] = close
                    if (updates.size >= CHUNK) fixed += flush(db, updates)
                }
            }
            if (updates.isNotEmpty()) fixed += flush(db, updates)
            sp.edit().putBoolean(PREF, true).apply()
            Log.i(TAG, "change_pct 校正完成：$fixed 行")
        } catch (e: Exception) {
            Log.w(TAG, "change_pct 校正失败: ${e.message}")
        }
        return fixed
    }

    private fun flush(db: SupportSQLiteDatabase, updates: MutableList<Pair<Long, Double>>): Int {
        if (updates.isEmpty()) return 0
        var n = 0
        db.beginTransaction()
        try {
            val st = db.compileStatement("update daily_snapshot set change_pct=? where id=?")
            for ((id, pct) in updates) {
                st.bindDouble(1, pct)
                st.bindLong(2, id)
                n += runCatching { st.executeUpdateDelete() }.getOrDefault(0)
            }
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
            updates.clear()
        }
        return n
    }
}
