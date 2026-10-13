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
import com.chin.stockanalysis.ui.TradingDayPickerView
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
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
        // 2026-09-05 收敛为三档：引擎保留，命中并入短线（推送侧 flash 标注）
        private val PERIODS = listOf(
            PeriodInfo("ShortTermQuant", null, "短线"),
            PeriodInfo("MidTermQuant", null, "中线"),
            PeriodInfo("LongTermQuant", HoldingPeriod.LONG, "长线")
        )
    }

    private lateinit var rootLayout: LinearLayout
    private lateinit var periodTabLayout: TabLayout
    private lateinit var periodPager: ViewPager2

    // ── 公共配置（交易日 / 仅主板 / 周期 已上移到工作台顶部统一管理）──
    // 公共参数统一存放在 QuantWorkbenchState（共享单例，相当于各周期页的 base 级公共参数），
    // 周期页执行操作时直接读取最新值，本页只负责写入 + 刷新公共行 UI，无需逐个推送。
    private var currentTab: Int = 0
    private lateinit var dateLabelTv: TextView
    private lateinit var periodRow: LinearLayout
    private lateinit var periodLabelTv: TextView
    private lateinit var periodRadioGroup: RadioGroup
    // 2026-10-11 视图模式：0=选股 1=做T 2=解套 3=回测 4=SSA 5=统计（顶部 选股/同步/SSA/做T/解套/回测/统计 圆形按钮切换）
    private var tradeMode: Int = 0
    private lateinit var backtestContainer: FrameLayout
    private lateinit var tradeOpsContainer: FrameLayout
    private lateinit var unwindContainer: FrameLayout
    private lateinit var ssaContainer: FrameLayout
    private lateinit var statsContainer: FrameLayout
    private var backtestBtn: TextView? = null
    private var selectBtn: TextView? = null
    private var tradeBtn: TextView? = null
    private var unwindBtn: TextView? = null
    private var ssaBtn: TextView? = null
    private var statsBtn: TextView? = null
    private var signalBtn: TextView? = null
    private lateinit var signalContainer: FrameLayout
    private var tTradeBadgeTv: TextView? = null
    /** 2026-10-13：通知改为内联视图（mode 7），不再跳转全屏 Activity */
    private lateinit var notifContainer: FrameLayout
    private var notifBtn: TextView? = null
    private var notifBadgeTv: TextView? = null

    /** 「🚀 一键建仓」行右侧的沪深300 门控小字（公共前提：三周期/ETF 同用，见 QuantWorkbenchState） */
    private var etfGateTv: TextView? = null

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

    // 2026-10-11 视图模式切换：选股(0) / 做T(1) / 解套(2) / 回测(3) / SSA(4)
    private fun setViewMode(mode: Int) {
        tradeMode = mode
        val showSelect = mode == 0
        val showTrade = mode == 1
        val showUnwind = mode == 2
        val showBack = mode == 3
        val showSsa = mode == 4
        val showStats = mode == 5
        val showSignal = mode == 6
        val showNotif = mode == 7
        periodTabLayout.visibility = if (showSelect) View.VISIBLE else View.GONE
        periodPager.visibility = if (showSelect) View.VISIBLE else View.GONE
        tradeOpsContainer.visibility = if (showTrade) View.VISIBLE else View.GONE
        unwindContainer.visibility = if (showUnwind) View.VISIBLE else View.GONE
        backtestContainer.visibility = if (showBack) View.VISIBLE else View.GONE
        ssaContainer.visibility = if (showSsa) View.VISIBLE else View.GONE
        statsContainer.visibility = if (showStats) View.VISIBLE else View.GONE
        signalContainer.visibility = if (showSignal) View.VISIBLE else View.GONE
        notifContainer.visibility = if (showNotif) View.VISIBLE else View.GONE
        selectBtn?.setBackgroundColor(Color.parseColor(if (showSelect) "#E65100" else "#9E9E9E"))
        tradeBtn?.setBackgroundColor(Color.parseColor(if (showTrade) "#6A1B9A" else "#9E9E9E"))
        unwindBtn?.setBackgroundColor(Color.parseColor(if (showUnwind) "#00838F" else "#9E9E9E"))
        backtestBtn?.setBackgroundColor(Color.parseColor(if (showBack) "#2E7D32" else "#9E9E9E"))
        ssaBtn?.setBackgroundColor(Color.parseColor(if (showSsa) "#5E35B1" else "#9E9E9E"))
        statsBtn?.setBackgroundColor(Color.parseColor(if (showStats) "#00897B" else "#9E9E9E"))
        signalBtn?.setBackgroundColor(Color.parseColor(if (showSignal) "#EF6C00" else "#9E9E9E"))
        notifBtn?.setBackgroundColor(Color.parseColor(if (showNotif) "#5E35B1" else "#9E9E9E"))
        if (showTrade) {
            // 2026-10-12：做T 页内联信号面板（进入即跑 signal_ttrade 显示已有信号 + 圆形执行钮 + 折叠日志）
            tradeOpsContainer.removeAllViews()
            tradeOpsContainer.addView(buildTradeSignalPanel("signal_ttrade", "#6A1B9A"))
        }
        if (showUnwind) {
            // 2026-10-12：解套 页内联信号面板（进入即跑 signal_unwind 显示已有方案 + 圆形执行钮 + 折叠日志）
            unwindContainer.removeAllViews()
            unwindContainer.addView(buildTradeSignalPanel("signal_unwind", "#00838F"))
        }
        if (showBack && backtestContainer.childCount == 0) {
            val frag = com.chin.stockanalysis.ui.StrategyImportFragment().apply {
                arguments = Bundle().apply { putBoolean("backtestOnly", true) }
            }
            childFragmentManager.beginTransaction().add(backtestContainer.id, frag, "backtest").commit()
        }
        if (showSsa) {
            renderSsaInline(ssaContainer)
        }
        if (showStats && statsContainer.childCount == 0) {
            val frag = com.chin.stockanalysis.ui.StrategyImportFragment().apply {
                arguments = Bundle().apply { putBoolean("statsOnly", true) }
            }
            childFragmentManager.beginTransaction().add(statsContainer.id, frag, "stats").commit()
        }
        if (showSignal && signalContainer.childCount == 0) {
            val frag = com.chin.stockanalysis.strategy.trade.SignalWorkbenchFragment().apply {
                arguments = Bundle().apply { putBoolean("signalOnly", true) }
            }
            childFragmentManager.beginTransaction().add(signalContainer.id, frag, "signal").commit()
        }
        if (showNotif) renderNotifInline(notifContainer)
    }

    // ═══════════════════════════════════════════════════
    // 做T / 解套 内联信号面板（2026-10-12 重构）
    // 小圆圈「执行」重算 + 可切换控件（做T信号 / 历史·准确率）+ 4 列账户表
    //   列：账户/持仓 | 操作 | 参数 | 备注
    //   操作=常见做T/解套方案（短标签）；参数=指标；备注=参数→操作影响说明
    // ═══════════════════════════════════════════════════

    /** 最近一次信号运行（usecaseId → 时间 + 信号行），供历史 tab 展示 */
    private val recentRuns = mutableMapOf<String, Pair<Long, List<String>>>()

    private fun r(s: String, pat: String): String? = Regex(pat).find(s)?.groupValues?.getOrNull(1)

    /** 解析信号行 → bare → (名称, 参数文本(管道前), 结论文本(管道后)) */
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

    // ── 操作(短标签) ──
    private fun ttTagOp(verdict: String): String = when {
        verdict.contains("正T") -> "正T"
        verdict.contains("反T") -> "反T"
        else -> "继续持有"
    }
    private fun unTagOp(verdict: String): String = when {
        verdict.contains("做T降成本") || verdict.contains("网格做T") || verdict.contains("未套牢") -> "做T"
        verdict.contains("反弹减仓") -> "反弹减仓"
        else -> "继续持有"
    }

    // ── 参数 ──
    private fun ttParams(m: String): String {
        val boll = Regex("""BOLL中([\d.]+)/上([\d.]+)""").find(m)
        return listOfNotNull(
            r(m, """VWAP≈([\d.]+)""")?.let { "VWAP≈$it" },
            if (boll != null) "BOLL${boll.groupValues[1]}~${boll.groupValues[2]}" else null,
            r(m, """量比([\d.]+)""")?.let { "量比$it" },
            r(m, """ATR([\d.]+)%""")?.let { "ATR${it}%" },
            r(m, """KDJ_J=([\d.]+)""")?.let { "J=$it" }
        ).joinToString(" ")
    }
    private fun unParams(m: String): String = listOfNotNull(
        r(m, """套([\d.]+)%""")?.let { "套${it}%" },
        r(m, """成本([\d.]+)""")?.let { "成本$it" },
        r(m, """现([\d.]+)""")?.let { "现$it" },
        r(m, """主力=(\S+)""")?.let { "主力$it" }
    ).joinToString(" ")

    // ── 备注：参数→操作影响 ──
    private fun ttRemarks(m: String, tag: String): String {
        val notes = mutableListOf<String>()
        val vwap = r(m, "VWAP≈([\\d.]+)")
        val boll = Regex("""BOLL中([\d.]+)/上([\d.]+)""").find(m)
        val atr = r(m, "ATR([\\d.]+)%")
        val j = r(m, "KDJ_J=([\\d.]+)")?.toDoubleOrNull()
        if (tag == "正T" && vwap != null) notes.add("VWAP≈$vwap→回踩低吸")
        if (tag == "反T" && boll != null) notes.add("BOLL上=${boll.groupValues[2]}→冲高高抛")
        if (boll != null) notes.add("BOLL ${boll.groupValues[1]}~${boll.groupValues[2]}→箱体")
        if (atr != null) notes.add("ATR$atr→日内振幅空间")
        if (j != null) notes.add("J=$j→" + if (j > 80) "偏高抛" else if (j < 20) "偏低吸" else "中性")
        return notes.joinToString("\n")
    }
    private fun unRemarks(m: String): String {
        val notes = mutableListOf<String>()
        val loss = r(m, """套([\d.]+)%""")?.toDoubleOrNull()
        val cost = r(m, """成本([\d.]+)""")?.toDoubleOrNull()
        val price = r(m, """现([\d.]+)""")?.toDoubleOrNull()
        val main = r(m, """主力=(\S+)""")
        if (loss != null) notes.add("套牢${loss}%→" + if (loss < 5) "继续做T降成本" else "反弹减仓")
        if (cost != null && price != null) notes.add(if (cost > price) "成本$cost>现$price→暂不加仓" else "现$price>成本$cost→已解套")
        if (main != null) notes.add("主力$main→" + if (main.startsWith("-")) "无承接" else "有承接")
        return notes.joinToString("\n")
    }

    /** 做T 买~卖区间：VWAP±0.5ATR 低吸区，BOLL上轨±0.5ATR 高抛区（与账户页一致） */
    private fun ttBuySell(metrics: String): String {
        val vwap = r(metrics, """VWAP≈([\d.]+)""")?.toDoubleOrNull() ?: return ""
        val bollUp = Regex("""BOLL中[\d.]+/上([\d.]+)""").find(metrics)?.groupValues?.getOrNull(1)?.toDoubleOrNull() ?: return ""
        val atrPct = r(metrics, """ATR([\d.]+)%""")?.toDoubleOrNull() ?: 0.0
        val atr = vwap * atrPct / 100.0
        val buyLo = vwap - 0.5 * atr; val buyHi = vwap + 0.5 * atr
        val sellLo = bollUp - 0.5 * atr; val sellHi = bollUp + 0.5 * atr
        return "买 %.2f~%.2f\n卖 %.2f~%.2f".format(buyLo, buyHi, sellLo, sellHi)
    }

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

    private fun accountHeaderRow(label: String, count: Int): LinearLayout {
        val ctx = requireContext()
        val row = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; setBackgroundColor(Color.parseColor("#FFF3E0"))
            setPadding(dp(8), dp(8), dp(8), dp(8))
        }
        row.addView(TextView(ctx).apply {
            text = "$label　($count 只)"; textSize = 12.5f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#E65100"))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        })
        return row
    }

    /** 4 列账户表（账户/持仓 | 操作 | 参数 | 备注） */
    private fun buildAccountTable(usecaseId: String, signalLines: List<String>, byAccount: List<Pair<String, List<RealPositionEntity>>>): LinearLayout {
        val ctx = requireContext()
        val isTt = usecaseId == "signal_ttrade"
        val map = parseSignals(signalLines)
        val table = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        val W = intArrayOf(72, 104, 138, 182)
        fun headerRow(): LinearLayout {
            val row = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL; setBackgroundColor(Color.parseColor("#ECEFF1"))
                setPadding(dp(2), dp(6), dp(2), dp(6))
            }
            listOf("账户/持仓", "操作", "参数", "备注").forEachIndexed { i, t ->
                row.addView(TextView(ctx).apply {
                    text = t; textSize = 10.5f; setTypeface(null, Typeface.BOLD); setTextColor(Color.parseColor("#333333"))
                    layoutParams = LinearLayout.LayoutParams(px(W[i]), LinearLayout.LayoutParams.WRAP_CONTENT)
                })
            }
            return row
        }
        table.addView(headerRow())
        if (byAccount.isEmpty()) {
            table.addView(TextView(ctx).apply { text = "（无持仓账户）"; textSize = 12f; setTextColor(Color.parseColor("#999999")); setPadding(0, dp(8), 0, dp(8)) })
            return table
        }
        for ((accLabel, positions) in byAccount) {
            table.addView(accountHeaderRow(accLabel, positions.size))
            if (positions.isEmpty()) {
                table.addView(TextView(ctx).apply { text = "（无持仓）"; textSize = 11f; setTextColor(Color.parseColor("#999999")); setPadding(dp(8), dp(4), dp(8), dp(8)) })
                continue
            }
            for (p in positions) {
                val bare = p.stockCode.replace(Regex("^[a-z]{2}"), "")
                val name = if (p.stockName.isNotBlank()) p.stockName else p.stockCode
                val v = map[bare]?.third ?: ""
                val m = map[bare]?.second ?: ""
                val opBase = if (isTt) ttTagOp(v) else unTagOp(v)
                val op = if (isTt) {
                    val bs = ttBuySell(m)
                    if (bs.isNotEmpty()) "$opBase\n$bs" else opBase
                } else opBase
                val params = if (isTt) ttParams(m) else unParams(m)
                val remark = if (isTt) ttRemarks(m, opBase) else unRemarks(m)
                val r = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL; setPadding(dp(2), dp(7), dp(2), dp(7))
                    setBackgroundColor(Color.parseColor("#FFFFFF"))
                }
                val c0 = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
                c0.addView(TextView(ctx).apply { text = name; textSize = 11f; setTypeface(null, Typeface.BOLD); setTextColor(Color.parseColor("#212121")) })
                c0.addView(TextView(ctx).apply { text = p.stockCode; textSize = 9f; setTextColor(Color.parseColor("#90A4AE")); setPadding(0, dp(2), 0, 0) })
                r.addView(c0, LinearLayout.LayoutParams(px(W[0]), LinearLayout.LayoutParams.WRAP_CONTENT))
                listOf(op, params, remark).forEachIndexed { i, t ->
                    r.addView(TextView(ctx).apply {
                        text = t; textSize = 10f; setTextColor(Color.parseColor("#263238"))
                        layoutParams = LinearLayout.LayoutParams(px(W[i + 1]), LinearLayout.LayoutParams.WRAP_CONTENT)
                    })
                }
                table.addView(r)
            }
        }
        return table
    }

    /** 历史 / 准确率 tab */
    private fun buildHistoryView(usecaseId: String): LinearLayout {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(10), dp(8), dp(10), dp(8)) }
        lifecycleScope.launch(Dispatchers.IO) {
            val isTt = usecaseId == "signal_ttrade"
            val acc = if (isTt) {
                val db = StockDatabase.getInstance(ctx)
                val closed = runCatching { db.tTradeRecordDao().getSimClosedCount() }.getOrDefault(0)
                val win = runCatching { db.tTradeRecordDao().getSimWinCount() }.getOrDefault(0)
                val profit = runCatching { db.tTradeRecordDao().getSimTotalProfit() }.getOrDefault(0.0)
                val rate = if (closed > 0) (win * 100.0 / closed) else 0.0
                "做T准确率：$closed 笔配对 · 胜率 ${"%.0f".format(rate)}%（净利 ¥${"%.0f".format(profit)}）"
            } else ""
            val notifs = if (isTt) runCatching { StockDatabase.getInstance(ctx).notifDao().listByKind(TradeNotifier.KIND_T_TRADE, 20) }.getOrDefault(emptyList()) else emptyList()
            val hist = recentRuns[usecaseId]?.second ?: emptyList()
            withContext(Dispatchers.Main) {
                if (isTt) {
                    root.addView(TextView(ctx).apply { text = acc; textSize = 12.5f; setTypeface(null, Typeface.BOLD); setTextColor(Color.parseColor("#1B7A3D")); setPadding(0, 0, 0, dp(6)) })
                    if (notifs.isEmpty()) {
                        root.addView(TextView(ctx).apply { text = "（暂无做T通知记录）"; textSize = 11.5f; setTextColor(Color.parseColor("#999999")); setPadding(0, 0, 0, dp(4)) })
                    } else {
                        val fmt = SimpleDateFormat("MM-dd HH:mm", Locale.CHINA)
                        notifs.forEach { e ->
                            root.addView(TextView(ctx).apply {
                                text = "· ${fmt.format(java.util.Date(e.ts))}  ${e.title}\n   ${e.content.take(90)}"
                                textSize = 11.5f; setTextColor(Color.parseColor("#333333")); setLineSpacing(2f, 1.0f); setPadding(0, dp(3), 0, dp(3))
                            })
                        }
                    }
                } else {
                    val dbu = StockDatabase.getInstance(ctx)
                    val total = runCatching { dbu.tUnwindRecordDao().countAll() }.getOrDefault(0)
                    val tt = runCatching { dbu.tUnwindRecordDao().countByAction("TT") }.getOrDefault(0)
                    val reduce = runCatching { dbu.tUnwindRecordDao().countByAction("REDUCE") }.getOrDefault(0)
                    val hold = runCatching { dbu.tUnwindRecordDao().countByAction("HOLD") }.getOrDefault(0)
                    val closed = runCatching { dbu.tUnwindRecordDao().getSimClosedCount() }.getOrDefault(0)
                    val win = runCatching { dbu.tUnwindRecordDao().getSimWinCount() }.getOrDefault(0)
                    val rate = if (closed > 0) (win * 100.0 / closed) else 0.0
                    root.addView(TextView(ctx).apply {
                        text = "解套成交表：$total 笔 · 做T降本 $tt / 反弹减仓 $reduce / 继续持有 $hold" + if (closed > 0) " · 胜率 ${"%.0f".format(rate)}%" else ""
                        textSize = 12.5f; setTypeface(null, Typeface.BOLD); setTextColor(Color.parseColor("#00838F")); setPadding(0, 0, 0, dp(6))
                    })
                    val recs = runCatching { dbu.tUnwindRecordDao().getRecent(30) }.getOrDefault(emptyList())
                    if (recs.isEmpty()) {
                        if (hist.isNotEmpty()) hist.forEach { line ->
                            root.addView(TextView(ctx).apply { text = "· $line"; textSize = 11f; setTextColor(Color.parseColor("#333333")); setLineSpacing(2f, 1.0f); setPadding(0, dp(2), 0, dp(2)) })
                        } else root.addView(TextView(ctx).apply { text = "（暂无解套记录，进入本页即自动落库信号）"; textSize = 11.5f; setTextColor(Color.parseColor("#999999")) })
                    } else {
                        recs.forEach { e ->
                            val actLabel = when (e.action) { "TT" -> "做T降本"; "REDUCE" -> "反弹减仓"; "HOLD" -> "继续持有"; "ADD" -> "加仓匀成本"; else -> e.action }
                            root.addView(TextView(ctx).apply {
                                text = "· ${e.tradeDate}  ${e.stockName}(${e.stockCode})  $actLabel  @${"%.2f".format(e.price)}" + if (e.status == "CLOSED") "  盈亏${"%.2f".format(e.profitPct)}%" else ""
                                textSize = 11.5f; setTextColor(Color.parseColor("#333333")); setLineSpacing(2f, 1.0f); setPadding(0, dp(3), 0, dp(3))
                            })
                        }
                    }
                    if (closed == 0) root.addView(TextView(ctx).apply { text = "（准确率随实盘/回测闭合累积；表已建，信号自动落库）"; textSize = 10.5f; setTextColor(Color.parseColor("#999999")); setPadding(0, dp(6), 0, 0) })
                }
            }
        }
        return root
    }

    /** 做T/解套 信号面板：小圆圈「执行」+ 可切换控件(做T信号/历史·准确率) + 4 列账户表 */
    // ═══ 做T/解套 信号执行日志（默认折叠，参考选股 execLogPanel） ═══
    private var ttLogExpanded = false
    private val ttLogBuffer = ArrayDeque<String>()
    private lateinit var ttPipelineLogView: TextView
    private lateinit var ttExecLogContent: LinearLayout
    private lateinit var ttExecLogToggle: TextView

    private fun createTradeExecLogPanel(): LinearLayout {
        val panel = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable().apply { setColor(0x0F2A6BBF.toInt()); cornerRadius = dp(10).toFloat() }
            setPadding(dp(2), dp(2), dp(2), dp(2))
        }
        val header = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(10), dp(6), dp(10), dp(6)); isClickable = true; isFocusable = true
            setOnClickListener { ttLogExpanded = !ttLogExpanded; refreshTtLogVisibility() }
        }
        val status = TextView(requireContext()).apply {
            text = "📋 执行日志（点击展开/收起）"; textSize = 12f; setTextColor(Color.parseColor("#8A94A6"))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        header.addView(status)
        ttExecLogToggle = TextView(requireContext()).apply {
            text = "▾"; textSize = 14f; setTextColor(Color.parseColor("#8A94A6")); setPadding(dp(8), 0, dp(4), 0)
        }
        header.addView(ttExecLogToggle)
        panel.addView(header)
        ttExecLogContent = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL; visibility = View.GONE }
        val scroll = ScrollView(requireContext()).apply {
            isVerticalScrollBarEnabled = true
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(200))
        }
        val hscroll = android.widget.HorizontalScrollView(requireContext()).apply { isFillViewport = true }
        ttPipelineLogView = TextView(requireContext()).apply {
            text = "📋 执行日志（此处实时显示信号生成步骤）"; textSize = 12f
            setTextColor(Color.parseColor("#D0D6E0")); setLineSpacing(3f, 1.0f); setTypeface(Typeface.MONOSPACE)
            setPadding(dp(8), dp(6), dp(8), dp(6)); setBackgroundColor(Color.parseColor("#101820"))
        }
        hscroll.addView(ttPipelineLogView, android.view.ViewGroup.LayoutParams(android.view.ViewGroup.LayoutParams.WRAP_CONTENT, android.view.ViewGroup.LayoutParams.WRAP_CONTENT))
        scroll.addView(hscroll, android.view.ViewGroup.LayoutParams(android.view.ViewGroup.LayoutParams.MATCH_PARENT, android.view.ViewGroup.LayoutParams.WRAP_CONTENT))
        ttExecLogContent.addView(scroll)
        panel.addView(ttExecLogContent)
        refreshTtLogVisibility()
        return panel
    }

    private fun refreshTtLogVisibility() {
        if (!::ttExecLogContent.isInitialized) return
        // 必须在主线程触 View：appendTtLog 可能在 Dispatchers.IO 协程里调用（2026-10-13 修 FATAL）
        val expanded = ttLogExpanded
        ttExecLogContent.post {
            if (!::ttExecLogContent.isInitialized) return@post
            ttExecLogContent.visibility = if (expanded) View.VISIBLE else View.GONE
            if (::ttExecLogToggle.isInitialized) ttExecLogToggle.text = if (expanded) "▾" else "▶"
        }
    }

    private fun appendTtLog(text: String) {
        if (!::ttPipelineLogView.isInitialized) return
        val ts = java.time.LocalTime.now().format(java.time.format.DateTimeFormatter.ofPattern("HH:mm:ss"))
        synchronized(ttLogBuffer) {
            ttLogBuffer.addLast("[$ts] $text")
            while (ttLogBuffer.size > 1000) ttLogBuffer.removeFirst()
        }
        lifecycleScope.launch(Dispatchers.Main) {
            if (!isAdded || !::ttPipelineLogView.isInitialized) return@launch
            val txt = synchronized(ttLogBuffer) { ttLogBuffer.joinToString("\n") }
            ttPipelineLogView.text = txt
            if (!ttLogExpanded) { ttLogExpanded = true; refreshTtLogVisibility() }
        }
    }

    /** 大盘偏离 / 做T解套指导卡（APK 本地自算，无需云同步；数据来自 dailySnapshotDao + 联网补充） */
    private fun buildIndexTrackCard(): LinearLayout {
        val ctx = requireContext()
        val card = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable().apply { setColor(0x0FE65100.toInt()); cornerRadius = dp(10).toFloat() }
            setPadding(dp(10), dp(8), dp(10), dp(8))
        }
        val title = TextView(ctx).apply {
            text = "📊 大盘偏离 / 做T·解套指导（本地自算）"; textSize = 12f
            setTextColor(Color.parseColor("#FFCC80")); setTypeface(null, Typeface.BOLD)
        }
        card.addView(title)
        val body = TextView(ctx).apply {
            text = "⏳ 计算大盘五指数归一化偏离…"; textSize = 11.5f
            setTextColor(Color.parseColor("#E0E0E0")); setLineSpacing(3f, 1.0f); setPadding(0, dp(4), 0, dp(2))
        }
        card.addView(body)
        val chartArea = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        card.addView(chartArea)
        // 本地异步计算（联网补充缺失指数，如沪深300/中证A500）
        lifecycleScope.launch(Dispatchers.IO) {
            val r = try { com.chin.stockanalysis.strategy.market.IndexTrackEngine.compute(ctx, 120) }
            catch (e: Exception) { null }
            withContext(Dispatchers.Main) {
                if (!isAdded) return@withContext
                if (r == null || !r.ok) {
                    body.text = "（本地无指数K线或数据不足，无法计算大盘偏离；请先联网刷新或点一次「同步」拉取指数数据）"
                    return@withContext
                }
                val sb = StringBuilder()
                sb.appendLine("asof=${r.asof}  tech_dev=${r.techDevPct?.let { "%.2f%%".format(it) }}  broad_dev=${r.broadDevPct?.let { "%.2f%%".format(it) }}")
                sb.appendLine("科技=${r.regimeTech}  全市场=${r.regimeBroad}")
                if (r.guidance.ttrade.isNotBlank()) sb.appendLine("做T: ${r.guidance.ttrade}")
                if (r.guidance.unwind.isNotBlank()) sb.appendLine("解套: ${r.guidance.unwind}")
                body.text = sb.toString()
                chartArea.removeAllViews()
                chartArea.addView(buildIndexLineChart(r))
            }
        }
        return card
    }

    /** 五指数起点归一化折线图（复用 MPAndroidChart，风格同 TrendChartTabFragment 大盘叠加） */
    private fun buildIndexLineChart(r: com.chin.stockanalysis.strategy.market.IndexTrackEngine.Result): android.view.View {
        val ctx = requireContext()
        val chart = com.github.mikephil.charting.charts.LineChart(ctx)
        chart.layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(160))
        chart.setBackgroundColor(Color.WHITE)
        chart.description.isEnabled = false
        chart.legend.textSize = 8f
        chart.legend.textColor = Color.parseColor("#999999")
        chart.setScaleEnabled(true); chart.setPinchZoom(true); chart.setDragEnabled(true)
        chart.setHighlightPerTapEnabled(false)
        val colors = mapOf(
            "上证指数" to Color.parseColor("#E53935"),
            "中证A500" to Color.parseColor("#1565C0"),
            "科创50" to Color.parseColor("#7E57C2"),
            "创业板指" to Color.parseColor("#43A047"),
            "沪深300" to Color.parseColor("#FB8C00")
        )
        val ld = com.github.mikephil.charting.data.LineData()
        val nameByCode = r.indices.associate { it.code to it.name }
        for ((code, series) in r.chartSeries) {
            val name = nameByCode[code] ?: code
            val entries = series.mapIndexed { i, v -> com.github.mikephil.charting.data.Entry(i.toFloat(), v) }
            ld.addDataSet(com.github.mikephil.charting.data.LineDataSet(entries, name).apply {
                color = colors[name] ?: Color.parseColor("#1976D2")
                lineWidth = 1.4f; setDrawCircles(false); setDrawValues(false); isHighlightEnabled = false
            })
        }
        chart.data = ld
        chart.invalidate()
        return chart
    }

    private fun buildTradeSignalPanel(usecaseId: String, accent: String): LinearLayout {
        val ctx = requireContext()
        val isTt = usecaseId == "signal_ttrade"
        val sigTable = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        val sigTableScroll = android.widget.HorizontalScrollView(ctx).apply { addView(sigTable) }
        // 2026-10-13：两个页面常驻 content，用 visibility 切换（removeAllViews+addView 在嵌套滚动容器下不重绘，导致切换不生效）
        val historyHost = FrameLayout(ctx)
        val content = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(android.view.ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f)
            addView(sigTableScroll)
            addView(historyHost)
        }
        fun showTab(t: Int) {
            val showSig = t == 0
            sigTableScroll.visibility = if (showSig) View.VISIBLE else View.GONE
            historyHost.visibility = if (showSig) View.GONE else View.VISIBLE
            if (!showSig) {
                // 每次切到「历史」重建，保证读到最新落库记录
                historyHost.removeAllViews()
                historyHost.addView(buildHistoryView(usecaseId))
            }
            content.requestLayout()
        }
        val tabLayout = TabLayout(ctx).apply {
            tabMode = TabLayout.MODE_FIXED
            setTabTextColors(Color.parseColor("#666666"), Color.parseColor(accent))
            setSelectedTabIndicatorColor(Color.parseColor(accent))
            setPadding(0, 0, 0, dp(4))
            addTab(newTab().setText("信号"))
            addTab(newTab().setText("历史"))
            addOnTabSelectedListener(object : TabLayout.OnTabSelectedListener {
                // 切换只换显示，不触发执行（执行交给「▶ 执行」钮）
                override fun onTabSelected(tab: TabLayout.Tab) { showTab(tab.position) }
                override fun onTabUnselected(tab: TabLayout.Tab) {}
                override fun onTabReselected(tab: TabLayout.Tab) {}
            })
        }
        val lastRunTv = TextView(ctx).apply {
            textSize = 10f; setTextColor(Color.parseColor("#888888")); setPadding(dp(2), dp(2), 0, dp(4))
        }
        fun stampRun() {
            val ts = recentRuns[usecaseId]?.first
            lastRunTv.text = if (ts == null) "尚未执行" else
                "上次执行 " + SimpleDateFormat("HH:mm:ss", Locale.CHINA).format(java.util.Date(ts))
        }
        val execBtn = TextView(ctx).apply {
            text = "▶ 执行"; textSize = 11f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE; cornerRadius = dp(10).toFloat(); setColor(Color.parseColor(accent))
            }
            setPadding(dp(10), dp(3), dp(10), dp(3))
            setOnClickListener { runTradeSignal(usecaseId, sigTable) { stampRun() } }
        }

        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(12), dp(10), dp(12), dp(12)); setBackgroundColor(Color.parseColor("#F5F6FA"))
        }
        root.addView(LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = android.view.Gravity.CENTER_VERTICAL
            addView(tabLayout, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
            addView(execBtn)
        })
        root.addView(lastRunTv)
        root.addView(content)
        root.addView(buildIndexTrackCard())
        root.addView(createTradeExecLogPanel())
        showTab(0)
        stampRun()
        runTradeSignal(usecaseId, sigTable) { stampRun() }  // 进入页面跑一次，之后由「▶ 执行」手动重算
        return root
    }

    /** 跑 signal_ttrade / signal_unwind，填充 4 列账户表 */
    private fun runTradeSignal(usecaseId: String, tableContainer: LinearLayout, onDone: (() -> Unit)? = null) {
        lifecycleScope.launch(Dispatchers.IO) {
            appendTtLog("▶ 运行 $usecaseId …")
            val sigLines = try {
                val res = com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.run(usecaseId, java.time.LocalDate.now().toString())
                (res.stageOutputs["signal_lines"] as? List<*>)?.filterIsInstance<String>() ?: emptyList()
            } catch (e: Exception) {
                appendTtLog("❌ $usecaseId 运行失败: ${e.message?.take(48)}")
                emptyList<String>()
            }
            recentRuns[usecaseId] = System.currentTimeMillis() to sigLines
            if (sigLines.isNotEmpty()) appendTtLog("✅ $usecaseId 命中 ${sigLines.size} 行") else appendTtLog("⚠️ $usecaseId 暂无命中")
            // 做T 信号进「通知」中心（按 日期+代码+结论 去重）
            if (usecaseId == "signal_ttrade" && sigLines.isNotEmpty()) notifyTSignals(sigLines)
            val byAccount = accountListCtx().map { (id, label) ->
                label to StockDatabase.getInstance(requireContext()).realPositionDao().getAllActiveByAccount(id)
            }
            // 解套信号运行即落库到 t_unwind_records（虚拟跟随 SIM），供统计真实准确率
            if (usecaseId == "signal_unwind") {
                val today = java.time.LocalDate.now().toString()
                val umap = parseSignals(sigLines)
                val recs = mutableListOf<com.chin.stockanalysis.strategy.trade.TUnwindRecordEntity>()
                for ((_, positions) in byAccount) {
                    for (p in positions) {
                        val bare = p.stockCode.replace(Regex("^[a-z]{2}"), "")
                        val v = umap[bare]?.third ?: ""
                        if (v.isBlank()) continue
                        val m = umap[bare]?.second ?: ""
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
                if (recs.isNotEmpty()) runCatching { StockDatabase.getInstance(requireContext()).tUnwindRecordDao().insertAll(recs) }
            }
            withContext(Dispatchers.Main) {
                tableContainer.removeAllViews()
                tableContainer.addView(buildAccountTable(usecaseId, sigLines, byAccount))
                onDone?.invoke()
            }
        }
    }

    /**
     * 做T 信号 → 通知中心（KIND_T_TRADE）。
     * 之前只有「自动执行」打开 or 后台推荐表有记录才发，导致通知里看不到做T信号；
     * 这里在信号算出后直接落通知，按 日期+代码+结论 去重，避免重复打扰。
     */
    private suspend fun notifyTSignals(sigLines: List<String>) {
        val ctx = requireContext()
        val today = java.time.LocalDate.now().toString()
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
                ctx, "做T信号 — ${tri.first}",
                "${tri.second} → $concl", "TSIG_${today}_$bare", TradeNotifier.KIND_T_TRADE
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
        val list = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(12), dp(10), dp(12), dp(12))
            setBackgroundColor(Color.parseColor("#F5F6FA"))
        }
        container.addView(android.widget.ScrollView(ctx).apply { addView(list) })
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
                    rows.forEach { e ->
                        list.addView(TextView(ctx).apply {
                            text = "· ${fmt.format(java.util.Date(e.ts))}  ${e.title}\n   ${e.content.take(120)}"
                            textSize = 11.5f; setTextColor(Color.parseColor("#333333"))
                            setLineSpacing(2f, 1.0f); setPadding(0, dp(4), 0, dp(4))
                        })
                    }
                }
                notifBadgeTv?.visibility = View.GONE
            }
        }
    }

    /** 回到周期视图（原 ensurePeriodView 语义） */
    private fun ensurePeriodView() { setViewMode(0) }

    private fun buildUI() {
        // ── 行1：选股 + 同步 + 交易日 + 仅主板（2026-09-16 用户需求：共占一行，行数从 4 收敛到 2）──
        // 2026-09-11：按钮由整行填充的「🚀 一键建仓」改为固定 32dp 圆形「建仓」。
        // ── 行1：选股 / 同步 / 做T / 解套 / 回测（2026-10-11 用户需求：买卖拆为 做T + 解套 两独立圆形钮；全部圆形控件）──
        rootLayout.addView(LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = android.view.Gravity.CENTER_VERTICAL
            setPadding(dp(10), dp(4), dp(10), dp(4))
            setBackgroundColor(Color.WHITE)
            // 选股（圆形）
            addView(TextView(requireContext()).apply {
                // 2026-09-26 用户需求：工作台顶部这颗改名为「选股」（页面内的那颗已统一叫「建仓」）
                text = "选股"; textSize = 10f; setTextColor(Color.WHITE)
                gravity = Gravity.CENTER
                background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#E65100")) }
                isClickable = true; setOnClickListener { setViewMode(0) }
            }.also { selectBtn = it }, LinearLayout.LayoutParams(dp(32), dp(32)))
            // 同步（圆形，动作）
            addView(TextView(requireContext()).apply {
                text = "同步"; textSize = 10f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
                background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#1565C0")) }
                isClickable = true; setOnClickListener { syncAll() }
            }, LinearLayout.LayoutParams(dp(32), dp(32)).apply { leftMargin = dp(6) })
            // 账户（圆形，2026-10-12 由「信号」改名：原 5 内部 tab 精简为仅「账户概览」，选股信号并入操作列）
            addView(TextView(requireContext()).apply {
                text = "账户"; textSize = 10f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
                background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#EF6C00")) }
                isClickable = true; setOnClickListener { setViewMode(6) }
            }.also { signalBtn = it }, LinearLayout.LayoutParams(dp(32), dp(32)).apply { leftMargin = dp(6) })

            // 做T（圆形 + 右上角标，后台运行有信号时显示数量）
            val tFrame = FrameLayout(requireContext()).apply {
                addView(TextView(requireContext()).apply {
                    text = "做T"; textSize = 10f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
                    background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#6A1B9A")) }
                    isClickable = true; setOnClickListener { setViewMode(1) }
                }.also { tradeBtn = it }, FrameLayout.LayoutParams(dp(32), dp(32)))
                addView(TextView(requireContext()).apply {
                    text = ""; textSize = 9f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
                    background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#D32F2F")) }
                    visibility = View.GONE
                }.also { tTradeBadgeTv = it }, FrameLayout.LayoutParams(dp(16), dp(16)).apply { gravity = Gravity.TOP or Gravity.END })
            }
            addView(tFrame, LinearLayout.LayoutParams(dp(32), dp(32)).apply { leftMargin = dp(6) })
            // 解套（圆形）
            addView(TextView(requireContext()).apply {
                text = "解套"; textSize = 10f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
                background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#00838F")) }
                isClickable = true; setOnClickListener { setViewMode(2) }
            }.also { unwindBtn = it }, LinearLayout.LayoutParams(dp(32), dp(32)).apply { leftMargin = dp(6) })
            // 回测（圆形）
            addView(TextView(requireContext()).apply {
                text = "回测"; textSize = 10f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
                background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#2E7D32")) }
                isClickable = true; setOnClickListener { setViewMode(3) }
            }.also { backtestBtn = it }, LinearLayout.LayoutParams(dp(32), dp(32)).apply { leftMargin = dp(6) })
            // 统计（圆形，工作台统计，置于行末最右侧，2026-10-11 自「数据」tab 迁入）
            addView(TextView(requireContext()).apply {
                text = "统计"; textSize = 9f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
                background = GradientDrawable().apply { shape = GradientDrawable.OVAL; setColor(Color.parseColor("#00897B")) }
                isClickable = true; setOnClickListener { setViewMode(5) }
            }.also { statsBtn = it }, LinearLayout.LayoutParams(dp(32), dp(32)).apply { leftMargin = dp(6) })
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
                }.also { notifBtn = it }, FrameLayout.LayoutParams(dp(32), dp(32)))
                addView(ncBadge, FrameLayout.LayoutParams(dp(16), dp(16)).apply { gravity = Gravity.TOP or Gravity.END })
            }
            notifBadgeTv = ncBadge
            addView(ncFrame, LinearLayout.LayoutParams(dp(32), dp(32)).apply { leftMargin = dp(6) })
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
        // ── 行2：交易日 + 仅主板（2026-10-10 用户需求：从行1下移，置于选股/同步下方）──
        rootLayout.addView(LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = android.view.Gravity.CENTER_VERTICAL
            setPadding(dp(10), dp(2), dp(10), dp(2))
            setBackgroundColor(Color.WHITE)
            addView(TextView(requireContext()).apply {
                text = "📅 交易日:"; textSize = 12f
                setTextColor(Color.parseColor("#333333"))
                setTypeface(typeface, Typeface.BOLD)
                setPadding(dp(8), 0, 0, 0)
            }.also { dateLabelTv = it })
            addView(TradingDayPickerView(requireContext()).apply {
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.WRAP_CONTENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT
                ).apply { marginStart = 4; marginEnd = 6 }
                // 初始显示共享状态中的日期；写入共享状态后所有周期页直接读到最新值
                selectedDate = QuantWorkbenchState.tradeDate
                onDateChanged = { d ->
                    QuantWorkbenchState.tradeDate = d
                    val isNonTrading = d.dayOfWeek == DayOfWeek.SATURDAY ||
                        d.dayOfWeek == DayOfWeek.SUNDAY || d in TradingDayPickerView.CHINESE_HOLIDAYS
                    dateLabelTv.text = if (isNonTrading) "📅 非交易日:" else "📅 交易日:"
                }
            })
            addView(Switch(requireContext()).apply {
                text = "仅主板"; textSize = 11f; isChecked = QuantWorkbenchState.mainBoardOnly
                setPadding(0, 0, 0, 0)
                setTextColor(Color.parseColor("#333333"))
                setOnCheckedChangeListener { _, checked ->
                    QuantWorkbenchState.mainBoardOnly = checked
                }
            })
            // 2026-10-11 用户需求：行2「仅主板」右侧增加「一键建仓」，
            // 点击执行 三周期 + ETF全景 共 4 个 usecase（结果并入聚合结果窗）。
            addView(makeTopActionButton("🚀一键建仓", "#E65100") {
                runQuickBuildAll()
            }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, dp(32)).apply { leftMargin = dp(8) })
        })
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
            tabMode = TabLayout.MODE_FIXED
        }
        rootLayout.addView(periodTabLayout)
        periodPager = ViewPager2(requireContext()).apply {
            adapter = PeriodTabAdapter(this@QuantWorkbenchFragment)
            offscreenPageLimit = 2
        }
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
        // 2026-10-11 SSA 视图容器（默认隐藏，点「SSA」切换显示，内联渲染上证/科创50 走势判断）
        ssaContainer = FrameLayout(requireContext()).apply { id = View.generateViewId(); visibility = View.GONE }
        rootLayout.addView(ssaContainer, LinearLayout.LayoutParams(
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
        TabLayoutMediator(periodTabLayout, periodPager) { tab, position ->
            tab.text = when (position) {
                0 -> getString(com.chin.stockanalysis.R.string.tab_short)
                1 -> getString(com.chin.stockanalysis.R.string.tab_mid)
                2 -> getString(com.chin.stockanalysis.R.string.tab_long)
                // 2026-09-09：去掉 💰/🧲 前缀图标（用户反馈难看），页签保持纯文字
                // 2026-09-25 用户需求：页签「量化持仓」→「持仓」
                3 -> "持仓"
                4 -> "ETF"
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
            // ③ 云双向同步：APK 持仓/参数 推上 COS，并从 COS 拉回 PC 参数/精选/持仓
            val cloudPart = try {
                val mgr = com.chin.stockanalysis.cloud.CloudSyncManager(ctx)
                val ccfg = mgr.loadConfig()
                val up = mgr.uploadData(ccfg, force = true) {}
                val dpar = mgr.downloadParams(ccfg) {}
                val dq = mgr.downloadQuantHoldings(ccfg) {}
                val dc = mgr.downloadCandidates(ccfg) {}
                // 2026-10-12：把云端下载的 PC 候选真正消费进 pc精选(quant_auto) 账户（修复「点同步 PC精选 不更新」）
                val pcCand = if (dc.isSuccess) {
                    try { com.chin.stockanalysis.strategy.trade.SimulatedPickEngine.consumePcCandidatesFile(ctx) } catch (_: Exception) { -1 }
                } else -1
                val okN = listOf(dpar, dq, dc).count { it.isSuccess }
                "云同步 上传${if (up.isSuccess) "✓" else "✗"} 拉取$okN/3" + if (pcCand > 0) " · pc精选+$pcCand" else ""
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
     * 2026-10-11：后台运行做T信号计算，把信号数量更新到「做T」圆钮右上角角标。
     * 即使不在做T tab，onResume 时也后台计算，确保有信号时角标实时更新（沿用 renderTradeEvaluationInline 的同款统计口径）。
     */
    private fun refreshTTradeBadge() {
        lifecycleScope.launch(kotlinx.coroutines.Dispatchers.IO) {
            try {
                val ctx = requireContext().applicationContext
                val db = com.chin.stockanalysis.stock.database.StockDatabase.getInstance(ctx)
                val tEngine = com.chin.stockanalysis.strategy.trade.TTradeEngine(ctx)
                val orders = db.strategyTradeOrderDao().getRecent(500)
                    .filter { it.status == "BUYING" || it.status == "PENDING" }
                var count = 0
                for (order in orders) {
                    count += tEngine.generateSignals(order.stockCode, order.quantity, order.orderType).size
                }
                val reals = db.realPositionDao().getAllActive()
                for (pos in reals) {
                    if (pos.quantity <= 0) continue
                    count += tEngine.generateSignals(pos.stockCode, pos.quantity, "RealPosition").size
                }
                val finalCount = count
                kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Main) { setTTradeBadge(finalCount) }
            } catch (_: Exception) { /* 计算失败不打扰 UI */ }
        }
    }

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
     * 工作台「SSA」视图内联渲染：对 上证 / 科创50 近 120 日收盘做 SSA 趋势分解，
     * 输出走势判断（上行/下行/震荡）。2026-10-11 新增试验 tab。
     */
    private fun renderSsaInline(container: ViewGroup) {
        container.removeAllViews()
        container.addView(TextView(requireContext()).apply {
            text = "🔍 SSA 奇异谱分析（上证 / 科创50 走势判断）"; textSize = 12f
            setTextColor(Color.parseColor("#5E35B1")); setPadding(16, 16, 16, 8)
        })
        val status = TextView(requireContext()).apply {
            text = "⏳ 正在计算 SSA 趋势分量..."; textSize = 12f
            setTextColor(Color.parseColor("#666666")); setPadding(16, 8, 16, 8)
        }
        container.addView(status)
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = com.chin.stockanalysis.stock.database.StockDatabase.getInstance(requireContext())
                val indices = listOf("sh000001" to "上证指数", "sh000688" to "科创50")
                val results = indices.map { (code, name) ->
                    val snaps = db.dailySnapshotDao().getByCode(code, 120).sortedBy { it.date }
                    val closes = snaps.mapNotNull { it.close?.toDouble() }
                    val r = com.chin.stockanalysis.strategy.trade.SsaAnalyzer.analyze(closes)
                    name to (r to (snaps.lastOrNull()?.date ?: ""))
                }
                withContext(Dispatchers.Main) {
                    status.visibility = View.GONE
                    for ((name, pair) in results) {
                        val r = pair.first
                        val date = pair.second
                        val color = when (r.direction) {
                            "上行" -> "#2E7D32"
                            "下行" -> "#C62828"
                            "震荡" -> "#F9A825"
                            else -> "#888888"
                        }
                        container.addView(TextView(requireContext()).apply {
                            text = "$name：${r.direction}（近 ${r.trend.size} 日 SSA 趋势斜率 ${"%.2f".format(r.slopePct)}%  | 截至 $date）"
                            textSize = 13f; setTextColor(Color.parseColor(color)); setPadding(16, 6, 16, 6)
                        })
                    }
                    container.addView(TextView(requireContext()).apply {
                        text = "说明：SSA 取前 1 主成分重构趋势分量，按最小二乘斜率判定方向。仅趋势分析，非买卖建议。"
                        textSize = 11f; setTextColor(Color.parseColor("#888888")); setPadding(16, 10, 16, 4)
                    })
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    status.text = "❌ SSA 计算失败: ${e.message?.take(40)}"
                }
            }
        }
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
        val isTrading = com.chin.stockanalysis.stock.database.ChinaMarketTradingHours.a股是否交易中()
        val selected = PERIODS
        // 批量会话：三周期（短线/中线/长线）Pipeline 全部完成后回调聚合窗口
        QuantWorkbenchState.startQuickBuild(3)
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

            // ③ 三周期并行触发（周期专属 pipeline + 公共研判播种；公共失败则回退完整 usecase 串行）
            val periodUseCaseIds = arrayOf("short_term_period", "mid_term_period", "long_term_period")
            withContext(Dispatchers.Main) {
                var triggered = 0
                selected.forEach { p ->
                    val periodIdx = PERIODS.indexOf(p)
                    if (periodIdx < 0) return@forEach
                    if (useCommon) {
                        runOnPeriodTab(
                            periodIdx, "build", saveAsAiOnly = !isTrading,
                            useCaseId = periodUseCaseIds[periodIdx],
                            seedStageOutputs = commonOutputs
                        )
                    } else {
                        runOnPeriodTab(periodIdx, "build", saveAsAiOnly = !isTrading)
                    }
                    triggered++
                }
                // 结果统一由「三周期聚合结果窗」展示，不再弹 Toast
                Log.i(TAG, "一键建仓已触发 $triggered 个周期（${if (useCommon) "公共研判已完成" else "公共研判失败已回退完整流程"}），等待全部完成...")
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
                "（不再触发 PC → 微信群，微信群当前不可用）。\n\n" +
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
                periodPager.setCurrentItem(1, true)  // 中线
                runOnPeriodTab(1, "simulate")
            }
            "RUN_PIPELINE" -> {
                periodPager.setCurrentItem(0, true)  // 短线
                runOnPeriodTab(0, "pipeline")
            }
            "SWITCH_PERIOD_TAB" -> {
                val p = period ?: 0
                if (p !in 0..2) return
                periodPager.setCurrentItem(p, true)
                runOnPeriodTab(p, op ?: "refresh")
            }
            // 2026-10-12：通知点击 → 切换顶部视图模式（0选股/1做T/2解套/3回测/4SSA/5统计）
            "SWITCH_TRADE_MODE" -> {
                val m = period ?: 0
                if (m in 0..7) setViewMode(m)  // 7=通知（内联）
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
        childFragmentManager.executePendingTransactions()
        for (i in 0 until 6) {
            when (val f = childFragmentManager.findFragmentByTag("f$i")) {
                is QuantFragmentBase -> f.refreshPositions()
                is EtfDipFragment -> f.refresh()
                else -> Unit
            }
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

    /** 内嵌周期页适配器：短 / 中 / 长 / 实仓 / ETF */
    private class PeriodTabAdapter(fragment: Fragment) : FragmentStateAdapter(fragment) {
        override fun getItemCount() = 5

        override fun createFragment(position: Int): Fragment {
            return when (position) {
                0 -> ShortTermQuantFragment()
                1 -> MidTermQuantFragment()
                2 -> LongTermQuantFragment()
                3 -> HoldingsAccountsFragment()
                4 -> EtfDipFragment()
                else -> throw IllegalStateException("Unknown position: $position")
            }
        }
    }
}
