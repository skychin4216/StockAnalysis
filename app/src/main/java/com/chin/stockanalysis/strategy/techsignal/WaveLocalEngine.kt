package com.chin.stockanalysis.strategy.techsignal

import android.content.Context
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.stock.database.StockDatabase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * APK 端本地选股引擎（2026-11-24 用户任务2：PC 功能同步到 APK 独立实现）。
 *
 * 整合四项能力（全部本机计算，不依赖 PC 推送）：
 *  A 六维波谷评分 → [WaveSixDimScore]（已完成）
 *  B 信号分级 S/A/B/C：折价 × 个股对应指数状态
 *  C 按市场匹配指数闸门：沪主板→上证 / 深主板→深证 / 创业→创业板指 / 科创→科创50
 *  D 转折+次日确认买点（D型，回测胜54.5%/期望+3.18%）
 *
 * 方向相反（实测 §87.2）：上证涨>5%好 / 创业板跌5-10%好 / 深证深跌好
 */
object WaveLocalEngine {

    data class MarketState(
        val market: String,
        val indexName: String,
        val dev: Double?,      // 距MA20 %
        val nolow3: Boolean
    )

    data class Verdict(
        val code: String,
        val six: WaveSixDimScore.Result,
        val grade: String,        // S/A/B/C
        val gradeLabel: String,
        val action: String,
        val reason: String,
        val disc: Double,
        val marketState: MarketState,
        val marketPass: Boolean,
        val turningD: Boolean,    // D型转折买点
        val waveDir: String,      // UP / DOWN / FLAT（2026-11-25 双向波段）
        val waveAction: String,   // LOW_BUY / HIGH_SELL_KEEP / T_SELL / T_BUY_BACK / HOLD
        val waveKeepRatio: Double,// 高抛留仓比例（UP wave 留 3 成做 T）
        val waveWhy: String,      // 中文理由
        val score: Int,           // 综合排序分
        val isBuy: Boolean        // 最终买点
    )

    /** 市场归属：沪主板60 / 深主板000-002 / 创业300-301 / 科创688 / 北交8xx */
    fun marketOf(code: String): String {
        val b = code.takeLast(6)
        return when {
            b.startsWith("688") -> "kcb"
            b.startsWith("300") || b.startsWith("301") -> "cyb"
            b.startsWith("8") || b.startsWith("4") -> "bj"
            b.startsWith("6") -> "sh"
            else -> "sz"
        }
    }

    private val INDEX_OF = mapOf(
        "sh" to "sh000001", "sz" to "sz399001",
        "cyb" to "sz399006", "kcb" to "sh000688", "bj" to "bj899050"
    )
    private val INDEX_NAME = mapOf(
        "sh" to "上证指数", "sz" to "深证成指",
        "cyb" to "创业板指", "kcb" to "科创50", "bj" to "北证50"
    )

    /** 从本机日线算指数状态（距MA20%、三天不新低）。 */
    suspend fun marketState(ctx: Context, code: String): MarketState = withContext(Dispatchers.IO) {
        val mkt = marketOf(code)
        val idx = INDEX_OF[mkt] ?: return@withContext MarketState(mkt, INDEX_NAME[mkt] ?: mkt, null, false)
        val bars = try {
            StockDatabase.getInstance(ctx.applicationContext)
                .dailySnapshotDao().getByCode(idx, 60).sortedBy { it.date }
        } catch (_: Exception) { emptyList() }
        if (bars.size < 25) return@withContext MarketState(mkt, INDEX_NAME[mkt] ?: mkt, null, false)
        val c = bars.map { it.close }
        val l = bars.map { if (it.low > 0) it.low else it.close }
        val ma20 = c.takeLast(20).average()
        val dev = if (ma20 > 0) (c.last() / ma20 - 1.0) * 100 else null
        val n = l.size
        val nolow3 = n >= 7 && (1..3).all { k -> l[n - k] >= (l.subList(maxOf(0, n - k - 3), n - k).minOrNull() ?: l[n-k]) }
        MarketState(mkt, INDEX_NAME[mkt] ?: mkt, dev?.let { kotlin.math.round(it * 100) / 100.0 }, nolow3)
    }

    /** 折价%：收盘相对近5日均价。 */
    fun discOf(bars: List<DailySnapshotEntity>): Double {
        if (bars.size < 5) return 0.0
        val avg5 = bars.takeLast(5).map { it.close }.average()
        return if (avg5 > 0) (1 - bars.last().close / avg5) * 100 else 0.0
    }

    /** D型转折买点：昨日创近5日新低 + 今日阳 + 超卖 + 次日继续涨。 */
    fun isTurningD(bars: List<DailySnapshotEntity>, i: Int = bars.size - 2): Boolean {
        val n = bars.size
        if (n < 30 || i < 8 || i + 1 >= n) return false
        val c = bars.map { it.close }
        val h = bars.map { if (it.high > 0) it.high else it.close }
        val l = bars.map { if (it.low > 0) it.low else it.close }
        val bb = percentB(c, i)
        val rsi6 = rsi(c, 6, i)
        // 2026-11-25 审查P1修：截至 i 的MA6（原来 sma(c,6) 含 i+1 次日数据）
        val bias6 = sma(c.subList(0, i + 1), 6)?.let { (c[i] / it - 1) * 100 }
        val oversold = (bb != null && bb < 25) || (rsi6 != null && rsi6 < 25) || (bias6 != null && bias6 < -6)
        val prevLow = l[i - 1] <= (l.subList(maxOf(0, i - 7), i).minOrNull() ?: l[i - 1])
        val yang = c[i] > c[i - 1]
        val nextUp = c[i + 1] > c[i]
        return prevLow && yang && oversold && nextUp
    }

