package com.chin.stockanalysis.news

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.stock.data.HttpClientProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.Request
import org.json.JSONObject
import java.time.LocalDate
import java.time.format.DateTimeFormatter

/**
 * ## 国际视野新闻因子收集器（政经 + 名人）
 *
 * 抓取新浪财经 7x24 直播（国际政经 / 科技名人浓度高），过滤出「可能影响经济与股市」
 * 的政经 + 名人条目，写入 `news_factors`（source="global_news"，tags 含「政经/名人/国际」），
 * 供 `HotNewsFragment`「国际视野」Tab 展示。
 *
 * 为什么放手机端而不是 PC 端：
 * - PC 守护沙箱外网被墙（新浪/东财/外部新闻拉不到），但手机是真机有公网；
 * - 因此国际视野的政经/名人源由手机直拉，PC 离线也不影响查看。
 * - 与 PC 端 `_news_watch.collect_ext` 的「新浪 7x24」同源同口径，仅消费端不同。
 *
 * 同日同源先清后写，避免重复；整段 try/catch 兜住网络/解析异常，失败仅留痕不影响主流程。
 */
class GlobalNewsCollector(private val context: Context) {

    companion object {
        private const val TAG = "GlobalNews"
        private const val SOURCE = "global_news"
        private const val SINA_URL =
            "https://zhibo.sina.com.cn/api/zhibo/feed?page=1&page_size=40&zhibo_id=152&tag_id=0&dire=f&dpc=1"
        private val DATE_FMT = DateTimeFormatter.ofPattern("yyyy-MM-dd")

        /** 政经 + 名人命中词（其言论/事件可能影响经济与股市） */
        private val HIT_KW = listOf(
            "特朗普", "拜登", "白宫", "美联储", "鲍威尔", "耶伦", "财政部", "央行", "欧央行",
            "拉加德", "日本央行", "植田", "普京", "泽连斯基", "关税", "贸易战", "制裁",
            "汇率", "美元", "人民币", "非农", "议息", "加息", "降息", "通胀", "衰退",
            "GDP", "就业", "地缘", "战争", "冲突", "原油", "黄金", "避险",
            "英伟达", "黄仁勋", "特斯拉", "马斯克", "苹果", "库克", "谷歌", "微软",
            "亚马逊", "Meta", "OpenAI", "Anthropic", "软银", "孙正义", "巴菲特",
            "索罗斯", "达利欧", "贝索斯", "高盛", "摩根", "桥水"
        )

        /** 跳过词（娱乐/体育等非政经名人噪声） */
        private val SKIP_KW = listOf(
            "彩票", "娱乐", "综艺", "明星", "绯闻", "球赛", "世界杯", "奥运", "演唱会", "电影"
        )
    }

    private val db = StockDatabase.getInstance(context)

    /**
     * 拉取并写入国际视野（政经/名人）新闻因子。同日同源先清后写，幂等可重复调用。
     * @return 本次写入的因子列表（失败/为空时返回空）
     */
    suspend fun updateIfNeeded(): List<NewsFactorEntity> =
        withContext(Dispatchers.IO) {
            val today = LocalDate.now().format(DATE_FMT)
            try {
                val items = fetchSinaLive()
                if (items.isEmpty()) {
                    Log.w(TAG, "⚠️ 新浪 7x24 未拉取到条目")
                    return@withContext emptyList()
                }
                val entities = items
                    .filter { t -> HIT_KW.any { k -> k in t } && !SKIP_KW.any { k -> k in t } }
                    .distinct()
                    .take(30)
                    .map { t ->
                        NewsFactorEntity(
                            stockCode = "",
                            companyName = "",
                            title = t.take(120),
                            content = t.take(300),
                            newsDate = today,
                            sentiment = 0,
                            impactStrength = 60,
                            sector = "",
                            tags = "政经,名人,国际",
                            source = SOURCE
                        )
                    }
                if (entities.isNotEmpty()) {
                    db.newsFactorDao().deleteBySourceAndDate(SOURCE, today)
                    db.newsFactorDao().insertAll(entities)
                    Log.i(TAG, "✅ 已保存 ${entities.size} 条国际视野(政经/名人)新闻因子")
                }
                entities
            } catch (e: Exception) {
                Log.w(TAG, "国际视野收集失败(忽略): ${e.message}")
                emptyList()
            }
        }

    /** 抓取新浪财经 7x24 直播文本条目（result.data.feed.list）。 */
    private suspend fun fetchSinaLive(): List<String> {
        return try {
            val request = Request.Builder().url(SINA_URL)
                .addHeader("User-Agent", "Mozilla/5.0 (Linux; Android)")
                .addHeader("Referer", "https://zhibo.sina.com.cn/")
                .build()
            val resp = withTimeoutOrNull(6000) {
                HttpClientProvider.realtimeClient.newCall(request).execute()
            } ?: return emptyList()
            if (!resp.isSuccessful) return emptyList()
            val body = resp.body?.string() ?: return emptyList()
            val obj = JSONObject(body)
            val feed = obj.optJSONObject("result")
                ?.optJSONObject("data")
                ?.optJSONObject("feed")
                ?.optJSONArray("list") ?: return emptyList()
            val out = mutableListOf<String>()
            for (i in 0 until feed.length()) {
                val it = feed.optJSONObject(i) ?: continue
                val t = (it.optString("rich_text").ifBlank { it.optString("content") }).trim()
                if (t.isNotBlank()) out.add(t)
            }
            out
        } catch (e: Exception) {
            Log.w(TAG, "新浪 7x24 解析失败: ${e.message}")
            emptyList()
        }
    }
}
