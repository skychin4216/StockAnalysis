package com.chin.stockanalysis.storage

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.util.zip.GZIPInputStream

/**
 * K 线按年分片导入（2026-12-04）。
 *
 * 通道：PC `smalltools/push/push_kline_years.py --export --push`
 *   → adb push 到 `Android/data/<pkg>/files/push/kline/kline_snap_YYYY.jsonl.gz`
 *   → 本类在应用启动后扫描该目录，按年份增量导入 Room 热表 `daily_snapshot`。
 *
 * 设计取舍：
 *  · **不走 COS**（用户口径），USB 直推，需要哪年推哪年；
 *  · 每行 `{"code","name","snaps":[{date,open,close,high,low,volume,amount,change_pct,...}]}`；
 *  · 按「文件名 + 文件长度」记为已导入，重推同一年的更新文件会再次导入（REPLACE 去重）；
 *  · 批量 500 行事务写，避免主线程卡顿；失败只记日志不抛。
 */
object KlineYearImporter {

    private const val TAG = "KlineYearImport"
    private const val PREFS = "kline_year_import"
    private const val BATCH = 500

    fun pushDir(ctx: Context): File =
        File(ctx.getExternalFilesDir(null), "push/kline")

    /** 返回 (导入年份数, 行数)；无需导入返回 (0,0)。 */
    suspend fun importIfAny(ctx: Context): Pair<Int, Int> = withContext(Dispatchers.IO) {
        val app = ctx.applicationContext
        val dir = pushDir(app)
        if (!dir.isDirectory) return@withContext 0 to 0
        val files = dir.listFiles { f -> f.isFile && f.name.startsWith("kline_snap_") && f.name.endsWith(".jsonl.gz") }
            ?: return@withContext 0 to 0
        if (files.isEmpty()) return@withContext 0 to 0

        val prefs = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val dao = StockDatabase.getInstance(app).dailySnapshotDao()
        var years = 0
        var rows = 0
        for (f in files.sortedBy { it.name }) {
            val sig = "${f.name}:${f.length()}"
            if (prefs.getString(f.name, "") == sig) {
                Log.d(TAG, "${f.name} 已导入，跳过")
                continue
            }
            val year = f.name.removePrefix("kline_snap_").removeSuffix(".jsonl.gz")
            var n = 0
            try {
                val buf = ArrayList<DailySnapshotEntity>(BATCH)
                GZIPInputStream(f.inputStream().buffered()).bufferedReader().useLines { lines ->
                    lines.forEach { ln ->
                        if (ln.isBlank()) return@forEach
                        val o = JSONObject(ln)
                        val code = o.optString("code")
                        val name = o.optString("name")
                        val arr = o.optJSONArray("snaps") ?: return@forEach
                        for (i in 0 until arr.length()) {
                            val s = arr.optJSONObject(i) ?: continue
                            buf.add(
                                DailySnapshotEntity(
                                    code = code, name = name,
                                    date = s.optString("date"),
                                    open = s.optDouble("open", 0.0),
                                    close = s.optDouble("close", 0.0),
                                    high = s.optDouble("high", 0.0),
                                    low = s.optDouble("low", 0.0),
                                    volume = s.optLong("volume", 0L),
                                    amount = s.optDouble("amount", 0.0),
                                    changePct = s.optDouble("change_pct", s.optDouble("changePct", 0.0)),
                                    turnoverRate = s.optDouble("turnover_rate", 0.0),
                                    mainNetInflow = s.optDouble("main_net_inflow", 0.0),
                                    pe = s.optDouble("pe", 0.0),
                                    pb = s.optDouble("pb", 0.0),
                                    marketCap = s.optDouble("market_cap", 0.0),
                                    roeTTM = s.optDouble("roe_ttm", 0.0),
                                    grossMarginTTM = s.optDouble("gross_margin_ttm", 0.0),
                                    debtToAsset = s.optDouble("debt_to_asset", 0.0),
                                    operatingCashFlow = s.optDouble("operating_cash_flow", 0.0)
                                )
                            )
                            if (buf.size >= BATCH) {
                                dao.insertAll(buf); n += buf.size; buf.clear()
                            }
                        }
                    }
                }
                if (buf.isNotEmpty()) { dao.insertAll(buf); n += buf.size }
                prefs.edit().putString(f.name, sig).apply()
                years++; rows += n
                Log.i(TAG, "导入 $year 年 $n 行（${f.length() / 1024 / 1024}MB）")
            } catch (e: Exception) {
                Log.w(TAG, "导入 ${f.name} 失败: ${e.message}")
            }
        }
        years to rows
    }
}
