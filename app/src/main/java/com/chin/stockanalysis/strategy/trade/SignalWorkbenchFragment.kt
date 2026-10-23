package com.chin.stockanalysis.strategy.trade

import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import android.content.Context

import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.appcompat.app.AlertDialog
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.text.SimpleDateFormat
import java.time.LocalDate
import android.text.InputType
import android.widget.EditText
import okhttp3.OkHttpClient
import okhttp3.Request
import java.util.concurrent.TimeUnit

/**
 * 持仓工作台（2026-10-12 重组原「信号」，2026-10-16 由「账户」改名「持仓」并重构为两级内联视图）。
 *
 * 两级视图（**全内联，不再跳转到「选股 → 持仓」页签**）：
 * - 一级「账户概览」：按持仓账户（apk 精选 / pc 精选 / ID1 / ID2 …）分组，每只持仓一行。
 *   列（固定列宽，外层横向滚动）：账户(持仓) | 操作 | 死猫跳 | 参数（做T/解套已合并进「操作」列）。
 *     - 操作/做T/解套 只放「动作短标签」：低吸 / 正T·反T+买~卖 / 做T·反弹减仓；
 *     - 参数 列统一收纳数值：选股(MA20/MA60/BIAS/量比/主力) + 做T(VWAP/BOLL/量比/ATR/J)
 *       + 解套(套牢%/成本/现价)；无明确信号则对应列留空，但参数仍显示（供参考）。
 * - 二级「账户持仓页」：点账户名进入，**在当前视图内联展开**该账户的
 *   [RealHoldingQuantFragment] 持仓页（与「选股 → 持仓」页签同款：总资金汇总 + 按钮行 + 持仓表），
 *   顶部提供 📦持仓管理 / 📊报告 / ✏️编辑账户 / 🗑删除账户。
 *   账户增删改走 [HoldingsAccountStore]（唯一事实源），为后续删除「选股 → 持仓」页签做准备。
 */
class SignalWorkbenchFragment : Fragment(), WorkbenchRefreshable {
    override fun refreshWorkbench() { if (signalOnly) loadSignals() else refresh() }

    // 固定列宽(dp)，总和 > 屏宽 → 横向滚动
    // 列：账户(持仓) | 操作 | 死猫跳 | 参数（做T/解套合并进「操作」；死猫跳可后续扩展其他分析）
    private val W_DP = intArrayOf(72, 150, 58, 232)

    private companion object {
        const val TAG_DETAIL = "acct_holdings"
        const val TAG_MANAGE = "acct_manage"
    }

    private lateinit var overviewWrap: LinearLayout
    private lateinit var overviewTable: LinearLayout
    private lateinit var detailWrap: LinearLayout
    private lateinit var detailHost: FrameLayout
    private lateinit var detailTitleTv: TextView
    /** 当前二级页是否由账户管理页进入（返回时回管理页而非概览） */
    private var detailFromManage: Boolean = false
    private lateinit var manageWrap: LinearLayout
    private lateinit var manageHost: FrameLayout

    /** 当前二级页所属账户 id（一级概览时为 null） */
    private var detailAccountId: String? = null
    private val accounts = mutableListOf<HoldingsAccountStore.Account>()

