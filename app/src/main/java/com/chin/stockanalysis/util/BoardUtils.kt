package com.chin.stockanalysis.util

/**
 * A股板块口径（全仓唯一来源）。
 *
 * 2026-12-13 用户口径：「创业板 300 / 301 开头的票我也不能买」。
 * 此前各页私有实现多写成 `!code.startsWith("sz300")`，传**裸六位码**（300750）
 * 时前缀匹配不到 → 创业板被判成主板放行。这里一律先归一化再判。
 *
 * 2026-12-24 用户定稿：「主板就是只上证、深圳两个股票，指数是指数，ETF 是 ETF，
 * 三者不需要交叉，也没有必要交叉」——isMainBoard / isIndex / isEtf 三个独立判据，无交叉开关；
 * 可买判据用 isBuyable = isMainBoard || isEtf（能买主板的人可买 ETF，买不了双创）。
 * 入参兼容 带交易所前缀（sz300750 / sh688981）与 裸六位码（300750）。
 *
 * PC 镜像：`smalltools/util/stock_filter.py::is_main_board()`，判据必须两处同改。
 */
object BoardUtils {
    private val SH_MAIN_PREFIX = listOf("600", "601", "603", "605")
    private val SZ_MAIN_PREFIX = listOf("000", "001", "002", "003")

    fun isIndex(code: String): Boolean {
        val c = code.trim().lowercase()
        if (c.contains('.')) {
            val num = c.substringBefore('.')
            val mkt = c.substringAfter('.')
            return (mkt == "sh" && num.startsWith("000")) || (mkt == "sz" && num.startsWith("399"))
        }
        return c.startsWith("sh000") || c.startsWith("sz399")
    }

    /** 沪深主板股票（不含 ETF / 指数 / 双创 / 北交 / B 股）。 */
    fun isMainBoard(code: String): Boolean {
        val c = code.trim().lowercase()
        if (c.isEmpty() || isIndex(c) || isEtf(c)) return false
        var market = ""
        val bare: String = when {
            c.contains('.') -> {
                market = c.substringAfter('.')
                c.substringBefore('.').takeLast(6)
            }
            c.length >= 8 && (c.startsWith("sh") || c.startsWith("sz") || c.startsWith("bj")) -> {
                market = c.take(2)
                c.takeLast(6)
            }
            else -> if (c.length >= 6) c.takeLast(6) else c
        }
        if (bare.length != 6) return false
        return when (market) {
            "sh" -> SH_MAIN_PREFIX.any { bare.startsWith(it) }
            "sz" -> SZ_MAIN_PREFIX.any { bare.startsWith(it) }
            "bj" -> false
            else -> (SH_MAIN_PREFIX + SZ_MAIN_PREFIX).any { bare.startsWith(it) }
        }
    }

    /** 可买品种 = 主板股票 ∪ ETF。 */
    fun isBuyable(code: String): Boolean = isMainBoard(code) || isEtf(code)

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
