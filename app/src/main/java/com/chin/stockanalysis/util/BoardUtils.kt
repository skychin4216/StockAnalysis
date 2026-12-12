package com.chin.stockanalysis.util

/**
 * A股板块口径（全仓唯一来源）。
 * 主板 = 排除 创业板(300/301)、科创板(688)、北交所（bj 前缀 或 43/83/87/92 开头）。
 * 入参兼容 带交易所前缀（sz300750 / sh688981）与 裸六位码（300750）两种形式。
 */
object BoardUtils {
    fun isMainBoard(code: String): Boolean {
        val c = code.trim().lowercase()
        if (c.startsWith("bj")) return false
        val bare = if (c.length >= 6) c.takeLast(6) else c
        if (bare.length < 6) return true
        return !(bare.startsWith("300") || bare.startsWith("301") || bare.startsWith("688") ||
            bare.startsWith("43") || bare.startsWith("83") || bare.startsWith("87") || bare.startsWith("92"))
    }
}
