package com.chin.stockanalysis.strategy.trade.ui

import android.content.Context
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Typeface
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.TextView
import com.chin.stockanalysis.strategy.analysis.PatternProbability
import com.chin.stockanalysis.strategy.analysis.TrendPatternEngine
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.github.mikephil.charting.charts.CombinedChart
import com.chin.stockanalysis.ui.SafeCombinedChart
import com.github.mikephil.charting.components.XAxis
import com.github.mikephil.charting.data.*
import com.github.mikephil.charting.formatter.ValueFormatter

/**
 * 扫描池「匹配趋势」图共享渲染器：真实 40 根 K 线 + 形态识别 + 未来 5 日情景虚线。
 * TrendChartTabFragment 与 StockDetailFragment 共用，保证两端口径一致。
 *
 * 2026-11-11 用户疑虑「保利发展算成绿翻红、实际红转绿、怀疑旧数据」→
 * 顶部 / 底部明确标注「数据截至 YYYY-MM-DD」，让用户一眼判断是否过期。
 */
object TrendMatchKit {
    private val future = 5

    /** 主入口：返回匹配趋势图（含数据截至日期标注）。snaps 顺序无关（内部按日期升序）。 */
    fun matchBox(ctx: Context, snaps: List<DailySnapshotEntity>): LinearLayout {
        val asc = snaps.sortedBy { it.date }
        val box = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        val lastDate = asc.lastOrNull()?.date ?: "—"
        box.addView(TextView(ctx).apply {
            text = "📅 数据截至 $lastDate"
            textSize = 9f
            setTextColor(Color.parseColor("#757575"))
            setPadding(0, dp(ctx, 2), 0, dp(ctx, 2))
        })
        if (asc.size < 20) {
            box.addView(TextView(ctx).apply {
                text = "⚠️ 本机日线不足 20 根，无法识别形态"
                textSize = 10f; setTextColor(Color.parseColor("#E65100"))
                setPadding(0, dp(ctx, 4), 0, dp(ctx, 4))
            })
            return box
        }
        PatternProbability.load(ctx)
        var tag = ""
        var state: String? = null
        var bullish = false
        try {
            val m = TrendPatternEngine.match(asc)
            if (m != null) {
                tag = m.tag; state = m.stateLabel; bullish = m.stateBull
            } else {
                bullish = TrendPatternEngine.isBullish(asc)
            }
        } catch (_: Exception) {}
        box.addView(TextView(ctx).apply {
            // 2026-11-20：SAR→BB 口径统一（BB 中轨上方/下方）
            text = "匹配趋势：$tag" +
                (if (!state.isNullOrBlank()) " · BB·${if (bullish) "中轨上方" else "中轨下方"}" else "") +
                (if (bullish) " · 方向:偏多" else " · 方向:震荡/谨慎") +
                (PatternProbability.of(tag, state)
                    ?.let { " · " + PatternProbability.format(it) } ?: "")
            textSize = 10f
            setTextColor(Color.parseColor("#E65100"))
            setTypeface(null, Typeface.BOLD)
            setPadding(0, dp(ctx, 6), 0, dp(ctx, 2))
        })
        val (up, mid, dn) = forecastScenarioPaths(asc.map { it.close }, bullish)
        box.addView(buildForecastChart(ctx, asc, 170, listOf(5, 10, 20), up, mid, dn))
        box.addView(TextView(ctx).apply {
            text = "虚线=未来5日情景(乐观/中性/谨慎) · 基于形态统计外推，仅供参考，不构成投资建议"
            textSize = 9f
            setTextColor(Color.parseColor("#AAAAAA"))
            setPadding(0, dp(ctx, 2), 0, 0)
        })
        return box
    }

    private fun dp(ctx: Context, v: Int) =
        (v * ctx.resources.displayMetrics.density + 0.5f).toInt()

    /** 未来5日情景路径：以最近真实日波动为带宽，按形态方向温和外推 */
    private fun forecastScenarioPaths(
        closes: List<Double>, bullish: Boolean
    ): Triple<List<Double>, List<Double>, List<Double>> {
        if (closes.isEmpty()) return Triple(emptyList(), emptyList(), emptyList())
        val base = closes.last()
        val w = closes.takeLast(6)
        val avgAmp = (if (w.size >= 2) {
            w.zipWithNext().map { (a, b) -> if (a > 0) kotlin.math.abs(b - a) / a else 0.0 }.average()
        } else 0.01).coerceIn(0.004, 0.045)
        val drift = if (bullish) avgAmp * 0.45 else -avgAmp * 0.15
        val up = ArrayList<Double>(); val mid = ArrayList<Double>(); val dn = ArrayList<Double>()
        for (i in 1..future) {
            val f = i.toDouble()
            val m = base * (1 + drift * f * 0.5)
            mid.add(m)
            val half = avgAmp * 0.55 * kotlin.math.sqrt(f)
            up.add(m * (1 + half)); dn.add(m * (1 - half))
        }
        return Triple(up, mid, dn)
    }

