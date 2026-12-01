package com.chin.stockanalysis.ui

import android.content.Context
import android.graphics.*
import android.util.AttributeSet
import android.view.View
import kotlin.math.max
import kotlin.math.min

/**
 * 轻量迷你折线图：纯 Canvas，无 MPAndroidChart 依赖。
 * 多行曲线各自 min-max 归一到 [0,1]，画在同一坐标系内。
 * 用于荐股卡片内嵌小图，避免一行一个 LineChart 导致 ScrollView 严重卡顿。
 */
class MiniLineView @JvmOverloads constructor(
    ctx: Context, attrs: AttributeSet? = null, defStyleAttr: Int = 0
) : View(ctx, attrs, defStyleAttr) {

    private val paintSolid = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE; strokeCap = Paint.Cap.ROUND; strokeJoin = Paint.Join.ROUND
    }
    private val paintDash = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE; strokeCap = Paint.Cap.ROUND; strokeJoin = Paint.Join.ROUND
    }

    data class Series(
        val values: List<Double>, val color: Int, val widthDp: Float = 1.2f, val dashed: Boolean = false
    )

    private var seriesList: List<Series> = emptyList()

    fun setData(s: List<Series>) {
        seriesList = s
        requestLayout()
        invalidate()
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val w = MeasureSpec.getSize(widthMeasureSpec)
        val h = resolveSize(dp(90f).toInt(), heightMeasureSpec)
        setMeasuredDimension(w, h)
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val w = width.toFloat(); val h = height.toFloat()
        if (w < 4f || h < 4f) return
        if (seriesList.isEmpty()) return

        // 统一 x 轴长度（以最长序列为准）
        val n = seriesList.maxOfOrNull { it.values.size } ?: return
        if (n < 2) return

        // 每序列自己归一到 [0,1]
        val normed = seriesList.map { s ->
            val vv = s.values.filter { !it.isNaN() && !it.isInfinite() }
            if (vv.isEmpty()) s to emptyList<Pair<Float, Float>>()
            else {
                val lo = vv.min()
                val sp = (vv.max() - lo).let { if (it < 1e-12) 1.0 else it }
                val pts = s.values.mapIndexedNotNull { i, x ->
                    if (x.isNaN() || x.isInfinite()) null
                    else (i.toFloat() / (n - 1).coerceAtLeast(1)) * w to
                        h - ((x - lo) / sp).toFloat() * h
                }
                s to pts
            }
        }

        normed.forEach { (s, pts) ->
            if (pts.size < 2) return@forEach
            val paint = if (s.dashed) paintDash else paintSolid
            paint.color = s.color
            paint.strokeWidth = dp(s.widthDp)
            if (s.dashed) paint.pathEffect = DashPathEffect(floatArrayOf(dp(6f), dp(4f)), 0f)
            else paint.pathEffect = null

            val path = Path()
            var first = true
            pts.forEach { (x, y) ->
                if (first) { path.moveTo(x, y); first = false } else path.lineTo(x, y)
            }
            canvas.drawPath(path, paint)
        }
    }

    private fun dp(v: Float): Float = v * resources.displayMetrics.density
}
