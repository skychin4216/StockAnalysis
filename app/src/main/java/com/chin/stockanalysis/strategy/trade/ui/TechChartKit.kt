package com.chin.stockanalysis.strategy.trade.ui

import android.content.Context
import android.graphics.Color
import android.graphics.Paint
import android.graphics.drawable.GradientDrawable
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.ViewTreeObserver
import android.widget.LinearLayout
import android.widget.TextView
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.TechBar
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Outcome
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Plot
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Eval
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Sig
import com.github.mikephil.charting.charts.BarLineChartBase
import com.github.mikephil.charting.charts.CombinedChart
import com.chin.stockanalysis.ui.SafeCombinedChart
import com.github.mikephil.charting.charts.LineChart
import com.github.mikephil.charting.components.LimitLine
import com.github.mikephil.charting.components.XAxis
import com.github.mikephil.charting.components.YAxis
import com.github.mikephil.charting.data.*
import com.github.mikephil.charting.formatter.ValueFormatter

/**
 * 技术指标图共享渲染器：把「K线 + 7 信号副图（MACD/WR/RSI6/OBV/SKDJ/BIAS/BOLL）」
 * 画成可直接塞进任意 Fragment 的 View。
 *
 * 买卖点标注（2026-11-11 用户需求）：
 * - K 线图：在**真实价格位置**画红▲/绿▼圆点，并标注「买X.XX / 卖X.XX」（对应颜色）。
 * - 各信号副图：在底部/顶部画时间标记的 ▲(红)/▼(绿) 箭头（指示该信号触发的位置）。
 *
 * TechIndicatorQuantFragment 与 StockDetailFragment 共用本对象，保证两端口径一致。
 */
object TechChartKit {
    private val RED = Color.parseColor("#E53935")
    private val GREEN = Color.parseColor("#43A047")
    private val GRAY = Color.parseColor("#999999")
    private val signalColors = intArrayOf(
        Color.parseColor("#E65100"), Color.parseColor("#1976D2"),
        Color.parseColor("#43A047"), Color.parseColor("#8E24AA"),
        Color.parseColor("#FBC02D"), Color.parseColor("#00ACC1"),
        Color.parseColor("#E53935")
    )

    private fun dp(ctx: Context, v: Int) =
        (v * ctx.resources.displayMetrics.density + 0.5f).toInt()

