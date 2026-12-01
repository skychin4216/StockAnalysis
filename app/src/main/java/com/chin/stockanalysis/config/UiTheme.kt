package com.chin.stockanalysis.config

import android.content.Context
import android.content.res.Configuration
import android.graphics.Color

/**
 * 主题颜色工具：根据当前夜间模式返回对应颜色。
 * Fragment 中用 UiTheme.bgColor(ctx) 替代硬编码 Color.WHITE。
 */
object UiTheme {

    /** 是否当前为深色模式 */
    fun isDark(context: Context): Boolean {
        val nightFlags = context.resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK
        return nightFlags == Configuration.UI_MODE_NIGHT_YES
    }

    /** 页面背景色 */
    fun bgColor(context: Context): Int =
        if (isDark(context)) Color.parseColor("#121212") else Color.parseColor("#FAFAFA")

    /** 卡片背景色 */
    fun cardBgColor(context: Context): Int =
        if (isDark(context)) Color.parseColor("#1E1E1E") else Color.WHITE

    /** 主文字色 */
    fun textPrimary(context: Context): Int =
        if (isDark(context)) Color.parseColor("#E0E0E0") else Color.parseColor("#212121")

    /** 次要文字色 */
    fun textSecondary(context: Context): Int =
        if (isDark(context)) Color.parseColor("#9E9E9E") else Color.parseColor("#757575")

    /** 分割线/边框色 */
    fun dividerColor(context: Context): Int =
        if (isDark(context)) Color.parseColor("#333333") else Color.parseColor("#E0E0E0")

    /** 输入框背景 */
    fun inputBgColor(context: Context): Int =
        if (isDark(context)) Color.parseColor("#2A2A2A") else Color.parseColor("#F5F5F5")

    /** 蓝色（主题色，深浅通用） */
    val BLUE = Color.parseColor("#1565C0")
    /** 红色（涨，深浅通用） */
    val RED = Color.parseColor("#E53935")
    /** 绿色（跌，深浅通用） */
    val GREEN = Color.parseColor("#43A047")
    /** 橙色 */
    val ORANGE = Color.parseColor("#FB8C00")
}
