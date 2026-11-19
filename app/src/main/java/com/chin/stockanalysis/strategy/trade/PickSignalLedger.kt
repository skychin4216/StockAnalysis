package com.chin.stockanalysis.strategy.trade

import android.content.Context
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.stock.database.StockDatabase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.roundToInt

/**
 * 信号台账 + 成功率统计（2026-10-30 用户需求）。
 *
 * 用户口径：
 * - ETF / 高息 / 因子 / 指标 四个页面各自统计「选出来的票后来怎么样」——
 *   高息做长线（窗口 20 日）、其余做短线（窗口 5 日）。
 * - 因子页按「打分达到多少」分桶统计（≥8 / 6~8 / 4~6 / 2~4 / <2），看分数与成功率的单调性。
 * - 指标页额外统计窗口内平均日振幅，用来指导做T（振幅 <2.5% 做T是负贡献）。
 * - 判成功 = 窗口内最高价 ≥ 入选价 × (1 + 0.1%)（与 `PickEval` / `_pick_eval.PICK_FEE_RATE`
 *   同口径，所有周期含基金）；**5 日内最高价从未高于入选价 = 选股失败**。
 *
 * 台账落盘：`filesDir/pick_signals.jsonl`，一行一条 {src,date,code,name,entry,score,tag}，
 * 按 src|date|code 去重、只增（上限 [MAX_LINES] 行、保留 [KEEP_DAYS] 天）。
 * 统计时用本机 `daily_snapshot` 回填窗口最高价，不联网。
 */
object PickSignalLedger {

    const val SRC_HIGH_DIV = "高息"
    const val SRC_ETF = "ETF"
    const val SRC_FACTOR = "因子"
    const val SRC_TECH = "指标"

    private const val FILE_NAME = "pick_signals.jsonl"
    private const val FEE = 0.001
    private const val MAX_LINES = 8000
    private const val KEEP_DAYS = 240

    /** 一条待记录信号。 */
    data class Item(
        val code: String,
        val name: String,
        val entry: Double,
        val score: Double = 0.0,
        val tag: String = ""
    )

    /** 一个分桶的统计结果。 */
    data class Bucket(
        val label: String,
        val n: Int,
        val win: Int,
        val avgHi: Double,
        val avgAmp: Double
    ) {
        val winRate: Int get() = if (n <= 0) 0 else (win * 100.0 / n).roundToInt()

        /** 「成功率 xx%（n/总）」一行文案。 */
        fun line(): String = if (n <= 0) "$label —"
        else "$label 成功%d/%d(%d%%) 均最高%+.1f%%%s".format(
            win, n, winRate, avgHi, if (avgAmp > 0) " 振幅%.1f%%".format(avgAmp) else ""
        )
    }

    private fun ledgerFile(ctx: Context) = File(ctx.filesDir, FILE_NAME)

    private fun today(): String = SimpleDateFormat("yyyy-MM-dd", Locale.CHINA).format(Date())

    private fun normDate(s: String): String = s.replace("-", "").trim()

    /**
     * 记录当日入选（幂等：同 src|date|code 只记一次）。
     * @param score 打分（因子页=12 因子总分，指标页=6 信号总分，高息=评分，ETF=占比或0）
     * @param tag   附加标签（周期：短线/中线/长线/基金）
     */
    suspend fun record(
        ctx: Context,
        source: String,
        items: List<Item>,
        date: String = today(),
        tag: String = ""
    ) = withContext(Dispatchers.IO) {
        if (items.isEmpty()) return@withContext 0
        val f = ledgerFile(ctx)
        val cutoff = normDate(
            SimpleDateFormat("yyyy-MM-dd", Locale.CHINA)
                .format(Date(System.currentTimeMillis() - KEEP_DAYS * 24L * 3600 * 1000))
        )
        val keep = ArrayList<String>()
        val seen = HashSet<String>()
        if (f.exists() && f.length() > 0) {
            f.forEachLine { ln ->
                if (ln.isBlank()) return@forEachLine
                val nd = try {
                    val o = JSONObject(ln)
                    normDate(o.optString("date"))
                } catch (e: Exception) {
                    ""
                }
                if (nd.isNotBlank() && nd < cutoff) return@forEachLine
                keep.add(ln)
                try {
                    val o = JSONObject(ln)
                    seen.add(o.optString("src") + "|" + o.optString("date") + "|" + o.optString("code"))
                } catch (e: Exception) {
                }
            }
        }
        val added = StringBuilder()
        var n = 0
        for (it in items) {
            val code = it.code.trim()
            if (code.isBlank() || it.entry <= 0 || it.entry.isNaN()) continue
            if (!seen.add("$source|$date|$code")) continue
            added.append(JSONObject().apply {
                put("src", source)
                put("date", date)
                put("code", code)
                put("name", it.name)
                put("entry", (it.entry * 1000).roundToInt() / 1000.0)
                put("score", it.score)
                if (it.tag.isNotBlank() || tag.isNotBlank()) put("tag", it.tag.ifBlank { tag })
            }.toString()).append('\n')
            n++
        }
        if (n == 0) return@withContext 0
        val merged = if (keep.size + n > MAX_LINES) keep.takeLast(MAX_LINES - n) else keep
        try {
            f.writeText(buildString {
                merged.forEach { append(it).append('\n') }
                append(added)
            })
        } catch (e: Exception) {
            return@withContext 0
        }
        n
    }

