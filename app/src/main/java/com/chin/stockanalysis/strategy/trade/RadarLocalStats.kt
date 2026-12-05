package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.time.LocalDate

/**
 * 雷达信号效益 —— APK 本地计算（2026-12-05）。
 *
 * 用户口径：不要 PC 下发，APK 自己统计（选出来之后看 D+1~D+5）。
 * 做法：① `AmbushRank` 每次出榜把 (date, codes) 追加到 `filesDir/radar_hist.jsonl`（留 120 条）；
 *      ② 本类用本地 `daily_snapshot` 取信号日之后的 1~5 日最高价/收盘 → 胜率、均值、达标率、盈亏比。
 *
 * 口径（与用户口径一致）：短线看**期间最高价**是否摸到 良好(+2%)/优秀(+5%)，
 * 收盘口径作为「死拿」对照。
 */
object RadarLocalStats {

    private const val TAG = "RadarLocalStats"
    private const val HIST = "radar_hist.jsonl"
    private const val MAX_LINES = 120

    fun histFile(ctx: Context): File = File(ctx.applicationContext.filesDir, HIST)

    /** 出榜后记一条（同日覆盖）。 */
    fun record(ctx: Context, codes: List<String>) {
        try {
            val f = histFile(ctx)
            val today = LocalDate.now().toString()
            val keep = ArrayList<String>()
            if (f.exists()) {
                f.forEachLine { ln ->
                    if (ln.isBlank()) return@forEachLine
                    val d = runCatching { JSONObject(ln).optString("date") }.getOrDefault("")
                    if (d != today) keep.add(ln)
                }
            }
            keep.add(JSONObject().put("date", today).put("codes", org.json.JSONArray(codes)).toString())
            val tail = if (keep.size > MAX_LINES) keep.subList(keep.size - MAX_LINES, keep.size) else keep
            f.writeText(tail.joinToString("\n"))
        } catch (e: Exception) {
            Log.w(TAG, "写入雷达历史失败: ${e.message}")
        }
    }

    /** 返回 Map<horizon(1..5), JSON>：n / high_win / high_avg / good / best / close_win / close_avg / pl */
    suspend fun compute(ctx: Context): Map<Int, Map<String, Double>> = withContext(Dispatchers.IO) {
        val app = ctx.applicationContext
        val out = HashMap<Int, Map<String, Double>>()
        val f = histFile(app)
        if (!f.exists()) return@withContext out
        val dao = runCatching { StockDatabase.getInstance(app).dailySnapshotDao() }.getOrNull()
            ?: return@withContext out
        val recs = ArrayList<Pair<String, List<String>>>()
        f.forEachLine { ln ->
            if (ln.isBlank()) return@forEachLine
            runCatching {
                val o = JSONObject(ln)
                val arr = o.optJSONArray("codes") ?: return@runCatching
                val cs = ArrayList<String>()
                for (i in 0 until arr.length()) cs.add(arr.getString(i))
                recs.add(o.optString("date") to cs)
            }
        }
        for (h in 1..5) {
            val highs = ArrayList<Double>()
            val closes = ArrayList<Double>()
            for ((d0, codes) in recs) {
                for (codeRaw in codes) {
                    val code = if (codeRaw.length > 6) codeRaw else
                        (if (codeRaw.startsWith("6")) "sh$codeRaw" else "sz$codeRaw")
                    val bars = runCatching { dao.getClosesAfter(code, d0, h + 2) }.getOrDefault(emptyList())
                    if (bars.size < h + 1) continue
                    val base = bars.first().close
                    if (base <= 0.0) continue
                    // 用每一根的最高价近似（ClosePoint 只有 close，故以 close 序列代替）
                    // 2026-12-05：改用真实最高价（ClosePoint 已带 high），不再用收盘近似
                    val win = bars.drop(1).take(h).map { if (it.high > 0.0) it.high else it.close }
                        .filter { it > 0.0 }
                    if (win.size < h) continue
                    highs.add(win.maxOrNull()!! / base - 1.0)
                    closes.add(win.last() / base - 1.0)
                }
            }
            if (highs.isEmpty()) continue
            val gw = closes.filter { it > 0 }; val gl = closes.filter { it <= 0 }.map { -it }
            out[h] = mapOf(
                "n" to highs.size.toDouble(),
                "high_win" to highs.count { it > 0 } * 100.0 / highs.size,
                "high_avg" to highs.average() * 100.0,
                "good" to highs.count { it >= 0.02 } * 100.0 / highs.size,
                "best" to highs.count { it >= 0.05 } * 100.0 / highs.size,
                "close_win" to closes.count { it > 0 } * 100.0 / closes.size,
                "close_avg" to closes.average() * 100.0,
                "pl" to if (gw.isNotEmpty() && gl.isNotEmpty()) gw.average() / gl.average() else 0.0
            )
        }
        Log.i(TAG, "本地雷达统计：${recs.size} 条快照， horizons=${out.keys}")
        out
    }

    fun lineOf(m: Map<Int, Map<String, Double>>): String {
        val h = m[5] ?: m[3] ?: m[1] ?: return "📈 信号效益：本地样本不足（出榜后自动累计）"
        val n = (h["n"] ?: 0.0).toInt()
        if (n <= 0) return "📈 信号效益：本地样本不足"
        return "📈 信号效益（本地 D+5 · n=%d）：最高价胜率 %.0f%%｜均 %+.2f%%｜良好(≥2%%) %.0f%%｜优秀(≥5%%) %.0f%%｜收盘 %.0f%% / %+.2f%%"
            .format(n, h["high_win"] ?: 0.0, h["high_avg"] ?: 0.0, h["good"] ?: 0.0,
                h["best"] ?: 0.0, h["close_win"] ?: 0.0, h["close_avg"] ?: 0.0)
    }
}