    // ── 顶部 Tab：持仓 / 信号（2026-10-20 新增「信号」页，聚合做T/解套/选股信号历史）──
    private lateinit var tabBar: LinearLayout
    private lateinit var tabHoldingsTv: TextView
    private lateinit var tabSignalTv: TextView
    private lateinit var signalWrap: LinearLayout
    private lateinit var intradayCard: LinearLayout
    private lateinit var accountToggle: LinearLayout
    private lateinit var tabOverview: TextView
    private lateinit var tabAdd: TextView
    private lateinit var tabManage: TextView
    private var accountTab: String = "overview"
    private var currentTabIsSignal: Boolean = false
    /** 仅展示「信号」页（做T/解套 tab 内联切换用，2026-10-21）。true 时 onCreateView 只建 signalWrap 并直接加载信号。 */
    private var signalOnly: Boolean = false
    /**
     * 内联信号区段过滤（2026-10-21）：
     * - "un"：只展示「解套信号」（解套 tab 内联用，内容精简，不混入做T/选股）
     * - "tt"：只展示「做T信号」（做T tab 内联用）
     * - "all"：全部三段（默认，供独立持仓页信号 tab 复用）
     */
    private var signalFilter: String = "all"
    /** 合并「持仓」页：强制进入指定账户子页（add/manage）并隐藏内部切换条（2026-10-22）。 */
    private var forcedAccountTab: String? = null
    private var hideAccountToggleBar: Boolean = false

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(8), dp(8), dp(8), dp(8))
        }

        // ── 顶部 Tab：持仓 / 信号 ──
        tabBar = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.WHITE)
            setPadding(dp(8), dp(6), dp(8), dp(6))
        }
        tabHoldingsTv = TextView(ctx).apply {
            text = "持仓"; textSize = 13f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#E65100")); setPadding(dp(10), dp(4), dp(10), dp(4))
            isClickable = true; setOnClickListener { showOverview() }
        }
        tabSignalTv = TextView(ctx).apply {
            text = "信号"; textSize = 13f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#9E9E9E")); setPadding(dp(10), dp(4), dp(10), dp(4))
            isClickable = true; setOnClickListener { showSignals() }
        }
        tabBar.addView(tabHoldingsTv)
        tabBar.addView(tabSignalTv)
        root.addView(tabBar)
        // ── 账户概览 / 新增账户 / 账户管理：页内切换条（常驻顶部，做T页隐藏）──
        accountToggle = buildOverviewToolbar()
        // 2026-10-22：合并「持仓」页的新增账户/账户管理 Tab 预选子页并隐藏内部切换条
        forcedAccountTab = arguments?.getString("account_tab")
        hideAccountToggleBar = arguments?.getBoolean("hide_account_toggle", false) ?: false
        if (hideAccountToggleBar) accountToggle.visibility = View.GONE
        root.addView(accountToggle, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { setMargins(dp(8), dp(4), dp(8), dp(2)) })

        // ── 一级：账户概览 ──
        overviewWrap = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        root.addView(overviewWrap, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        overviewTable = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        val hscroll = HorizontalScrollView(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f)
        }
        hscroll.addView(overviewTable)
        val vscroll = ScrollView(ctx).apply { addView(hscroll) }
        overviewWrap.addView(vscroll, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f
        ))

        // ── 二级：账户持仓页（默认隐藏，点账户名内联展开）──
        detailWrap = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
        }
        root.addView(detailWrap, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        detailWrap.addView(LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.parseColor("#FFF3E0"))
            setPadding(dp(6), dp(6), dp(6), dp(6))
            addView(TextView(ctx).apply {
                text = "← 返回"; textSize = 12f; setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#1565C0")); setPadding(dp(6), dp(4), dp(10), dp(4))
                isClickable = true; setOnClickListener { backToOverview() }
            })
            detailTitleTv = TextView(ctx).apply {
                text = "📦 持仓"; textSize = 12.5f; setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#E65100"))
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            }
            addView(detailTitleTv)
        })
        detailWrap.addView(LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(4), dp(2), dp(4), dp(6))
            addView(barButton("📦 持仓管理", "#E65100") { currentDetailFragment()?.openHoldingMenu() })
            addView(barButton("📊 报告", "#1565C0") { currentDetailFragment()?.openReportForAccount() })
            // 账户改名 / 总资金 / 删除统一走独立账户管理页（HoldingsAccountManageFragment）
            addView(barButton("⚙ 账户管理", "#00897B") { openManage(false) })
        })
        detailHost = FrameLayout(ctx).apply { id = View.generateViewId() }
        detailWrap.addView(detailHost, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f
        ))

        // ── 账户管理页（默认隐藏，独立实现 → HoldingsAccountManageFragment）──
        manageWrap = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
        }
        root.addView(manageWrap, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        manageHost = FrameLayout(ctx).apply { id = View.generateViewId() }
        manageWrap.addView(manageHost, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f
        ))

        // ── 日内做T时段统计卡片（做T/全部信号模式可见；由「信号」Tab 进入）──
        intradayCard = buildIntradayStatsCard(ctx)
        root.addView(intradayCard, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ))

        // ── 信号页（默认隐藏，点顶部「信号」Tab 或他页「信号」按钮进入）──
        signalWrap = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
        }
        root.addView(signalWrap, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        // ★ signalOnly 模式：只渲染「信号」页，供做T/解套 tab 内联宿主（2026-10-21）
        signalOnly = arguments?.getBoolean("signal_only", false) ?: false
        signalFilter = arguments?.getString("signal_filter", "all") ?: "all"
        if (signalOnly) {
            // 做T/解套 -> 信号：直接把「账户概览 / 二级持仓 / 账户管理」view 从树中移除（而非仅隐藏），只保留 signalWrap
            root.removeView(overviewWrap)
            root.removeView(detailWrap)
            root.removeView(manageWrap)
            signalWrap.visibility = View.VISIBLE
            intradayCard.visibility = if (signalFilter == "tt" || signalFilter == "all") View.VISIBLE else View.GONE
            accountToggle.visibility = View.GONE
            tabBar.visibility = View.GONE
            return root
        }
        // 2026-10-21：持仓页(模式6)只保留「账户概览」，隐藏顶部「持仓/信号」Tab
        // （信号改由做T/解套 tab 内联切换，二级账户持仓页由账户名点击改为进入账户管理）
        tabBar.visibility = View.GONE

        return root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        if (signalOnly) {
            loadSignals()
        } else {
            // 合并「持仓」页新增账户/账户管理 Tab：直接定位到对应子页（不刷新账户概览）
            val tab = forcedAccountTab
            if (tab != null && tab != "overview") setAccountTab(tab) else refresh()
        }
    }

    /** 账户页顶部页内切换条：账户概览 / ＋ 新增账户 / ⚙ 账户管理（带选中高亮，常驻顶部）。 */
    private fun buildOverviewToolbar(): LinearLayout {
        val ctx = requireContext()
        val bar = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(4), dp(4), dp(4), dp(4))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE; cornerRadius = dp(10).toFloat()
                setColor(Color.parseColor("#EEF1F5"))
            }
        }
        fun mk(t: String): TextView = TextView(ctx).apply {
            text = t; textSize = 13f; setTypeface(null, Typeface.BOLD); gravity = Gravity.CENTER
            setTextColor(Color.parseColor("#37474F"))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { setMargins(dp(2), dp(2), dp(2), dp(2)) }
            isClickable = true
        }
        tabOverview = mk("账户概览"); tabAdd = mk("＋ 新增账户"); tabManage = mk("⚙ 账户管理")
        tabOverview.setOnClickListener { setAccountTab("overview") }
        tabAdd.setOnClickListener { setAccountTab("add") }
        tabManage.setOnClickListener { setAccountTab("manage") }
        bar.addView(tabOverview); bar.addView(tabAdd); bar.addView(tabManage)
        styleAccountTab()
        return bar
    }

    /** 账户页内切换：overview / add / manage 三视图（做T页隐藏此条）。 */
    private fun setAccountTab(tab: String) {
        accountTab = tab
        val overview = tab == "overview"
        val manage = tab == "manage" || tab == "add"
        overviewWrap.visibility = if (overview) View.VISIBLE else View.GONE
        detailWrap.visibility = View.GONE
        signalWrap.visibility = View.GONE
        intradayCard.visibility = View.GONE
        manageWrap.visibility = if (manage) View.VISIBLE else View.GONE
        if (tab == "add") ensureManageHost(true) else if (tab == "manage") ensureManageHost(false)
        styleAccountTab()
    }

    private fun styleAccountTab() {
        fun style(v: TextView, sel: Boolean) {
            v.background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE; cornerRadius = dp(8).toFloat()
                setColor(Color.parseColor(if (sel) "#FFFFFF" else "#00000000"))
                setStroke(dp(1), Color.parseColor(if (sel) "#1565C0" else "#00000000"))
            }
            v.setTextColor(Color.parseColor(if (sel) "#1565C0" else "#37474F"))
        }
        style(tabOverview, accountTab == "overview")
        style(tabAdd, accountTab == "add")
        style(tabManage, accountTab == "manage")
    }

    private fun barButton(text: String, color: String, onClick: () -> Unit): TextView =
        TextView(requireContext()).apply {
            this.text = text; textSize = 10f; setTextColor(Color.parseColor(color))
            gravity = Gravity.CENTER; setPadding(dp(8), dp(5), dp(8), dp(5))
            isClickable = true; setOnClickListener { onClick() }
        }

    private fun currentDetailFragment(): RealHoldingQuantFragment? =
        childFragmentManager.findFragmentByTag(TAG_DETAIL) as? RealHoldingQuantFragment

    // ═══════════════════════════════════════════════════
    // 二级：账户持仓页（内联展开，不再跳转）
    // ═══════════════════════════════════════════════════

    /** 点账户名 → 在当前视图内联展开该账户的持仓页（与「选股 → 持仓」页签同款） */
    fun openAccount(accountId: String, label: String, fromManage: Boolean = false) {
        detailAccountId = accountId
        detailFromManage = fromManage
        detailTitleTv.text = "📦 $label"
        overviewWrap.visibility = View.GONE
        signalWrap.visibility = View.GONE
        intradayCard.visibility = View.GONE
        detailWrap.visibility = View.VISIBLE
        childFragmentManager.findFragmentByTag(TAG_DETAIL)?.let {
            childFragmentManager.beginTransaction().remove(it).commit()
            childFragmentManager.executePendingTransactions()
        }
        detailHost.removeAllViews()
        childFragmentManager.beginTransaction()
            .add(detailHost.id, RealHoldingQuantFragment.newInstance(accountId, label, true), TAG_DETAIL)
            .commit()
    }

    private fun backToOverview() {
        childFragmentManager.findFragmentByTag(TAG_DETAIL)?.let {
            childFragmentManager.beginTransaction().remove(it).commit()
            childFragmentManager.executePendingTransactions()
        }
        detailHost.removeAllViews()
        detailAccountId = null
        detailWrap.visibility = View.GONE
        // 从账户管理页进来的 → 返回管理页；否则回账户概览
        if (detailFromManage) openManage(false) else showOverview()
        detailFromManage = false
    }

    // ═══════════════════════════════════════════════════
    // 账户管理页（独立实现 → HoldingsAccountManageFragment）
    // ═══════════════════════════════════════════════════

    /** 打开账户管理页（autoAdd=true 时直接进入新增账户表单）。由顶部切换条「⚙ 账户管理 / ＋ 新增账户」触发。 */
    private fun openManage(autoAdd: Boolean) {
        setAccountTab(if (autoAdd) "add" else "manage")
    }

    /** 回到一级账户概览（由顶部切换条「账户概览」点击 / 账户详情返回共用） */
    private fun showOverview() {
        setAccountTab("overview")
        currentTabIsSignal = false
        updateTabBar()
        refresh()
    }

    /** 懒加载/刷新账户管理子片段（autoAdd=true 时重建并进入新增账户表单）。 */
    private fun ensureManageHost(autoAdd: Boolean) {
        val existing = childFragmentManager.findFragmentByTag(TAG_MANAGE)
        if (autoAdd || existing == null) {
            existing?.let {
                childFragmentManager.beginTransaction().remove(it).commit()
                childFragmentManager.executePendingTransactions()
            }
            manageHost.removeAllViews()
            childFragmentManager.beginTransaction()
                .add(manageHost.id, HoldingsAccountManageFragment().apply {
                    arguments = Bundle().apply {
                        putBoolean("auto_add", autoAdd)
                    }
                }, TAG_MANAGE)
                .commit()
        }
    }

    // ═══════════════════════════════════════════════════
    // 一级：账户概览
    // ═══════════════════════════════════════════════════

    private fun refresh() {
        lifecycleScope.launch(Dispatchers.IO) {
            val accs = HoldingsAccountStore.load(requireContext())
            val sel = runOne("signal_selection")
            val tt = runOne("signal_ttrade")
            val un = runOne("signal_unwind")
            val db = StockDatabase.getInstance(requireContext())
            val byAccount = accs.map { a ->
                a.label to (a.id to db.realPositionDao().getAllActiveByAccount(a.id))
            }
            // 死猫跳诊断（连跌→弱反弹，本地60日K线；口径同 RealHoldingQuantFragment.detectDeadCat）
            val dcMap = HashMap<String, String>()
            try {
                for ((_, idPos) in byAccount) for (p in idPos.second) {
                    dcMap[p.stockCode] = dcStatus(detectDeadCat(db.dailySnapshotDao().getByCode(p.stockCode, 60)))
                }
            } catch (_: Exception) { }
            withContext(Dispatchers.Main) {
                accounts.clear()
                accounts.addAll(accs)
                buildOverview(overviewTable, byAccount, sel, tt, un, dcMap)
            }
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

    private fun buildOverview(
        container: LinearLayout,
        byAccount: List<Pair<String, Pair<String, List<RealPositionEntity>>>>,
        sel: List<String>, tt: List<String>, un: List<String>,
        dcMap: Map<String, String>
    ) {
        container.removeAllViews()
        val selMap = parseSignals(sel)
        val ttMap = parseSignals(tt)
        val unMap = parseSignals(un)
        container.addView(overviewHeader())
        if (byAccount.isEmpty()) {
            container.addView(TextView(requireContext()).apply {
                text = "（无持仓账户）"; textSize = 12f
                setTextColor(Color.parseColor("#999999")); setPadding(0, 8, 0, 8)
            })
            return
        }
        for ((accLabel, idPos) in byAccount) {
            val (accId, positions) = idPos
            container.addView(accountHeader(accLabel, positions.size, accId))
            if (positions.isEmpty()) {
                container.addView(TextView(requireContext()).apply {
                    text = "（无持仓）"; textSize = 11f
                    setTextColor(Color.parseColor("#999999")); setPadding(8, 4, 8, 8)
                })
                continue
            }
            for (p in positions) {
                val bare = p.stockCode.replace(Regex("^[a-z]{2}"), "")
                val name = if (p.stockName.isNotBlank()) p.stockName else p.stockCode
                val op = opLabel(selMap[bare]?.third ?: "")
                val tag = ttTag(ttMap[bare]?.third ?: "")
                val ttMetrics = ttMap[bare]?.second ?: ""
                val ttCell = if (tag.isNotEmpty()) "$tag\n${ttBuySell(ttMetrics)}" else ""
                val unVal = unLabel(unMap[bare]?.third ?: "")
                // 操作列 = 选股 + 做T(低吸/高抛区间) + 解套 合并
                val opCell = listOfNotNull(
                    op.takeIf { it.isNotEmpty() }?.let { "选:$it" },
                    ttCell.takeIf { it.isNotEmpty() },
                    unVal.takeIf { it.isNotEmpty() }?.let { "套:$it" }
                ).joinToString("\n")
                val params = listOfNotNull(
                    (selMap[bare]?.second?.takeIf { it.isNotBlank() })?.let { "选 ${selParams(it)}" },
                    ttMetrics.takeIf { it.isNotBlank() }?.let { "T ${ttParams(it)}" },
                    (unMap[bare]?.second?.takeIf { it.isNotBlank() })?.let { "套 ${unParams(it)}" }
                ).joinToString("\n")
                val dc = dcMap[p.stockCode] ?: "—"
                container.addView(overviewRow(name, p.stockCode, opCell, dc, params))
            }
        }
    }

    private fun overviewHeader(): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.parseColor("#ECEFF1"))
            setPadding(dp(2), dp(6), dp(2), dp(6))
        }
        listOf("账户(持仓)", "操作", "死猫跳", "参数").forEachIndexed { i, t ->
            val tv = TextView(requireContext()).apply {
                text = t; textSize = 10.5f; setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#333333"))
                layoutParams = LinearLayout.LayoutParams(px(W_DP[i]), LinearLayout.LayoutParams.WRAP_CONTENT)
                if (i == 0) {   // 列头点击 → 账户管理（编辑/删除/新增），内联不跳转
                    isClickable = true
                    setOnClickListener { openManage(false) }
                }
            }
            row.addView(tv)
        }
        return row
    }

    private fun accountHeader(label: String, count: Int, accountId: String): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.parseColor("#FFF3E0")); setPadding(8, 8, 8, 8)
            isClickable = true
            // 2026-10-21：删除二级账户持仓页，点击账户名进入账户管理（账户概览只保留汇总）
            setOnClickListener { openManage(false) }
        }
        row.addView(TextView(requireContext()).apply {
            text = "$label　($count 只) · 点击进入持仓管理"; textSize = 12.5f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#E65100"))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        })
        return row
    }

    private fun overviewRow(name: String, code: String, op: String, dc: String, params: String): LinearLayout {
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
        // 操作 | 死猫跳 | 参数
        listOf(op, dc, params).forEachIndexed { i, t ->
            row.addView(TextView(requireContext()).apply {
                text = t
                textSize = if (i >= 1) 10f else 10.5f
                val color = when (i) {
                    0 -> 0xFF37474F.toInt()                              // 操作
                    1 -> when (t) {                                       // 死猫跳：红=死猫跳(卖出)/绿=底部(持有)/橙=观察/灰=—
                        "死猫跳" -> 0xFFFF5A5A.toInt()
                        "底部" -> 0xFF34C759.toInt()
                        "观察" -> 0xFFFF8A65.toInt()
                        else -> 0xFF8A8F98.toInt()
                    }
                    else -> 0xFF263238.toInt()                           // 参数
                }
                setTextColor(color)
                layoutParams = LinearLayout.LayoutParams(px(W_DP[i + 1]), LinearLayout.LayoutParams.WRAP_CONTENT)
            })
        }
        return row
    }

    private fun dp(v: Int): Int = (resources.displayMetrics.density * 0.5f + v).toInt()
    private fun px(dp: Int): Int = (resources.displayMetrics.density * dp + 0.5f).toInt()

    private suspend fun runOne(usecaseId: String): List<String> = try {
        val res = UseCaseLoader.run(usecaseId, LocalDate.now().toString())
        @Suppress("UNCHECKED_CAST")
        (res.stageOutputs["signal_lines"] as? List<String>) ?: emptyList()
    } catch (e: Exception) {
        listOf("❌ 运行失败: ${e.message?.take(40)}")
    }

    /** 死猫跳诊断（连跌8-9天→弱反弹≤1.5%，本地60日K线；口径同 RealHoldingQuantFragment.detectDeadCat）。 */
    private data class DcResult(val hit: Boolean, val isBottom: Boolean, val newLow20: Boolean)

    private fun detectDeadCat(snaps: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>): DcResult {
        val bars = snaps.sortedBy { it.date }
        if (bars.size < 40) return DcResult(false, false, false)
        val n = bars.size
        val vol = { i: Int -> bars[i].volume.toDouble() }
        var best: DcResult? = null
        var i = 9
        while (i < n) {
            val caseB = (0..8).all { j -> bars[i - j].close < bars[i - j - 1].close }
            val avgVol = if (i >= 20) (i - 20 until i).sumOf { vol(it) } / 20.0 else 0.0
            val caseA = !caseB && (0 until 8).all { j -> bars[i - j].close < bars[i - j - 1].close }
                    && avgVol > 0 && vol(i) < 0.7 * avgVol
            if (!caseA && !caseB) { i++; continue }
            var rebI: Int? = null
            for (j in (i + 1) until minOf(i + 1 + 10, n)) {
                if (bars[j].close > bars[j - 1].close) { rebI = j; break }
            }
            if (rebI == null) { i++; continue }
            val rebGain = (bars[rebI].close - bars[rebI - 1].close) / bars[rebI - 1].close
            if (!(rebGain > 0 && rebGain <= 0.015)) { i = rebI; continue }
            val loRange = maxOf(0, i - 9)..i
            val priorLow = loRange.minOf { bars[it].close }
            val brokeLow = (rebI + 1 until n).any { bars[it].close < priorLow }
            val daysSince = n - 1 - rebI
            best = DcResult(hit = true, isBottom = !brokeLow && daysSince >= 20, newLow20 = brokeLow)
            i = rebI
        }
        return best ?: DcResult(false, false, false)
    }

    /** 死猫跳诊断 → 账户表「死猫跳」列短状态（与个股一一对应）。 */
    private fun dcStatus(dc: DcResult): String = when {
        !dc.hit -> "—"
        dc.isBottom -> "底部"
        dc.newLow20 -> "死猫跳"
        else -> "观察"
    }

    // ═══════════════════════════════════════════════════
    // 信号页（2026-10-20 新增）：聚合 做T / 解套 / 选股 信号历史，卡片化分组展示
    // ═══════════════════════════════════════════════════

    private data class SigCard(
        val accent: String, val title: String, val time: String,
        val chip: String, val line2: String, val line3: String, val onClick: () -> Unit
    )

    /** 单条信号历史记录（按日期框落盘）。 */
    private data class SigEntry(val type: String, val text: String)
    /** 单日信号框（含当日大盘涨跌 + 每条命中结果，由 IO 协程预计算）。 */
    private data class DaySignals(val date: String, val indexRet: Double?, val items: List<SigItem>)
    private data class SigItem(val entry: SigEntry, val ok: Boolean?, val pct: Double?)

    /** 切到「信号」Tab：聚合展示做T/解套/选股信号历史（卡片化、分组、带成功率）。 */
    fun showSignals() {
        if (!::signalWrap.isInitialized) { currentTabIsSignal = true; return }
        overviewWrap.visibility = View.GONE
        detailWrap.visibility = View.GONE
        manageWrap.visibility = View.GONE
        signalWrap.visibility = View.VISIBLE
        currentTabIsSignal = true
        intradayCard.visibility = if (signalFilter == "tt" || signalFilter == "all") View.VISIBLE else View.GONE
        updateTabBar()
        loadSignals()
    }

    private fun updateTabBar() {
        tabHoldingsTv.setTextColor(Color.parseColor(if (!currentTabIsSignal) "#E65100" else "#9E9E9E"))
        tabSignalTv.setTextColor(Color.parseColor(if (currentTabIsSignal) "#E65100" else "#9E9E9E"))
    }

    private fun loadSignals() {
        lifecycleScope.launch(Dispatchers.IO) {
            val tt = if (signalFilter == "un") emptyList<String>() else runOne("signal_ttrade")
            val un = if (signalFilter == "tt") emptyList<String>() else runOne("signal_unwind")
            val sel = if (signalFilter == "all") runOne("signal_selection") else emptyList()
            // 2026-10-22：每次刷新都把当日信号落盘，按「日期框」分组留存（便于统计每日正确率 + 对比大盘）
            val today = java.time.LocalDate.now().toString()
            persistSignalDay(today, tt, un, sel)
            val history = loadSignalHistory()
            // 命中结果需在 IO 协程内用本地K线预计算（getByCode 为 suspend）
            val days = history.map { (date, entries) ->
                val idx = indexReturnOn(date)
                val items = entries.map { e -> val (ok, pct) = signalOutcome(e.text, date); SigItem(e, ok, pct) }
                DaySignals(date, idx, items)
            }
            withContext(Dispatchers.Main) {
                if (!isAdded) return@withContext
                buildSignalView(signalWrap, days)
            }
        }
    }

    /** 取本地日K中「推荐日(tradeDate)至今」的最高价（用于发出至今增益，替换缺失的 peakPriceAfter）。 */
    private suspend fun peakAfter(db: StockDatabase, code: String, tradeDate: String): Double {
        return try {
            val snaps = db.dailySnapshotDao().getByCode(code, 250)
            snaps.filter { it.date >= tradeDate }.maxOfOrNull { it.high } ?: 0.0
        } catch (_: Exception) { 0.0 }
    }

    private fun buildSignalView(container: LinearLayout, days: List<DaySignals>) {
        container.removeAllViews()
        val ctx = requireContext()
        val scroll = ScrollView(ctx)
        val col = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(8), dp(8), dp(8), dp(8)) }
        scroll.addView(col)
        if (days.isEmpty()) {
            col.addView(TextView(ctx).apply {
                text = "（暂无信号记录，刷新后会按日期框留存）"; textSize = 11f
                setTextColor(Color.parseColor("#999999")); setPadding(dp(14), dp(8), dp(4), dp(10))
            })
        }
        for (day in days) {
            col.addView(dateBox(ctx, day))
        }
        container.addView(scroll)
    }

    /** 单日信号框：顶部日期 + 大盘涨跌% + 折叠/展开；下按 做T/解套/选股 三组。 */
    private fun dateBox(ctx: Context, day: DaySignals): LinearLayout {
        val date = day.date
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(8), dp(8), dp(8), dp(8))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE; cornerRadius = dp(12).toFloat()
                setColor(Color.parseColor("#F7F8FA")); setStroke(dp(1), Color.parseColor("#D0D7DE"))
            }
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { setMargins(0, dp(6), 0, dp(6)) }
        }
        val idxRet = day.indexRet
        var expanded = true
        val indicator = TextView(ctx).apply {
            text = "▾"; textSize = 14f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#1F2A37")); setPadding(dp(2), 0, dp(4), 0)
        }
        val header = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPadding(dp(2), dp(2), dp(2), dp(4)) }
        header.addView(TextView(ctx).apply {
            text = date; textSize = 13f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#1F2A37"))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        })
        if (idxRet != null) {
            val up = idxRet >= 0
            header.addView(TextView(ctx).apply {
                text = "大盘 %s%.2f%%".format(if (up) "+" else "", idxRet)
                textSize = 11.5f; setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor(if (up) "#C62828" else "#1B7A3D")); setPadding(dp(6), 0, dp(2), 0)
            })
        } else {
            header.addView(TextView(ctx).apply {
                text = "大盘 —"; textSize = 11f; setTextColor(Color.parseColor("#9E9E9E")); setPadding(dp(6), 0, dp(2), 0)
            })
        }
        header.addView(indicator)
        header.isClickable = true
        box.addView(header)
        val content = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        box.addView(content)
        val ttL = day.items.filter { it.entry.type == "tt" }
        val unL = day.items.filter { it.entry.type == "un" }
        val selL = day.items.filter { it.entry.type == "sel" }
        if (ttL.isNotEmpty()) signalGroup(content, "做T信号", "#6A1B9A", "${ttL.size} 条", ttL.map { lineCardWithOutcome(it, "#6A1B9A") })
        if (unL.isNotEmpty()) signalGroup(content, "解套信号", "#00838F", "${unL.size} 条", unL.map { lineCardWithOutcome(it, "#00838F") })
        if (selL.isNotEmpty()) signalGroup(content, "选股信号", "#E65100", "${selL.size} 条", selL.map { selLineCard(it.entry, "#E65100") })
        header.setOnClickListener {
            expanded = !expanded
            content.visibility = if (expanded) View.VISIBLE else View.GONE
            indicator.text = if (expanded) "▾" else "▸"
        }
        return box
    }

    /** 做T/解套 文本行卡片：原文 + 命中结果（对比次日本地K线，无数据则待回测）。 */
    private fun lineCardWithOutcome(item: SigItem, accent: String): LinearLayout {
        val entry = item.entry
        val ok = item.ok; val pct = item.pct
        val ctx = requireContext()
        val card = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(8), dp(10), dp(8))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE; cornerRadius = dp(10).toFloat()
                setColor(Color.parseColor("#FFFFFF")); setStroke(dp(2), Color.parseColor(accent))
            }
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { setMargins(0, dp(4), 0, dp(4)) }
            isClickable = true
            setOnClickListener { AlertDialog.Builder(ctx).setTitle("信号明细").setMessage(entry.text).setPositiveButton("关闭", null).show() }
        }
        card.addView(TextView(ctx).apply { this.text = entry.text; textSize = 11f; setTextColor(Color.parseColor("#37474F")); setPadding(dp(2), dp(2), dp(2), dp(2)) })
        val note = if (ok != null && pct != null)
            if (ok) "✅ 命中 %+.2f%%".format(pct) else "❌ 未中 %+.2f%%".format(pct)
        else "（暂无本地K线，待回测）"
        card.addView(TextView(ctx).apply {
            this.text = note; textSize = 10.5f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor(if (ok == true) "#2E7D32" else if (ok == false) "#C62828" else "#9E9E9E"))
            setPadding(dp(2), dp(2), dp(2), dp(2))
        })
        return card
    }

    /** 选股信号文本卡片（原文展示，点击看详情）。 */
    private fun selLineCard(entry: SigEntry, accent: String): LinearLayout {
        val ctx = requireContext()
        val card = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(10), dp(8), dp(10), dp(8))
            background = GradientDrawable().apply { shape = GradientDrawable.RECTANGLE; cornerRadius = dp(10).toFloat(); setColor(Color.parseColor("#FFFFFF")); setStroke(dp(2), Color.parseColor(accent)) }
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { setMargins(0, dp(4), 0, dp(4)) }
            isClickable = true
            setOnClickListener { AlertDialog.Builder(ctx).setTitle("信号明细").setMessage(entry.text).setPositiveButton("关闭", null).show() }
            addView(TextView(ctx).apply { this.text = entry.text; textSize = 11f; setTextColor(Color.parseColor("#37474F")); setPadding(dp(2), dp(2), dp(2), dp(2)) })
        }
        return card
    }

    // ═══════════════════════════════════════════════════
    // 信号历史留存（按日期框：filesDir/signal_history/YYYY-MM-DD.json）
    // ═══════════════════════════════════════════════════
    private fun signalHistoryDir(): File {
        val d = File(requireContext().filesDir, "signal_history"); d.mkdirs(); return d
    }

    private fun persistSignalDay(date: String, tt: List<String>, un: List<String>, sel: List<String>) {
        try {
            val f = File(signalHistoryDir(), "$date.json")
            val list = if (f.exists()) {
                val arr = org.json.JSONArray(f.readText()); val out = mutableListOf<SigEntry>()
                for (i in 0 until arr.length()) { val o = arr.getJSONObject(i); out.add(SigEntry(o.getString("type"), o.getString("text"))) }
                out
            } else mutableListOf()
            val seen = list.map { it.type + "|" + it.text }.toMutableSet()
            fun add(type: String, lines: List<String>) { for (t in lines) { if (seen.add(type + "|" + t)) list.add(SigEntry(type, t)) } }
            add("tt", tt); add("un", un); add("sel", sel)
            val arr = org.json.JSONArray()
            for (e in list) { val o = org.json.JSONObject(); o.put("type", e.type); o.put("text", e.text); arr.put(o) }
            f.writeText(arr.toString())
        } catch (_: Exception) {}
    }

    private fun loadSignalHistory(): List<Pair<String, List<SigEntry>>> {
        val dir = signalHistoryDir()
        val files = dir.listFiles { _, n -> n.endsWith(".json") } ?: return emptyList()
        val out = mutableListOf<Pair<String, List<SigEntry>>>()
        for (fl in files.sortedByDescending { it.name }) {
            val date = fl.name.removeSuffix(".json")
            try {
                val arr = org.json.JSONArray(fl.readText()); val list = mutableListOf<SigEntry>()
                for (i in 0 until arr.length()) { val o = arr.getJSONObject(i); list.add(SigEntry(o.getString("type"), o.getString("text"))) }
                if (list.isNotEmpty()) out.add(date to list)
            } catch (_: Exception) {}
        }
        return out
    }

    /** 命中判定：正T→次日涨为命中；反T→次日跌为命中。无本地K线返回 (null,null)。 */
    private suspend fun signalOutcome(text: String, date: String): Pair<Boolean?, Double?> {
        // 代码可能以 (sh603236) / (sz300750) / (603236) 形式出现（_full_code 已带市场前缀），需兼容
        val m = Regex("\\((?:sh|sz|bj)?(\\d{6})\\)", RegexOption.IGNORE_CASE).find(text) ?: return null to null
        val digits = m.groupValues[1]
        val code = when (digits.firstOrNull()) {
            '6' -> "sh$digits"; '8', '4' -> "bj$digits"; else -> "sz$digits"
        }
        val reverse = text.contains("反T")
        val db = try { StockDatabase.getInstance(requireContext()) } catch (_: Exception) { return null to null }
        val snaps = try { db.dailySnapshotDao().getByCode(code, 250) } catch (_: Exception) { emptyList() }
        if (snaps.isEmpty()) return null to null
        val sorted = snaps.sortedBy { it.date }
        val onIdx = sorted.indexOfFirst { it.date >= date }
        if (onIdx < 0 || onIdx + 1 >= sorted.size) return null to null
        val onC = sorted[onIdx].close; val nextC = sorted[onIdx + 1].close
        if (onC <= 0) return null to null
        val pct = (nextC - onC) / onC * 100
        return (if (reverse) pct < 0 else pct > 0) to pct
    }

    /** 当日上证涨跌%，用于日期框「对比大盘」。无本地K线返回 null。 */
    private suspend fun indexReturnOn(date: String): Double? {
        val db = try { StockDatabase.getInstance(requireContext()) } catch (_: Exception) { return null }
        val snaps = try { db.dailySnapshotDao().getByCode("sh000001", 250) } catch (_: Exception) { return null }
        if (snaps.isEmpty()) return null
        val sorted = snaps.sortedBy { it.date }
        val idx = sorted.indexOfFirst { it.date >= date }
        if (idx < 1) return null
        val c = sorted[idx].close; val pc = sorted[idx - 1].close
        if (pc <= 0) return null
        return (c - pc) / pc * 100
    }

    /** 文本行卡片（做T/解套 pipeline 的纯文本信号行；点击查看完整内容）。 */
    private fun lineCard(text: String, accent: String): LinearLayout {
        val ctx = requireContext()
        val card = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(8), dp(10), dp(8))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE; cornerRadius = dp(10).toFloat()
                setColor(Color.parseColor("#FFFFFF")); setStroke(dp(2), Color.parseColor(accent))
            }
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { setMargins(0, dp(4), 0, dp(4)) }
            isClickable = true
            setOnClickListener {
                AlertDialog.Builder(ctx).setTitle("信号明细").setMessage(text).setPositiveButton("关闭", null).show()
            }
        }
        card.addView(TextView(ctx).apply {
            this.text = text; textSize = 11f; setTextColor(Color.parseColor("#37474F"))
            setPadding(dp(2), dp(2), dp(2), dp(2))
        })
        return card
    }

    /** 分组头（左侧色条 + 标题 + 右侧成功率），下接卡片或「暂无」提示。 */
    private fun signalGroup(parent: LinearLayout, title: String, accent: String, rateText: String?, cards: List<View>) {
        val ctx = requireContext()
        val header = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(4), dp(10), dp(4), dp(2))
        }
        header.addView(View(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(dp(4), dp(18))
            background = GradientDrawable().apply { setColor(Color.parseColor(accent)) }
        })
        header.addView(TextView(ctx).apply {
            text = title; textSize = 13.5f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor(accent))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            setPadding(dp(6), 0, 0, 0)
        })
        if (rateText != null) header.addView(TextView(ctx).apply {
            text = rateText; textSize = 11f; setTextColor(Color.parseColor("#2E7D32")); setPadding(dp(6), 0, dp(6), 0)
        })
        parent.addView(header)
        if (cards.isEmpty()) {
            parent.addView(TextView(ctx).apply {
                text = "（暂无记录）"; textSize = 11f; setTextColor(Color.parseColor("#999999"))
                setPadding(dp(14), dp(4), dp(4), dp(10))
            })
        } else {
            cards.forEach { parent.addView(it) }
        }
    }

    /** 单张信号卡片：圆角白底 + 左边色条思想用顶部标题色 + 点击查看详情。 */
    private fun signalCard(d: SigCard): LinearLayout {
        val ctx = requireContext()
        val card = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(8), dp(10), dp(8))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(10).toFloat()
                setColor(Color.parseColor("#FFFFFF"))
                setStroke(dp(1), Color.parseColor("#E0E0E0"))
            }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { setMargins(0, dp(4), 0, dp(4)) }
            isClickable = true; setOnClickListener { d.onClick() }
        }
        card.addView(LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            addView(TextView(ctx).apply {
                text = d.title; textSize = 12.5f; setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#212121"))
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            })
            addView(TextView(ctx).apply { text = d.time; textSize = 10f; setTextColor(Color.parseColor("#90A4AE")) })
        })
        card.addView(LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPadding(0, dp(4), 0, 0)
            addView(TextView(ctx).apply {
                text = d.chip; textSize = 10f; setTextColor(Color.WHITE)
                background = GradientDrawable().apply {
                    shape = GradientDrawable.RECTANGLE; cornerRadius = dp(6).toFloat()
                    setColor(Color.parseColor(d.accent))
                }
                setPadding(dp(6), dp(2), dp(6), dp(2))
            })
            addView(TextView(ctx).apply {
                text = d.line2; textSize = 11f; setTextColor(Color.parseColor("#37474F"))
                setPadding(dp(8), 0, 0, 0)
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            })
        })
        card.addView(TextView(ctx).apply {
            text = d.line3; textSize = 10.5f; setTextColor(Color.parseColor("#607D8B")); setPadding(0, dp(3), 0, 0)
        })
        return card
    }

    private fun showTtDetail(r: TTradeRecommendationEntity, peak: Double = 0.0, snaps: List<DailySnapshotEntity> = emptyList()) {
        val ctx = requireContext()
        val curPx = snaps.lastOrNull()?.close ?: r.suggestedPrice
        val hiPx = snaps.maxOfOrNull { it.high } ?: curPx
        val loPx = snaps.minOfOrNull { it.low } ?: curPx
        val p = if (peak > 0) peak else r.peakPriceAfter
        val sb = StringBuilder()
        sb.append("时间: ${fmtTs(r.createdAt)}\n")
        sb.append("标的: ${r.stockName} (${r.stockCode})\n")
        sb.append("方向: ${sigLong(r.signalType)}\n")
        sb.append("推荐价: ${"%.2f".format(r.suggestedPrice)}\n")
        sb.append("目标价: ${"%.2f".format(r.targetPrice)}\n")
        if (p > 0 && r.suggestedPrice > 0) {
            val g = (p - r.suggestedPrice) / r.suggestedPrice * 100
            sb.append("发出至今最高: ${"%.2f".format(p)}（涨幅%+.2f%%）\n".format(g))
        }
        sb.append("建议量: ${r.quantity} 股\n")
        sb.append("预期收益: +%.2f%%\n".format(kotlin.math.abs(r.expectedProfitPct)))
        sb.append("现价: ${"%.2f".format(curPx)}\n")
        sb.append("最高: ${"%.2f".format(hiPx)}\n")
        sb.append("最低: ${"%.2f".format(loPx)}\n")
        sb.append("主力: ${if (r.reason.contains("机构") || r.reason.contains("主力")) "（见原因行）" else "—"}\n")
        sb.append("套牢(区间位置): ${r.rangePos?.let { "%.0f%%".format(it) } ?: "—"}\n")
        sb.append("状态: ${r.status}\n")
        r.rangePos?.let { sb.append("区间位置: ${"%.0f".format(it)}%\n") }
        AlertDialog.Builder(ctx).setTitle("信号详情").setMessage(sb.toString()).setPositiveButton("关闭", null).show()
    }

    private fun showUnDetail(r: TUnwindRecordEntity) {
        val ctx = requireContext()
        val sb = StringBuilder()
        sb.append("时间: ${fmtTs(r.createdAt)}\n")
        sb.append("标的: ${r.stockName} (${r.stockCode})\n")
        sb.append("动作: ${unwindActionLabel(r.action)}\n")
        sb.append("信号价: ${"%.2f".format(r.price)}\n")
        sb.append("配对价: ${"%.2f".format(r.pairedPrice)}\n")
        if (r.profitPct.isFinite()) sb.append("计划收益: ${"%.2f".format(r.profitPct)}%\n")
        sb.append("数量: ${r.quantity} 股\n")
        sb.append("状态: ${r.status}\n")
        sb.append("周期: ${r.periodType}\n")
        sb.append("来源: ${r.source}\n")
        AlertDialog.Builder(ctx).setTitle("解套信号详情").setMessage(sb.toString()).setPositiveButton("关闭", null).show()
    }

    private fun showSelDetail(nm: String, bare: String, metrics: String, verdict: String) {
        val ctx = requireContext()
        AlertDialog.Builder(ctx).setTitle("$nm($bare) · 选股信号")
            .setMessage("参数: $metrics\n\n结论: $verdict")
            .setPositiveButton("关闭", null).show()
    }

    private fun fmtTs(ts: Long): String = SimpleDateFormat("yyyy-MM-dd HH:mm").format(java.util.Date(ts))

    private fun sigShort(t: String): String = when (t) {
        "T_BUY", "T_SELL" -> "正T"; "RT_SELL", "RT_BUY" -> "反T"; else -> t
    }
    private fun sigLong(t: String): String = when (t) {
        "T_BUY" -> "正T买"; "T_SELL" -> "正T卖"; "RT_SELL" -> "反T卖"; "RT_BUY" -> "反T买回"; else -> t
    }
    // ═══════════════════════════════════════════════════
    // 日内做T时段统计（镜像 smalltools/_t_intraday_stats.py；APK 端直接拉新浪 5 分钟K 本地算）
    // 说明：免费源仅近 ~7 交易日 5 分钟K，统计"近一周日内节奏"，非长年规律。
    // ═══════════════════════════════════════════════════

    private val BUCKET_LABELS = listOf(
        "09:30-10:00", "10:00-10:30", "10:30-11:00", "11:00-11:30",
        "13:00-13:30", "13:30-14:00", "14:00-14:30", "14:30-15:00"
    )

    private val intradayOk by lazy {
        OkHttpClient.Builder()
            .connectTimeout(8, TimeUnit.SECONDS)
            .readTimeout(15, TimeUnit.SECONDS)
            .build()
    }

    private data class M5Bar(val day: String, val open: Double, val high: Double, val low: Double, val close: Double)
    private data class IntradayStats(
        val total: Int, val lowC: List<Int>, val highC: List<Int>,
        val recDays: Int, val avgRec: Double?, val tailDown: Int,
        val maxLow: Int, val maxHigh: Int, val recover: Double
    )

    /** 顶部「日内做T时段统计」卡片：输入代码→拉 5 分钟K→本地算分布→条形可视化。 */
    private fun buildIntradayStatsCard(ctx: Context): LinearLayout {
        val card = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(8), dp(10), dp(8))
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE; cornerRadius = dp(12).toFloat()
                setColor(Color.parseColor("#EAF2FB")); setStroke(dp(1), Color.parseColor("#BBDEFB"))
            }
            layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { setMargins(0, dp(6), 0, dp(6)) }
            visibility = View.GONE
        }
        card.addView(TextView(ctx).apply {
            text = "🕒 日内做T时段统计（近 ~7 交易日 5 分钟K）"; textSize = 12.5f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#0D47A1")); setPadding(0, 0, 0, dp(4))
        })
        val row = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        val input = EditText(ctx).apply {
            hint = "股票代码 如 sh603236"; textSize = 13f
            inputType = InputType.TYPE_CLASS_TEXT
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            minHeight = dp(36)
        }
        val btn = TextView(ctx).apply {
            text = "统计"; textSize = 13f; setTypeface(null, Typeface.BOLD); gravity = Gravity.CENTER
            setTextColor(Color.WHITE); setPadding(dp(16), dp(6), dp(16), dp(6))
            background = GradientDrawable().apply { shape = GradientDrawable.RECTANGLE; cornerRadius = dp(8).toFloat(); setColor(Color.parseColor("#1565C0")) }
            isClickable = true
        }
        row.addView(input); row.addView(btn)
        card.addView(row)
        val result = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL; setPadding(0, dp(6), 0, 0) }
        card.addView(result)
        btn.setOnClickListener {
            val code = input.text.toString().trim()
            result.removeAllViews()
            if (code.isEmpty()) { result.addView(txtLine(ctx, "请输入股票代码", "#C62828")); return@setOnClickListener }
            result.addView(txtLine(ctx, "拉取 5 分钟K 中…", "#1565C0"))
            lifecycleScope.launch(Dispatchers.IO) {
                try {
                    val bars = fetchM5Sina(code, 320)
                    if (bars.isEmpty()) {
                        withContext(Dispatchers.Main) { result.removeAllViews(); result.addView(txtLine(ctx, "取不到 $code 的 5 分钟K（网络或接口不可用）", "#C62828")) }
                        return@launch
                    }
                    val stats = computeIntradayStats(bars, 0.5)
                    withContext(Dispatchers.Main) { renderIntradayStats(result, stats) }
                } catch (e: Exception) {
                    withContext(Dispatchers.Main) { result.removeAllViews(); result.addView(txtLine(ctx, "统计失败：${e.message}", "#C62828")) }
                }
            }
        }
        return card
    }

    private fun txtLine(ctx: Context, t: String, color: String = "#333333"): TextView =
        TextView(ctx).apply { text = t; textSize = 12f; setTextColor(Color.parseColor(color)); setPadding(0, dp(2), 0, dp(2)) }

    private suspend fun fetchM5Sina(code: String, n: Int): List<M5Bar> = withContext(Dispatchers.IO) {
        val c = if (Regex("^\\d{6}$").matches(code)) (if (code.startsWith("6")) "sh$code" else "sz$code") else code
        val url = "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketDataService.getKLineData?symbol=$c&scale=5&ma=5&datalen=$n"
        val req = Request.Builder().url(url)
            .addHeader("Referer", "https://finance.sina.com.cn")
            .addHeader("User-Agent", "Mozilla/5.0")
            .build()
        val resp = intradayOk.newCall(req).execute()
        val body = resp.body?.string() ?: return@withContext emptyList()
        val start = body.indexOf('[').coerceAtLeast(0)
        val end = body.lastIndexOf(']') + 1
        if (start >= end) return@withContext emptyList()
        val arr = JSONArray(body.substring(start, end))
        val out = mutableListOf<M5Bar>()
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            val day = o.optString("day")
            out.add(M5Bar(day, o.optDouble("open"), o.optDouble("high"), o.optDouble("low"), o.optDouble("close")))
        }
        out
    }

    private fun computeIntradayStats(bars: List<M5Bar>, recover: Double): IntradayStats {
        val days = bars.groupBy { it.day.split(" ").first() }.toSortedMap()
        val lowC = IntArray(8); val highC = IntArray(8)
        val recs = mutableListOf<Int>(); var recDays = 0; var tailDown = 0
        for ((_, dbars) in days) {
            if (dbars.size < 2) continue
            var lowIdx = 0; for (i in 1 until dbars.size) if (dbars[i].low < dbars[lowIdx].low) lowIdx = i
            var highIdx = 0; for (i in 1 until dbars.size) if (dbars[i].high > dbars[highIdx].high) highIdx = i
            val (lh, lm) = hm(dbars[lowIdx].day); val (hh, hm2) = hm(dbars[highIdx].day)
            val lb = bucketOf(lh, lm); val hb = bucketOf(hh, hm2)
            if (lb >= 0) lowC[lb]++
            if (hb >= 0) highC[hb]++
            val priorHigh = dbars.subList(0, lowIdx + 1).maxOf { it.high }
            val target = dbars[lowIdx].low + recover * (priorHigh - dbars[lowIdx].low)
            var recMin: Int? = null
            for (j in (lowIdx + 1) until dbars.size) {
                if (dbars[j].close >= target) { recMin = (j - lowIdx) * 5; break }
            }
            if (recMin != null) { recs.add(recMin); recDays++ }
            if (lb == 7 && recMin == null) tailDown++
        }
        val total = days.size
        val avgRec = if (recs.isNotEmpty()) recs.average() else null
        val maxLow = lowC.idxMax(); val maxHigh = highC.idxMax()
        return IntradayStats(total, lowC.toList(), highC.toList(), recDays, avgRec, tailDown, maxLow, maxHigh, recover)
    }

    private fun renderIntradayStats(container: LinearLayout, s: IntradayStats) {
        val ctx = container.context
        container.removeAllViews()
        container.addView(txtLine(ctx, "样本：${s.total} 个交易日（5 分钟K）；回收=从最低点收回跌前~低点跌幅的 ${(s.recover * 100).toInt()}%", "#555555"))
        val maxLow = s.lowC.maxOrNull() ?: 1
        val maxHigh = s.highC.maxOrNull() ?: 1
        container.addView(txtLine(ctx, "【每日低点 时段分布】", "#6A1B9A"))
        BUCKET_LABELS.forEachIndexed { i, label -> container.addView(barRow(ctx, label, s.lowC[i], maxLow, "#6A1B9A")) }
        container.addView(txtLine(ctx, "【每日高点 时段分布】", "#00838F"))
        BUCKET_LABELS.forEachIndexed { i, label -> container.addView(barRow(ctx, label, s.highC[i], maxHigh, "#00838F")) }
        container.addView(txtLine(ctx, "【低点回收】", "#E65100"))
        if (s.avgRec != null) {
            container.addView(txtLine(ctx, "同日内回收率：${s.recDays}/${s.total} = ${(s.recDays * 100.0 / s.total).toInt()}%"))
            container.addView(txtLine(ctx, "平均回收时长：${s.avgRec.toInt()} 分钟"))
        } else {
            container.addView(txtLine(ctx, "样本内无一日在收盘前收回"))
        }
        if (s.tailDown > 0) container.addView(txtLine(ctx, "⚠ 尾盘(14:30-15:00)出低点且当日未回收：${s.tailDown}/${s.total} 天", "#C62828"))
        container.addView(txtLine(ctx, "【做T时段建议】", "#0D47A1"))
        val ll = BUCKET_LABELS[s.maxLow]; val hl = BUCKET_LABELS[s.maxHigh]
        if (s.lowC[s.maxLow] >= (s.total * 0.3).toInt().coerceAtLeast(2)) container.addView(txtLine(ctx, "· 低点最集中在 $ll → 该时段附近逢低「正T」买入胜率更高"))
        if (s.highC[s.maxHigh] >= (s.total * 0.3).toInt().coerceAtLeast(2)) container.addView(txtLine(ctx, "· 高点最集中在 $hl → 该时段附近逢高「反T」卖出/减仓，尾盘接回"))
        if (s.avgRec != null && s.avgRec <= 60) container.addView(txtLine(ctx, "· 低点后平均 ${s.avgRec.toInt()} 分钟即收回 → 适合「日内正T」（低点买、同日内高点卖）"))
        else if (s.avgRec != null) container.addView(txtLine(ctx, "· 低点后平均 ${s.avgRec.toInt()} 分钟才收回 → 偏「隔日/尾盘」节奏，正T 不宜日内恋战"))
        if (s.tailDown >= (s.total * 0.3).toInt().coerceAtLeast(2)) container.addView(txtLine(ctx, "· 常尾盘跳水 → 尾盘避免追高，14:30 后找低点接回"))
    }

    private fun barRow(ctx: Context, label: String, count: Int, max: Int, color: String): LinearLayout {
        val row = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPadding(0, dp(2), 0, dp(2)) }
        row.addView(TextView(ctx).apply { text = label; textSize = 11f; setTextColor(Color.parseColor("#333333")); layoutParams = LinearLayout.LayoutParams(dp(78), ViewGroup.LayoutParams.WRAP_CONTENT) })
        val track = LinearLayout(ctx)
        track.layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        val w = if (max > 0) (count.toFloat() / max * 160).toInt() else 0
        track.addView(View(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(w, dp(12))
            setBackgroundColor(Color.parseColor(color))
        })
        row.addView(track)
        row.addView(TextView(ctx).apply { text = "$count"; textSize = 11f; setTextColor(Color.parseColor("#333333")); setPadding(dp(4), 0, dp(8), 0) })
        return row
    }

    private fun hm(s: String): Pair<Int, Int> {
        val t = s.split(" ")[1]
        val (h, m) = t.split(":")
        return h.toInt() to m.toInt()
    }

    private fun bucketOf(h: Int, m: Int): Int {
        if (h < 9 || (h == 9 && m < 30) || h > 15 || (h == 15 && m > 0)) return -1
        val idx = if (h < 11 || (h == 11 && m < 30)) {
            ((h - 9) * 60 + m - 30) / 30
        } else {
            4 + ((h - 13) * 60 + m) / 30
        }
        return idx.coerceAtMost(7)
    }

    private fun IntArray.idxMax(): Int {
        var m = 0
        for (i in 1..lastIndex) if (this[i] > this[m]) m = i
        return m
    }

    private fun unwindActionLabel(a: String): String = when (a) {
        "TT" -> "做T降本"; "REDUCE" -> "反弹减仓"; "ADD" -> "加仓匀成本"; "HOLD" -> "继续持有"; else -> a
    }
}
