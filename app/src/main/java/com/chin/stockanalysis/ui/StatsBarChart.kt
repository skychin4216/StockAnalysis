package com.chin.stockanalysis.ui

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.view.View

/** 轻量横向柱状图（零第三方依赖，不增大包体）。用于统计 Tab 的胜率/盈亏比一目了然。 */
data class BarItem(
    val label: String,
    val value: Float,
    val color: Int = Color.parseColor("#3F7FD0"),
    val sub: String = "",
)

class StatsBarChart(
    context: Context,
    private val items: List<BarItem>,
    private val maxVal: Float = 100f,
    private val title: String = "",
) : View(context) {

    private val d = context.resources.displayMetrics.density
    private fun dp(v: Float) = (v * d)
    private val titleH = dp(20f)
    private val barH = dp(18f)
    private val gap = dp(8f)
    private val padL = dp(8f)
    private val padR = dp(8f)
    private val padTop = if (title.isEmpty()) dp(4f) else dp(24f)
    private val padBot = dp(6f)
    private val labelW = dp(64f)

    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { textSize = dp(11f) }

    override fun onMeasure(w: Int, h: Int) {
        val hgt = (padTop + padBot + items.size * (barH + gap)).toInt()
        setMeasuredDimension(w, hgt)
    }

    override fun onDraw(c: Canvas) {
        var y = padTop
        if (title.isNotEmpty()) {
            paint.color = Color.DKGRAY
            paint.textAlign = Paint.Align.LEFT
            paint.style = Paint.Style.FILL
            c.drawText(title, padL, y - dp(6f), paint)
            y = padTop
        }
        for (it in items) {
            val trackX0 = padL + labelW
            val trackW = (width - padL - labelW - padR).toFloat()
            // 左侧标签
            paint.color = Color.DKGRAY
            paint.textAlign = Paint.Align.RIGHT
            c.drawText(it.label, trackX0 - dp(4f), y + barH * 0.7f, paint)
            // 轨道
            paint.color = Color.parseColor("#ECECEC")
            c.drawRect(trackX0, y, trackX0 + trackW, y + barH, paint)
            // 数值条
            val frac = (it.value / maxVal).coerceIn(0f, 1f)
            paint.color = it.color
            c.drawRect(trackX0, y, trackX0 + trackW * frac, y + barH, paint)
            // 数值文字
            paint.color = Color.DKGRAY
            paint.textAlign = Paint.Align.LEFT
            val txt = if (it.sub.isNotEmpty()) "%.1f  %s".format(it.value, it.sub) else "%.1f".format(it.value)
            c.drawText(txt, trackX0 + trackW * frac + dp(4f), y + barH * 0.7f, paint)
            y += barH + gap
        }
    }
}
