package com.chin.stockanalysis.ui

import android.content.Context
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.View
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView

/**
 * ## 小圆形图标控件（2026-09-26 用户需求）
 *
 * 用途：把原来"一大条文字按钮/单元格"的位置，换成紧凑的小圆钮，方便单手操作。
 * - 持仓表「操作」列：`＋` 买入/加仓 / `－` 卖出/减仓 / `×` 清仓
 * - K线趋势「扫描股票池」工具行：`📡` 扫描 / `📷` 截图 / `🔍` 搜索
 *
 * ### 尺寸策略（2026-09-26 用户反馈"偏大"后修订）
 * **视觉圆点**与**触摸区域**分离：圆点按 [sizeDp]（默认 10dp，很小很精致），
 * 外层用 [touchDp]（默认 24dp）的透明容器承接点击 —— 圆点看着小，
 * 手指仍然点得中（不会因为 10dp 而误触/点不中）。
 */
object CircleIconButton {

    /**
     * @param glyph    圆内文字（单字符或 emoji）
     * @param colorHex 圆底色（如 "－ 卖出" 用 #C62828 红）
     * @param sizeDp   **视觉直径**（默认 10dp）
     * @param fontSize 字号（默认 7f，配合小圆点）
     * @param touchDp  触摸区边长（默认 24dp，透明）
     */
    fun create(
        ctx: Context,
        glyph: String,
        colorHex: String,
        sizeDp: Int = 10,
        fontSize: Float = 7f,
        touchDp: Int = 24,
        onClick: (() -> Unit)? = null
    ): View {
        val d = ctx.resources.displayMetrics.density
        val dot = (sizeDp * d + 0.5f).toInt()
        val touch = (touchDp * d + 0.5f).toInt()

        val dotView = TextView(ctx).apply {
            text = glyph
            textSize = fontSize
            setTextColor(Color.WHITE)
            gravity = Gravity.CENTER
            isSingleLine = true
            includeFontPadding = false
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(Color.parseColor(colorHex))
            }
            layoutParams = FrameLayout.LayoutParams(dot, dot, Gravity.CENTER)
        }

        val holder = FrameLayout(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(touch, touch)
            addView(dotView)
            if (onClick != null) {
                isClickable = true
                setOnClickListener { onClick() }
            }
        }
        return holder
    }

    /** 圆钮间距（供调用方设置 marginStart 用）。 */
    fun gap(ctx: Context, dp: Int = 2): Int = (dp * ctx.resources.displayMetrics.density + 0.5f).toInt()
}
