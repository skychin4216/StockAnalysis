package com.chin.stockanalysis.stock.data.sources

import android.util.Log
import com.chin.stockanalysis.config.DataConfig
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.Request
import com.chin.stockanalysis.stock.data.HttpClientProvider
import org.json.JSONArray
import org.json.JSONObject
import java.net.URLEncoder

/**
 * ## 即时股票资料爬虫
 *
 * 数据来源（2026-11 验证可用）：
 * 1. 东方财富公告 (`np-anotice-stock.eastmoney.com`) — 替代失效的 cninfo
 * 2. 东方财富 web 搜索新闻 (`search-api-web.eastmoney.com`) — 替代失效的 cls/eastmoney search
 * 3. 东方财富资金流向 (`push2delay.eastmoney.com`)
 *
 * 雪球/财联社接口需 Cookie/Token，已弃用。
 */
class StockNewsFetcher {

    companion object {
        private const val TAG = "StockNewsFetcher"
    }

    private val client = HttpClientProvider.webScrapeClient

    suspend fun fetchStockContext(
        stockCode: String,
        stockName: String
    ): StockNewsContext = withContext(Dispatchers.IO) {
        val pureCode = stockCode.removePrefix("sh").removePrefix("sz").removePrefix("bj")
        Log.i(TAG, "开始获取 $stockName ($stockCode) 的即时数据")

        val announcements = fetchAnnouncements(pureCode)
        val eastNews = fetchEastMoneyNews(stockName)
        val capitalFlow = fetchCapitalFlow(pureCode)

        StockNewsContext(
            stockCode = stockCode,
            stockName = stockName,
            announcements = announcements,
            clsNews = emptyList(),
            eastNews = eastNews,
            xueqiuHot = emptyList(),
            capitalFlow = capitalFlow,
            fetchTime = System.currentTimeMillis()
        )
    }

    // ═══════════════════════════════════════════════════
    // 1. 东方财富公告
    // ═══════════════════════════════════════════════════

    private suspend fun fetchAnnouncements(stockCode: String): List<Announcement> {
        return try {
            val url = "${DataConfig.eastmoneyAnotice}?" +
                "cb=jQuery&sr=-1&page_size=5&page_index=1" +
                "&ann_type=A&client_source=web&stock_list=$stockCode"
            val request = Request.Builder()
                .url(url)
                .addHeader("Referer", DataConfig.eastmoneyData)
                .build()
            val response = client.newCall(request).execute()
            if (!response.isSuccessful) return emptyList()
            val body = response.body?.string() ?: return emptyList()
            parseAnnouncements(body)
        } catch (e: Exception) {
            Log.w(TAG, "东财公告获取失败: ${e.message}")
            emptyList()
        }
    }

    private fun parseAnnouncements(body: String): List<Announcement> {
        return try {
            val json = if (body.startsWith("jQuery")) {
                val s = body.indexOf('(')
                val e = body.lastIndexOf(')')
                if (s < 0 || e <= s) return emptyList()
                body.substring(s + 1, e)
            } else body
            val root = JSONObject(json)
            val list = root.optJSONObject("data")?.optJSONArray("list") ?: return emptyList()
            val results = mutableListOf<Announcement>()
            for (i in 0 until minOf(list.length(), 5)) {
                val item = list.getJSONObject(i)
                val title = item.optString("title", "").trim()
                if (title.isBlank()) continue
                val date = item.optString("notice_date", "").take(10)
                results.add(Announcement(title = title, date = date, summary = ""))
            }
            results
        } catch (_: Exception) { emptyList() }
    }

    // ═══════════════════════════════════════════════════
    // 2. 东方财富 web 搜索新闻
    // ═══════════════════════════════════════════════════

    private suspend fun fetchEastMoneyNews(stockName: String): List<NewsItem> {
        return try {
            val encoded = URLEncoder.encode(stockName, "UTF-8")
            val param = buildString {
                append("{")
                append("\"uid\":\"\",")
                append("\"keyword\":\"$stockName\",")
                append("\"type\":[\"cmsArticleWebOld\"],")
                append("\"client\":\"web\",\"clientType\":\"web\",\"clientVersion\":\"curr\",")
                append("\"param\":{\"cmsArticleWebOld\":{")
                append("\"searchScope\":\"default\",\"sort\":\"default\",")
                append("\"pageIndex\":1,\"pageSize\":8,")
                append("\"preTag\":\"<em>\",\"postTag\":\"</em>\"")
                append("}}}")
            }
            val paramEnc = URLEncoder.encode(param, "UTF-8")
            val url = "${DataConfig.eastmoneySearchApiWeb}?cb=jQuery&param=$paramEnc"
            val request = Request.Builder()
                .url(url)
                .addHeader("Referer", "https://so.eastmoney.com")
                .build()
            val response = client.newCall(request).execute()
            if (!response.isSuccessful) return emptyList()
            val body = response.body?.string() ?: return emptyList()
            parseEastNews(body)
        } catch (e: Exception) {
            Log.w(TAG, "东方财富新闻获取失败: ${e.message}")
            emptyList()
        }
    }

