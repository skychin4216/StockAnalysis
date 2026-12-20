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
        val bare: String
        if (c.contains('.')) {
            // QMT 格式 600519.SH / 000001.SH(指数) / 900901.SH(沪B) / 399006.SZ / 200011.SZ
            val num = c.substringBefore('.')
            val mkt = c.substringAfter('.')
            if (mkt == "sh" && (num.startsWith("000") || num.startsWith("900"))) return false
            if (mkt == "sz" && (num.startsWith("399") || num.startsWith("200"))) return false
            bare = num.takeLast(6)
        } else {
            // 带前缀的指数 / B 股先剔掉（裸码 000001 是平安银行，不能误杀）
            if (c.startsWith("sh000") || c.startsWith("sz399") ||
                c.startsWith("sh900") || c.startsWith("sz200")
            ) return false
            bare = if (c.length >= 6) c.takeLast(6) else c
        }
        if (bare.length < 6) return true
        // ETF/LOF/基金（沪 51/56/58，深 15/16/18）不是可下单的个股
        if (bare.substring(0, 2) in setOf("51", "56", "58", "15", "16", "18")) return false
        return !(bare.startsWith("300") || bare.startsWith("301") || bare.startsWith("688") ||
            bare.startsWith("43") || bare.startsWith("83") ||
            bare.startsWith("87") || bare.startsWith("92"))
    }

    /**
     * ETF/LOF/基金判定（沪 51/56/58、深 15/16/18）。
     * 2026-12-19：ETF 无个股 PE/PB 基本面口径，持仓监控/加减仓规则须单独处理；
     * 且用户口径「ETF 已持仓无论如何保留一手（100股）以便持续监听做波段」。
     */
    fun isEtf(code: String): Boolean {
        val c = code.trim().lowercase()
        if (c.isEmpty()) return false
        val bare: String = if (c.contains('.')) {
            c.substringBefore('.').takeLast(6)
        } else {
            val x = if (c.length >= 6) c.takeLast(6) else c
            if (x.length == 6 && (x.startsWith("sh") || x.startsWith("sz") || x.startsWith("bj"))) x.takeLast(6) else x
        }
        if (bare.length < 6) return false
        return bare.substring(0, 2) in setOf("51", "56", "58", "15", "16", "18")
    }
}
