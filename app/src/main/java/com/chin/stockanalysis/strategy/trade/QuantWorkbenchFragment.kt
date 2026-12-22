package com.chin.stockanalysis.strategy.trade

import android.graphics.Color
import android.content.Context
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.text.TextUtils
import android.util.Log
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.fragment.app.Fragment
import androidx.fragment.app.FragmentManager
import androidx.lifecycle.lifecycleScope
import androidx.viewpager2.adapter.FragmentStateAdapter
import androidx.viewpager2.widget.ViewPager2
import com.google.android.material.tabs.TabLayout
import com.google.android.material.tabs.TabLayoutMediator
import com.chin.stockanalysis.strategy.HoldingPeriod
import com.chin.stockanalysis.strategy.topology.xml.UseCaseExecution
import com.chin.stockanalysis.strategy.topology.xml.DagTradeExecutor
import com.chin.stockanalysis.strategy.StrategyEngineHolder

import com.chin.stockanalysis.ui.TradingDayPickerView
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import com.chin.stockanalysis.strategy.data.StockPoolAggregator
import com.chin.stockanalysis.strategy.trade.ui.DownloadResultView
import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
import android.content.Intent
import android.text.InputType
import com.chin.stockanalysis.notification.TradeNotifier
import com.chin.stockanalysis.stock.database.StockDatabase
import java.text.SimpleDateFormat
import java.time.DayOfWeek
import java.util.Locale

/**
 * ## 我的工作台
 *
 * 顶级「量化选股」Tab 0，与「策略」「数据」「AI 分析」平级。
 * 短/中/长 三周期 + 实仓 已集成于此（顶部页签内嵌），独占整屏展示。
 * 2026-09-05 机构化收敛：引擎保留但结果并入短线（⚡极速档），不再独立设页。
 *
 * - 周期页：顶部页签切换，直接复用三周期 Fragment 与实仓页（建仓/Pipeline/持仓/卖出评估/回溯/报告）
 * - 标题行：一键建仓（交易时间跑三周期买入订单 DAG pipeline（含腾笼换鸟）；
 *   非交易时间直接三周期选股保存到 股票Tab→精选股票→AI 精选）
 * - 状态矩阵拟合 / 拟合参数导入 / PC 候选 / PC 拟合参数 / 回溯 & 分析 / 自测拟合 等
 *   公共操作已整合到「量化选股 → 数据」Tab（StrategyImportFragment）
 */
class QuantWorkbenchFragment : Fragment() {

    private data class PeriodInfo(
        val key: String, // 落库周期键：ShortTermQuant / MidTermQuant / LongTermQuant
        val holdingPeriod: HoldingPeriod?, // null = 使用所有启用策略
        val label: String
    )

    companion object {
        private const val TAG = "QuantWorkbench"
        // 2026-11-11 用户口径：工作台四个 Tab = 短线 / 中线 / 长线 / 基金。
        // 适配器 getItemCount=4 与 TabLayoutMediator 第4位早已预留（FundQuant 基金五条件选股）。
        // 注意：只改显示标签，周期 key 仍为 ShortTermQuant/MidTermQuant/LongTermQuant/FundQuant，
        // 落库与算法口径不受影响。
        private val PERIODS = listOf(
            PeriodInfo("ShortTermQuant", null, "短线"),
            PeriodInfo("MidTermQuant", null, "中线"),
            PeriodInfo("LongTermQuant", HoldingPeriod.LONG, "长线"),
            PeriodInfo("FundQuant", null, "基金")
        )

        /** 解析信号行 → bare → (名称, 参数文本(管道前), 结论文本(管道后)) */
        fun parseSignals(lines: List<String>): LinkedHashMap<String, Triple<String, String, String>> {
            val map = LinkedHashMap<String, Triple<String, String, String>>()
            for (raw in lines) {
                val line = raw.trim()
                if (line.isEmpty() || line.startsWith("（") || line.startsWith("⚠️")) continue
                // 2026-12-17：兼容裸码 —— 守护写入的做T信号 stockCode 可能无 sh/sz 前缀，
                // 原正则 \([a-z]{2}\d{6}\) 全失配 → 结果页空白。改为括号内任意 6 位码。
                val cm = Regex("""\((?:[a-z]{2})?(\d{6})\)""").find(line) ?: continue
                val code = cm.groupValues[1]
                val bare = code
                val nm = Regex("""^(.+?)\(""").find(line)?.groupValues?.get(1)?.trim() ?: code
                val metrics = line.substringAfter(")").substringBeforeLast("|").trim()
                val verdict = line.substringAfterLast("|").trim()
                map[bare] = Triple(nm, metrics, verdict)
            }
            return map
        }
    }

    // 2026-10-18：删除「选股 → 持仓」页签（路径A），账户管理能力已完整迁移到
    // 「我的工作台 → 持仓」(mode 6, SignalWorkbenchFragment) 三级视图。
    // 原 pendingAccountId / openHoldings 为路径A 专属，已移除；路径B 用 openAccount() 内联展开。

    private lateinit var rootLayout: LinearLayout
    private lateinit var periodTabLayout: TabLayout
    private lateinit var periodPager: ViewPager2

    // ── 公共配置（交易日 / 仅主板 / 周期 已上移到工作台顶部统一管理）──
    // 公共参数统一存放在 QuantWorkbenchState（共享单例，相当于各周期页的 base 级公共参数），
    // 周期页执行操作时直接读取最新值，本页只负责写入 + 刷新公共行 UI，无需逐个推送。
    private var currentTab: Int = 0
    private lateinit var periodRow: LinearLayout
    private lateinit var periodLabelTv: TextView
    private lateinit var periodRadioGroup: RadioGroup
    // 2026-10-11 视图模式：0=选股 1=做T 2=解套 3=回测 5=统计 …
    // 2026-10-29 用户口径：SSA 奇异谱分析已彻底删除（无按钮/无容器/无引擎接入）
    private var tradeMode: Int = 0
    private lateinit var backtestContainer: FrameLayout
    private lateinit var tradeOpsContainer: FrameLayout
    private lateinit var unwindContainer: FrameLayout
    private lateinit var statsContainer: FrameLayout
    private var backtestBtn: TextView? = null
    private var selectBtn: TextView? = null
    private var tradeBtn: TextView? = null
    private var unwindBtn: TextView? = null
    private var statsBtn: TextView? = null
    private var signalBtn: TextView? = null
    private lateinit var signalContainer: FrameLayout
    private var tTradeBadgeTv: TextView? = null
    /** 2026-10-13：通知改为内联视图（mode 7），不再跳转全屏 Activity */
    private lateinit var notifContainer: FrameLayout
    private var notifBtn: TextView? = null
    private var notifBadgeTv: TextView? = null
    // 2026-10-21：ETF持仓成分页（mode 9）——每个ETF前十大重仓股表格，作短线/中线/长线选股参考输入源
    private var etfHoldBtn: TextView? = null
    private lateinit var etfHoldingsContainer: FrameLayout

    /** 2026-10-27 高息页（mode 10；10-29 更名）—— 与 exe「💰 高息」对齐，读 PC 同步的 dividend_watch.json */
    private var dividendBtn: TextView? = null
    private lateinit var dividendContainer: FrameLayout

    /** 2026-10-28 因子画像页（mode 11）—— 对齐 exe「🧪 因子」，手机端做单票因子分位 */
    private var factorBtn: TextView? = null
    private lateinit var factorContainer: FrameLayout

    /** 2026-10-30 技术指标页（mode 12）—— 移植 maosheng 分支 TechIndicatorQuantFragment（6 信号 x 20 分打分） */
    private var techBtn: TextView? = null
    private lateinit var techContainer: FrameLayout

    /** 2026-11-08 埋伏对照页（mode 13）—— 四源共振对照（ETF持仓/高息/因子/信号低吸） */
    private var compareBtn: TextView? = null
    private lateinit var compareContainer: FrameLayout

    /** 2026-11-08 行情页（mode 14）—— 全球指数 + A股状态 + 沪深成交额 */
    private var marketBtn: TextView? = null
    private lateinit var marketContainer: FrameLayout

    // 2026-10-20：每页独立的公共参数条（交易日/仅主板/刷新/☁同步），随各自 mode 显隐、视图独立但共享 QuantWorkbenchState
    private lateinit var selectParamsBar: LinearLayout
    private lateinit var tradeParamsBar: LinearLayout
    private lateinit var unwindParamsBar: LinearLayout
    private lateinit var backtestParamsBar: LinearLayout
    private lateinit var signalParamsBar: LinearLayout

    /** 「🚀 一键建仓」行右侧的沪深300 门控小字（公共前提：三周期/ETF 同用，见 QuantWorkbenchState） */
    private var etfGateTv: TextView? = null

    /** 2026-11-08：公共周期行右侧的「沪深成交额」读数（随刷新从最近交易日全市场快照汇总） */
    private var turnoverTv: TextView? = null