    /**
     * 统计某来源的成功率。
     *
     * @param horizon 窗口交易日数（短线 5 / 高息长线 20）
     * @param bands   分桶：label → score 谓词（按顺序取第一个命中；空 = 单一「全部」桶）
     * @param needScore 只统计 score 有效（>0）的条目（因子/指标页用）
     */
    suspend fun stats(
        ctx: Context,
        source: String,
        horizon: Int = 5,
        bands: List<Pair<String, (Double) -> Boolean>> = emptyList(),
        needScore: Boolean = false
    ): List<Bucket> = withContext(Dispatchers.IO) {
        val f = ledgerFile(ctx)
        if (!f.exists() || f.length() < 4) return@withContext emptyList<Bucket>()
        val rows = ArrayList<JSONObject>()
        try {
            f.forEachLine { ln -> if (ln.isNotBlank()) try { rows.add(JSONObject(ln)) } catch (e: Exception) {} }
        } catch (e: Exception) {
            return@withContext emptyList<Bucket>()
        }
        val mine = rows.filter { it.optString("src") == source }
        if (mine.isEmpty()) return@withContext emptyList<Bucket>()
        val effective = if (bands.isEmpty()) listOf("全部" to { _: Double -> true }) else bands
        val dao = StockDatabase.getInstance(ctx).dailySnapshotDao()
        val cache = HashMap<String, List<DailySnapshotEntity>>()
        // [n, win, sumHi, sumAmp, ampN]
        val agg = LinkedHashMap<String, DoubleArray>()
        for ((label, _) in effective) agg[label] = DoubleArray(5)
        for (o in mine) {
            val code = o.optString("code")
            val entry = o.optDouble("entry", 0.0)
            val d0 = normDate(o.optString("date"))
            val score = o.optDouble("score", 0.0)
            if (code.isBlank() || entry <= 0 || d0.isBlank()) continue
            if (needScore && score <= 0) continue
            val snaps = cache.getOrPut(code) {
                try {
                    dao.getByCode(code, 320).sortedBy { it.date }
                } catch (e: Exception) {
                    emptyList()
                }
            }
            if (snaps.isEmpty()) continue
            val idx = snaps.indexOfFirst { normDate(it.date).startsWith(d0) }
            if (idx < 0 || idx + horizon >= snaps.size) continue      // 窗口未走满 → 不计入
            var hi = 0.0
            var amp = 0.0
            var ampN = 0
            for (k in 1..horizon) {
                val s = snaps[idx + k]
                // 2026-11-19：串码脏点钳制（与 PC _pick_eval 同口径），防收益虚高
                val h = if (s.high > 0 && !(s.close > 0 && s.high > s.close * 1.21)) s.high else s.close
                val l = if (s.low > 0 && !(s.close > 0 && s.low < s.close * 0.79)) s.low else s.close
                if (h > hi) hi = h
                if (s.close > 0 && h > 0 && l > 0) {
                    amp += (h - l) / s.close * 100
                    ampN++
                }
            }
            if (hi <= 0) continue
            val label = effective.firstOrNull { it.second(score) }?.first ?: continue
            val a = agg[label] ?: continue
            a[0] += 1.0
            if (hi >= entry * (1 + FEE)) a[1] += 1.0
            a[2] += (hi / entry - 1) * 100
            a[3] += amp
            a[4] += ampN.toDouble()
        }
        effective.map { (label, _) ->
            val a = agg[label] ?: DoubleArray(5)
            Bucket(
                label = label,
                n = a[0].toInt(),
                win = a[1].toInt(),
                avgHi = if (a[0] > 0) a[2] / a[0] else 0.0,
                avgAmp = if (a[4] > 0) a[3] / a[4] else 0.0
            )
        }
    }

