package com.chin.stockanalysis.util

/**
 * 证券简称纠错（单一事实源）。
 *
 * 2026-12-02 用户反馈：股池搜索“稀土”出现两个“北方稀土”：
 * - sz000831 实际已更名为“中国稀土”（原五矿稀土），但 stock_basics / 旧资产仍写“北方稀土”；
 * - sh600111 才是北方稀土。
 *
 * 这里只放**已确认的更名/错名**，不猜名字；调用方统一用 [nameOf]，
 * 避免各页面各写一份覆盖表。
 */
object StockNameFix {

    private val OVERRIDES = mapOf(
        "sz000831" to "中国稀土",
        "000831" to "中国稀土",
        // 防止旧数据把深市 300 写成 sh 前缀时显示成代码
        "sh300548" to "博创科技",
        // 2026-12-13 与 PC smalltools/util/code_name.py 的 OVERRIDES 对齐。
        // ⚠ 只放完整 secid：绝不能加裸码 "000001" / "000688"——
        //   否则 nameOf 的 OVERRIDES[bare(c)] 会把 sh000001（上证指数）改成平安银行、
        //   把 sh000688（科创50）改成国城矿业。PC 侧同款坑已实测踩过。
        "sz000001" to "平安银行",
        "sz000688" to "国城矿业",
        "sh601328" to "交通银行"
    )

    fun bare(code: String): String {
        val c = code.trim().lowercase()
        return if (c.length > 6 && (c.startsWith("sh") || c.startsWith("sz") || c.startsWith("bj")))
            c.substring(2) else c
    }

    fun fullCode(code: String): String {
        val s = code.trim().lowercase()
        if (s.length > 6) return s
        if (s.length != 6 || !s.all { it.isDigit() }) return s
        return when (s[0]) {
            in "56" -> "sh$s"
            in "013" -> "sz$s"
            '4', '8', '9' -> "bj$s"
            else -> "sz$s"
        }
    }

    /**
     * 名称有效性校验（2026-12-13 与 PC `code_name._valid()` 同口径）：
     * 空 / 等于代码 / 等于裸码 / 纯数字 / 带后缀代码写法（600519.SH / 600519_SH）一律视为缺失。
     */
    private fun validName(name: String?, code: String): String? {
        val n = name?.trim().orEmpty()
        if (n.isEmpty()) return null
        val c = code.trim().lowercase()
        val b = bare(code)
        if (n == c || n == b || n.all { it.isDigit() }) return null
        val digits = n.filter { it.isDigit() }
        if (digits.isNotEmpty() && digits == b && n.length <= 12) return null
        return n
    }

    /** 已知更名优先；否则用校验过的 fallback；都无效则返回代码。 */
    fun nameOf(code: String, fallback: String? = null): String {
        val c = code.trim().lowercase()
        val hit = OVERRIDES[c] ?: OVERRIDES[bare(c)]
        if (!hit.isNullOrBlank()) return hit
        return validName(fallback, c) ?: c
    }
}