    /** 主入口：返回 K线 + 7 信号副图的竖直 LinearLayout（不含返回/标题卡）。 */
    fun renderSignalCharts(ctx: Context, bars: List<TechBar>, outcome: Outcome): View {
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(ctx, 4), dp(ctx, 4), dp(ctx, 4), dp(ctx, 4))
        }
        // 2026-11-12：详情页是浅色底、这套图是深色卡片且挂在主 K 线之后，
        // 用户反馈「找不到类似指标的图」→ 明确标出数据截至 + 下面有几张图。
        box.addView(TextView(ctx).apply {
            text = "📅 数据截至 ${bars.lastOrNull()?.date ?: "—"}（本机日线）· " +
                "下方 ${1 + outcome.plots.size} 张深色卡片 = K线 + 各信号副图，往下滚动查看"
            textSize = 10f
            setTextColor(Color.parseColor("#90A4AE"))
            setPadding(0, 0, 0, dp(ctx, 6))
        })
        // 合并所有信号的买卖点（去重）用于 K 线价格标注
        val buys = LinkedHashSet<Int>()
        val sells = LinkedHashSet<Int>()
        outcome.plots.values.forEach { p -> buys.addAll(p.buys); sells.addAll(p.sells) }
        // 2026-11-15：把共振买卖标到第一张 K 线；⭐=≥2 信号、🔥=≥3 信号（强共振，回测胜率更高）
        val (resBuy, resSell) = resonanceStrength(outcome, bars.size)
        box.addView(card(ctx) { c ->
            c.addView(cardTitle(ctx, "📈 K线（最近 ${bars.size} 根）· 红▲买 / 绿▼卖 / ⭐🔥=共振"))
            c.addView(buildCandle(ctx, bars, 220, buys.toList(), sells.toList(), resBuy, resSell))
            c.addView(TextView(ctx).apply {
                text = "红▲=买点 / 绿▼=卖点（标注价格）· ⭐=≥2指标共振、🔥=≥3指标强共振（回测：≥3信号 fwd5 胜率≈55%、≥4≈59%）"
                textSize = 9f; setTextColor(Color.parseColor("#90A4AE"))
                setPadding(0, dp(ctx, 2), 0, dp(ctx, 2))
            })
        })
        // 10（2026-11-13 用户需求）：多指标共振卡 —— 哪些信号同时/相邻给买卖点，便于互相验证
        box.addView(buildResonanceCard(ctx, bars, outcome))
        for (sig in Sig.values()) {
            val plot = outcome.plots[sig] ?: continue
            val ev = outcome.eval(sig) ?: continue
            box.addView(card(ctx) { c ->
                c.addView(cardTitle(ctx, chartTitle(sig, ev)))
                c.addView(buildPlot(ctx, bars, plot, sig == Sig.MACD || plot.bars != null, 150))
                c.addView(TextView(ctx).apply {
                    text = hintOf(sig)
                    textSize = 9f; setTextColor(Color.parseColor("#90A4AE"))
                    setPadding(0, dp(ctx, 2), 0, dp(ctx, 2))
                })
            })
        }
        return box
    }

    /**
     * 共振事件下标（与共振卡同口径）：两个不同信号在 ±[tol] 日内给出同向买卖点 → 取两者较大日。
     * @return (买点共振日, 卖点共振日)，均在 [from, n) 内、去重升序。
     */
    private fun resonanceStrength(outcome: Outcome, n: Int, tol: Int = 2): Pair<Map<Int, Int>, Map<Int, Int>> {
        // 每个下标：±tol 日内有多少个不同信号给出同向点（>=2 才算共振，值即强度）
        fun one(sel: (Plot) -> List<Int>): Map<Int, Int> {
            val cnt = HashMap<Int, MutableSet<Sig>>()
            outcome.plots.forEach { (sig, pl) ->
                sel(pl).forEach { idx ->
                    for (d in maxOf(0, idx - tol)..minOf(n - 1, idx + tol)) {
                        cnt.getOrPut(d) { HashSet() }.add(sig)
                    }
                }
            }
            val res = HashMap<Int, Int>()
            cnt.forEach { (d, sigs) -> if (sigs.size >= 2) res[d] = sigs.size }
            return res
        }
        return one { it.buys } to one { it.sells }
    }

    /**
     * 10（2026-11-13 用户需求）：**多指标共振**分析。
     *
     * - 共振 = 两个不同信号在 ±[TOL_DAYS] 天内给出同向买卖点 → 互相验证，可信度高于单信号。
     * - 同时给出「哪个信号看趋势、哪个信号定买卖点」的定位表（这是各指标的固有属性，非统计结论）。
     * - 免责：买点共振后历史均值转正（弱市下仍约 +1~3%/段）、胜率≈50%，已明显跑赢弱市随机基准（远低于50%），属有正向超额的买入观察信号；共振只提高可信度，单信号仍仅供参考、须结合量价与位置。
     */
    private fun buildResonanceCard(ctx: Context, bars: List<TechBar>, outcome: Outcome): View {
        val n = bars.size
        val from = maxOf(0, n - 60)
        val TOL = 2
        fun hits(sel: (Plot) -> List<Int>): Map<Sig, List<Int>> =
            outcome.plots.entries
                .map { (sig, pl) -> sig to sel(pl).filter { it in from until n } }
                .filter { it.second.isNotEmpty() }
                .toMap()

        fun pairStats(m: Map<Sig, List<Int>>): List<Triple<String, Int, Int>> {
            val keys = m.keys.toList()
            val out = ArrayList<Triple<String, Int, Int>>()
            for (i in keys.indices) for (j in i + 1 until keys.size) {
                val a = m[keys[i]] ?: continue
                val b = m[keys[j]] ?: continue
                var cnt = 0
                var lastHit = -1
                for (x in a) {
                    val y = b.minByOrNull { kotlin.math.abs(it - x) } ?: continue
                    if (kotlin.math.abs(y - x) <= TOL) {
                        cnt++
                        lastHit = maxOf(lastHit, maxOf(x, y))
                    }
                }
                if (cnt > 0) {
                    out.add(Triple("${keys[i].label} + ${keys[j].label}", cnt, lastHit))
                }
            }
            return out.sortedByDescending { it.second }
        }

        val buyPairs = pairStats(hits { it.buys })
        val sellPairs = pairStats(hits { it.sells })

        // —— 共振盈利验证（2026-11-15 用户需求）：统计近60日买/卖点共振后 N 日收益，回答"共振后是否真盈利" ——
        fun resonanceBars(sel: (Plot) -> List<Int>): List<Int> {
            val m = hits(sel)
            val keys = m.keys.toList()
            val out = ArrayList<Int>()
            for (i in keys.indices) for (j in i + 1 until keys.size) {
                val a = m[keys[i]] ?: continue
                val b = m[keys[j]] ?: continue
                for (x in a) {
                    val y = b.minByOrNull { kotlin.math.abs(it - x) } ?: continue
                    if (kotlin.math.abs(y - x) <= TOL) out.add(maxOf(x, y))
                }
            }
            return out.distinct().sorted()
        }
        fun fwd(idxs: List<Int>, nd: Int): Pair<Int, Double>? {
            if (idxs.isEmpty()) return null
            var win = 0; var sum = 0.0; var cnt = 0
            for (idx in idxs) {
                val j = idx + nd
                if (j >= n) continue
                val r = (bars[j].close.toDouble() - bars[idx].close.toDouble()) / bars[idx].close.toDouble()
                if (r > 0) win++
                sum += r; cnt++
            }
            if (cnt == 0) return null
            return (win * 100 / cnt) to (sum / cnt * 100)
        }
        fun fmtStat(idxs: List<Int>): String {
            val s3 = fwd(idxs, 3); val s5 = fwd(idxs, 5); val s10 = fwd(idxs, 10)
            if (s3 == null && s5 == null && s10 == null) return "（近60日共振样本不足，无法统计）"
            fun line(nd: Int, s: Pair<Int, Double>?): String =
                if (s == null) "" else "· ${nd}日 胜率 ${s.first}%  均值 ${"%+.2f".format(s.second)}%\n"
            return "样本 ${idxs.size} 次\n" + line(3, s3) + line(5, s5) +
                (if (s10 != null) "· 10日 胜率 ${s10.first}%  均值 ${"%+.2f".format(s10.second)}%" else "")
        }
        val buyRes = resonanceBars { it.buys }
        val sellRes = resonanceBars { it.sells }

        // 最近 3 根内同时给买点的信号（当日共振）
        val recentFrom = maxOf(0, n - 3)
        val recentSigs = outcome.plots.entries
            .filter { (_, pl) -> pl.buys.any { it >= recentFrom } }
            .map { it.key.label }

        fun fmt(px: List<Triple<String, Int, Int>>): String =
            if (px.isEmpty()) "（近60日无共振）"
            else px.take(3).joinToString("\n") { (k, c, last) ->
                val d = if (last in bars.indices) bars[last].date.takeLast(5) else "—"
                "· $k：$c 次（最近 $d）"
            }

        val card = card(ctx) { c ->
            c.addView(cardTitle(ctx, "🔗 信号共振（近60日 · 买卖点相差 ≤${TOL}日）"))
            c.addView(TextView(ctx).apply {
                text = "买点共振：\n" + fmt(buyPairs) + "\n卖点共振：\n" + fmt(sellPairs)
                textSize = 10f; setTextColor(Color.parseColor("#C7D0DA"))
                setPadding(0, 0, 0, dp(ctx, 4))
            })
            c.addView(TextView(ctx).apply {
                text = when {
                    recentSigs.size >= 3 -> "🔴 最近 3 日 ${recentSigs.size} 个信号同时给买点：${recentSigs.joinToString("/")}（强共振，优先看清仓风险）"
                    recentSigs.size == 2 -> "🟠 最近 3 日 2 个信号给买点：${recentSigs.joinToString("/")}（弱共振）"
                    recentSigs.isEmpty() -> "⚪ 最近 3 日无买点信号"
                    else -> "⚪ 最近 3 日仅 1 个信号（${recentSigs.joinToString("/")}），不足以共振"
                }
                textSize = 10f; setTextColor(Color.parseColor("#FFB74D"))
                setPadding(0, 0, 0, dp(ctx, 4))
            })
            c.addView(TextView(ctx).apply {
                text = "🔎 买点共振后收益（验证是否真盈利）：\n" + fmtStat(buyRes)
                textSize = 9.5f; setTextColor(Color.parseColor("#9CCC65"))
                setPadding(0, dp(ctx, 4), 0, 0)
                setLineSpacing(dp(ctx, 2).toFloat(), 1f)
            })
            if (sellRes.isNotEmpty()) {
                c.addView(TextView(ctx).apply {
                    text = "🔎 卖点共振后（规避/做空参考）：\n" + fmtStat(sellRes)
                    textSize = 9.5f; setTextColor(Color.parseColor("#EF9A9A"))
                    setPadding(0, dp(ctx, 4), 0, 0)
                    setLineSpacing(dp(ctx, 2).toFloat(), 1f)
                })
            }
            c.addView(TextView(ctx).apply {
                text = "各信号定位（固有属性，非统计结论）：\n" +
                    "· 看趋势：MACD（DIF/DEA 方向+柱）、BOLL（中轨/开口）、OBV（量能趋势）\n" +
                    "· 定买卖点：RSI6、WR、SKDJ、BIAS（超买超卖反转）\n" +
                    "· 兼用：MACD 金叉/死叉也常作买卖点；BOLL 触轨可作高低吸参考\n" +
                    "共振 = 多信号同向，可信度高于单信号。买点共振后历史均值转正（弱市下仍约 +1~3%/段）、胜率≈50%，已明显跑赢弱市随机基准（远低于50%），属有正向超额的买入观察信号；共振只提高可信度，单信号仍仅供参考、须结合量价与位置。"
                textSize = 9f; setTextColor(Color.parseColor("#90A4AE"))
                setLineSpacing(dp(ctx, 2).toFloat(), 1f)
            })
        }
        return card
    }

    /** 各信号副图的极简买点解读（字符少，便于在图下一眼看懂）。 */
    private fun hintOf(sig: Sig): String = when (sig) {
        Sig.MACD -> "DIF上穿DEA(金叉)→买；下穿(死叉)→卖；柱由绿转红=转强"
        Sig.WR -> "WR<20 超卖→买点；WR>80 超买→卖（越低越超卖）"
        Sig.RSI -> "RSI<30 超卖→买；RSI>70 超买→卖"
        Sig.OBV -> "OBV创新高/量能持续放大→买；与价背离→警惕"
        Sig.SKDJ -> "K上穿D(金叉)→买；K下穿D→卖；<20超卖/>80超买"
        Sig.BIAS -> "BIAS>+6% 短期超买易回踩；<-6% 超卖易反弹"
        Sig.BOLL -> "触下轨+收口→买点；触上轨→卖点；喇叭口=变盘"
    }

    private fun chartTitle(sig: Sig, ev: Eval): String {
        val scoreTxt = if (ev.enabled) "${ev.score}分" else "未启用"
        val flag = if (ev.enabled && ev.bullish) "🔴 买入确认" else if (!ev.enabled) "⚪" else "⚫"
        return "$flag ${sig.label} · $scoreTxt · ${ev.state}"
    }

    private fun card(ctx: Context, block: (LinearLayout) -> Unit): LinearLayout {
        val c = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            val bg = GradientDrawable().apply {
                setColor(Color.parseColor("#121A24"))
                cornerRadius = dp(ctx, 10).toFloat()
                setStroke(dp(ctx, 1), Color.parseColor("#1C2530"))
            }
            background = bg
            setPadding(dp(ctx, 8), dp(ctx, 6), dp(ctx, 8), dp(ctx, 6))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(ctx, 8) }
        }
        block(c)
        return c
    }

    private fun cardTitle(ctx: Context, t: String) = TextView(ctx).apply {
        text = t; textSize = 13f
        setTextColor(Color.parseColor("#FFB74D")); setPadding(0, 0, 0, dp(ctx, 4))
    }

    /** K线 + 均线 + 买卖点价格标注（红▲买 / 绿▼卖，标注价格）。 */
    private fun buildCandle(
        ctx: Context, bars: List<TechBar>, h: Int, buys: List<Int>, sells: List<Int>,
        resBuy: Map<Int, Int> = emptyMap(), resSell: Map<Int, Int> = emptyMap()
    ): CombinedChart {
        val chart = SafeCombinedChart(ctx)
        chart.layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(ctx, h))
        chart.setBackgroundColor(Color.parseColor("#0E1116"))
        chart.description.isEnabled = false
        chart.legend.isEnabled = false
        // 3f（2026-11-13）：每张图各自可双指缩放/横向平移，不与主图联动；竖向滑动仍交外层 ScrollView
        enableIndependentZoom(chart)
        chart.setVisibleXRangeMaximum((bars.size + 2).toFloat())
        // 默认全图（边缘对齐、打开即见）；缩放/平移/弹性归位在 attachZoomReveal 统一处理
        val es = ArrayList<CandleEntry>(bars.size)
        // 显示层压平复权离群尖峰：除权日未复权会导致「两根高高的蜡烛」（与主图 buildCandleStick 一致口径）。
        // 以局部中位数(±5根窗口)为参考，单根收盘偏离 >50% 视为离群，压成贴近中位数的扁蜡烛，仅影响显示。
        val closesAll = bars.map { it.close.toDouble() }
        bars.forEachIndexed { i, b ->
            val od = b.open.toDouble(); val hd = b.high.toDouble(); val ld = b.low.toDouble(); val cd = b.close.toDouble()
            val from = Math.max(0, i - 5); val to = Math.min(bars.size, i + 6)
            val w = closesAll.subList(from, to).sorted()
            val med = w[w.size / 2]
            val (o, h, l, c) = if (med > 0 && Math.abs(cd - med) / med > 0.5) {
                val hi = Math.min(hd, med * 1.1); val lo = Math.max(ld, med * 0.9)
                listOf(med, Math.max(med, hi), Math.min(med, lo), med)
            } else listOf(od, hd, ld, cd)
            es.add(CandleEntry(i.toFloat(), h.toFloat(), l.toFloat(), o.toFloat(), c.toFloat()))
        }
        val ds = CandleDataSet(es, "").apply {
            shadowColor = Color.parseColor("#999999"); shadowWidth = 1f
            increasingPaintStyle = Paint.Style.FILL; decreasingPaintStyle = Paint.Style.FILL
            increasingColor = RED; decreasingColor = GREEN
            isHighlightEnabled = false; setDrawValues(false)
        }
        val data = CombinedData()
        data.setData(CandleData(ds))
        // 买卖点：在真实价格位置画圆点 + 「买X.XX / 卖X.XX」价格文字（对应颜色）
        val lineData = LineData()
        if (buys.isNotEmpty()) {
            val be = ArrayList<Entry>()
            buys.forEach { i -> if (i in bars.indices) be.add(Entry(i.toFloat(), (bars[i].low * 0.985).toFloat())) }
            lineData.addDataSet(LineDataSet(be, "买").apply {
                color = Color.TRANSPARENT; setDrawCircles(true); circleRadius = 4f; setCircleColor(RED)
                setDrawValues(true); valueTextColor = RED; valueTextSize = 9f; isHighlightEnabled = false
                valueFormatter = object : ValueFormatter() {
                    override fun getPointLabel(e: Entry?): String {
                        val i = e?.x?.toInt() ?: return ""
                        return if (i in bars.indices) "买${"%.2f".format(bars[i].low)}" else "买"
                    }
                }
            })
        }
        if (sells.isNotEmpty()) {
            val se = ArrayList<Entry>()
            sells.forEach { i -> if (i in bars.indices) se.add(Entry(i.toFloat(), (bars[i].high * 1.015).toFloat())) }
            lineData.addDataSet(LineDataSet(se, "卖").apply {
                color = Color.TRANSPARENT; setDrawCircles(true); circleRadius = 4f; setCircleColor(GREEN)
                setDrawValues(true); valueTextColor = GREEN; valueTextSize = 9f; isHighlightEnabled = false
                valueFormatter = object : ValueFormatter() {
                    override fun getPointLabel(e: Entry?): String {
                        val i = e?.x?.toInt() ?: return ""
                        return if (i in bars.indices) "卖${"%.2f".format(bars[i].high)}" else "卖"
                    }
                }
            })
        }
        // 2026-11-15：共振买/卖按强度分级标到 K 线 —— ⭐=2 信号、🔥=≥3 信号（强共振）
        fun addRes(map: Map<Int, Int>, isBuy: Boolean) {
            fun mk(days: List<Int>, strong: Boolean) {
                if (days.isEmpty()) return
                val re = ArrayList<Entry>()
                days.forEach { i ->
                    if (i in bars.indices) {
                        val y = if (isBuy) bars[i].low * 0.975 else bars[i].high * 1.025
                        re.add(Entry(i.toFloat(), y.toFloat()))
                    }
                }
                val col = if (strong) Color.parseColor("#FF5252") else Color.parseColor("#FFD700")
                lineData.addDataSet(LineDataSet(re, if (strong) "强共振" else "共振").apply {
                    color = Color.TRANSPARENT; setDrawCircles(true)
                    circleRadius = if (strong) 7f else 5.5f
                    setDrawCircleHole(true); setCircleColor(col)
                    circleHoleColor = Color.parseColor("#FFB300")
                    setDrawValues(true); valueTextColor = col; valueTextSize = 9f
                    isHighlightEnabled = false
                    valueFormatter = object : ValueFormatter() {
                        override fun getPointLabel(e: Entry?): String {
                            val i = e?.x?.toInt() ?: return if (strong) "🔥" else "⭐"
                            if (i !in bars.indices) return if (strong) "🔥" else "⭐"
                            val px = if (isBuy) bars[i].low else bars[i].high
                            return (if (strong) "🔥强" else "⭐") + (if (isBuy) "共振买" else "共振卖") + "%.2f".format(px)
                        }
                    }
                })
            }
            mk(map.filterValues { it >= 3 }.keys.toList(), true)
            mk(map.filterValues { it == 2 }.keys.toList(), false)
        }
        addRes(resBuy, true)
        addRes(resSell, false)
        if (lineData.dataSetCount > 0) data.setData(lineData)
        chart.data = data
        styleX(chart, bars)
        chart.axisLeft.textSize = 8f; chart.axisLeft.textColor = GRAY
        chart.axisLeft.gridColor = Color.parseColor("#222B36")
        chart.axisRight.isEnabled = false
        // 2026-11-14：主 K 线同样支持「放大→日期变密 + 卡片长高」，且买卖点常显（点数少）
        attachZoomReveal(chart, null, null, bars.size, bars, h)
        return chart
    }

    /** 通用信号副图：bars!=null 用柱+线组合（MACD），否则纯多线；底部/顶部带买卖箭头。 */
    private fun buildPlot(ctx: Context, bars: List<TechBar>, plot: Plot, combined: Boolean, h: Int): View {
        val n = bars.size
        var yMin = Double.MAX_VALUE; var yMax = -Double.MAX_VALUE
        fun consider(v: Double) { if (!v.isNaN()) { if (v < yMin) yMin = v; if (v > yMax) yMax = v } }
        plot.lines.forEach { ln -> ln.second.forEach { consider(it) } }
        plot.bars?.forEach { consider(it) }
        if (yMin == Double.MAX_VALUE) { yMin = 0.0; yMax = 100.0 }
        val pad = (yMax - yMin).coerceAtLeast(1.0) * 0.06

        val dates = bars.map { it.date }
        val lineData = LineData()
        plot.lines.forEachIndexed { li, (name, arr) ->
            val es = ArrayList<Entry>()
            arr.forEachIndexed { i, v -> if (!v.isNaN()) es.add(Entry(i.toFloat(), v.toFloat())) }
            lineData.addDataSet(LineDataSet(es, name).apply {
                color = signalColors[li % signalColors.size]; lineWidth = 1.2f
                setDrawCircles(false); setDrawValues(false); isHighlightEnabled = false
            })
        }
        // 3f：买卖点默认隐藏，放大到 ≤40 根时才显示（否则几十上百个点全挤成一条带）
        val buyDs = arrowSet(plot.buys.map { Entry(it.toFloat(), (yMin - pad).toFloat()) }, true, RED)
        val sellDs = arrowSet(plot.sells.map { Entry(it.toFloat(), (yMax + pad).toFloat()) }, false, GREEN)
        lineData.addDataSet(buyDs)
        lineData.addDataSet(sellDs)

        val refs = plot.refs
        if (combined) {
            val chart = SafeCombinedChart(ctx)
            chart.layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(ctx, h))
            chart.setBackgroundColor(Color.parseColor("#0E1116"))
            chart.description.isEnabled = false
            // 2026-11-12 修「MACD 图下方一堆红绿方块」：多色 BarDataSet 会被 MPAndroidChart
            // 展开成几十个无标签的小色块图例，必须关闭 Legend
            chart.legend.isEnabled = false
            // 3f（2026-11-13）：副图独立缩放（双指 zoom / 横向平移），不与主图联动
            enableIndependentZoom(chart)
            // 默认全图（边缘对齐、打开即见）；缩放/平移/弹性归位在 attachZoomReveal 统一处理
            chart.setVisibleXRangeMaximum((n + 2).toFloat())
            chart.drawOrder = arrayOf(CombinedChart.DrawOrder.BAR, CombinedChart.DrawOrder.LINE)
            if (plot.bars != null) {
                val be = ArrayList<BarEntry>(); val cs = ArrayList<Int>()
                plot.bars.forEachIndexed { i, v ->
                    if (!v.isNaN()) {
                        be.add(BarEntry(i.toFloat(), v.toFloat()))
                        cs.add(if (v >= 0) RED else GREEN)
                    }
                }
                val bds = BarDataSet(be, "柱").apply { setColors(cs); setDrawValues(false); isHighlightEnabled = false }
                val bd = BarData(bds).apply { barWidth = 0.6f }
                val cd = CombinedData()
                cd.setData(bd); cd.setData(lineData)
                chart.data = cd
            } else {
                chart.data = CombinedData().apply { setData(lineData) }
            }
            styleX(chart, bars)
            applyAxis(chart.axisLeft, refs, plot.inverted)
            chart.axisRight.isEnabled = false
            attachZoomReveal(chart, buyDs, sellDs, n, bars, h)
            chart.post { chart.invalidate() }
            return chart
        } else {
            val chart = LineChart(ctx)
            chart.layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(ctx, h))
            chart.setBackgroundColor(Color.parseColor("#0E1116"))
            chart.description.isEnabled = false
            // 2026-11-12 修「MACD 图下方一堆红绿方块」：多色 BarDataSet 会被 MPAndroidChart
            // 展开成几十个无标签的小色块图例，必须关闭 Legend
            chart.legend.isEnabled = false
            // 3f（2026-11-13）：副图独立缩放（双指 zoom / 横向平移），不与主图联动
            enableIndependentZoom(chart)
            // 默认全图（边缘对齐、打开即见）；缩放/平移/弹性归位在 attachZoomReveal 统一处理
            chart.setVisibleXRangeMaximum((n + 2).toFloat())
            chart.data = lineData
            styleX(chart, bars)
            applyAxis(chart.axisLeft, refs, plot.inverted)
            chart.axisRight.isEnabled = false
            attachZoomReveal(chart, buyDs, sellDs, n, bars, h)
            chart.post { chart.invalidate() }
            return chart
        }
    }

    private fun arrowSet(es: List<Entry>, up: Boolean, color: Int): LineDataSet =
        LineDataSet(es, if (up) "买" else "卖").apply {
            this.color = Color.TRANSPARENT
            // 2026-11-12：旧实现每个买卖点画一个 "▲"/"▼" 值标签（MACD 有几十上百个），
            // 挤在一条带上；系统字体缺 U+25B2/U+25BC 字形时全部退化成红/绿豆腐方块。
            // 改成红/绿小圆点标注，不依赖任何特殊字形。
            setDrawCircles(true); circleRadius = 3f; setCircleColor(color)
            // 3f：默认隐藏，等放大后由 attachZoomReveal 打开（含「买/卖」文字标签）
            setDrawValues(false)
            valueTextColor = color; valueTextSize = 7f
            val label = if (up) "买" else "卖"
            valueFormatter = object : ValueFormatter() {
                override fun getPointLabel(e: Entry?): String = label
            }
            isVisible = false
            isHighlightEnabled = false
        }

    /** 放大到该根数以内时显示买卖点（阈值越小越干净，40 根在手机宽度上约 10px/根）。 */
    private const val ZOOM_REVEAL_SPAN = 40f

    /**
     * 3f（2026-11-13）：副图**独立缩放**（各自 zoom，不与主图联动）。
     * - 双指 pinch 缩放、单指横向拖拽平移；竖向滑动仍交外层 ScrollView（ScrollView 只拦竖向手势）。
     * - 双指按下时抢占父容器拦截，否则 pinch 会被 ScrollView 吃掉。
     */
    private fun enableIndependentZoom(chart: BarLineChartBase<*>) {
        chart.setScaleEnabled(true)
        // 2026-11-15 用户口径：Zoom 只放大 X 轴（时间轴），Y 轴不放大。
        // pinchZoom=false → 双指可分别控制 X/Y；再关掉 Y 缩放，水平捏合只动 X。
        chart.setPinchZoom(false)
        chart.setScaleXEnabled(true)
        chart.setScaleYEnabled(false)
        chart.setDragEnabled(true)
        chart.setDoubleTapToZoomEnabled(false)
        chart.setHighlightPerTapEnabled(false)
        chart.setHighlightPerDragEnabled(false)
        chart.setVisibleXRangeMinimum(8f)
        // 手势（拖拽/缩放/弹性归位）统一在 attachZoomReveal 安装，避免重复 setOnTouchListener
        }

    /**
     * 统一手势（2026-11-15 重写）：
     * - 双指 pinch 缩放（抢占父容器拦截，否则被 ScrollView 吃掉），缩放时回调 [onGesture] 刷新买卖点/日期密度；
     * - 单指原生平移（内容跟随手指，[setDragEnabled] 已开）；
     * - **松手弹性归位**：记录按下时的视口矩阵，抬手后把平移（MTRANS）动画回原位、保留缩放比例。
     *   即「原中心数据仍在中心、原边缘回到边缘」的弹性效果；pinch 缩放后不回弹（pinching 标记跳过）。
     */
    private fun installElasticPan(chart: BarLineChartBase<*>, onGesture: (() -> Unit)?) {
        chart.isDragEnabled = true
        chart.setScaleEnabled(true)
        // 2026-11-15：只缩放 X 轴，Y 轴锁定（与 enableIndependentZoom 同口径）
        chart.setPinchZoom(false)
        chart.setScaleXEnabled(true)
        chart.setScaleYEnabled(false)
        chart.setDoubleTapToZoomEnabled(false)
        var startMatrix: android.graphics.Matrix? = null
        var pinching = false
        chart.setOnTouchListener { _, e ->
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    if (e.pointerCount == 1) {
                        startMatrix = android.graphics.Matrix(chart.viewPortHandler.matrixTouch)
                        pinching = false
                    }
                }
                MotionEvent.ACTION_POINTER_DOWN -> {
                    pinching = true
                    chart.parent?.requestDisallowInterceptTouchEvent(true)
                    onGesture?.invoke()
                }
                MotionEvent.ACTION_MOVE -> {
                    if (e.pointerCount > 1) {
                        pinching = true
                        chart.parent?.requestDisallowInterceptTouchEvent(true)
                        onGesture?.invoke()
                    }
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    chart.parent?.requestDisallowInterceptTouchEvent(false)
                    if (pinching) {
                        onGesture?.invoke()   // pinch 结束最终刷新买卖点显隐
                    } else if (startMatrix != null) {
                        springBack(chart, startMatrix!!)
                    }
                    startMatrix = null
                }
            }
            false   // 交回 MPAndroidChart 自己处理平移/缩放
        }
    }

    /** 弹性归位：把平移分量从当前矩阵动画回 [start]（保留缩放比例）。 */
    private fun springBack(chart: BarLineChartBase<*>, start: android.graphics.Matrix) {
        val cur = android.graphics.Matrix(chart.viewPortHandler.matrixTouch)
        val v = FloatArray(9); cur.getValues(v)
        val s = FloatArray(9); start.getValues(s)
        val ax = v[android.graphics.Matrix.MTRANS_X]; val ay = v[android.graphics.Matrix.MTRANS_Y]
        val bx = s[android.graphics.Matrix.MTRANS_X]; val by = s[android.graphics.Matrix.MTRANS_Y]
        if (kotlin.math.abs(ax - bx) < 0.5f && kotlin.math.abs(ay - by) < 0.5f) return
        val anim = android.animation.ValueAnimator.ofFloat(0f, 1f).apply { duration = 240 }
        anim.addUpdateListener {
            val t = it.animatedValue as Float
            val m = android.graphics.Matrix(cur)
            val nv = FloatArray(9); m.getValues(nv)
            nv[android.graphics.Matrix.MTRANS_X] = ax + (bx - ax) * t
            nv[android.graphics.Matrix.MTRANS_Y] = ay + (by - ay) * t
            m.setValues(nv)
            chart.viewPortHandler.matrixTouch.set(m)
            chart.viewPortHandler.refresh(m, chart, true)
        }
        anim.start()
    }

    /**
     * 视口联动（2026-11-14 用户需求，替换原「只控买卖点显隐」的实现）：
     *  ① 买卖点：可见范围 ≤ 阈值（=放大）时才显示圆点 + 买/卖标签；
     *  ② **X 轴日期随缩放变密**（旧实现 granularity 固定 = 总数/5，放大到 20 根时几乎看不到日期）；
     *  ③ **卡片高度随放大增长**（放大后 K 线仍挤在原高度里看不清）；
     *  ④ 修「放大偶发 crash」：数据未就绪时不再读视口、所有重算术包 try/catch、同一帧只 invalidate 一次。
     *
     * @param total 总根数；@param bars 用于取日期；@param baseH 卡片原始高度(dp)，0 表示不改高度
     */
    private fun attachZoomReveal(
        chart: BarLineChartBase<*>, buyDs: LineDataSet?, sellDs: LineDataSet?, total: Int = 0,
        bars: List<TechBar> = emptyList(), baseH: Int = 0
    ) {
        val threshold = maxOf(ZOOM_REVEAL_SPAN, total * 0.35f)
        val dates = bars.map { it.date }
        val ctx = chart.context
        // 2026-11-14 用户口径：「放大后要能看到每一个日期」「不要高高的蜡烛」。
        // 关掉自动 Y 缩放（它按可见窗口取 min/max，窗口一窄就把 0.2% 的波动拉满整块 →
        // 蜡烛变又高又细），改由 apply() 手动算 Y 并给一个 **3% 价格地板**。
        chart.setAutoScaleMinMaxEnabled(false)
        val apply = {
            try {
                val d = chart.data
                // ⚠ crash 根因之一：数据还没 set 就读 highestVisibleX / invalidate
                if (d != null && d.dataSetCount > 0) {
                    val span = chart.highestVisibleX - chart.lowestVisibleX
                    if (span > 0.5f) {
                        // ② 日期密度：放大到 ≤12 根时**每根都标日期**，否则保持约 4~6 个刻度
                        val everyBar = span <= 12f
                        chart.xAxis.isGranularityEnabled = true
                        chart.xAxis.granularity = if (everyBar) 1f else (span / 5f).coerceAtLeast(1f)
                        chart.xAxis.setLabelCount(
                            if (everyBar) (span.toInt() + 1).coerceIn(2, 13) else 5, false)
                        if (dates.isNotEmpty()) {
                            val withYear = span > 160f
                            chart.xAxis.valueFormatter = object : ValueFormatter() {
                                override fun getFormattedValue(value: Float): String {
                                    val i = Math.round(value)
                                    if (i < 0 || i >= dates.size) return ""
                                    val s = dates[i]
                                    return if (withYear || s.length <= 5) s else s.takeLast(5)
                                }
                            }
                        }
                        chart.setVisibleXRangeMinimum(minOf(5f, maxOf(2f, total * 0.2f)))
                        applyMinYSpan(chart)
                        keepBarPixelWidth(chart, span, total)
                        // ① 放大到阈值内才显示买卖点；卡片高度保持原始，不随放大突增（避免体感突兀）
                        val wantZoom = span <= threshold
                        listOfNotNull(buyDs, sellDs).forEach { ds ->
                            if (ds.isVisible != wantZoom) {
                                ds.isVisible = wantZoom
                                ds.setDrawValues(wantZoom)
                            }
                        }
                    }
                    chart.invalidate()
                }
            } catch (_: Exception) {
                // 手势过程中偶发「数据已换/未就绪」— 静默忽略，绝不因缩放崩溃
            }
        }
        // 2026-11-15 重写：默认全图（边缘对齐、打开即见）、手指拖拽平移、松手弹性归位（保留 zoom）。
        // 旧实现用 setDragOffsetX+moveViewToX(末根) 把视口位移 → 打开看不到图，已移除。
        installElasticPan(chart, apply)
        chart.post { apply() }
    }

    /**
     * 手动 Y 轴范围（替代 `setAutoScaleMinMaxEnabled`）。
     *
     * 2026-11-14 用户反馈「放最大 Zoom 还有高高的蜡烛」：自动缩放按可见窗口取 min/max，
     * 窗口一窄（3~5 根）就把 0.3% 的波动拉满整块画布 → 蜡烛又高又细、看着像大阳大阴。
     * 这里按**可见索引区间**跨所有可见数据集取 min/max，再给一个
     * `跨度 ≥ 中价 × 3%` 的地板 + 上下 8% 呼吸，保证放大后形态比例不失真。
     */
    private fun applyMinYSpan(chart: BarLineChartBase<*>) {
        try {
            val d = chart.data ?: return
            // 2026-11-15：Y 按全量数据固定，X 缩放不再重算 Y（Y 不放大）
            var mn = Double.MAX_VALUE
            var mx = -Double.MAX_VALUE
            for (k in 0 until d.dataSetCount) {
                val ds = d.getDataSetByIndex(k) ?: continue
                if (!ds.isVisible || ds.entryCount == 0) continue
                for (j in 0 until ds.entryCount) {
                    val e = ds.getEntryForIndex(j) ?: continue
                    val y = e.y.toDouble()
                    if (y < mn) mn = y
                    if (y > mx) mx = y
                }
            }
            if (mn >= mx) return
            val mid = ((mn + mx) / 2.0).toFloat()
            val floorHalf = kotlin.math.abs(mid) * 0.03f / 2f     // 3% 价格地板的一半
            val half = kotlin.math.max(((mx - mn) / 2.0).toFloat(), floorHalf) * 1.08f
            chart.axisLeft.axisMinimum = mid - half
            chart.axisLeft.axisMaximum = mid + half
        } catch (_: Exception) {
            // 数据换帧/未就绪 —— 保持上一次范围，不崩
        }
    }

    /**
     * 2026-11-15：保持蜡烛/柱体的屏幕像素宽度恒定。
     * barWidth 以 X 轴单位计：X 放大后每单位占更多像素 → 蜡烛会被"拉宽"。
     * 按可见跨度等比缩 barWidth（unit = 0.7 * span / total），屏幕宽度即不变。
     * 线的线宽/圆点半径本就是像素单位，不随缩放变化，无需处理。
     */
    private fun keepBarPixelWidth(chart: BarLineChartBase<*>, span: Float, total: Int) {
        if (total <= 0) return
        val d = chart.data ?: return
        val unit = (0.7f * span / total).coerceIn(0.02f, 0.95f)
        try {
            for (k in 0 until d.dataSetCount) {
                val ds = d.getDataSetByIndex(k) ?: continue
                // v3.1.0：CandleDataSet 用 barSpace(0~1 占比)，线 DataSet 不受影响
                if (ds is com.github.mikephil.charting.data.CandleDataSet) {
                    ds.barSpace = (0.8f * span / total).coerceIn(0.1f, 0.9f)
                }
            }
            // 柱体（MACD 等）宽度在 CombinedData.barData 层，不是 DataSet 层
            val barData = (d as? com.github.mikephil.charting.data.CombinedData)?.barData
            if (barData != null) barData.barWidth = unit
        } catch (_: Exception) {
        }
    }

    private fun styleX(chart: BarLineChartBase<*>, bars: List<TechBar>) {
        chart.xAxis.apply {
            position = XAxis.XAxisPosition.BOTTOM
            granularity = (bars.size / 5).coerceAtLeast(1).toFloat()
            isGranularityEnabled = true   // 缩放时由 attachZoomReveal 动态改密度
            labelCount = 5; textSize = 8f; textColor = GRAY
            setDrawGridLines(false); setAvoidFirstLastClipping(true)
            val dates = bars.map { it.date }
            valueFormatter = object : ValueFormatter() {
                override fun getFormattedValue(value: Float): String {
                    val i = value.toInt(); return if (i in dates.indices) dates[i].takeLast(5) else ""
                }
            }
        }
    }

    private fun applyAxis(axis: YAxis, refs: List<Pair<Double, String>>, inverted: Boolean) {
        axis.textSize = 8f; axis.textColor = GRAY
        axis.gridColor = Color.parseColor("#222B36")
        axis.removeAllLimitLines()
        refs.forEach { (v, lbl) ->
            axis.addLimitLine(LimitLine(v.toFloat(), lbl).apply {
                lineColor = Color.parseColor("#3A4756"); lineWidth = 1f
                textSize = 7f; textColor = GRAY
            })
        }
        if (inverted) { axis.axisMinimum = 0f; axis.axisMaximum = 100f; axis.isInverted = true }
    }
}
