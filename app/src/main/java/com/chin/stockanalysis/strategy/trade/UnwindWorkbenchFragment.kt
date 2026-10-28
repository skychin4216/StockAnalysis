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
 * 账户工作台（2026-10-12 重组，原「信号」）。
 * 单视图「账户概览」：按四个持仓账户（apk 精选 / pc 精选 / ID1 / ID2）分组，每只持仓一行。
 * 列（固定列宽，外层横向滚动）：账户(持仓) | 操作 | 做T | 解套 | 参数。
 *   - 操作/做T/解套 只放「动作短标签」：低吸 / 正T·反T+买~卖 / 做T·反弹减仓；
 *   - 参数 列统一收纳数值：选股(MA20/MA60/BIAS/量比/主力) + 做T(VWAP/BOLL/量比/ATR/J)
 *     + 解套(套牢%/成本/现价)；无明确信号则对应列留空，但参数仍显示（供参考）。
 * 选股信号原文已并入「操作」；做T/解套 各自有独立圆形页。
 */
class UnwindWorkbenchFragment : Fragment(), WorkbenchRefreshable {
    override fun refreshWorkbench() = refresh()

    // 固定列宽(dp)，总和 > 屏宽 → 横向滚动
    // 解套 tab 列：账户(持仓) | 操作 | 持仓 | 成本 | 现价 | 盈亏% | 振幅% | 参数 | 备注
    // （解套操作=加仓摊低｜反弹减仓，合并进「操作」；死猫跳仅在账户 tab 展示，本 tab 移除）
    private val W_DP = intArrayOf(72, 108, 34, 96, 40, 38, 72, 380, 340)
    private val HEAD_COLS = listOf("账户(持仓)", "操作", "持仓", "成本", "盈亏%", "振幅%", "适宜度", "参数", "备注")

