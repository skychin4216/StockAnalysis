package com.chin.stockanalysis.strategy.trade.ui

import android.content.Context
import android.graphics.Color
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.TextView
import com.github.mikephil.charting.charts.BarChart
import com.github.mikephil.charting.charts.HorizontalBarChart
import com.github.mikephil.charting.charts.LineChart
import com.github.mikephil.charting.components.XAxis
import com.github.mikephil.charting.data.BarData
import com.github.mikephil.charting.data.BarDataSet
import com.github.mikephil.charting.data.BarEntry
import com.github.mikephil.charting.data.Entry
import com.github.mikephil.charting.data.LineData
import com.github.mikephil.charting.data.LineDataSet
import com.github.mikephil.charting.formatter.IndexAxisValueFormatter
import org.json.JSONArray
import org.json.JSONObject

/**
 * 「远程 → 下载」结果自动图表化（2026-10-31 用户口径：**不加按钮，下载完直接用图显示**）。
 *
 * 只做「结构识别 + 通用渲染」，不绑死某个文件名，所以 PC 端新增 JSON 也能自动出图：
 * 1) `by_period` / `by_account`（周期/账户统计）→ 分组柱（赚率·合格）+ 折线（盈亏比）；
 * 2) 顶层任意「对象数组」（rows/history/funds/signal_today/patrol…）→
 *    文本字段当 X 轴、首选数值字段当 Y 轴：标签像日期 → 折线；否则 → 条形（>6 项转横向）；
 * 3) 没有数组时，退化成「顶层数值字段 → 柱状图」；
 * 4) 全都没有数值 → 返回空（调用方保留原来的表格/字段视图）。
 *
 * 图只做“看一眼形状”，精确值仍看下方表格。
 */
object JsonChartView {

    private const val MAX_POINTS = 60
    private val PALETTE = intArrayOf(
        Color.parseColor("#1565C0"), Color.parseColor("#E65100"),
        Color.parseColor("#2E7D32"), Color.parseColor("#6A1B9A")
    )
    private val AXIS = Color.parseColor("#78909C")
    private val GRID = Color.parseColor("#E3E8EF")

    fun build(ctx: Context, root: JSONObject): List<View> {
        val out = ArrayList<View>()
        // ① 周期/账户 统计（workbench_stats.json 的 by_period / by_account）
        for (key in listOf("by_period", "by_account")) {
            val a = root.optJSONArray(key) ?: continue
            val rows = objects(a)
            if (rows.isEmpty()) continue
            val title = if (key == "by_period") "各周期" else "各账户"
            val labelKey = pickLabelKey(rows)
            val labels = rows.map { labelOf(it, labelKey) }
            val winKey = rows.firstOrNull()?.let { k -> keyLike(it = k, names = listOf("win%", "win", "赚率")) }
            val qualKey = rows.firstOrNull()?.let { k -> keyLike(it = k, names = listOf("qual%", "qual", "合格")) }
            val plKey = rows.firstOrNull()?.let { k -> keyLike(it = k, names = listOf("pl", "盈亏比")) }
            if (winKey != null) {
                val sets = ArrayList<Pair<String, FloatArray>>()
                sets.add("赚率%" to rows.map { it.optDouble(winKey, 0.0).toFloat() }.toFloatArray())
                if (qualKey != null) {
                    sets.add("合格%" to rows.map { it.optDouble(qualKey, 0.0).toFloat() }.toFloatArray())
                }
                out.add(groupedBar(ctx, "$title：赚率 / 合格（%）", labels, sets))
            }
            if (plKey != null) {
                out.add(line(ctx, "$title：盈亏比", labels, rows.map { it.optDouble(plKey, 0.0).toFloat() }))
            }
        }
        if (out.isNotEmpty()) return out

        // ①.5 header/rows 型表格（复盘包 / push_bundle）直接出图
        out.addAll(tableCharts(ctx, root))
        if (out.isNotEmpty()) return out

        // ② 任意对象数组 → 折线/条形（最多取两个数组，避免弹窗太长）
        var used = 0
        val keys = root.keys().asSequence().toList()
        for (k in keys) {
            if (used >= 2) break
            val a = root.optJSONArray(k) ?: continue
            val rows = objects(a)
            if (rows.isEmpty()) continue
            val numKey = pickNumericKey(rows) ?: continue
            val labelKey = pickLabelKey(rows)
            val labels = rows.take(MAX_POINTS).map { labelOf(it, labelKey) }
            val values = rows.take(MAX_POINTS).map { it.optDouble(numKey, 0.0).toFloat() }
            val looksDate = labels.any { it.contains("-") || it.contains("/") }
            if (looksDate && labels.size >= 3) {
                out.add(line(ctx, "$k · $numKey", labels, values))
            } else {
                out.add(bar(ctx, "$k · $numKey", labels, values))
            }
            used++
        }
        if (out.isNotEmpty()) return out

        // ③ 顶层数值字段
        val nums = root.keys().asSequence()
            .filter { k -> root.opt(k) is Number }
            .take(10).toList()
        if (nums.size >= 2) {
            out.add(bar(
                ctx, "字段值",
                nums,
                nums.map { root.optDouble(it, 0.0).toFloat() }
            ))
        }
        return out
    }