    /** 门控监听实例：固定引用，便于 onDestroyView 时按同一实例清空共享单例里的静态引用 */
    private val etfGateListener: (String, String, Boolean) -> Unit = { l1, l2, ok ->
        applyEtfGate(l1, l2, ok)
    }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        rootLayout = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#F5F6FA"))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.MATCH_PARENT
            )
        }
        buildUI()
        // 2026-12-17：作为 StrategyFragment「选股」Tab 时，外层已有 选股/统计/行情/策略库
        // 并列 Tab，隐藏本页顶部 chip 行（第 0 个子 View），避免两层入口重复。
        if (arguments?.getBoolean("hide_top_chips", false) == true && rootLayout.childCount > 0) {
            rootLayout.getChildAt(0).visibility = View.GONE
        }
        return rootLayout
    }

    override fun onResume() {
        super.onResume()
        refreshAll()
        refreshTTradeBadge()
    }

    override fun onDestroyView() {
        // QuantWorkbenchState 是全局单例，静态监听若不清理会一直持有本 Fragment（并可能在视图销毁后回调）；
        // 同时置空 etfGateTv，使 applyEtfGate 在视图销毁后自动 no-op。
        if (QuantWorkbenchState.etfGateListener === etfGateListener) {
            QuantWorkbenchState.etfGateListener = null
        }
        etfGateTv = null
        turnoverTv = null
        super.onDestroyView()
    }

    // ═══════════════════════════════════════════════════
    // UI 构建
    // ═══════════════════════════════════════════════════

    /** 顶部动作按钮（圆角矩形，与选股/同步圆钮同栏） */
    private fun makeTopActionButton(text: String, color: String, onClick: () -> Unit): TextView {
        return TextView(requireContext()).apply {
            this.text = text
            textSize = 10f
            setTextColor(Color.WHITE)
            gravity = Gravity.CENTER
            background = GradientDrawable().apply {
                setColor(Color.parseColor(color))
                cornerRadius = dp(6).toFloat()
            }
            setPadding(dp(10), 0, dp(10), 0)
            isClickable = true
            setOnClickListener { onClick() }
        }
    }

    // 视图模式切换：选股(0) / 做T(1) / 解套(2) / 回测(3) / 统计(5) / 持仓(6) / 通知(7) / 抄底(8)
    // （原 4=SSA 已于 2026-10-29 删除）
    private fun setViewMode(mode: Int) {
        tradeMode = mode
        val showSelect = mode == 0
        // 2026-10-22：做T(1)/解套(2)/持仓(6) 三个独立页面合并为「持仓」页（HoldingsMergedFragment），
        // 三颗按钮改为深链进合并页并定位到不同默认子 Tab，不再各自实例化 TTrade/Unwind 整页。
        val showTrade = false
        val showUnwind = false
        val showBack = mode == 3
        val showStats = mode == 5
        val showMerged = mode == 1 || mode == 2 || mode == 6
        val showNotif = mode == 7
        val showEtfHold = mode == 9
        val showDividend = mode == 10          // 2026-10-27 高息页（对齐 exe；10-29 由「股息」更名）
        val showFactor = mode == 11            // 2026-10-28 因子画像页（对齐 exe「🧪 因子」）
        val showTech = mode == 12              // 2026-10-30 技术指标页（6 信号 x 20 分打分，移植 maosheng）
        val showCompare = mode == 13           // 2026-11-08 埋伏对照（四源共振）
        val showMarket = mode == 14            // 2026-11-08 行情（全球指数+A股状态+成交额）
        if (showSelect) ensureSelectPager()   // 2026-11-05：首次进选股页时才建三周期 pager
        periodTabLayout.visibility = if (showSelect) View.VISIBLE else View.GONE
        periodPager.visibility = if (showSelect) View.VISIBLE else View.GONE
        tradeOpsContainer.visibility = if (showTrade) View.VISIBLE else View.GONE
        unwindContainer.visibility = if (showUnwind) View.VISIBLE else View.GONE
        backtestContainer.visibility = if (showBack) View.VISIBLE else View.GONE
        statsContainer.visibility = if (showStats) View.VISIBLE else View.GONE
        signalContainer.visibility = if (showMerged) View.VISIBLE else View.GONE
        notifContainer.visibility = if (showNotif) View.VISIBLE else View.GONE
        etfHoldingsContainer.visibility = if (showEtfHold) View.VISIBLE else View.GONE
        dividendContainer.visibility = if (showDividend) View.VISIBLE else View.GONE
        factorContainer.visibility = if (showFactor) View.VISIBLE else View.GONE
        if (::techContainer.isInitialized) {
            techContainer.visibility = if (showTech) View.VISIBLE else View.GONE
        }
        compareContainer.visibility = if (showCompare) View.VISIBLE else View.GONE
        marketContainer.visibility = if (showMarket) View.VISIBLE else View.GONE
        if (showMarket && ::periodRow.isInitialized) periodRow.visibility = View.GONE
        // 2026-10-20：每页独立参数条随各自 mode 显隐；切回某页时把共享状态回灌到该页控件
        if (::selectParamsBar.isInitialized) {
            selectParamsBar.visibility = if (showSelect) View.VISIBLE else View.GONE
            tradeParamsBar.visibility = if (showTrade) View.VISIBLE else View.GONE
            unwindParamsBar.visibility = if (showUnwind) View.VISIBLE else View.GONE
            backtestParamsBar.visibility = if (showBack) View.VISIBLE else View.GONE
            signalParamsBar.visibility = if (showMerged) View.VISIBLE else View.GONE
            when {
                showSelect -> syncBarFromState(selectParamsBar)
                showTrade -> syncBarFromState(tradeParamsBar)
                showUnwind -> syncBarFromState(unwindParamsBar)
                showBack -> syncBarFromState(backtestParamsBar)
                showMerged -> syncBarFromState(signalParamsBar)
            }
        }
        // 2026-11-08：统一走 styleTopChip（重建圆角 Drawable，不再用 setBackgroundColor 抹掉形状）
        styleTopChip(selectBtn, "#E65100", showSelect)
        styleTopChip(tradeBtn, "#6A1B9A", mode == 1)
        styleTopChip(unwindBtn, "#00838F", mode == 2)
        styleTopChip(backtestBtn, "#2E7D32", showBack)
        styleTopChip(statsBtn, "#00897B", showStats)
        styleTopChip(signalBtn, "#EF6C00", mode == 6)
        styleTopChip(notifBtn, "#5E35B1", showNotif)
        styleTopChip(etfHoldBtn, "#00695C", showEtfHold)
        styleTopChip(dividendBtn, "#B8860B", showDividend)
        styleTopChip(factorBtn, "#6A1B9A", showFactor)
        styleTopChip(techBtn, "#0277BD", showTech)
        styleTopChip(compareBtn, "#C62828", showCompare)
        styleTopChip(marketBtn, "#1565C0", showMarket)
        if (showMerged && signalContainer.childCount == 0) {
            // 2026-10-22：合并「持仓」页（做T/解套/持仓 三页合一），按 mode 定位默认子 Tab
            val merged = com.chin.stockanalysis.strategy.trade.HoldingsMergedFragment().apply {
                arguments = Bundle().apply { putInt("default_tab", mergedDefaultTab(mode)) }
            }
            childFragmentManager.beginTransaction().add(signalContainer.id, merged, "signal").commit()
        }
        if (showMerged) {
            (childFragmentManager.findFragmentByTag("signal") as? com.chin.stockanalysis.strategy.trade.HoldingsMergedFragment)
                ?.selectTab(mergedDefaultTab(mode))
        }
        if (showBack && backtestContainer.childCount == 0) {
            val frag = com.chin.stockanalysis.ui.StrategyImportFragment().apply {
                arguments = Bundle().apply { putBoolean("backtestOnly", true) }
            }
            childFragmentManager.beginTransaction().add(backtestContainer.id, frag, "backtest").commit()
        }
        if (showStats && statsContainer.childCount == 0) {
            val frag = com.chin.stockanalysis.ui.StrategyImportFragment().apply {
                arguments = Bundle().apply { putBoolean("statsOnly", true) }
            }
            childFragmentManager.beginTransaction().add(statsContainer.id, frag, "stats").commit()
        }
        if (showNotif) renderNotifInline(notifContainer)
        if (showEtfHold && etfHoldingsContainer.childCount == 0) {
            childFragmentManager.beginTransaction()
                .add(etfHoldingsContainer.id, EtfHoldingsFragment(), "etf_holdings")
                .commit()
        }
        if (showDividend) {
            val exist = childFragmentManager.findFragmentByTag("dividend_watch")
            if (exist == null) {
                childFragmentManager.beginTransaction()
                    .add(dividendContainer.id, DividendWatchFragment(), "dividend_watch")
                    .commit()
            }
        }
        if (showFactor) {
            val exist = childFragmentManager.findFragmentByTag("factor_insight")
            if (exist == null) {
                childFragmentManager.beginTransaction()
                    .add(factorContainer.id, FactorInsightFragment(), "factor_insight")
                    .commit()
            }
        }
        if (showTech && techContainer.childCount == 0) {
            childFragmentManager.beginTransaction()
                .add(techContainer.id, TechIndicatorQuantFragment(), "tech_signal")
                .commit()
        }
        if (showCompare && compareContainer.childCount == 0) {
            childFragmentManager.beginTransaction()
                .add(compareContainer.id, BuriedCompareFragment(), "buried_compare")
                .commit()
        }
        if (showMarket && marketContainer.childCount == 0) {
            childFragmentManager.beginTransaction()
                .add(marketContainer.id, MarketOverviewFragment(), "market_overview")
                .commit()
        }
    }

    /** 合并「持仓」页默认子 Tab：做T(1)→做T信号 / 解套(2)→解套信号 / 持仓(6)→账户概览。 */
    private fun mergedDefaultTab(mode: Int): Int = when (mode) {
        1 -> 1   // 做T
        2 -> 3   // 解套（2026-12-19 插入「波段」后后移）
        else -> 0
    }

    // ═══════════════════════════════════════════════════
    // 做T / 解套 内联信号面板（2026-10-12 重构，2026-10-13 按用户需求再收敛）
    // 可切换控件（信号 / 历史·准确率）+ 4 列账户表（UI 参考「账户」tab）
    //   列：账户/持仓 | 做T(或解套) | 参数 | 备注
    //   做T/解套 列=操作短标签（正T·反T+买~卖 / 做T·反弹减仓）；参数=指标；备注=参数→操作影响说明
    //   （不再显示：执行日志面板、五指数归一化图——图归 盘前/盘中/盘后推送）
    // ═══════════════════════════════════════════════════

    /** 最近一次信号运行（usecaseId → 时间 + 信号行），供历史 tab 展示 */
    private val recentRuns = mutableMapOf<String, Pair<Long, List<String>>>()
    /** 最近一次「通过三级门槛」的保留信号行（usecaseId → 行），供 执行 面板 / 通知跳转展示 */
    private val lastKeptLines = mutableMapOf<String, List<String>>()
    /** 执行面板的结果容器 / 状态条（buildTradeView 时赋值，指向当前展示的 usecase） */
    private var tradeExecResults: LinearLayout? = null
    private var tradeExecStatus: TextView? = null
    private var tradeColAccount: TextView? = null   // 顶部三列头：账户(持仓)
    private var tradeColExec: TextView? = null       // 顶部三列头：执行
    private var tradeExecPanel: View? = null
    private var tradeRefPanel: View? = null
    private var tradeUsecase: String? = null
    /** 通知跳转需直接展示执行结果时置位；buildTradeView 据此默认切到「执行」子页 */
    private var pendingExecShowUsecase: String? = null

    private fun r(s: String, pat: String): String? = Regex(pat).find(s)?.groupValues?.getOrNull(1)

    // 2026-10-13 移除：ttTagOp/unTagOp/ttParams/unParams/ttRemarks/unRemarks/ttBuySell 等账户表渲染辅助函数已无调用方
    // （信号不再在本页展示，改由 runTradeImplement 内部引用 大盘→板块→个股 三级门槛）。

    private fun accountListCtx(): List<Pair<String, String>> {
        val list = mutableListOf("main" to "apk 精选", "quant_auto" to "pc 精选")
        val sp = requireContext().getSharedPreferences("holding_accounts", Context.MODE_PRIVATE)
        try {
            val arr = org.json.JSONArray(sp.getString("accounts", "[]") ?: "[]")
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val id = o.optString("id"); val label = o.optString("label")
                if (id.isEmpty() || id == "main" || id == "quant_auto") continue
                list.add(id to if (label.isEmpty()) id else label)
            }
        } catch (_: Exception) { }
        return list
    }

    private fun px(dp: Int): Int = (resources.displayMetrics.density * dp + 0.5f).toInt()

    // 2026-10-13 移除：accountHeaderRow 等账户表展示函数已不再渲染（数据改由 runTradeImplement 内部引用）。

    // 2026-10-13 移除：buildAccountTable / buildHistoryView 等「信号账户表 / 历史」展示函数已不再渲染
    // （数据改由 runTradeImplement 内部引用：大盘→板块→个股 三级门槛后推通知 + 落库统计准确率）。
    // 若需查看做T/解套成交与准确率，去「统计 / 账户」tab（数据仍在 t_trade_records / t_unwind_records）。

    // 2026-10-13 二次收敛：做T/解套 页「大盘偏离卡 / 信号账户表 / 历史」三项展示全部移除——
    // 大盘偏离(IndexTrackEngine) 与 个股信号 只在本页「执行」时内部引用（大盘→板块→个股 三级门槛），不渲染到 UI。
    // 五指数归一化图归 PC 盘前/盘中/盘后推送（见 smalltools/_index_market_chart.py），APK 侧看图去「趋势图」tab 的大盘叠加。

    /**
     * 做T / 解套 执行面板（2026-10-13 二次收敛）。
     * 不再展示「大盘偏离卡 / 信号账户表 / 历史」——这些数据只在本页「执行」时**内部引用**
     * （大盘→板块→个股 三级门槛，见 runTradeImplement），不渲染到 UI。
     * 触发统一走顶部三列头的 ⟳ 刷新（见 buildTradeView），本面板不含标题行/执行钮。
     */
    private fun buildTradeSignalPanel(usecaseId: String, accent: String): LinearLayout {
        val ctx = requireContext()
        val isTt = usecaseId == "signal_ttrade"
        val statusTv = TextView(ctx).apply {
            textSize = 11f; setTextColor(Color.parseColor("#555555")); setLineSpacing(3f, 1.0f)
            setPadding(dp(2), dp(4), 0, dp(4))
        }
        tradeExecStatus = statusTv
        val resultsBox = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(6), dp(4), dp(6), dp(4))
            setBackgroundColor(Color.WHITE)
            val d = GradientDrawable(); d.cornerRadius = dp(8).toFloat(); d.setStroke(1, Color.parseColor("#E0E0E0")); background = d
            val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
            lp.setMargins(0, dp(4), 0, 0); layoutParams = lp
            visibility = View.GONE
        }
        tradeExecResults = resultsBox
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(12), dp(10), dp(12), dp(12)); setBackgroundColor(Color.parseColor("#F5F6FA"))
        }
        root.addView(statusTv)
        root.addView(resultsBox)
        // 若已有上一次运行结果（如通知跳转），直接展示
        renderExecResults(usecaseId)
        statusTv.text = "点击右上角 ⟳ 刷新，按 大盘→板块→个股 三级门槛生成${if (isTt) "做T" else "解套"}信号并展示结果"
        return root
    }


    /** 执行：切到「执行」子页并跑信号，结果直接内联展示（不再只推通知）。 */
    private fun onExecuteTrade(usecaseId: String) {
        switchToExec()
        val st = tradeExecStatus
        st?.text = "执行中…"
        runTradeImplement(usecaseId, st)
    }

    /** 账户(持仓)/执行 互斥切换（顶部三列头）。 */
    private fun applyTradeSubTab(showExec: Boolean) {
        tradeExecPanel?.visibility = if (showExec) View.VISIBLE else View.GONE
        tradeRefPanel?.visibility = if (showExec) View.GONE else View.VISIBLE
        val on = Color.parseColor("#1565C0"); val off = Color.parseColor("#212121")
        tradeColAccount?.setTextColor(if (showExec) off else on)
        tradeColExec?.setTextColor(if (showExec) on else off)
        tradeColAccount?.setTypeface(null, if (showExec) Typeface.NORMAL else Typeface.BOLD)
        tradeColExec?.setTypeface(null, if (showExec) Typeface.BOLD else Typeface.NORMAL)
    }
    private fun switchToExec() = applyTradeSubTab(true)

    /** 把最近一次执行结果渲染到「执行」子页的结果容器。 */
    private fun renderExecResults(usecaseId: String) {
        val box = tradeExecResults ?: return
        val lines = lastKeptLines[usecaseId] ?: recentRuns[usecaseId]?.second ?: emptyList()
        box.removeAllViews()
        if (lines.isEmpty()) { box.visibility = View.GONE; return }
        box.visibility = View.VISIBLE
        val parsed = parseSignals(lines)
        if (parsed.isEmpty()) {
            box.addView(TextView(requireContext()).apply {
                text = "（无命中信号 / 全部被三级门槛排除）"; textSize = 11f
                setTextColor(Color.parseColor("#999999")); setPadding(dp(8), dp(6), dp(8), dp(6))
            })
            return
        }
        for ((bare, tri) in parsed) {
            box.addView(buildExecRow(tri.first, bare, tri.second, tri.third))
        }
    }

    /** 执行结果单行：名称(代码) + 指标 + 结论。 */
    private fun buildExecRow(name: String, bare: String, metrics: String, verdict: String): LinearLayout {
        val ctx = requireContext()
        val row = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(8), dp(6), dp(8), dp(6))
            setBackgroundColor(Color.parseColor("#F7F9FC"))
            val d = GradientDrawable(); d.cornerRadius = dp(6).toFloat(); d.setStroke(1, Color.parseColor("#E3E8EF")); background = d
            val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
            lp.setMargins(0, dp(2), 0, dp(2)); layoutParams = lp
        }
        row.addView(TextView(ctx).apply {
            text = "$name ($bare)"; textSize = 12.5f; setTypeface(null, Typeface.BOLD); setTextColor(Color.parseColor("#212121"))
        })
        if (metrics.isNotBlank()) row.addView(TextView(ctx).apply {
            text = metrics; textSize = 11f; setTextColor(Color.parseColor("#555555")); setPadding(0, dp(2), 0, 0)
        })
        if (verdict.isNotBlank()) row.addView(TextView(ctx).apply {
            text = verdict; textSize = 11.5f; setTextColor(Color.parseColor("#1565C0")); setPadding(0, dp(2), 0, 0)
        })
        return row
    }

    /**
     * 整体配对做T胜率：所有持仓票的 CLOSED 配对交易记录中盈利笔数占比。
     * 供各 tab「刷新」控件旁的「成功率」统一展示（做T/解套/抄底 共用同一真实统计）。
     */
    private suspend fun overallWinRate(): Pair<Int, Int>? {
        val db = StockDatabase.getInstance(requireContext())
        val positions = runCatching { db.realPositionDao().getAllActive() }.getOrDefault(emptyList())
        val codes = positions.map { it.stockCode }.distinct()
        var win = 0; var total = 0
        for (c in codes) {
            val recs = runCatching { db.tTradeRecordDao().getByCode(c, 300) }.getOrDefault(emptyList())
            for (r in recs) if (r.status == "CLOSED") { total++; if (r.profit > 0) win++ }
        }
        return if (total > 0) Pair(win, total) else null
    }

    /**
     * 做T / 解套 视图：顶部三列头 [账户(持仓) | 执行 | 成功率 | 成功率% | ⟳]。
     * 账户(持仓) 与 执行 互斥可来回切换；⟳ 刷新触发执行并将结果展示在「执行」子页。
     */
    private fun buildTradeView(usecaseId: String, accent: String): ScrollView {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(8), dp(6), dp(8), dp(6))
        }
        val execPanel = buildTradeSignalPanel(usecaseId, accent)
        val refPanel = buildReferenceAccountPanel(usecaseId, usecaseId == "signal_ttrade", accent)

        // 三列头：账户(持仓) | 执行 | 成功率 | ⟳（账户/执行互斥切换；⟳ 触发执行并展示结果）
        val colAccount = TextView(ctx).apply {
            text = "账户(持仓)"; textSize = 13f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#1565C0")); setPadding(dp(6), dp(6), dp(4), dp(6)); isClickable = true
        }
        val colExec = TextView(ctx).apply {
            text = "执行"; textSize = 13f; setTypeface(null, Typeface.NORMAL)
            setTextColor(Color.parseColor("#212121")); setPadding(dp(12), dp(6), dp(4), dp(6)); isClickable = true
        }
        val colRate = TextView(ctx).apply {
            text = "成功率"; textSize = 11.5f; setTextColor(Color.parseColor("#999999")); setPadding(dp(8), dp(6), dp(4), dp(6))
        }
        val refreshIcon = TextView(ctx).apply {
            text = "⟳"; textSize = 18f; setTextColor(Color.parseColor(accent)); gravity = Gravity.CENTER
            setPadding(dp(10), dp(4), dp(6), dp(4)); isClickable = true
            setOnClickListener { onExecuteTrade(usecaseId) }
        }
        val headerRate = TextView(ctx).apply {
            text = "成功率 —"; textSize = 11f; setTextColor(Color.parseColor("#2E7D32"))
            setPadding(dp(8), dp(4), dp(4), dp(4))
        }
        val header = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = android.view.Gravity.CENTER_VERTICAL
            setPadding(dp(6), dp(2), dp(6), dp(4))
            val d = GradientDrawable(); d.cornerRadius = dp(8).toFloat(); d.setStroke(1, Color.parseColor("#E0E0E0")); background = d
            setBackgroundColor(Color.WHITE)
        }
        header.addView(colAccount, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        header.addView(colExec)
        header.addView(colRate)
        header.addView(headerRate)
        header.addView(refreshIcon)
        colAccount.setOnClickListener { applyTradeSubTab(false) }
        colExec.setOnClickListener { applyTradeSubTab(true) }
        // 刷新（⟳）后展示「成功率」= 整体配对做T胜率（所有持仓票 CLOSED 配对记录盈利占比）
        lifecycleScope.launch(Dispatchers.IO) {
            val wr = overallWinRate()
            withContext(Dispatchers.Main) {
                headerRate.text = if (wr != null) "成功率 %.0f%%".format(wr.first * 100.0 / wr.second) else "成功率 —"
            }
        }

        // 默认展示「账户(持仓)」；通知跳转需直接看结果时，默认切到「执行」子页
        val defaultRef = pendingExecShowUsecase != usecaseId
        applyTradeSubTab(!defaultRef)
        if (!defaultRef) {
            renderExecResults(usecaseId)
            pendingExecShowUsecase = null
        }

        // 记录引用，供刷新 / 通知跳转切换子页
        tradeColAccount = colAccount; tradeColExec = colExec
        tradeExecPanel = execPanel; tradeRefPanel = refPanel; tradeUsecase = usecaseId

        root.addView(header)
        root.addView(execPanel)
        root.addView(refPanel)
        return ScrollView(ctx).apply {
            isFillViewport = true
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.MATCH_PARENT)
            addView(root)
        }
    }

    /**
     * 「账户(持仓)」子页：按账户分组（apk精选=main / pc精选=quant_auto / ID1…），
     * 每个账户 = 账户名 + 成功率 + ⟳，下方持仓按「账户 tab」同款横向表格渲染
     * （HorizontalScrollView 表头 + 逐票行，列随做T/解套不同）。
     */
    private fun buildReferenceAccountPanel(usecaseId: String, isTt: Boolean, accent: String): LinearLayout {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(12), dp(10), dp(12), dp(12)); setBackgroundColor(Color.parseColor("#F5F6FA"))
        }
        val listContainer = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL; id = View.generateViewId(); setPadding(0, dp(4), 0, 0) }
        root.addView(listContainer)
        refreshReferenceAccounts(listContainer, isTt, usecaseId)
        return root
    }

    private fun loadingTv(ctx: android.content.Context, text: String): TextView {
        return TextView(ctx).apply { this.text = text; textSize = 12f; setTextColor(Color.parseColor("#999999")) }
    }

    /** 按账户分组渲染参考账户（IO 读库 + TPlanCache），每个账户一块。 */
    private fun refreshReferenceAccounts(list: LinearLayout, isTt: Boolean, usecaseId: String) {
        list.removeAllViews()
        list.addView(loadingTv(requireContext(), "读取中…"))
        lifecycleScope.launch(Dispatchers.IO) {
            TPlanCache.load(requireContext())
            val db = StockDatabase.getInstance(requireContext())
            val positions = runCatching { db.realPositionDao().getAllActive() }.getOrDefault(emptyList())
            // 2026-11-20：以固定账户表为基底 merge 持仓——qmt_live 等无持仓账户也要显示
            // （旧版 distinct accountId，无持仓的账户整块消失）。
            val byAccount = positions.groupBy { it.accountId }.toMutableMap()
            for (acc in com.chin.stockanalysis.strategy.trade.HoldingsAccountStore.load(requireContext())) {
                if (!byAccount.containsKey(acc.id)) byAccount[acc.id] = emptyList()
            }
            withContext(Dispatchers.Main) {
                list.removeAllViews()
                if (byAccount.isEmpty()) {
                    list.addView(loadingTv(requireContext(), "（暂无实仓，先到「账户」录入持仓）"))
                } else {
                    byAccount.forEach { (accId, ps) -> list.addView(buildAccountBlock(accId, ps, isTt, usecaseId)) }
                }
            }
        }
    }

    /** 单账户块：头部（账户名 + 成功率 + 刷新图标 + 执行）+ 结果区（展示参考计划）。 */
    private fun buildAccountBlock(accId: String, positions: List<RealPositionEntity>, isTt: Boolean, usecaseId: String): LinearLayout {
        val ctx = requireContext()
        val block = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(10), dp(8), dp(10), dp(8))
            setBackgroundColor(Color.WHITE); val d = GradientDrawable(); d.cornerRadius = dp(8).toFloat(); d.setStroke(1, Color.parseColor("#E0E0E0")); background = d
            val lp = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT); lp.setMargins(0, 0, 0, dp(8)); layoutParams = lp
        }
        val name = accountDisplayName(accId)
        val results = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL; setPadding(0, dp(4), 0, 0) }
        val rateTv = TextView(ctx).apply { text = "成功率 —"; textSize = 11f; setTextColor(Color.parseColor("#2E7D32")); setPadding(dp(2), dp(2), dp(4), dp(2)) }
        // 刷新图标：跑信号并把结果展示到「执行」子页（顶部三列头的 ⟳ 亦同）
        val refreshIcon = TextView(ctx).apply {
            text = "⟳"; textSize = 16f; setTextColor(Color.parseColor("#1565C0")); gravity = Gravity.CENTER
            setPadding(dp(8), 0, dp(4), 0); isClickable = true
            setOnClickListener { onExecuteTrade(usecaseId) }
        }
        val head = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL; gravity = android.view.Gravity.CENTER_VERTICAL }
        head.addView(TextView(ctx).apply { text = name; textSize = 12.5f; setTypeface(null, Typeface.BOLD); setTextColor(Color.parseColor("#212121")) },
            LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        head.addView(rateTv)
        head.addView(refreshIcon)
        block.addView(head)
        block.addView(results)
        runAccountPlan(results, positions, isTt)
        lifecycleScope.launch(Dispatchers.IO) {
            val (w, t) = accountWinRate(ctx, positions.map { it.stockCode })
            withContext(Dispatchers.Main) { rateTv.text = if (t > 0) "成功率 %.0f%%(%d/%d)".format(w * 100.0 / t, w, t) else "成功率 —" }
        }
        return block
    }

    /** 单账户持仓表：与「账户 tab」同款横向表格（表头 + 逐票行），列随做T/解套不同。 */
    private fun runAccountPlan(results: LinearLayout, positions: List<RealPositionEntity>, isTt: Boolean) {
        val ctx = requireContext()
        results.removeAllViews()
        if (positions.isEmpty()) { results.addView(loadingTv(ctx, "（该账户无持仓）")); return }
        val head: List<String>
        val w: IntArray
        if (isTt) {
            head = listOf("名称", "代码", "持仓", "成本", "现价", "盈亏%", "低吸", "高抛", "振幅%", "建议")
            w = intArrayOf(70, 54, 44, 54, 54, 50, 54, 54, 46, 150)
        } else {
            head = listOf("名称", "代码", "持仓", "成本", "现价", "浮盈亏%", "回本需涨%", "低吸", "高抛", "策略")
            w = intArrayOf(70, 54, 44, 54, 54, 58, 60, 54, 54, 150)
        }
        val scroll = android.widget.HorizontalScrollView(ctx).apply { isHorizontalScrollBarEnabled = true }
        val table = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        val hr = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, 2, 0, 4); setBackgroundColor(Color.parseColor("#E8EAF6"))
        }
        head.forEachIndexed { i, t -> hr.addView(mkCell(ctx, t, w[i], "#283593", 9f, true)) }
        table.addView(hr)
        val pnlCol = if (isTt) 5 else 5   // 盈亏%/浮盈亏% 列下标
        positions.forEach { p ->
            val bare = p.stockCode.replace(Regex("^(sh|sz|bj)"), "")
            val plan = TPlanCache.pairFor(p.stockCode)
            val low = plan?.first; val high = plan?.second
            val cur = if (p.currentPrice > 0) p.currentPrice else (high ?: p.avgBuyPrice)
            val pnlPct = if (p.avgBuyPrice > 0) (cur - p.avgBuyPrice) / p.avgBuyPrice * 100 else 0.0
            val cells: List<String> = if (isTt) {
                val amp = if (low != null && high != null && high > low && cur > 0) (high - low) / cur * 100 else 0.0
                val verdict = if (low != null && high != null && high > low) "区间内低吸高抛摊成本" else "⚠今日计划未生成"
                listOf(
                    p.stockName, bare, "${p.quantity}", fmt2(p.avgBuyPrice), fmt2(cur),
                    "%.2f".format(pnlPct),
                    if (low != null) fmt2(low) else "—", if (high != null) fmt2(high) else "—",
                    if (amp > 0) "%.1f".format(amp) else "—", verdict
                )
            } else {
                val needPct = if (p.avgBuyPrice > 0 && pnlPct < 0) -pnlPct else 0.0
                listOf(
                    p.stockName, bare, "${p.quantity}", fmt2(p.avgBuyPrice), fmt2(cur),
                    "%.2f".format(pnlPct), "%.2f".format(needPct),
                    if (low != null) fmt2(low) else "—", if (high != null) fmt2(high) else "—",
                    "弱势不止损·区间做T摊薄至回本"
                )
            }
            val tr = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL; setPadding(0, 2, 0, 2) }
            cells.forEachIndexed { i, t ->
                val color = if (i == pnlCol) {
                    val d = t.toDoubleOrNull() ?: 0.0
                    if (d >= 0) "#FFFF5A5A" else "#FF34C759"   // A股：涨红跌绿
                } else "#1A1A2E"
                tr.addView(mkCell(ctx, t, w[i], color, 8.5f, false))
            }
            // 2026-11-13 用户口径：账户计划表逐行点击跳股票详情页
            tr.isClickable = true
            tr.setOnClickListener {
                com.chin.stockanalysis.ui.StockDetailNavigator.navigateFromFragment(
                    this@QuantWorkbenchFragment, p.stockCode, p.stockName, price = cur)
            }
            table.addView(tr)
        }
        scroll.addView(table)
        results.addView(scroll)
    }

    /** 表格单元格（与 RealHoldingQuantFragment.mkUCell 同款：固定列宽、小字号、单行）。 */
    private fun mkCell(ctx: android.content.Context, text: String, w: Int, color: String, size: Float, bold: Boolean): TextView {
        return TextView(ctx).apply {
            this.text = text
            textSize = size
            setTextColor(Color.parseColor(color))
            if (bold) setTypeface(null, Typeface.BOLD)
            val pad = (3 * ctx.resources.displayMetrics.density + 0.5f).toInt()
            setPadding(pad, 2, pad, 2)
            layoutParams = LinearLayout.LayoutParams(
                (w * ctx.resources.displayMetrics.density + 0.5f).toInt(), LinearLayout.LayoutParams.WRAP_CONTENT
            )
            maxLines = 1
        }
    }

    /**
     * 账户显示名（2026-10-29 用户口径）：**一律用用户在「账户管理」里输入的名字**。
     *
     * 以前是硬编码 `ID·$accId` / `main→apk精选`，用户建了 ID1 / ID2 却显示成 `ID·E6D077`，
     * 重装后账户已删还残留展示，都是这里没读 HoldingsAccountStore 造成的。
     */
    private fun accountDisplayName(accId: String): String {
        runCatching {
            HoldingsAccountStore.load(requireContext()).firstOrNull { it.id == accId }
        }.getOrNull()?.let { return it.label }
        return when (accId) {
            HoldingsAccountStore.ID_MAIN -> "apk精选"
            HoldingsAccountStore.ID_PC -> "pc精选"
            else -> accId
        }
    }

    private suspend fun accountWinRate(ctx: android.content.Context, codes: List<String>): Pair<Int, Int> {
        val db = StockDatabase.getInstance(ctx)
        var win = 0; var total = 0
        for (c in codes) {
            val recs = runCatching { db.tTradeRecordDao().getByCode(c, 200) }.getOrDefault(emptyList())
            for (r in recs) if (r.status == "CLOSED") { total++; if (r.profit > 0) win++ }
        }
        return Pair(win, total)
    }

    private fun fmt2(v: Double): String = if (v.isNaN()) "-" else "%.2f".format(v)
    private fun Double.format(n: Int): String = "%.${n}f".format(this)

    /**
     * 实现 做T / 解套：内部按 **大盘 > 板块 > 个股** 三级门槛引用数据，不展示明细。
     * ① 大盘：IndexTrackEngine 五指数偏离（全市场 vs 上证）。明显空头(上证20日<-8% 或 全市场偏离<-8%) → 直接跳过，不生成信号。
     * ② 板块：持仓所属行业/概念板块近5日表现（EastMoneyHotSectorSource 缓存）。弱势板块(5日<-3%)持仓 → 排除其信号。
     * ③ 个股：跑 signal_ttrade / signal_unwind，仅保留通过 ① ② 的持仓信号，推通知 + 落库（统计准确率）。
     */
    private fun runTradeImplement(usecaseId: String, statusTv: TextView? = null) {
        lifecycleScope.launch(Dispatchers.IO) {
            val ctx = requireContext()
            val isTt = usecaseId == "signal_ttrade"
            // ── ① 大盘门槛 ──
            val mkt = try { com.chin.stockanalysis.strategy.market.IndexTrackEngine.compute(ctx, 120) } catch (e: Exception) { null }
            val marketOk = mkt != null && mkt.ok
            val sh20 = mkt?.sh20Pct ?: 0.0
            val broadDev = mkt?.broadDevPct
            val marketBlock = marketOk && (sh20 < -8 || (broadDev != null && broadDev < -8))
            val marketNote = if (!marketOk) "大盘数据不足"
                else if (sh20 < -8) "大盘空头(上证20日 ${"%.1f".format(sh20)}%)"
                else if (broadDev != null && broadDev < -8) "全市场弱势(偏离 ${"%.1f".format(broadDev)}%)"
                else "大盘可操作(上证20日 ${"%.1f".format(sh20)}%)"
            if (marketBlock) {
                withContext(Dispatchers.Main) {
                    statusTv?.text = "⚠ $marketNote → 本周期不做${if (isTt) "做T" else "解套"}"
                    recentRuns[usecaseId] = System.currentTimeMillis() to emptyList()
                    lastKeptLines[usecaseId] = emptyList()
                    renderExecResults(usecaseId)
                }
                return@launch
            }
            // ── ② 板块门槛（按持仓聚合） ──
            val db = StockDatabase.getInstance(ctx)
            val byAccount = accountListCtx().map { (id, label) -> label to db.realPositionDao().getAllActiveByAccount(id) }
            val allPositions = byAccount.flatMap { it.second }
            val weakBare = mutableSetOf<String>()
            val weakSecNames = StringBuilder()
            if (allPositions.isNotEmpty()) {
                val sectors = try {
                    com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource.industrySectors +
                    com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource.conceptSectors
                } catch (e: Exception) { emptyList<com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource.HotSector>() }
                val checker = com.chin.stockanalysis.ai.DataCompletenessChecker(db)
                for (p in allPositions) {
                    val name = if (p.stockName.isNotBlank()) p.stockName else p.stockCode
                    val bare = p.stockCode.replace(Regex("^[a-z]{2}"), "")
                    val sec = checker.hardcodedSector(name)
                    if (sec == "-") continue
                    val hit = sectors.firstOrNull { it.name.contains(sec) || sec.contains(it.name) }
                    val s5 = hit?.change5d ?: 0.0
                    if (s5 < -3.0) { weakBare.add(bare); if (weakSecNames.isNotEmpty()) weakSecNames.append("/"); weakSecNames.append(sec) }
                }
            }
            // ── ③ 个股信号（仅保留通过 板块 门槛的持仓） ──
            val sigLines = try {
                val res = com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.run(usecaseId, java.time.LocalDate.now().toString())
                (res.stageOutputs["signal_lines"] as? List<*>)?.filterIsInstance<String>() ?: emptyList()
            } catch (e: Exception) { emptyList<String>() }
            val keptLines = sigLines.filter { line ->
                val cm = Regex("""\(([a-z]{2}\d{6})\)""").find(line)
                if (cm == null) true else cm.groupValues[1].replace(Regex("^[a-z]{2}"), "") !in weakBare
            }
            recentRuns[usecaseId] = System.currentTimeMillis() to sigLines
            lastKeptLines[usecaseId] = keptLines
            // 落盘，供通知点击打开的独立结果界面（TradeResultActivity）读取
            TradeSignalCache.save(requireContext(), usecaseId, keptLines)
            if (isTt && keptLines.isNotEmpty()) notifyTSignals(keptLines)
            if (!isTt && keptLines.isNotEmpty()) notifyUnwindSignals(keptLines)
            val keptMap = parseSignals(keptLines)
            // 解套信号运行即落库到 t_unwind_records（虚拟跟随 SIM），供统计真实准确率
            if (usecaseId == "signal_unwind") {
                val today = java.time.LocalDate.now().toString()
                val recs = mutableListOf<com.chin.stockanalysis.strategy.trade.TUnwindRecordEntity>()
                for ((_, positions) in byAccount) {
                    for (p in positions) {
                        val bare = p.stockCode.replace(Regex("^[a-z]{2}"), "")
                        val v = keptMap[bare]?.third ?: ""
                        if (v.isBlank()) continue
                        val m = keptMap[bare]?.second ?: ""
                        val action = when {
                            v.contains("做T降成本") || v.contains("网格做T") || v.contains("未套牢") -> "TT"
                            v.contains("反弹减仓") -> "REDUCE"
                            else -> "HOLD"
                        }
                        val price = r(m, """现([\d.]+)""")?.toDoubleOrNull() ?: 0.0
                        recs.add(com.chin.stockanalysis.strategy.trade.TUnwindRecordEntity(
                            stockCode = p.stockCode,
                            stockName = if (p.stockName.isNotBlank()) p.stockName else p.stockCode,
                            tradeDate = today, action = action, price = price,
                            periodType = p.periodType, basePositionQty = p.quantity, source = "SIM"
                        ))
                    }
                }
                if (recs.isNotEmpty()) runCatching { db.tUnwindRecordDao().insertAll(recs) }
            }
            withContext(Dispatchers.Main) {
                val total = parseSignals(sigLines).size
                val kept = keptMap.size
                val sectorNote = if (weakBare.isEmpty()) "板块无弱势" else "板块弱[$weakSecNames] 排除${weakBare.size}只"
                statusTv?.text = "✓ ${if (isTt) "做T" else "解套"}信号：$marketNote ｜ $sectorNote ｜ 命中 $kept/$total 条" +
                        if (isTt && kept > 0) "（已推通知）" else ""
                // 执行结果直接内联展示（不再只推通知）
                renderExecResults(usecaseId)
            }
        }
    }

    /**
     * 做T 信号 → 通知中心（KIND_T_TRADE）。
     * 之前只有「自动执行」打开 or 后台推荐表有记录才发，导致通知里看不到做T信号；
     * 这里在信号算出后直接落通知，按 日期+代码+结论 去重，避免重复打扰。
     */
    /** 做T 信号 → 通知中心（KIND_T_TRADE）。标题补生成时间，正文含参数(指标)与结论。 */
    private suspend fun notifyTSignals(sigLines: List<String>) {
        val ctx = requireContext()
        val today = java.time.LocalDate.now().toString()
        val now = java.text.SimpleDateFormat("HH:mm", java.util.Locale.CHINA).format(java.util.Date())
        val prefs = ctx.getSharedPreferences("t_signal_notified", android.content.Context.MODE_PRIVATE)
        val sent = prefs.getStringSet(today, emptySet())?.toMutableSet() ?: mutableSetOf()
        var added = 0
        for ((bare, tri) in parseSignals(sigLines)) {
            val concl = tri.third
            if (concl.isBlank()) continue
            val key = "$bare|${concl.take(12)}"
            if (key in sent) continue
            sent.add(key); added++
            TradeNotifier.send(
                ctx, "做T信号 — ${tri.first} · $now",
                "🕐 $now\n参数：${tri.second}\n结论：$concl", "TSIG_${today}_$bare", TradeNotifier.KIND_T_TRADE
            )
        }
        if (added > 0) prefs.edit().putStringSet(today, sent).apply()
    }

    /** 解套 信号 → 通知中心（KIND_SIGNAL，2026-10-23 补齐：此前只落库不推送）。标题补生成时间，正文含参数(指标)与结论。 */
    private suspend fun notifyUnwindSignals(sigLines: List<String>) {
        val ctx = requireContext()
        val today = java.time.LocalDate.now().toString()
        val now = java.text.SimpleDateFormat("HH:mm", java.util.Locale.CHINA).format(java.util.Date())
        val prefs = ctx.getSharedPreferences("unwind_signal_notified", android.content.Context.MODE_PRIVATE)
        val sent = prefs.getStringSet(today, emptySet())?.toMutableSet() ?: mutableSetOf()
        var added = 0
        for ((bare, tri) in parseSignals(sigLines)) {
            val concl = tri.third
            if (concl.isBlank()) continue
            val key = "$bare|${concl.take(12)}"
            if (key in sent) continue
            sent.add(key); added++
            TradeNotifier.send(
                ctx, "解套信号 — ${tri.first} · $now",
                "🕐 $now\n参数：${tri.second}\n结论：$concl", "USIG_${today}_$bare", TradeNotifier.KIND_SIGNAL
            )
        }
        if (added > 0) prefs.edit().putStringSet(today, sent).apply()
    }

    /**
     * 通知中心内联渲染（2026-10-13）：不再跳转 Activity，直接在当前视图下方展开，
     * 版式与 统计/回测 内联面板一致（灰底卡片 + 列表）。展开即标记全部已读。
     */
    private fun renderNotifInline(container: FrameLayout) {
        container.removeAllViews()
        val ctx = requireContext()
        // 2026-11-08 修「右侧一直有一截空白」：
        // 原先把 vScroll 用 MATCH_PARENT 塞进 hScroll → 内容被钉死在屏宽，
        // 而 list 又写死 minimumWidth=屏宽-24dp、内边距左右各 12dp，两者对不齐就漏白。
        // 现改为 vScroll 宽度 WRAP_CONTENT（内容多宽就多宽），行宽 >= 屏宽-24dp，
        // 这样默认贴满整屏，行内单行超长时才横向溢出并出现横向滚动条。
        // 行最小宽度 = 整屏宽（**不再减 24dp 内边距**）：list 左右不留 padding，改由每行自己留 12dp，
        // 这样短内容的白卡也铺到屏幕右边缘，右边不会再剩一条灰底空白（实时 dump 验证：旧版卡片止于 x=1044）。
        val minRowW = resources.displayMetrics.widthPixels
        val list = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, dp(10), 0, dp(12))
            setBackgroundColor(Color.parseColor("#F5F6FA"))
        }
        val vScroll = ScrollView(ctx).apply {
            isFillViewport = false
            isVerticalScrollBarEnabled = true
            isScrollbarFadingEnabled = false
            addView(list, FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        val hScroll = HorizontalScrollView(ctx).apply {
            isFillViewport = false
            isHorizontalScrollBarEnabled = true
            isScrollbarFadingEnabled = false
            addView(vScroll, FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT,
                ViewGroup.LayoutParams.MATCH_PARENT))
        }
        container.addView(hScroll, FrameLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.MATCH_PARENT))
        lifecycleScope.launch(Dispatchers.IO) {
            val db = StockDatabase.getInstance(ctx)
            val rows = runCatching { db.notifDao().recent(60) }.getOrDefault(emptyList())
            runCatching { db.notifDao().markAllRead() }
            val fmt = SimpleDateFormat("MM-dd HH:mm", Locale.CHINA)
            withContext(Dispatchers.Main) {
                if (rows.isEmpty()) {
                    list.addView(TextView(ctx).apply {
                        text = "（暂无通知）"; textSize = 12f; setTextColor(Color.parseColor("#999999"))
                    })
                } else {
                    // ① 提示行 + 右侧 🧹（2026-11-08 用户要求：在「可左右滑动或复制」右边加清扫图标）
                    val hintRow = LinearLayout(ctx).apply {
                        orientation = LinearLayout.HORIZONTAL
                        gravity = Gravity.CENTER_VERTICAL
                        setPadding(dp(12), 0, dp(6), 0)
                        layoutParams = LinearLayout.LayoutParams(
                            minRowW, ViewGroup.LayoutParams.WRAP_CONTENT).apply { bottomMargin = dp(6) }
                    }
                    hintRow.addView(TextView(ctx).apply {
                        text = "全部通知保留文字，可左右滑动或复制。"
                        textSize = 10f; setTextColor(Color.parseColor("#78909C"))
                        layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
                    })
                    hintRow.addView(TextView(ctx).apply {
                        text = "🧹"; textSize = 14f
                        setTextColor(Color.parseColor("#1565C0"))
                        setPadding(dp(10), dp(2), dp(2), dp(2))
                        contentDescription = "清空通知"
                        isClickable = true
                        setOnClickListener { clearAllNotifications() }
                    })
                    list.addView(hintRow)

                    // ② 通知条目：**只显示文字**（图表/表格渲染 2026-11-08 先下线，后续再加回）
                    rows.forEach { e ->
                        val row = LinearLayout(ctx).apply {
                            orientation = LinearLayout.VERTICAL
                            setBackgroundColor(Color.WHITE)
                            setPadding(dp(12), dp(6), dp(12), dp(6))
                            minimumWidth = minRowW       // 短内容也铺满整行，右侧不留空
                            layoutParams = LinearLayout.LayoutParams(
                                ViewGroup.LayoutParams.WRAP_CONTENT,
                                ViewGroup.LayoutParams.WRAP_CONTENT).apply { bottomMargin = dp(6) }
                        }
                        row.addView(TextView(ctx).apply {
                            text = "· ${fmt.format(java.util.Date(e.ts))}  ${e.title}\n${e.content}"
                            textSize = 11.5f; setTextColor(Color.parseColor("#333333"))
                            setLineSpacing(2f, 1.0f); setPadding(0, dp(4), 0, dp(4))
                            setTextIsSelectable(true)
                            // 不自动换行 → 单行超长时横向溢出，配合外层 hScroll 左右拖动
                            setHorizontallyScrolling(true)
                            layoutParams = LinearLayout.LayoutParams(
                                ViewGroup.LayoutParams.WRAP_CONTENT,
                                ViewGroup.LayoutParams.WRAP_CONTENT)
                            isClickable = true
                            setOnClickListener { copyNotif(e.title, e.content) }
                        })
                        row.addView(TextView(ctx).apply {
                            text = "📋 复制"; textSize = 11f
                            setTextColor(Color.parseColor("#1565C0"))
                            setPadding(0, dp(2), 0, dp(2))
                            // 固定成「可视宽度」的框 + 文本右对齐：正文不换行会撑宽整行，
                            // 若用 WRAP + gravity=END，复制会被推到屏幕外（实测 bounds 只剩 9px 可见）。
                            gravity = Gravity.END
                            layoutParams = LinearLayout.LayoutParams(
                                minRowW - dp(24),
                                ViewGroup.LayoutParams.WRAP_CONTENT)
                            isClickable = true; setOnClickListener { copyNotif(e.title, e.content) }
                        })
                        list.addView(row)
                    }
                }
                notifBadgeTv?.visibility = View.GONE
            }
        }
    }

    /** 🧹 清空通知（2026-11-08）：只删 notif_record 表，不动选股/做T 台账；清完立即重渲。 */
    private fun clearAllNotifications() {
        val ctx = requireContext()
        lifecycleScope.launch {
            withContext(Dispatchers.IO) {
                runCatching { StockDatabase.getInstance(ctx).notifDao().clearAll() }
            }
            notifBadgeTv?.visibility = View.GONE
            renderNotifInline(notifContainer)
        }
    }

    /** 通知页：点击条目或 📋 复制全文到剪贴板（2026-10-23）。 */
    private fun copyNotif(title: String, content: String) {
        try {
            val cm = requireContext().getSystemService(android.content.Context.CLIPBOARD_SERVICE) as android.content.ClipboardManager
            cm.setPrimaryClip(android.content.ClipData.newPlainText(title, content))
            android.widget.Toast.makeText(requireContext(), "已复制：$title", android.widget.Toast.LENGTH_SHORT).show()
        } catch (_: Exception) { }
    }

    /** 回到周期视图（原 ensurePeriodView 语义） */
    private fun ensurePeriodView() { setViewMode(0) }

    /**
     * 顶部 ⟳ 刷新：重跑当前所在子页。
     * 选股(0)→三周期+ETF 选股；做T(1)/解套(2)/回测(3)/统计(5)/持仓(6)→各自 Fragment.refreshWorkbench()；
     * 通知(7)/抄底(8) 为内联视图，直接重渲。
     */
    private fun refreshCurrentTradeTab() {
        when (tradeMode) {
            0 -> runSelectionRefresh()                       // 选股：短/中/长 三周期 + ETF
            1 -> refreshPageByTag("ttrade_overview")         // 做T
            2 -> refreshPageByTag("unwind_overview")         // 解套
            3 -> refreshPageByTag("backtest")                // 回测
            5 -> refreshPageByTag("stats")                   // 统计
            6 -> refreshPageByTag("signal")                  // 持仓/信号
            7 -> renderNotifInline(notifContainer)           // 通知（内联重渲）
            12 -> (childFragmentManager.findFragmentByTag("tech_signal") as? TechIndicatorQuantFragment)
                ?.refresh()                                                                    // 技术指标
        }
        // 刷新只重跑当前子页；apk↔pc 持仓同步已独立为「☁ 同步」按钮（见 buildUI 行2），不再并入刷新。
    }

    /** 取当前激活的子 Fragment 并触发其刷新（实现 WorkbenchRefreshable 即可被此处统一调度）。 */
    private fun refreshPageByTag(tag: String) {
        (childFragmentManager.findFragmentByTag(tag) as? WorkbenchRefreshable)?.refreshWorkbench()
    }

    /** 参数条尾部第 4 个按钮形态：同步 / 信号 / 无。 */
    private enum class TrailingBtn { SYNC, SIGNAL, NONE }

    /**
     * 2026-10-20：构建一份「公共参数条」（交易日 / 仅主板 / 刷新 / 可选尾部按钮）。
     * 每个子页各持有一份独立视图，但都读写 QuantWorkbenchState 共享状态；
     * onRefresh 为该页专属刷新动作；trailing 决定第 4 按钮：
     *   SYNC   → 「☁ 同步」(写 apk 精选 + 云双向同步，见 syncAll)
     *   SIGNAL → 「信号」(跳「持仓/信号」汇总页 mode 6 查看信号历史)
     *   NONE   → 不显示第 4 按钮
     */
    private fun buildParamsBar(
        onRefresh: () -> Unit,
        trailing: TrailingBtn = TrailingBtn.SYNC
    ): LinearLayout {
        val ctx = requireContext()
        val bar = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = android.view.Gravity.CENTER_VERTICAL
            setPadding(dp(10), dp(2), dp(10), dp(2))
            setBackgroundColor(Color.WHITE)
        }
        val datePicker = TradingDayPickerView(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { marginStart = 4; marginEnd = 6 }
            // 初始读取共享状态；写入共享状态后所有页面直接读到最新值
            selectedDate = QuantWorkbenchState.tradeDate
            onDateChanged = { d -> QuantWorkbenchState.tradeDate = d }
        }
        // 2026-11-13：工作台「仅主板」由 Switch 改为与雷达一致的胶囊「仅主板 开/关」（用户口径）
        val boardPill = com.chin.stockanalysis.strategy.trade.ui.QuantUiKit.pillToggle(
            ctx, "仅主板", QuantWorkbenchState.mainBoardOnly, "#E0E0E0", "clear"
        ) { on ->
            QuantWorkbenchState.mainBoardOnly = on
            onRefresh()
        }
        val boardPillRef = java.lang.ref.WeakReference(boardPill)
        val unregBoardPill = QuantWorkbenchState.observeMainBoard { on ->
            boardPillRef.get()?.let {
                com.chin.stockanalysis.strategy.trade.ui.QuantUiKit.paintPill(it, on, "仅主板", "#E0E0E0", "clear")
            }
        }
        boardPill.addOnAttachStateChangeListener(object : android.view.View.OnAttachStateChangeListener {
            override fun onViewAttachedToWindow(v: android.view.View) {}
            override fun onViewDetachedFromWindow(v: android.view.View) { unregBoardPill() }
        })
        val refreshBtn = TextView(ctx).apply {
            text = "刷新"; textSize = 13f; setTextColor(Color.parseColor("#1565C0"))
            gravity = android.view.Gravity.CENTER
            setPadding(dp(10), 0, dp(6), 0); isClickable = true
            setOnClickListener { onRefresh() }
        }
        bar.addView(datePicker); bar.addView(boardPill); bar.addView(refreshBtn)
        // 2026-11-04 用户口径：选股页「四相/三态」胶囊已移除 ——
        //   长线固定走四相（phase_long_{stake}），短线/中线固定走三态链，不再让用户切。
        when (trailing) {
            TrailingBtn.SYNC -> {
                // 2026-10-20：apk↔pc 持仓互相同步独立为按钮，不并入「刷新」。
                bar.addView(TextView(ctx).apply {
                    text = "☁ 同步"; textSize = 13f; setTextColor(Color.WHITE)
                    gravity = android.view.Gravity.CENTER
                    background = GradientDrawable().apply {
                        shape = GradientDrawable.RECTANGLE; cornerRadius = dp(8).toFloat()
                        setColor(Color.parseColor("#00897B"))
                    }
                    setPadding(dp(10), 0, dp(6), 0); isClickable = true
                    setOnClickListener { syncAll() }
                })
            }
            TrailingBtn.SIGNAL -> {
                // 信号：跳「持仓/信号」汇总页（mode 6）并自动切到「信号」Tab 查看信号历史。
                bar.addView(TextView(ctx).apply {
                    text = "信号"; textSize = 13f; setTextColor(Color.WHITE)
                    gravity = android.view.Gravity.CENTER
                    background = GradientDrawable().apply {
                        shape = GradientDrawable.RECTANGLE; cornerRadius = dp(8).toFloat()
                        setColor(Color.parseColor("#5E35B1"))
                    }
                    setPadding(dp(10), 0, dp(6), 0); isClickable = true
                    setOnClickListener {
                        setViewMode(6)
                        childFragmentManager.executePendingTransactions()
                        (childFragmentManager.findFragmentByTag("signal") as?
                            com.chin.stockanalysis.strategy.trade.SignalWorkbenchFragment)?.showSignals()
                    }
                })
            }
            TrailingBtn.NONE -> { /* 回测页不显示第 4 按钮 */ }
        }
        // 记录内部控件引用，供切回该页时从共享状态回灌
        bar.tag = Pair<View, View>(datePicker, boardPill)
        return bar
    }

    /** 切回某页时把共享状态回灌到该页独立的参数条控件（各页视图独立，但保持与最新状态一致）。 */
    private fun syncBarFromState(bar: LinearLayout) {
        val pair = bar.tag as? Pair<*, *> ?: return
        (pair.first as? TradingDayPickerView)?.selectedDate = QuantWorkbenchState.tradeDate
        (pair.second as? android.widget.TextView)?.let {
            com.chin.stockanalysis.strategy.trade.ui.QuantUiKit.paintPill(it, QuantWorkbenchState.mainBoardOnly, "仅主板", "#E0E0E0", "clear")
        }
    }

    /**
     * 选股页 ⟳ 刷新（2026-10-25 重写：让四页 log view 真正跑起来）。
     *
     * 【旧实现的两个致命点】
     *  ① 在工作台内部另起 `DagTradeExecutor.execute` 跑四套 usecase，**不走周期页**；
     *  ② `onNodeProgress = { _, _ -> }` / `onNodeDone = { _, _, _, _ -> }` 是空回调
     *  → 用户点刷新后 短线/中线/长线/基金 四个页签的 log view 一点动静都没有
     *    （所以「点建仓可以看到日志、点刷新看不到」）。
     *
     * 【现实现】与「一键建仓」(runQuickBuild) 完全同一条路径：
     *  ① 先在工作台跑 common 公共研判（日志打在短线页）；
     *  ② 把 stageOutputs 播种给 4 个页签各自的 runDagPipeline（period 专属 usecase）；
     *  ③ 每页 log view 实时打印 节点进入/完成/输出，进度条/状态行同步。
     * 与建仓的唯一区别：不注册 quickBuildAllDone 聚合窗（刷新不弹窗，只看各页结果）。
     */
    /** 选股刷新重入标记（独立于「建仓」的 QuantWorkbenchState.quickBuildActive，互不影响） */
    @Volatile
    private var selectionRefreshRunning = false

    /** 2026-11-11 用户需求①：周期页下拉 → 与顶部「⟳ 刷新」完全同一条选股路径。
     *  返回 true 表示工作台已接管（子页不自己刷持仓、不提前收指示器）。 */
    fun onPullRefreshFromTab(): Boolean {
        if (selectionRefreshRunning) {
            Log.w(TAG, "下拉选股刷新：上一轮仍在执行，忽略")
            releaseRefreshUi()
            return true
        }
        runSelectionRefresh()
        return true
    }

    /** 选股 DAG 结束/异常时统一收起四个周期页的下拉指示器。 */
    private fun releaseRefreshUi() {
        runCatching {
            childFragmentManager.fragments.filterIsInstance<QuantFragmentBase>()
                .forEach { it.finishPullRefresh() }
        }
    }

    private fun runSelectionRefresh() {
        if (selectionRefreshRunning) {
            Log.w(TAG, "选股刷新：上一轮仍在执行，忽略重复点击")
            releaseRefreshUi()
            return
        }
        selectionRefreshRunning = true
        // 5 分钟后自动复位（某页异常时不至于让刷新永久不可用）
        lifecycleScope.launch {
            kotlinx.coroutines.delay(5 * 60 * 1000L)
            selectionRefreshRunning = false
            releaseRefreshUi()
        }
        val ctx = requireContext()
        val isTrading = com.chin.stockanalysis.stock.database.ChinaMarketTradingHours.a股是否交易中()
        // 页序 = PeriodTabAdapter：0 短线 / 1 中线 / 2 长线 / 3 基金
        val jobs = listOf(
            Triple(0, "short_term_period", "短线"),
            Triple(1, "mid_term_period", "中线"),
            Triple(2, "long_term_period", "长线"),
            Triple(3, "etf_five_condition", "基金")
        )
        childFragmentManager.executePendingTransactions()
        // 立即给四页 log view 反馈「指令已接收」（不等行情/公共研判）
        childFragmentManager.fragments.filterIsInstance<QuantFragmentBase>()
            .forEach { it.onQuickBuildReceived() }
        lifecycleScope.launch(Dispatchers.IO) {
            // ① 刷新核心池今日实时行情（与一键建仓同口径，避免用旧价选股）
            try {
                val stocks = com.chin.stockanalysis.strategy.data.HistoricalDataFetcher.getTopStocks(ctx)
                com.chin.stockanalysis.strategy.data.HistoricalDataFetcher(ctx).refreshTodayRealtime(stocks)
            } catch (e: Exception) {
                Log.w(TAG, "[刷新] 实时行情刷新失败: ${e.message}")
            }
            // ② 公共研判只跑一次（日志显示在短线页），再播种给四页
            var commonOutputs: Map<String, Any?> = emptyMap()
            val latch = java.util.concurrent.CountDownLatch(1)
            withContext(Dispatchers.Main) {
                childFragmentManager.executePendingTransactions()
                val firstFrag = childFragmentManager.findFragmentByTag("f0") as? QuantFragmentBase
                if (firstFrag != null) {
                    firstFrag.runCommonPipeline { outputs ->
                        commonOutputs = outputs
                        latch.countDown()
                    }
                } else {
                    Log.w(TAG, "[刷新] 短线页未就绪，跳过公共研判（四页回退完整流程）")
                    latch.countDown()
                }
            }
            latch.await(3, java.util.concurrent.TimeUnit.MINUTES)
            val seed = commonOutputs
            Log.i(TAG, "[刷新] 公共研判 stage=${seed.size}（空则四页各跑完整流程）")
            // ③ 四页各自执行：每页 runDagPipeline → log view 实时打印节点日志
            withContext(Dispatchers.Main) {
                val keepPage = periodPager.currentItem
                periodPager.setCurrentItem(1, false)   // 触发中间页创建；offscreenPageLimit=4 保证四页存活
                childFragmentManager.executePendingTransactions()
                jobs.forEach { (idx, uc, title) ->
                    Log.i(TAG, "[刷新] 触发 $title → $uc (seed=${seed.size})")
                    runOnPeriodTab(
                        idx, "build", saveAsAiOnly = !isTrading,
                        useCaseId = uc, seedStageOutputs = seed
                    )
                }
                // 2026-11-11：刷新不应把用户当前所在周期页强行跳走，稍后还原
                periodPager.post { runCatching { periodPager.setCurrentItem(keepPage, false) } }
                releaseRefreshUi()
            }
            // 2026-11-10 审计修复：原来只靠 5 分钟 delay 复位，
            // 刷新正常完成后 5 分钟内再点「刷新」会被重入检查吞掉。
            selectionRefreshRunning = false
        }
    }

    private fun buildUI() {
        // ── 行1：选股 + 同步 + 交易日 + 仅主板（2026-09-16 用户需求：共占一行，行数从 4 收敛到 2）──
        // 2026-09-11：按钮由整行填充的「🚀 一键建仓」改为固定 32dp 圆形「建仓」。
        // ── 行1：选股 / 持仓 / 做T / 解套 / 回测（2026-10-11 用户需求：买卖拆为 做T + 解套 两独立圆形钮；全部圆形控件；同步已并入顶部⟳刷新，不再单设）──
        rootLayout.addView(LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = android.view.Gravity.CENTER_VERTICAL
            setPadding(dp(6), dp(3), dp(6), dp(3))
            setBackgroundColor(Color.WHITE)
            // 选股
            addView(TextView(requireContext()).apply {
                // 2026-09-26 用户需求：工作台顶部这颗改名为「选股」（页面内的那颗已统一叫「建仓」）
                text = "选股"; textSize = 10f; setTextColor(Color.WHITE)
                gravity = Gravity.CENTER
                background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#E65100")) }
                isClickable = true; setOnClickListener { setViewMode(0) }
            }.also { selectBtn = it }, LinearLayout.LayoutParams(0, dp(32), 1f).apply { leftMargin = dp(1); rightMargin = dp(1) })
            // 持仓（圆形）：2026-11-11 之后恢复 —— 用户要求工作台顶栏保留「持仓」入口
            // （账户/持仓管理统一在持仓页，但顶栏直达入口仍须存在，否则进不去持仓页）。
            addView(TextView(requireContext()).apply {
                text = "持仓"; textSize = 10f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
                background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#EF6C00")) }
                isClickable = true; setOnClickListener { setViewMode(6) }
            }.also { signalBtn = it }, LinearLayout.LayoutParams(0, dp(32), 1f).apply { leftMargin = dp(1); rightMargin = dp(1) })

            // 回测（圆形）—— 2026-12-17 用户口径「回测基本没用」，隐藏入口（mode3 深链仍可用）
            addView(TextView(requireContext()).apply {
                text = "回测"; textSize = 10f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
                background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#2E7D32")) }
                isClickable = true; setOnClickListener { setViewMode(3) }
                visibility = View.GONE
            }.also { backtestBtn = it }, LinearLayout.LayoutParams(0, dp(32), 1f).apply { leftMargin = dp(1); rightMargin = dp(1) })
            // 统计（圆形，工作台统计，置于行末最右侧，2026-10-11 自「数据」tab 迁入）
            addView(TextView(requireContext()).apply {
                text = "统计"; textSize = 9f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
                background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#00897B")) }
                isClickable = true; setOnClickListener { setViewMode(5) }
            }.also { statsBtn = it }, LinearLayout.LayoutParams(0, dp(32), 1f).apply { leftMargin = dp(1); rightMargin = dp(1) })
            // ETF持仓成分（圆形，2026-10-21 新增：每个ETF前十大重仓股表格，作短线/中线/长线选股参考输入源）
            addView(TextView(requireContext()).apply {
                text = "ETF"; textSize = 9f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
                background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#00695C")) }
                isClickable = true; setOnClickListener { setViewMode(9) }
            }.also { etfHoldBtn = it; it.visibility = View.GONE }, LinearLayout.LayoutParams(0, dp(32), 1f).apply { leftMargin = dp(1); rightMargin = dp(1) })
            // 高息（圆形，2026-10-27；2026-10-29 由「股息」更名「高息」与 exe 同步，读 PC 同步的 dividend_watch.json）
            addView(TextView(requireContext()).apply {
                text = "高息"; textSize = 9f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
                background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#B8860B")) }
                isClickable = true; setOnClickListener { setViewMode(10) }
            }.also { dividendBtn = it; it.visibility = View.GONE }, LinearLayout.LayoutParams(0, dp(32), 1f).apply { leftMargin = dp(1); rightMargin = dp(1) })
            // 因子画像（圆形，2026-10-28：对齐 exe「🧪 因子」，手机端做单票因子历史分位）
            addView(TextView(requireContext()).apply {
                text = "因子"; textSize = 9f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
                background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#6A1B9A")) }
                isClickable = true; setOnClickListener { setViewMode(11) }
            }.also { factorBtn = it; it.visibility = View.GONE }, LinearLayout.LayoutParams(0, dp(32), 1f).apply { leftMargin = dp(1); rightMargin = dp(1) })
            // 技术指标（圆形，2026-10-30 移植 maosheng 的「技术指标」页：6 信号 x 20 分打分）
            addView(TextView(requireContext()).apply {
                text = "指标"; textSize = 9f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
                background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#0277BD")) }
                isClickable = true; setOnClickListener { setViewMode(12) }
            }.also { techBtn = it; it.visibility = View.GONE }, LinearLayout.LayoutParams(0, dp(32), 1f).apply { leftMargin = dp(1); rightMargin = dp(1) })
            // 埋伏对照（圆形，2026-11-08：四源共振对照 —— ETF持仓/高息/因子/信号低吸 具体股票并排，可见）
            addView(TextView(requireContext()).apply {
                text = "对照"; textSize = 9f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
                background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#C62828")) }
                isClickable = true; setOnClickListener { setViewMode(13) }
            }.also { compareBtn = it; it.visibility = View.GONE }, LinearLayout.LayoutParams(0, dp(32), 1f).apply { leftMargin = dp(1); rightMargin = dp(1) })
            // 通知中心（圆形，2026-10-12 自「我的」迁入，置于「统计」之后）
            val ncBadge = TextView(requireContext()).apply {
                text = ""; textSize = 9f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
                background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#D32F2F")) }
                visibility = View.GONE
            }
            val ncFrame = FrameLayout(requireContext()).apply {
                addView(TextView(requireContext()).apply {
                    text = "通知"; textSize = 9f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
                    background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#5E35B1")) }
                    isClickable = true
                    // 2026-10-13：不再 startActivity 跳全屏页，改为当前视图下方内联展开（mode 7）
                    setOnClickListener { setViewMode(7) }
                }.also { notifBtn = it }, FrameLayout.LayoutParams(
                    FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))
                addView(ncBadge, FrameLayout.LayoutParams(dp(16), dp(16)).apply { gravity = Gravity.TOP or Gravity.END })
            }
            notifBadgeTv = ncBadge
            addView(ncFrame, LinearLayout.LayoutParams(0, dp(32), 1f).apply { leftMargin = dp(1); rightMargin = dp(1) })
            // 行情（圆形，2026-11-08：全球指数 + A股状态 + 沪深成交额 汇总页）
            addView(TextView(requireContext()).apply {
                text = "行情"; textSize = 9f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
                background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#1565C0")) }
                isClickable = true; setOnClickListener { setViewMode(14) }
            }.also { marketBtn = it }, LinearLayout.LayoutParams(0, dp(32), 1f).apply { leftMargin = dp(1); rightMargin = dp(1) })
            // 未读角标（与通知中心同源，总数）
            lifecycleScope.launch {
                val unread = runCatching {
                    kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                        com.chin.stockanalysis.stock.database.StockDatabase.getInstance(requireContext())
                            .notifDao().unreadCount()
                    }
                }.getOrDefault(0)
                if (unread > 0) {
                    ncBadge.text = if (unread > 99) "99+" else unread.toString()
                    ncBadge.visibility = View.VISIBLE
                }
            }
        })
        // 2026-10-20：原顶部「行2」公共参数条已改为「每页各带一份」，
        // 由下方 buildPerPageParamsBars() 在各内容 View 前插入各自独立的一份（共享 QuantWorkbenchState 状态）。
        // 2026-10-13 用户需求：删除「沪深300 空头排列 + 技术资金」整行提示（不再需要）。
        // （etfGateTv 保持为 null，applyEtfGate 因此自动 no-op，不会残留空位。）

        // ── 公共「周期」行：选项随当前 Tab 切换（/长线无周期选择时隐藏）──
        rootLayout.addView(LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(8, 2, 8, 4)
            setBackgroundColor(Color.WHITE)
            addView(TextView(requireContext()).apply {
                textSize = 11f
                setTextColor(Color.parseColor("#333333"))
                setTypeface(typeface, Typeface.BOLD)
                setPadding(0, 0, 4, 0)
            }.also { periodLabelTv = it })
            addView(RadioGroup(requireContext()).apply {
                orientation = RadioGroup.HORIZONTAL
            }.also { periodRadioGroup = it }, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ))
            // 2026-11-08：右侧「沪深成交额」读数（随工作台刷新更新）
            addView(TextView(requireContext()).apply {
                text = "成交 --"
                textSize = 10f
                setTextColor(Color.parseColor("#5C6BC0"))
                gravity = Gravity.END or Gravity.CENTER_VERTICAL
                setPadding(8, 0, 0, 0)
            }.also { turnoverTv = it }, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        }.also { periodRow = it })

        // ── 周期集成区：内嵌 短/中/长 三周期页 + 实仓（复用周期 Fragment）──
        // 公共参数走共享状态，周期页创建后自行读取，无需推送；
        // 生命周期回调仅负责在首个周期 Fragment 创建时初始化公共「周期」行 UI。
        childFragmentManager.registerFragmentLifecycleCallbacks(object : FragmentManager.FragmentLifecycleCallbacks() {
            override fun onFragmentViewCreated(fm: FragmentManager, f: Fragment, v: View, savedInstanceState: Bundle?) {
                super.onFragmentViewCreated(fm, f, v, savedInstanceState)
                if (f is QuantFragmentBase) {
                    val pos = (f.tag ?: "").removePrefix("f").toIntOrNull() ?: -1
                    if (pos == currentTab) updateCommonRowsForTab(pos, f)
                }
            }
        }, false)
        periodTabLayout = TabLayout(requireContext()).apply {
            setSelectedTabIndicatorColor(Color.parseColor("#E65100"))
            setTabTextColors(Color.parseColor("#999999"), Color.parseColor("#E65100"))
            setBackgroundColor(Color.WHITE)
            elevation = 2f
            // 2026-10-08：新增「技术指标」后共 7 个页签，窄屏下改为可横向滑动，避免末位被挤没
            tabMode = TabLayout.MODE_SCROLLABLE
            isTabIndicatorFullWidth = false
        }
        rootLayout.addView(periodTabLayout)
        // adapter 延后到「真正进入选股页」再设（见 ensureSelectPager），避免启动瞬间构建三周期 pager。
        periodPager = ViewPager2(requireContext()).apply { offscreenPageLimit = 4 }
        rootLayout.addView(periodPager, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        // 2026-10-10 回溯内联容器（默认隐藏，点「回溯」切换显示）
        backtestContainer = FrameLayout(requireContext()).apply { id = View.generateViewId(); visibility = View.GONE }
        rootLayout.addView(backtestContainer, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        // 2026-10-11 做T视图容器（默认隐藏，点「做T」切换显示，内联渲染做T信号+卖出评估）
        tradeOpsContainer = FrameLayout(requireContext()).apply { id = View.generateViewId(); visibility = View.GONE }
        rootLayout.addView(tradeOpsContainer, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        // 2026-10-11 解套视图容器（默认隐藏，点「解套」切换显示，内联渲染解套方案）
        unwindContainer = FrameLayout(requireContext()).apply { id = View.generateViewId(); visibility = View.GONE }
        rootLayout.addView(unwindContainer, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        // 2026-10-11 统计 视图容器（默认隐藏，点「统计」切换显示，内联复用 StrategyImportFragment 的「工作台统计」页）
        statsContainer = FrameLayout(requireContext()).apply { id = View.generateViewId(); visibility = View.GONE }
        rootLayout.addView(statsContainer, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        // 2026-10-11 信号 视图容器（默认隐藏，点「信号」切换显示，内联渲染 选股/做T/解套 三类信号）
        signalContainer = FrameLayout(requireContext()).apply { id = View.generateViewId(); visibility = View.GONE }
        rootLayout.addView(signalContainer, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        // 2026-10-13 通知 视图容器（默认隐藏，点「通知」在当前视图下方内联展开，样式同 统计/回测）
        notifContainer = FrameLayout(requireContext()).apply { id = View.generateViewId(); visibility = View.GONE }
        rootLayout.addView(notifContainer, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        // 2026-10-21 ETF持仓成分 视图容器（默认隐藏，点「ETF」切换显示）
        etfHoldingsContainer = FrameLayout(requireContext()).apply {
            id = View.generateViewId(); visibility = View.GONE
            setBackgroundColor(Color.parseColor("#0E1116"))
        }
        rootLayout.addView(etfHoldingsContainer, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        // 2026-10-27 高股息 视图容器（默认隐藏，点「股息」切换显示，读 PC 同步的 dividend_watch.json）
        dividendContainer = FrameLayout(requireContext()).apply {
            id = View.generateViewId(); visibility = View.GONE
            setBackgroundColor(Color.parseColor("#0E1116"))
        }
        rootLayout.addView(dividendContainer, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        // 2026-10-28 因子画像 视图容器（mode 11，单票因子分位，离线可算）
        factorContainer = FrameLayout(requireContext()).apply {
            id = View.generateViewId(); visibility = View.GONE
            setBackgroundColor(Color.parseColor("#0E1116"))
        }
        rootLayout.addView(factorContainer, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        // 2026-10-30 技术指标 视图容器（mode 12，6 信号 x 20 分打分，本地日线即可算）
        techContainer = FrameLayout(requireContext()).apply {
            id = View.generateViewId(); visibility = View.GONE
            setBackgroundColor(Color.parseColor("#0E1116"))
        }
        rootLayout.addView(techContainer, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        // 2026-11-08 埋伏对照 视图容器（默认隐藏，点「对照」切换显示）
        compareContainer = FrameLayout(requireContext()).apply {
            id = View.generateViewId(); visibility = View.GONE
            setBackgroundColor(Color.parseColor("#0E1116"))
        }
        rootLayout.addView(compareContainer, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        // 2026-11-08 行情 视图容器（mode 14，默认隐藏）
        marketContainer = FrameLayout(requireContext()).apply {
            id = View.generateViewId(); visibility = View.GONE
            setBackgroundColor(Color.parseColor("#F5F6FA"))
        }
        rootLayout.addView(marketContainer, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        // 2026-10-20：为各子页创建独立公共参数条（视图独立，共享 QuantWorkbenchState）。
        // 尾部第4按钮按页面差异化：选股/持仓=☁同步；做T/解套/抄底=信号(跳持仓/信号页)；回测=无；统计/通知=无参数条。
        // 2026-10-28 用户口径：全工作台只保留「持仓页」一颗「☁ 同步」（PC持仓→账户管理 + APK对比包→PC），
        // 选股页不再放同步钮；参数/候选等下载统一到 远程 → 📥 同步 页。
        selectParamsBar = buildParamsBar({ runSelectionRefresh() }, TrailingBtn.NONE)
        tradeParamsBar = buildParamsBar({ refreshPageByTag("ttrade_overview") }, TrailingBtn.SIGNAL)
        unwindParamsBar = buildParamsBar({ refreshPageByTag("unwind_overview") }, TrailingBtn.SIGNAL)
        backtestParamsBar = buildParamsBar({ refreshPageByTag("backtest") }, TrailingBtn.NONE)
        signalParamsBar = buildParamsBar({ refreshPageByTag("signal") }, TrailingBtn.SYNC)
        rootLayout.addView(selectParamsBar, rootLayout.indexOfChild(periodTabLayout))
        rootLayout.addView(tradeParamsBar, rootLayout.indexOfChild(tradeOpsContainer))
        rootLayout.addView(unwindParamsBar, rootLayout.indexOfChild(unwindContainer))
        rootLayout.addView(backtestParamsBar, rootLayout.indexOfChild(backtestContainer))
        rootLayout.addView(signalParamsBar, rootLayout.indexOfChild(signalContainer))
        // 初始仅 选股(mode 0) 显示；其余随 setViewMode 显隐
        listOf(tradeParamsBar, unwindParamsBar, backtestParamsBar, signalParamsBar)
            .forEach { it.visibility = View.GONE }
        // 2026-11-05：抄底已抽离为独立 DipPageFragment，工作台不再接受 initial_mode 嵌入
        ensureSelectPager()
        setViewMode(0)
    }

    /**
     * 2026-11-05：选股页（三周期 ViewPager）**惰性构建**。
     *
     * 以前在 buildUI 里无条件 `adapter = PeriodTabAdapter(...)`，ViewPager2 会立刻创建
     * f0/f1/f2 三个周期页并各自跑选股刷新 —— 抄底/因子等页从雷达进来时白等这几秒。
     * 现在只有用户真正切到「选股」（mode 0）才建 adapter 与 TabLayoutMediator。
     */

    private fun ensureSelectPager() {
        if (periodPager.adapter != null) return
        periodPager.adapter = PeriodTabAdapter(this)
        TabLayoutMediator(periodTabLayout, periodPager) { tab, position ->
            tab.text = when (position) {
                0 -> getString(com.chin.stockanalysis.R.string.tab_short)
                1 -> getString(com.chin.stockanalysis.R.string.tab_mid)
                2 -> getString(com.chin.stockanalysis.R.string.tab_long)
                // 2026-12-17 dev 口径：第 4 页改为基金（etf_five_condition）；
                // 2026-12-21 合并 maosheng 线：末尾保留「技术指标」多信号选股页
                3 -> getString(com.chin.stockanalysis.R.string.tab_fund)
                4 -> "技术指标"
                else -> throw IllegalStateException("period tab count mismatch: $position")
            }
        }.attach()
        periodPager.registerOnPageChangeCallback(object : ViewPager2.OnPageChangeCallback() {
            override fun onPageSelected(position: Int) {
                super.onPageSelected(position)
                currentTab = position
                childFragmentManager.executePendingTransactions()
                val frag = childFragmentManager.findFragmentByTag("f$position") as? QuantFragmentBase
                updateCommonRowsForTab(position, frag)
                frag?.refreshPositions()
                // 2026-11-10: switching period tabs must NOT auto-run selection; only the refresh button / pull-to-refresh does.
            }
        })
    }

    /**
     * 2026-09-24 用户需求②：「推送实仓」按钮（选股上下文）。
     * 走 PC 确定性指令 /pushholdings → _push_holdings.py 推送到远程面板「量化精选」Tab。
     * （原在实仓 tab，现移到此处，避免与量化持仓录入混在一起。）
     */
    private fun pushRealHoldingsToStock() {
        lifecycleScope.launch(kotlinx.coroutines.Dispatchers.IO) {
            // 2026-09-30：实仓按钮先即时消费 PC 端 pc_refined.json → 刷新「持仓 → pc 精选」(quant_auto) 账号，
            // 再按原逻辑请求 PC 把本机实仓推送到远程面板「量化精选」Tab（两件事，不冲突）。
            val pcCount = try {
                com.chin.stockanalysis.strategy.trade.SimulatedPickEngine
                    .consumePcRefinedFile(requireContext().applicationContext)
            } catch (_: Exception) { -1 }
            val ok = try {
                val r = com.chin.stockanalysis.stock.data.PcBridgeClient.sendMsg("/pushholdings")
                r.contains("\"ok\":true") || r.contains("\"ok\": true")
            } catch (_: Exception) { false }
            kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Main) {
                val pcPart = when {
                    pcCount > 0 -> "持仓→pc精选 已刷新 $pcCount 只"
                    pcCount == 0 -> "持仓→pc精选 无新数据"
                    else -> "持仓→pc精选 刷新失败(本地无 pc_refined.json？)"
                }
                Toast.makeText(requireContext(),
                    "$pcPart；远程面板量化精选 ${if (ok) "已请求推送" else "发送失败"}",
                    Toast.LENGTH_SHORT).show()
            }
        }
    }

    /**
     * 2026-09-30：把原「推送」+「实仓」合并为一颗「同步」钮，一次点击完成两件事：
     * ① APK 本地 AI 精选（最新一次运行，ai_selected_stock）写入「apk 精选」(main) 账户（各200股）
     *    + 经 ServerChan/PushPlus/系统通知发我本人；
     * ② 消费 PC 端 pc_refined.json 刷新「pc 精选」(quant_auto) 账号
     *    + 经 /pushholdings 请求 PC 把 exe 实仓推送到远程面板「量化精选」Tab。
     */
    private fun syncAll() {
        lifecycleScope.launch(kotlinx.coroutines.Dispatchers.IO) {
            val ctx = requireContext().applicationContext
            // ① apk 精选：本地 AI 精选 → apk精选 账户
            val list = try {
                com.chin.stockanalysis.stock.database.StockDatabase.getInstance(ctx)
                    .aiSelectedStockDao().getLatestBatch()
            } catch (_: Exception) {
                emptyList<com.chin.stockanalysis.stock.database.AiSelectedStockEntity>()
            }
            var apkMsg = "无本地精选，先点『选股』"
            if (list.isNotEmpty()) {
                val cands = list.map {
                    SimulatedPickEngine.SimCandidate(code = it.stockCode, name = it.stockName, score = it.score, price = it.buyPrice)
                }
                SimulatedPickEngine.pushApkPicks(ctx, cands)
                val title = "📤 APK 本地精选（${list.size} 只）"
                val body = buildString {
                    for (s in list) {
                        appendLine("${s.stockCode} ${s.stockName} | ${s.source} | 评分${s.score}" +
                            if (s.buyPrice > 0) " | 价${s.buyPrice}" else "")
                        if (s.reason.isNotBlank()) appendLine("   ↳ ${s.reason.take(60)}")
                    }
                    appendLine("\n（来源：APK 本地 ai_selected_stock，最新执行批次）")
                }
                TradeNotifier.send(ctx, title, body.toString(),
                    "apk_pick_${System.currentTimeMillis()}", TradeNotifier.KIND_PC_PUSH)
                apkMsg = "apk精选 已写入 ${list.size} 只(各200股)"
            }
            // ② pc 精选：消费 pc_refined.json 刷新 + 推送 exe 实仓到远程面板
            val pcCount = try {
                com.chin.stockanalysis.strategy.trade.SimulatedPickEngine.consumePcRefinedFile(ctx)
            } catch (_: Exception) { -1 }
            val ok = try {
                val r = com.chin.stockanalysis.stock.data.PcBridgeClient.sendMsg("/pushholdings")
                r.contains("\"ok\":true") || r.contains("\"ok\": true")
            } catch (_: Exception) { false }
            val pcPart = when {
                pcCount > 0 -> "持仓→pc精选 已刷新 $pcCount 只"
                pcCount == 0 -> "持仓→pc精选 无新数据"
                else -> "持仓→pc精选 刷新失败(本地无 pc_refined.json？)"
            }
            // ③ 云同步（2026-10-28 用户口径收窄）：工作台只保留两件事 ——
            //    ① APK 对比包（选股/做T/持仓/回测/AI精选）上传 PC
            //    ② PC 自动量化持仓拉回「账户管理」
            //    参数/候选/复盘/统计/股息等下载统一收口到「远程 → 📥 同步」页，工作台不再各自弹云同步。
            val cloudPart = try {
                val mgr = com.chin.stockanalysis.cloud.CloudSyncManager(ctx)
                val ccfg = mgr.loadConfig()
                val up = mgr.uploadData(ccfg, force = true) {}
                val dq = mgr.downloadQuantHoldings(ccfg) {}
                "云同步 上传${if (up.isSuccess) "✓" else "✗"} · PC持仓${if (dq.isSuccess) "✓" else "✗"}"
            } catch (e: Exception) { "云同步失败: ${e.message?.take(24)}" }
            kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Main) {
                Toast.makeText(ctx,
                    "$apkMsg；$pcPart；$cloudPart；远程量化精选 ${if (ok) "已请求推送" else "发送失败"}",
                    Toast.LENGTH_LONG).show()
                // 2026-10-12：同步后通知持仓页刷新（pc精选/实仓），避免界面不更新
                com.chin.stockanalysis.ui.CrossTabBus.postHoldingsChanged()
            }
        }
    }

    /**
     * 刷新「沪深300 门控」独立行（2026-09-16：从建仓行右侧小字移出，单独成行、不再截断）。
     * line1 = 状态（沪深300 空头排列），line2 = 数值链（4554<MA20(4601)<MA60(4703)）。
     * 多头=绿（可低吸）/ 非多头=红（低吸暂停）；无数据时整块隐藏，不留空位。
     */
    private fun applyEtfGate(line1: String, line2: String, ok: Boolean) {
        val tv = etfGateTv ?: return
        if (line1.isBlank()) {
            tv.visibility = View.GONE
            return
        }
        tv.visibility = View.VISIBLE
        tv.text = if (line2.isBlank()) line1 else "$line1 $line2"
        tv.setTextColor(Color.parseColor(if (ok) "#2E7D32" else "#C62828"))
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density + 0.5f).toInt()

    /**
     * 2026-11-08：顶部功能条统一样式（参考「雷达」二级页签：无空隙、等宽分段）。
     * 选中 = 实心主题色 + 白字加粗；未选中 = 浅灰底 + 灰字。
     *
     * 之前是用 `setBackgroundColor(...)` 直接刷背景，会把创建时的 OVAL 圆角 Drawable
     * 整个替换成纯色矩形 —— 于是圆形没了、且「通知」那颗外面套了 FrameLayout 装角标，
     * 只有 32dp 的 TextView 上色、右侧留白，看起来「一半灰一半白」。现在统一走这里重建 Drawable。
     */
    private fun styleTopChip(tv: TextView?, activeHex: String, active: Boolean) {
        if (tv == null) return
        tv.background = android.graphics.drawable.GradientDrawable().apply {
            shape = android.graphics.drawable.GradientDrawable.RECTANGLE
            cornerRadius = dp(7).toFloat()
            setColor(Color.parseColor(if (active) activeHex else "#F1F3F5"))
        }
        tv.setTextColor(if (active) Color.WHITE else Color.parseColor("#607D8B"))
        tv.setTypeface(null, if (active) Typeface.BOLD else Typeface.NORMAL)
    }

    /**
     * 2026-10-11：后台运行做T信号计算，把信号数量更新到「做T」圆钮右上角角标。
     * 即使不在做T tab，onResume 时也后台计算，确保有信号时角标实时更新（沿用 renderTradeEvaluationInline 的同款统计口径）。
     */
    private fun refreshTTradeBadge() {
        lifecycleScope.launch(kotlinx.coroutines.Dispatchers.IO) {
            try {
                val tt = runUsecaseLines("signal_ttrade").count { !it.startsWith("❌") }
                val un = runUsecaseLines("signal_unwind").count { !it.startsWith("❌") }
                kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Main) {
                    // 2026-10-23：旧「做T」圆形按钮已删除，角标逻辑迁移到合并「持仓」页的做T信号/解套信号 Tab
                    setTTradeBadge(tt + un)
                    (childFragmentManager.findFragmentByTag("signal") as? com.chin.stockanalysis.strategy.trade.HoldingsMergedFragment)
                        ?.updateBadges(tt, un)
                }
            } catch (_: Exception) { /* 计算失败不打扰 UI */ }
        }
    }

    private suspend fun runUsecaseLines(usecaseId: String): List<String> = try {
        val res = com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.run(usecaseId, java.time.LocalDate.now().toString())
        (res.stageOutputs["signal_lines"] as? List<*>)?.filterIsInstance<String>() ?: emptyList()
    } catch (_: Exception) { emptyList() }

    /** 更新「做T」圆钮右上角角标（信号数；0 则隐藏） */
    private fun setTTradeBadge(count: Int) {
        val badge = tTradeBadgeTv ?: return
        if (count <= 0) {
            badge.visibility = View.GONE
            return
        }
        badge.text = if (count > 99) "99+" else count.toString()
        badge.visibility = View.VISIBLE
    }


    /**
     * 「做T 通知 & 自动执行」折叠卡片：把 通知中心 / 微信推送(ServerChan+PushPlus) / 自动执行
     * 收进同一个框，集中管理做T相关通知与自动化记账开关。
     */

    /** 根据当前 Tab 刷新公共「交易日」行提示 + 公共「周期」行选项/选中态（选项/选中态均来自共享状态） */
    private fun updateCommonRowsForTab(position: Int, frag: QuantFragmentBase?) {
        val options = frag?.getPeriodOptions().orEmpty()
        if (options.isEmpty()) {
            periodRow.visibility = View.GONE
            return
        }
        periodRow.visibility = View.VISIBLE
        periodLabelTv.text = frag?.getPeriodRowLabel() ?: "📊 周期:"
        // 重建周期选项，避免旧周期残留
        periodRadioGroup.removeAllViews()
        val selected = frag?.getSelectedPeriod() ?: -1
        for ((period, label) in options) {
            val rb = RadioButton(requireContext()).apply {
                text = label; textSize = 11f; id = period
                isChecked = period == selected
                setOnCheckedChangeListener { _, isChecked ->
                    if (isChecked) frag?.applySelectedPeriod(period)
                }
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT
                ).apply { marginEnd = -4; marginStart = -4 }
            }
            periodRadioGroup.addView(rb)
        }
    }

    // ═══════════════════════════════════════════════════
    // 公共操作（回溯 / 拟合 / 导入 / 参数 / AI 分析）已全部移到 量化→数据
    // ═══════════════════════════════════════════════════



    /** 🧠 AI 四周期选股：UnifiedStockClassifier 全量扫描（长线含 ml_prob KNN 加权），
     *  结果写入 ai_selected_stock → 股票 Tab → 🤖 AI 精选 查看 */
    private fun runAiSelection() {
        Toast.makeText(
            requireContext(),
            "🧠 AI 四周期选股中（长线含 ML 排序），完成后弹窗展示结果...",
            Toast.LENGTH_LONG
        ).show()
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val classifier = UnifiedStockClassifier(requireContext())
                // 选股前先刷新候选池今日实时行情（避免使用上次同步如 13:00 的旧价）
                val cands = classifier.collectCandidates()
                val refreshed = com.chin.stockanalysis.strategy.data.HistoricalDataFetcher(requireContext())
                    .refreshTodayRealtime(cands.map { it.code })
                Log.i(TAG, "AI 选股前刷新今日实时行情: $refreshed 只")
                val scan = classifier.classifyAll(cands)
                val saved = classifier.saveToAiSelection(scan)
                val sb = StringBuilder()
                sb.appendLine("扫描候选 ${scan.candidates.size} 只 | 命中 ${scan.classified.size} 条 | 写入 AI 精选 $saved 只")
                if (scan.dataDate != null) sb.appendLine("K线截止: ${scan.dataDate}")
                sb.appendLine("─".repeat(44))
                val titles = mapOf(
                    UnifiedStockClassifier.PERIOD_SHORT to "短线",
                    UnifiedStockClassifier.PERIOD_MID to "中线",
                    UnifiedStockClassifier.PERIOD_LONG to "长线"
                )
                for (p in UnifiedStockClassifier.ALL_PERIODS) {
                    val list = scan.byPeriod[p].orEmpty()
                    if (list.isEmpty()) {
                        sb.appendLine("【${titles[p]}】无命中")
                        continue
                    }
                    sb.appendLine("【${titles[p]}】${list.size} 只（Top ${minOf(5, list.size)}）:")
                    for (s in list.take(5)) {
                        if (p == UnifiedStockClassifier.PERIOD_LONG) {
                            val pv = MlKnnModel.probability(requireContext(), s.result)
                            sb.appendLine("  ${s.name}(${s.code.takeLast(6)}) ${"%.2f".format(s.price)}  ML=${if (pv == null) "无" else "%.1f%%".format(pv * 100)}")
                        } else {
                            sb.appendLine("  ${s.name}(${s.code.takeLast(6)}) ${"%.2f".format(s.price)}")
                        }
                    }
                }
                sb.appendLine("─".repeat(44))
                sb.appendLine("结果已写入 AI 精选 → 股票 Tab → 🤖 AI 精选 查看完整名单")
                withContext(Dispatchers.Main) {
                    showDialog("🧠 AI 四周期选股结果", sb.toString())
                }
            } catch (e: Exception) {
                Log.e(TAG, "AI 选股失败: ${e.message}", e)
                withContext(Dispatchers.Main) {
                    Toast.makeText(requireContext(), "AI 选股失败: ${e.message?.take(60)}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    /** 🚀 一键建仓（交易/非交易同走三周期 DAG pipeline，仅落库行为区分）：
     *  - 交易时间内：DAG 建仓 pipeline = 买入订单 + 持仓合并 + 腾笼换鸟，拟合参数自动生效
     *  - 非交易时间：同样走 DAG pipeline（saveAsAiOnly），跳过 买入订单/持仓合并/腾笼换鸟/拟合，
     *    仅将选股结果写入 股票Tab → 精选股票 → AI 精选，弹窗标题区分
     *  2026-09-05：并入短线（极速档引擎保留，不再独立建仓入口）
     */
    private fun runQuickBuild() {
        // 2026-09-06：一键建仓不再弹 Toast；各周期执行完成后统一弹「聚合结果窗」。
        if (QuantWorkbenchState.quickBuildActive) {
            Log.w(TAG, "一键建仓仍在执行中，忽略重复点击")
            return
        }
        // 2026-11-11 用户口径：选股模块不再自动调腾龙换鸟/进账户。一键建仓退化为「一键选股」
        // （始终 saveAsAiOnly：跳过下单/持仓合并/换仓/拟合，只跑 pipeline 出报告 + 写候选池）。
        val isTrading = false
        val selected = PERIODS
        // 批量会话：按实际档数（短线/中线/长线/基金）计数，不能写死 3，
        // 否则第 4 档完成后 quickBuildDone 超过 total，聚合窗口永不弹出。
        QuantWorkbenchState.startQuickBuild(selected.size)
        QuantWorkbenchState.quickBuildAllDone = { showQuickBuildAggregateWindow() }
        // 超时兜底：个别周期异常未上报时，8 分钟后按已完成周期提前汇总
        lifecycleScope.launch {
            kotlinx.coroutines.delay(8 * 60 * 1000L)
            if (QuantWorkbenchState.quickBuildActive) {
                Log.w(TAG, "一键建仓超时（${QuantWorkbenchState.quickBuildDone}/${QuantWorkbenchState.quickBuildTotal}），提前汇总")
                QuantWorkbenchState.finishQuickBuild()
                showQuickBuildAggregateWindow()
            }
        }
        // 立即给已创建的周期页反馈"指令已接收"（不等行情刷新，写日志不弹 Toast）：
        // ViewPager2 懒加载,远处页此刻可能尚未创建,创建后由 runDagPipeline 自带日志接力,衔接无缝。
        childFragmentManager.executePendingTransactions()
        childFragmentManager.fragments.filterIsInstance<QuantFragmentBase>().forEach { it.onQuickBuildReceived() }
        lifecycleScope.launch(Dispatchers.IO) {
            // 建仓前先刷新核心池今日实时行情（避免使用上次同步如 13:00 的旧价）
            try {
                val stocks = com.chin.stockanalysis.strategy.data.HistoricalDataFetcher.getTopStocks(requireContext())
                val refreshed = com.chin.stockanalysis.strategy.data.HistoricalDataFetcher(requireContext())
                    .refreshTodayRealtime(stocks)
                Log.i(TAG, "一键建仓前刷新今日实时行情: $refreshed 只")
            } catch (e: Exception) {
                Log.w(TAG, "一键建仓前刷新行情失败: ${e.message}")
            }

            // ① 市场公共研判只执行一次（市场研判 + 选股公共数据准备），结果播种给三周期并行 pipeline
            var commonOutputs: Map<String, Any?> = emptyMap()
            val commonLatch = java.util.concurrent.CountDownLatch(1)
            val firstFrag = childFragmentManager.findFragmentByTag("f0") as? QuantFragmentBase
            if (firstFrag != null) {
                firstFrag.runCommonPipeline { outputs ->
                    commonOutputs = outputs
                    commonLatch.countDown()
                }
                commonLatch.await(3, java.util.concurrent.TimeUnit.MINUTES)
            } else {
                Log.w(TAG, "一键建仓: 短线页未就绪，跳过公共研判，各周期回退完整流程")
            }
            val useCommon = commonOutputs.isNotEmpty()

            // ② 激活中间页（页1=中线），offscreenPageLimit=2 保证三页全部创建并存活
            withContext(Dispatchers.Main) {
                periodPager.setCurrentItem(1, false)
                childFragmentManager.executePendingTransactions()
            }

            // ③ 四档并行触发（短线/中线/长线/基金；与 runSelectionRefresh 的 jobs 同口径）。
            //    2026-11-11 修复：PERIODS 加了第 4 档 FundQuant 后，这里仍只有 3 个 usecase id，
            //    periodUseCaseIds[3] 会数组越界 → 「多运行几次就崩」。补齐并用 getOrNull 兜底。
            val periodUseCaseIds = arrayOf(
                "short_term_period", "mid_term_period", "long_term_period", "etf_five_condition"
            )
            withContext(Dispatchers.Main) {
                var triggered = 0
                selected.forEach { p ->
                    val periodIdx = PERIODS.indexOf(p)
                    if (periodIdx < 0) return@forEach
                    val uc = periodUseCaseIds.getOrNull(periodIdx)
                    if (useCommon && uc != null) {
                        runOnPeriodTab(
                            periodIdx, "build", saveAsAiOnly = !isTrading,
                            useCaseId = uc,
                            seedStageOutputs = commonOutputs
                        )
                    } else {
                        runOnPeriodTab(periodIdx, "build", saveAsAiOnly = !isTrading)
                    }
                    triggered++
                }
                Log.i(TAG, "一键选股已触发 $triggered 档（${if (useCommon) "公共研判已完成" else "公共研判失败已回退完整流程"}），等待全部完成...")
            }
        }
    }

    /**
     * 🚀 一键建仓（全量）= 三周期 + ETF低吸（runQuickBuild 已并行跑 short/mid/long + etf_dip）。
     * 2026-10-11：独立「埋伏」tab 已删除（其扫描并入 etf_dip pipeline 的
     * n_sector_ambush/n_etf_ambush/n_cyclical_ambush），故不再单独跑 etf_ambush/sector_ambush。
     */
    private fun runQuickBuildAll() {
        if (QuantWorkbenchState.quickBuildActive) {
            Log.w(TAG, "一键建仓仍在执行中，忽略重复点击")
            return
        }
        runQuickBuild()
    }

    /**
     * 📤 推送 APK 本地精选（2026-09-28 改）：
     * 点「推送」不再让 PC 发微信群（微信群当前不可用），而是把 **APK 自己选的** 结果
     * （ai_selected_stock，近 5 天 AI 精选）经系统通知 + ServerChan + PushPlus 双通道发给我本人。
     */
    private fun confirmPushRound() {
        AlertDialog.Builder(requireContext())
            .setTitle("推送 APK 本地精选")
            .setMessage(
                "把本机「AI 精选」（近 5 天）经 系统通知 + ServerChan + PushPlus 发给你本人" +
                    "（直接推到你自己的通道，不走微信群）。\n\n" +
                "· 推送内容 = 本机已选股票（代码/名称/周期/评分/建议价/原因）\n" +
                "· 接收端 = 你配置的 ServerChan / PushPlus 通道（需在「我的→设置」开启微信推送并填 Key/Token）"
            )
            .setPositiveButton("推送") { _, _ -> pushApkSelection() }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 读 APK 本地 AI 精选（近 5 天）→ 经 ServerChan + PushPlus + 系统通知发给我本人。 */
    private fun pushApkSelection() {
        viewLifecycleOwner.lifecycleScope.launch(kotlinx.coroutines.Dispatchers.IO) {
            val ctx = requireContext().applicationContext
            val list = try {
                com.chin.stockanalysis.stock.database.StockDatabase.getInstance(ctx)
                    .aiSelectedStockDao().getLatestBatch()
            } catch (e: Exception) { emptyList() }
            if (list.isEmpty()) {
                withContext(kotlinx.coroutines.Dispatchers.Main) {
                    Toast.makeText(ctx, "暂无本地精选，先点『选股』跑一轮", Toast.LENGTH_LONG).show()
                }
                return@launch
            }
            // 把最新 AI 精选写入「apk 精选」(main) 账户：每只 200 股，记录当时价
            val cands = list.map {
                SimulatedPickEngine.SimCandidate(code = it.stockCode, name = it.stockName, score = it.score, price = it.buyPrice)
            }
            SimulatedPickEngine.pushApkPicks(ctx, cands)

            val title = "📤 APK 本地精选（${list.size} 只）"
            val body = buildString {
                for (s in list) {
                    appendLine("${s.stockCode} ${s.stockName} | ${s.source} | 评分${s.score}" +
                        if (s.buyPrice > 0) " | 价${s.buyPrice}" else "")
                    if (s.reason.isNotBlank()) appendLine("   ↳ ${s.reason.take(60)}")
                }
                appendLine("\n（来源：APK 本地 ai_selected_stock，最新执行批次）")
            }
            TradeNotifier.send(ctx, title, body.toString(),
                "apk_pick_${System.currentTimeMillis()}", TradeNotifier.KIND_PC_PUSH)
            withContext(kotlinx.coroutines.Dispatchers.Main) {
                Toast.makeText(ctx, "已写入 apk 精选 ${list.size} 只（各200股）+ 已通知 ServerChan/PushPlus/系统", Toast.LENGTH_LONG).show()
            }
        }
    }


    /**
     * 供 StrategyFragment 转发跨 Tab 指令（周期操作已集成到工作台内部）：
     * - EXECUTE_SIMULATE_TRADE：切中线并执行买卖评估（T+1 卖出模拟）
     * - RUN_PIPELINE：切短线并执行 DAG 建仓管线
     * - SWITCH_PERIOD_TAB：切到指定周期页并触发 op（build / simulate / pipeline / refresh）
     *   index 语义（三档收敛后）：0=短线 1=中线 2=长线
     */
    fun handleExternalCommand(action: String, period: Int?, op: String?) {
        when (action) {
            "EXECUTE_SIMULATE_TRADE" -> {
                ensureSelectPager()                  // 2026-11-05：pager 惰性构建，指令进来先建
                periodPager.setCurrentItem(1, true)  // 中线
                runOnPeriodTab(1, "simulate")
            }
            "RUN_PIPELINE" -> {
                ensureSelectPager()
                periodPager.setCurrentItem(0, true)  // 短线
                runOnPeriodTab(0, "pipeline")
            }
            "SWITCH_PERIOD_TAB" -> {
                val p = period ?: 0
                // 2026-11-11：四档（短线/中线/长线/基金），不能再写死 0..2
                if (p !in PERIODS.indices) return
                ensureSelectPager()
                periodPager.setCurrentItem(p, true)
                runOnPeriodTab(p, op ?: "refresh")
            }
            // 2026-10-12：通知点击 → 切换顶部视图模式（0选股/1做T/2解套/3回测/4SSA/5统计）
            "SWITCH_TRADE_MODE" -> {
                // 2026-10-22：做T(1)/解套(2)/持仓(6) 已合并为「持仓」页；按 mode 定位默认子 Tab
                //   （1→做T信号 / 2→解套信号 / 6→账户概览），通知深链落到正确 Tab（角标才有意义）
                val m = period ?: 0
                // 2026-10-28 修：原判据是 0..7，把 8=抄底 / 10=股息 / 11=因子 全挡在门外，
                // 任何深链（通知点击/详情页跳转）都进不去这三页。setViewMode 已支持到 11。
                if (m in 0..12) {
                    pendingExecShowUsecase = null
                    setViewMode(m)  // 7=通知（内联）
                }
            }
            else -> { /* ignore */ }
        }
    }

    /** 刷新内嵌周期持仓：短/中/长 + 实仓 + ETF（供外层 Tab 切换 / onResume 时调用） */
    fun refreshAll() {
        // 门控小字随公共行一起刷新（ETF 页 render 是异步的，切回工作台时用其发布的最新值兜底）
        applyEtfGate(
            QuantWorkbenchState.etfGateLine1, QuantWorkbenchState.etfGateLine2,
            QuantWorkbenchState.etfGateOk
        )
        refreshTurnover()
        childFragmentManager.executePendingTransactions()
        for (i in 0 until 5) {
            when (val f = childFragmentManager.findFragmentByTag("f$i")) {
                is QuantFragmentBase -> f.refreshPositions()
                is TechIndicatorQuantFragment -> f.refresh()
                else -> Unit
            }
        }
    }

    /**
     * 2026-11-08：刷新「沪深成交额」读数。
     * 口径统一走 [com.chin.stockanalysis.common.MarketTurnover]（沪指+深成指，且只认覆盖度足够的交易日）。
     */
    private fun refreshTurnover() {
        if (turnoverTv == null) return
        val ctx = context ?: return
        lifecycleScope.launch {
            val snap = com.chin.stockanalysis.common.MarketTurnover.latest(ctx) ?: return@launch
            val t = turnoverTv ?: return@launch
            t.text = com.chin.stockanalysis.common.MarketTurnover.label(snap.amountYuan)
        }
    }

    /**
     * 切换内嵌周期页并等待目标周期 fragment 就绪后执行操作。
     * ViewPager2 的 setCurrentItem(smoothScroll=true) 是异步的，目标 fragment 在滚动过程中才创建，
     * 因此用延迟重试（每 150ms，最长约 1.8s）确保周期模块就绪后再触发建仓/选股/回溯。
     */
    private fun runOnPeriodTab(
        period: Int,
        op: String,
        attempt: Int = 0,
        saveAsAiOnly: Boolean = false,
        useCaseId: String? = null,
        seedStageOutputs: Map<String, Any?> = emptyMap()
    ) {
        childFragmentManager.executePendingTransactions()
        val frag = childFragmentManager.findFragmentByTag("f$period") as? QuantFragmentBase
        if (frag != null) {
            when (op) {
                "simulate" -> (frag as? MidTermQuantFragment)?.autoExecuteTrade()
                "pipeline" -> (frag as? ShortTermQuantFragment)?.autoRunPipeline()
                "build" -> {
                    if (useCaseId != null) {
                        // 一键建仓并行：公共研判已统一执行，周期专属 pipeline 直接播种执行
                        frag.runParallelBuild(useCaseId, saveAsAiOnly, seedStageOutputs)
                    } else {
                        frag.autoRunPipeline(saveAsAiOnly)
                    }
                }
                else -> frag.refreshPositions()
            }
            return
        }
        if (attempt >= 12) {
            Log.w(TAG, "周期 $period 模块未就绪(op=$op)")
            Toast.makeText(requireContext(), "周期模块未就绪，请稍后重试", Toast.LENGTH_SHORT).show()
            return
        }
        periodPager.postDelayed(
            { runOnPeriodTab(period, op, attempt + 1, saveAsAiOnly, useCaseId, seedStageOutputs) },
            150L
        )
    }

    private fun showDialog(title: String, content: String) {
        val sv = ScrollView(requireContext())
        sv.addView(TextView(requireContext()).apply {
            text = content
            textSize = 11f
            setTextColor(Color.parseColor("#333333"))
            setPadding(16, 12, 16, 12)
            setLineSpacing(2f, 1.1f)
            setTypeface(Typeface.MONOSPACE)
        })
        AlertDialog.Builder(requireContext())
            .setTitle(title)
            .setView(sv)
            .setPositiveButton("确定", null)
            .show()
    }

    // ═══════════════════════════════════════════════════
    // 🚀 一键建仓 · 三周期聚合结果窗（2026-09-06）
    // ═══════════════════════════════════════════════════

    private data class QuickBuildRow(
        val code: String,        // 6 位数字代码
        val name: String,
        val score: Int,          // 综合评分（买入订单 scoreAtBuy）
        val price: Double,
        val changePct: Double,
        val detail: String       // MACD/RSI/KDJ/MA/量比 摘要
    )

    /** 三周期全部执行完后聚合并展示可关闭结果窗 */
    private fun showQuickBuildAggregateWindow() {
        if (!isAdded) return
        val ctx = requireContext()
        val snapshot = LinkedHashMap<String, List<Triple<String, String, Int>>>()
        QuantWorkbenchState.quickBuildPicks.forEach { (k, v) -> snapshot[k] = v }
        lifecycleScope.launch(Dispatchers.IO) {
            val sections = buildQuickBuildSections(ctx, snapshot)
            withContext(Dispatchers.Main) {
                if (!isAdded) return@withContext
                showQuickBuildResultDialog(sections)
            }
        }
    }

    /** IO 线程计算各周期股票的指标摘要 */
    private suspend fun buildQuickBuildSections(
        ctx: android.content.Context,
        picks: Map<String, List<Triple<String, String, Int>>>
    ): List<Pair<String, List<QuickBuildRow>>> {
        val order = listOf("短线", "中线", "长线")
        val db = try { com.chin.stockanalysis.stock.database.StockDatabase.getInstance(ctx) } catch (_: Exception) { null }
        val dao = db?.dailySnapshotDao()
        val base = order.mapNotNull { label ->
            val list = picks[label].orEmpty()
            val rows = mutableListOf<QuickBuildRow>()
            for ((rawCode, name, score) in list) {
                val secid = if (rawCode.length == 6) {
                    when (rawCode.first()) {
                        '6', '9' -> "sh$rawCode"
                        '8', '4' -> "bj$rawCode"
                        else -> "sz$rawCode"
                    }
                } else rawCode
                val code6 = if (secid.length > 6) secid.takeLast(6) else secid
                val snaps = try { dao?.getByCode(secid).orEmpty().sortedBy { it.date } } catch (_: Exception) { emptyList() }
                if (snaps.size < 5) {
                    rows.add(QuickBuildRow(code6, name, score, 0.0, 0.0, "暂无K线数据"))
                } else {
                    val closes = snaps.map { it.close }
                    val highs = snaps.map { it.high }
                    val lows = snaps.map { it.low }
                    val vols = snaps.map { it.volume }
                    val last = snaps.last()
                    val prev = snaps.getOrNull(snaps.size - 2)
                    val chg = if (last.changePct != 0.0) last.changePct
                    else if (prev != null && prev.close > 0) (last.close - prev.close) / prev.close * 100
                    else 0.0
                    val (dif, dea, bar) = com.chin.stockanalysis.strategy.backtest.MathIndicators.macd(closes)
                    val rsi = com.chin.stockanalysis.strategy.backtest.MathIndicators.rsi(closes)
                    val (k, d, j) = com.chin.stockanalysis.strategy.backtest.MathIndicators.kdj(highs, lows, closes)
                    val trend = com.chin.stockanalysis.strategy.backtest.MathIndicators.maTrend(closes).trend
                    val vr = com.chin.stockanalysis.strategy.backtest.MathIndicators.volumeRatio(vols)
                    // 2026-09-16：量化工作台 cell 摘要补 BOLL(20,2)位置 + 当日成交额(VOL)
                    val (upper, mid, lower) = com.chin.stockanalysis.strategy.backtest.MathIndicators.bollinger(closes)
                    val bollPos = when {
                        mid == 0.0 -> "—"
                        last.close > upper -> "↑破上轨"
                        last.close < lower -> "↓破下轨"
                        last.close > mid -> "中上"
                        else -> "中下"
                    }
                    val volStr = when {
                        last.volume >= 1e8 -> "%.1f亿".format(last.volume / 1e8)
                        last.volume >= 1e4 -> "%.0f万".format(last.volume / 1e4)
                        last.volume > 0 -> "%d".format(last.volume.toInt())
                        else -> "—"
                    }
                    val barSign = if (bar > 0) "+" else ""
                    val detail = "MACD ${"%.2f".format(dif)}/${"%.2f".format(dea)}/${barSign}${"%.2f".format(bar)}  " +
                        "RSI ${"%.1f".format(rsi)}  KDJ ${"%.0f".format(k)}/${"%.0f".format(d)}/${"%.0f".format(j)}  " +
                        trend + "  量比 ${"%.1f".format(vr)}  BOLL $bollPos  VOL $volStr"
                    rows.add(QuickBuildRow(code6, name, score, last.close, chg, detail))
                }
            }
            label to rows
        }
        // 2026-09-11 新增：把 ETF 低吸最近一次选股结果并入同窗展示。
        // 用户反馈「点击建仓之后，结果页没有 ETF 信息」——此前结果窗只覆盖短/中/长三周期。
        val etf = buildEtfQuickBuildSection(ctx)
        return if (etf != null) base + etf else base
    }

    /**
     * 读取 ETF 低吸最近一次选股结果（EtfDipFragment 落盘在 etf_live/last_json），
     * 转成聚合结果窗的一行。无缓存/无信号时返回 null（结果窗会提示该节未运行）。
     */
    private fun buildEtfQuickBuildSection(ctx: android.content.Context): Pair<String, List<QuickBuildRow>>? {
        val prefs = ctx.getSharedPreferences("etf_live", android.content.Context.MODE_PRIVATE)
        val json = prefs.getString("last_json", null) ?: return null
        return try {
            val root = org.json.JSONObject(json)
            val arr = root.optJSONArray("signal_today")
                ?.takeIf { it.length() > 0 }
                ?: root.optJSONArray("approach")?.takeIf { it.length() > 0 }
                ?: return null
            val rows = mutableListOf<QuickBuildRow>()
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val code = o.optString("code", "").replace(Regex("^(sh|sz|bj)"), "")
                if (code.length != 6) continue
                val name = o.optString("name", code).ifBlank { code }
                val close = o.optDouble("close", 0.0)
                val detail = "回撤${"%.1f".format(o.optDouble("dd60", 0.0))}%  " +
                    "RSI ${"%.0f".format(o.optDouble("rsi6", 0.0))}  " +
                    "SAR ${o.optString("sar", "-")}  MACD ${o.optString("macd", "-")}  " +
                    "OBV ${o.optString("obv", "-")}  ${o.optString("trend", "—")}"
                rows.add(QuickBuildRow(code, name, 0, close, 0.0, detail))
            }
            if (rows.isEmpty()) null else "ETF低吸" to rows
        } catch (e: Exception) {
            Log.w(TAG, "ETF 结果解析失败: ${e.message}")
            null
        }
    }

    /** 弹出可关闭的三周期聚合结果窗（全屏可滚动） */
    private fun showQuickBuildResultDialog(sections: List<Pair<String, List<QuickBuildRow>>>) {
        val ctx = requireContext()
        val density = resources.displayMetrics.density
        val total = sections.sumOf { it.second.size }
        val isTrading = com.chin.stockanalysis.stock.database.ChinaMarketTradingHours.a股是否交易中()
        val content = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding((12 * density).toInt(), (8 * density).toInt(), (12 * density).toInt(), (8 * density).toInt())
        }
        content.addView(TextView(ctx).apply {
            text = "已完成 短/中/长 三周期" + (if (sections.any { it.first == "ETF低吸" }) " + ETF低吸" else "") +
                " 一键建仓，共选中 $total 只" +
                (if (isTrading) "（已生成订单并入账）" else "（已保存 AI 精选）")
            textSize = 14f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#E65100"))
            setPadding(0, 0, 0, (8 * density).toInt())
        })
        sections.forEach { (label, rows) ->
            content.addView(TextView(ctx).apply {
                text = "【$label】${rows.size} 只"
                textSize = 13f
                setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#1A237E"))
                setPadding(0, (10 * density).toInt(), 0, (4 * density).toInt())
            })
            if (rows.isEmpty()) {
                content.addView(TextView(ctx).apply {
                    text = "   本轮未选中"
                    textSize = 12f
                    setTextColor(Color.parseColor("#999999"))
                })
                return@forEach
            }
            rows.forEachIndexed { i, r ->
                val priceColor = when {
                    r.changePct > 0 -> "#E53935"
                    r.changePct < 0 -> "#43A047"
                    else -> "#666666"
                }
                content.addView(TextView(ctx).apply {
                    text = "  ${i + 1}. ${r.name}(${r.code})  评分 ${r.score}"
                    textSize = 13f
                    setTypeface(null, Typeface.BOLD)
                    setTextColor(Color.parseColor("#333333"))
                    setPadding(0, (3 * density).toInt(), 0, 0)
                })
                val priceText = if (r.price > 0) {
                    "  现价 ${"%.2f".format(r.price)}  " +
                        "${if (r.changePct > 0) "+" else ""}${"%.2f".format(r.changePct)}%"
                } else ""
                content.addView(TextView(ctx).apply {
                    text = (priceText + "  ${r.detail}").trim()
                    textSize = 11f
                    setTextColor(Color.parseColor(priceColor))
                    setPadding((14 * density).toInt(), 0, 0, (2 * density).toInt())
                    setLineSpacing(2f, 1.1f)
                })
            }
        }
        val sv = ScrollView(ctx).apply {
            isFillViewport = true
            addView(content)
        }
        AlertDialog.Builder(ctx)
            .setTitle("🚀 一键建仓 · 三周期 + ETF 选股结果")
            .setView(sv)
            .setPositiveButton("关闭", null)
            .create()
            .apply {
                show()
                window?.setLayout(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.MATCH_PARENT)
            }
    }

    /** 内嵌周期页适配器：短线 / 中线 / 长线 / 基金（etf_five_condition 五条件选股）+ 技术指标。
     * 2026-10-24：原第 4 个「ETF」标签（EtfDipFragment）已删除，基金页改为与三周期统一的 FundQuantFragment
     * （etf_five_condition usecase）；旧 EtfFundLabFragment / EtfStrategyLabPanel / EtfStrategyLab 已下线与删除。
     * 2026-12-21 合并 maosheng 线：末尾保留「技术指标」多信号选股页（dev 侧无等价页面）。 */
    private class PeriodTabAdapter(fragment: Fragment) : FragmentStateAdapter(fragment) {
        override fun getItemCount() = 5

        override fun createFragment(position: Int): Fragment {
            return when (position) {
                0 -> ShortTermQuantFragment()
                1 -> MidTermQuantFragment()
                2 -> LongTermQuantFragment()
                3 -> FundQuantFragment()
                4 -> TechIndicatorQuantFragment()
                else -> throw IllegalStateException("Unknown position: $position")
            }
        }
    }
}
