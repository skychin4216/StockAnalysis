package com.chin.stockanalysis.ui

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import com.github.mikephil.charting.charts.CombinedChart
import com.github.mikephil.charting.data.Entry
import com.github.mikephil.charting.data.LineDataSet

/**
 * MPAndroidChart 已知缺陷：CombinedChart 缩放到极小时，可见区间索引会反转 (to<from)，
 * LineChartRenderer.drawValues -> generateTransformedValuesLine 内部 new float[(to-from)*2]
 * 得到负长度抛 NegativeArraySizeException 使整页闪退。
 *
 * 2026-11-18 加固：连续 [HEAL_AFTER] 帧异常才自愈，且加 2 秒冷却 + 极轻微 zoom(0.97)，
 * 保留用户缩放（旧版每 3 帧 zoom(0.85) 会反复缩小导致「zoom 自动退出」）；仅在 scale≈1 时不动。
 *
 * 同时承载「共振圈价格文字」（2026-11-16 用户需求）：MPAndroidChart 的 LineDataSet value
 * 机制在 CombinedChart 不渲染，改为 super.onDraw 之后手动把价格画在**圈下方**。
 */
class SafeCombinedChart @JvmOverloads constructor(context: Context) : CombinedChart(context) {
    private var badFrames = 0
    private var healing = false
    /** 2026-11-18：自愈冷却 + 累计封顶——避免异常反复触发 zoom 把用户缩放一路缩回全图。 */
    private var lastHealMs = 0L
    private var healCount = 0

    /** true = 在「共振」LineDataSet 的圆点下方绘制价格文字。 */
    var drawResonancePrices = false
    /** 2026-11-18：true = 每根 K 线柱顶标 high、柱底标 low（放大到可见根数 ≤ [barPriceMaxVisible] 才画，避免全图糊成一片）。 */
    var drawBarPrices = false
    var barPriceMaxVisible = 30
    /**
     * 2026-12-09：共振圈价格文字的可读跨度上限。
     * 详情页 K 线窗口改为 250 根（≈1 年）后，全图状态下几十个价格文字叠在一起糊成一片，
     * 故与柱顶/柱底价同口径——只在放大到可见 ≤ 该根数时才写价格文字；圈本身始终画。
     */
    var resPriceMaxVisible = 90
    /** 买点 Entry.y = low*buyDiv，卖点 Entry.y = high*sellDiv（用于反推真实价）。 */
    var buyDiv = 0.988f   // 2026-11-26：圈偏移1.2%(原2.8%)，放大后不易被Y轴裁掉
    var sellDiv = 1.012f

