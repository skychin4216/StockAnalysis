package com.chin.stockanalysis.common

import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.util.Log
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.ai.AiProviderSelector
import com.chin.stockanalysis.stock.data.sources.StockNewsFetcher
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.ui.Message
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlin.coroutines.resume

/**
 * 荐股卡片「报告」辅助：板块查询、近一周新闻抓取、AI 消息面分析、报告弹窗。
 * 供 SsaHybridFragment / BollingerFragment 共用。
 */
object StockReportHelper {

    private const val TAG = "StockReportHelper"
    private val RED = Color.parseColor("#E53935")
    private val GREEN = Color.parseColor("#43A047")
    private fun black(ctx: Context) = com.chin.stockanalysis.config.UiTheme.textPrimary(ctx)
    private fun gray(ctx: Context) = com.chin.stockanalysis.config.UiTheme.textSecondary(ctx)

    private fun dp(ctx: Context, v: Int): Int =
        (v * ctx.resources.displayMetrics.density).toInt()

    /** 个股所属板块（取第一个非「其他」的板块，找不到返回 null） */
    suspend fun getSector(context: Context, code: String): String? = withContext(Dispatchers.IO) {
        runCatching {
            val db = StockDatabase.getInstance(context)
            val names = db.sectorStockDao().getSectorNamesByStockCode(code)
            names.firstOrNull { it.isNotBlank() && it != "其他" } ?: names.firstOrNull()
        }.getOrNull()
    }

    /** 抓取个股即时新闻上下文（公告/财联社/东财/雪球/资金流） */
    suspend fun fetchNews(code: String, name: String): StockNewsFetcher.StockNewsContext =
        StockNewsFetcher().fetchStockContext(code, name)

    /**
     * 调用 LLM 对近一周消息做简要分析（利好/利空/中性 + 关键事件）。
     * 失败返回空串。
     */
    suspend fun aiAnalyzeNews(
        context: Context,
        code: String,
        name: String,
        sector: String?,
        news: StockNewsFetcher.StockNewsContext
    ): String = withContext(Dispatchers.IO) {
        val provider = AiProviderSelector.getProvider(
            context = context,
            scenario = AiProviderSelector.AiScenario.CHAT_AGENT
        ) ?: return@withContext ""
        val prompt = buildString {
            appendLine("请对以下股票最近一周的相关消息做简要分析，输出 3~6 条要点：")
            appendLine("股票：$name ($code)")
            if (!sector.isNullOrBlank()) appendLine("所属板块：$sector")
            appendLine()
            appendLine("【公告】")
            news.announcements.take(5).forEach { appendLine("- [${it.date}] ${it.title}") }
            appendLine("【东方财富新闻】")
            news.eastNews.take(8).forEach { appendLine("- [${it.date}] ${it.title}（${it.source}）") }
            if (news.capitalFlow.mainNetInflow != 0.0) {
                val sign = if (news.capitalFlow.mainNetInflow > 0) "+" else ""
                appendLine("【近5日主力资金净额】$sign${"%.2f".format(news.capitalFlow.mainNetInflow)}万元")
            }
            appendLine()
            appendLine("请用中文，按「利好 / 利空 / 中性 / 关注风险」分类，每条不超过 40 字，不要编造数据。")
        }
        try {
            suspendCancellableCoroutine<String> { cont ->
                cont.invokeOnCancellation { provider.cancel() }
                provider.sendMessageStream(
                    messages = listOf(Message(content = prompt, isUser = true)),
                    systemPrompt = "你是A股消息面分析助手，只基于提供的新闻做客观分析，不构成投资建议。",
                    onSuccess = { },
                    onComplete = { full -> if (cont.isActive) cont.resume(full) },
                    onError = { err ->
                        Log.w(TAG, "AI 分析失败: $err")
                        if (cont.isActive) cont.resume("")
                    }
                )
            }
        } catch (e: Exception) {
            Log.w(TAG, "AI 分析异常: ${e.message}")
            ""
        }
    }

