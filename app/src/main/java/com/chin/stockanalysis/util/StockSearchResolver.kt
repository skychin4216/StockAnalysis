package com.chin.stockanalysis.util

import android.content.Context
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * 股票搜索词 → (完整代码, 名称) 的共享解析器（单一事实源）。
 *
 * 供股池四页（备选池 / 龙头 / 行业 / 概念）搜索框统一复用：
 *  - 联网东财 searchapi（能识别本机表没有的票，如「晋控煤业」）；
 *  - 本地 Trie 兜底（[StockEntityExtractor]）。
 *
 * 2026-11-19：从 WatchlistUnifiedFragment.searchStockOnline / resolveAndAddFromSearch 抽出，
 * 避免四页各写一份网络+解析代码导致口径漂移。返回 null = 无法识别。
 */
object StockSearchResolver {

    data class Result(val code: String, val name: String)

    /** 裸码补全为带前缀完整代码（6/9→sh，0/3→sz，4/8→bj）。 */
    fun fullCodeOf(raw: String): String {
        val s = raw.trim()
        if (s.startsWith("sh", true) || s.startsWith("sz", true) || s.startsWith("bj", true)) return s
        if (s.length == 6 && s.all { it.isDigit() }) {
            val p = when (s[0]) {
                '5', '6', '9' -> "sh"
                '4', '8' -> "bj"
                else -> "sz"
            }
            return p + s
        }
        return s
    }

    /** 联网东财解析搜索词。 */
    private suspend fun online(query: String): Result? = withContext(Dispatchers.IO) {
        try {
            val url = com.chin.stockanalysis.config.DataConfig.eastmoneySearchUrl(query, "14", 5)
            val req = okhttp3.Request.Builder().url(url)
                .addHeader("User-Agent", "Mozilla/5.0").build()
            val resp = com.chin.stockanalysis.stock.data.HttpClientProvider.realtimeClient
                .newCall(req).execute()
            if (!resp.isSuccessful) return@withContext null
            val body = resp.body?.string() ?: return@withContext null
            val root = org.json.JSONObject(body)
            val arr = root.optJSONObject("Data")?.optJSONArray("14")
                ?: root.optJSONObject("QuotationCodeTable")?.optJSONArray("Data")
                ?: return@withContext null
            for (i in 0 until arr.length()) {
                val it = arr.getJSONObject(i)
                val code6 = it.optString("Code", "").trim()
                val nm = it.optString("Name", "").trim()
                if (code6.length == 6 && code6.all { c -> c.isDigit() }) {
                    val market = it.optInt("MarketType", 0)
                    val prefix = when {
                        market == 1 || code6[0] == '6' -> "sh"
                        market == 2 || code6[0] in arrayOf('0', '3') -> "sz"
                        code6[0] in arrayOf('4', '8') -> "bj"
                        else -> "sh"
                    }
                    val full = prefix + code6
                    return@withContext Result(full, StockNameFix.nameOf(full, nm.ifBlank { query }))
                }
            }
            null
        } catch (_: Exception) { null }
    }

    /** 联网优先、本地 Trie 兜底。 */
    suspend fun resolve(query: String, context: Context): Result? {
        val q = query.trim()
        if (q.isEmpty()) return null
        val found = online(q)
        if (found != null) return found
        return try {
            com.chin.stockanalysis.ai.StockEntityExtractor.extract(q, context)
                .firstOrNull { it.code.length == 6 && it.code.all { c -> c.isDigit() } }
                ?.let { r ->
                    val full = fullCodeOf(r.code)
                    Result(full, StockNameFix.nameOf(full, r.name.ifBlank { q }))
                }
        } catch (_: Exception) { null }
    }
}