    /** K线 + 未来5日情景虚线（真实蜡烛右侧追加 T+1~T+5 虚拟交易日） */
    private fun buildForecastChart(
        ctx: Context,
        snaps: List<DailySnapshotEntity>, heightDp: Int, lines: List<Int>,
        up: List<Double>, mid: List<Double>, dn: List<Double>
    ): CombinedChart {
        val chart = SafeCombinedChart(ctx)
        chart.layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, dp(ctx, heightDp)
        )
        chart.setBackgroundColor(Color.WHITE)
        chart.description.isEnabled = false
        chart.legend.textSize = 8f
        chart.legend.textColor = Color.parseColor("#999999")
        chart.setScaleEnabled(true)
        chart.setPinchZoom(true)
        chart.isScaleXEnabled = true
        chart.isScaleYEnabled = true
        chart.setDragEnabled(true)
        chart.setDoubleTapToZoomEnabled(true)
        chart.setHighlightPerTapEnabled(false)
        chart.setHighlightPerDragEnabled(false)
        chart.setVisibleXRangeMaximum((snaps.size + future + 1).toFloat())
        chart.setVisibleXRangeMinimum((snaps.size / 6).coerceAtLeast(6).toFloat())
        chart.moveViewToX(0f)
        chart.drawOrder = arrayOf(CombinedChart.DrawOrder.CANDLE, CombinedChart.DrawOrder.LINE)

        val entries = ArrayList<CandleEntry>(snaps.size)
        for (i in snaps.indices) {
            val s = snaps[i]
            entries.add(
                CandleEntry(i.toFloat(), s.high.toFloat(), s.low.toFloat(), s.open.toFloat(), s.close.toFloat())
            )
        }
        val cds = CandleDataSet(entries, "").apply {
            color = Color.parseColor("#333333")
            shadowColor = Color.parseColor("#999999")
            shadowWidth = 1f
            increasingPaintStyle = Paint.Style.FILL
            decreasingPaintStyle = Paint.Style.FILL
            increasingColor = Color.parseColor("#E53935")
            decreasingColor = Color.parseColor("#43A047")
            isHighlightEnabled = false
            setDrawValues(false)
        }
        val closes = snaps.map { it.close }
        val lineData = LineData()
        val lineColors = mapOf(
            5 to Color.parseColor("#FF9800"),
            10 to Color.parseColor("#2196F3"),
            20 to Color.parseColor("#9C27B0")
        )
        for (p in lines) {
            val en = maEntries(closes, p)
            if (en.isEmpty()) continue
            lineData.addDataSet(LineDataSet(en, "MA$p").apply {
                color = lineColors[p] ?: Color.parseColor("#FF9800")
                lineWidth = 1f
                setDrawCircles(false)
                setDrawValues(false)
                isHighlightEnabled = false
            })
        }
        val lastIx = (snaps.size - 1).toFloat()
        val lastClose = snaps.last().close.toFloat()
        fun path(values: List<Double>, color: Int, label: String, dashed: Boolean): LineDataSet {
            val es = ArrayList<Entry>(values.size + 1)
            es.add(Entry(lastIx, lastClose))
            values.forEachIndexed { k, v -> es.add(Entry(lastIx + 1 + k, v.toFloat())) }
            return LineDataSet(es, label).apply {
                this.color = color
                lineWidth = if (dashed) 1f else 1.6f
                setDrawCircles(false)
                setDrawValues(false)
                isHighlightEnabled = false
                if (dashed) enableDashedLine(6f, 4f, 0f)
            }
        }
        if (up.isNotEmpty() && mid.isNotEmpty() && dn.isNotEmpty()) {
            lineData.addDataSet(path(up, Color.parseColor("#FB8C00"), "乐观", true))
            lineData.addDataSet(path(mid, Color.parseColor("#1976D2"), "中性", false))
            lineData.addDataSet(path(dn, Color.parseColor("#90A4AE"), "谨慎", true))
        }
        val combined = CombinedData()
        combined.setData(CandleData(cds))
        combined.setData(lineData)
        chart.data = combined
        chart.xAxis.apply {
            position = XAxis.XAxisPosition.BOTTOM
            granularity = (snaps.size / 4).coerceAtLeast(1).toFloat()
            textSize = 8f
            textColor = Color.parseColor("#999999")
            labelCount = 4
            setDrawGridLines(false)
            setAvoidFirstLastClipping(true)
            valueFormatter = object : ValueFormatter() {
                override fun getFormattedValue(value: Float): String {
                    val ix = value.toInt()
                    if (ix in snaps.indices) return snaps[ix].date.takeLast(5)
                    val d = ix - (snaps.size - 1)
                    return if (d in 1..future) "T+$d" else ""
                }
            }
        }
        chart.axisLeft.apply {
            textSize = 8f
            textColor = Color.parseColor("#999999")
            setDrawGridLines(true)
            gridColor = Color.parseColor("#EEEEEE")
            valueFormatter = object : ValueFormatter() {
                override fun getFormattedValue(value: Float): String = "%.2f".format(value)
            }
        }
        chart.axisRight.isEnabled = false
        chart.invalidate()
        return chart
    }

    private fun maEntries(closes: List<Double>, period: Int): List<Entry> {
        val out = ArrayList<Entry>()
        if (closes.size < period) return out
        var sum = 0.0
        for (i in closes.indices) {
            sum += closes[i]
            if (i >= period) sum -= closes[i - period]
            if (i >= period - 1) out.add(Entry(i.toFloat(), (sum / period).toFloat()))
        }
        return out
    }
}
