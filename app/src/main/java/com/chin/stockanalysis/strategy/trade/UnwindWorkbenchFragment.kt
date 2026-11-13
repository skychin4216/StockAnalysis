package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Button
import android.widget.FrameLayout
import androidx.appcompat.app.AlertDialog
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import java.time.LocalDate

/**
 * 账户工作台（2026-10-12 重组，原「信号」；2026-10-31 按用户设计改账户页 UI）。
 *
 * 「持仓 → 账户」tab 结构：
 * - 工具条：+账户 / -账户 / 报告 / 清空；
 * - 表头 9 列：账户 | 操作 | 持仓 | 成本 | 盈亏 | 振幅 | 适宜度 | 参数 | 备注；
 * - **账户行 = 账户级汇总**（持仓N只、加权成本、账户盈亏%、振幅均值、可T只数、
 *   总资金/仓位、满仓状态+成功率）；
 * - 点「账户名」→ 进入该账户编辑页（内联 RealHoldingQuantFragment）；
 * - 点账户行中间（账户名以外的列）→ 折叠/展开下面的股票行（不加三角，默认展开）；
 * - 股票行口径与原解套表一致：操作(低吸/加仓摊低/减仓+做T区间) | 持仓 | 成本(现价/主力/套牢)
 *   | 盈亏 | 振幅 | 适宜度 | 参数(选/做T/套牢数值，点击复制) | 备注(白话)。
 * 「报告」按钮直接弹**按账户分类**的汇总报告，不需要先选账户。
 */
class UnwindWorkbenchFragment : Fragment(), WorkbenchRefreshable {
    override fun refreshWorkbench() = refresh()

    // 固定列宽(dp)，总和 > 屏宽 → 横向滚动
    // 列：账户 | 操作 | 持仓 | 成本 | 盈亏 | 振幅 | 适宜度 | 参数 | 备注
    // 2026-10-31 用户口径：账户行自带 9 列「账户级汇总」，点账户名进该账户编辑页，
    // 点账户行中间（除账户名外）折叠/展开下面的股票行（不加三角，符合 apk-ui-style §2）。
    // 列宽保持与原解套表一致（成本/参数/备注是多行文本，收窄会把股票行挤成多行高块）
    private val W_DP = intArrayOf(76, 108, 34, 96, 40, 38, 72, 380, 340)
    private val HEAD_COLS = listOf("账户", "操作", "持仓", "成本", "盈亏", "振幅", "适宜度", "参数", "备注")

