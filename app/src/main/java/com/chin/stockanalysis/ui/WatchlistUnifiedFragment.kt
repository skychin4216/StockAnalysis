package com.chin.stockanalysis.ui

import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
import android.app.AlertDialog
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.*
import androidx.activity.result.contract.ActivityResultContracts
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.agent.v2.ProfitQualityAnalyzer
import com.chin.stockanalysis.agent.v2.ProfitQualityLevel
import com.chin.stockanalysis.agent.v2.PositionWaterValve
import com.chin.stockanalysis.ai.AiProviderPool
import com.chin.stockanalysis.stock.database.AiSelectedStockEntity
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.stock.database.UserWatchlistEntity
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.data.CandidatePool
import com.chin.stockanalysis.strategy.data.HistoricalDataFetcher
import com.chin.stockanalysis.strategy.data.LeaderStockPool
import com.chin.stockanalysis.strategy.data.TrendScanMemoryPool
import com.chin.stockanalysis.strategy.market.MarketAnalyzer
import com.chin.stockanalysis.strategy.trade.AutoTradePortfolioEngine
import com.chin.stockanalysis.common.StockDataService
import com.chin.stockanalysis.common.StockTableHelper
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.text.TextRecognition
import com.google.mlkit.vision.text.chinese.ChineseTextRecognizerOptions
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.Job
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.concurrent.ConcurrentHashMap

/**
 * ## 精选股票 统一页面
 *
 * 顶部三个切换按钮：⭐ 自选 | 🤖 AI精选 | 🎯 备选池
 * 共用同一个表格 View，切换时仅刷新数据源：
 *
 * | 股票名称 | 现价 | 涨幅 | 涨跌 |
 * | 603629   | 12.50| +3.2%| +0.39|
 *
 * - 自选模式：读取 user_watchlist 表
 * - AI精选模式：读取 ai_selected_stock 表，当天数据
 * - 备选池模式：CandidatePool.getPool() → 核心龙头 + AI热门板块龙头
 */
class WatchlistUnifiedFragment : Fragment() {

    private lateinit var rootLayout: LinearLayout
    private lateinit var selfSelectBtn: TextView
    private lateinit var aiSelectBtn: TextView
    private lateinit var candidateBtn: TextView
    private lateinit var statusTv: TextView
    private lateinit var lastUpdateTv: TextView
    private lateinit var statusRow: LinearLayout
    private lateinit var listContainer: LinearLayout
    private lateinit var headerRow: LinearLayout
    /** 切换模式 */
    private enum class ViewMode { WATCHLIST, AI, CANDIDATE }
    // 2026-11-08 重构：备选池成为唯一视图（2 层结构），默认进备选池
    private var currentMode = ViewMode.CANDIDATE

    /** 仅主板开关（仅备选池模式可见）；默认关闭以显示中小票（科创/创业），2026-09-06 */
    private var showOnlyMainBoard: Boolean
        get() = com.chin.stockanalysis.strategy.trade.QuantWorkbenchState.mainBoardOnly
        set(v) { com.chin.stockanalysis.strategy.trade.QuantWorkbenchState.mainBoardOnly = v }
    private lateinit var mainBoardSwitch: Switch
    private lateinit var mainBoardRow: LinearLayout

    /** 来源过滤 */
    private var selectedSource: String = "" // 空 = 全部
    private var availableSources: List<String> = emptyList()
    private lateinit var sourceFilterRow: LinearLayout

    /** 自选数据缓存 */
    private var watchlistData: List<UserWatchlistEntity> = emptyList()
    /** AI 精选数据缓存 */
    private var aiStocksData: List<AiSelectedStockEntity> = emptyList()
    /** 备选池数据缓存 */
    private var candidatePoolSnapshot: CandidatePool.PoolSnapshot? = null
    /** 行情缓存 */
    private val snapshotCache = ConcurrentHashMap<String, DailySnapshotEntity?>()

    /** 利润质量计算协程（用于取消） */
    private var qualityJob: Job? = null

    /** 市场环境分析协程 */
    private var marketEnvJob: Job? = null

    companion object {
        private val DATE_FMT = DateTimeFormatter.ofPattern("yyyy-MM-dd")
        private const val MIN_RELOAD_INTERVAL_MS = 2 * 60 * 1000L  // 2分钟内不重复加载
        /** 来源组排序：短线/中线/长线 在前，AI精选/AI推荐/手动 在后 */
        private val GROUP_ORDER = mapOf("短线" to 1, "中线" to 2, "长线" to 3, "AI精选" to 4, "AI推荐" to 5, "手动" to 6)
    }

    private var lastLoadTime: Long = 0
    private var dataLoaded: Boolean = false
    /** 自选页「＋」手动添加按钮（仅自选模式可见，2026-10-25） */
    private var addBtn: TextView? = null

    /** 2026-11-16：搜索无结果时解析并临时加入的票（内存，仅本页可见，刷新后并入 user_watchlist 持久化） */
    private val manualAddedStocks = mutableListOf<StockTableHelper.StockDisplayItem>()

    /** 渲染代数：切换模式/过滤时递增，旧协程结果不再应用（避免串台覆盖） */
    private var displayGen = 0

    /** 2026-11-08：表头点击排序状态（空 = 默认顺序，涨幅优先） */
    private var sortKey: String = ""
    private var sortAsc: Boolean = true

    /** 点击表头：同列切 asc → desc → 取消；换列从 asc 开始 */
    private fun onHeaderSort(key: String) {
        if (sortKey == key) {
            when {
                sortAsc -> sortAsc = false
                else -> { sortKey = ""; sortAsc = true }
            }
        } else {
            sortKey = key
            sortAsc = true
        }
        renderList()
    }

