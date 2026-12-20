package com.chin.stockanalysis.ui

import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.text.TextUtils
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.*
import android.widget.LinearLayout.LayoutParams
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import com.chin.stockanalysis.news.NewsFactorEntity
import com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource
import com.chin.stockanalysis.stock.database.StockDatabase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * 热点新闻页 v5.0（2026-10-31 重做）
 *
 * 用户口径：
 *  ① 「当日热门 ▼」下拉菜单用得很少 → **整块删除**（含按板块筛选新闻的逻辑、PopupWindow、getTop5HotSectors）。
 *  ② UI 重新设计：分段 Tab（药丸式）+ 卡片列表（左侧情绪色条 / 标题 / 摘要 / 元信息行）。
 *  ③ 「国际视野都是空的」→ 两个根因都修：
 *     (a) 原 root 是 ScrollView，内层垂直布局用 height=0+weight=1 的 contentFrame 取不到高度，
 *         整个内容区高度为 0（三条 Tab 的内容都受影响）→ 改为 LinearLayout 根 + contentFrame weight=1；
 *     (b) 国际视野只在点「⟳」时才拉新浪 7x24（switchToGlobal 走的是无 forceRefresh 分支），
 *         改为「进页面即拉、当天只拉一次、拉到了才记日期」。
 */
class HotNewsFragment : Fragment() {

    private lateinit var recyclerView: RecyclerView
    private lateinit var loadingTv: TextView
    private lateinit var emptyTv: TextView
    private lateinit var subtitleTv: TextView
    private lateinit var tabSectorTv: TextView
    private lateinit var tabNewsTv: TextView
    private lateinit var tabGlobalTv: TextView
    private lateinit var refreshBtn: Button
    private lateinit var sectorContainer: LinearLayout
    private lateinit var globalRecyclerView: RecyclerView
    private lateinit var globalEmptyTv: TextView
    private var showingSectors = true
    private var showingGlobal = false

    /** 国际视野当天是否已成功拉取（避免每次切 Tab 都打新浪接口） */
    private var globalFetchedDate: String? = null

    /** 国际视野关键词：美股研报机构 + 国际名人 + 经济政治（复用 news_factors 的 tags/sector/title 过滤）。 */
    private val GLOBAL_KEYWORDS = listOf(
        // 美股研报机构
        "机构研报", "高盛", "摩根", "桥水", "美银", "瑞银", "野村", "花旗", "摩根士丹利",
        "摩根大通", "德意志", "巴克莱", "汇丰", "瑞信", "大摩", "小摩",
        // 科技名人 / 大行
        "英伟达", "黄仁勋", "特斯拉", "马斯克", "苹果", "库克", "谷歌", "微软", "亚马逊",
        "Meta", "脸书", "OpenAI", "Anthropic", "软银", "孙正义", "巴菲特", "索罗斯",
        "达利欧", "贝索斯", "段永平",
        // 政经人物
        "拜登", "特朗普", "白宫", "美联储", "鲍威尔", "耶伦", "财政部", "国务院", "央行",
        "欧央行", "拉加德", "日本央行", "植田", "普京", "泽连斯基",
        // 宏观 / 政经主题
        "经济", "政治", "财政", "通胀", "加息", "降息", "利率", "GDP", "就业", "地缘",
        "关税", "贸易战", "制裁", "汇率", "美元", "人民币", "非农", "议息", "衰退",
        "危机", "战争", "冲突", "原油", "黄金", "避险",
        // GlobalNewsCollector 打的标签（保底命中）
        "政经", "名人", "国际"
    )

    // ── 配色 ──
    private val C_MAIN = Color.parseColor("#1565C0")
    private val C_MAIN_BG = Color.parseColor("#E8F1FC")
    private val C_TXT = Color.parseColor("#1A1A2E")
    private val C_SUB = Color.parseColor("#6B7280")
    private val C_HINT = Color.parseColor("#9AA3AF")
    private val C_UP = Color.parseColor("#E53935")
    private val C_DOWN = Color.parseColor("#43A047")
    private val C_NEUTRAL = Color.parseColor("#90A4AE")
    private val C_PAGE_BG = Color.parseColor("#F4F6FA")

    private fun dp(v: Int) = (v * resources.displayMetrics.density + 0.5f).toInt()