    private lateinit var overviewTable: LinearLayout
    private lateinit var tableHost: FrameLayout
    private lateinit var signalHost: FrameLayout

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val ctx = requireContext()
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
        // 2026-10-22：合并「持仓」页的「账户概览」Tab 复用本 Fragment 的解套操作表，
        // 通过 hide_toggle 隐藏内部 [解套操作|信号] 切换条（只保留操作表，避免与合并页 Tab 重复）。
        val hideToggle = arguments?.getBoolean("hide_toggle", false) ?: false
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
            for ((_, positions) in byAccount) {
                for (p in positions) {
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
            for ((_, positions) in byAccount) {
                for (p in positions) {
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
                for ((_, positions) in byAccount) for (p in positions) add(p.stockCode)
            }.distinct()
            com.chin.stockanalysis.strategy.trade.SnapshotRefresher.refresh(requireContext(), unwindCodes)
            for ((_, positions) in byAccount) {
                for (p in positions) {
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
                buildOverview(overviewTable, byAccount, sel, tt, un, rangeMap, extraMap, costMap, dateMap, overlapMap)
            }
        }
    }

    /**
     * 本地 K 线推算次日做T区间（TPlanCache 无 PC 推送时兜底，保证低吸/高抛/振幅列有数）。
     * 口径同 PC `smalltools/_t_range.py`：近20日振幅**中位数** + 非对称分配
     * up_share=(high-open)/(high-low)，以最新收盘为基准展开高低点。
     * @return (低吸, 高抛, 振幅%)
     */
    private suspend fun localTRange(code: String): TRange? {
        return try {
            val db = StockDatabase.getInstance(requireContext())
            // 2026-10-18 修复：DAO 是 ORDER BY date DESC，而下面按升序语义索引
            // （prev=snaps[i-1] 前收 / tp.last() 最新一根 / takeLast(20) 近20日）。
            // 不排序时中枢取到窗口内最老一根 → 解套/做T区间整条悬浮（同做T操作表）。
            val snaps = db.dailySnapshotDao().getByCode(code, 21).sortedBy { it.date }
            if (snaps.size < 5) return null
            val amps = ArrayList<Double>()
            var upSum = 0.0; var upN = 0
            for (i in 1 until snaps.size) {
                val prev = snaps[i - 1].close
                val h = snaps[i].high; val l = snaps[i].low; val o = snaps[i].open
                if (prev <= 0 || h <= 0 || l <= 0) continue
                amps.add((h - l) / prev * 100)
                if (h > l) { upSum += (h - o) / (h - l); upN++ }
            }
            if (amps.isEmpty()) return null
            amps.sort()
            val amp = amps[amps.size / 2]
            val up = if (upN > 0) (upSum / upN).coerceIn(0.15, 0.85) else 0.5
            // 2026-10-14：中枢=**预测日线均价**（(高+低+收)/3：最近一日0.7 + 近10日均值0.3）
            val tp = snaps.map { (it.high + it.low + it.close) / 3.0 }.filter { it > 0 }
            if (tp.isEmpty()) return null
            var base = 0.7 * tp.last() + 0.3 * tp.takeLast(10).average()
            if (base <= 0) return null
            // 大盘支撑位偏向（贴近强支撑→重心上移；破位→重心下移）
            val ms = MarketSupport.ofIndex(requireContext())
            base = MarketSupport.applyBias(base, ms.bias, amp)
            var pLow = base * (1 - amp * (1 - up) / 100)
            var pHigh = base * (1 + amp * up / 100)
            val w = snaps.takeLast(20)
            val lo20 = w.minOf { it.low }; val hi20 = w.maxOf { it.high }
            if (lo20 > 0 && hi20 > 0) {
                val floor = lo20 * 0.95; val ceil = hi20 * 1.05
                pLow = pLow.coerceIn(floor, ceil)
                pHigh = pHigh.coerceIn(floor, ceil)
                if (pHigh <= pLow) { pLow = base * 0.98; pHigh = base * 1.02 }
            }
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
        val list = mutableListOf("main" to "apk 精选", "quant_auto" to "pc 精选")
        val sp = requireContext().getSharedPreferences("holding_accounts", Context.MODE_PRIVATE)
        try {
            val arr = JSONArray(sp.getString("accounts", "[]") ?: "[]")
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val id = o.optString("id"); val label = o.optString("label")
                if (id.isEmpty() || id == "main" || id == "quant_auto") continue
                list.add(id to if (label.isEmpty()) id else label)
            }
        } catch (_: Exception) { }
        return list
    }

    private suspend fun loadHoldingsByAccount(): List<Pair<String, List<RealPositionEntity>>> {
        val db = StockDatabase.getInstance(requireContext())
        return accountList().map { (id, label) ->
            label to db.realPositionDao().getAllActiveByAccount(id)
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

    private suspend fun buildOverview(
        container: LinearLayout,
        byAccount: List<Pair<String, List<RealPositionEntity>>>,
        sel: List<String>, tt: List<String>, un: List<String>,
        rangeMap: Map<String, TRange>,
        extraMap: Map<String, String>,
        costMap: Map<String, Pair<Double, Double?>>,
        dateMap: Map<String, String>,
        overlapMap: Map<String, OverlapMetrics.Info>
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
        for ((accLabel, positions) in byAccount) {
            container.addView(accountHeader(accLabel, positions))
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
                val ttMetrics = ttMap[bare]?.second ?: ""
                val unVal = unLabel(unMap[bare]?.third ?: "")
                val params = listOfNotNull(
                    (selMap[bare]?.second?.takeIf { it.isNotBlank() })?.let { "选 ${selParams(it)}" },
                    ttMetrics.takeIf { it.isNotBlank() }?.let { "T ${ttParams(it)}" },
                    (unMap[bare]?.second?.takeIf { it.isNotBlank() })?.let { "套 ${unParams(it)}" }
                ).joinToString("\n")
                // 持仓/成本/现价/盈亏% 来自实仓；振幅% 来自 rangeMap；低吸/高抛合并进「操作」
                val rg = rangeMap[p.stockCode]
                val cur = if (p.currentPrice > 0) p.currentPrice else (rg?.sellHi ?: p.avgBuyPrice)
                val pnlPct = if (p.avgBuyPrice > 0) (cur - p.avgBuyPrice) / p.avgBuyPrice * 100 else 0.0
                val amp = rg?.amp ?: 0.0
                val opCell = buildUnwindOpCell(unVal, pnlPct, rg)
                container.addView(overviewRow(name, p.stockCode, listOf(
                    opCell,
                    "${p.quantity}", run {
                        val cc = costMap[p.stockCode]
                        val mc = cc?.first ?: 0.0
                        val tc = cc?.second
                        "现价 ${fmt2(cur)}\n主力 ${if (mc > 0) fmt2(mc) else "—"}\n套牢 ${if (tc != null) fmt2(tc) else "—"}\n${dateMap[p.stockCode] ?: ""}"
                        },
                    "%.2f".format(pnlPct),
                    if (amp > 0) "%.1f".format(amp) else "—",
                    overlapMap[p.stockCode]?.label ?: "—",
                    fullParamsOf(params, extraMap[p.stockCode]), paramNote(fullParamsOf(params, extraMap[p.stockCode]))
                )))
            }
        }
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

    /** 账户行：账户名 + 成功率（间隔约2个中文字）；点成功率弹出该账户历史做T记录。刷新已移到顶部「交易日/仅主板」之后。 */
    private fun accountHeader(label: String, positions: List<RealPositionEntity>): LinearLayout {
        val row = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = android.view.Gravity.CENTER_VERTICAL
            setBackgroundColor(Color.parseColor("#FFF3E0")); setPadding(8, 8, 8, 8)
        }
        row.addView(TextView(requireContext()).apply {
            text = label; textSize = 12.5f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#E65100"))
        })
        val rateTv = TextView(requireContext()).apply {
            text = "成功率 —"; textSize = 11f; setTextColor(Color.parseColor("#2E7D32"))
            setPadding(dp(22), 0, 0, 0)   // 与账户名间隔约 2 个中文字
            isClickable = true
        }
        rateTv.setOnClickListener { showAccountHistory(label, positions) }
        row.addView(rateTv)
        lifecycleScope.launch(Dispatchers.IO) {
            val (w, t) = accountWinRate(positions.map { it.stockCode })
            withContext(Dispatchers.Main) {
                rateTv.text = if (t > 0) "成功率 %.0f%%".format(w * 100.0 / t) else "成功率 —"
            }
        }
        return row
    }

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

    private fun dp(v: Int): Int = (resources.displayMetrics.density * 0.5f + v).toInt()
    private fun px(dp: Int): Int = (resources.displayMetrics.density * dp + 0.5f).toInt()

    private suspend fun runOne(usecaseId: String): List<String> = try {
        val res = UseCaseLoader.run(usecaseId, LocalDate.now().toString())
        @Suppress("UNCHECKED_CAST")
        (res.stageOutputs["signal_lines"] as? List<String>) ?: emptyList()
    } catch (e: Exception) {
        listOf("❌ 运行失败: ${e.message?.take(40)}")
    }
}