    /** 把 items.{k}.{header,rows} / sections[] 的二维数组按数值列画成条形图。 */
    private fun tableCharts(ctx: Context, root: JSONObject): List<View> {
        val out = ArrayList<View>()
        val sources = ArrayList<JSONObject>()
        root.optJSONObject("items")?.let { items ->
            val it = items.keys()
            while (it.hasNext()) items.optJSONObject(it.next())?.let { src -> sources.add(src) }
        }
        root.optJSONArray("sections")?.let { secs ->
            for (i in 0 until secs.length()) secs.optJSONObject(i)?.let { src -> sources.add(src) }
        }
        for (o in sources.take(2)) {
            val h = o.optJSONArray("header") ?: continue
            val rr = o.optJSONArray("rows") ?: continue
            if (rr.length() < 2) continue
            val title = o.optString("title", "表格")
            val headers = (0 until h.length()).map { h.optString(it) }
            val rows = ArrayList<List<String>>()
            for (i in 0 until rr.length()) {
                val a = rr.optJSONArray(i) ?: continue
                rows.add((0 until a.length()).map { a.optString(it) })
            }
            var bestCol = -1
            var bestCnt = 0
            for (c in 1 until headers.size) {
                val cnt = rows.count { numOf(it.getOrNull(c)) != null }
                if (cnt > bestCnt) { bestCnt = cnt; bestCol = c }
            }
            if (bestCol < 0 || bestCnt < 2) continue
            val take = rows.take(MAX_POINTS)
            out.add(bar(ctx, "$title · ${headers[bestCol]}",
                take.map { it.getOrNull(0) ?: "" },
                take.map { numOf(it.getOrNull(bestCol)) ?: 0f }))
        }
        return out
    }

    private fun numOf(s: String?): Float? = s?.replace("%", "")
        ?.replace("+", "")?.replace(",", "")?.trim()?.toFloatOrNull()

    // ── 图 ──