    private fun rounded(bg: Int, radiusDp: Int): GradientDrawable = GradientDrawable().apply {
        setColor(bg)
        cornerRadius = dp(radiusDp).toFloat()
    }

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(C_PAGE_BG)
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT)
        }

        // ─── Header：三段药丸 Tab + 刷新 ───
        val header = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(10), dp(8), dp(10), dp(8))
            setBackgroundColor(Color.WHITE)
        }
        tabSectorTv = makeTab("今日热门")
        tabNewsTv = makeTab("新闻列表")
        tabGlobalTv = makeTab("国际视野")
        header.addView(tabSectorTv, tabParams())
        header.addView(tabNewsTv, tabParams())
        header.addView(tabGlobalTv, tabParams())
        header.addView(View(ctx).apply { layoutParams = LayoutParams(0, 1, 0.15f) })

        refreshBtn = Button(ctx).apply {
            text = "⟳"; textSize = 15f; setTextColor(Color.WHITE)
            minHeight = 0; minimumHeight = 0; minWidth = 0; minimumWidth = 0
            setPadding(dp(12), dp(5), dp(12), dp(5))
            setBackground(rounded(C_MAIN, 15))
            setOnClickListener {
                when {
                    showingGlobal -> loadGlobalNews(forceRefresh = true)
                    showingSectors -> loadHotSectors(forceRefresh = true)
                    else -> loadNews(forceRefresh = true)
                }
            }
        }
        header.addView(refreshBtn)
        root.addView(header)

        tabSectorTv.setOnClickListener { switchToSectors() }
        tabNewsTv.setOnClickListener { switchToNews() }
        tabGlobalTv.setOnClickListener { switchToGlobal() }

        // ─── 内容区（weight=1，必须有确定高度，否则子 RecyclerView/ScrollView 高度为 0）───
        val contentFrame = FrameLayout(ctx).apply {
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, 0, 1f)
            setBackgroundColor(C_PAGE_BG)
        }

        // ── 今日热门板块（卡片列表，内部自己滚动）──
        sectorContainer = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(12), dp(10), dp(12), dp(24))
        }
        val sectorScroll = ScrollView(ctx).apply {
            isVerticalScrollBarEnabled = false
            addView(sectorContainer)
            visibility = View.VISIBLE
        }
        contentFrame.addView(sectorScroll, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))

        subtitleTv = TextView(ctx).apply {
            text = "涨幅前 10 概念板块 · 领涨个股"
            textSize = 11f; setTextColor(C_HINT)
            setPadding(dp(2), 0, 0, dp(8))
        }
        sectorContainer.addView(subtitleTv)

        // ── 新闻加载提示 / 空态 ──
        loadingTv = TextView(ctx).apply {
            text = "加载中..."; textSize = 12f; setTextColor(C_HINT)
            setPadding(dp(16), dp(16), dp(16), dp(4)); visibility = View.GONE
        }
        contentFrame.addView(loadingTv)
        emptyTv = TextView(ctx).apply {
            text = "暂无热点新闻\nApp 启动后会自动拉取，也可点右上角 ⟳ 重试"
            textSize = 13f; setTextColor(C_HINT)
            gravity = Gravity.CENTER; setPadding(dp(32), dp(64), dp(32), dp(64)); visibility = View.GONE
        }
        contentFrame.addView(emptyTv)
        recyclerView = RecyclerView(ctx).apply {
            layoutManager = LinearLayoutManager(ctx)
            adapter = NewsAdapter(emptyList(), ::onNewsClick, ::onRelatedStocks)
            visibility = View.GONE
        }
        contentFrame.addView(recyclerView, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))

        globalEmptyTv = TextView(ctx).apply {
            text = "国际视野暂无数据\n正在拉取新浪 7x24 政经/名人..." ; textSize = 13f; setTextColor(C_HINT)
            gravity = Gravity.CENTER; setPadding(dp(32), dp(64), dp(32), dp(64)); visibility = View.GONE
        }
        contentFrame.addView(globalEmptyTv)
        globalRecyclerView = RecyclerView(ctx).apply {
            layoutManager = LinearLayoutManager(ctx)
            adapter = NewsAdapter(emptyList(), ::onNewsClick, ::onRelatedStocks)
            visibility = View.GONE
        }
        contentFrame.addView(globalRecyclerView, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))

        // 把 sectorScroll 提到最前，其余覆盖层按需显示
        contentFrame.removeView(sectorScroll)
        contentFrame.addView(sectorScroll, 0, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))

        root.addView(contentFrame)
        updateTabUI()
        loadNews(); loadHotSectors(); startHotSectorRefresh(); loadGlobalNews()
        return root
    }

    private fun tabParams(): LayoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f).apply {
        setMargins(dp(3), 0, dp(3), 0)
    }

    private fun makeTab(label: String): TextView = TextView(requireContext()).apply {
        text = label
        textSize = 13f
        gravity = Gravity.CENTER
        maxLines = 1
        setPadding(dp(6), dp(6), dp(6), dp(6))
    }

    override fun onResume() { super.onResume(); loadHotSectors(); loadGlobalNews() }

    // ─── Tab 切换 ───

    private fun switchToSectors() {
        showingSectors = true; showingGlobal = false
        updateTabUI(); loadHotSectors()
    }

    private fun switchToNews() {
        showingSectors = false; showingGlobal = false
        updateTabUI(); loadNews()
    }

    private fun switchToGlobal() {
        showingSectors = false; showingGlobal = true
        updateTabUI(); loadGlobalNews()
    }

    private fun updateTabUI() {
        if (!isAdded) return
        fun pick(tv: TextView, sel: Boolean) {
            tv.setTextColor(if (sel) Color.WHITE else C_SUB)
            if (sel) tv.setTypeface(null, Typeface.BOLD) else tv.setTypeface(null, Typeface.NORMAL)
            tv.setBackground(rounded(if (sel) C_MAIN else Color.TRANSPARENT, 14))
        }
        pick(tabSectorTv, showingSectors)
        pick(tabNewsTv, !showingSectors && !showingGlobal)
        pick(tabGlobalTv, showingGlobal)

        sectorContainer.parent?.let { (it as? View)?.visibility = if (showingSectors) View.VISIBLE else View.GONE }
        recyclerView.visibility = if (!showingSectors && !showingGlobal) View.VISIBLE else View.GONE
        globalRecyclerView.visibility = if (showingGlobal) View.VISIBLE else View.GONE
        if (!showingSectors) { loadingTv.visibility = View.GONE; emptyTv.visibility = View.GONE }
        if (!showingGlobal) globalEmptyTv.visibility = View.GONE
    }

    // ─── 国际视野 ───

    /** 国际视野：美股研报机构 + 国际名人 + 经济政治。进页面即拉，当天成功拉到过一次就不再打网络。 */
    private fun loadGlobalNews(forceRefresh: Boolean = false) {
        val today = java.time.LocalDate.now().toString()
        val needFetch = forceRefresh || globalFetchedDate != today
        if (showingGlobal) {
            if ((globalRecyclerView.adapter?.itemCount ?: 0) == 0) {
                globalEmptyTv.text = "⏳ 正在拉取国际视野（政经 / 名人）..."
                globalEmptyTv.visibility = View.VISIBLE
                globalRecyclerView.visibility = View.GONE
            }
        }
        viewLifecycleOwner.lifecycleScope.launch {
            val app = context?.applicationContext
            if (needFetch && app != null) {
                val got = withContext(Dispatchers.IO) {
                    var ok = false
                    try {
                        com.chin.stockanalysis.news.TopInstitutionNewsCollector(app)
                            .updateIfNeeded(forceRefresh = true)
                    } catch (_: Exception) {}
                    try {
                        ok = com.chin.stockanalysis.news.GlobalNewsCollector(app).updateIfNeeded().isNotEmpty()
                    } catch (_: Exception) {}
                    ok
                }
                if (got) globalFetchedDate = today
            }
            val all = withContext(Dispatchers.IO) {
                try {
                    StockDatabase.getInstance(requireContext()).newsFactorDao().getAllActive(300)
                } catch (_: Exception) { emptyList() }
            }
            val kw = GLOBAL_KEYWORDS
            val filtered = all.filter { nf ->
                val fromGlobal = nf.source.equals("global_news", ignoreCase = true) ||
                    nf.tags.contains("国际", ignoreCase = true) ||
                    nf.tags.contains("政经", ignoreCase = true) ||
                    nf.tags.contains("名人", ignoreCase = true)
                if (fromGlobal) return@filter true
                // A股概念板块（苹果概念/特斯拉概念/黄金概念）不算国际新闻
                if (nf.sector.endsWith("概念") || nf.sector.endsWith("板块")) return@filter false
                kw.any { k -> nf.tags.contains(k, ignoreCase = true) || nf.title.contains(k, ignoreCase = true) }
            }.sortedByDescending { it.newsDate }
            withContext(Dispatchers.Main) {
                if (!isAdded || !showingGlobal) return@withContext
                if (filtered.isEmpty()) {
                    globalEmptyTv.text = "国际视野暂无数据\n（新浪 7x24 未命中政经/名人，或网络不可用）"
                    globalEmptyTv.visibility = View.VISIBLE
                    globalRecyclerView.visibility = View.GONE
                } else {
                    globalEmptyTv.visibility = View.GONE
                    globalRecyclerView.visibility = View.VISIBLE
                    (globalRecyclerView.adapter as? NewsAdapter)?.update(filtered)
                }
            }
        }
    }

    // ─── 今日热门板块（卡片） ───

    private data class HotSectorRow(
        val name: String,
        val code: String,
        val changePercent: Double,
        val mainNetInflow: Double,
        val leaders: List<EastMoneyHotSectorSource.LeaderStock>
    )

    private fun loadHotSectors(forceRefresh: Boolean = false) {
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            val rows = fetchHotSectorRows()
            withContext(Dispatchers.Main) {
                if (!isAdded) return@withContext
                renderHotSectors(rows)
            }
        }
    }

    /** 涨幅前 10 概念板块 + 每个板块领涨前 3 只成分股 */
    private suspend fun fetchHotSectorRows(): List<HotSectorRow> {
        var hot = EastMoneyHotSectorSource.conceptSectors.sortedByDescending { it.changePercent }.take(10)
        if (hot.isEmpty()) {
            try {
                hot = EastMoneyHotSectorSource().fetchSectorsByTypeDirect(type = 3, topN = 10)
                    .sortedByDescending { it.changePercent }.take(10)
            } catch (_: Exception) {}
        }
        if (hot.isEmpty()) return emptyList()
        val source = EastMoneyHotSectorSource()
        val out = ArrayList<HotSectorRow>(hot.size)
        for (s in hot) {
            val leaders = try { source.fetchSectorLeaders(s.code, 3) } catch (_: Exception) { emptyList() }
            out.add(HotSectorRow(s.name, s.code, s.changePercent, s.mainNetInflow, leaders))
        }
        return out
    }

    private fun renderHotSectors(rows: List<HotSectorRow>) {
        sectorContainer.removeAllViews()
        val stamp = java.text.SimpleDateFormat("HH:mm", java.util.Locale.getDefault())
            .format(java.util.Date())
        subtitleTv = TextView(requireContext()).apply {
            text = "涨幅前 ${rows.size} 概念板块 · 领涨个股 · 更新 $stamp"
            textSize = 11f; setTextColor(C_HINT)
            setPadding(dp(2), 0, 0, dp(8))
        }
        sectorContainer.addView(subtitleTv)
        if (rows.isEmpty()) {
            sectorContainer.addView(TextView(requireContext()).apply {
                text = "暂无热门板块数据"; textSize = 12f; setTextColor(C_HINT)
                setPadding(dp(2), dp(20), dp(2), dp(8))
            })
            return
        }
        rows.forEach { sectorContainer.addView(buildSectorCard(it)) }
    }

    private fun buildSectorCard(r: HotSectorRow): LinearLayout {
        val ctx = requireContext()
        val card = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(12), dp(10), dp(12), dp(10))
            setBackground(rounded(Color.WHITE, 10))
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply {
                setMargins(0, 0, 0, dp(8))
            }
            setOnClickListener {
                if (r.code.isNotBlank()) {
                    val d = SectorDetailFragment.newInstance(r.name, r.code)
                    activity?.supportFragmentManager?.beginTransaction()
                        ?.replace(android.R.id.content, d)?.addToBackStack(null)?.commit()
                }
            }
        }
        val head = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
        }
        head.addView(TextView(ctx).apply {
            text = r.name; textSize = 14f; setTypeface(null, Typeface.BOLD); setTextColor(C_TXT)
            maxLines = 1; ellipsize = TextUtils.TruncateAt.END
            layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)
        })
        val up = r.changePercent >= 0
        head.addView(TextView(ctx).apply {
            text = "${if (up) "+" else ""}${"%.2f".format(r.changePercent)}%"
            textSize = 14f; setTypeface(null, Typeface.BOLD)
            setTextColor(if (up) C_UP else C_DOWN)
            setPadding(dp(8), 0, dp(8), 0)
        })
        head.addView(TextView(ctx).apply {
            val f = r.mainNetInflow
            text = "${if (f >= 0) "+" else ""}${"%.1f".format(f)}亿"
            textSize = 11f; setTextColor(if (f >= 0) C_UP else C_DOWN)
        })
        card.addView(head)

        if (r.leaders.isNotEmpty()) {
            val line = StringBuilder("领涨  ")
            r.leaders.forEachIndexed { i, s ->
                if (i > 0) line.append("   ")
                line.append(s.name).append(" ")
                line.append(if (s.changePercent >= 0) "+" else "")
                line.append("%.2f".format(s.changePercent)).append("%")
            }
            card.addView(TextView(ctx).apply {
                text = line.toString(); textSize = 11f; setTextColor(C_SUB)
                maxLines = 1; ellipsize = TextUtils.TruncateAt.END
                setPadding(0, dp(5), 0, 0)
            })
        }
        return card
    }

    private fun startHotSectorRefresh() {
        viewLifecycleOwner.lifecycleScope.launch {
            while (isActive) {
                delay(5 * 60_000L)
                if (showingSectors) loadHotSectors()
            }
        }
    }

    // ─── 新闻列表 ───

    private fun loadNews(forceRefresh: Boolean = false) {
        if (!showingSectors && !showingGlobal) {
            loadingTv.text = if (forceRefresh) "⏳ 正在搜索最新新闻..." else "加载中..."
            loadingTv.visibility = View.VISIBLE
            recyclerView.visibility = View.GONE; emptyTv.visibility = View.GONE
        }
        viewLifecycleOwner.lifecycleScope.launch {
            val hasLocalData = withContext(Dispatchers.IO) {
                try { StockDatabase.getInstance(requireContext()).newsFactorDao().getAllActive(1).isNotEmpty() } catch (_: Exception) { false }
            }
            if (forceRefresh || !hasLocalData) {
                withContext(Dispatchers.IO) {
                    try {
                        com.chin.stockanalysis.news.HotSectorNewsUpdater(requireContext())
                            .updateIfNeeded(forceRefresh = forceRefresh)
                    } catch (_: Exception) {}
                }
            }
            // 每个板块最多 8 条，再按时间倒序全量合并
            val news = withContext(Dispatchers.IO) {
                try {
                    StockDatabase.getInstance(requireContext()).newsFactorDao().getAllActive(200)
                } catch (_: Exception) { emptyList() }
            }.groupBy { it.sector.takeIf { s -> s.isNotBlank() } ?: "其他" }
                .flatMap { (_, items) -> items.sortedByDescending { it.newsDate }.take(8) }
                .sortedByDescending { it.newsDate }

            withContext(Dispatchers.Main) {
                if (!isAdded || showingSectors) return@withContext
                loadingTv.visibility = View.GONE
                if (news.isEmpty()) {
                    emptyTv.visibility = View.VISIBLE; recyclerView.visibility = View.GONE
                } else {
                    emptyTv.visibility = View.GONE; recyclerView.visibility = View.VISIBLE
                    (recyclerView.adapter as? NewsAdapter)?.update(news)
                }
            }
        }
    }

    private fun onNewsClick(news: NewsFactorEntity) {
        HotNewsDetailFragment().apply { this.newsItem = news }.show(parentFragmentManager, "hot_news_detail")
    }

    private fun onRelatedStocks(news: NewsFactorEntity) {
        HotNewsDetailFragment().apply {
            this.newsItem = news; this.openStockTab = true
        }.show(parentFragmentManager, "hot_news_stocks")
    }

    // ─── 新闻卡片 ───

    inner class NewsAdapter(
        private var items: List<NewsFactorEntity>,
        private val onItemClick: (NewsFactorEntity) -> Unit,
        private val onRelatedStocks: (NewsFactorEntity) -> Unit
    ) : RecyclerView.Adapter<NewsAdapter.VH>() {

        fun update(newItems: List<NewsFactorEntity>) { items = newItems; notifyDataSetChanged() }

        override fun onCreateViewHolder(parent: ViewGroup, vt: Int): VH = VH(createCard(parent))

        override fun onBindViewHolder(h: VH, i: Int) = h.bind(items[i], onItemClick, onRelatedStocks)

        override fun getItemCount() = items.size

        /** 卡片 = 左侧 3dp 情绪色条 + 右侧内容竖排 */
        private fun createCard(parent: ViewGroup): LinearLayout {
            val ctx = parent.context
            return LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                setBackground(rounded(Color.WHITE, 10))
                elevation = 1.5f
                layoutParams = RecyclerView.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
                ).apply { setMargins(dp(12), dp(5), dp(12), dp(5)) }
            }
        }

        inner class VH(val card: LinearLayout) : RecyclerView.ViewHolder(card) {
            fun bind(news: NewsFactorEntity, onClick: (NewsFactorEntity) -> Unit, onRelated: (NewsFactorEntity) -> Unit) {
                card.removeAllViews()
                val ctx = card.context
                val barColor = when {
                    news.sentiment > 0 -> C_UP
                    news.sentiment < 0 -> C_DOWN
                    else -> C_NEUTRAL
                }
                card.addView(View(ctx).apply {
                    setBackgroundColor(barColor)
                    layoutParams = LayoutParams(dp(3), LayoutParams.MATCH_PARENT)
                })

                val body = LinearLayout(ctx).apply {
                    orientation = LinearLayout.VERTICAL
                    setPadding(dp(12), dp(11), dp(12), dp(11))
                    layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)
                }
                // 2026-12-13：消息等级徽标（S/A/B/C）放标题前，一眼看出该不该细看
                val grade = com.chin.stockanalysis.news.NewsGrade.of(news)
                val titleRow = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                }
                titleRow.addView(TextView(ctx).apply {
                    text = grade.level; textSize = 11f; setTextColor(Color.WHITE)
                    setTypeface(null, Typeface.BOLD)
                    setBackground(rounded(grade.color, 4))
                    setPadding(dp(6), dp(1), dp(6), dp(1))
                    layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT)
                        .apply { marginEnd = dp(6) }
                })
                titleRow.addView(TextView(ctx).apply {
                    text = news.title; textSize = 14f
                    setTypeface(null, Typeface.BOLD); setTextColor(C_TXT)
                    maxLines = 2; ellipsize = TextUtils.TruncateAt.END
                    setLineSpacing(0f, 1.25f)
                    layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)
                })
                body.addView(titleRow)
                if (news.content.isNotBlank() && news.content != news.title) {
                    body.addView(TextView(ctx).apply {
                        text = news.content; textSize = 12f; setTextColor(C_SUB)
                        maxLines = 2; ellipsize = TextUtils.TruncateAt.END
                        setPadding(0, dp(4), 0, 0)
                        setLineSpacing(0f, 1.2f)
                    })
                }

                val meta = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                    setPadding(0, dp(7), 0, 0)
                }
                meta.addView(TextView(ctx).apply {
                    text = news.newsDate; textSize = 10f; setTextColor(C_HINT)
                    maxLines = 1
                })
                if (news.sector.isNotBlank()) {
                    meta.addView(TextView(ctx).apply {
                        text = news.sector; textSize = 10f; setTextColor(C_MAIN)
                        maxLines = 1; ellipsize = TextUtils.TruncateAt.END
                        setPadding(dp(7), dp(2), dp(7), dp(2))
                        setBackground(rounded(C_MAIN_BG, 8))
                        layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply {
                            marginStart = dp(7)
                        }
                    })
                }
                meta.addView(View(ctx).apply { layoutParams = LayoutParams(0, 1, 1f) })
                meta.addView(TextView(ctx).apply {
                    text = "相关股票 →"; textSize = 11f
                    setTextColor(Color.parseColor("#E65100")); setTypeface(null, Typeface.BOLD)
                    setPadding(dp(8), dp(3), dp(8), dp(3))
                    setBackground(rounded(Color.parseColor("#FFF3E0"), 9))
                    setOnClickListener { onRelated(news) }
                })
                body.addView(meta)
                card.addView(body)
                card.setOnClickListener { onClick(news) }
            }
        }
    }
}