    private fun parseEastNews(body: String): List<NewsItem> {
        return try {
            val json = if (body.startsWith("jQuery")) {
                val s = body.indexOf('(')
                val e = body.lastIndexOf(')')
                if (s < 0 || e <= s) return emptyList()
                body.substring(s + 1, e)
            } else body
            val root = JSONObject(json)
            val arr = root.optJSONObject("result")?.optJSONArray("cmsArticleWebOld") ?: return emptyList()
            val results = mutableListOf<NewsItem>()
            for (i in 0 until minOf(arr.length(), 8)) {
                val item = arr.getJSONObject(i)
                val title = item.optString("title", "")
                    .replace("<em>", "").replace("</em>", "").trim()
                if (title.isBlank()) continue
                results.add(NewsItem(
                    title = title.take(100),
                    source = item.optString("mediaName", "东方财富"),
                    date = item.optString("date", "").take(10),
                    url = item.optString("url", "")
                ))
            }
            results
        } catch (_: Exception) { emptyList() }
    }

    // ═══════════════════════════════════════════════════
    // 3. 东方财富 — 资金流向
    // ═══════════════════════════════════════════════════

    private suspend fun fetchCapitalFlow(stockCode: String): CapitalFlowData {
        return try {
            val market: Int = if (stockCode.startsWith("6")) 1 else 0
            val url = "${DataConfig.eastmoneyPush2}/stock/fflow/kline/get?" +
                "secid=$market.$stockCode&fields1=f1,f2,f3&fields2=f51,f52,f53,f54&klt=1&lmt=5"
            val request = Request.Builder()
                .url(url)
                .addHeader("Referer", DataConfig.eastmoneyData)
                .build()
            val response = client.newCall(request).execute()
            if (!response.isSuccessful) return CapitalFlowData()
            val body = response.body?.string() ?: return CapitalFlowData()
            parseCapitalFlow(body)
        } catch (e: Exception) {
            Log.w(TAG, "资金流向获取失败: ${e.message}")
            CapitalFlowData()
        }
    }

    private fun parseCapitalFlow(json: String): CapitalFlowData {
        try {
            val root = JSONObject(json)
            val data = root.optJSONObject("data") ?: return CapitalFlowData()
            val klines = data.optJSONArray("klines") ?: return CapitalFlowData()
            var totalMainInflow = 0.0
            var totalMainOutflow = 0.0
            for (i in 0 until klines.length()) {
                val line = klines.getString(i)
                val parts = line.split(",")
                if (parts.size >= 4) {
                    totalMainInflow += parts[2].toDoubleOrNull() ?: 0.0
                    totalMainOutflow += parts[3].toDoubleOrNull() ?: 0.0
                }
            }
            return CapitalFlowData(
                mainNetInflow = totalMainInflow - totalMainOutflow,
                mainInflow = totalMainInflow,
                mainOutflow = totalMainOutflow
            )
        } catch (_: Exception) { return CapitalFlowData() }
    }

    // ═══════════════════════════════════════════════════
    // 数据模型
    // ═══════════════════════════════════════════════════

    data class StockNewsContext(
        val stockCode: String,
        val stockName: String,
        val announcements: List<Announcement>,
        val clsNews: List<NewsItem>,
        val eastNews: List<NewsItem>,
        val xueqiuHot: List<NewsItem>,
        val capitalFlow: CapitalFlowData,
        val fetchTime: Long = System.currentTimeMillis()
    ) {
        fun toPromptInjection(): String = buildString {
            appendLine()
            appendLine("【最新实时市场数据】(以下数据为系统实时从权威来源获取)")
            val timeStr = java.text.SimpleDateFormat("yyyy-MM-dd HH:mm:ss", java.util.Locale.getDefault())
                .format(java.util.Date(fetchTime))
            appendLine("数据获取时间: $timeStr")

            if (announcements.isNotEmpty()) {
                appendLine()
                appendLine("### 📋 公告（东方财富）")
                announcements.forEachIndexed { i, a ->
                    appendLine("${i + 1}. [${a.date}] ${a.title}")
                }
            }

            if (eastNews.isNotEmpty()) {
                appendLine()
                appendLine("### 📰 东方财富新闻")
                eastNews.forEachIndexed { i, n ->
                    appendLine("${i + 1}. [${n.source}|${n.date}] ${n.title}")
                }
            }

            if (capitalFlow.mainNetInflow != 0.0) {
                appendLine()
                appendLine("### 💰 近5日资金流向")
                val emoji = if (capitalFlow.mainNetInflow > 0) "📈" else "📉"
                val sign = if (capitalFlow.mainNetInflow > 0) "+" else ""
                appendLine("$emoji 主力资金净额: $sign${"%.2f".format(capitalFlow.mainNetInflow)}万元")
            }

            appendLine()
            appendLine("请基于以上实时数据进行分析，不要使用训练数据中的旧信息。")
        }
    }

    data class Announcement(
        val title: String,
        val date: String,
        val summary: String
    )

    data class NewsItem(
        val title: String,
        val source: String,
        val date: String,
        val url: String
    )

    data class CapitalFlowData(
        val mainNetInflow: Double = 0.0,
        val mainInflow: Double = 0.0,
        val mainOutflow: Double = 0.0
    )
}