    /**
     * 打开「报告」弹窗：异步抓取近一周消息，展示板块/消息/资金流，可点 AI 分析。
     * 供 SsaHybridFragment / BollingerFragment 共用。
     */
    fun showReportDialog(fragment: Fragment, code: String, name: String, sector: String?) {
        val ctx = fragment.requireContext()
        val scroll = ScrollView(ctx)
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(ctx, 16), dp(ctx, 12), dp(ctx, 16), dp(ctx, 12))
        }
        scroll.addView(box)

        box.addView(TextView(ctx).apply {
            text = "📋 $name（$code）"; textSize = 17f; setTextColor(black(ctx))
            setTypeface(typeface, Typeface.BOLD)
        })
        val sectorTv = TextView(ctx).apply {
            text = "🏷 所属板块：${sector ?: "查询中…"}"; textSize = 12f; setTextColor(gray(ctx))
            setPadding(0, dp(ctx, 4), 0, dp(ctx, 4))
        }
        box.addView(sectorTv)
        val loadingTv = TextView(ctx).apply {
            text = "⏳ 正在抓取近一周消息…"; textSize = 12f; setTextColor(gray(ctx))
            setPadding(0, dp(ctx, 6), 0, dp(ctx, 6))
        }
        box.addView(loadingTv)

        val aiBtn = Button(ctx).apply {
            text = "🤖 AI 分析消息面"; textSize = 12f; setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#1565C0"))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(ctx, 36)).apply { topMargin = dp(ctx, 6) }
            isEnabled = false
        }
        val aiTv = TextView(ctx).apply {
            textSize = 12f; setTextColor(Color.parseColor("#1B5E20"))
            setPadding(dp(ctx, 6), dp(ctx, 6), dp(ctx, 6), dp(ctx, 6))
            setBackgroundColor(Color.parseColor("#E8F5E9"))
            visibility = View.GONE
        }
        box.addView(aiBtn)
        box.addView(aiTv)

        val dlg = android.app.AlertDialog.Builder(ctx)
            .setView(scroll)
            .setNegativeButton("关闭", null)
            .create()

        fragment.lifecycleScope.launch {
            val sec = sector ?: getSector(ctx, code)
            sectorTv.text = "🏷 所属板块：${sec ?: "未知"}"
            val news = withContext(Dispatchers.IO) {
                runCatching { fetchNews(code, name) }.getOrNull()
            }
            box.removeView(loadingTv)
            if (news == null) {
                box.addView(TextView(ctx).apply {
                    text = "⚠️ 消息抓取失败，请检查网络"; textSize = 12f; setTextColor(RED)
                })
            } else {
                data class Item(val date: String, val title: String, val source: String)
                val all = ArrayList<Item>()
                news.announcements.forEach { all.add(Item(it.date, it.title, "公告")) }
                news.eastNews.forEach { all.add(Item(it.date, it.title, it.source)) }
                all.sortByDescending { it.date }
                box.addView(TextView(ctx).apply {
                    text = "📰 近一周相关消息（${all.size} 条）"; textSize = 13f; setTextColor(black(ctx))
                    setTypeface(typeface, Typeface.BOLD); setPadding(0, dp(ctx, 8), 0, dp(ctx, 4))
                })
                if (all.isEmpty()) {
                    box.addView(TextView(ctx).apply {
                        text = "暂无相关消息"; textSize = 12f; setTextColor(gray(ctx))
                    })
                } else {
                    all.take(15).forEach { itm ->
                        box.addView(TextView(ctx).apply {
                            text = "· [${itm.date}] ${itm.title}（${itm.source}）"
                            textSize = 11.5f; setTextColor(Color.parseColor("#424242"))
                            setPadding(dp(ctx, 2), dp(ctx, 3), dp(ctx, 2), dp(ctx, 3))
                        })
                    }
                }
                if (news.capitalFlow.mainNetInflow != 0.0) {
                    val sign = if (news.capitalFlow.mainNetInflow > 0) "+" else ""
                    box.addView(TextView(ctx).apply {
                        text = "💰 近5日主力资金净额：$sign${"%.2f".format(news.capitalFlow.mainNetInflow)} 万元"
                        textSize = 12f
                        setTextColor(if (news.capitalFlow.mainNetInflow > 0) RED else GREEN)
                        setPadding(0, dp(ctx, 6), 0, dp(ctx, 2))
                    })
                }
                aiBtn.isEnabled = true
                aiBtn.setOnClickListener {
                    aiBtn.isEnabled = false
                    aiTv.visibility = View.VISIBLE
                    aiTv.text = "🤖 AI 分析中…"
                    fragment.lifecycleScope.launch {
                        val res = withContext(Dispatchers.IO) {
                            aiAnalyzeNews(ctx, code, name, sec, news)
                        }
                        aiTv.text = if (res.isBlank()) "⚠️ AI 分析失败，请重试" else res
                        aiBtn.isEnabled = true
                    }
                }
            }
        }
        dlg.show()
    }
}

