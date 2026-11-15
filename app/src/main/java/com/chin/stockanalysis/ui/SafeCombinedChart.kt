package com.chin.stockanalysis.ui

import android.content.Context
import android.graphics.Canvas
import com.github.mikephil.charting.charts.CombinedChart

/**
 * MPAndroidChart 已知缺陷：CombinedChart 缩放到极小时，可见区间索引会反转 (to<from)，
 * LineChartRenderer.drawValues -> Transformer.generateTransformedValuesLine 内部
 * new float[(to-from)*2] 得到负长度，抛 NegativeArraySizeException 使整页闪退。
 * 这里在 onDraw 层面吞掉该特定异常：正常帧（非反转区间）照常绘制，仅在过度缩放的瞬时帧跳过本次绘制，
 * 下一帧缩放区间恢复正常即自动恢复，不影响功能。
 */
class SafeCombinedChart @JvmOverloads constructor(context: Context) : CombinedChart(context) {
    override fun onDraw(canvas: Canvas) {
        try {
            super.onDraw(canvas)
        } catch (_: NegativeArraySizeException) {
            // 过度缩放导致的瞬时帧异常，忽略本次绘制即可，避免整页闪退
        }
    }
}
