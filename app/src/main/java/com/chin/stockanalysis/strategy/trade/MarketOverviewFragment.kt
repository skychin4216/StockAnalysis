package com.chin.stockanalysis.strategy.trade

import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.text.TextUtils
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.news.NewsFactorEntity
import com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource.Companion.globalIndices
import com.chin.stockanalysis.stock.database.ChinaMarketTradingHours as A股TradingHours
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * ## 工作台 →「行情」页（mode 14，2026-11-08）
 *
 * 市场级信息汇总，替代原「热门行情」顶部的市场温度条：
 * - A股状态（交易中/已收盘/未开盘 + 时间）
 * - 全球指数卡片（来自 EastMoneyHotSectorSource.globalIndices 后台缓存）
 * - 沪深成交额（最近交易日全市场 daily_snapshot.amount 汇总；元→万亿/亿）
 * - 要闻：只保留「中美头部投研机构 / 名人 / 顶级政经」的高价值信息
 *   （复用 TopInstitutionNewsCollector + GlobalNewsCollector + 关键词过滤）
 */
class MarketOverviewFragment : Fragment() {

    private lateinit var statusTv: TextView
    private lateinit var turnoverTv: TextView
    private lateinit var indexRow: LinearLayout
    private lateinit var newsContainer: LinearLayout
    private var job: Job? = null
    private var newsJob: Job? = null