    private lateinit var overviewTable: LinearLayout
    private lateinit var tableHost: FrameLayout
    private lateinit var signalHost: FrameLayout
    /** 账户详情（点账户名进入，内联 RealHoldingQuantFragment） */
    private lateinit var detailWrap: LinearLayout
    private lateinit var detailHost: FrameLayout
    private lateinit var detailTitle: TextView
    /** 2026-11-04：全部账户买卖评估面板（内联展示，不弹窗、不要求先点账户名） */
    private lateinit var evalWrap: LinearLayout
    private lateinit var evalScroll: ScrollView
    /** 折叠状态（账户 id 集合，刷新后保持；默认展开） */
    private val collapsedAccounts = mutableSetOf<String>()
    /** 最近一次渲染出的分账户报告正文（「报告」按钮直接展示，无需再选账户） */
    private var lastReport: String = ""

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val ctx = requireContext()
        // 2026-10-22：合并「持仓」页的「账户概览」Tab 复用本 Fragment 的解套操作表，
        // 通过 hide_toggle 隐藏内部 [解套操作|信号] 切换条（只保留操作表，避免与合并页 Tab 重复）。
        val hideToggle = arguments?.getBoolean("hide_toggle", false) ?: false
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(8, 8, 8, 8)
        }
        // 顶部 in-page 切换：解套操作 | 信号（2026-10-21 用户需求：信号移入做T/解套 tab 内联切换）
        val toggle = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        val opBtn = TextView(ctx).apply { text = "解套操作"; textSize = 13f; setTypeface(null, Typeface.BOLD); setPadding(px(10), px(4), px(10), px(4)) }
        val sigBtn = TextView(ctx).apply { text = "信号"; textSize = 13f; setTypeface(null, Typeface.BOLD); setPadding(px(10), px(4), px(10), px(4)) }
        toggle.addView(opBtn); toggle.addView(sigBtn)
        root.addView(toggle)
        // 2026-10-31：账户页工具条（+账户 / -账户 / 报告 / 清空），仅「账户」tab 显示
        val accToolbar = buildAccountToolbar()
        root.addView(accToolbar)
        // 2026-11-04 用户口径：买卖评估 = 一次评估全部账户（内联面板，不弹窗）
        evalWrap = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL; setPadding(px(4), px(4), px(4), px(4)) }
        evalScroll = ScrollView(ctx).apply { addView(evalWrap); visibility = View.GONE }
        root.addView(evalScroll, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        accToolbar.visibility = if (hideToggle) View.VISIBLE else View.GONE
        // 操作表宿主
        tableHost = FrameLayout(ctx)
        overviewTable = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        val hscroll = HorizontalScrollView(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f)
        }
        hscroll.addView(overviewTable)
        val vscroll = ScrollView(ctx).apply { addView(hscroll) }
        tableHost.addView(vscroll, FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        root.addView(tableHost, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        // 信号宿主（默认隐藏）
        signalHost = FrameLayout(ctx); signalHost.id = View.generateViewId()
        root.addView(signalHost, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        signalHost.visibility = View.GONE
        // 2026-10-31：账户详情宿主（点账户名进入该账户编辑页，内联 RealHoldingQuantFragment）
        detailWrap = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL; visibility = View.GONE }
        val backBar = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, px(6))
        }
        val backBtn = TextView(ctx).apply {
            text = "← 返回"; textSize = 12f; setTextColor(Color.parseColor("#1565C0"))
            setPadding(px(8), px(4), px(8), px(4)); isClickable = true
            setOnClickListener { closeAccountDetail() }
        }
        detailTitle = TextView(ctx).apply {
            text = ""; textSize = 12.5f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#E65100")); setPadding(px(8), 0, 0, 0)
        }
        backBar.addView(backBtn); backBar.addView(detailTitle)
        detailWrap.addView(backBar)
        detailHost = FrameLayout(ctx).apply { id = View.generateViewId() }
        detailWrap.addView(detailHost, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        root.addView(detailWrap, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        if (hideToggle) {
            toggle.visibility = View.GONE
            tableHost.visibility = View.VISIBLE
            signalHost.visibility = View.GONE
        }
        fun upd(showOp: Boolean) {
            opBtn.setTextColor(Color.parseColor(if (showOp) "#E65100" else "#9E9E9E"))
            sigBtn.setTextColor(Color.parseColor(if (showOp) "#9E9E9E" else "#E65100"))
        }
        upd(true)
        opBtn.setOnClickListener { tableHost.visibility = View.VISIBLE; signalHost.visibility = View.GONE; removeSignalFrag(); upd(true) }
        sigBtn.setOnClickListener { tableHost.visibility = View.GONE; signalHost.visibility = View.VISIBLE; showSignalFrag(); upd(false) }
        return root
    }

    /** 内联宿主「信号」页（signalOnly 模式，仅展示信号聚合）。 */
    private fun showSignalFrag() {
        if (childFragmentManager.findFragmentByTag("un_signal") != null) return
        val f = SignalWorkbenchFragment().apply { arguments = Bundle().apply { putBoolean("signal_only", true); putString("signal_filter", "un") } }
        childFragmentManager.beginTransaction().add(signalHost.id, f, "un_signal").commit()
    }

    private fun removeSignalFrag() {
        val f = childFragmentManager.findFragmentByTag("un_signal") ?: return
        childFragmentManager.beginTransaction().remove(f).commit()
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        refresh()
    }

    fun refresh() {
        lifecycleScope.launch(Dispatchers.IO) {
            val sel = runOne("signal_selection")
            val tt = runOne("signal_ttrade")
            val un = runOne("signal_unwind")
            val byAccount = loadHoldingsByAccount()
            TPlanCache.load(requireContext())   // 解套 低吸/高抛 区间（PC 推送）
            // 低吸/高抛/振幅：优先 PC 推送区间；无推送时用本地 K 线推算（口径同 _t_range.py）
            val rangeMap = HashMap<String, TRange>()
            for (b in byAccount) {
                for (p in b.positions) {
                    val cached = TPlanCache.pairFor(p.stockCode)
                    if (cached != null) {
                        val cur0 = if (p.currentPrice > 0) p.currentPrice else cached.second
                        val amp = if (cur0 > 0) (cached.second - cached.first) / cur0 * 100 else 0.0
                        rangeMap[p.stockCode] = TRange.of(cached.first, cached.second, amp)
                    } else {
                        localTRange(p.stockCode)?.let { rangeMap[p.stockCode] = it }
                    }
                }
            }
            // 参数列补全：本地日K算文档要求的补充指标（MA20/60/周线MACD/筹码峰/换手/量比/成交额）+ 大盘支撑位
            val extraMap = HashMap<String, String>()
            val ms = MarketSupport.ofIndex(requireContext())
            val mktNote = ms.note()
            for (b in byAccount) {
                for (p in b.positions) {
                    val e = TradeTechExtras.compute(requireContext(), p.stockCode)
                    extraMap[p.stockCode] = TradeTechExtras.formatFor(false, e, p.turnoverRate) + "\n" + mktNote
                }
            }
            // 成本列（实时价/主力成本/套牢成本）：IO 段预读本地日线，避免主线程读 DB
            val dbC = StockDatabase.getInstance(requireContext())
            val costMap = HashMap<String, Pair<Double, Double?>>()
            val dateMap = HashMap<String, String>()
            val overlapMap = HashMap<String, OverlapMetrics.Info>()
            // 2026-10-23 修复：渲染前对解套持仓补拉过期日K，避免「主力成本」冻结在陈旧值(如179)
            val unwindCodes = mutableListOf<String>().apply {
                for (b in byAccount) for (p in b.positions) add(p.stockCode)
            }.distinct()
            com.chin.stockanalysis.strategy.trade.SnapshotRefresher.refresh(requireContext(), unwindCodes)
            // 账户级「成功率」预读（IO 段算好，渲染时直接填备注列，避免主线程查库）
            val rateMap = HashMap<String, Pair<Int, Int>>()
            for (b in byAccount) rateMap[b.id] = accountWinRate(b.positions.map { it.stockCode })
            for (b in byAccount) {
                for (p in b.positions) {
                    val cur0 = if (p.currentPrice > 0) p.currentPrice else (rangeMap[p.stockCode]?.sellHi ?: p.avgBuyPrice)
                    val snaps = try { dbC.dailySnapshotDao().getByCode(p.stockCode, 120).sortedBy { it.date } } catch (_: Exception) { emptyList() }
                    val mc = if (snaps.size >= 5) CostMetrics.dynamicMainCostForStock(dbC, p.stockCode, snaps) else 0.0
                    val tc = if (snaps.size >= 5) CostMetrics.trappedCost(snaps, cur0) else null
                    costMap[p.stockCode] = mc to tc
                    dateMap[p.stockCode] = CostMetrics.dataAsOfLabel(snaps)
                    if (snaps.size >= 6) overlapMap[p.stockCode] = OverlapMetrics.bandQuality(snaps)
                }
            }
            withContext(Dispatchers.Main) {
                buildOverview(overviewTable, byAccount, sel, tt, un, rangeMap, extraMap, costMap, dateMap, overlapMap, rateMap)
            }
        }
    }

    /**
     * 本地 K 线推算次日做T区间（TPlanCache 无 PC 推送时兜底）。
     *
     * 2026-10-29：**逐字对齐** PC `smalltools/_t_range.predict_range`
     * （低吸/高抛区间唯一事实源：PC 做T操作表 / 解套分析 / 抄底扫描同一口径）：
     *   base = 最新收盘；amp = 近20日振幅中位数（偶数取两中位均值）；
     *   up_share = mean((high-open)/(high-low))，clamp 0.15~0.85；
     *   pred_low = base*(1-amp*(1-up)/100)；pred_high = base*(1+amp*up/100)。
     * 不再用「典型价加权中枢(0.7/0.3)」和「20日高低点 ±5% 约束」——那会让解套页
     * 的区间与 PC 做T操作表分裂；大盘/情绪偏移由 PC 落盘计划（TPlanCache）承担。
     * @return (低吸, 高抛, 振幅%)
     */
    private suspend fun localTRange(code: String): TRange? {
        return try {
            val db = StockDatabase.getInstance(requireContext())
            // DAO 是 ORDER BY date DESC，必须按升序使用（同 PC predict_range 的 snaps 顺序）
            val snaps = db.dailySnapshotDao().getByCode(code, 22).sortedBy { it.date }
            if (snaps.size < 22) return null   // predict_range 需 lookback(20)+2 根
            val amps = ArrayList<Double>()
            var upSum = 0.0; var upN = 0
            for (i in snaps.size - 20 until snaps.size) {
                val prev = snaps[i - 1].close
                val h = snaps[i].high; val l = snaps[i].low; val o = snaps[i].open
                if (prev <= 0 || h <= 0 || l <= 0 || h <= l) continue
                amps.add((h - l) / prev * 100)
                upSum += (h - o) / (h - l); upN++
            }
            if (amps.isEmpty()) return null
            amps.sort()
            val amp = if (amps.size % 2 == 0) {
                (amps[amps.size / 2 - 1] + amps[amps.size / 2]) / 2.0
            } else {
                amps[amps.size / 2]
            }
            val up = if (upN > 0) (upSum / upN).coerceIn(0.15, 0.85) else 0.5
            val base = snaps.last().close
            if (base <= 0) return null
            val pLow = base * (1 - amp * (1 - up) / 100)
            val pHigh = base * (1 + amp * up / 100)
            TRange.of(pLow, pHigh, amp)
        } catch (_: Exception) { null }
    }

    /** 做T区间：低吸档/高抛档各是一段范围（非单点），中点分界、互不重叠。 */
    private data class TRange(
        val buyLo: Double, val buyHi: Double,     // 低吸区间（下半部）
        val sellLo: Double, val sellHi: Double,   // 高抛区间（上半部）
        val amp: Double                            // 预期振幅%
    ) {
        companion object {
            fun of(pLow: Double, pHigh: Double, amp: Double): TRange {
                val mid = (pLow + pHigh) / 2
                return TRange(pLow, mid, mid, pHigh, amp)
            }
        }
    }

    /** 解套信号历史已迁移至「持仓/信号」页（mode 6）的「信号」标签页聚合展示。 */

    private fun accountList(): List<Pair<String, String>> {
        // 2026-10-31 用户口径修正：持仓页账户列表必须**始终**同时有「apk 精选」和「pc 精选」，
        // 即使 PC 当天没选出票（账户行会显示「（无持仓）」）。
        // 之前这里手写解析 SharedPreferences 且显式跳过 quant_auto → 用户只看到 apk 精选，
        // 而「账户管理」页走 HoldingsAccountStore.load() 又能看到 pc 精选（两处口径不一致）。
        // 现在统一以 HoldingsAccountStore 为唯一事实源（内建 main + quant_auto + 用户自建账户）。
        return HoldingsAccountStore.load(requireContext()).map { it.id to it.label }
    }

    /** 账户块：账户 id（编辑/清空/报告都要用）+ 显示名 + 该账户持仓。 */
    private data class AccBlock(
        val id: String,
        val label: String,
        val positions: List<RealPositionEntity>
    )

    private suspend fun loadHoldingsByAccount(): List<AccBlock> {
        val db = StockDatabase.getInstance(requireContext())
        return accountList().map { (id, label) ->
            AccBlock(id, label, db.realPositionDao().getAllActiveByAccount(id))
        }
    }

    /** 解析信号行 → (名称, 参数文本(管道前), 结论文本(管道后)) */
    private fun parseSignals(lines: List<String>): LinkedHashMap<String, Triple<String, String, String>> {
        val map = LinkedHashMap<String, Triple<String, String, String>>()
        for (raw in lines) {
            val line = raw.trim()
            if (line.isEmpty() || line.startsWith("（") || line.startsWith("⚠️")) continue
            val cm = Regex("""\(([a-z]{2}\d{6})\)""").find(line) ?: continue
            val code = cm.groupValues[1]
            val bare = code.replace(Regex("^[a-z]{2}"), "")
            val nm = Regex("""^(.+?)\(""").find(line)?.groupValues?.get(1)?.trim() ?: code
            val metrics = line.substringAfter(")").substringBeforeLast("|").trim()
            val verdict = line.substringAfterLast("|").trim()
            map[bare] = Triple(nm, metrics, verdict)
        }
        return map
    }

    private fun r(s: String, pat: String): String? = Regex(pat).find(s)?.groupValues?.getOrNull(1)

    // ── 操作(选股) ──
    private fun opLabel(verdict: String): String = if (verdict.contains("低吸")) "低吸" else ""

    // ── 做T：标签 + 买/卖区间 ──
    private fun ttTag(verdict: String): String = when {
        verdict.contains("正T") -> "正T"
        verdict.contains("反T") -> "反T"
        else -> ""
    }

    private fun ttBuySell(metrics: String): String {
        val price = r(metrics, "现([\\d.]+)")?.toDoubleOrNull()
        val vwap = r(metrics, "VWAP≈([\\d.]+)")?.toDoubleOrNull() ?: return ""
        val bollUp = Regex("""BOLL中[\d.]+/上([\d.]+)""").find(metrics)?.groupValues?.getOrNull(1)?.toDoubleOrNull() ?: return ""
        val atrPct = r(metrics, "ATR([\\d.]+)%")?.toDoubleOrNull() ?: 0.0
        val atr = (price ?: vwap) * atrPct / 100.0
        val buyLo = vwap - 0.5 * atr; val buyHi = vwap + 0.5 * atr
        val sellLo = bollUp - 0.5 * atr; val sellHi = bollUp + 0.5 * atr
        return "买 %.2f~%.2f\n卖 %.2f~%.2f".format(buyLo, buyHi, sellLo, sellHi)
    }

    // ── 解套：标签 ──
    private fun unLabel(verdict: String): String = when {
        verdict.contains("做T降成本") || verdict.contains("网格做T") || verdict.contains("未套牢") -> "做T"
        verdict.contains("反弹减仓") -> "反弹减仓"
        else -> ""
    }

    /**
     * 「操作」列（解套）：低吸/高抛 合并进「操作」。
     * 解套与做T不同——被套时优先「加仓摊低 + 反弹减仓」（双向），未套牢才用「做T降成本」。
     */
    private fun buildUnwindOpCell(label: String, pnlPct: Double, rg: TRange?): String {
        val range = rg?.let {
            "低吸 %.2f~%.2f｜高抛 %.2f~%.2f".format(it.buyLo, it.buyHi, it.sellLo, it.sellHi)
        } ?: "—"
        val prefix = if (pnlPct < 0) "加仓摊低+反弹减仓" else (if (label.isNotEmpty()) label else "做T降成本")
        return "$prefix\n$range"
    }

    // ── 参数列：选股 / 做T / 解套 数值 ──
    private fun selParams(m: String): String {
        val parts = listOfNotNull(
            r(m, "MA20=([\\d.]+)")?.let { "MA20=$it" },
            r(m, "MA60=([\\d.]+)")?.let { "MA60=$it" },
            r(m, "BIAS=([\\d.]+)")?.let { "BIAS=$it" },
            r(m, "量比([\\d.]+)")?.let { "量比$it" },
            r(m, "主力=(\\S+)")?.let { "主力$it" }
        )
        return parts.joinToString(" ")
    }

    private fun ttParams(m: String): String {
        val boll = Regex("""BOLL中([\d.]+)/上([\d.]+)""").find(m)
        val parts = listOfNotNull(
            r(m, "VWAP≈([\\d.]+)")?.let { "VWAP≈$it" },
            if (boll != null) "BOLL${boll.groupValues[1]}~${boll.groupValues[2]}" else null,
            r(m, "量比([\\d.]+)")?.let { "量比$it" },
            r(m, "ATR([\\d.]+)%")?.let { "ATR${it}%" },
            r(m, "KDJ_J=([\\d.]+)")?.let { "J=$it" }
        )
        return parts.joinToString(" ")
    }

    private fun unParams(m: String): String {
        val parts = listOfNotNull(
            r(m, "套([\\d.]+)%")?.let { "套${it}%" },
            r(m, "成本([\\d.]+)")?.let { "成本$it" },
            r(m, "现([\\d.]+)")?.let { "现$it" },
            r(m, "主力=(\\S+)")?.let { "主力$it" }
        )
        return parts.joinToString(" ")
    }

    /** 慢行渲染数据（账户汇总 / 股票行 / 报告正文三处共用同一份口径） */
    private data class StockRow(
        val name: String, val code: String,
        val op: String, val qtyText: String, val costText: String,
        val pnlPct: Double, val amp: Double, val band: String,
        val params: String, val note: String,
        val cur: Double, val cost: Double, val qty: Int,
        val selLow: Boolean, val ttTag: String, val unTag: String,
        /** 交易纪律标记（2026-11-01 A 表）：试仓D2 / 转亏离场 / 浮亏禁加 / MA60↑↓ */
        val disc: String = ""
    )

    private suspend fun buildOverview(
        container: LinearLayout,
        byAccount: List<AccBlock>,
        sel: List<String>, tt: List<String>, un: List<String>,
        rangeMap: Map<String, TRange>,
        extraMap: Map<String, String>,
        costMap: Map<String, Pair<Double, Double?>>,
        dateMap: Map<String, String>,
        overlapMap: Map<String, OverlapMetrics.Info>,
        rateMap: Map<String, Pair<Int, Int>>
    ) {
        container.removeAllViews()
        val selMap = parseSignals(sel)
        val ttMap = parseSignals(tt)
        val unMap = parseSignals(un)
        container.addView(overviewHeader())
        if (byAccount.isEmpty()) {
            container.addView(TextView(requireContext()).apply {
                text = "（无持仓账户）"; textSize = 12f
                setTextColor(Color.parseColor("#999999")); setPadding(0, px(8), 0, px(8))
            })
            lastReport = ""
            return
        }
        val report = StringBuilder("📊 持仓账户报告（按账户分类，${LocalDate.now()}）\n")
        var totMv = 0.0; var totCost = 0.0; var totCap = 0.0
        var canTTotal = 0; var rowTotal = 0
        for (b in byAccount) {
            // ①-0 交易纪律标记（2026-11-01，A 表前 4 条）：试仓D2 / 转亏离场 / 浮亏禁加 / MA60↑↓
            val dao = StockDatabase.getInstance(requireContext()).dailySnapshotDao()
            val discMap = HashMap<String, String>()
            for (p in b.positions) {
                val px = if (p.currentPrice > 0) p.currentPrice
                else (rangeMap[p.stockCode]?.sellHi ?: p.avgBuyPrice)
                val fl = runCatching {
                    com.chin.stockanalysis.strategy.trade.trading.HoldDiscipline.flags(
                        dao, p.stockCode, p.buyDate, p.avgBuyPrice, px
                    )
                }.getOrDefault(emptyList())
                if (fl.isNotEmpty()) discMap[p.stockCode] = fl.joinToString(" ")
            }
            // ① 逐票算好（口径与「解套」tab 完全一致：解套/做T/选股信号 + 本地补齐指标）
            val rows = b.positions.map { p ->
                val bare = p.stockCode.replace(Regex("^[a-z]{2}"), "")
                val name = if (p.stockName.isNotBlank()) p.stockName else p.stockCode
                val ttMetrics = ttMap[bare]?.second ?: ""
                val unTag = unLabel(unMap[bare]?.third ?: "")
                val params = listOfNotNull(
                    (selMap[bare]?.second?.takeIf { it.isNotBlank() })?.let { "选 ${selParams(it)}" },
                    ttMetrics.takeIf { it.isNotBlank() }?.let { "T ${ttParams(it)}" },
                    (unMap[bare]?.second?.takeIf { it.isNotBlank() })?.let { "套 ${unParams(it)}" }
                ).joinToString("\n")
                val rg = rangeMap[p.stockCode]
                val cur = if (p.currentPrice > 0) p.currentPrice else (rg?.sellHi ?: p.avgBuyPrice)
                val pnlPct = if (p.avgBuyPrice > 0) (cur - p.avgBuyPrice) / p.avgBuyPrice * 100 else 0.0
                val amp = rg?.amp ?: 0.0
                val full = fullParamsOf(params, extraMap[p.stockCode])
                val cc = costMap[p.stockCode]
                val mc = cc?.first ?: 0.0
                val tc = cc?.second
                StockRow(
                    name = name, code = p.stockCode,
                    op = buildUnwindOpCell(unTag, pnlPct, rg),
                    qtyText = "${p.quantity}",
                    costText = "现价 ${fmt2(cur)}\n主力 ${if (mc > 0) fmt2(mc) else "—"}\n套牢 ${if (tc != null) fmt2(tc) else "—"}\n${dateMap[p.stockCode] ?: ""}",
                    pnlPct = pnlPct, amp = amp,
                    band = overlapMap[p.stockCode]?.label ?: "—",
                    params = full,
                    note = (discMap[p.stockCode]?.let { "【$it】" } ?: "") + paramNote(full),
                    cur = cur, cost = p.avgBuyPrice, qty = p.quantity,
                    selLow = selMap[bare]?.third?.contains("低吸") == true,
                    ttTag = ttTag(ttMap[bare]?.third ?: ""),
                    unTag = unTag,
                    disc = discMap[p.stockCode] ?: ""
                )
            }
            // ② 账户级汇总（持仓/成本/盈亏/振幅/适宜度/参数/备注）
            val cap = runCatching {
                HoldingsAccountStore.getCapital(requireContext(), b.id)
            }.getOrDefault(0.0)
            val totQty = rows.sumOf { it.qty }
            val costVal = rows.sumOf { it.cost * it.qty }
            val mv = rows.sumOf { it.cur * it.qty }
            val wCost = if (totQty > 0) costVal / totQty else 0.0
            val pnl = if (costVal > 0) (mv - costVal) / costVal * 100 else 0.0
            val amps = rows.map { it.amp }.filter { it > 0 }
            val avgAmp = if (amps.isEmpty()) 0.0 else amps.average()
            val canT = rows.count { it.band.contains("可T") }
            val ops = listOfNotNull(
                rows.count { it.selLow }.takeIf { it > 0 }?.let { n -> "低吸$n" },
                rows.count { it.ttTag.isNotEmpty() }.takeIf { it > 0 }?.let { n -> "做T$n" },
                rows.count { it.unTag.contains("减仓") }.takeIf { it > 0 }?.let { n -> "减仓$n" }
            ).joinToString(" ").ifEmpty { "—" }
            val capHold = if (b.id == SimulatedPickEngine.FUND_ACCOUNT)
                SimulatedPickEngine.FUND_MAX_HOLD else SimulatedPickEngine.MAX_HOLD
            val stateText = when {
                rows.size >= capHold -> "满仓"
                rows.isEmpty() -> "空仓"
                else -> "持有"
            }
            val rate = rateMap[b.id]
            val rateText = if (rate != null && rate.second > 0)
                "成功率 %.0f%%".format(rate.first * 100.0 / rate.second) else "成功率 —"
            val cells = listOf(
                ops,
                "${rows.size}只",
                if (rows.isEmpty()) "—" else "%.2f".format(wCost),
                if (rows.isEmpty()) "—" else "%.2f".format(pnl),
                if (rows.isEmpty() || avgAmp <= 0) "—" else "%.1f".format(avgAmp),
                if (rows.isEmpty()) "—" else "可T$canT/${rows.size}",
                if (cap > 0) "${HoldingsAccountStore.formatCapital(cap)}\n仓位%.0f%%".format(mv / cap * 100) else "资金未设",
                "$stateText ${rows.size}/$capHold\n$rateText"
            )
            // ③ 账户行（2026-11-03 用户口径：**点账户名 = 折叠/展开**，不再跳「详情页 + ←返回」）
            val body = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
            val expanded = b.id !in collapsedAccounts
            val toggleAccount: () -> Unit = {
                val nowCollapsed = if (collapsedAccounts.contains(b.id)) {
                    collapsedAccounts.remove(b.id); false
                } else {
                    collapsedAccounts.add(b.id); true
                }
                body.visibility = if (nowCollapsed) View.GONE else View.VISIBLE
            }
            val pair = accountRow(
                b, cells,
                onEdit = toggleAccount,
                onSettings = { showAccountSettings(b) },
                onToggle = toggleAccount
            )
            // 备注列：单击仍归「折叠/展开」，长按才看成功率明细（避免抢占中间区域的折叠手势）
            pair.second.setOnLongClickListener {
                showAccountHistory(b.label, b.positions); true
            }
            container.addView(pair.first)
            if (rows.isEmpty()) {
                body.addView(TextView(requireContext()).apply {
                    text = "（无持仓）"; textSize = 11f
                    setTextColor(Color.parseColor("#999999")); setPadding(px(8), px(4), px(8), px(8))
                })
            } else {
                rows.forEach { r ->
                    body.addView(overviewRow(r.name, r.code, listOf(
                        r.op, r.qtyText, r.costText, "%.2f".format(r.pnlPct),
                        if (r.amp > 0) "%.1f".format(r.amp) else "—",
                        r.band, r.params, r.note
                    )))
                }
            }
            body.visibility = if (expanded) View.VISIBLE else View.GONE
            container.addView(body)
            // ④ 报告正文（「报告」按钮直接展示，按账户分类）
            report.append("\n【${b.label}】${rows.size}只 / 上限$capHold（$stateText）\n")
            report.append(
                if (cap > 0) "  总资金 %s｜仓位 %.0f%%｜可用 %s\n".format(
                    HoldingsAccountStore.formatCapital(cap), mv / cap * 100,
                    HoldingsAccountStore.formatCapital((cap - mv).coerceAtLeast(0.0))
                ) else "  总资金 未设置\n"
            )
            if (rows.isEmpty()) {
                report.append("  （无持仓）\n")
            } else {
                report.append("  加权成本 ${"%.2f".format(wCost)}｜市值 ${"%.0f".format(mv)}｜盈亏 ${"%+.2f".format(pnl)}%")
                report.append("｜可T$canT 只｜振幅均值 ")
                report.append(if (avgAmp > 0) "%.1f%%".format(avgAmp) else "—")
                report.append("｜$rateText\n")
                for (r in rows) {
                    report.append("  · ${r.name} ${bareCode(r.code)} 现价${"%.2f".format(r.cur)}")
                    report.append(" 成本${"%.2f".format(r.cost)} 盈亏${"%+.2f".format(r.pnlPct)}% ${r.band}")
                    if (r.disc.isNotBlank()) report.append(" ［${r.disc}］")
                    report.append("\n")
                }
                report.append("  操作：$ops\n")
            }
            totMv += mv; totCost += costVal; totCap += cap
            canTTotal += canT; rowTotal += rows.size
        }
        // ⑤ 全账户合计 + 持仓盈亏历史（2026-11-01 用户口径：原「📊 报告」里
        //    「💰 持有收益历史」是唯一与账户相关的条目，并入本报告后单票报告入口可删）
        val totPnl = if (totCost > 0) (totMv - totCost) / totCost * 100 else 0.0
        report.append("\n━━━━━━━━━━━━━━━━━━━━\n")
        report.append("【合计】总市值 %.0f｜持仓成本 %.0f｜盈亏 %+.2f%%\n".format(totMv, totCost, totPnl))
        if (totCap > 0) report.append(
            "  总资金 %s｜仓位 %.0f%%｜可用 %s\n".format(
                HoldingsAccountStore.formatCapital(totCap),
                totMv / totCap * 100,
                HoldingsAccountStore.formatCapital((totCap - totMv).coerceAtLeast(0.0))
            )
        ) else report.append("  总资金 未设置（长按账户名 → 账户设置）\n")
        report.append("  可T %d 只 / 共 %d 只\n".format(canTTotal, rowTotal))
        report.append(profitHistoryText(totMv, totPnl))
        lastReport = report.toString()
    }

    /**
     * 持仓盈亏历史（2026-11-01）：每次生成账户报告时落一条**按日**快照
     * （日期 / 总市值 / 盈亏%），报告里展示最近 10 日的走势与日变化（pp）。
     * 目的是替代已隐藏的「选股工作台 → 📊报告 → 💰持有收益历史」，所以只记本账户页口径。
     */
    private fun profitHistoryText(mv: Double, pnlPct: Double): String {
        val sp = requireContext().getSharedPreferences("acct_report_hist", Context.MODE_PRIVATE)
        val today = LocalDate.now().toString()
        val arr = runCatching { JSONArray(sp.getString("snaps", "[]") ?: "[]") }
            .getOrDefault(JSONArray())
        val list = ArrayList<Triple<String, Double, Double>>()
        for (i in 0 until arr.length()) {
            val o = arr.optJSONObject(i) ?: continue
            val d = o.optString("d")
            if (d.isNotBlank()) list.add(Triple(d, o.optDouble("mv", 0.0), o.optDouble("p", 0.0)))
        }
        list.removeAll { it.first == today }
        if (mv > 0) {
            list.add(Triple(today, mv, pnlPct))
            list.sortBy { it.first }
            while (list.size > 60) list.removeAt(0)
            runCatching {
                val out = JSONArray()
                for (t in list) out.put(org.json.JSONObject().apply {
                    put("d", t.first); put("mv", t.second); put("p", t.third)
                })
                sp.edit().putString("snaps", out.toString()).apply()
            }
        }
        val sb = StringBuilder("\n📈 持仓盈亏历史（近10日）\n")
        if (list.isEmpty()) {
            sb.append("  暂无快照（每日首次生成报告时记录）\n")
            return sb.toString()
        }
        val shown = list.takeLast(10)
        for ((idx, t) in shown.withIndex()) {
            val chg = if (idx > 0) {
                val d = t.third - shown[idx - 1].third
                "  %s%.2fpp".format(if (d >= 0) "↑" else "↓", kotlin.math.abs(d))
            } else ""
            sb.append("  %s  %+.2f%%  %s%s\n".format(
                t.first.takeLast(5), t.third, HoldingsAccountStore.formatCapital(t.second), chg))
        }
        return sb.toString()
    }

    private fun overviewHeader(): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.parseColor("#ECEFF1"))
            setPadding(dp(2), dp(6), dp(2), dp(6))
        }
        HEAD_COLS.forEachIndexed { i, t ->
            row.addView(TextView(requireContext()).apply {
                text = t; textSize = 10.5f; setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#333333"))
                layoutParams = LinearLayout.LayoutParams(px(W_DP[i]), LinearLayout.LayoutParams.WRAP_CONTENT)
            })
        }
        return row
    }

    /**
     * 账户行（2026-10-31 用户设计）：
     * - 左「账户」列 = 账户名（点击进入该账户编辑页），下方小字「编辑」提示；
     * - 右侧 8 列 = 账户级汇总，点这一行的中间（任意列）折叠/展开下面的股票行；
     * - 不加 ▸/▾ 三角（apk-ui-style §2 折叠区规范）。
     * @return 行视图 + 备注列 TextView（点它看该账户成功率明细）
     */
    private fun accountRow(
        b: AccBlock,
        cells: List<String>,
        onEdit: () -> Unit,
        onToggle: () -> Unit,
        onSettings: () -> Unit
    ): Pair<LinearLayout, TextView> {
        val ctx = requireContext()
        val row = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.parseColor("#FFF3E0"))
            setPadding(dp(2), dp(6), dp(2), dp(6))
        }
        // ① 账户列：点名字 → 进入该账户编辑页；长按 → 账户设置（改名 / 总资金）
        val c0 = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        c0.addView(TextView(ctx).apply {
            text = b.label; textSize = 12f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#E65100"))
            isClickable = true; setOnClickListener { onEdit() }
            setOnLongClickListener { onSettings(); true }
        })
        c0.addView(TextView(ctx).apply {
            text = "编辑"; textSize = 9f; setTextColor(Color.parseColor("#8D6E63"))
            setPadding(0, px(2), 0, 0)
            isClickable = true; setOnClickListener { onEdit() }
            setOnLongClickListener { onSettings(); true }
        })
        row.addView(c0, LinearLayout.LayoutParams(px(W_DP[0]), ViewGroup.LayoutParams.WRAP_CONTENT))
        // ② 其余 8 列：点中间任意列 → 折叠/展开
        val mid = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            isClickable = true
            setOnClickListener { onToggle() }
        }
        var noteTv: TextView? = null
        cells.forEachIndexed { i, t ->
            val tv = TextView(ctx).apply {
                text = t; textSize = 10f
                setTextColor(if (i == 3) pnlColorInt(t) else 0xFF37474F.toInt())
                layoutParams = LinearLayout.LayoutParams(px(W_DP[i + 1]), ViewGroup.LayoutParams.WRAP_CONTENT)
            }
            if (i == cells.size - 1) noteTv = tv
            mid.addView(tv)
        }
        row.addView(mid)
        return row to (noteTv ?: TextView(ctx))
    }

    /** 盈亏列上色：正红（A股习惯）/负绿/平灰。 */
    private fun pnlColorInt(text: String): Int {
        val v = text.replace("%", "").toDoubleOrNull() ?: return 0xFF37474F.toInt()
        return when {
            v > 0.01 -> 0xFFC62828.toInt()
            v < -0.01 -> 0xFF1B7A3D.toInt()
            else -> 0xFF37474F.toInt()
        }
    }

    private fun bareCode(code: String): String = code.replace(Regex("^[a-z]{2}"), "")

    /** 点「成功率」弹出：该账户各持仓的历史做T记录（已配对），并给出胜/总与成功率。 */
    private fun showAccountHistory(label: String, positions: List<RealPositionEntity>) {
        lifecycleScope.launch(Dispatchers.IO) {
            val db = StockDatabase.getInstance(requireContext())
            val lines = ArrayList<String>()
            var win = 0; var total = 0
            for (p in positions) {
                val recs = runCatching { db.tTradeRecordDao().getByCode(p.stockCode, 200) }.getOrDefault(emptyList())
                for (r in recs) {
                    if (r.status != "CLOSED") continue
                    total++; if (r.profit > 0) win++
                    val tt = when (r.tradeType) {
                        "T_BUY" -> "正T买"; "T_SELL" -> "正T卖"
                        "RT_SELL" -> "反T卖"; "RT_BUY" -> "反T买回"
                        else -> r.tradeType
                    }
                    lines.add("%s %s(%s) %s %d股@%.2f → 配对%.2f 盈亏%+.2f(%.2f%%)".format(
                        r.tradeDate, r.stockName, r.stockCode.takeLast(6), tt,
                        r.quantity, r.price, r.pairedPrice, r.profit, r.profitPct))
                }
            }
            val rate = if (total > 0) "%.0f%%".format(win * 100.0 / total) else "—"
            withContext(Dispatchers.Main) {
                val ctx = requireContext()
                val box = LinearLayout(ctx).apply {
                    orientation = LinearLayout.VERTICAL; setPadding(dp(12), dp(12), dp(12), dp(12))
                }
                box.addView(TextView(ctx).apply {
                    text = "$label：已配对 $total 笔，盈利 $win 笔，成功率 $rate"
                    textSize = 12.5f; setTypeface(null, Typeface.BOLD)
                    setTextColor(Color.parseColor("#212121")); setPadding(0, 0, 0, dp(8))
                })
                if (lines.isEmpty()) {
                    box.addView(TextView(ctx).apply {
                        text = "（暂无已配对记录）"; textSize = 11f; setTextColor(Color.parseColor("#999999"))
                    })
                } else {
                    lines.take(300).forEach { l ->
                        box.addView(TextView(ctx).apply {
                            text = l; textSize = 10.5f; setTextColor(Color.parseColor("#333333"))
                            setPadding(0, dp(3), 0, dp(3))
                        })
                    }
                }
                val sv = android.widget.ScrollView(ctx).apply { addView(box) }
                android.app.AlertDialog.Builder(ctx)
                    .setTitle("$label · 成功率明细")
                    .setView(sv)
                    .setPositiveButton("关闭", null)
                    .show()
            }
        }
    }

    // ═══════════════════════════════════════════════════════════
    // 账户页工具条（2026-11-07 用户口径：+/- 外面加圆圈；其余仍是刚好覆盖文字）
    // ═══════════════════════════════════════════════════════════

    private fun buildAccountToolbar(): LinearLayout {
        val ctx = requireContext()
        return LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, px(4))
            addView(circleToolBtn("+", "新增账户") { showAddAccountDialog() })
            addView(circleToolBtn("−", "删除账户") { showRemoveAccountDialog() })
            addView(toolBtn("报告") { showAccountReport() })
            addView(toolBtn("清空") { showClearAccountDialog() })
            // 2026-11-01 用户口径：买卖评估从「账户详情」里的选股按钮行挪到这里（清空后面）
            addView(toolBtn("💰买卖评估") { openTradeEvalFromToolbar() })
        }
    }

    /** 工具条按钮：只包住文字（apk-ui-style §1：12f → 上下 4dp、左右 10dp）。 */
    private fun toolBtn(text: String, onClick: () -> Unit): TextView =
        TextView(requireContext()).apply {
            this.text = text; textSize = 12f
            setTextColor(Color.parseColor("#E65100"))
            setPadding(px(10), px(4), px(10), px(4))
            isClickable = true
            setOnClickListener { onClick() }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { rightMargin = px(6) }
        }

    /**
     * 圆形 + / −：2026-11-08 用户口径「圈太大，参考旁边的报告字体缩小」——
     * 直径 26dp → **20dp**，字号 15f → **12f**（与 [toolBtn] 的「报告」完全同号），
     * 保证圆点视觉高度≈文字行高，不再顶高工具条。
     */
    private fun circleToolBtn(glyph: String, desc: String, onClick: () -> Unit): TextView =
        TextView(requireContext()).apply {
            text = glyph; textSize = 12f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#E65100"))
            gravity = Gravity.CENTER
            contentDescription = desc
            background = android.graphics.drawable.GradientDrawable().apply {
                shape = android.graphics.drawable.GradientDrawable.OVAL
                setColor(Color.parseColor("#FFF3E0"))
                setStroke(maxOf(1, px(1)), Color.parseColor("#E65100"))
            }
            minWidth = 0; minimumWidth = 0
            minHeight = 0; minimumHeight = 0
            setPadding(0, 0, 0, 0)
            isClickable = true
            setOnClickListener { onClick() }
            layoutParams = LinearLayout.LayoutParams(px(20), px(20)).apply { rightMargin = px(6) }
        }

    /** 账户设置（长按账户名）：改名 + 总资金。替代已删除的「账户管理」页。 */
    private fun showAccountSettings(b: AccBlock) {
        val ctx = requireContext()
        val fixed = HoldingsAccountStore.isFixed(b.id)
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL; setPadding(px(16), px(4), px(16), px(4))
        }
        val nameEt = android.widget.EditText(ctx).apply {
            hint = "账户名称"; textSize = 13f
            setText(b.label); isEnabled = !fixed
        }
        val capEt = android.widget.EditText(ctx).apply {
            hint = "总资金（元 或 10万）"; textSize = 13f
            setText(
                HoldingsAccountStore.formatCapital(
                    runCatching { HoldingsAccountStore.getCapital(ctx, b.id) }.getOrDefault(0.0)
                )
            )
        }
        box.addView(nameEt); box.addView(capEt)
        if (fixed) box.addView(TextView(ctx).apply {
            text = "固定账户不可改名，仅可改总资金"; textSize = 10f
            setTextColor(Color.parseColor("#9E9E9E")); setPadding(0, px(4), 0, 0)
        })
        AlertDialog.Builder(ctx)
            .setTitle("账户设置 · ${b.label}")
            .setView(box)
            .setPositiveButton("保存") { _, _ ->
                val nm = nameEt.text.toString().trim()
                if (!fixed && nm.isNotEmpty() && nm != b.label) {
                    HoldingsAccountStore.rename(ctx, b.id, nm)
                }
                HoldingsAccountStore.setCapital(
                    ctx, b.id, HoldingsAccountStore.parseCapital(capEt.text.toString())
                )
                refresh()
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** ＋新增账户（名称 + 总资金）。 */
    private fun showAddAccountDialog() {
        val ctx = requireContext()
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL; setPadding(px(16), px(4), px(16), px(4))
        }
        val nameEt = android.widget.EditText(ctx).apply { hint = "账户名称，如 华泰证券"; textSize = 13f }
        val capEt = android.widget.EditText(ctx).apply { hint = "总资金（元 或 10万）"; textSize = 13f }
        box.addView(nameEt); box.addView(capEt)
        AlertDialog.Builder(ctx)
            .setTitle("＋ 新增账户")
            .setView(box)
            .setPositiveButton("新增") { _, _ ->
                val name = nameEt.text.toString().trim()
                if (name.isEmpty()) {
                    toast("账户名称不能为空")
                } else {
                    HoldingsAccountStore.add(
                        ctx, name, HoldingsAccountStore.parseCapital(capEt.text.toString())
                    )
                    refresh()
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** －删除账户（只有用户自建账户可删；固定 apk 精选 / pc 精选 不出现）。 */
    private fun showRemoveAccountDialog() {
        val ctx = requireContext()
        val dyn = HoldingsAccountStore.load(ctx).filter { !HoldingsAccountStore.isFixed(it.id) }
        if (dyn.isEmpty()) {
            toast("只有 apk 精选 / pc 精选 两个固定账户，不可删除")
            return
        }
        AlertDialog.Builder(ctx)
            .setTitle("－ 删除账户")
            .setItems(dyn.map { it.label }.toTypedArray()) { _, i ->
                val a = dyn[i]
                AlertDialog.Builder(ctx)
                    .setTitle("删除「${a.label}」？")
                    .setMessage("该账户下的持仓会一并删除，不可撤销。")
                    .setPositiveButton("删除") { _, _ ->
                        lifecycleScope.launch {
                            HoldingsAccountStore.remove(ctx, a.id)
                            // 2026-11-06：删除账户后立即 force 上传（同日去重会吞掉普通上传）
                            runCatching { com.chin.stockanalysis.cloud.CloudSyncManager(ctx).autoSyncAfterHoldingsEdit() }
                            refresh()
                        }
                    }
                    .setNegativeButton("取消", null)
                    .show()
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 清空某账户持仓（账户本身保留）。 */
    private fun showClearAccountDialog() {
        val ctx = requireContext()
        val accounts = HoldingsAccountStore.load(ctx)
        if (accounts.isEmpty()) {
            toast("暂无账户"); return
        }
        AlertDialog.Builder(ctx)
            .setTitle("清空持仓")
            .setItems(accounts.map { it.label }.toTypedArray()) { _, i ->
                val a = accounts[i]
                AlertDialog.Builder(ctx)
                    .setTitle("清空「${a.label}」全部持仓？")
                    .setMessage("只清空该账户持仓记录，账户本身与其它账户不受影响；不可撤销。")
                    .setPositiveButton("清空") { _, _ ->
                        lifecycleScope.launch(Dispatchers.IO) {
                            runCatching {
                                StockDatabase.getInstance(ctx).realPositionDao().deleteByAccount(a.id)
                                runCatching { com.chin.stockanalysis.cloud.CloudSyncManager(ctx).autoSyncAfterHoldingsEdit() }
                            }
                            withContext(Dispatchers.Main) { refresh() }
                        }
                    }
                    .setNegativeButton("取消", null)
                    .show()
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 报告：不用选账户 —— 直接把「按账户分类」的汇总报告弹出来（汇总 + 逐票）。 */
    private fun showAccountReport() {
        val ctx = requireContext()
        if (lastReport.isBlank()) {
            toast("正在生成报告，请稍后再点")
            refresh()
            return
        }
        val tv = TextView(ctx).apply {
            text = lastReport; textSize = 11f; setTextColor(Color.parseColor("#212121"))
            setPadding(px(12), px(8), px(12), px(8))
            setTextIsSelectable(true)
        }
        val sv = ScrollView(ctx).apply { addView(tv) }
        AlertDialog.Builder(ctx)
            .setTitle("📊 账户报告")
            .setView(sv)
            .setPositiveButton("关闭", null)
            .setNeutralButton("复制") { _, _ -> copyText("账户报告", lastReport) }
            .show()
    }

    private fun toast(msg: String) {
        android.widget.Toast.makeText(requireContext(), msg, android.widget.Toast.LENGTH_SHORT).show()
    }

    // ── 账户详情（点账户名 → 该账户编辑页，内联 RealHoldingQuantFragment）──
    private fun openAccountDetail(accountId: String, label: String) {
        try {
            tableHost.visibility = View.GONE
            detailTitle.text = "📦 $label"
            detailWrap.visibility = View.VISIBLE
            childFragmentManager.findFragmentByTag(TAG_DETAIL)?.let {
                childFragmentManager.beginTransaction().remove(it).commit()
                childFragmentManager.executePendingTransactions()
            }
            detailHost.removeAllViews()
            childFragmentManager.beginTransaction()
                // hideTitle=true（自己做标题栏）+ hideButtonRow=true（不显示选股按钮行）
                .add(detailHost.id,
                    RealHoldingQuantFragment.newInstance(accountId, label, true, true), TAG_DETAIL)
                .commit()
        } catch (e: Exception) {
            toast("打开账户失败: ${e.message}")
        }
    }

    /**
     * 工具条「💰买卖评估」（2026-11-04 用户口径）：
     * **不弹窗、不要求先点账户名** —— 直接对全部账户做一次买卖评估，结果内联展示。
     */
    private fun openTradeEvalFromToolbar() = evaluateAllAccounts()

    /** 全部账户一次性买卖评估（内联）。规则与 PC `localAdvice` 同口径，另加均线走坏判定。 */
    private fun evaluateAllAccounts() {
        if (!::evalWrap.isInitialized) return
        val ctx = requireContext()
        evalWrap.removeAllViews()
        evalWrap.addView(TextView(ctx).apply {
            text = "💰 全部账户买卖评估"; textSize = 13f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#E65100")); setPadding(px(2), px(2), px(2), px(2))
        })
        evalWrap.addView(TextView(ctx).apply {
            text = "亏≥5% 止损 · 亏2~5% 减仓观察 · 盈≥8% 分批止盈 · 盈3~8% 持有可做T · " +
                "收盘破 MA20 且 MA20<MA60 → 走势走坏优先减仓"
            textSize = 10f; setTextColor(Color.parseColor("#90A4AE")); setPadding(px(2), 0, px(2), px(6))
        })
        evalWrap.addView(TextView(ctx).apply {
            text = "✕ 关闭评估"; textSize = 12f; setTextColor(Color.parseColor("#1565C0"))
            setPadding(px(10), px(4), px(10), px(4)); isClickable = true
            setOnClickListener { closeEvalPanel() }
        })
        evalScroll.visibility = View.VISIBLE
        tableHost.visibility = View.GONE
        signalHost.visibility = View.GONE
        detailWrap.visibility = View.GONE
        lifecycleScope.launch(Dispatchers.IO) {
            val db = StockDatabase.getInstance(ctx)
            val blocks = ArrayList<Pair<String, List<RealPositionEntity>>>()
            for ((id, label) in accountList()) {
                val ps = db.realPositionDao().getAllActiveByAccount(id)
                if (ps.isNotEmpty()) blocks.add(label to ps)
            }
            data class EvalRow(
                val name: String, val code: String, val px: Double,
                val cost: Double, val pnl: Double, val advice: String, val up: Boolean
            )
            val result = LinkedHashMap<String, MutableList<EvalRow>>()
            for ((label, ps) in blocks) {
                val rows = ArrayList<EvalRow>()
                for (p in ps) {
                    val snaps = runCatching { db.dailySnapshotDao().getByCode(p.stockCode, 70) }
                        .getOrDefault(emptyList()).sortedBy { it.date }
                    val px = snaps.lastOrNull()?.close ?: 0.0
                    val cost = p.avgBuyPrice
                    val pnl = if (cost > 0 && px > 0) (px / cost - 1) * 100 else 0.0
                    val closes = snaps.map { it.close }
                    val ma20 = if (closes.size >= 20) closes.takeLast(20).average() else 0.0
                    val ma60 = if (closes.size >= 60) closes.takeLast(60).average() else 0.0
                    val broken = px > 0 && ma20 > 0 && px < ma20 && ma60 > 0 && ma20 < ma60
                    val advice = when {
                        broken -> "走势走坏·反弹减仓"
                        pnl <= -5 -> "止损/等企稳"
                        pnl <= -2 -> "减仓观察"
                        pnl >= 8 -> "分批止盈"
                        pnl >= 3 -> "持有·可做T"
                        else -> "持有"
                    }
                    rows.add(EvalRow(p.stockName.ifBlank { p.stockCode }, p.stockCode, px, cost, pnl, advice, pnl >= 0))
                }
                result[label] = rows
            }
            withContext(Dispatchers.Main) {
                if (!isAdded || !::evalWrap.isInitialized) return@withContext
                if (result.isEmpty()) {
                    evalWrap.addView(TextView(ctx).apply {
                        text = "（全部账户暂无持仓）"; textSize = 11f
                        setTextColor(Color.parseColor("#90A4AE")); setPadding(px(2), px(6), px(2), px(2))
                    })
                    return@withContext
                }
                for ((label, rows) in result) {
                    val card = LinearLayout(ctx).apply {
                        orientation = LinearLayout.VERTICAL
                        setPadding(px(4), px(4), px(4), px(4))
                        setBackgroundColor(Color.parseColor("#0E1116"))
                    }
                    card.addView(TextView(ctx).apply {
                        text = "📦 $label（${rows.size} 只）"; textSize = 12f
                        setTypeface(null, Typeface.BOLD); setTextColor(Color.parseColor("#FFB74D"))
                        setPadding(0, 0, 0, px(2))
                    })
                    card.addView(TextView(ctx).apply {
                        text = "名称｜代码｜现价｜成本｜盈亏%｜应对"; textSize = 10f
                        setTextColor(Color.parseColor("#78909C")); setPadding(0, 0, 0, px(2))
                    })
                    for (r in rows) {
                        card.addView(TextView(ctx).apply {
                            text = "%s｜%s｜%.2f｜%.2f｜%+.1f%%｜%s".format(
                                r.name, r.code, r.px, r.cost, r.pnl, r.advice)
                            textSize = 11f
                            setTextColor(Color.parseColor(if (r.up) "#C62828" else "#1B7A3D"))
                            setPadding(0, px(1), 0, px(1))
                        })
                    }
                    evalWrap.addView(card)
                }
            }
        }
    }

    /** 关闭评估面板，恢复账户表 */
    private fun closeEvalPanel() {
        if (::evalScroll.isInitialized) evalScroll.visibility = View.GONE
        tableHost.visibility = View.VISIBLE
    }

    private fun closeAccountDetail() {
        childFragmentManager.findFragmentByTag(TAG_DETAIL)?.let {
            childFragmentManager.beginTransaction().remove(it).commit()
        }
        detailHost.removeAllViews()
        detailWrap.visibility = View.GONE
        tableHost.visibility = View.VISIBLE
        refresh()
    }

    private fun overviewRow(name: String, code: String, cells: List<String>): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(dp(2), dp(7), dp(2), dp(7))
            setBackgroundColor(Color.parseColor("#FFFFFF"))
        }
        // 账户(持仓)：名称 + 代码
        val c0 = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        c0.addView(TextView(requireContext()).apply {
            text = name; textSize = 11f; setTypeface(null, Typeface.BOLD); setTextColor(Color.parseColor("#212121"))
        })
        c0.addView(TextView(requireContext()).apply {
            text = code; textSize = 9f; setTextColor(Color.parseColor("#90A4AE")); setPadding(0, dp(2), 0, 0)
        })
        row.addView(c0, LinearLayout.LayoutParams(px(W_DP[0]), LinearLayout.LayoutParams.WRAP_CONTENT))
        // 操作 | 持仓 | 成本 | 现价 | 盈亏% | 振幅% | 死猫跳 | 参数 | 备注
        cells.forEachIndexed { i, t ->
            val tv = TextView(requireContext()).apply {
                text = t; textSize = if (i >= 6) 10f else 10.5f
                val color = when (i) {
                    0 -> 0xFF37474F.toInt()   // 操作
                    else -> 0xFF263238.toInt()
                }
                setTextColor(color)
                layoutParams = LinearLayout.LayoutParams(px(W_DP[i + 1]), LinearLayout.LayoutParams.WRAP_CONTENT)
            }
            if (i == 6) {   // 「参数」列：点击拷贝全文（删除现价列后参数移到 index 6）
                tv.isClickable = true
                tv.setOnClickListener { copyText("解套参数", t) }
            }
            row.addView(tv)
        }
        // 2026-11-13 用户口径：逐股点击跳股票详情页
        row.isClickable = true
        row.setOnClickListener {
            com.chin.stockanalysis.ui.StockDetailNavigator.navigateFromFragment(this@UnwindWorkbenchFragment, code, name)
        }
        return row
    }

    // ── 成功率：该账户持仓票的历史做T记录（CLOSED）盈利占比 ──
    private suspend fun accountWinRate(codes: List<String>): Pair<Int, Int> {
        val db = StockDatabase.getInstance(requireContext())
        var win = 0; var total = 0
        for (c in codes) {
            val recs = runCatching { db.tTradeRecordDao().getByCode(c, 200) }.getOrDefault(emptyList())
            for (r in recs) if (r.status == "CLOSED") { total++; if (r.profit > 0) win++ }
        }
        return Pair(win, total)
    }

    private fun fmt2(v: Double): String = if (v.isNaN()) "-" else "%.2f".format(v)

    /** 参数列 = 原信号参数 + 本地补全参数（换行分隔，供点击拷贝）。 */
    private fun fullParamsOf(base: String, extra: String?): String =
        if (extra.isNullOrBlank()) base else (if (base.isBlank()) extra else base + "\n" + extra)

    /** 点「参数」列 → 拷贝全文到剪贴板。 */
    private fun copyText(label: String, text: String) {
        try {
            val cm = requireContext().getSystemService(android.content.Context.CLIPBOARD_SERVICE)
                    as android.content.ClipboardManager
            cm.setPrimaryClip(android.content.ClipData.newPlainText(label, text))
            android.widget.Toast.makeText(requireContext(), "已复制$label", android.widget.Toast.LENGTH_SHORT).show()
        } catch (_: Exception) { }
    }

    /** 备注列：把「参数」列翻译成大白话，方便理解。 */
    private fun paramNote(p: String): String {
        if (p.isBlank()) return "—"
        val out = ArrayList<String>()
        fun v(pat: String): String? = Regex(pat).find(p)?.groupValues?.getOrNull(1)
        v("VWAP≈([\\d.]+)")?.let { out.add("主力均价约$it（低吸参考）") }
        Regex("""BOLL([\d.]+)~([\d.]+)""").find(p)?.let {
            out.add("布林中轨${it.groupValues[1]}~上轨${it.groupValues[2]}（高抛参考）")
        }
        v("ATR([\\d.]+)%")?.let { out.add("日均波动约${it}%，用来算买卖区间") }
        v("量比([\\d.]+)")?.let { out.add("成交量约${it}倍于近期均量") }
        v("J=([\\d.]+)")?.let { j ->
            val jv = j.toDoubleOrNull()
            out.add(if (jv == null) "J=$j" else when {
                jv > 100 -> "J=$j 超买，偏高抛"
                jv < 0 -> "J=$j 超卖，偏低吸"
                else -> "J=$j 中性"
            })
        }
        v("套([\\d.]+)%")?.let { out.add("当前套牢约${it}%") }
        v("成本([\\d.]+)")?.let { out.add("持仓成本$it") }
        v("现([\\d.]+)")?.let { out.add("现价$it") }
        v("MA20=([\\d.]+)")?.let { out.add("20日线$it") }
        v("MA60=([\\d.]+)")?.let { out.add("60日线$it") }
        v("BIAS=([\\d.]+)")?.let { out.add("乖离$it") }
        v("主力([^\\s；、]+)")?.let { out.add("主力$it") }
        // ── 2026-10-14 补全项（本地日K算）──
        v("MACD=([^\\s]+)")?.let { out.add("MACD：$it") }
        v("RSI6=([\\d.]+)")?.let { x ->
            val r = x.toDoubleOrNull()
            out.add(if (r == null) "RSI6=$x" else when {
                r > 80 -> "RSI6=$x 超买"; r < 20 -> "RSI6=$x 超卖"; else -> "RSI6=$x 中性" })
        }
        v("WR10=([\\d.]+)")?.let { x ->
            val w = x.toDoubleOrNull()
            out.add(if (w == null) "威廉WR10=$x" else when {
                w > 80 -> "威廉WR10=$x 超卖（与KDJ同超卖更强）"
                w < 20 -> "威廉WR10=$x 超买"
                else -> "威廉WR10=$x 中性" })
        }
        v("BOLL下=([\\d.]+)")?.let { out.add("布林下轨$it（正T低吸参考）") }
        v("筹码峰≈([\\d.]+)")?.let { out.add("筹码密集区约$it（上方套牢压力参考）") }
        v("换手=([\\d.]+)%")?.let { out.add("换手率${it}%（3%~8%较活跃）") }
        v("成交额=([^\\s]+)")?.let { out.add("成交额$it") }
        v("周线([^\\s]+)")?.let { out.add("周线MACD：$it") }
        if (p.contains("风控:")) out.add("风控：" + p.substringAfter("风控:"))
        if (p.contains("资金连续性=—")) out.add("资金连续性需资金流数据，本机日K算不出")
        // 大盘支撑位（贴近强支撑→低吸可积极；破位→谨慎）
        if (p.contains("大盘")) {
            val seg = p.substringAfter("大盘").substringBefore("\n")
            out.add("大盘$seg（贴近强支撑低吸可积极，破位则谨慎）")
        }
        return if (out.isEmpty()) "—" else out.joinToString("；")
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density + 0.5f).toInt()
    private fun px(dp: Int): Int = (resources.displayMetrics.density * dp + 0.5f).toInt()

    private suspend fun runOne(usecaseId: String): List<String> = try {
        val res = UseCaseLoader.run(usecaseId, LocalDate.now().toString())
        @Suppress("UNCHECKED_CAST")
        (res.stageOutputs["signal_lines"] as? List<String>) ?: emptyList()
    } catch (e: Exception) {
        listOf("❌ 运行失败: ${e.message?.take(40)}")
    }

    companion object {
        /** 账户详情（内联 RealHoldingQuantFragment）的 fragment tag */
        private const val TAG_DETAIL = "un_account_detail"
    }
}
