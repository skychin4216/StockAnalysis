package com.chin.stockanalysis.ui

import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
import android.graphics.Color
import android.graphics.Typeface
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
import com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.SectorDailyRecordEntity
import kotlinx.coroutines.*

/**
 * 板块 Tab 内容页（行业/概念/指数）
 *
 * 数据来源：EastMoneyHotSectorSource 全局预计算缓存（零等待）
 * 刷新间隔：每 10 分钟（跟随后台调度器的排序节奏）
 *
 * 2026-10-31 布局重设计（用户：右侧空白太多）：
 *   - 原 TableLayout + isStretchAllColumns 均分 5 列，列宽不受内容控制、右侧留白大；
 *     改为 LinearLayout 行 + 权重列（板块 2.70 / 涨跌 1.15 / 热度 0.80 / 主力 1.35 / 领涨 1.85），
 *     整行恒等于屏宽，数字列右对齐（数字右缘对齐后不再出现"中间飘数字、两侧空"）。
 *   - 表头移出 ScrollView 固定在顶部（原来随列表一起滚走）。
 *   - 页面左右留 12dp 呼吸边，行内上下 10dp，行间 1dp 分隔，隔行浅底。
 */
class SectorTabFragment : Fragment() {
    companion object {
        private const val ARG_TYPE = "type" // 1=指数 2=行业 3=概念
        fun newInstance(type: Int): SectorTabFragment = SectorTabFragment().also {
            it.arguments = Bundle().apply { putInt(ARG_TYPE, type) }
        }

        /**
         * 列权重（合计 7.85）：板块 / 涨跌 / 热度 / 主力 / 领涨
         * 2026-11-08：板块列 2.70 → 1.85 —— 原来板块名只有 2~4 个字，列太宽导致「板块」和「涨跌」之间一大片空白。
         */
        private val W = floatArrayOf(1.75f, 0.95f, 0.75f, 1.25f, 0.90f, 0.85f, 2.20f)
        private val HEAD = arrayOf("板块", "涨跌", "热度", "主力", "20日涨", "20日红", "领涨")
        /** 可排序列（对应 HEAD 下标）；空串=不可排序 */
        private val SORT_KEYS = arrayOf("", "chg", "heat", "flow", "chg20", "up20", "")

        private val C_UP = Color.parseColor("#E53935")
        private val C_DOWN = Color.parseColor("#43A047")
        private val C_NAME = Color.parseColor("#1A1A2E")
        private val C_HEAT = Color.parseColor("#E65100")
        private val C_LEADER = Color.parseColor("#5A6270")
        private val C_HEAD_TX = Color.parseColor("#8A8F99")
        private val C_HEAD_BG = Color.parseColor("#F7F8FC")
        private val C_ALT = Color.parseColor("#FAFBFE")
        private val C_LINE = Color.parseColor("#EFF1F6")
        private val C_SUB_TX = Color.parseColor("#5A6270")

        /** 2026-11-14：展开成分的拉取只数 / 缓存时长（与龙头页 LEADERS_TOP_N 同口径） */
        private const val LEADERS_TOP_N = 20
        private const val MEMBER_TTL = 10 * 60_000L
    }

    /** 板块代码 → (抓取时间, 成分)，避免每次展开/切过滤都重新打东财 */
    private val memberCache = HashMap<String, Pair<Long, List<EastMoneyHotSectorSource.LeaderStock>>>()

    private var refreshJob: Job? = null
    private lateinit var listBox: LinearLayout
    private lateinit var headBox: LinearLayout
    private var sectorType: Int = 2
    /** 2026-11-08：排序状态 "" | chg(涨跌) | heat(热度) | flow(主力) */
    private var sortKey: String = ""
    private var sortAsc: Boolean = true
    private var lastSectors: List<EastMoneyHotSectorSource.HotSector> = emptyList()
    /** 2026-12-11：行业/概念 20日统计（上涨天数来自 sector_daily_record，涨幅用东财 change20d） */
    private val upDays20Cache = mutableMapOf<String, Int>()
    private var stat20Key = ""

