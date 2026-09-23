package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Matrix
import android.graphics.PointF
import android.util.AttributeSet
import android.view.GestureDetector
import android.view.MotionEvent
import android.view.ScaleGestureDetector
import android.widget.ImageView

/**
 * 可 pinch 缩放 + 双击放大/还原 + 拖动 的 ImageView（微信式看图）。
 *
 * 用于「股票」Tab 里 PC 推送的选股长图：默认按宽度适配，双指捏合放大、
 * 双击在 1x ↔ 4x 间切换、放大后可单指拖动；单击关闭（由宿主 Dialog 处理）。
 *
 * 纯手写矩阵实现，不依赖第三方库（避免 Gradle 拉取受限环境下构建失败）。
 */
class ZoomImageView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyle: Int = 0
) : androidx.appcompat.widget.AppCompatImageView(context, attrs, defStyle) {

    companion object {
        private const val MAX_SCALE = 6f
        private const val NONE = 0
        private const val DRAG = 1
        private const val ZOOM = 2
    }

    /** 单击关闭回调（由宿主设置）。 */
    var onTap: (() -> Unit)? = null

    private val matrix = Matrix()
    private val savedMatrix = Matrix()
    private val start = PointF()
    private val last = PointF()
    private val mid = PointF()
    private var mode = NONE
    private var dist = 1f
    private var saveScale = 1f

    /**
     * fit 态基准缩放（宽度填满视图时的 scale）。
     * ⚠️ 选股长图很宽（~3000px），手机上 fit 缩放常 <1 —— 缩放下限必须用它，
     * 否则一捏合会从 0.36 直接跳到 ≥1（实测 bug）。
     */
    private var baseScale = 1f

    private var viewW = 0f
    private var viewH = 0f
    private var origW = 0f
    private var origH = 0f

    private val scaleDetector: ScaleGestureDetector
    private val gestureDetector: GestureDetector

    init {
        scaleType = ScaleType.MATRIX
        scaleDetector = ScaleGestureDetector(context, ScaleListener())
        gestureDetector = GestureDetector(context, object : GestureDetector.SimpleOnGestureListener() {
            override fun onDoubleTap(e: MotionEvent): Boolean {
                if (saveScale > baseScale + 0.01f) {
                    zoomTo(baseScale, width / 2f, height / 2f)
                } else {
                    zoomTo(MAX_SCALE * 0.6f, e.x, e.y)
                }
                return true
            }

            override fun onSingleTapConfirmed(e: MotionEvent): Boolean {
                onTap?.invoke()
                return true
            }
        })
    }

    override fun setImageBitmap(bm: Bitmap?) {
        super.setImageBitmap(bm)
        bm ?: return
        origW = bm.width.toFloat()
        origH = bm.height.toFloat()
        post { fitToWidth() }
    }

    /** 初次加载：等比缩放使宽度填满视图。 */
    private fun fitToWidth() {
        viewW = width.toFloat()
        viewH = height.toFloat()
        if (origW <= 0f || viewW <= 0f) return
        val scale = viewW / origW
        baseScale = scale
        saveScale = scale
        val dy = (viewH - origH * scale) / 2f
        matrix.setScale(scale, scale)
        matrix.postTranslate(0f, dy.coerceAtLeast(0f))
        imageMatrix = matrix
    }

    private fun zoomTo(scale: Float, px: Float, py: Float) {
        val ns = scale.coerceIn(baseScale, MAX_SCALE)
        // 相对当前矩阵缩放（双击：避免重置回手势起点导致跳变）
        matrix.postScale(ns / saveScale, ns / saveScale, px, py)
        saveScale = ns
        imageMatrix = matrix
        clampPan()
    }

    private fun clampPan() {
        val v = FloatArray(9)
        matrix.getValues(v)
        val scale = v[Matrix.MSCALE_X]
        var tx = v[Matrix.MTRANS_X]
        var ty = v[Matrix.MTRANS_Y]
        val cw = origW * scale
        val ch = origH * scale
        val minTx = (viewW - cw).coerceAtMost(0f)
        val minTy = (viewH - ch).coerceAtMost(0f)
        if (cw <= viewW) tx = (viewW - cw) / 2f else tx = tx.coerceIn(minTx, 0f)
        if (ch <= viewH) ty = (viewH - ch) / 2f else ty = ty.coerceIn(minTy, 0f)
        matrix.postTranslate(tx - v[Matrix.MTRANS_X], ty - v[Matrix.MTRANS_Y])
        imageMatrix = matrix
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        scaleDetector.onTouchEvent(event)
        gestureDetector.onTouchEvent(event)
        when (event.action and MotionEvent.ACTION_MASK) {
            MotionEvent.ACTION_DOWN -> {
                savedMatrix.set(matrix)
                start.set(event.x, event.y)
                last.set(event.x, event.y)
                mode = DRAG
            }
            MotionEvent.ACTION_POINTER_DOWN -> {
                dist = spacing(event)
                if (dist > 10f) {
                    savedMatrix.set(matrix)
                    midPoint(mid, event)
                    mode = ZOOM
                }
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_POINTER_UP -> mode = NONE
            MotionEvent.ACTION_MOVE -> {
                if (mode == DRAG) {
                    // 无 saveScale 门控：fit 态下内容超出视图（高分段长表）也需拖动看底部；
                    // 内容未超出时 clampPan 会拉回居中，拖动无副作用。
                    val dx = event.x - last.x
                    val dy = event.y - last.y
                    last.set(event.x, event.y)
                    matrix.postTranslate(dx, dy)
                    imageMatrix = matrix
                    clampPan()
                }
            }
        }
        return true
    }

    private fun spacing(event: MotionEvent): Float {
        val x = event.getX(0) - event.getX(1)
        val y = event.getY(0) - event.getY(1)
        return kotlin.math.sqrt(x * x + y * y)
    }

    private fun midPoint(point: PointF, event: MotionEvent) {
        point.set((event.getX(0) + event.getX(1)) / 2f, (event.getY(0) + event.getY(1)) / 2f)
    }

    private inner class ScaleListener : ScaleGestureDetector.SimpleOnScaleGestureListener() {
        override fun onScaleBegin(detector: ScaleGestureDetector): Boolean {
            mode = ZOOM
            return true
        }

        override fun onScale(detector: ScaleGestureDetector): Boolean {
            val ns = (saveScale * detector.scaleFactor).coerceIn(baseScale, MAX_SCALE)
            matrix.set(savedMatrix)
            matrix.postScale(ns, ns, detector.focusX, detector.focusY)
            saveScale = ns
            imageMatrix = matrix
            clampPan()
            return true
        }
    }
}