    /**
     * 四个页面共用的「记录 + 统计 + 写 TextView」一步到位（失败静默，不打断页面）。
     *
     * 高息页：`syncAndReport(ctx, SRC_HIGH_DIV, items, horizon = 20, tv, title = "成功率（长线）")`
     * 因子页：带 bands=[8,6,4,2]、needScore=true，看「打分多少算买入」
     * 指标页：带 bands=[100.0,80.0,60.0,40.0]（6 信号 × 20 分），avgAmp 指导做T
     */
    suspend fun syncAndReport(
        ctx: Context,
        source: String,
        items: List<Item>,
        horizon: Int,
        tv: android.widget.TextView,
        bands: List<Pair<String, (Double) -> Boolean>> = emptyList(),
        needScore: Boolean = false,
        title: String = "成功率"
    ) {
        try {
            val n = record(ctx, source, items)
            val bs = stats(ctx, source, horizon, bands, needScore).filter { it.n > 0 }
            val text = if (bs.isEmpty()) {
                "$title（${horizon}日窗口）：台账 %d 条，待窗口走满后出统计".format(count(ctx, source))
            } else {
                "$title（${horizon}日窗口）：" + bs.joinToString("  ｜  ") { it.line() }
            }
            withContext(Dispatchers.Main) {
                tv.text = if (n > 0) "$text ｜ 今日新增 $n" else text
            }
        } catch (e: Exception) {
            // 统计失败不影响选股展示
        }
    }

    /**
     * ETF 页专用：只有「代码+名称」没有现价时，用本机日线最新收盘当入选价再记账。
     * 成分占比/信号（sugg）作为 tag 存下来，便于后续按信号分类看成功率。
     */
    suspend fun recordByLatestClose(
        ctx: Context,
        source: String,
        items: List<Triple<String, String, String>>,   // code / name / tag
        horizon: Int,
        tv: android.widget.TextView,
        title: String = "成功率"
    ) = withContext(Dispatchers.IO) {
        try {
            val dao = StockDatabase.getInstance(ctx).dailySnapshotDao()
            val packed = ArrayList<Item>()
            for ((code, name, tag) in items) {
                if (code.isBlank()) continue
                val bars = try {
                    dao.getByCode(code, 2)
                } catch (e: Exception) {
                    emptyList()
                }
                val px = bars.maxByOrNull { it.date }?.close ?: 0.0
                if (px > 0) packed.add(Item(code, name, px, 0.0, tag))
            }
            syncAndReport(ctx, source, packed, horizon, tv, title = title)
        } catch (e: Exception) {
        }
    }

    /** 台账里某来源已记录多少条（文案用）。 */
    suspend fun count(ctx: Context, source: String): Int = withContext(Dispatchers.IO) {
        val f = ledgerFile(ctx)
        if (!f.exists()) return@withContext 0
        var n = 0
        try {
            f.forEachLine { ln ->
                if (ln.isNotBlank() && ln.contains("\"src\":\"%s\"".format(source))) n++
            }
        } catch (e: Exception) {
        }
        n
    }

    /**
     * 常用分数分桶（降序阈值）。例 thresholds=[8,6,4,2] →
     * `[≥8] [6~8) [4~6) [2~4) [<2]`，用于「打分达到多少算买入」的分桶成功率。
     */
    fun bands(thresholds: List<Double>): List<Pair<String, (Double) -> Boolean>> {
        val out = ArrayList<Pair<String, (Double) -> Boolean>>()
        val sorted = thresholds.sortedDescending()
        for (i in sorted.indices) {
            val hi = sorted[i]
            val prev = if (i > 0) sorted[i - 1] else Double.POSITIVE_INFINITY
            val label = when {
                i == 0 -> "≥%.0f".format(hi)
                i == sorted.size - 1 -> "<%.0f".format(prev)
                else -> "%.0f~%.0f".format(hi, prev)
            }
            out.add(label to { v: Double -> v >= hi && v < prev })
        }
        return out
    }
}
