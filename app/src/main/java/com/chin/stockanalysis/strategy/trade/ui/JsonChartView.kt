package com.chin.stockanalysis.strategy.trade.ui

import android.content.Context
import android.graphics.Color
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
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
import kotlin.math.abs

/**
 * 「远程 → 下载」结果自动图表化（2026-10-31 用户口径：**不加按钮，下载完直接用图显示**）。
 *
 * 2026-11-08 用户口径重写（原来「一张图塞 60 个名称 + 只挑一个数值列」看不懂、刻度太挤）：
 * - **一指标一张图**：表格里每个数值列各出一张图，最多 4 张，每张只取前 12 行；
 * - **一图一刻度**：Y 轴按该列自身 min/max 自适应，不再被别的列量纲拉爆；
 * - **坐标轴说明**：每张图下方写明 X=什么、Y=什么（含数值范围与单位）；
 * - **单图独立滚动**：每张图自带横向 + 纵向滚动容器，弹窗整体不再被宽表撑宽，
 *   不用为了看一张图把整个页面左右拖。
 *
 * 结构识别保持通用，不绑死文件名：
 * 1) `by_period` / `by_account` → 分组柱（赚率·合格）+ 折线（盈亏比）；
 * 2) `items.*.{header,rows}` / `sections[]` 型表格 → 按数值列拆图；
 * 3) 顶层任意对象数组 → 文本字段当 X 轴、首选数值字段当 Y 轴；
 * 4) 只有顶层数值字段 → 柱状图。
 */
object JsonChartView {

    private const val MAX_POINTS = 60
    private const val MAX_TABLE_POINTS = 12
    private const val MAX_TABLE_CHARTS = 4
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