    private val pricePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#E0E0E0")
        textSize = 22f
        textAlign = Paint.Align.CENTER
    }
    // 2026-11-26 P1修：手绘圈的Paint复用，避免onDraw每帧new导致GC卡顿
    private val circleFillPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    private val circleHolePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.WHITE; style = Paint.Style.FILL
    }

    init {
        // 2026-12-01：首末 K 线柱贴边被裁，补 4dp 左右留白兜底，
        // 避免最后一根蜡烛右半被绘图区右边界切掉。
        val pad = resources.displayMetrics.density * 4f
        setExtraLeftOffset(pad)
        setExtraRightOffset(pad)
    }

    /**
     * 2026-11-26 决定性修复：共振圈改由本类手绘。
     * 根因：MPAndroidChart CombinedChart 对 color=TRANSPARENT/极低alpha的 LineDataSet
     * 会跳过整个DataSet(含setDrawCircles的circle) → 放大后圈消失。
     * 手绘只依赖坐标变换与视口判断，不受DataSet渲染策略影响。
     */
    private fun drawResCircles(canvas: Canvas) {
        val d = data as? com.github.mikephil.charting.data.CombinedData ?: return
        val lineData = d.lineData ?: return
        for (ds in lineData.dataSets) {
            if (ds !is LineDataSet) continue
            val label = ds.label ?: ""
            if (!label.contains("共振")) continue
            val isBuy = label.contains("买")
            val level = when {
                label.contains("4") -> 4
                label.contains("3") -> 3
                else -> 2
            }
            val radius = (if (level >= 4) 7f else if (level == 3) 5f else 3.5f) *
                resources.displayMetrics.density
            val trans = getTransformer(ds.axisDependency)
            val pts = FloatArray(2)
            circleFillPaint.color = if (isBuy) Color.parseColor("#E53935") else Color.parseColor("#2E7D32")
            val paint = circleFillPaint
            val hole = circleHolePaint
            for (i in 0 until ds.entryCount) {
                val e = ds.getEntryForIndex(i) ?: continue
                pts[0] = e.x; pts[1] = e.y
                trans.pointValuesToPixel(pts)
                val x = pts[0]; val y = pts[1]
                // 2026-12-06 修复：放大到最右侧时，末根 K 线的共振圈圆心恰在可视边界，
                // 旧逻辑 x > width-offsetRight+radius 直接 continue → 最后几个交易日的买卖共振圈消失。
                // 改为：只跳过完全离屏的点；边缘点夹进可视区，保证末根共振标记可见。
                val left = viewPortHandler.offsetLeft() + radius
                val right = width - viewPortHandler.offsetRight() - radius
                if (x < left - radius * 3f || x > right + radius * 3f) continue
                val top = viewPortHandler.offsetTop() + radius
                val bot = height - viewPortHandler.offsetBottom() - radius
                if (y < top - radius * 3f || y > bot + radius * 3f) continue
                val cx = x.coerceIn(left, right)
                val cy = y.coerceIn(top, bot)
                canvas.drawCircle(cx, cy, radius, paint)
                canvas.drawCircle(cx, cy, radius * 0.32f, hole)
            }
        }
    }

    override fun onDraw(canvas: Canvas) {
        try {
            super.onDraw(canvas)
            badFrames = 0
            if (drawBarPrices) drawBarHighLow(canvas)
            if (drawResonancePrices) {
                drawResCircles(canvas)   // 2026-11-26：手动画圈，不依赖DataSet渲染
                drawResPrices(canvas)
            }
        } catch (_: Exception) {
            // 2026-11-19 修「共振K线偶发闪退」：MPAndroidChart 在极端缩放/数据换帧时会抛
            // NegativeArraySizeException / IndexOutOfBounds / IllegalArgumentException 等多种异常，
            // 旧版只捕获 NegativeArraySizeException，其余直接冒泡导致 App 退出。统一兜底。
            badFrames++
            val now = android.os.SystemClock.elapsedRealtime()
            // 保留 2 秒冷却，避免连续异常帧反复 zoom（旧版每 3 帧 zoom(0.85) 会缩回全图）。
            // 取消 healCount<3 的硬上限：偶发异常若在冷却后仍复现，必须能继续自愈，否则必然闪退。
            if (badFrames >= HEAL_AFTER && !healing && now - lastHealMs > 2000L) {
                healing = true
                lastHealMs = now
                healCount++
                post {
                    try {
                        val v = FloatArray(9); viewPortHandler.matrixTouch.getValues(v)
                        val scaleX = v[0]; val transX = v[2]
                        // 参考东方财富/同花顺的稳定视口：异常源于缩放过度导致可见索引 to<from 反转。
                        // 只要 scaleX 异常（<1 或 NaN/Inf）或平移失控，就把 X 视口复位到全量安全范围；
                        // 正常缩放（scaleX 在 1.02~8、平移有限）只做极轻微回退，保留用户视角。
                        val badScale = !scaleX.isFinite() || scaleX < 1f
                        if (badScale) {
                            runCatching { fitScreen() }   // 复位到全量安全视口（MPAndroidChart 无 zoomReset API）
                        } else if (scaleX > 1.02f) {
                            runCatching { zoom(0.97f, 1f, width / 2f, height / 2f) }
                        }
                        // transX 越界平移同样复位
                        if (!transX.isFinite()) runCatching { fitScreen() }
                    } catch (_: Exception) {}
                    badFrames = 0
                    healing = false
                    invalidate()
                }
            }
        }
    }

    /**
     * 2026-11-18：每根 K 线柱顶标 high、柱底标 low（用户要看真实价格位置）。
     * 只在放大到可见根数 ≤ barPriceMaxVisible 时画——全图80根全标会糊成一片、看不清。
     */
    private fun drawBarHighLow(canvas: Canvas) {
        val cd = data as? com.github.mikephil.charting.data.CombinedData ?: return
        val candle = cd.candleData ?: return
        val ds = candle.getDataSetByIndex(0) as? com.github.mikephil.charting.data.CandleDataSet ?: return
        val visible = highestVisibleX - lowestVisibleX
        if (visible > barPriceMaxVisible || visible <= 0) return
        val trans = getTransformer(ds.axisDependency)
        val phase = animator.phaseY
        val pts = FloatArray(2)
        val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            textSize = 20f; textAlign = Paint.Align.CENTER
        }
        val from = kotlin.math.max(0, kotlin.math.floor(lowestVisibleX.toDouble()).toInt())
        val to = kotlin.math.min(ds.entryCount - 1, kotlin.math.ceil(highestVisibleX.toDouble()).toInt())
        for (i in from..to) {
            val e = ds.getEntryForIndex(i) ?: continue
            // 2026-11-18 审查修 M2：显示层会压平离群柱的 high/low，真实价存在 Entry.data(Pair) 里。
            val real = e.data as? Pair<*, *>
            for (isHigh in listOf(true, false)) {
                val price = if (isHigh) {
                    (real?.first as? Float)?.toDouble() ?: e.high.toDouble()
                } else {
                    (real?.second as? Float)?.toDouble() ?: e.low.toDouble()
                }
                pts[0] = e.x; pts[1] = (price * phase).toFloat()
                trans.pointValuesToPixel(pts)
                val x = pts[0]; val y = pts[1]
                if (x < viewPortHandler.offsetLeft() || x > width - viewPortHandler.offsetRight()) continue
                if (y < viewPortHandler.offsetTop() - 10 || y > height - viewPortHandler.offsetBottom() + 10) continue
                paint.color = if (isHigh) Color.parseColor("#FF8A80") else Color.parseColor("#69F0AE")
                canvas.drawText(String.format("%.2f", price), x,
                    if (isHigh) (y - 10f) else (y + 22f), paint)
            }
        }
    }

    /** 在共振圈下方画真实成交价（不随缩放隐藏；x/y 由 transformer 换算成像素）。 */
    private fun drawResPrices(canvas: Canvas) {
        val d = data ?: return
        val cd = d as? com.github.mikephil.charting.data.CombinedData ?: return
        val lineData = cd.lineData ?: return
        // 2026-12-09：全图（250 根）时几十个价格文字会叠成一团 —— 与柱顶/底价同规则，
        // 只有放大到可见 ≤ resPriceMaxVisible 才写数字；圈由 drawResCircles 始终画。
        val visible = highestVisibleX - lowestVisibleX
        if (visible > resPriceMaxVisible || visible <= 0) return
        for (ds in lineData.dataSets) {
            if (ds !is LineDataSet) continue
            val label = ds.label ?: ""
            if (!label.contains("共振")) continue      // 只画共振圈，跳过单信号箭头等
            val isBuy = label.contains("买")
            val trans = getTransformer(ds.axisDependency)
            val phase = animator.phaseY
            val pts = FloatArray(2)
            for (i in 0 until ds.entryCount) {
                val e: Entry = ds.getEntryForIndex(i) ?: continue
                pts[0] = e.x
                pts[1] = e.y * phase
                trans.pointValuesToPixel(pts)
                val x = pts[0]
                val y = pts[1]
                if (x < viewPortHandler.offsetLeft() - 20 || x > width - viewPortHandler.offsetRight() + 20) continue
                if (y < viewPortHandler.offsetTop() - 20 || y > height - viewPortHandler.offsetBottom() + 30) continue
                val px = x
                val py = y + ds.circleRadius + 26f     // 圈下方
                pricePaint.color = if (isBuy) Color.parseColor("#FF8A80") else Color.parseColor("#A5D6A7")
                val text = String.format("%.2f", e.y / if (isBuy) buyDiv else sellDiv)
                canvas.drawText(text, px, py, pricePaint)
            }
        }
    }

    companion object {
        private const val HEAL_AFTER = 3
    }
}
