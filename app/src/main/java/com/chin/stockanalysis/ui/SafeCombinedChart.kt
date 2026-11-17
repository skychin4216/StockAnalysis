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
 * 2026-11-16 加固：连续 [HEAL_AFTER] 帧异常就 post 一次 [fitScreen] 自愈，避免永久空图。
 *
 * 同时承载「共振圈价格文字」（2026-11-16 用户需求）：MPAndroidChart 的 LineDataSet value
 * 机制在 CombinedChart 不渲染，改为 super.onDraw 之后手动把价格画在**圈下方**。
 */
class SafeCombinedChart @JvmOverloads constructor(context: Context) : CombinedChart(context) {
    private var badFrames = 0
    private var healing = false

    /** true = 在「共振」LineDataSet 的圆点下方绘制价格文字。 */
    var drawResonancePrices = false
    /** 2026-11-18：true = 每根 K 线柱顶标 high、柱底标 low（放大到可见根数 ≤ [barPriceMaxVisible] 才画，避免全图糊成一片）。 */
    var drawBarPrices = false
    var barPriceMaxVisible = 30
    /** 买点 Entry.y = low*buyDiv，卖点 Entry.y = high*sellDiv（用于反推真实价）。 */
    var buyDiv = 0.972f
    var sellDiv = 1.028f

    private val pricePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        color = Color.parseColor("#E0E0E0")
        textSize = 22f
        textAlign = Paint.Align.CENTER
    }

    override fun onDraw(canvas: Canvas) {
        try {
            super.onDraw(canvas)
            badFrames = 0
            if (drawBarPrices) drawBarHighLow(canvas)
            if (drawResonancePrices) drawResPrices(canvas)
        } catch (_: NegativeArraySizeException) {
            badFrames++
            if (badFrames >= HEAL_AFTER && !healing) {
                healing = true
                post {
                    // 2026-11-17 修「放大后放手立刻缩回原始大小」：旧版 fitScreen() 把视口重置为全图，
                    // 用户 zoom 全部丢失。改为轻微缩小 X（zoomOut 一档）脱离 to<from 反转区，
                    // 保留用户当前缩放——只有当缩放已接近 1（没有可缩的）才退回全图兜底。
                    val scaleX = runCatching {
                        val v = FloatArray(9)
                        viewPortHandler.matrixTouch.getValues(v)
                        v[0]
                    }.getOrDefault(1f)
                    if (scaleX > 1.05f) {
                        runCatching { zoom(0.85f, 1f, width / 2f, height / 2f) }
                    } else {
                        runCatching { fitScreen() }
                    }
                    invalidate()
                    healing = false
                    badFrames = 0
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
            // CandleEntry.high / low 是真实价格（未被复权压平——显示层已在 buildCandle 处理）
            for (isHigh in listOf(true, false)) {
                val price = if (isHigh) e.high.toDouble() else e.low.toDouble()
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
