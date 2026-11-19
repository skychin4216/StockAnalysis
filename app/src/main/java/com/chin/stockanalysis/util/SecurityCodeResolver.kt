package com.chin.stockanalysis.util

/**
 * 证券代码 → 带市场前缀 secid 的**单一事实源**（2026-11-19）。
 *
 * 根治裸码 000001 串码（sh000001=上证指数 / sz000001=平安银行）：
 * 旧实现散落在 ~20 处 private fun，一律「按首位猜前缀」，无法消歧。
 * 本 object 提供带 name 证据的权威解析；调用方应尽量传 name。
 *
 * 与 PC `core/trading/instrument.resolve()` 同口径：
 *  - name 命中指数白名单（且非 ETF/基金派生名）→ 返回指数 secid
 *  - 否则按编码规则猜（6/9/5→sh，0/3→sz，4/8→bj），与 instrument._prefix_of 一致
 */
object SecurityCodeResolver {

    /** 指数名证据（contains 匹配，兼容"上证指数"/"上证综指"）。顺序：长名优先。 */
    private val INDEX_NAME_EVIDENCE = listOf(
        "深证成指" to "sz399001",
        "创业板指" to "sz399006",
        "科创50" to "sh000688",
        "沪深300" to "sh000300",
        "上证" to "sh000001",
    )
    /** 个股反证：命中则强制按裸码默认市场，防"平安银行"被误判指数 */
    private val STOCK_NAME_EVIDENCE = listOf("平安银行")
    /** ETF/基金派生名：含这些词时不做指数消歧（"沪深300ETF"不是指数本身） */
    private val FUND_NAME_MARKERS = listOf("ETF", "基金", "联接", "指数增强")

    /** 裸码按编码规则推市场（与 PC instrument._prefix_of 同口径）。 */
    fun marketOf(bare: String): String = when {
        bare.startsWith("110") || bare.startsWith("111") || bare.startsWith("113") ||
        bare.startsWith("118") || bare.startsWith("132") -> "sh"   // 沪市可转债
        bare.startsWith("15") || bare.startsWith("16") || bare.startsWith("18") ||
        bare.startsWith("12") || bare.startsWith("00") || bare.startsWith("30") -> "sz"
        bare.firstOrNull() in listOf('6', '5', '9') -> "sh"
        bare.firstOrNull() in listOf('0', '3') -> "sz"
        bare.firstOrNull() in listOf('4', '8') -> "bj"
        else -> "sh"
    }

    /**
     * 权威解析：带 name 证据消歧。
     * @param code 任意形态（裸码/带前缀/QMT码/东财 1.600000）
     * @param name 来源名称，能识别指数时必传
     * @return 带市场前缀 secid（sh600000 / sz000001 / sh000001）
     */
    fun fullCode(code: String, name: String? = null): String {
        val raw = code.trim().lowercase().replace(" ", "")
        if (raw.isEmpty()) return ""
        val n = name?.trim().orEmpty()
        val bare = raw.filter { it.isDigit() }.takeLast(6)

        // ① 指数名证据（排除 ETF/基金派生名、个股反证）
        val isFundName = FUND_NAME_MARKERS.any { n.contains(it, ignoreCase = true) }
        if (n.isNotEmpty() && !isFundName && STOCK_NAME_EVIDENCE.none { n.contains(it) }) {
            for ((key, secid) in INDEX_NAME_EVIDENCE) {
                if (n.contains(key)) return secid
            }
        }
        // ② 已有市场前缀 → 原样返回（幂等）
        if (raw.length > 6 && (raw.startsWith("sh") || raw.startsWith("sz") || raw.startsWith("bj"))) {
            return raw.take(2) + bare
        }
        // ③ 东财 "1.600000"/"0.000001"
        if (raw.matches(Regex("^[01]\\.\\d{6}$"))) {
            return (if (raw[0] == '1') "sh" else "sz") + bare
        }
        // ④ 按编码规则猜（裸码默认值）
        if (bare.length == 6) return marketOf(bare) + bare
        return raw
    }

    /** 兼容旧调用：无 name 的纯代码解析（等于旧 normalizeStockCode 行为）。 */
    fun normalizeStockCode(code: String): String = fullCode(code)
}
