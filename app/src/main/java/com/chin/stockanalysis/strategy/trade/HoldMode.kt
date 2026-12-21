package com.chin.stockanalysis.strategy.trade

import android.content.Context

/**
 * 逐票操作方式（2026-12-19 用户口径，PC `data/holdings.json` 的 `mode` 字段镜像）。
 *
 * - [MANUAL] 手动：不自动交易（不自动做T/解套/波段，程序不自动下单）；**未设置默认 MANUAL**；
 * - [TT] 做T：维持仓位动态分仓滚动；大盘有下跌预期→适当减底仓（可只留一手），T 完总仓位≈不变；
 * - [UN] 解套：滚动T降成本 + 跌稳才正金字塔小批加仓（≤20%）→ 回本价清仓离场（把本收回来）；
 * - [SWING] 波段：趋势没走完一直持有；走平前兆/高位滞涨/大盘弱→先减半，跌破MA20/下行→清仓。
 *
 * 存储走 SharedPreferences（无 Room 迁移）：`stock_hold_mode` / `mode_<6位码>`；未设置默认 [MANUAL]。
 */
object HoldMode {
    const val MANUAL = "manual"
    const val TT = "tt"
    const val UN = "un"
    const val SWING = "swing"
    private const val PREF = "stock_hold_mode"

    fun bare(code: String): String = code.filter { it.isDigit() }.takeLast(6)

    fun normalize(mode: String?): String {
        val m = mode?.trim()?.lowercase() ?: MANUAL
        return if (m == TT || m == UN || m == SWING) m else MANUAL
    }

    fun modeOf(ctx: Context, code: String): String {
        val m = ctx.getSharedPreferences(PREF, Context.MODE_PRIVATE)
            .getString("mode_${bare(code)}", MANUAL)
        return normalize(m)
    }

    fun isUn(ctx: Context, code: String): Boolean = modeOf(ctx, code) == UN
    fun isSwing(ctx: Context, code: String): Boolean = modeOf(ctx, code) == SWING
    fun isManual(ctx: Context, code: String): Boolean = modeOf(ctx, code) == MANUAL

    fun setMode(ctx: Context, code: String, mode: String) {
        ctx.getSharedPreferences(PREF, Context.MODE_PRIVATE)
            .edit().putString("mode_${bare(code)}", normalize(mode)).apply()
    }

    // 2026-12-21：逐票实盘/模拟（复用现有 live 开关语义；默认模拟 false）。
    // PC 端对应 data/holdings.json 的 live 字段；APK 端本地持久化同键 live_<6位码>。
    private const val LIVE_PREF = "stock_live_mode"

    fun isLive(ctx: Context, code: String): Boolean =
        ctx.getSharedPreferences(LIVE_PREF, Context.MODE_PRIVATE)
            .getBoolean("live_${bare(code)}", false)

    fun setLive(ctx: Context, code: String, live: Boolean) {
        ctx.getSharedPreferences(LIVE_PREF, Context.MODE_PRIVATE)
            .edit().putBoolean("live_${bare(code)}", live).apply()
    }

    /** 导出全部逐票实盘标记（云同步上行 stock_live 用）。 */
    fun exportLive(ctx: Context): Map<String, Boolean> {
        val out = HashMap<String, Boolean>()
        ctx.getSharedPreferences(LIVE_PREF, Context.MODE_PRIVATE).all.forEach { (k, v) ->
            if (k.startsWith("live_") && v is Boolean) out[k.removePrefix("live_")] = v
        }
        return out
    }
}