    private fun groupedBar(
        ctx: Context, title: String, labels: List<String>, sets: List<Pair<String, FloatArray>>
    ): View {
        val chart = BarChart(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(ctx, 190)
            )
            description.isEnabled = false
            legend.isEnabled = sets.size > 1
            legend.textColor = AXIS
            setDrawGridBackground(false)
            setScaleEnabled(false)
            axisRight.isEnabled = false
            axisLeft.textColor = AXIS
            axisLeft.gridColor = GRID
            xAxis.position = XAxis.XAxisPosition.BOTTOM
            xAxis.textColor = AXIS
            xAxis.gridColor = Color.TRANSPARENT
            xAxis.granularity = 1f
            xAxis.valueFormatter = IndexAxisValueFormatter(labels)
        }
        val dataSets = sets.mapIndexed { i, (name, vals) ->
            BarDataSet(
                vals.mapIndexed { idx, v -> BarEntry(idx.toFloat(), v) }, name
            ).apply {
                color = PALETTE[i % PALETTE.size]
                valueTextSize = 9f
                valueTextColor = Color.parseColor("#455A64")
            }
        }
        chart.data = BarData(dataSets).apply { barWidth = if (sets.size > 1) 0.35f else 0.55f }
        if (sets.size > 1) chart.groupBars(-0.5f, 0.08f, 0.02f)
        chart.xAxis.axisMinimum = -0.5f
        chart.xAxis.axisMaximum = labels.size - 0.5f
        chart.invalidate()
        return wrap(ctx, title, chart)
    }

    private fun bar(ctx: Context, title: String, labels: List<String>, values: List<Float>): View {
        val horizontal = labels.size > 6 || labels.any { it.length > 5 }
        if (horizontal) {
            val chart = HorizontalBarChart(ctx).apply {
                layoutParams = LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, dp(ctx, (values.size * 26 + 40).coerceIn(140, 320))
                )
                description.isEnabled = false
                legend.isEnabled = false
                setScaleEnabled(false)
                axisRight.isEnabled = false
                axisLeft.textColor = AXIS
                axisLeft.gridColor = Color.TRANSPARENT
                xAxis.position = XAxis.XAxisPosition.BOTTOM
                xAxis.textColor = AXIS
                xAxis.gridColor = GRID
                xAxis.granularity = 1f
                xAxis.valueFormatter = IndexAxisValueFormatter(labels)
            }
            val entries = values.mapIndexed { i, v -> BarEntry(i.toFloat(), v) }
            chart.data = BarData(BarDataSet(entries, "").apply {
                color = PALETTE[0]
                valueTextSize = 9f
                valueTextColor = Color.parseColor("#455A64")
            })
            chart.invalidate()
            return wrap(ctx, title, chart)
        }
        val chart = BarChart(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(ctx, 190)
            )
            description.isEnabled = false
            legend.isEnabled = false
            setScaleEnabled(false)
            axisRight.isEnabled = false
            axisLeft.textColor = AXIS
            axisLeft.gridColor = GRID
            xAxis.position = XAxis.XAxisPosition.BOTTOM
            xAxis.textColor = AXIS
            xAxis.gridColor = Color.TRANSPARENT
            xAxis.granularity = 1f
            xAxis.valueFormatter = IndexAxisValueFormatter(labels)
        }
        chart.data = BarData(
            values.mapIndexed { i, v -> BarEntry(i.toFloat(), v) }.let { BarDataSet(it, "") }.apply {
                color = PALETTE[0]
                valueTextSize = 9f
                valueTextColor = Color.parseColor("#455A64")
            }
        ).apply { barWidth = 0.55f }
        chart.invalidate()
        return wrap(ctx, title, chart)
    }

    private fun line(ctx: Context, title: String, labels: List<String>, values: List<Float>): View {
        val chart = LineChart(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, dp(ctx, 180)
            )
            description.isEnabled = false
            legend.isEnabled = false
            setScaleEnabled(false)
            axisRight.isEnabled = false
            axisLeft.textColor = AXIS
            axisLeft.gridColor = GRID
            xAxis.position = XAxis.XAxisPosition.BOTTOM
            xAxis.textColor = AXIS
            xAxis.gridColor = Color.TRANSPARENT
            xAxis.granularity = 1f
            xAxis.valueFormatter = IndexAxisValueFormatter(labels)
        }
        chart.data = LineData(LineDataSet(
            values.mapIndexed { i, v -> Entry(i.toFloat(), v) }, ""
        ).apply {
            color = PALETTE[0]
            setCircleColor(PALETTE[0])
            circleRadius = 2.5f
            lineWidth = 1.8f
            setDrawValues(labels.size <= 12)
            valueTextSize = 9f
            valueTextColor = Color.parseColor("#455A64")
        })
        chart.invalidate()
        return wrap(ctx, title, chart)
    }

    private fun wrap(ctx: Context, title: String, chart: View): LinearLayout =
        LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, dp(ctx, 6), 0, dp(ctx, 2))
            addView(TextView(ctx).apply {
                text = title
                textSize = 11f
                gravity = Gravity.START
                setTextColor(Color.parseColor("#455A64"))
                setPadding(0, 0, 0, dp(ctx, 2))
            })
            addView(chart)
        }

    // ── 结构识别 ──

    private fun objects(a: JSONArray): List<JSONObject> {
        val out = ArrayList<JSONObject>()
        for (i in 0 until a.length()) {
            val o = a.optJSONObject(i) ?: continue
            out.add(o)
        }
        return out
    }

    /** 首选「看起来像标签」的字符串字段（name/label/period/code/date…）。 */
    private fun pickLabelKey(rows: List<JSONObject>): String? {
        val first = rows.firstOrNull() ?: return null
        val prefer = listOf("label", "name", "period", "date", "asof", "code", "sector", "title")
        for (p in prefer) {
            if (first.opt(p) is String) return p
        }
        val ks = first.keys().asSequence().toList()
        return ks.firstOrNull { first.opt(it) is String }
    }

    /** 首选「看起来像指标」的数值字段（win/赚/pnl/net/ratio/score/count…）。 */
    private fun pickNumericKey(rows: List<JSONObject>): String? {
        val first = rows.firstOrNull() ?: return null
        val ks = first.keys().asSequence().filter { first.opt(it) is Number }.toList()
        if (ks.isEmpty()) return null
        val prefer = listOf("win%", "win", "pnl%", "net%", "ret%", "score", "ratio", "pl", "close", "n")
        for (p in prefer) if (p in ks) return p
        return ks.first()
    }

    private fun keyLike(it: JSONObject, names: List<String>): String? {
        val ks = it.keys().asSequence().filter { k -> it.opt(k) is Number }.toList()
        for (n in names) {
            ks.firstOrNull { it.equals(n, true) || it.contains(n, true) }?.let { return it }
        }
        return null
    }

    private fun labelOf(o: JSONObject, key: String?): String {
        if (key == null) return ""
        val s = o.optString(key)
        return if (s.length > 8) s.take(8) else s
    }

    private fun dp(ctx: Context, v: Int): Int =
        (v * ctx.resources.displayMetrics.density).toInt()
}
