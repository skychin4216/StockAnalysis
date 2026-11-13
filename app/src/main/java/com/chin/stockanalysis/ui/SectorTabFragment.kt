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
        private val W = floatArrayOf(1.85f, 1.10f, 0.85f, 1.45f, 2.60f)
        private val HEAD = arrayOf("板块", "涨跌", "热度", "主力", "领涨")
        /** 可排序列（对应 HEAD 下标）；空串=不可排序 */
        private val SORT_KEYS = arrayOf("", "chg", "heat", "flow", "")

        private val C_UP = Color.parseColor("#E53935")
        private val C_DOWN = Color.parseColor("#43A047")
        private val C_NAME = Color.parseColor("#1A1A2E")
        private val C_HEAT = Color.parseColor("#E65100")
        private val C_LEADER = Color.parseColor("#5A6270")
        private val C_HEAD_TX = Color.parseColor("#8A8F99")
        private val C_HEAD_BG = Color.parseColor("#F7F8FC")
        private val C_ALT = Color.parseColor("#FAFBFE")
        private val C_LINE = Color.parseColor("#EFF1F6")
    }

    private var refreshJob: Job? = null
    private lateinit var listBox: LinearLayout
    private lateinit var headBox: LinearLayout
    private var sectorType: Int = 2
    /** 2026-11-08：排序状态 "" | chg(涨跌) | heat(热度) | flow(主力) */
    private var sortKey: String = ""
    private var sortAsc: Boolean = true
    private var lastSectors: List<EastMoneyHotSectorSource.HotSector> = emptyList()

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

        // ── 固定表头（不随列表滚动）──
        headBox = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(C_HEAD_BG)
            setPadding(dp(12), 0, dp(12), 0)
        }
        headBox.addView(buildHeadRow())
        headBox.addView(divider(Color.parseColor("#E6E8EF")))
        root.addView(headBox)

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
        val swipe = QuantUiKit.swipeWrap(requireContext(), sv, onRefresh = { refreshFromCache() })
        root.addView(swipe, LayoutParams(LayoutParams.MATCH_PARENT, 0, 1f))
        startRefresh()
        return root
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

    override fun onDestroyView() { super.onDestroyView(); refreshJob?.cancel() }

    // ======================== 渲染 ========================

    private fun updateGrid(sectors: List<EastMoneyHotSectorSource.HotSector>) {
        if (!isAdded) return
        lastSectors = sectors
        listBox.removeAllViews()
        if (sectors.isEmpty()) { showHint("暂无数据"); return }
        // 2026-11-08：按表头选中的列排序（默认保持东财原顺序 = 涨幅榜）
        val ordered = when (sortKey) {
            "chg" -> sectors.sortedBy { it.changePercent }
            "heat" -> sectors.sortedBy { it.hotScore }
            "flow" -> sectors.sortedBy { it.mainNetInflow }
            else -> sectors
        }.let { if (sortKey.isNotBlank() && !sortAsc) it.reversed() else it }
        ordered.forEachIndexed { i, s ->
            listBox.addView(createSectorRow(s, i % 2 == 1))
            if (i < ordered.size - 1) listBox.addView(divider(C_LINE))
        }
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
            setOnClickListener {
                val d = SectorDetailFragment.newInstance(s.name, s.code)
                activity?.supportFragmentManager?.beginTransaction()
                    ?.replace(android.R.id.content, d)?.addToBackStack(null)?.commit()
            }
        }
        row.addView(cell(s.name, 12f, C_NAME, true, Gravity.START, W[0]))

        val cSign = if (s.changePercent >= 0) "+" else ""
        row.addView(cell("$cSign${"%.2f".format(s.changePercent)}%", 12f,
            if (s.changePercent >= 0) C_UP else C_DOWN, true, Gravity.START, W[1]))

        row.addView(cell("%.0f".format(s.hotScore), 11f, C_HEAT, false, Gravity.START, W[2]))

        val fSign = if (s.mainNetInflow >= 0) "+" else ""
        row.addView(cell("$fSign${"%.1f".format(s.mainNetInflow)}亿", 11f,
            if (s.mainNetInflow >= 0) C_UP else C_DOWN, false, Gravity.START, W[3]))

        row.addView(cell(if (s.top1StockName.isNotBlank()) s.top1StockName else "—",
            10f, C_LEADER, false, Gravity.START, W[4]))
        return row
    }
}
