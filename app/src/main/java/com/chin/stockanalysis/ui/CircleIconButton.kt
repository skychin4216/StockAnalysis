package com.chin.stockanalysis.ui

import android.content.Context
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.widget.TextView

/**
 * ## 小圆形图标控件（2026-09-26 用户需求）
 *
 * 用途：把原来"一大条文字按钮/单元格"的位置，换成 3 个紧凑的小圆钮，方便单手操作。
 * - 持仓表「操作」列：`+` 买入/加仓 / `−` 卖出/减仓 / `×` 清仓
 * - K线趋势「扫描股票池」工具行：`📡` 扫描 / `📷` 截图 / `🔍` 搜索
 *
 * 实现：TextView + 圆形 GradientDrawable 背景（不引入额外 drawable 资源）。
 */
object CircleIconButton {

    /**
     * @param glyph    圆内文字（单字符或 emoji）
     * @param colorHex 圆底色（如 "- 卖出" 用 #C62828 红）
     * @param sizeDp   直径（默认 22dp，表格内紧凑）
     * @param fontSize 字号（默认 11f）
     */
    fun create(
        ctx: Context,
        glyph: String,
        colorHex: String,
        sizeDp: Int = 22,
        fontSize: Float = 11f,
        onClick: (() -> Unit)? = null
    ): TextView {
        val d = ctx.resources.displayMetrics.density
        val size = (sizeDp * d + 0.5f).toInt()
        return TextView(ctx).apply {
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
            layoutParams = android.widget.LinearLayout.LayoutParams(size, size)
            if (onClick != null) {
                isClickable = true
                setOnClickListener { onClick() }
            }
        }
    }

    /** 三个圆钮之间的间距（供调用方设置 marginStart 用）。 */
    fun gap(ctx: Context, dp: Int = 4): Int = (dp * ctx.resources.displayMetrics.density + 0.5f).toInt()
}
