package com.chin.stockanalysis.strategy.trade.ui

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.view.View
import kotlin.math.abs

/**
 * 迷你走势图（2026-11-08 抽出为**单一来源共享构件**）。
 *
 * 两种模式：
 * - [setDirection]：方向小曲线。上升=红、下降=绿、走平=灰。
 *   「扫描股票池」结果行左侧用它替代固定的「上涨」图标 —— 方向以 SAR 实际状态为准，
 *   不再以形态名字面意思为准（空头 + 三白兵照样画绿色下降曲线）。
 * - [setEntryTrack]：以入选价为**黑色水平基准线**，画 D+1~D+5 每天最高价：
 *   最高价 > 入选价 → 红色向上柱；最高价 < 入选价 → 绿色向下柱；缺数据 → 灰点。
 *   用于「统计 → 入选价 → D+1~D+5」，把原来 5 个数字列压成 1 列图。
 */
class MiniTrendView(ctx: Context) : View(ctx) {

    private val line = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE; strokeWidth = 2.5f
    }
    private val block = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    private val dot = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }

    private val red = Color.parseColor("#C62828")
    private val green = Color.parseColor("#1B7A3D")
    private val gray = Color.parseColor("#90A4AE")

    private var mode = MODE_DIR
    private var dir = 0
    private var entry = 0.0
    private var highs: List<Double?> = emptyList()
    private var closes: List<Double?> = emptyList()

    /** @param bull true=上升红 / false=下降绿 / null=走平灰 */
    fun setDirection(bull: Boolean?) {
        mode = MODE_DIR
        dir = when (bull) { true -> 1; false -> -1; else -> 0 }
        invalidate()
    }

    /** @param highs D+1~D+5 当日最高价；@param closes 同期收盘价（画小圆点，便于看趋势） */
    fun setEntryTrack(base: Double, highs: List<Double?>, closes: List<Double?> = emptyList()) {
        mode = MODE_ENTRY
        entry = base
        this.highs = highs
        this.closes = closes
        invalidate()
    }

    override fun onDraw(c: Canvas) {
        if (width <= 0 || height <= 0) return
        if (mode == MODE_DIR) drawDir(c) else drawEntry(c)
    }

    private fun drawDir(c: Canvas) {
        val w = width.toFloat(); val h = height.toFloat()
        line.color = when (dir) { 1 -> red; -1 -> green; else -> gray }
        // 2026-11-12：用户反馈箭头偏大 → 线宽 3f→2f、三角底/高 0.16→0.10
        line.strokeWidth = 2f
        val p = Path()
        when (dir) {
            1 -> {
                p.moveTo(2f, h * 0.84f); p.lineTo(w * 0.26f, h * 0.60f)
                p.lineTo(w * 0.48f, h * 0.70f); p.lineTo(w * 0.74f, h * 0.32f)
                p.lineTo(w - 2f, h * 0.14f)
            }
            -1 -> {
                p.moveTo(2f, h * 0.16f); p.lineTo(w * 0.26f, h * 0.40f)
                p.lineTo(w * 0.48f, h * 0.30f); p.lineTo(w * 0.74f, h * 0.68f)
                p.lineTo(w - 2f, h * 0.86f)
            }
            else -> { p.moveTo(2f, h * 0.5f); p.lineTo(w - 2f, h * 0.5f) }
        }
        c.drawPath(p, line)
        if (dir != 0) {
            val ex = w - 2f
            val ey = if (dir == 1) h * 0.14f else h * 0.86f
            block.color = line.color
            val arrow = Path().apply {
                moveTo(ex, ey)
                lineTo(ex - w * 0.10f, ey + if (dir == 1) h * 0.10f else -h * 0.10f)
                lineTo(ex - w * 0.10f, ey + if (dir == 1) -h * 0.02f else h * 0.02f)
                close()
            }
            c.drawPath(arrow, block)
        }
    }

    private fun drawEntry(c: Canvas) {
        val w = width.toFloat(); val h = height.toFloat()
        val mid = h * 0.5f
        // 黑色基准线 = 入选价
        line.color = Color.BLACK
        line.strokeWidth = 1.6f
        c.drawLine(0f, mid, w, mid, line)

        val n = highs.size.coerceAtLeast(1)
        val step = w / n
        var span = 0.0
        for (v in highs) if (v != null) span = maxOf(span, abs(v - entry))
        if (span <= 1e-9) span = maxOf(0.01, entry * 0.01)

        for (i in 0 until n) {
            val cx = step * i + step * 0.5f
            val hi = highs.getOrNull(i)
            if (hi == null) {
                dot.color = gray
                c.drawCircle(cx, mid, 2.5f, dot)
                continue
            }
            val above = hi > entry
            block.color = if (above) red else green
            val frac = (abs(hi - entry) / span).toFloat().coerceIn(0.10f, 1f)
            val bh = h * 0.44f * frac
            val left = step * i + step * 0.26f
            val right = step * i + step * 0.74f
            if (above) c.drawRect(left, mid - bh, right, mid, block)
            else c.drawRect(left, mid, right, mid + bh, block)
            // 同日收盘价：小白点（有空心描边，深浅底都能看见）
            val cl = closes.getOrNull(i)
            if (cl != null) {
                val cf = ((cl - entry) / span).toFloat().coerceIn(-1f, 1f)
                val cy = mid - cf * h * 0.44f
                dot.color = Color.WHITE
                c.drawCircle(cx, cy, 2.2f, dot)
                line.color = if (above) red else green
                line.strokeWidth = 1f
                c.drawCircle(cx, cy, 2.2f, line)
            }
        }
    }

    private companion object {
        const val MODE_DIR = 0
        const val MODE_ENTRY = 1
    }
}
