package com.chin.stockanalysis.strategy.trade

import android.content.Context

/**
 * 逐票操作方式（2026-12-19 用户口径，PC `data/holdings.json` 的 `mode` 字段镜像）。
 *
 * - [TT] 做T：按大盘三态 + 个股走势动态分仓滚动（AutoTradeExecutor 动态比例 + 拆批限价）；
 * - [UN] 解套：不割肉——滚动做T降成本为主（总T仓位封顶 40%，不重仓加仓）。
 *
 * 存储走 SharedPreferences（无 Room 迁移）：`stock_hold_mode` / `mode_<6位码>`；
 * 未设置默认 [TT]（与 PC holding_mode 兼容旧 no_cut=true → UN 一致）。
 */
object HoldMode {
    const val TT = "tt"
    const val UN = "un"
    private const val PREF = "stock_hold_mode"

    fun bare(code: String): String = code.filter { it.isDigit() }.takeLast(6)

    fun modeOf(ctx: Context, code: String): String {
        val v = ctx.getSharedPreferences(PREF, Context.MODE_PRIVATE)
            .getString("mode_${bare(code)}", TT) ?: TT
        return if (v == UN) UN else TT
    }

    fun isUn(ctx: Context, code: String): Boolean = modeOf(ctx, code) == UN

    fun setMode(ctx: Context, code: String, mode: String) {
        val v = if (mode == UN) UN else TT
        ctx.getSharedPreferences(PREF, Context.MODE_PRIVATE)
            .edit().putString("mode_${bare(code)}", v).apply()
    }
}