    // ── 2026-11-14：股池四页统一控制条（与龙头页同一份 QuantUiKit.radarBar）──
    private var bar: QuantUiKit.RadarBar? = null
    private var holdOnly = false
    /** 2026-11-16：点「埋伏」→ 显示强共振埋伏扫描面板（四页签共用单一来源） */
    private var ambushCtl: com.chin.stockanalysis.strategy.trade.ui.ResonanceAmbushKit.Controller? = null
    private var holdBoards: Set<String> = emptySet()
    private var query = ""
    /** 2026-11-19：搜索框命中/添加的个股，在板块页顶部单独显示（板块行仍是板块） */
    private var searchResultBox: LinearLayout? = null
    private var searchedStock: com.chin.stockanalysis.util.StockSearchResolver.Result? = null
    /** 已展开成分的板块代码（同一时间只展开一个，与龙头页一致） */
    private var expandedCode: String? = null
    /** 板块代码 → 展开的成分容器 */
    private val detailBoxes = HashMap<String, LinearLayout>()
    private var memberJob: Job? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        sectorType = arguments?.getInt(ARG_TYPE) ?: 2
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density + 0.5f).toInt()

    override fun onCreateView(inflater: LayoutInflater, c: ViewGroup?, b: Bundle?): View {
        val root = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.WHITE)
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT)
        }

        // ── 2026-11-14 用户口径：股池四页统一控制条（与雷达各子页/龙头页同一份构造器）──
        // 行1：持仓成分 · 仅主板 · pos120 · 埋伏 ·（弹簧）· 🔍
        val rb = QuantUiKit.radarBar(
            requireContext(),
            onlyMain = com.chin.stockanalysis.strategy.trade.QuantWorkbenchState.mainBoardOnly,
            onOnlyMain = { rebuildForFilter() },
            holdSelected = holdOnly,
            onHold = { ambushCtl?.hide(); setHoldOnly(true) },
            onAmbush = { ambushCtl?.show() ?: setHoldOnly(false) },
            onSearchText = { q -> query = q; rebuildForFilter() },
            onSubmitText = { q -> onStockSearch(q) },
            onPos120 = { rebuildForFilter() },
            searchHint = "板块名 / 个股代码/名称 · 回车查个股",
        )
        bar = rb
        rb.root.setPadding(dp(8), dp(4), dp(8), 0)
        root.addView(rb.root, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))

        // ── 固定表头（不随列表滚动）──
        headBox = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(C_HEAD_BG)
            setPadding(dp(12), 0, dp(12), 0)
        }
        headBox.addView(buildHeadRow())
        headBox.addView(divider(Color.parseColor("#E6E8EF")))
        root.addView(headBox)

        // ── 2026-11-19：个股搜索结果卡片（回车搜个股时显示，默认隐藏）──
        searchResultBox = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
        }
        root.addView(searchResultBox, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))

        // ── 列表 ──
        listBox = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(12), 0, dp(12), dp(28))
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT)
        }
        val sv = ScrollView(requireContext()).apply {
            isVerticalScrollBarEnabled = false
            addView(listBox)
        }
        // 2026-12-13：统一走公共 attachLazyRefresh（开屏先用进程内静态缓存秒出，下拉=重新拉板块行情）
        val swipe = QuantUiKit.attachLazyRefresh(requireContext(), sv, onRefresh = { refreshFromCache() })
        root.addView(swipe, LayoutParams(LayoutParams.MATCH_PARENT, 0, 1f))
        // 2026-11-19：行业/概念页埋伏只扫「当前可见板块的成分股并集」（盘缓存+已展开加载）。
        ambushCtl = com.chin.stockanalysis.strategy.trade.ui.ResonanceAmbushKit.Controller(this, root, swipe) scope@ {
            if (!isAdded) return@scope null
            val bkCodes = visibleSectors(lastSectors).map { it.code }.toSet()
            val disk = com.chin.stockanalysis.strategy.gate.SectorLeaderCache
                .loadAll(requireContext().applicationContext)
            val codes = disk.filterKeys { it in bkCodes }.values.flatten().map { it.code } +
                memberCache.filterKeys { it in bkCodes }.values
                    .flatMap { it.second.map { l -> l.code } }
            codes.toSet().ifEmpty { null }   // 未加载好 → null=全池
        }
        startRefresh()
        return root
    }

    /**
     * 2026-11-19：搜索框回车 → 解析个股。命中即在当前页顶部显示该票卡片；
     * 未命中（本机+联网都识别不出）弹确认，用户确认后写入自选并在当前页显示。
     */
    private fun onStockSearch(q: String) {
        val ctx = requireContext()
        com.chin.stockanalysis.util.StockSearchCardUI.handleQuery(
            q, ctx, viewLifecycleOwner.lifecycleScope
        ) { r ->
            searchedStock = r
            com.chin.stockanalysis.util.StockSearchCardUI.renderInto(
                searchResultBox, ctx, r,
                onOpenDetail = { com.chin.stockanalysis.util.StockSearchCardUI.openDetail(ctx, it) },
                onClose = { searchedStock = null }
            )
        }
    }

    private fun startRefresh() {
        refreshJob = lifecycleScope.launch {
            val immediateData = when (sectorType) {
                1 -> EastMoneyHotSectorSource.indexSectors
                2 -> EastMoneyHotSectorSource.industrySectors
                3 -> EastMoneyHotSectorSource.conceptSectors
                else -> emptyList()
            }
            if (immediateData.isNotEmpty()) {
                updateGrid(immediateData)
            } else {
                delay(2_000L)
                if (isActive) refreshFromCache()
            }
            delay(5_000L)
            if (isActive) refreshFromCache()
            while (isActive) {
                delay(10 * 60_000L)
                if (isActive) refreshFromCache()
            }
        }
    }

    private fun refreshFromCache() {
        val live = when (sectorType) {
            1 -> EastMoneyHotSectorSource.indexSectors
            2 -> EastMoneyHotSectorSource.industrySectors
            3 -> EastMoneyHotSectorSource.conceptSectors
            else -> emptyList()
        }
        // 非交易时段东财返回的 f3/f62/f8 全为 0，整屏"有数据但全是 0"不采纳，走历史兜底
        if (live.isNotEmpty() && !isAllZero(live)) { updateGrid(live); return }

        lifecycleScope.launch(Dispatchers.IO) {
            val direct = EastMoneyHotSectorSource().fetchSectorsByTypeDirect(sectorType, 20)
            if (direct.isNotEmpty() && !isAllZero(direct)) {
                lifecycleScope.launch(Dispatchers.Main) { updateGrid(direct) }
                return@launch
            }
            loadFromHistoryOnly()
        }
    }

    /** 整屏数据是否"全为 0"（非交易时段的特征）：涨跌幅、主力净流入、换手三者皆 0。 */
    private fun isAllZero(list: List<EastMoneyHotSectorSource.HotSector>): Boolean {
        if (list.isEmpty()) return true
        return list.all {
            kotlin.math.abs(it.changePercent) < 1e-6 &&
                kotlin.math.abs(it.mainNetInflow) < 1e-6 &&
                kotlin.math.abs(it.turnoverRate) < 1e-6
        }
    }

    /** 从历史 sector_daily_record 表加载（不使用快照聚合，避免显示错误子板块） */
    private suspend fun loadFromHistoryOnly() {
        try {
            val db = StockDatabase.getInstance(requireContext())
            val latestDates = db.dailySnapshotDao().getAvailableDates(3)
            if (latestDates.isNotEmpty()) {
                val date = latestDates.first()
                val records = db.sectorDailyRecordDao().getByDate(date)
                if (records.isNotEmpty()) {
                    val sectors = records.map { r: SectorDailyRecordEntity ->
                        EastMoneyHotSectorSource.HotSector(
                            code = r.sectorCode, name = r.sectorName,
                            changePercent = r.changePct, sectorIndex = 0.0,
                            hotScore = r.hotScore.toDouble(), mainNetInflow = r.mainNetInflow,
                            compositeScore = r.compositeScore
                        )
                    }
                    lifecycleScope.launch(Dispatchers.Main) { updateGrid(sectors) }
                    return
                }
            }
        } catch (_: Exception) {}
        lifecycleScope.launch(Dispatchers.Main) {
            if (listBox.childCount == 0) showHint("⏳ 加载中...")
        }
    }

    override fun onDestroyView() {
        super.onDestroyView()
        refreshJob?.cancel()
        memberJob?.cancel()
        detailBoxes.clear()
    }

    // ======================== 渲染 ========================

    private fun ensure20Stats(sectors: List<EastMoneyHotSectorSource.HotSector>) {
        val key = sectors.joinToString("|") { it.code }
        if (key == stat20Key) return
        stat20Key = key
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val dao = StockDatabase.getInstance(requireContext()).sectorDailyRecordDao()
                val m = HashMap<String, Int>()
                for (sec in sectors) {
                    if (sec.code.isBlank()) continue
                    val rows = dao.getBySectorCode(sec.code, 20)
                    m[sec.code] = rows.count { (it.changePct ?: 0.0) > 0 }
                }
                withContext(Dispatchers.Main) {
                    upDays20Cache.clear(); upDays20Cache.putAll(m)
                    if (isAdded) updateGrid(lastSectors)
                }
            } catch (_: Exception) {}
        }
    }

    private fun updateGrid(sectors: List<EastMoneyHotSectorSource.HotSector>) {
        if (!isAdded) return
        ensure20Stats(sectors)
        lastSectors = sectors
        listBox.removeAllViews()
        detailBoxes.clear()
        val shown = visibleSectors(sectors)
        if (shown.isEmpty()) { showHint(emptyHintText(sectors)); return }
        // 2026-11-08：按表头选中的列排序（默认保持东财原顺序 = 涨幅榜）
        val ordered = when (sortKey) {
            "chg" -> shown.sortedBy { it.changePercent }
            "heat" -> shown.sortedBy { it.hotScore }
            "flow" -> shown.sortedBy { it.mainNetInflow }
            "chg20" -> shown.sortedBy { it.change20d }
            "up20" -> shown.sortedBy { upDays20Cache[it.code] ?: 0 }
            else -> shown
        }.let { if (sortKey.isNotBlank() && !sortAsc) it.reversed() else it }
        ordered.forEachIndexed { i, s ->
            listBox.addView(createSectorRow(s, i % 2 == 1))
            // 2026-11-14：每行下面挂一个成分容器（默认收起，点行展开）
            val detail = LinearLayout(requireContext()).apply {
                orientation = LinearLayout.VERTICAL
                setBackgroundColor(Color.parseColor("#FBFCFE"))
                setPadding(dp(12), dp(2), dp(12), dp(6))
                visibility = View.GONE
            }
            listBox.addView(detail)
            detailBoxes[s.code] = detail
            if (i < ordered.size - 1) listBox.addView(divider(C_LINE))
        }
        // 重建后恢复原来展开的板块（被过滤掉的自动收起）
        // 注意：必须先清空 expandedCode 再展开，否则 toggleMembers 会把它当成"再次点击=收起"，
        // 导致点「仅主板」开关时展开的板块（如畜牧饲料）自动折叠。
        expandedCode?.let { code ->
            val box = detailBoxes[code]
            if (box != null) {
                expandedCode = null
                box.visibility = View.VISIBLE
                val s = lastSectors.firstOrNull { it.code == code }
                if (s != null) loadMembers(s, box)
                expandedCode = code
            }
        }
    }

    // ══════════════ 2026-11-14：统一控制条（持仓成分 / 埋伏 / 仅主板 / pos120 / 搜索）══════════════

    /** 板块行过滤：持仓成分 → 只留含持仓股的板块；搜索 → 板块名/代码/领涨股模糊匹配。 */
    private fun visibleSectors(all: List<EastMoneyHotSectorSource.HotSector>): List<EastMoneyHotSectorSource.HotSector> {
        var list = all
        if (holdOnly) list = list.filter { it.name in holdBoards }
        if (query.isNotBlank()) {
            list = com.chin.stockanalysis.util.StockSearch.rank(query, list) {
                listOf(it.name, it.code, it.top1StockName,
                    com.chin.stockanalysis.util.PinyinUtils.toPinyinFullLower(it.name),
                    com.chin.stockanalysis.util.PinyinUtils.toPinyinAbbrLower(it.name))
            }
        }
        return list
    }

    private fun emptyHintText(all: List<EastMoneyHotSectorSource.HotSector>): String = when {
        holdOnly && holdBoards.isEmpty() ->
            "⚠ 没有可用的板块位置映射，无法按持仓筛选（远程 → 下载 → 板块位置映射）；先切「埋伏」看全部 ${all.size} 个"
        holdOnly -> "⚠ 当前没有含持仓股的板块"
        query.isNotBlank() -> "⚠ 没有匹配「$query」的板块"
        else -> "暂无数据"
    }

    private fun setHoldOnly(hold: Boolean) {
        holdOnly = hold
        bar?.setSelected(hold)
        if (!hold) { rebuildForFilter(); return }
        showHint("⏳ 读取实仓持仓与板块映射…")
        viewLifecycleOwner.lifecycleScope.launch {
            val ctx = requireContext().applicationContext
            val holds = com.chin.stockanalysis.strategy.gate.SectorHoldIndex.holdCodes(ctx)
            holdBoards = withContext(Dispatchers.IO) {
                com.chin.stockanalysis.strategy.gate.SectorHoldIndex.holdBoards(ctx, holds)
            }
            rebuildForFilter()
        }
    }

    /** 过滤条件变化后重建（保留展开态）。 */
    private fun rebuildForFilter() {
        if (!isAdded) return
        updateGrid(lastSectors)
    }

    /** 主板口径统一走 BoardUtils（兼容裸码 300498 与带前缀 sz300498 两种入参）。 */
    private fun isMainBoard(code: String): Boolean = com.chin.stockanalysis.util.BoardUtils.isMainBoard(code)

    /** 点行展开/收起成分（同一时间只展开一个）。 */
    private fun toggleMembers(code: String) {
        val box = detailBoxes[code] ?: return
        if (expandedCode == code) {
            box.visibility = View.GONE
            expandedCode = null
            return
        }
        expandedCode?.let { detailBoxes[it]?.visibility = View.GONE }
        expandedCode = code
        box.visibility = View.VISIBLE
        val s = lastSectors.firstOrNull { it.code == code } ?: return
        loadMembers(s, box)
    }

    /** 取板块成分（Top20，10 分钟内存缓存）并按 仅主板/pos120 过滤展示。 */
    private fun loadMembers(s: EastMoneyHotSectorSource.HotSector, box: LinearLayout) {
        box.removeAllViews()
        box.addView(note("⏳ 正在取成分…"))
        memberJob?.cancel()
        memberJob = viewLifecycleOwner.lifecycleScope.launch {
            val ctx = requireContext().applicationContext
            val now = System.currentTimeMillis()
            // 2026-11-14 用户口径：非交易时段板块成分不会变 → 只读本地缓存，不联网；
            // 只有交易时段才拉最新（失败再回落缓存）。
            val trading = runCatching {
                com.chin.stockanalysis.stock.database.ChinaMarketTradingHours.a股是否交易中()
            }.getOrDefault(true)
            val ttl = if (trading) MEMBER_TTL else 60 * 60_000L
            val mem = memberCache[s.code]
            var leaders: List<EastMoneyHotSectorSource.LeaderStock> = emptyList()
            var offline = false
            if (mem != null && now - mem.first < ttl) {
                leaders = mem.second
                offline = !trading
            } else {
                val disk = withContext(Dispatchers.IO) {
                    com.chin.stockanalysis.strategy.gate.SectorLeaderCache.load(ctx, s.code)
                }
                if (!trading && disk.isNotEmpty()) {
                    leaders = disk
                    offline = true
                } else {
                    val live = withContext(Dispatchers.IO) {
                        runCatching {
                            EastMoneyHotSectorSource().fetchSectorLeaders(s.code, LEADERS_TOP_N, "f3")
                        }.getOrDefault(emptyList())
                    }
                    if (live.isNotEmpty()) {
                        withContext(Dispatchers.IO) {
                            com.chin.stockanalysis.strategy.gate.SectorLeaderCache.save(ctx, s.code, s.name, live)
                        }
                        leaders = live
                    } else if (disk.isNotEmpty()) {
                        leaders = disk
                        offline = !trading
                    }
                }
                if (leaders.isNotEmpty()) memberCache[s.code] = now to leaders
            }
            if (!isAdded || detailBoxes[s.code] !== box) return@launch
            box.removeAllViews()
            if (leaders.isEmpty()) {
                box.addView(note("⚠ 取不到板块成分（东财限流/超时），且该板块还没有本地缓存，稍后重点一次"))
                return@launch
            }
            if (offline) {
                box.addView(note("📴 非交易时段：显示本地缓存的板块成分（最近一次抓取的收盘数据，不联网）"))
            }
            val onlyMain = com.chin.stockanalysis.strategy.trade.QuantWorkbenchState.mainBoardOnly
            val posOn = com.chin.stockanalysis.strategy.gate.BoardPosGate.on(requireContext())
            val shown = leaders.filter { l ->
                (!onlyMain || isMainBoard(l.code)) &&
                    (!posOn || !com.chin.stockanalysis.strategy.gate.BoardPosGate.isHigh(requireContext(), l.code))
            }
            box.addView(note(
                "成分 ${leaders.size} 只" + if (onlyMain || posOn) {
                    " → 过滤后 ${shown.size} 只（仅主板${if (onlyMain) "开" else "关"} · pos120${if (posOn) "开" else "关"}）"
                } else ""
            ))
            if (shown.isEmpty()) {
                box.addView(note("⚠ 当前过滤条件下没有成分股，关掉「仅主板」或「pos120」再看"))
                return@launch
            }
            // 成分小表头：名称 / 涨幅 / 主力 / 换手
            val head = LinearLayout(requireContext()).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setBackgroundColor(Color.parseColor("#EEF3FA"))
                setPadding(dp(4), dp(3), dp(4), dp(3))
            }
            listOf("成分" to 2.6f, "涨幅" to 1.2f, "主力" to 1.3f, "换手" to 1.0f).forEach { (t, w) ->
                head.addView(cell(t, 9f, C_HEAD_TX, true, Gravity.START, w))
            }
            box.addView(head)
            shown.forEach { l ->
                val line = LinearLayout(requireContext()).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                    setPadding(dp(4), dp(4), dp(4), dp(4))
                    isClickable = true
                    setOnClickListener {
                        StockDetailNavigator.navigateFromFragment(
                            this@SectorTabFragment, l.code, l.name, l.price, l.changePercent
                        )
                    }
                }
                line.addView(cell(l.name, 11f, C_NAME, true, Gravity.START, 2.6f))
                line.addView(cell(
                    "${if (l.changePercent >= 0) "+" else ""}${"%.2f".format(l.changePercent)}%",
                    10.5f, if (l.changePercent >= 0) C_UP else C_DOWN, true, Gravity.START, 1.2f
                ))
                line.addView(cell(
                    "${if (l.mainNetInflow >= 0) "+" else ""}${"%.1f".format(l.mainNetInflow)}亿",
                    10f, if (l.mainNetInflow >= 0) C_UP else C_DOWN, false, Gravity.START, 1.3f
                ))
                line.addView(cell("%.1f%%".format(l.turnoverRate), 10f, C_SUB_TX, false, Gravity.START, 1.0f))
                box.addView(line)
            }
            box.addView(note("点成分看个股详情 ｜ 点板块名进板块详情"))
        }
    }

    private fun note(t: String): TextView = TextView(requireContext()).apply {
        text = t; textSize = 10f; setTextColor(C_SUB_TX)
        setPadding(dp(2), dp(3), dp(2), dp(3))
    }

    private fun showHint(msg: String) {
        listBox.removeAllViews()
        listBox.addView(TextView(requireContext()).apply {
            text = msg; textSize = 12f; setTextColor(Color.parseColor("#AAAAAA"))
            setPadding(dp(2), dp(20), dp(2), dp(8))
        })
    }

    private fun buildHeadRow(): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(8), 0, dp(8))
        }
        // 2026-11-08：表头全部左对齐；涨跌/热度/主力 可点排序（⇅ → ▲ → ▼ → 取消）
        for (i in HEAD.indices) {
            val k = SORT_KEYS[i]
            val sortable = k.isNotEmpty()
            val active = sortable && sortKey == k
            val tv = cell(
                when {
                    !sortable -> HEAD[i]
                    active -> HEAD[i] + if (sortAsc) " ▲" else " ▼"
                    else -> HEAD[i] + " ⇅"
                },
                10f, if (active) Color.parseColor("#1565C0") else C_HEAD_TX, true,
                Gravity.START, W[i]
            )
            if (sortable) {
                tv.isClickable = true
                tv.setOnClickListener { toggleSort(k) }
            }
            row.addView(tv)
        }
        return row
    }

    /** 表头点击：同列 递增 → 递减 → 取消；换列从递增开始。重建表头 + 列表。 */
    private fun toggleSort(key: String) {
        if (sortKey == key) {
            if (sortAsc) sortAsc = false else { sortKey = ""; sortAsc = true }
        } else {
            sortKey = key
            sortAsc = true
        }
        headBox.removeAllViews()
        headBox.addView(buildHeadRow())
        headBox.addView(divider(Color.parseColor("#E6E8EF")))
        updateGrid(lastSectors)
    }

    private fun cell(text: String, size: Float, color: Int, bold: Boolean, align: Int, weight: Float): TextView =
        TextView(requireContext()).apply {
            this.text = text
            textSize = size
            setTextColor(color)
            if (bold) setTypeface(null, Typeface.BOLD)
            gravity = align or Gravity.CENTER_VERTICAL
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
            layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, weight)
        }

    private fun divider(color: Int) = View(requireContext()).apply {
        setBackgroundColor(color)
        layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, 1)
    }

    private fun createSectorRow(s: EastMoneyHotSectorSource.HotSector, alt: Boolean): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(10), 0, dp(10))
            if (alt) setBackgroundColor(C_ALT)
            // 2026-11-14：点行 = 展开/收起成分（仅主板 / pos120 在成分上生效）；
            // 点板块名 = 进板块详情（保留原入口）
            setOnClickListener { toggleMembers(s.code) }
        }
        row.addView(cell(s.name, 12f, C_NAME, true, Gravity.START, W[0]).apply {
            isClickable = true
            setOnClickListener {
                if (s.code.isNotEmpty()) {
                    val d = SectorDetailFragment.newInstance(s.name, s.code)
                    activity?.supportFragmentManager?.beginTransaction()
                        ?.replace(android.R.id.content, d)?.addToBackStack(null)?.commit()
                }
            }
        })

        val cSign = if (s.changePercent >= 0) "+" else ""
        row.addView(cell("$cSign${"%.2f".format(s.changePercent)}%", 12f,
            if (s.changePercent >= 0) C_UP else C_DOWN, true, Gravity.START, W[1]))

        row.addView(cell("%.0f".format(s.hotScore), 11f, C_HEAT, false, Gravity.START, W[2]))

        val fSign = if (s.mainNetInflow >= 0) "+" else ""
        row.addView(cell("$fSign${"%.1f".format(s.mainNetInflow)}亿", 11f,
            if (s.mainNetInflow >= 0) C_UP else C_DOWN, false, Gravity.START, W[3]))

        val c20 = s.change20d
        row.addView(cell((if (c20 >= 0) "+" else "") + "%.2f%%".format(c20), 10f,
            if (c20 >= 0) C_UP else C_DOWN, false, Gravity.START, W[4]))
        val up20 = upDays20Cache[s.code]
        row.addView(cell(if (up20 == null) "—" else "$up20/20", 10f,
            if ((up20 ?: 0) >= 10) C_UP else C_SUB_TX, false, Gravity.START, W[5]))
        row.addView(cell(if (s.top1StockName.isNotBlank()) s.top1StockName else "—",
            10f, C_LEADER, false, Gravity.START, W[6]))
        return row
    }
}