        // ①.5 header/rows 型表格（复盘包 / push_bundle）按数值列拆成多张图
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
            out.add(bar(ctx, "字段值", nums, nums.map { root.optDouble(it, 0.0).toFloat() }))
        }
        return out
    }

    /**
     * 表格型 JSON：**每个数值列一张图、每张图自己的刻度**。
     * X 轴固定 = 每行第 0 列（推送表即「名称」），Y 轴 = 该数值列。
     * 一次最多 [MAX_TABLE_CHARTS] 张、每张最多 [MAX_TABLE_POINTS] 行，
     * 避免 60 个股票名挤在一根轴上要来回拖。
     */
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
            val numericCols = (1 until headers.size)
                .filter { c -> rows.count { numOf(it.getOrNull(c)) != null } >= 2 }
                .take(MAX_TABLE_CHARTS)
            val shown = rows.take(MAX_TABLE_POINTS)
            for (c in numericCols) {
                val labels = shown.map { (it.getOrNull(0) ?: "").take(6) }
                val values = shown.map { numOf(it.getOrNull(c)) ?: 0f }
                val extra = if (rows.size > shown.size) "（前 ${shown.size}/${rows.size} 行）" else ""
                out.add(bar(ctx, "$title · ${headers[c]}$extra", labels, values))
            }
        }
        return out
    }

    private fun numOf(s: String?): Float? = s?.replace("%", "")
        ?.replace("+", "")?.replace(",", "")?.trim()?.toFloatOrNull()

    /** 每张图的固定画布宽度：至少屏宽，点多时按点数展开（图内横向滚动）。 */
    private fun chartWidth(ctx: Context, n: Int): Int =
        maxOf(ctx.resources.displayMetrics.widthPixels - dp(ctx, 32), n * dp(ctx, 46))

    /** 单列自身刻度：min/max 各留 15% 余量，负值列不强制从 0 起。 */
    private fun yBounds(values: List<Float>): Pair<Float, Float> {
        val mn = values.minOrNull() ?: 0f
        val mx = values.maxOrNull() ?: 1f
        val pad = ((mx - mn).coerceAtLeast(abs(mx) * 0.05f + 0.01f)) * 0.15f
        return (mn - pad) to (mx + pad)
    }

    private fun axisNote(title: String, labels: List<String>, values: List<Float>): String {
        val (lo, hi) = yBounds(values)
        return "X＝名称（每行一只，共 ${labels.size} 行，按表顺序）　" +
            "Y＝${title.substringAfterLast("·").trim()}（%.2f ~ %.2f）".format(lo, hi)
    }

    // ── 图 ──

    private fun groupedBar(
        ctx: Context, title: String, labels: List<String>, sets: List<Pair<String, FloatArray>>
    ): View {
        val lbl = labels
        val chart = BarChart(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(chartWidth(ctx, labels.size), dp(ctx, 190))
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
            xAxis.valueFormatter = IndexAxisValueFormatter(lbl)
            xAxis.setLabelCount(lbl.size.coerceAtMost(10), false)
        }
        val all = sets.flatMap { it.second.toList() }
        val (lo0, hi0) = yBounds(all)
        // 同 bar()：柱图必须含 0 基线，否则柱子高度与 Y 轴数值不对应
        val lo = minOf(0f, lo0)
        val hi = maxOf(0f, hi0).let { if (it == lo) lo + 1f else it }
        chart.axisLeft.axisMinimum = lo
        chart.axisLeft.axisMaximum = hi
        val dataSets = sets.mapIndexed { i, (name, vals) ->
            BarDataSet(vals.mapIndexed { idx, v -> BarEntry(idx.toFloat(), v) }, name).apply {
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
        return wrap(ctx, title, chart, "X＝${labels.size} 个分组　Y＝百分比 / 盈亏比（%.2f ~ %.2f）".format(lo, hi))
    }

    private fun bar(ctx: Context, title: String, labels: List<String>, values: List<Float>): View {
        val note = axisNote(title, labels, values)
        // 2026-12-08 修「柱子高度与 Y 轴数值不对应」：柱状图默认从 0 基线生长，
        // 而 yBounds() 只给数据 min/max（可能全为正、或全为负），轴底线不在 0 上 →
        // 柱子看起来「被截断/比例错」。柱图强制把 0 纳入范围。
        val (lo0, hi0) = yBounds(values)
        val lo = minOf(0f, lo0)
        val hi = maxOf(0f, hi0).let { if (it == lo) lo + 1f else it }
        // X 轴标签数与数据条数必须一致（label 少/多都会错位映射）
        val lbl = when {
            labels.size == values.size -> labels
            labels.size > values.size -> labels.take(values.size)
            else -> labels + List(values.size - labels.size) { "" }
        }
        val w = chartWidth(ctx, labels.size)
        val horizontal = labels.size > 6 || labels.any { it.length > 5 }
        if (horizontal) {
            val chart = HorizontalBarChart(ctx).apply {
                layoutParams = LinearLayout.LayoutParams(
                    w, dp(ctx, (values.size * 26 + 40).coerceIn(140, 320))
                )
                description.isEnabled = false
                legend.isEnabled = false
                setScaleEnabled(false)
                axisRight.isEnabled = false
                axisLeft.textColor = AXIS
                axisLeft.gridColor = Color.TRANSPARENT
                axisLeft.axisMinimum = lo
                axisLeft.axisMaximum = hi
                xAxis.position = XAxis.XAxisPosition.BOTTOM
                xAxis.textColor = AXIS
                xAxis.gridColor = GRID
                xAxis.granularity = 1f
                xAxis.valueFormatter = IndexAxisValueFormatter(lbl)
                xAxis.setLabelCount(lbl.size.coerceAtMost(10), false)
            }
            val entries = values.mapIndexed { i, v -> BarEntry(i.toFloat(), v) }
            chart.data = BarData(BarDataSet(entries, "").apply {
                color = PALETTE[0]
                valueTextSize = 9f
                valueTextColor = Color.parseColor("#455A64")
            })
            chart.invalidate()
            return wrap(ctx, title, chart, note)
        }
        val chart = BarChart(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(w, dp(ctx, 190))
            description.isEnabled = false
            legend.isEnabled = false
            setScaleEnabled(false)
            axisRight.isEnabled = false
            axisLeft.textColor = AXIS
            axisLeft.gridColor = GRID
            axisLeft.axisMinimum = lo
            axisLeft.axisMaximum = hi
            xAxis.position = XAxis.XAxisPosition.BOTTOM
            xAxis.textColor = AXIS
            xAxis.gridColor = Color.TRANSPARENT
            xAxis.granularity = 1f
            xAxis.valueFormatter = IndexAxisValueFormatter(lbl)
            xAxis.setLabelCount(lbl.size.coerceAtMost(10), false)
        }
        chart.data = BarData(
            values.mapIndexed { i, v -> BarEntry(i.toFloat(), v) }.let { BarDataSet(it, "") }.apply {
                color = PALETTE[0]
                valueTextSize = 9f
                valueTextColor = Color.parseColor("#455A64")
            }
        ).apply { barWidth = 0.55f }
        chart.invalidate()
        return wrap(ctx, title, chart, note)
    }

    private fun line(ctx: Context, title: String, labels: List<String>, values: List<Float>): View {
        val (lo, hi) = yBounds(values)
        val lbl = labels.take(values.size)
        val chart = LineChart(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(chartWidth(ctx, labels.size), dp(ctx, 180))
            description.isEnabled = false
            legend.isEnabled = false
            setScaleEnabled(false)
            axisRight.isEnabled = false
            axisLeft.textColor = AXIS
            axisLeft.gridColor = GRID
            axisLeft.axisMinimum = lo
            axisLeft.axisMaximum = hi
            xAxis.position = XAxis.XAxisPosition.BOTTOM
            xAxis.textColor = AXIS
            xAxis.gridColor = Color.TRANSPARENT
            xAxis.granularity = 1f
            xAxis.valueFormatter = IndexAxisValueFormatter(lbl)
            xAxis.setLabelCount(lbl.size.coerceAtMost(10), false)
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
        return wrap(ctx, title, chart, axisNote(title, labels, values))
    }

    /** 每张图**自带**横向 + 纵向滚动，宽度恒等于屏宽，不再把整个弹窗撑宽。 */
    private fun wrap(ctx: Context, title: String, chart: View, note: String): LinearLayout =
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
            addView(TextView(ctx).apply {
                text = note
                textSize = 9.5f
                setTextColor(Color.parseColor("#78909C"))
                setPadding(0, 0, 0, dp(ctx, 3))
            })
            val hsv = HorizontalScrollView(ctx).apply {
                isHorizontalScrollBarEnabled = true
                isScrollbarFadingEnabled = false
                isFillViewport = false
            }
            hsv.addView(chart, FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ))
            // 2026-11-10 真机修复：原来外层再套 ScrollView 且固定 230dp，
            // 190dp 的图表被塞进 230dp 空白盒，视觉上「一大片白 + 极小的图」。
            // 图表本身自带横向滚动即可，高度按内容自适应。
            addView(hsv, LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ))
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
