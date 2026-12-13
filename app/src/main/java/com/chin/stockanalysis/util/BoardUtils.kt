package com.chin.stockanalysis.util

/**
 * A股板块口径（全仓唯一来源）。
 *
 * 2026-12-13 用户口径：「创业板 300 / 301 开头的票我也不能买」。
 * 此前各页私有实现多写成 `!code.startsWith("sz300")`，传**裸六位码**（300750）
 * 时前缀匹配不到 → 创业板被判成主板放行。这里一律先归一化再判。
 *
 * 排除：创业板(300/301)、科创板(688/689)、北交所(bj 前缀 或 43/83/87/92)、
 *       B 股(sh900 / sz200)、指数(sh000 / sz399)
 * 入参兼容 带交易所前缀（sz300750 / sh688981）与 裸六位码（300750）。
 *
 * PC 镜像：`smalltools/util/stock_filter.py::is_main_board()`，判据必须两处同改。
 */
object BoardUtils {
    fun isMainBoard(code: String): Boolean {
        val c = code.trim().lowercase()
        if (c.isEmpty()) return false
        if (c.startsWith("bj")) return false
        // 带前缀的指数 / B 股先剔掉（裸码 000001 是平安银行，不能误杀）
        if (c.startsWith("sh000") || c.startsWith("sz399") ||
            c.startsWith("sh900") || c.startsWith("sz200")
        ) return false
        val bare = if (c.length >= 6) c.takeLast(6) else c
        if (bare.length < 6) return true
        return !(bare.startsWith("300") || bare.startsWith("301") || bare.startsWith("688") ||
            bare.startsWith("43") || bare.startsWith("83") ||
            bare.startsWith("87") || bare.startsWith("92"))
    }
}