    /** 应用当前排序（空 key 时原样返回，保持各列表默认顺序） */
    private fun applySort(items: List<StockTableHelper.StockDisplayItem>) =
        if (sortKey.isBlank()) items
        else StockTableHelper.sortItems(items, sortKey, sortAsc)

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View {
        val sv = ScrollView(requireContext()).apply {
            isVerticalScrollBarEnabled = false
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.MATCH_PARENT
            )
        }
        rootLayout = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#F5F6FA"))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.MATCH_PARENT
            )
        }
        sv.addView(rootLayout)
        buildUI()
        // 2026-11-08：初始化即同步一次模式相关控件显隐（默认备选池：显示仅主板开关、隐藏来源筛选）
        updateToggleState()
        // loadData 由 onResume 统一触发，避免重复

        // 2026-11-14 用户口径：股池四页统一控制条（与雷达各子页/龙头/行业/概念同一份构造器）。
        // 放在 ScrollView 之外固定，避免随列表滚走。
        val rb = QuantUiKit.radarBar(
            requireContext(),
            onlyMain = showOnlyMainBoard,
            onOnlyMain = { renderList() },
            holdSelected = holdOnly,
            onHold = { ambushCtl?.hide(); setHoldOnly(true) },
            onAmbush = { ambushCtl?.show() ?: setHoldOnly(false) },
            // 2026-11-26：搜索即时显示——输入即联网解析，命中就临时加入列表，无需再点🔍
            // 2026-12-14 用户反馈「输入 000521 后不立刻显示」：六位数字先本地占一行（不等网络），
            //   网络解析回来再补名称/纠正交易所前缀；另见 renderList 里「搜索态不剔除高位票」。
            onSearchText = { q ->
                filterQuery = q
                val qq = q.trim()
                fun bareOf(c: String) = com.chin.stockanalysis.strategy.gate.SectorHoldIndex.bare(c)
                if (qq.length == 6 && qq.all { it.isDigit() }) {
                    val full = com.chin.stockanalysis.util.StockSearchResolver.fullCodeOf(qq)
                    if (manualAddedStocks.none { bareOf(it.code) == bareOf(full) }) {
                        manualAddedStocks.add(0, StockTableHelper.StockDisplayItem(
                            code = full, name = qq, source = "search_live"))
                    }
                }
                renderList()
                // ② 解析（2026-12-14 效率增强）：防抖 300ms + 同词缓存 + 只解析 2 字以上，
                //    避免每敲一个字符就联网一次、且旧结果回来还要重排整表。
                searchResolveJob?.cancel()
                if (qq.length >= 2) {
                    searchResolveJob = viewLifecycleOwner.lifecycleScope.launch {
                        delay(300)
                        if (!isActive) return@launch
                        // containsKey 区分「缓存了 null（查无）」与「未查过」
                        val r = if (searchResolveCache.containsKey(qq)) {
                            searchResolveCache[qq]
                        } else {
                            val x = com.chin.stockanalysis.util.StockSearchResolver.resolve(qq, requireContext())
                            searchResolveCache[qq] = x
                            // 缓存上限，避免长时间停留时无限增长
                            if (searchResolveCache.size > 200) searchResolveCache.clear()
                            x
                        }
                        if (r != null) {
                            // 解析成功后补一次实时价 —— 池外票（如 000521 不在 PC 860 只里）
                            // 否则只有代码没有行情，看起来像「没搜到」。
                            val rt = withContext(Dispatchers.IO) {
                                runCatching {
                                    com.chin.stockanalysis.stock.data.StockDataFacade
                                        .getInstance(requireContext()).getRealtimeQuote(r.code)
                                }.getOrNull()
                            }
                            withContext(Dispatchers.Main) {
                                // 2026-11-26 P1修：旧搜索结果晚返回时不得污染共享列表
                                if (filterQuery != q) return@withContext
                                val idx = manualAddedStocks.indexOfFirst { bareOf(it.code) == bareOf(r.code) }
                                val name = rt?.name?.takeIf { it.isNotBlank() } ?: r.name
                                val price = rt?.price ?: 0.0
                                val chg = rt?.changePercent ?: 0.0
                                if (idx >= 0) {
                                    manualAddedStocks[idx] = manualAddedStocks[idx]
                                        .copy(name = name, price = price, changePct = chg)
                                } else {
                                    manualAddedStocks.add(0, StockTableHelper.StockDisplayItem(
                                        code = r.code, name = name, price = price,
                                        changePct = chg, source = "search_live"))
                                }
                                if (filterQuery == q) renderList()
                            }
                        }
                    }
                }
            },
            // 2026-11-16：回车/点🔍 → 先查「PC池 + 手动添加 + 自选表」三处，
            // 真的没有才弹添加确认框（已添加过的不重复弹，直接在列表里显示）。
            onSubmitText = { q ->
                filterQuery = q
                renderList()
                if (q.isNotBlank()) maybeShowAddDialog(q.trim())
            },
            onPos120 = { renderList() },
            searchHint = "代码/名称/拼音 · 模糊搜索",
        )
        bar = rb
        val d = resources.displayMetrics.density
        rb.root.setPadding((8 * d).toInt(), (4 * d).toInt(), (8 * d).toInt(), 0)
        val wrap = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        wrap.addView(rb.root, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ))
        // 2026-12-13：统一走公共 attachLazyRefresh（开屏 Room 查询秒出，下拉=重查）
        val listSwipe = QuantUiKit.attachLazyRefresh(requireContext(), sv, onRefresh = { loadData() })
        wrap.addView(
            listSwipe,
            LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f)
        )
        ambushCtl = com.chin.stockanalysis.strategy.trade.ui.ResonanceAmbushKit.Controller(this, wrap, listSwipe)
        restoreManualAdded()   // 2026-11-16：重启后恢复手动添加的备选池票
        return wrap
    }

    // ══════════════ 2026-11-14：统一控制条状态（持仓成分 / 埋伏 / 搜索）══════════════

    /** true = 只看实仓持仓股（备选池里）。 */
    private var holdOnly = false
    /** 搜索词（代码/名称/拼音/板块名）。 */
    private var filterQuery = ""
    /** 2026-12-14 搜索效率：解析防抖 + 同词缓存（避免每敲一个字符联网一次）。 */
    private var searchResolveJob: Job? = null
    private val searchResolveCache =
        HashMap<String, com.chin.stockanalysis.util.StockSearchResolver.Result?>()
    /** 实仓持仓裸码集合（holdOnly 用） */
    private var holdCodes: Set<String> = emptySet()
    private var bar: QuantUiKit.RadarBar? = null
    /** 2026-11-16：点「埋伏」→ 显示强共振埋伏扫描面板（四页签共用单一来源） */
    private var ambushCtl: com.chin.stockanalysis.strategy.trade.ui.ResonanceAmbushKit.Controller? = null

    private fun setHoldOnly(hold: Boolean) {
        holdOnly = hold
        bar?.setSelected(hold)
        if (!hold) { renderList(); return }
        viewLifecycleOwner.lifecycleScope.launch {
            // 先取实仓再重绘，避免「持仓集合还没读到」时先闪一次「没有持仓股」
            statusTv.text = "读取实仓持仓…"
            holdCodes = withContext(Dispatchers.IO) {
                com.chin.stockanalysis.strategy.gate.SectorHoldIndex.holdCodes(requireContext())
            }
            renderList()
        }
    }

    /** 每次切换回此 Tab 时检查是否需要刷新（2分钟内不重复加载数据） */
    override fun onResume() {
        super.onResume()
        val now = System.currentTimeMillis()
        if (!dataLoaded || now - lastLoadTime > MIN_RELOAD_INTERVAL_MS) {
            loadData()
            lastLoadTime = now
            dataLoaded = true
        }
        loadMarketEnvironment()
    }

    /**
     * 异步加载市场环境数据，更新顶部 marketEnvBar
     */
    private fun loadMarketEnvironment() {
        marketEnvJob?.cancel()
        marketEnvJob = viewLifecycleOwner.lifecycleScope.launch {
            try {
                val marketEnvBar = rootLayout.findViewWithTag<TextView>("marketEnvBar") ?: return@launch
                marketEnvBar.text = "正在分析市场环境..."
                marketEnvBar.setBackgroundColor(Color.parseColor("#FFF3E0"))
                marketEnvBar.visibility = View.VISIBLE

                val report = withContext(Dispatchers.IO) {
                    MarketAnalyzer.analyze(requireContext(), emptyList())
                }

                val capResult = PositionWaterValve.calculatePositionCap(report)
                val (bgColor, emoji, direction) = when (report.trend.direction) {
                    "BULLISH" -> Triple("#E8F5E9", "📈", "多头")
                    "BEARISH" -> Triple("#FFEBEE", "📉", "空头")
                    else -> Triple("#FFF3E0", "📊", "震荡")
                }

                if (isAdded) {
                    marketEnvBar.text = "$emoji 市场：$direction（强度${report.trend.strength}/100）| 仓位上限 ${capResult.capPercent}% | ${capResult.strategy}"
                    marketEnvBar.setBackgroundColor(Color.parseColor(bgColor))
                    marketEnvBar.setTextColor(when (report.trend.direction) {
                        "BULLISH" -> Color.parseColor("#2E7D32")
                        "BEARISH" -> Color.parseColor("#C62828")
                        else -> Color.parseColor("#E65100")
                    })
                }
            } catch (e: Exception) {
                if (isAdded) {
                    rootLayout.findViewWithTag<TextView>("marketEnvBar")?.let {
                        it.text = "⚠️ 市场环境数据获取失败"
                        it.setBackgroundColor(Color.parseColor("#FFF3E0"))
                        it.setTextColor(Color.parseColor("#999999"))
                    }
                }
            }
        }
    }

    /**
     * 异步计算每只股票的利润质量，并更新表格中的质量标签。
     * 标签通过 tag "qualityLabel_${code}" 定位。
     */
    private fun computeProfitQualityLabels(items: List<StockTableHelper.StockDisplayItem>) {
        qualityJob?.cancel()
        qualityJob = viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            for (item in items) {
                if (!isActive) break
                val emoji = try {
                    val result = withTimeoutOrNull(15_000L) {
                        ProfitQualityAnalyzer.analyze(item.code)
                    }
                    if (result == null) "⚪"  // timeout
                    else when (result.qualityLevel) {
                        ProfitQualityLevel.ENDOGENOUS_GROWTH -> "🟢"
                        ProfitQualityLevel.ONE_TIME_PROFIT -> "🟡"
                        ProfitQualityLevel.PROFIT_INFLATION -> "🔴"
                        ProfitQualityLevel.INSUFFICIENT_DATA -> "⚪"
                    }
                } catch (_: Exception) {
                    "⚪"
                }
                if (!isActive) break
                withContext(Dispatchers.Main) {
                    if (!isAdded) return@withContext
                    try {
                        rootLayout.findViewWithTag<TextView>("qualityLabel_${item.code}")?.text = emoji
                    } catch (_: Exception) {}
                }
            }
        }
    }

    override fun onDestroyView() {
        super.onDestroyView()
        qualityJob?.cancel()
        marketEnvJob?.cancel()
    }

    /** 2026-10-25 用户需求：自选「＋」手动添加（用户搜索/口述的热门票 → source=manual）。 */
    private fun showAddWatchlistDialog() {
        val ctx = requireContext()
        val input = EditText(ctx).apply {
            hint = "输入代码（603171 / sh603171）"
            setSingleLine()
            setPadding(48, 32, 48, 32)
        }
        AlertDialog.Builder(ctx)
            .setTitle("添加自选")
            .setView(input)
            .setPositiveButton("添加") { _, _ ->
                val raw = input.text?.toString()?.trim().orEmpty()
                if (raw.isNotBlank()) {
                    val code = fullCodeOf(raw)
                    viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                        try {
                            val db = StockDatabase.getInstance(ctx)
                            val names = runCatching {
                                com.chin.stockanalysis.stock.database.StockNameResolver
                                    .resolveBatch(ctx, listOf(code))
                            }.getOrDefault(emptyMap())
                            val name = names[code]?.takeIf { it.isNotBlank() } ?: raw
                            val today = LocalDate.now().format(DATE_FMT)
                            db.userWatchlistDao().insertAll(listOf(
                                UserWatchlistEntity(
                                    stockCode = code, stockName = name, source = "manual",
                                    addedDate = today, buyPrice = 0.0, scoreAtAdd = 0,
                                    status = "WATCHING", notes = "手动添加"
                                )
                            ))
                            withContext(Dispatchers.Main) {
                                Toast.makeText(ctx, "已加入自选：$name($code)", Toast.LENGTH_SHORT).show()
                                lastLoadTime = 0L
                                dataLoaded = false
                                renderList()
                                ambushCtl?.invalidate()   // 2026-11-17：下次点「埋伏」重扫，新票立即出现在观察区
                                // 2026-11-19：新增即自动云同步 → PC 每轮守护自动下载合并进备选池
                                com.chin.stockanalysis.cloud.CloudSyncManager.autoSyncWatchlistFromUi(ctx)
                            }
                        } catch (e: Exception) {
                            withContext(Dispatchers.Main) {
                                Toast.makeText(ctx, "添加失败：${e.message}", Toast.LENGTH_SHORT).show()
                            }
                        }
                    }
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 6 位裸代码 → sh/sz/bj 前缀（与 smalltools `full_code` 同口径）。 */
    private fun fullCodeOf(raw: String): String {
        val c = raw.trim()
        if (c.startsWith("sh") || c.startsWith("sz") || c.startsWith("bj")) return c
        if (c.length == 6 && c.all { it.isDigit() }) {
            return when (c[0]) {
                '5', '6' -> "sh$c"
                '4', '8' -> "bj$c"
                else -> "sz$c"
            }
        }
        return c
    }

    /** 机器选股来源（短线/中线/长线/etf/auto_*）—— 只属于「AI精选」，不进「自选」。 */
    private fun isMachineSource(s: String?): Boolean {
        val v = (s ?: "").trim().lowercase()
        return v.startsWith("auto_") || v == "shortterm" || v == "short_term" ||
                v == "midterm" || v == "mid_term" || v == "longterm" ||
                v == "long_term" || v == "etf"
    }

    private fun buildUI() {
        // ── 切换按钮行 (3 个按钮) ──
        val toggleRow = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.WHITE)
            setPadding(16, 12, 16, 8)
            gravity = Gravity.CENTER
        }
        val toggleBg = GradientDrawable().apply {
            shape = GradientDrawable.RECTANGLE
            setColor(Color.parseColor("#F0F0F0"))
            cornerRadius = 6f * resources.displayMetrics.density
        }
        val toggleInner = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            background = toggleBg
            setPadding(2, 2, 2, 2)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
            )
        }

        selfSelectBtn = createToggleButton("⭐ 自选", selected = true) {
            if (currentMode != ViewMode.WATCHLIST) {
                currentMode = ViewMode.WATCHLIST
                selectedSource = ""
                updateToggleState()
                renderList()
            }
        }
        aiSelectBtn = createToggleButton("🤖 AI精选", selected = false) {
            if (currentMode != ViewMode.AI) {
                currentMode = ViewMode.AI
                selectedSource = ""
                updateToggleState()
                renderList()
            }
        }
        candidateBtn = createToggleButton("🎯 备选池", selected = false) {
            if (currentMode != ViewMode.CANDIDATE) {
                currentMode = ViewMode.CANDIDATE
                selectedSource = ""
                updateToggleState()
                loadCandidatePool(forceRefresh = false)
            }
        }
        toggleInner.addView(selfSelectBtn)
        toggleInner.addView(aiSelectBtn)
        toggleInner.addView(candidateBtn)
        toggleRow.addView(toggleInner)

        // 2026-10-25 用户需求：自选 = 用户搜索/口述的热门票 → 提供「＋」手动添加入口（source=manual）
        addBtn = TextView(requireContext()).apply {
            text = "＋"
            textSize = 16f
            setTextColor(Color.parseColor("#1565C0"))
            gravity = Gravity.CENTER
            isClickable = true
            setPadding(24, 6, 24, 6)
            setOnClickListener { showAddWatchlistDialog() }
        }
        toggleRow.addView(addBtn)
        rootLayout.addView(toggleRow)
        // 2026-11-08 重构：隐藏 自选/AI精选/备选池 切换行 —— 备选池为唯一视图（发现→备选池 仅 2 层）
        toggleRow.visibility = View.GONE

        // ── 来源过滤行（自选模式下可见）──
        val sourceFilterScroll = HorizontalScrollView(requireContext()).apply {
            isHorizontalScrollBarEnabled = false
            setBackgroundColor(Color.WHITE)
            visibility = View.GONE
        }
        sourceFilterRow = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(12, 4, 12, 8)
        }
        sourceFilterScroll.addView(sourceFilterRow)
        rootLayout.addView(sourceFilterScroll)

        // ── 仅主板开关（仅备选池模式可见）──
        mainBoardRow = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(16, 4, 16, 4)
            setBackgroundColor(Color.WHITE)
            visibility = View.GONE
        }
        mainBoardRow.addView(TextView(requireContext()).apply {
            text = "仅主板"
            textSize = 13f
            setTextColor(Color.parseColor("#333333"))
            setPadding(0, 0, 8, 0)
        })
        mainBoardSwitch = Switch(requireContext())
        com.chin.stockanalysis.strategy.trade.QuantWorkbenchState.bindMainBoardSwitch(mainBoardSwitch) { renderList() }
        mainBoardRow.addView(mainBoardSwitch)
        // 2026-11-08：板块位置胶囊（默认关；开=备选池筛掉高位 + 按加减分重排 + 名称后加档位标记）
        // 2026-11-08 二次（用户报「关的时候是黑色的」）：去掉 🧭 图标，关闭态改透明 + 淡边框（offBg="clear"）
        mainBoardRow.addView(
            com.chin.stockanalysis.strategy.trade.ui.QuantUiKit.pillToggle(
                requireContext(), "板块位置",
                com.chin.stockanalysis.strategy.gate.BoardPosGate.on(requireContext()),
                labelColor = "#37474F",
                offBg = "clear"
            ) { on ->
                com.chin.stockanalysis.strategy.gate.BoardPosGate.setOn(requireContext(), on)
                renderList()
            }
        )
        rootLayout.addView(mainBoardRow)

        // ── 市场环境信息条 ──
        val marketEnvBar = TextView(requireContext()).apply {
            tag = "marketEnvBar"
            text = "正在分析市场环境..."
            textSize = 12f
            setTextColor(Color.parseColor("#333333"))
            setPadding(16, 8, 16, 8)
            setBackgroundColor(Color.parseColor("#FFF3E0"))
            visibility = View.VISIBLE
        }
        rootLayout.addView(marketEnvBar)

        // ── 状态列 ──
        statusRow = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(16, 6, 16, 6)
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.parseColor("#FFF8E1"))
        }
        statusTv = TextView(requireContext()).apply {
            text = "加载中..."
            textSize = 11f
            setTextColor(Color.parseColor("#F57F17"))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        statusRow.addView(statusTv)
        lastUpdateTv = TextView(requireContext()).apply {
            text = ""
            textSize = 10f
            setTextColor(Color.parseColor("#999999"))
        }
        statusRow.addView(lastUpdateTv)
        rootLayout.addView(statusRow)

        // ── 表头 ──
        headerRow = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.parseColor("#FAFAFA"))
            setPadding(16, 10, 16, 10)
            visibility = View.GONE
        }
        headerRow.addView(createHeaderCell("股票名称", 2.5f, Gravity.START))
        headerRow.addView(createHeaderCell("现价", 1.0f, Gravity.END))
        headerRow.addView(createHeaderCell("涨幅", 1.0f, Gravity.CENTER))
        headerRow.addView(createHeaderCell("涨跌", 1.0f, Gravity.END))
        rootLayout.addView(headerRow)

        // ── 列表容器 ──
        listContainer = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, 0, 0, 80)
            id = View.generateViewId()
        }
        rootLayout.addView(listContainer)
    }

    private fun createHeaderCell(text: String, weight: Float, gravity: Int): TextView {
        return TextView(requireContext()).apply {
            this.text = text
            textSize = 11f
            setTextColor(Color.parseColor("#888888"))
            setTypeface(null, Typeface.BOLD)
            this.gravity = gravity
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, weight)
        }
    }

    private fun createToggleButton(text: String, selected: Boolean, onClick: () -> Unit): TextView {
        val dp = resources.displayMetrics.density
        return TextView(requireContext()).apply {
            this.text = text
            textSize = 12f
            setTypeface(null, if (selected) Typeface.BOLD else Typeface.NORMAL)
            setPadding((8 * dp).toInt(), (6 * dp).toInt(), (8 * dp).toInt(), (6 * dp).toInt())
            gravity = Gravity.CENTER
            setOnClickListener { onClick() }
            updateToggleStyle(this, selected)
        }
    }

    private fun updateToggleStyle(btn: TextView, selected: Boolean) {
        val dp = resources.displayMetrics.density
        if (selected) {
            btn.setTextColor(Color.WHITE)
            btn.background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                setColor(Color.parseColor("#1565C0"))
                cornerRadius = 5f * dp
            }
        } else {
            btn.setTextColor(Color.parseColor("#666666"))
            btn.background = null
        }
    }

    private fun updateToggleState() {
        updateToggleStyle(selfSelectBtn, currentMode == ViewMode.WATCHLIST)
        updateToggleStyle(aiSelectBtn, currentMode == ViewMode.AI)
        updateToggleStyle(candidateBtn, currentMode == ViewMode.CANDIDATE)
        selfSelectBtn.setTypeface(null, if (currentMode == ViewMode.WATCHLIST) Typeface.BOLD else Typeface.NORMAL)
        aiSelectBtn.setTypeface(null, if (currentMode == ViewMode.AI) Typeface.BOLD else Typeface.NORMAL)
        candidateBtn.setTypeface(null, if (currentMode == ViewMode.CANDIDATE) Typeface.BOLD else Typeface.NORMAL)

        // 2026-11-14：仅主板 / pos120 已并入顶部统一控制条（QuantUiKit.radarBar），旧行恒隐藏
        mainBoardRow.visibility = View.GONE
        // 来源过滤（周期分组）仅在 AI 精选模式可见；自选为纯平面清单（2026-10-23 交换）
        (sourceFilterRow.parent as? View)?.visibility = if (currentMode == ViewMode.AI && availableSources.size > 1) View.VISIBLE else View.GONE
        // 「＋」手动添加按钮仅自选模式可见（2026-10-25）
        addBtn?.visibility = if (currentMode == ViewMode.WATCHLIST) View.VISIBLE else View.GONE
        // 状态栏始终可见
        statusRow.visibility = View.VISIBLE
    }

    // ═══════════════════════════════════════
    // 数据加载
    // ═══════════════════════════════════════

    private fun loadData() {
        statusTv.text = "加载中..."
        when (currentMode) {
            ViewMode.CANDIDATE -> loadCandidatePool(forceRefresh = false)
            else -> loadWatchlistAndAiData()
        }
    }

    /** AI 精选是否因近 5 天无数据而回退到最近一个交易日批次（用于状态栏提示） */
    private var aiShowLatestBatch = false

    private fun loadWatchlistAndAiData() {
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(requireContext())

                // 加载自选（2026-10-25 用户语义：自选 = 用户手动添加/口述的热门票；
                // 量化选股产出统一归「AI精选」，不再混进自选，避免两处内容重复且无法区分）
                watchlistData = db.userWatchlistDao().getAll().filter { !isMachineSource(it.source) }

                // 加载 AI 精选（近 5 天；空则回退到最近一个交易日批次，避免长假/非交易日整页空白）
                val minDate = LocalDate.now().minusDays(5).format(DATE_FMT)
                val recentAi = db.aiSelectedStockDao().getRecentDays(minDate)
                aiStocksData = if (recentAi.isEmpty()) db.aiSelectedStockDao().getLatestBatch() else recentAi
                aiShowLatestBatch = recentAi.isEmpty() && aiStocksData.isNotEmpty()

                // 来源过滤列表：仅 AI 精选 按周期分组（全部/短线/中线/长线），自选为纯平面用户清单（2026-10-23 交换）
                availableSources = if (currentMode == ViewMode.AI) {
                    aiStocksData.map { it.source }.distinct()
                } else {
                    emptyList()
                }

                // 本地最新交易日快照（不依赖网络，供秒开/失败回退展示）
                val allCodes = (watchlistData.map { it.stockCode } + aiStocksData.map { it.stockCode }).distinct()
                snapshotCache.clear()
                snapshotCache.putAll(latestDailySnapshots(allCodes))

                withContext(Dispatchers.Main) {
                    if (!isAdded) return@withContext
                    renderSourceFilterChips()
                    renderList()
                    if (allCodes.isEmpty()) {
                        statusTv.text = "✅ 共 0 只"
                        lastUpdateTv.text = nowTime()
                    }
                }
            } catch (e: Exception) {
                // DB 读取异常（极罕见）：尽力用已有缓存渲染，不再整表报错
                withContext(Dispatchers.Main) {
                    if (!isAdded) return@withContext
                    renderList()
                    statusTv.text = "❌ 本地数据读取失败，请稍后重试"
                    lastUpdateTv.text = nowTime()
                }
            }
        }
    }

    private fun loadCandidatePool(forceRefresh: Boolean) {
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.Main) {
            statusTv.text = "加载备选池..."
            listContainer.removeAllViews()
        }
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val snapshot = CandidatePool.getPool(requireContext(), forceRefresh)
                candidatePoolSnapshot = snapshot
                withContext(Dispatchers.Main) {
                    renderList()
                    val filtered = if (showOnlyMainBoard) {
                        snapshot.stocks.count { isMainBoard(it.code) }
                    } else {
                        snapshot.stocks.size
                    }
                    statusTv.text = "✅ 备选池 ${filtered} 只（总 ${snapshot.stocks.size}）"
                    lastUpdateTv.text = "更新: ${snapshot.updateTime}"
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    if (!isAdded) return@withContext
                    // 优先回退：本次会话已有备选池快照
                    if (candidatePoolSnapshot != null && candidatePoolSnapshot?.stocks?.isNotEmpty() == true) {
                        renderList()
                        statusTv.text = "⚠️ 备选池刷新失败：显示上次数据${errSuffix(e)}"
                        lastUpdateTv.text = "更新: ${candidatePoolSnapshot?.updateTime}"
                    } else {
                        // 无内存快照：用本地预存 pool_codes 构建离线展示
                        val ctx = requireContext()
                        val prefs = ctx.getSharedPreferences("candidate_pool_prefs", android.content.Context.MODE_PRIVATE)
                        val poolCodes = prefs.getStringSet("pool_codes", emptySet())?.toList() ?: emptyList()
                        if (poolCodes.isEmpty()) {
                            listContainer.removeAllViews()
                            listContainer.addView(emptyHintView("备选池刷新失败，请检查网络后重试"))
                            statusTv.text = "❌ 备选池加载失败${errSuffix(e)}"
                        } else {
                            loadCandidateOffline(poolCodes)
                        }
                    }
                }
            }
        }
    }

    /** 备选池联网失败且无内存快照时：用本地预存代码 + 最近交易日快照直接展示 */
    private fun loadCandidateOffline(codes: List<String>) {
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val snaps = latestDailySnapshots(codes)
                val names = HashMap<String, String>()
                try {
                    StockDatabase.getInstance(requireContext()).stockBasicDao().getAll()
                        .forEach { if (it.name.isNotBlank()) names[it.code] = it.name }
                } catch (_: Exception) {}
                val stocks = codes.mapNotNull { code ->
                    val s = snaps[code]
                    if (s == null && !names.containsKey(code)) return@mapNotNull null
                    CandidatePool.CandidateStock(
                        code = code,
                        name = names[code]?.takeIf { it.isNotBlank() }
                            ?: s?.name?.takeIf { it.isNotBlank() } ?: code,
                        sector = "",
                        subSector = "",
                        source = "ai",
                        rankInSector = 0,
                        changePct = s?.changePct ?: 0.0
                    )
                }.sortedByDescending { it.changePct }
                candidatePoolSnapshot = CandidatePool.PoolSnapshot(
                    stocks = stocks,
                    hotSectors = emptyList(),
                    etfSectors = emptyList(),
                    updateTime = snaps.values.firstOrNull()?.date ?: "",
                    totalCount = stocks.size
                )
                withContext(Dispatchers.Main) {
                    if (!isAdded) return@withContext
                    renderList()
                    statusTv.text = "⚠️ 备选池离线缓存 ${stocks.size} 只（联网后自动更新）"
                    lastUpdateTv.text = nowTime()
                }
            } catch (_: Exception) {
                withContext(Dispatchers.Main) {
                    if (!isAdded) return@withContext
                    listContainer.removeAllViews()
                    listContainer.addView(emptyHintView("备选池加载失败，请检查网络后重试"))
                    statusTv.text = "❌ 备选池加载失败"
                }
            }
        }
    }

    // ═══════════════════════════════════════
    // 渲染列表（使用 StockTableHelper 公共函数）
    // ═══════════════════════════════════════

    private fun renderList() {
        listContainer.removeAllViews()
        listContainer.addView(TextView(requireContext()).apply {
            text = "加载中..."
            textSize = 14f; setTextColor(Color.parseColor("#999999"))
            gravity = Gravity.CENTER; setPadding(0, 48, 0, 48)
        })

        when (currentMode) {
            ViewMode.CANDIDATE -> renderCandidateList()
            else -> renderWatchlistOrAiList()
        }
    }

    private fun emptyHintView(text: String): TextView = TextView(requireContext()).apply {
        this.text = text
        textSize = 14f
        setTextColor(Color.parseColor("#999999"))
        gravity = Gravity.CENTER
        setPadding(0, 48, 0, 48)
    }

    /**
     * 2026-11-16 完善版（用户反馈「添加过瑞芯微再搜还弹一次」）：
     * 回车搜索时查 **三处** 是否已有该票 —— ①PC下发池 ②本次会话手动添加 ③自选表（持久化）。
     * 已有 → 不弹框，确保它在备选池列表里显示（重启后手动列表会空，这里从自选表补回）；
     * 真的没有 → 才弹「＋添加」确认框。
     */
    private fun maybeShowAddDialog(q: String) {
        if (!isAdded) return
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            val full = fullCodeOf(q)
            // ① PC 下发池（名称包含或代码相等）
            val poolHit = candidatePoolSnapshot?.stocks?.any {
                it.code.equals(full, true) || it.name.contains(q)
            } == true
            // ② 本次会话手动添加
            val manualHit = manualAddedStocks.any {
                it.code.equals(full, true) || it.name.contains(q)
            }
            // ③ 自选表（持久化，含 search_add / manual / resonance_ambush 来源）
            var wl: UserWatchlistEntity? = null
            try {
                val dao = StockDatabase.getInstance(requireContext()).userWatchlistDao()
                wl = dao.getByCode(full)
                if (wl == null) wl = dao.getAll().firstOrNull { it.stockName.contains(q) }
            } catch (_: Exception) { }
            if (poolHit || manualHit) return@launch          // 列表已显示，不弹
            if (wl != null) {
                // 已在自选但不在备选池显示 → 补进手动列表（并持久化），让搜索直接出结果
                ensureManualPersisted(wl.stockCode, wl.stockName)
                if (manualAddedStocks.none { it.code.equals(wl.stockCode, true) }) {
                    manualAddedStocks.add(0, StockTableHelper.StockDisplayItem(
                        code = wl.stockCode, name = wl.stockName, source = "search_add"))
                }
                withContext(Dispatchers.Main) {
                    filterQuery = ""
                    bar?.clearSearch()        // 2026-11-20：同步清空搜索框
                    renderList()
                    ambushCtl?.invalidate()   // 2026-11-17：重扫埋伏，确保已在自选的票进观察区
                    Toast.makeText(requireContext(), "✅ ${wl.stockName}(${wl.stockCode}) 已在备选池", Toast.LENGTH_SHORT).show()
                }
                return@launch
            }
            withContext(Dispatchers.Main) { if (isAdded) showAddStockDialog(q) }
        }
    }

    /** 手动添加的票持久化到 prefs（重启后 restoreManualAdded 恢复）。 */
    private fun ensureManualPersisted(code: String, name: String) {
        try {
            val prefs = requireContext().getSharedPreferences("candidate_pool_prefs", android.content.Context.MODE_PRIVATE)
            val set = (prefs.getStringSet("manual_pool_codes", emptySet()) ?: emptySet()).toMutableSet()
            set.add(code)
            prefs.edit().putStringSet("manual_pool_codes", set).apply()
        } catch (_: Exception) { }
    }

    /** 重启后从 prefs + 自选表恢复手动添加的票（名称查自选表）。 */
    private fun restoreManualAdded() {
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            val codes = try {
                requireContext().getSharedPreferences("candidate_pool_prefs", android.content.Context.MODE_PRIVATE)
                    .getStringSet("manual_pool_codes", emptySet()) ?: emptySet()
            } catch (_: Exception) { emptySet() }
            if (codes.isEmpty()) return@launch
            val dao = try { StockDatabase.getInstance(requireContext()).userWatchlistDao() } catch (_: Exception) { null }
            var changed = false
            for (c in codes) {
                if (manualAddedStocks.any { it.code.equals(c, true) }) continue
                val name = try { dao?.getByCode(c)?.stockName } catch (_: Exception) { null }
                manualAddedStocks.add(StockTableHelper.StockDisplayItem(
                    code = c, name = name ?: c, source = "search_add"))
                changed = true
            }
            if (changed && isAdded && currentMode == ViewMode.CANDIDATE) {
                withContext(Dispatchers.Main) { renderList() }
            }
        }
    }

    /**
     * 2026-11-16：搜索无结果时弹**独立确认弹窗**（不会被列表重绘刷掉）。
     * 联网解析股票 → 加入备选池。
     */
    private fun showAddStockDialog(query: String) {
        val ctx = requireContext()
        if (!isAdded) return
        val msg = TextView(ctx).apply {
            text = "备选池里没有「$query」\n\n将联网查询股票代码并添加到备选池（含自选）。"
            textSize = 13f; setTextColor(Color.parseColor("#333333"))
            setPadding(QuantUiKit.dp(ctx, 20), QuantUiKit.dp(ctx, 12),
                QuantUiKit.dp(ctx, 20), QuantUiKit.dp(ctx, 8))
        }
        androidx.appcompat.app.AlertDialog.Builder(ctx)
            .setTitle("＋ 添加股票到备选池")
            .setView(msg)
            .setPositiveButton("添加") { _, _ -> resolveAndAddFromSearch(query) }
            .setNegativeButton("取消", null)
            .show()
    }

    /**
     * 2026-11-16 用户需求：备选池搜索无结果（如「瑞芯微」「晋控煤业」）→ 一键解析添加。
     * 用 StockEntityExtractor（本地 Trie+Fuzzy，支持中文名/拼音/代码）解析成代码，
     * 加入临时列表（当前页立即显示）+ 持久化到 user_watchlist（source=search_add）。
     */
    private fun buildAddOnSearchMissView(query: String): View {
        val ctx = requireContext()
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(0, 64, 0, 48)
        }
        box.addView(TextView(ctx).apply {
            text = "⚠ 备选池里没有匹配「$query」的股票"
            textSize = 14f; setTextColor(Color.parseColor("#999999")); gravity = Gravity.CENTER
        })
        val btn = TextView(ctx).apply {
            text = "＋ 添加「$query」到备选池"
            textSize = 14f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
            setPadding(QuantUiKit.dp(ctx, 20), QuantUiKit.dp(ctx, 12),
                QuantUiKit.dp(ctx, 20), QuantUiKit.dp(ctx, 12))
            val gd = android.graphics.drawable.GradientDrawable().apply {
                setColor(Color.parseColor("#1565C0")); cornerRadius = QuantUiKit.dp(ctx, 8).toFloat()
            }
            background = gd
            isClickable = true
            setOnClickListener { resolveAndAddFromSearch(query) }
        }
        box.addView(btn, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { topMargin = QuantUiKit.dp(ctx, 20) })
        return box
    }

    /**
     * 2026-11-16：按名称/代码搜股票（**联网东财 searchapi**，不依赖本机 stock_basics 表）。
     * 返回 Pair(带前缀代码, 名称)。本地表缺「晋控煤业」这类票时，这是唯一可靠路径。
     */
    private suspend fun searchStockOnline(query: String): Pair<String, String>? = withContext(Dispatchers.IO) {
        try {
            val url = com.chin.stockanalysis.config.DataConfig.eastmoneySearchUrl(query, "14", 5)
            val req = okhttp3.Request.Builder().url(url)
                .addHeader("User-Agent", "Mozilla/5.0").build()
            val resp = com.chin.stockanalysis.stock.data.HttpClientProvider.realtimeClient
                .newCall(req).execute()
            if (!resp.isSuccessful) return@withContext null
            val body = resp.body?.string() ?: return@withContext null
            val root = org.json.JSONObject(body)
            // 兼容两种返回：{"Data":{"14":[...]}} 与 {"QuotationCodeTable":{"Data":[...]}}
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
                    return@withContext (prefix + code6) to nm.ifBlank { query }
                }
            }
            null
        } catch (e: Exception) { null }
    }

    /** 解析搜索词成股票并加入备选池（临时+持久化）。联网优先，本地兜底。 */
    private fun resolveAndAddFromSearch(query: String) {
        val ctx = requireContext()
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            // 1) 联网东财（能识别本机表没有的票，如「晋控煤业」）
            val found = searchStockOnline(query)
            // 2) 本地索引兜底
            val local = if (found == null) try {
                com.chin.stockanalysis.ai.StockEntityExtractor.extract(query, ctx)
                    .firstOrNull { it.code.length == 6 && it.code.all { c -> c.isDigit() } }
                    ?.let { fullCodeOf(it.code) to it.name.ifBlank { query } }
            } catch (e: Exception) { null } else null
            val (code, name) = found ?: local ?: run {
                withContext(Dispatchers.Main) {
                    Toast.makeText(ctx, "无法识别「$query」，请检查网络或输入完整代码", Toast.LENGTH_LONG).show()
                }
                return@launch
            }
            if (manualAddedStocks.none { it.code.equals(code, true) }) {
                manualAddedStocks.add(0, StockTableHelper.StockDisplayItem(
                    code = code, name = name, source = "search_add"
                ))
                ensureManualPersisted(code, name)   // 持久化到 prefs（重启后恢复）
                // 自选表去重：已有就不重复写（用户反馈「添加过再搜还提示」的一半根因）
                var already = false
                try {
                    val db = StockDatabase.getInstance(ctx)
                    if (db.userWatchlistDao().getByCode(code) == null) {
                        db.userWatchlistDao().insertAll(listOf(UserWatchlistEntity(
                            stockCode = code, stockName = name, source = "search_add",
                            addedDate = java.time.LocalDate.now().toString(), buyPrice = 0.0,
                            scoreAtAdd = 0, status = "WATCHING", notes = "搜索添加"
                        )))
                    } else already = true
                } catch (_: Exception) { }
                if (already) {
                    withContext(Dispatchers.Main) {
                        Toast.makeText(ctx, "$name($code) 已在自选，无需重复添加", Toast.LENGTH_SHORT).show()
                    }
                }
            }
            withContext(Dispatchers.Main) {
                Toast.makeText(ctx, "✅ 已添加 $name($code) 到备选池", Toast.LENGTH_SHORT).show()
                filterQuery = ""      // 清空搜索词，让新票显示出来
                bar?.clearSearch()    // 2026-11-20：同步清空输入框，否则文字回调又把旧搜索词写回
                renderList()
                ambushCtl?.invalidate()   // 2026-11-17：下次点「埋伏」重扫，新票立即出现在观察区
                // 2026-11-19：新增即自动云同步 → PC 每轮守护自动下载合并进备选池
                com.chin.stockanalysis.cloud.CloudSyncManager.autoSyncWatchlistFromUi(ctx)
            }
        }
    }

    private fun nowTime(): String =
        java.text.SimpleDateFormat("HH:mm:ss", java.util.Locale.getDefault()).format(java.util.Date())

    private fun errSuffix(e: Exception): String =
        if (e.message.isNullOrBlank()) "" else "（${e.message!!.take(20)}）"

    /** 代码归一：600519 → sh600519（与 daily_snapshot 键一致，避免价格查不到） */
    private fun normalizeCode(raw: String): String {
        val c = raw.trim()
        if (c.length > 6 && (c.startsWith("sh") || c.startsWith("sz") || c.startsWith("bj"))) return c
        if (c.length == 6 && c.all { it.isDigit() }) {
            return when (c[0]) {
                '6', '9' -> "sh$c"
                '0', '3' -> "sz$c"
                '4', '8' -> "bj$c"
                else -> "sh$c"
            }
        }
        return c
    }

    /**
     * 本地 ATR14%（2026-11-08）：最近 20 个交易日全市场快照一次算完，
     * 这样离线/秒开的第一遍渲染也能显示 ATR%，不必等联网。
     */
    private suspend fun localAtrMap(): Map<String, Double> {
        return try {
            val rows = StockDatabase.getInstance(requireContext()).dailySnapshotDao().getRecentDays(20)
            val out = HashMap<String, Double>()
            rows.groupBy { normalizeCode(it.code) }.forEach { (code, list) ->
                // 2026-11-20：先消毒（原始表含11-13串码high=3634会让ATR爆到4320%）
                val bars = com.chin.stockanalysis.util.DailySnapshotSanitizer.sanitize(
                    list.filter { it.close > 0 && it.high > 0 && it.low > 0 }.sortedBy { it.date })
                if (bars.size < 2) return@forEach
                val trs = (1 until bars.size).map { i ->
                    val b = bars[i]
                    val pc = bars[i - 1].close
                    maxOf(b.high - b.low, kotlin.math.abs(b.high - pc), kotlin.math.abs(b.low - pc))
                }
                val use = if (trs.size >= 14) trs.takeLast(14) else trs
                val last = bars.last().close
                val atr = use.average()
                if (atr > 0 && last > 0) out[code] = atr / last * 100.0
            }
            out
        } catch (_: Exception) {
            emptyMap()
        }
    }

    /** 最近一个可用交易日的本地日快照（≤今天，无网络依赖）；DAO 为挂起函数 */
    private suspend fun latestDailySnapshots(codes: List<String>): Map<String, DailySnapshotEntity> {
        if (codes.isEmpty()) return emptyMap()
        return try {
            val db = StockDatabase.getInstance(requireContext())
            val today = LocalDate.now().format(DATE_FMT)
            val dates = db.dailySnapshotDao().getAvailableDates(10)
            val target = dates.filter { it <= today }.maxOrNull() ?: dates.maxOrNull()
            if (target == null) emptyMap()
            else {
                val nc = codes.map { normalizeCode(it) }.toSet()
                db.dailySnapshotDao().getByDate(target)
                    .filter { normalizeCode(it.code) in nc }
                    .associateBy { normalizeCode(it.code) }
            }
        } catch (_: Exception) { emptyMap() }
    }

    /** 用本地记录（名称）+ 最近快照构建展示项；缓存缺失的代码自动补一次本地快照 */
    private suspend fun buildLocalWatchlistItems(codes: List<String>): List<StockTableHelper.StockDisplayItem> {
        if (codes.isEmpty()) return emptyList()
        val names = HashMap<String, String>()
        watchlistData.forEach { if (it.stockName.isNotBlank()) names[it.stockCode] = it.stockName }
        aiStocksData.forEach { if (it.stockName.isNotBlank()) names[it.stockCode] = it.stockName }
        if (codes.any { !snapshotCache.containsKey(it) }) {
            snapshotCache.putAll(latestDailySnapshots(codes))
        }
        if (codes.any { (names[it] ?: "").isBlank() }) {
            try {
                StockDatabase.getInstance(requireContext()).stockBasicDao().getAll()
                    .forEach { if (it.name.isNotBlank()) names.putIfAbsent(it.code, it.name) }
            } catch (_: Exception) {}
        }
        val atrMap = localAtrMap()
        return codes.mapNotNull { code ->
            val snap = snapshotCache[normalizeCode(code)]
            StockTableHelper.StockDisplayItem(
                code = code,
                name = names[code]?.takeIf { it.isNotBlank() } ?: code,
                changePct = snap?.changePct ?: 0.0,
                price = snap?.close ?: 0.0,
                high = snap?.high ?: 0.0,
                low = snap?.low ?: 0.0,
                volume = snap?.volume ?: 0L,
                amount = snap?.amount ?: 0.0,
                turnoverRate = snap?.turnoverRate ?: 0.0,
                atrPct = atrMap[normalizeCode(code)] ?: 0.0,
                hasSnapshot = snap != null
            )
        }
    }

    /** 自选/AI精选 表格（删除/清空回调按模式分发） */
    private fun showWatchlistOrAiTable(items: List<StockTableHelper.StockDisplayItem>, mode: ViewMode) {
        listContainer.removeAllViews()
        listContainer.addView(StockTableHelper.createDynamicTable(
            context = requireContext(),
            columns = StockTableHelper.extendedColumns(),
            items = applySort(items),
            onItemClick = { item ->
                StockDetailNavigator.navigateFromFragment(
                    this@WatchlistUnifiedFragment,
                    item.code, item.name, item.price, item.changePct, item.sector
                )
            },
            onClearAll = {
                viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                    try {
                        val db = StockDatabase.getInstance(requireContext())
                        if (mode == ViewMode.AI) db.aiSelectedStockDao().clearAll()
                        else db.userWatchlistDao().clearAll()
                        withContext(Dispatchers.Main) { loadData(); ambushCtl?.invalidate() }
                    } catch (_: Exception) {}
                }
            },
            onDelete = { deleted ->
                viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                    try {
                        val db = StockDatabase.getInstance(requireContext())
                        if (mode == ViewMode.AI) db.aiSelectedStockDao().deleteByCode(deleted.code)
                        else db.userWatchlistDao().deleteByCode(deleted.code)
                        withContext(Dispatchers.Main) {
                            Toast.makeText(requireContext(), "✅ 已移除: ${deleted.name}", Toast.LENGTH_SHORT).show()
                            loadData()
                            ambushCtl?.invalidate()   // 2026-11-17：删自选后重扫，观察区不再显示已删票
                        }
                    } catch (_: Exception) {}
                }
            },
            sortKey = sortKey,
            sortAsc = sortAsc,
            onSortClick = { onHeaderSort(it) }
        ))
    }

    /** 备选池表格（删除/清空只改本地缓存） */
    private fun showCandidateTable(items: List<StockTableHelper.StockDisplayItem>) {
        val ctx = requireContext()
        listContainer.removeAllViews()
        // 2026-11-08：板块位置开启时 —— 股池**先筛掉 pos120 高位（>0.50）**，
        // 再按「打分 + 加减分」稳定重排，并在名称后加档位标记（用户口径：股池里也要筛）。
        // 2026-11-14：顶部统一控制条 —— 持仓成分 / 搜索（只影响展示，不改备选池本身）
        // 2026-11-16：并入「搜索无结果→自动解析添加」的临时票（去重）
        // 2026-11-20：按裸码归一化去重（兖矿能源 sh600188/600188 曾显示两条）
        fun bare(c: String) = com.chin.stockanalysis.strategy.gate.SectorHoldIndex.bare(c)
        val seenBare = HashSet<String>()
        var list = items.filter { seenBare.add(bare(it.code)) } +
            manualAddedStocks.filter { seenBare.add(bare(it.code)) }
        if (holdOnly) {
            val holds = holdCodes
            list = if (holds.isEmpty()) emptyList() else list.filter {
                com.chin.stockanalysis.strategy.gate.SectorHoldIndex.bare(it.code) in holds
            }
        }
        if (filterQuery.isNotBlank()) {
            list = com.chin.stockanalysis.util.StockSearch.rank(filterQuery, list) { listOf(it.code, it.name) }
        }
        if (list.isEmpty()) {
            // 2026-11-16：搜索无结果 → 提供「＋ 添加」按钮，自动解析代码/名称并加入备选池
            if (filterQuery.isNotBlank()) {
                listContainer.addView(buildAddOnSearchMissView(filterQuery))
            } else {
                listContainer.addView(emptyHintView(
                    when {
                        holdOnly && holdCodes.isEmpty() -> "⚠ 当前没有实仓持仓，无法按「持仓成分」筛选（切「埋伏」看全部）"
                        holdOnly -> "⚠ 备选池里没有你的持仓股（切「埋伏」看全部）"
                        else -> "暂无数据"
                    }
                ))
            }
            return
        }
        val gateOn = com.chin.stockanalysis.strategy.gate.BoardPosGate.on(ctx)
        // 2026-12-14 用户反馈「搜索 000521 不显示」：搜索态**不剔除**高位票 ——
        //   filterOutHigh 会把 pos120>0.50 的票藏起来，用户明确在找某只票时不该被位置规则吞掉。
        val searching = filterQuery.isNotBlank()
        val pool = if (gateOn && !searching) {
            com.chin.stockanalysis.strategy.gate.BoardPosGate.filterOutHigh(ctx, list, { it.code })
        } else list
        val rows = if (!gateOn || searching) {
            applySort(list)
        } else {
            com.chin.stockanalysis.strategy.gate.BoardPosGate
                .order(ctx, applySort(pool), { it.code })
                .map { it.copy(name = it.name + com.chin.stockanalysis.strategy.gate.BoardPosGate.tagOf(ctx, it.code)) }
        }
        listContainer.addView(StockTableHelper.createDynamicTable(
            context = ctx,
            columns = StockTableHelper.extendedColumns(),
            items = rows,
            onItemClick = { item ->
                StockDetailNavigator.navigateFromFragment(
                    this@WatchlistUnifiedFragment,
                    item.code, item.name, item.price, item.changePct, item.sector
                )
            },
            onClearAll = {
                candidatePoolSnapshot = candidatePoolSnapshot?.let { it.copy(stocks = emptyList()) }
                val prefs = ctx.getSharedPreferences("candidate_pool_prefs", android.content.Context.MODE_PRIVATE)
                prefs.edit().remove("pool_codes").apply()
                renderList()
            },
            onDelete = { deleted ->
                candidatePoolSnapshot = candidatePoolSnapshot?.let { snap ->
                    snap.copy(stocks = snap.stocks.filter { it.code != deleted.code })
                }
                val prefs = ctx.getSharedPreferences("candidate_pool_prefs", android.content.Context.MODE_PRIVATE)
                val poolCodes = (prefs.getStringSet("pool_codes", emptySet()) ?: emptySet()).toMutableSet()
                poolCodes.remove(deleted.code)
                prefs.edit().putStringSet("pool_codes", poolCodes).apply()
                renderList()
            },
            sortKey = sortKey,
            sortAsc = sortAsc,
            onSortClick = { onHeaderSort(it) }
        ))
    }

    // ═══════════════════════════════════════
    //  来源过滤 Chips
    // ═══════════════════════════════════════

    private fun renderSourceFilterChips() {
        sourceFilterRow.removeAllViews()
        if (availableSources.isEmpty()) return

        val dp = resources.displayMetrics.density

        // 把原始 source 归并到「周期组」：auto_*/ai_auto_* 一律并入对应周期，
        // 使「AI自动·短线」折叠进「短线」（2026-10-23 需求：合并到短线 / 自选 tab 全部挂到 AI精选）。
        val grouped = availableSources.map { canonicalSource(it) }.distinct()
            .sortedBy { GROUP_ORDER[it] ?: 99 }

        // 「全部」 chip
        sourceFilterRow.addView(createSourceChip("全部", selectedSource.isEmpty()) {
            selectedSource = ""
            renderSourceFilterChips()
            renderList()
        })

        for (g in grouped) {
            sourceFilterRow.addView(createSourceChip(g, selectedSource == g) {
                selectedSource = if (selectedSource == g) "" else g
                renderSourceFilterChips()
                renderList()
            })
        }
    }

    private fun createSourceChip(text: String, selected: Boolean, onClick: () -> Unit): TextView {
        val dp = resources.displayMetrics.density
        return TextView(requireContext()).apply {
            this.text = text
            textSize = 12f
            gravity = Gravity.CENTER
            setPadding((10 * dp).toInt(), (4 * dp).toInt(), (10 * dp).toInt(), (4 * dp).toInt())
            val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT)
            lp.setMargins((3 * dp).toInt(), 0, (3 * dp).toInt(), 0)
            layoutParams = lp
            if (selected) {
                setTextColor(Color.WHITE)
                background = GradientDrawable().apply {
                    shape = GradientDrawable.RECTANGLE
                    setColor(Color.parseColor("#1565C0"))
                    cornerRadius = 12f * dp
                }
                setTypeface(null, Typeface.BOLD)
            } else {
                setTextColor(Color.parseColor("#666666"))
                background = GradientDrawable().apply {
                    shape = GradientDrawable.RECTANGLE
                    setColor(Color.parseColor("#F0F0F0"))
                    cornerRadius = 12f * dp
                }
            }
            setOnClickListener { onClick() }
        }
    }

    private fun sourceLabel(source: String): String {
        // 2026-10-07：ai_auto_<周期> = 智能体自动盘中选股（autoPick）产出的标的，
        // 与用户手动加入的 长线/中线/短线 不同源，这里按前缀兜底翻译成中文，
        // 避免直接把英文枚举暴露给用户（此前正好显示成 ai_auto_shortterm）。
        val periodCn: (String) -> String = { p ->
            when (p) {
                "shortterm", "short_term" -> "短线"
                "midterm", "mid_term" -> "中线"
                "long_term" -> "长线"
                else -> p
            }
        }
        return when {
            source == "manual" -> "手动"
            source == "midterm" -> "中线"
            source == "shortterm" -> "短线"
            source == "long_term" -> "长线"
            source == "AI推荐" -> "AI推荐"
            source.startsWith("ai_auto_") -> "AI自动・" + periodCn(source.removePrefix("ai_auto_"))
            source.startsWith("auto_") -> "自动・" + periodCn(source.removePrefix("auto_"))
            else -> source
        }
    }


    private fun periodCn(p: String): String = when (p) {
        "shortterm", "short_term" -> "短线"
        "midterm", "mid_term" -> "中线"
        "long_term" -> "长线"
        else -> p
    }

    /** 任意 source 归并到「周期组」：auto_ 与 ai_auto_ 并入对应周期（使「AI自动·短线」折叠进「短线」），agent/unified/deep_ 归为「AI精选」。2026-10-23 */
    private fun canonicalSource(source: String): String = when {
        source == "manual" -> "手动"
        source == "AI推荐" -> "AI推荐"
        source == "agent" || source == "unified" || source == "deep_closed_loop" || source == "deep_pipeline" -> "AI精选"
        source.startsWith("ai_auto_") -> periodCn(source.removePrefix("ai_auto_"))
        source.startsWith("auto_") -> periodCn(source.removePrefix("auto_"))
        source == "shortterm" || source == "short_term" -> "短线"
        source == "midterm" || source == "mid_term" -> "中线"
        source == "long_term" -> "长线"
        else -> source
    }


    private fun renderWatchlistOrAiList() {
        val mode = currentMode
        val codes = if (mode == ViewMode.AI) {
            // AI 精选：按周期分组（全部/短线/中线/长线），2026-10-23 周期分组从自选交换至 AI 精选
            val ai = if (selectedSource.isNotEmpty()) {
                aiStocksData.filter { canonicalSource(it.source) == selectedSource }
            } else {
                aiStocksData
            }
            ai.map { it.stockCode }
        } else {
            // 自选模式：纯平面用户清单（user_watchlist），无周期 tab，仅用户确认添加；保留 AI 对话框导航的「AI推荐」筛选
            val wl = if (selectedSource.isNotEmpty()) {
                watchlistData.filter { it.source == selectedSource }
            } else {
                watchlistData
            }
            wl.map { it.stockCode }
        }
        if (codes.isEmpty()) {
            listContainer.removeAllViews()
            listContainer.addView(emptyHintView(
                if (mode == ViewMode.AI) "暂无 AI 精选数据，请先运行策略" else "暂无自选股，请添加"
            ))
            return
        }
        val ctx = requireContext()
        val gen = ++displayGen

        // 第一遍：本地记录 + 最近交易日快照直接展示（秒开，不依赖网络）
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            val localItems = buildLocalWatchlistItems(codes)
            withContext(Dispatchers.Main) {
                if (!isAdded || gen != displayGen || currentMode != mode) return@withContext
                showWatchlistOrAiTable(localItems, mode)
                statusTv.text = "📄 本地 ${localItems.size} 只（最近交易日）${if (mode == ViewMode.AI && aiShowLatestBatch) " ·显示最新批次" else ""}，实时行情更新中…"
            }
            // 第二遍：联网补全实时行情；失败保留第一遍的本地列表
            try {
                val liveItems = StockDataService.enrich(ctx, codes)
                withContext(Dispatchers.Main) {
                    if (!isAdded || gen != displayGen || currentMode != mode) return@withContext
                    showWatchlistOrAiTable(liveItems, mode)
                    statusTv.text = "✅ 共 ${liveItems.size} 只"
                    lastUpdateTv.text = nowTime()
                    // 表格构建完成后，异步计算利润质量标签
                    computeProfitQualityLabels(liveItems)
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    if (!isAdded || gen != displayGen || currentMode != mode) return@withContext
                    statusTv.text = "⚠️ 实时行情更新失败：显示本地记录${errSuffix(e)}"
                    lastUpdateTv.text = nowTime()
                }
            }
        }
    }

    private fun renderCandidateList() {
        val snapshot = candidatePoolSnapshot
        if (snapshot == null || snapshot.stocks.isEmpty()) {
            listContainer.removeAllViews()
            listContainer.addView(emptyHintView("暂无备选池数据，请点击上方「备选池」加载"))
            return
        }

        val ctx = requireContext()
        // 2026-11-18 用户Q5：垃圾股清理——ST/*ST/退市/北交/ETF 一律不进备选池（含 ST豆神）。
        // 2026-11-18 用户Q5：ST/退市垃圾股——不只隐藏，直接从候选池持久化清单(prefs)移除。
        val junk = snapshot.stocks.filter {
            !com.chin.stockanalysis.strategy.trade.ui.ResonanceAmbushKit.isTradeableForPool(it.code, it.name)
        }
        if (junk.isNotEmpty()) {
            val prefs = ctx.getSharedPreferences("candidate_pool_prefs", android.content.Context.MODE_PRIVATE)
            val codes = (prefs.getStringSet("pool_codes", emptySet()) ?: emptySet()).toMutableSet()
            junk.forEach { codes.remove(it.code) }
            prefs.edit().putStringSet("pool_codes", codes).apply()
        }
        val allStocks = snapshot.stocks.filter {
            com.chin.stockanalysis.strategy.trade.ui.ResonanceAmbushKit.isTradeableForPool(it.code, it.name)
        }
        val filteredStocks = if (showOnlyMainBoard) {
            allStocks.filter { isMainBoard(it.code) }
        } else {
            allStocks
        }.sortedByDescending { it.changePct }

        if (filteredStocks.isEmpty()) {
            listContainer.removeAllViews()
            listContainer.addView(emptyHintView("暂无符合条件的股票"))
            return
        }

        val gen = ++displayGen

        // 第一遍：备选池缓存 + 最近交易日快照直接展示（秒开）
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            val localCodes = filteredStocks.map { it.code }
            val snaps = latestDailySnapshots(localCodes)
            snapshotCache.putAll(snaps)
            val atrMap = localAtrMap()
            val localItems = filteredStocks.map { c ->
                val s = snaps[normalizeCode(c.code)]
                StockTableHelper.StockDisplayItem(
                    code = c.code,
                    name = c.name.takeIf { it.isNotBlank() } ?: c.code,
                    sector = c.sector,
                    subSector = c.subSector,
                    changePct = if (c.changePct != 0.0) c.changePct else s?.changePct ?: 0.0,
                    price = if (c.price > 0) c.price else s?.close ?: 0.0,
                    high = s?.high ?: 0.0,
                    low = s?.low ?: 0.0,
                    volume = s?.volume ?: 0L,
                    amount = s?.amount ?: 0.0,
                    turnoverRate = if (c.turnoverRate > 0) c.turnoverRate else s?.turnoverRate ?: 0.0,
                    atrPct = atrMap[normalizeCode(c.code)] ?: 0.0,
                    hasSnapshot = s != null || c.changePct != 0.0 || c.price > 0
                )
            }
            withContext(Dispatchers.Main) {
                if (!isAdded || gen != displayGen || currentMode != ViewMode.CANDIDATE) return@withContext
                showCandidateTable(localItems)
                statusTv.text = "📄 备选池 ${localItems.size} 只（缓存数据），实时行情更新中…"
                lastUpdateTv.text = "更新: ${snapshot.updateTime}"
            }
            // 第二遍：联网补全实时行情；失败保留缓存列表
            try {
                val liveItems = StockDataService.enrich(ctx, localCodes)
                withContext(Dispatchers.Main) {
                    if (!isAdded || gen != displayGen || currentMode != ViewMode.CANDIDATE) return@withContext
                    showCandidateTable(liveItems)
                    // 2026-11-08：板块位置开启时股池已筛掉高位 → 状态行把剔除数写清楚
                    val gatePool = com.chin.stockanalysis.strategy.gate.BoardPosGate
                        .filterOutHigh(requireContext(), liveItems, { it.code })
                    val gateDrop = liveItems.size - gatePool.size
                    val filtered = if (showOnlyMainBoard) gatePool.count { isMainBoard(it.code) } else gatePool.size
                    statusTv.text = "✅ 备选池 ${filtered} 只（总 ${liveItems.size}）" +
                        (if (gateDrop > 0) " ｜ 板块高位剔除 $gateDrop" else "") +
                        com.chin.stockanalysis.strategy.gate.BoardPosGate.statusHint(requireContext())
                            .let { if (it.isNotBlank()) " ｜ " + it else "" }
                    lastUpdateTv.text = "更新: ${snapshot.updateTime}"
                    computeProfitQualityLabels(liveItems)
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    if (!isAdded || gen != displayGen || currentMode != ViewMode.CANDIDATE) return@withContext
                    statusTv.text = "⚠️ 实时行情更新失败：显示备选池缓存${errSuffix(e)}"
                    lastUpdateTv.text = "更新: ${snapshot.updateTime}"
                }
            }
        }
    }

    /** 主板口径统一走 BoardUtils（旧实现 sh6 会把科创板 688 误判为主板，且不兼容裸码）。 */
    private fun isMainBoard(code: String): Boolean = com.chin.stockanalysis.util.BoardUtils.isMainBoard(code)

    // ═══════════════════════════════════════
    /**
     * 外部分享入口：接收其他应用分享的图片/PDF/文字，
     * 切换到自选 Tab 并过滤 AI 推荐来源。
     */
    fun handleSharedContent(uri: android.net.Uri?, text: String?) {
        // 切换到自选模式并过滤 AI 推荐
        currentMode = ViewMode.WATCHLIST
        selectedSource = "AI推荐"
        updateToggleState()
        loadData()
    }

    /** 2026-11-08：改为落到「备选池」（AI 精选结果后续直接并入备选池，不再单设自选/AI 模式） */
    fun switchToInstitutionalMode() {
        currentMode = ViewMode.CANDIDATE
        selectedSource = ""
        updateToggleState()
        loadCandidatePool(forceRefresh = false)
    }
}