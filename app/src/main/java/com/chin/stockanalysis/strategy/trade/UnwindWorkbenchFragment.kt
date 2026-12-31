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
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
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

    // 2026-11-23：账户块底部「＋添加股票」用的 CSV 导入 launcher（Fragment 才能注册）
    private var pendingCsvAccountId: String = ""
    private val csvImportLauncher = registerForActivityResult(
        androidx.activity.result.contract.ActivityResultContracts.GetContent()
    ) { uri ->
        val accId = pendingCsvAccountId
        if (uri == null || accId.isBlank()) return@registerForActivityResult
        ManualAddStockDialog.parseCsvAndInsert(
            requireContext(), lifecycleScope, uri, accId
        ) { inserted, skipped ->
            toast("✅ 导入 $inserted 只（跳过 $skipped 行）→ ${accountLabelOf(accId)}")
            refresh()
        }
    }

    private fun accountLabelOf(accId: String): String =
        runCatching {
            HoldingsAccountStore.load(requireContext()).firstOrNull { it.id == accId }?.label ?: accId
        }.getOrDefault(accId)

    /**
     * 2026-11-23 用户要求：wave 信号分级提醒卡片。
     *
     * 数据来自 PC 推送的 push_latest.json → wave_alerts（S/A/B/C 四级）。
     * S/A 级用醒目配色（提示加仓），B/C 级灰字仅展示；无数据返回 null 不占位。
     */
    private fun waveAlertCard(): android.view.View? {
        val wa = runCatching {
            com.chin.stockanalysis.daemon.PcCandidateBridge.readWaveAlerts(requireContext())
        }.getOrNull() ?: return null
        if (wa.isEmpty) return null
        val ctx = requireContext()
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(10), px(8), px(10), px(8))
            background = android.graphics.drawable.GradientDrawable().apply {
                cornerRadius = px(8).toFloat()
                setColor(Color.parseColor("#FFF8E1"))
                setStroke(px(1), Color.parseColor("#FFD54F"))
            }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { setMargins(0, px(4), 0, px(6)) }
        }
        val kcTxt = wa.kcDev?.let { "科创50 ${"%.1f".format(it)}%" } ?: "科创50 —"
        box.addView(TextView(ctx).apply {
            text = "⚡ 高胜率信号提醒（$kcTxt · 更新 ${wa.updated}）"
            textSize = 11.5f
            setTextColor(Color.parseColor("#E65100"))
            setTypeface(typeface, android.graphics.Typeface.BOLD)
        })
        if (wa.alerts.isNotEmpty()) {
            wa.alerts.take(3).forEach { a ->
                box.addView(TextView(ctx).apply {
                    text = "${a.label} ${a.name.ifBlank { a.code }}　" +
                        "折价${"%.1f".format(a.disc)}%　胜率${"%.1f".format(a.win)}%　${a.action}"
                    textSize = 11f
                    setTextColor(Color.parseColor(if (a.grade == "S") "#D32F2F" else "#F57C00"))
                    setPadding(0, px(3), 0, 0)
                    isClickable = true
                    setOnClickListener {
                        runCatching {
                            com.chin.stockanalysis.ui.StockDetailNavigator.navigateFromFragment(
                                this@UnwindWorkbenchFragment, a.code, a.name
                            )
                        }
                    }
                })
            }
        } else {
            box.addView(TextView(ctx).apply {
                text = "今日无 S/A 级信号，普通信号 ${wa.watch.size} 只（小仓观察）"
                textSize = 10.5f
                setTextColor(Color.parseColor("#9E9E9E"))
                setPadding(0, px(3), 0, 0)
            })
        }
        return box
    }

    // 固定列宽(dp)，总和 > 屏宽 → 横向滚动
    // 列：账户 | 操作 | 持仓 | 成本 | 盈亏 | 振幅 | 适宜度 | 参数 | 备注
    // 2026-11-13 续：用户口径删除「参数 / 备注」两列（其信息已整合进股票详情页「本仓分析」卡片），
    // 表头与列宽收敛为 11 列。
    // 2026-11-14 用户反馈：入选日(2026-11-13)在 52dp 放不下会与成本列粘连 → 放宽 + 每列留 4dp 间隙
    private val W_DP = intArrayOf(76, 104, 34, 68, 58, 46, 46, 46, 42, 40, 70)
    private val HEAD_COLS = listOf(
        "账户", "操作", "持仓", "入选日", "成本", "现价", "主力", "套牢",
        "盈亏", "振幅", "适宜度"
    )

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
            // 2026-11-13 用户口径：加仓摊低 仅在「技术分析判断未来可能上涨、开始走右侧」时才显示，
            // 否则只给「反弹减仓」。rightSide = 现价>MA20>MA60 且 MA20 上行（右侧上行趋势）。
            val rightSideMap = HashMap<String, Boolean>()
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
                    rightSideMap[p.stockCode] = snaps.size >= 60 && isRightSide(snaps)
                }
            }
            withContext(Dispatchers.Main) {
                buildOverview(overviewTable, byAccount, sel, tt, un, rangeMap, extraMap, costMap, dateMap, overlapMap, rightSideMap, rateMap)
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

    /**
     * 做T区间：低吸档/高抛档各是一段范围（非单点）。
     * 2026-11-14 用户问题：「低吸 2.44~2.48、高抛 2.48~2.52，中间价格一样」——
     * 旧实现按中点对分，买入上沿 == 卖出下沿，价差为 0。
     * 现改为走 `TTiers.split()`（中点两侧留空档），保证 buyHi < sellLo 且价差覆盖双边成本。
     */
    private data class TRange(
        val buyLo: Double, val buyHi: Double,     // 低吸区间（下半部）
        val sellLo: Double, val sellHi: Double,   // 高抛区间（上半部）
        val amp: Double                            // 预期振幅%
    ) {
        companion object {
            fun of(pLow: Double, pHigh: Double, amp: Double): TRange {
                val z = com.chin.stockanalysis.strategy.trade.ui.TTiers.split(pLow, pHigh)
                return TRange(z[0], z[1], z[2], z[3], amp)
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
     * 「操作」列（解套）：低吸/高抛 分两行展示；不堆「做T」字样。
     * 2026-11-13 用户口径：被套时**不要一律加仓摊低**——
     *   仅当「技术分析判断走右侧（未来可能上涨）」才给「加仓摊低」；
     *   否则（仍下行/震荡）只给「反弹减仓」（跌了就减，别硬摊）。
     *   未套牢（盈利）则不加任何前缀，只给低吸/高抛区间。
     */
    private fun isRightSide(snaps: List<DailySnapshotEntity>): Boolean {
        if (snaps.size < 60) return false
        val close = snaps.last().close
        val prev = snaps[snaps.size - 2].close
        val ma20 = snaps.takeLast(20).map { it.close }.average()
        val ma20Prev = snaps.takeLast(21).take(20).map { it.close }.average()
        val ma60 = snaps.takeLast(60).map { it.close }.average()
        return close > ma20 && ma20 > ma60 && ma20 > ma20Prev && close > prev
    }

    private fun buildUnwindOpCell(rightSide: Boolean, pnlPct: Double, rg: TRange?): String {
        val prefix = when {
            pnlPct < 0 && rightSide -> "加仓摊低"
            pnlPct < 0 -> "反弹减仓"
            else -> ""
        }
        val range = if (rg != null)
            "低吸 ${fmt2(rg.buyLo)}~${fmt2(rg.buyHi)}\n高抛 ${fmt2(rg.sellLo)}~${fmt2(rg.sellHi)}"
        else "—"
        return if (prefix.isNotEmpty()) "$prefix\n$range" else range
    }

    /** 慢行渲染数据（账户汇总 / 股票行 / 报告正文三处共用同一份口径） */
    private data class StockRow(
        val name: String, val code: String,
        val op: String, val qtyText: String, val buyDate: String,
        val pnlPct: Double, val amp: Double, val band: String,
        val cur: Double, val cost: Double, val qty: Int,
        val mainCost: Double, val trapCost: Double?,
        val selLow: Boolean, val ttTag: String, val unTag: String,
        /** 交易纪律标记（2026-11-01 A 表）：试仓D2 / 转亏离场 / 浮亏禁加 / MA60↑↓ */
        val disc: String = "",
        /** 对应 Room 实仓行（2026-12-21 长按加仓/减仓/清仓要用 id） */
        val pos: RealPositionEntity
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
        rightSideMap: Map<String, Boolean>,
        rateMap: Map<String, Pair<Int, Int>>
    ) {
        container.removeAllViews()
        val selMap = parseSignals(sel)
        val ttMap = parseSignals(tt)
        val unMap = parseSignals(un)
        container.addView(overviewHeader())
        // 2026-11-23 用户要求：wave 分级(S/A/B/C)提醒卡片（PC 推送到 push_latest.json）
        runCatching {
            waveAlertCard()?.let { container.addView(it) }
        }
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
        // 2026-11-14 用户口径：实盘全仓合计上限 6 只（**含基金**），超了要给减仓建议
        val allRows = mutableListOf<Pair<String, StockRow>>()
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
                val unTag = unLabel(unMap[bare]?.third ?: "")
                val rg = rangeMap[p.stockCode]
                val cur = if (p.currentPrice > 0) p.currentPrice else (rg?.sellHi ?: p.avgBuyPrice)
                val pnlPct = if (p.avgBuyPrice > 0) (cur - p.avgBuyPrice) / p.avgBuyPrice * 100 else 0.0
                val amp = rg?.amp ?: 0.0
                val cc = costMap[p.stockCode]
                val mc = cc?.first ?: 0.0
                val tc = cc?.second
                StockRow(
                    name = name, code = p.stockCode,
                    op = buildUnwindOpCell(rightSideMap[p.stockCode] == true, pnlPct, rg),
                    qtyText = "${p.quantity}",
                    buyDate = p.buyDate,
                    pnlPct = pnlPct, amp = amp,
                    band = overlapMap[p.stockCode]?.label ?: "—",
                    cur = cur, cost = p.avgBuyPrice, qty = p.quantity,
                    mainCost = mc, trapCost = tc,
                    selLow = selMap[bare]?.third?.contains("低吸") == true,
                    ttTag = ttTag(ttMap[bare]?.third ?: ""),
                    unTag = unTag,
                    disc = discMap[p.stockCode] ?: "",
                    pos = p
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
            // 2026-11-15：样本量过小（n<3）时 100% 是统计假象（全库仅 1 笔 CLOSED 时也显示 100%(n=1)），
            // 故 n<3 显示「样本不足」，避免误导。口径 = 做T配对记录 CLOSED 中 profit>0 的占比。
            val rateText = if (rate != null && rate.second >= 3) {
                "做T成功率 %.0f%%(n=%d)".format(rate.first * 100.0 / rate.second, rate.second)
            } else if (rate != null && rate.second > 0) {
                "做T成功率 样本不足(n=%d)".format(rate.second)
            } else "做T成功率 —"
            // 账户级汇总：列序与 HEAD_COLS 对齐（账户 | 操作 | 持仓 | 入选日 | 成本 | 现价 | 主力 | 套牢 | 盈亏 | 振幅 | 适宜度）。
            // 入选日/现价/主力/套牢 是单票维度，账户行填「—」；资金/仓位/满仓/成功率 并入「操作」列第二行。
            // 2026-11-14 用户口径：账户行「操作」列只保留「成功率 xx%」
            //（原先 "资金未设·满仓 9/5·成功率…" 太长，且资金/仓位在报告与账户设置里已有）
            // 2026-11-14 用户口径：账户必须**严格遵守上限**（当前 9 只 > 上限时明确告警）
            val acctLine = if (rows.size > capHold) "⚠ 超限 ${rows.size}/$capHold · $rateText" else rateText
            val cells = listOf(
                if (ops == "—") acctLine else "$ops\n$acctLine",
                "${rows.size}只",
                "—",
                if (rows.isEmpty()) "—" else "%.2f".format(wCost),
                "—",
                "—",
                "—",
                if (rows.isEmpty()) "—" else "%.2f".format(pnl),
                if (rows.isEmpty() || avgAmp <= 0) "—" else "%.1f".format(avgAmp),
                if (rows.isEmpty()) "—" else "可T$canT/${rows.size}"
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
                onSettings = { showAccountOps(b) },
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
                    body.addView(overviewRow(r, listOf(
                        r.op,
                        r.qtyText,
                        if (r.buyDate.isNotBlank()) r.buyDate else "—",   // 入选日
                        "%.2f".format(r.cost),                            // 成本
                        "%.2f".format(r.cur),                             // 现价
                        if (r.mainCost > 0) "%.2f".format(r.mainCost) else "—",  // 主力
                        if (r.trapCost != null) "%.2f".format(r.trapCost) else "—",  // 套牢
                        "%.2f".format(r.pnlPct),                          // 盈亏
                        if (r.amp > 0) "%.1f".format(r.amp) else "—",      // 振幅
                        r.band                                          // 适宜度
                    )))
                }
            }
            // 2026-11-23 用户口径（方案B）：账户块底部加「＋ 添加股票」行
            // 仅可写账户显示（apk精选 main / 用户自建 acc_*）；pc精选 与 QMT实盘 只读
            if (ManualAddStockDialog.isWritable(b.id)) {
                body.addView(TextView(requireContext()).apply {
                    text = "＋ 添加股票到该账户"
                    textSize = 12f
                    setTextColor(Color.parseColor("#1976D2"))
                    setPadding(px(12), px(10), px(12), px(10))
                    isClickable = true
                    setOnClickListener {
                        ManualAddStockDialog.show(
                            requireContext(), lifecycleScope, b.id, b.label,
                            onSaved = { refresh() },
                            onImportCsv = {
                                pendingCsvAccountId = b.id
                                csvImportLauncher.launch("*/*")
                            }
                        )
                    }
                })
            } else {
                body.addView(TextView(requireContext()).apply {
                    text = "🔒 该账户只读（${ManualAddStockDialog.readonlyReason(b.id)}）"
                    textSize = 10.5f
                    setTextColor(Color.parseColor("#999999"))
                    setPadding(px(12), px(8), px(12), px(8))
                })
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
            rows.forEach { allRows.add(b.label to it) }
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
                setPadding(0, 0, px(4), 0)
                layoutParams = LinearLayout.LayoutParams(px(W_DP[i]), LinearLayout.LayoutParams.WRAP_CONTENT)
            })
        }
        return row
    }

    /**
     * 账户行（2026-10-31 用户设计）：
     * - 左「账户」列 = 账户名（点击进入该账户编辑页），下方小字「编辑」提示；
     * - 右侧各列 = 账户级汇总，点这一行的中间（任意列）折叠/展开下面的股票行；
     * - 不加 ▸/▾ 三角（apk-ui-style §2 折叠区规范）。
     * @return 行视图 + 中间列容器（长按看该账户成功率明细）
     */
    private fun accountRow(
        b: AccBlock,
        cells: List<String>,
        onEdit: () -> Unit,
        onToggle: () -> Unit,
        onSettings: () -> Unit
    ): Pair<LinearLayout, View> {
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
        // ② 其余列：点中间任意列 → 折叠/展开
        val mid = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            isClickable = true
            setOnClickListener { onToggle() }
        }
        cells.forEachIndexed { i, t ->
            val tv = TextView(ctx).apply {
                text = t; textSize = 10f
                setTextColor(if (i == 7) pnlColorInt(t) else 0xFF37474F.toInt())
                setPadding(0, 0, px(4), 0)
                layoutParams = LinearLayout.LayoutParams(px(W_DP[i + 1]), ViewGroup.LayoutParams.WRAP_CONTENT)
            }
            mid.addView(tv)
        }
        row.addView(mid)
        return row to mid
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
                    text = "$label：已配对 $total 笔，盈利 $win 笔，做T成功率 $rate"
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

    /** 长按账户名 → 操作菜单：账户设置 / 清空账户。复用与「持仓页清空账户」相同的 deleteByAccount。 */
    private fun showAccountOps(b: AccBlock) {
        val ctx = requireContext()
        val writable = ManualAddStockDialog.isWritable(b.id)
        // 2026-12-23 用户口径：账户级操作方式 —— 设一次，账户内全部持仓统一按该方式执行
        val ops = if (writable)
            arrayOf("➕ 添加股票到该账户", "操作方式（账户内全部持仓）", "账户设置（改名/资金）", "清空账户持仓")
        else
            arrayOf("操作方式（账户内全部持仓）", "账户设置（改名/资金）", "清空账户持仓")
        AlertDialog.Builder(ctx)
            .setTitle("账户操作 · ${b.label}")
            .setItems(ops) { _, which ->
                // 可写账户多出索引 0「添加股票」，后面整体后移一位
                val base = if (writable) 1 else 0
                if (writable && which == 0) {
                    ManualAddStockDialog.show(
                        ctx, lifecycleScope, b.id, b.label,
                        onSaved = { refresh() },
                        onImportCsv = {
                            pendingCsvAccountId = b.id
                            csvImportLauncher.launch("*/*")
                        }
                    )
                    return@setItems
                }
                when (which - base) {
                    0 -> showAccountModeDialog(b)
                    1 -> showAccountSettings(b)
                    2 -> AlertDialog.Builder(ctx)
                        .setTitle("确认清空 · ${b.label}")
                        .setMessage("将删除该账户全部持仓记录（不可恢复）。")
                        .setPositiveButton("清空") { _, _ ->
                            lifecycleScope.launch(Dispatchers.IO) {
                                runCatching {
                                    StockDatabase.getInstance(ctx).realPositionDao().deleteByAccount(b.id)
                                }
                                withContext(Dispatchers.Main) {
                                    toast("已清空 ${b.label}")
                                    refresh()
                                }
                            }
                        }
                        .setNegativeButton("取消", null)
                        .show()
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 账户设置（长按账户名）：改名 + 总资金。替代已删除的「账户管理」页。 */
    /** 2026-12-23：账户级操作方式（与 PC 账户行下拉同口径：设置一次 → 账户内全部持仓统一）。 */
    private fun showAccountModeDialog(b: AccBlock) {
        val ctx = requireContext()
        val modes = listOf(
            HoldMode.MANUAL to "手动（不自动交易）",
            HoldMode.TT to "做T（动态分仓滚动）",
            HoldMode.UN to "解套（滚动T·小批加仓·回本清理）",
            HoldMode.SWING to "波段（趋势持有·见顶分批清）"
        )
        val cur = b.positions.map { HoldMode.modeOf(ctx, it.stockCode) }.distinct()
        val checked = if (cur.size == 1) modes.indexOfFirst { it.first == cur[0] }.coerceAtLeast(0) else 0
        AlertDialog.Builder(ctx)
            .setTitle("操作方式 · ${b.label}（${b.positions.size}只）")
            .setSingleChoiceItems(modes.map { it.second }.toTypedArray(), checked) { dlg, which ->
                b.positions.forEach { HoldMode.setMode(ctx, it.stockCode, modes[which].first) }
                dlg.dismiss()
                refresh()
            }
            .setNegativeButton("取消", null)
            .show()
    }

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
            toast("apk 精选 / paper 模拟账户 / QMT实盘 为固定账户，不可删除")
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

    private fun overviewRow(r: StockRow, cells: List<String>): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(dp(2), dp(7), dp(2), dp(7))
            setBackgroundColor(Color.parseColor("#FFFFFF"))
        }
        // 账户(持仓)：名称 + 代码
        val c0 = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        c0.addView(TextView(requireContext()).apply {
            text = r.name; textSize = 11f; setTypeface(null, Typeface.BOLD); setTextColor(Color.parseColor("#212121"))
        })
        c0.addView(TextView(requireContext()).apply {
            text = r.code; textSize = 9f; setTextColor(Color.parseColor("#90A4AE")); setPadding(0, dp(2), 0, 0)
        })
        row.addView(c0, LinearLayout.LayoutParams(px(W_DP[0]), LinearLayout.LayoutParams.WRAP_CONTENT))
        // 账户 | 操作 | 持仓 | 入选日 | 成本 | 现价 | 主力 | 套牢 | 盈亏% | 振幅% | 适宜度
        cells.forEachIndexed { i, t ->
            val tv = TextView(requireContext()).apply {
                text = t; textSize = if (i >= 6) 10f else 10.5f
                val color = when (i) {
                    0 -> 0xFF37474F.toInt()   // 操作
                    else -> 0xFF263238.toInt()
                }
                setTextColor(color)
                setPadding(0, 0, px(4), 0)
                layoutParams = LinearLayout.LayoutParams(px(W_DP[i + 1]), LinearLayout.LayoutParams.WRAP_CONTENT)
            }
            row.addView(tv)
        }
        // 2026-11-13 用户口径：逐股点击跳股票详情页，并把「参数/备注」整合后的本仓分析带过去
        row.isClickable = true
        row.setOnClickListener {
            com.chin.stockanalysis.ui.StockDetailNavigator.navigateFromFragment(
                this@UnwindWorkbenchFragment, r.code, r.name,
                holdOp = r.op,
                holdDisc = r.disc,
                holdBuyDate = r.buyDate,
                holdPnl = r.pnlPct,
                holdMainCost = r.mainCost,
                holdTrapCost = r.trapCost ?: Double.NaN,
                holdBand = r.band,
                holdQty = r.qty,
                holdCost = r.cost
            )
        }
        // 2026-12-21 用户口径：长按持仓行 → 加仓 / 减仓 / 删除（清仓）
        row.setOnLongClickListener {
            showHoldingActions(r)
            true
        }
        return row
    }

    // ── 持仓行长按：加仓 / 减仓 / 删除（清仓）────────────────────────────────
    private fun showHoldingActions(r: StockRow) {
        val pos = r.pos
        val bare = r.code.takeLast(6)
        val title = "%s %s ｜ %d股 成本%.3f".format(r.name, bare, pos.quantity, pos.avgBuyPrice)
        val items = arrayOf("➕ 加仓", "➖ 减仓", "🗑 删除（清仓）")
        AlertDialog.Builder(requireContext())
            .setTitle(title)
            .setItems(items) { _, which ->
                when (which) {
                    0 -> askQtyPrice(r, pos, add = true)
                    1 -> askQtyPrice(r, pos, add = false)
                    else -> AlertDialog.Builder(requireContext())
                        .setTitle("删除持仓")
                        .setMessage("把 %s %s 从持仓里清掉？\n（= 清仓，数量归 0；不是卖出委托）".format(r.name, bare))
                        .setPositiveButton("删除") { _, _ ->
                            applyHoldingChange(r, pos, pos.quantity, 0.0, add = false)
                        }
                        .setNegativeButton("取消", null)
                        .show()
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun askQtyPrice(r: StockRow, pos: RealPositionEntity, add: Boolean) {
        val ctx = requireContext()
        val dp = { v: Int -> (v * ctx.resources.displayMetrics.density).toInt() }
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(8), dp(16), 0)
        }
        val qtyEt = EditText(ctx).apply {
            hint = if (add) "加仓数量（股，100 的整数倍）" else "减仓数量（股，最多 ${pos.quantity}）"
            inputType = android.text.InputType.TYPE_CLASS_NUMBER
            setText(if (add) "100" else "")
        }
        val priceEt = EditText(ctx).apply {
            hint = "成交价（默认现价）"
            inputType = android.text.InputType.TYPE_CLASS_NUMBER or
                android.text.InputType.TYPE_NUMBER_FLAG_DECIMAL
            val px = if (pos.currentPrice > 0) pos.currentPrice else pos.avgBuyPrice
            setText("%.3f".format(px))
        }
        box.addView(qtyEt)
        box.addView(priceEt)
        box.addView(TextView(ctx).apply {
            text = if (add) "加仓后成本按加权平均重算" else "减到 0 会自动清仓"
            textSize = 10f
            setTextColor(Color.parseColor("#90A4AE"))
            setPadding(0, dp(4), 0, 0)
        })
        AlertDialog.Builder(ctx)
            .setTitle((if (add) "加仓 " else "减仓 ") + r.name + " " + r.code.takeLast(6))
            .setView(box)
            .setPositiveButton("确定") { _, _ ->
                val q = qtyEt.text.toString().trim().toIntOrNull() ?: 0
                val px = priceEt.text.toString().trim().toDoubleOrNull() ?: 0.0
                if (q <= 0) {
                    Toast.makeText(ctx, "数量要大于 0", Toast.LENGTH_SHORT).show()
                    return@setPositiveButton
                }
                if (!add && q > pos.quantity) {
                    Toast.makeText(ctx, "最多减 ${pos.quantity} 股", Toast.LENGTH_SHORT).show()
                    return@setPositiveButton
                }
                applyHoldingChange(r, pos, q, px, add)
            }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun applyHoldingChange(r: StockRow, pos: RealPositionEntity, qty: Int, price: Double, add: Boolean) {
        val ctx = requireContext()
        val db = StockDatabase.getInstance(ctx)
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                if (add) {
                    val px = if (price > 0) price else pos.avgBuyPrice
                    val nq = pos.quantity + qty
                    val na = if (nq > 0) (pos.quantity * pos.avgBuyPrice + qty * px) / nq else px
                    db.realPositionDao().updatePosition(
                        pos.id, nq, na, pos.stockName, pos.sector, pos.notes, pos.isCore
                    )
                } else {
                    val nq = pos.quantity - qty
                    if (nq <= 0) {
                        db.realPositionDao().markInactive(pos.id)
                    } else {
                        db.realPositionDao().updatePosition(
                            pos.id, nq, pos.avgBuyPrice, pos.stockName, pos.sector, pos.notes, pos.isCore
                        )
                    }
                }
                withContext(Dispatchers.Main) {
                    Toast.makeText(
                        ctx,
                        if (add) "已加仓 %d 股".format(qty)
                        else if (qty >= pos.quantity) "已清仓 %s".format(r.name)
                        else "已减仓 %d 股".format(qty),
                        Toast.LENGTH_SHORT
                    ).show()
                    refresh()
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    Toast.makeText(ctx, "保存失败: ${e.message}", Toast.LENGTH_LONG).show()
                }
            }
        }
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

    /** 复制文本到剪贴板（账户报告「复制」按钮通用）。 */
    private fun copyText(label: String, text: String) {
        try {
            val cm = requireContext().getSystemService(android.content.Context.CLIPBOARD_SERVICE)
                    as android.content.ClipboardManager
            cm.setPrimaryClip(android.content.ClipData.newPlainText(label, text))
            android.widget.Toast.makeText(requireContext(), "已复制$label", android.widget.Toast.LENGTH_SHORT).show()
        } catch (_: Exception) { }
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
