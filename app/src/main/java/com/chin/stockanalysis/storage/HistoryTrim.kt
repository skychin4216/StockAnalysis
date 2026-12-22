package com.chin.stockanalysis.storage

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.time.LocalDate
import java.time.format.DateTimeFormatter

/**
 * 日线「冷热分层」维护（2026-12-04）。
 *
 * 背景：APK 的 K 线全塞在 `daily_snapshot` 单表里，长期跑会越滚越大。真实增长来源是
 * **股票数 × 历史长度**，与「板块」无关（板块会漂移，新票还可能没板块），所以不做按板块拆分。
 *
 * 做法（保留近 [HOT_YEARS] 年热数据，更早的搬进 `daily_snapshot_archive`）：
 * 1. `INSERT OR IGNORE ... SELECT` 冷表（同列名，天然去重）
 * 2. `DELETE FROM daily_snapshot WHERE date < cutoff`
 * 3. 两步同一事务，Room 保证原子性
 *
 * 查询侧不需要改：`getByCode(code, limit)` 取最近 N 根，命中热表即可；
 * 需要更长历史（深度回测）时再查冷表 / 重新下载。
 *
 * 调用时机：应用启动后（每日一次，SharedPreferences 记日期），避免盘中抢 IO。
 */
object HistoryTrim {

    private const val TAG = "HistoryTrim"
    private const val PREFS = "history_trim"
    private const val KEY_LAST = "last_trim_date"
    const val HOT_YEARS = 3

    /** 返回 (搬走行数, 热表剩余, 冷表总数)；失败返回 null。 */
    suspend fun trim(ctx: Context, years: Int = HOT_YEARS, force: Boolean = false): Triple<Int, Int, Int>? =
        withContext(Dispatchers.IO) {
            val app = ctx.applicationContext
            val prefs = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            val today = LocalDate.now().format(DateTimeFormatter.ISO_DATE)
            if (!force && prefs.getString(KEY_LAST, "") == today) {
                Log.d(TAG, "今日已整理，跳过")
                return@withContext null
            }
            try {
                val dao = StockDatabase.getInstance(app).dailySnapshotDao()
                val cutoff = LocalDate.now().minusYears(years.toLong())
                    .format(DateTimeFormatter.ISO_DATE)
                dao.archiveBefore(cutoff)
                val deleted = dao.deleteHotBefore(cutoff)
                val hot = dao.countHot()
                val cold = dao.countArchive()
                prefs.edit().putString(KEY_LAST, today).apply()
                // 2026-12-04：归档删除后空间不会自动归还文件，按周 VACUUM 一次
                vacuum(app, prefs, force = deleted > 0)
                Log.i(TAG, "冷热分层完成：搬走 $deleted 行（cutoff=$cutoff），热表 $hot / 冷表 $cold")
                Triple(deleted, hot, cold)
            } catch (e: Exception) {
                Log.w(TAG, "冷热分层失败: ${e.message}")
                null
            }
        }


    private const val KEY_VACUUM = "last_vacuum_date"

    /** VACUUM 回收空间（每周最多一次；deleted>0 时当日强制一次）。 */
    private fun vacuum(app: Context, prefs: android.content.SharedPreferences, force: Boolean) {
        val today = LocalDate.now()
        val last = prefs.getString(KEY_VACUUM, "")
        if (!force && !last.isNullOrBlank()) {
            runCatching {
                if (java.time.temporal.ChronoUnit.DAYS.between(LocalDate.parse(last), today) < 7) {
                    Log.d(TAG, "本周已 VACUUM，跳过")
                    return
                }
            }
        }
        runCatching {
            StockDatabase.getInstance(app).openHelper.writableDatabase
                .execSQL("VACUUM")
            prefs.edit().putString(KEY_VACUUM, today.format(DateTimeFormatter.ISO_DATE)).apply()
            Log.i(TAG, "VACUUM 完成（回收归档后空闲页）")
        }.onFailure { Log.w(TAG, "VACUUM 失败: ${it.message}") }
    }

    /** 体检：只读统计，不动数据。 */
    suspend fun stats(ctx: Context): Pair<Int, Int>? = withContext(Dispatchers.IO) {
        try {
            val dao = StockDatabase.getInstance(ctx.applicationContext).dailySnapshotDao()
            dao.countHot() to dao.countArchive()
        } catch (e: Exception) {
            Log.w(TAG, "统计失败: ${e.message}")
            null
        }
    }
}