    /** 只保留「名人 / 中美前三投研机构 / 顶级政治 / 顶级经济」的关键词白名单。 */
    private val TOP_KEYWORDS = listOf(
        // 中美投研机构
        "机构研报", "高盛", "摩根", "桥水", "美银", "瑞银", "野村", "花旗", "德意志", "巴克莱", "汇丰", "瑞信",
        "中金", "中信", "华泰", "国泰君安", "招商证券",
        // 名人 / 科技领袖
        "英伟达", "黄仁勋", "特斯拉", "马斯克", "苹果", "库克", "谷歌", "微软", "亚马逊",
        "Meta", "脸书", "OpenAI", "Anthropic", "软银", "孙正义", "巴菲特", "索罗斯",
        "达利欧", "贝索斯", "段永平",
        // 政经人物 / 货币当局
        "拜登", "特朗普", "白宫", "美联储", "鲍威尔", "耶伦", "财政部", "央行",
        "欧央行", "拉加德", "日本央行", "普京", "泽连斯基",
        // 顶级宏观 / 政经主题
        "经济", "政治", "财政", "通胀", "加息", "降息", "利率", "GDP", "就业", "地缘",
        "关税", "贸易战", "制裁", "汇率", "美元", "人民币", "非农", "议息", "衰退",
        "危机", "战争", "冲突", "原油", "黄金", "避险",
        // 采集器打的保底标签
        "政经", "名人", "国际"
    )

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        val root = ScrollView(ctx).apply { setBackgroundColor(Color.parseColor("#F5F6FA")) }

        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dip(12), dip(10), dip(12), dip(16))
        }
        root.addView(box)

        statusTv = TextView(ctx).apply {
            textSize = 12f
            setTextColor(Color.parseColor("#455A64"))
            setTypeface(typeface, Typeface.BOLD)
        }
        box.addView(statusTv)

        turnoverTv = TextView(ctx).apply {
            text = "成交 --"
            textSize = 22f
            setTextColor(Color.parseColor("#1565C0"))
            setTypeface(typeface, Typeface.BOLD)
            setPadding(0, dip(6), 0, dip(8))
        }
        box.addView(turnoverTv)

        box.addView(sectionTitle("全球指数"))
        indexRow = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL }
        box.addView(HorizontalScrollView(ctx).apply {
            isHorizontalScrollBarEnabled = false
            addView(indexRow)
        })

        box.addView(sectionTitle("要闻 · 投研机构 / 名人 / 政经"))
        newsContainer = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        box.addView(newsContainer)

        box.addView(TextView(ctx).apply {
            text = "指数来自后台定时缓存；成交额为最近交易日全市场成交额汇总。要闻只筛选中美头部投研机构、名人及顶级政经信息。"
            textSize = 10f
            setTextColor(Color.parseColor("#90A4AE"))
            setPadding(0, dip(10), 0, 0)
        })

        return root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        startLoop()
        loadCuratedNews()
    }

    private fun startLoop() {
        job?.cancel()
        job = lifecycleScope.launch {
            while (isActive) {
                refreshStatus()
                refreshIndices()
                refreshTurnover()
                val interval = if (A股TradingHours.a股是否交易中()) A股TradingHours.获取刷新间隔() else 60_000L
                delay(interval)
            }
        }
    }

    private fun refreshStatus() {
        if (!isAdded) return
        val status = when (A股TradingHours.a股状态()) {
            A股TradingHours.MarketStatus.交易中 -> "交易中"
            A股TradingHours.MarketStatus.已收盘 -> "已收盘"
            A股TradingHours.MarketStatus.未开盘 -> "未开盘"
            else -> "休市"
        }
        val ts = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date())
        statusTv.text = "$status  $ts"
    }

    private fun refreshIndices() {
        if (!isAdded) return
        val list = globalIndices
        indexRow.removeAllViews()
        if (list.isEmpty()) {
            indexRow.addView(TextView(requireContext()).apply {
                text = "更新中..."
                textSize = 10f
                setTextColor(Color.parseColor("#999999"))
            })
            return
        }
        for (idx in list) {
            val card = LinearLayout(requireContext()).apply {
                orientation = LinearLayout.VERTICAL
                gravity = Gravity.CENTER
                setPadding(dip(10), dip(6), dip(10), dip(6))
                setBackgroundColor(Color.WHITE)
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT
                ).apply { setMargins(dip(3), 0, dip(3), 0) }
            }
            card.addView(TextView(requireContext()).apply {
                text = idx.name
                textSize = 10f
                setTextColor(Color.parseColor("#8A94A6"))
            })
            card.addView(TextView(requireContext()).apply {
                text = String.format(Locale.US, "%.0f", idx.price)
                textSize = 14f
                setTextColor(Color.parseColor("#1A1A2E"))
                setTypeface(typeface, Typeface.BOLD)
            })
            card.addView(TextView(requireContext()).apply {
                val sign = if (idx.changePercent >= 0) "+" else ""
                text = "$sign${"%.2f".format(idx.changePercent)}%"
                textSize = 11f
                setTextColor(if (idx.changePercent >= 0) Color.parseColor("#E53935") else Color.parseColor("#43A047"))
            })
            indexRow.addView(card)
        }
    }

    /** 2026-11-08：口径统一走 MarketTurnover（沪指+深成指；只认覆盖度足够的交易日）。 */
    private fun refreshTurnover() {
        val ctx = context ?: return
        lifecycleScope.launch {
            val snap = com.chin.stockanalysis.common.MarketTurnover.latest(ctx) ?: return@launch
            if (!isAdded) return@launch
            turnoverTv.text = com.chin.stockanalysis.common.MarketTurnover.label(snap.amountYuan)
        }
    }

    // ─── 要闻（投研机构 / 名人 / 政经） ───

    private fun loadCuratedNews() {
        val app = context?.applicationContext ?: return
        newsJob?.cancel()
        newsJob = lifecycleScope.launch {
            // 触发两路采集（内部有「每天最多一次」的 guard，重复调用很轻）
            withContext(Dispatchers.IO) {
                try {
                    com.chin.stockanalysis.news.TopInstitutionNewsCollector(app).updateIfNeeded(forceRefresh = false)
                } catch (_: Exception) { }
                try {
                    com.chin.stockanalysis.news.GlobalNewsCollector(app).updateIfNeeded()
                } catch (_: Exception) { }
            }

            val all = withContext(Dispatchers.IO) {
                try {
                    com.chin.stockanalysis.stock.database.StockDatabase.getInstance(app)
                        .newsFactorDao().getAllActive(300)
                } catch (_: Exception) { emptyList() }
            }
            val curated = all.filter { nf ->
                // A股概念/板块噪声不算「要闻」
                if (nf.sector.endsWith("概念") || nf.sector.endsWith("板块")) return@filter false
                // 两路采集均属高价值来源，直接放行
                val src = nf.source.lowercase()
                if (src == "top10_institution" || src == "global_news") return@filter true
                // 其他来源按关键词白名单过滤
                TOP_KEYWORDS.any { k ->
                    nf.tags.contains(k, ignoreCase = true) || nf.title.contains(k, ignoreCase = true)
                }
            }.sortedByDescending { it.newsDate }.take(8)

            withContext(Dispatchers.Main) { renderNews(curated) }
        }
    }

    private fun renderNews(list: List<NewsFactorEntity>) {
        if (!isAdded) return
        newsContainer.removeAllViews()
        if (list.isEmpty()) {
            newsContainer.addView(TextView(requireContext()).apply {
                text = "暂无要闻（等待采集或网络不可用）"
                textSize = 11f
                setTextColor(Color.parseColor("#90A4AE"))
                setPadding(0, dip(4), 0, dip(4))
            })
            return
        }
        for (nf in list) {
            val card = LinearLayout(requireContext()).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(dip(10), dip(8), dip(10), dip(8))
                setBackgroundColor(Color.WHITE)
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT
                ).apply { setMargins(0, 0, 0, dip(6)) }
                isClickable = true
                setOnClickListener {
                    try {
                        com.chin.stockanalysis.ui.HotNewsDetailFragment().apply { this.newsItem = nf }
                            .show(parentFragmentManager, "hot_news_detail")
                    } catch (_: Exception) { }
                }
            }
            card.addView(TextView(requireContext()).apply {
                text = nf.title
                textSize = 12.5f
                setTextColor(Color.parseColor("#1A1A2E"))
                maxLines = 2
                ellipsize = TextUtils.TruncateAt.END
            })
            card.addView(TextView(requireContext()).apply {
                text = "${tagOf(nf)} · ${nf.newsDate}"
                textSize = 10f
                setTextColor(Color.parseColor("#90A4AE"))
                setPadding(0, dip(3), 0, 0)
            })
            newsContainer.addView(card)
        }
    }

    private fun tagOf(nf: NewsFactorEntity): String = when (nf.source.lowercase()) {
        "top10_institution" -> "🏦 机构研报"
        "global_news" -> "🌍 政经/名人"
        else -> nf.tags.substringBefore(",").ifBlank { "要闻" }
    }

    private fun sectionTitle(t: String): TextView = TextView(requireContext()).apply {
        text = t
        textSize = 12f
        setTextColor(Color.parseColor("#FFB74D"))
        setTypeface(typeface, Typeface.BOLD)
        setPadding(0, dip(12), 0, dip(4))
    }

    private fun dip(v: Int): Int = (v * resources.displayMetrics.density + 0.5f).toInt()

    override fun onDestroyView() {
        job?.cancel(); job = null
        newsJob?.cancel(); newsJob = null
        super.onDestroyView()
    }
}