    /**
     * 综合判定。bars 按日期升序，至少80根。
     * i 默认倒数第二根（因为D型需要次日数据确认；若只看六维可用末根）。
     */
    fun evaluate(
        ctx: Context,
        code: String,
        bars: List<DailySnapshotEntity>,
        i: Int = bars.size - 1   // 2026-11-26 P1修：与 PC _wave_direction.state() 末根口径一致
    ): Verdict {
        // 2026-11-26 P1修：六维/wave状态用末根(n-1)与PC同口径；
        // D型转折需次日确认单独用 n-2，不再复用到其他指标。
        val lastIdx = maxOf(0, bars.size - 1)
        val six = WaveSixDimScore.evaluate(bars, lastIdx)
        val disc = discOf(bars)
        val ms = kotlinx.coroutines.runBlocking { marketState(ctx, code) }
        val dev = ms.dev

        // C 市场闸门（方向相反）
        val marketPass = when (ms.market) {
            "sh" -> dev == null || dev >= -10.0    // 上证深跌>10%拒绝
            "cyb" -> dev == null || dev <= 5.0     // 创业板过热拒绝
            else -> true
        }

        // B 分级：折价 × 个股对应指数（不再统一科创50）
        // 2026-11-25 审查P1修：补 kcb(科创板)分支，与 PC _wave_signal_grade 同口径
        // 原来 kcb 落 else=false → 科创板永远C级 → isBuy 永远false
        val deep = when (ms.market) {
            "cyb" -> dev != null && dev in -10.0..-5.0
            "kcb" -> dev != null && dev in -10.0..-5.0
            "sz" -> dev != null && dev < -10.0
            "sh" -> dev != null && dev > 5.0
            else -> false
        }
        val g = when {
            deep && disc >= 5.0 -> "S"
            deep && disc >= 4.0 -> "A"
            deep && disc >= 3.0 -> "B"
            else -> "C"
        }
        val gLabel = mapOf("S" to "⚡ 极好", "A" to "🔥 很好", "B" to "✅ 较好", "C" to "○ 普通")[g]!!
        val gAct = mapOf("S" to "建议重仓（3成）", "A" to "建议多买（2成）",
                         "B" to "正常仓位（1成）", "C" to "小仓观察")[g]!!
        val gReason = if (dev == null) "折价${"%.1f".format(disc)}%（${ms.indexName}无数据）"
                      else "折价${"%.1f".format(disc)}% + ${ms.indexName}${"%.1f".format(dev)}%"

        val turningD = isTurningD(bars, maxOf(0, bars.size - 2))   // D型用 n-2（需次日确认）
        // 2026-11-25 双向 wave：向下低吸需折价分级 S/A/B；向上回补只需 A/B/C（回补不要求深折价）
        val ws = WaveDirection.state(bars, lastIdx)
        val waveBuy = (ws.action == "LOW_BUY" && g in setOf("S", "A", "B")) ||
                      (ws.action == "T_BUY_BACK" && g in setOf("A", "B", "C"))
        val baseScore = six.score + mapOf("S" to 8, "A" to 5, "B" to 2, "C" to 0)[g]!! +
                        (if (turningD) 6 else 0) + (if (waveBuy) 4 else 0)
        val isBuy = marketPass && (six.ok || turningD || waveBuy) && g in setOf("S", "A", "B", "C")

        return Verdict(code, six, g, gLabel, gAct, gReason, disc, ms, marketPass, turningD,
            ws.dir, ws.action, ws.keepRatio, ws.why, baseScore, isBuy)
    }

    // ── 指标工具（与 WaveSixDimScore 同口径）──
    private fun sma(v: List<Double>, n: Int): Double? = if (v.size >= n) v.takeLast(n).average() else null
    private fun rsi(c: List<Double>, n: Int, i: Int): Double? {
        if (i < n) return null
        var g = 0.0; var l = 0.0
        for (k in i - n + 1..i) { val d = c[k] - c[k-1]; if (d > 0) g += d else l -= d }
        return if (g + l > 0) 100.0 * g / (g + l) else 50.0
    }
    private fun percentB(c: List<Double>, i: Int): Double? {
        if (i < 19) return null
        val w = c.subList(i - 19, i + 1)
        val ma = w.average()
        val sd = kotlin.math.sqrt(w.sumOf { (it - ma) * (it - ma) } / w.size)
        val up = ma + 2 * sd; val dn = ma - 2 * sd
        return if (up - dn > 1e-9) (c[i] - dn) / (up - dn) * 100 else 50.0
    }
}
