package com.chin.stockanalysis.strategy.trade

import android.content.Context

/**
 * 逐票操作方式（2026-12-19 用户口径，PC `data/holdings.json` 的 `mode` 字段镜像）。
 *
 * - [TT] 做T：维持仓位动态分仓滚动；大盘有下跌预期→适当减底仓（可只留一手），T 完总仓位≈不变；
 * - [UN] 解套：滚动T降成本 + 跌稳才正金字塔小批加仓（≤20%）→ 回本价清仓离场（把本收回来）；
 * - [SWING] 波段：趋势没走完一直持有；走平前兆/高位滞涨/大盘弱→先减半，跌破MA20/下行→清仓。
 *
 * 存储走 SharedPreferences（无 Room 迁移）：`stock_hold_mode` / `mode_<6位码>`；未设置默认 [TT]。
 */
object HoldMode {
    const val TT = "tt"
    const val UN = "un"
    const val SWING = "swing"
    private const val PREF = "stock_hold_mode"

    fun bare(code: String): String = code.filter { it.isDigit() }.takeLast(6)

    fun normalize(mode: String?): String {
        val m = mode?.trim()?.lowercase() ?: TT
        return if (m == UN || m == SWING) m else TT
    }

    fun modeOf(ctx: Context, code: String): String {
        val m = ctx.getSharedPreferences(PREF, Context.MODE_PRIVATE)
            .getString("mode_${bare(code)}", TT)
        return normalize(m)
    }

    fun isUn(ctx: Context, code: String): Boolean = modeOf(ctx, code) == UN
    fun isSwing(ctx: Context, code: String): Boolean = modeOf(ctx, code) == SWING

    fun setMode(ctx: Context, code: String, mode: String) {
        ctx.getSharedPreferences(PREF, Context.MODE_PRIVATE)
            .edit().putString("mode_${bare(code)}", normalize(mode)).apply()
    }
}
