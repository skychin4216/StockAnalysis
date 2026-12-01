package com.chin.stockanalysis.ui

import android.graphics.Canvas
import android.graphics.Color
import android.graphics.DashPathEffect
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.ScrollView
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.agent.stock.StockAnalysisAgent
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.data.HistoricalDataFetcher
import com.chin.stockanalysis.strategy.data.IntradayKlineFetcher
import com.chin.stockanalysis.strategy.ssa.SsaHybridEngine
import com.chin.stockanalysis.strategy.ssa.SsaHybridEngine.Bar
import com.chin.stockanalysis.strategy.ssa.SsaPoolStore
import com.chin.stockanalysis.strategy.ssa.SsaRecoPipeline
import com.chin.stockanalysis.strategy.ssa.SsaRecoStore
import com.chin.stockanalysis.stock.database.StockDatabase
import com.github.mikephil.charting.charts.BarLineChartBase
import com.github.mikephil.charting.charts.LineChart
import com.github.mikephil.charting.components.LimitLine
import com.github.mikephil.charting.components.XAxis
import com.github.mikephil.charting.components.YAxis
import com.github.mikephil.charting.data.Entry
import com.github.mikephil.charting.data.LineData
import com.github.mikephil.charting.data.LineDataSet
import com.github.mikephil.charting.formatter.ValueFormatter
import com.github.mikephil.charting.highlight.Highlight
import com.github.mikephil.charting.listener.ChartTouchListener.ChartGesture
import com.github.mikephil.charting.listener.OnChartGestureListener
import com.github.mikephil.charting.listener.OnChartValueSelectedListener
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlin.math.max

/**
 * ## 🧭 SSA 混合策略 + 次日建议（PC 172 票全池回测固化）
 *
 * trend 斜率向上开买入窗口、窗口中 cycle 谷底买回；cycle 峰顶/高位钝化拐头止盈、trend 死叉兜底；
 * 每根已收盘K给出次日 买入/卖出/持有/观望 建议，并用次日开盘成交滚动评估命中率；
 * 支持底仓比例（斜率转正买、死叉卖的不动仓）。信号只用历史，t+1 开盘成交，全程无未来函数。
 */
class SsaHybridFragment : Fragment() {

    private val RED = Color.parseColor("#E53935")
    private val GREEN = Color.parseColor("#43A047")
    private val BLUE = Color.parseColor("#1976D2")
    private val ORANGE = Color.parseColor("#E65100")
    private val TEAL = Color.parseColor("#00897B")
    private val PURPLE = Color.parseColor("#9C27B0")
    private val GRAY = Color.parseColor("#999999")
    private val BLACK = Color.parseColor("#333333")

    private lateinit var codeInput: EditText
    private lateinit var runBtn: Button
    private lateinit var statusTv: TextView
    private lateinit var resultBox: LinearLayout
    private lateinit var etShort: EditText
    private lateinit var etLong: EditText
    private lateinit var etCycle: EditText
    private lateinit var etEma: EditText
    private lateinit var etBase: EditText
    private lateinit var etBars: EditText
    private lateinit var autoFit: CheckBox
    private lateinit var optFit: CheckBox
    private lateinit var cycCh: CheckBox
    private lateinit var modeBtnSingle: Button
    private lateinit var modeBtnPool: Button
    private lateinit var inputCard: LinearLayout
    private lateinit var poolTools: LinearLayout
    private lateinit var poolBox: LinearLayout
    private lateinit var poolFilterRow: LinearLayout
    private lateinit var lastUpdTv: TextView
    private var inPoolMode = false
    private var poolFilter = "ALL"
    // ── 每日荐股 ──
    private lateinit var modeBtnReco: Button
    private lateinit var recoTools: LinearLayout
    private lateinit var recoTools2: LinearLayout
    private lateinit var recoProgTv: TextView
    // 常驻进度条（在 ScrollView 之外，滚动卡片时始终可见）
    private lateinit var recoSticky: LinearLayout
    private lateinit var pbReco: android.widget.ProgressBar
    private lateinit var btnResume: Button
    private val taskPrefs by lazy {
        requireContext().getSharedPreferences("ssa_reco_task", android.content.Context.MODE_PRIVATE)
    }
    private lateinit var recoInfoTv: TextView
    private lateinit var recoFilterRow: LinearLayout
    private lateinit var recoProfRow: LinearLayout
    private lateinit var recoBox: LinearLayout
    private var recoViewMode = 0   // 0=卡片列表，1=日历表
    private var calYear = 0
    private var calMonth = 0
    private var calSelected: String? = null
    private lateinit var recoCalSwitch: LinearLayout
    private lateinit var recoCalBox: LinearLayout
    private var inRecoMode = false
    /** 建议筛选：-1=全部，否则 SsaHybridEngine.BUY/SELL/HOLD_POS/HOLD_EMPTY */
    private var recoFilter = -1
    /** 票性筛选：ALL/TREND/MIXED/OSCILLATION/SLOWBULL */
    private var recoProfFilter = "ALL"
    private var recoBusy = false
    private val recoNameCache = HashMap<String, String>()
    private val recoSectorCache = HashMap<String, String?>()
    /** 单票分析数据级别：false=日线，true=1H 小时线 */
    private var hourlyMode = false
    private val recoPipeline by lazy { SsaRecoPipeline(requireContext()) }
    // ── 板块分析 ──
    private lateinit var sectorBox: LinearLayout
    private var inSectorDetail = false   // false=板块列表 true=板块成分股详情

    // ── 荐股备份/恢复（SAF：备份=创建zip，恢复=选zip覆盖） ──
    private val backupLauncher =
        registerForActivityResult(androidx.activity.result.contract.ActivityResultContracts.CreateDocument("application/zip")) { uri ->
            if (uri != null) onBackupTo(uri)
        }
    private val restoreLauncher =
        registerForActivityResult(androidx.activity.result.contract.ActivityResultContracts.OpenDocument()) { uri ->
            if (uri != null) confirmRestore(uri)
        }

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#F7F7F7"))
        }
        val scroll = ScrollView(ctx)

        // ── 常驻吸顶进度条（在 ScrollView 之外，滚卡片时始终可见）──
        recoSticky = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.WHITE)
            setPadding(dp(10), dp(3), dp(10), dp(3))
            visibility = View.GONE
            elevation = dp(2).toFloat()
        }
        val progRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
        }
        recoProgTv = TextView(ctx).apply {
            textSize = 11.5f; setTextColor(TEAL)
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        btnResume = Button(ctx).apply {
            text = "⏵ 继续"; textSize = 11f; setTextColor(Color.WHITE); setBackgroundColor(ORANGE)
            setPadding(dp(8), 0, dp(8), 0)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, dp(30))
            visibility = View.GONE
            setOnClickListener { onResumeTask() }
        }
        progRow.addView(recoProgTv); progRow.addView(btnResume)
        pbReco = android.widget.ProgressBar(ctx, null, android.R.attr.progressBarStyleHorizontal).apply {
            max = 100; progress = 0
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(4)).apply { topMargin = dp(2) }
        }
        recoSticky.addView(progRow); recoSticky.addView(pbReco)
        root.addView(recoSticky, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))

        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(8), dp(10), dp(16))
        }
        scroll.addView(box)
        root.addView(scroll, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.MATCH_PARENT
        ))

        box.addView(sectionTitle("🧭 SSA 混合策略 · 次日建议"))
        box.addView(hint("短trend斜率向上=买入窗口，窗口内 cycle 谷底买入 + cycle 峰顶/高位钝化拐头/死叉卖出（trend/cycle 经 EMA 平滑）。" +
            "每根收盘K给出次日【买入/卖出/持有/观望】建议，次日开盘成交，滚动统计命中率，全程无未来函数。"))

        val inputRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(6), 0, dp(4))
        }
        codeInput = EditText(ctx).apply {
            hint = "股票代号 / 名称，如 600176 或 中国巨石"
            textSize = 13f; isSingleLine = true
            setTextColor(BLACK); setHintTextColor(Color.parseColor("#AAAAAA"))
            background = roundedBg("#F5F5F5", "#DDDDDD", 6)
            setPadding(dp(10), 0, dp(8), 0)
            layoutParams = LinearLayout.LayoutParams(0, dp(40), 1f).apply { marginEnd = dp(8) }
        }
        inputRow.addView(codeInput)
        runBtn = Button(ctx).apply {
            text = "开始分析"; textSize = 13f; setTextColor(Color.WHITE); setBackgroundColor(TEAL)
            setPadding(dp(12), 0, dp(12), 0)
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, dp(40))
            setOnClickListener { onRun() }
        }
        inputRow.addView(runBtn)
        // 模式切换：单票分析 / 持仓池
        val modeRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER
            setPadding(0, dp(4), 0, dp(4))
        }
        modeBtnSingle = Button(ctx).apply {
            text = "🔍 单票分析"; textSize = 12f; setTextColor(Color.WHITE); setBackgroundColor(TEAL)
            layoutParams = LinearLayout.LayoutParams(0, dp(38), 1f).apply { marginEnd = dp(6) }
            setOnClickListener { switchMode(0) }
        }
        modeBtnPool = Button(ctx).apply {
            text = "📋 持仓池"; textSize = 12f; setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#B0BEC5"))
            layoutParams = LinearLayout.LayoutParams(0, dp(38), 1f).apply { marginEnd = dp(6) }
            setOnClickListener { switchMode(1) }
        }
        modeBtnReco = Button(ctx).apply {
            text = "📈 每日荐股"; textSize = 12f; setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#B0BEC5"))
            layoutParams = LinearLayout.LayoutParams(0, dp(38), 1f)
            setOnClickListener { switchMode(2) }
        }
        modeRow.addView(modeBtnSingle); modeRow.addView(modeBtnPool); modeRow.addView(modeBtnReco)
        box.addView(modeRow)

        val inputCard0 = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        box.addView(inputCard0)
        inputCard0.addView(inputRow)

        // 数据级别：日线 / 1H（1H 模式价格图只画价格+买卖点）
        val lvRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(2), 0, 0)
        }
        lvRow.addView(TextView(ctx).apply {
            text = "数据级别:"; textSize = 11f; setTextColor(GRAY)
            setPadding(0, 0, dp(6), 0)
        })
        val lvGroup = RadioGroup(ctx).apply { orientation = RadioGroup.HORIZONTAL }
        val rbDay = RadioButton(ctx).apply {
            text = "日线"; textSize = 11.5f; isChecked = !hourlyMode; id = 1001
        }
        val rbHour = RadioButton(ctx).apply {
            text = "1H 小时线"; textSize = 11.5f; isChecked = hourlyMode; id = 1002
        }
        lvGroup.addView(rbDay); lvGroup.addView(rbHour)
        lvGroup.setOnCheckedChangeListener { _, id ->
            hourlyMode = (id == rbHour.id)
            // 1H 默认开启「仅 cycle 拐点」；日线保持默认
            if (::cycCh.isInitialized) cycCh.isChecked = hourlyMode
        }
        lvRow.addView(lvGroup)
        inputCard0.addView(lvRow)

        // 参数行
        val hsv = HorizontalScrollView(ctx)
        val prow = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL }
        listOf(
            "短trend" to "10", "长trend" to "20", "周期L" to "60",
            "EMA" to "2", "底仓%" to "0", "K线根数" to "300"
        ).forEach { (cap, dft) ->
            val cell = LinearLayout(ctx).apply {
                orientation = LinearLayout.VERTICAL
                layoutParams = LinearLayout.LayoutParams(dp(64), LinearLayout.LayoutParams.WRAP_CONTENT)
                    .apply { marginEnd = dp(6) }
            }
            cell.addView(TextView(ctx).apply { text = cap; textSize = 9f; setTextColor(GRAY) })
            val et = EditText(ctx).apply {
                setText(dft); textSize = 12f; isSingleLine = true
                setTextColor(BLACK)
                background = roundedBg("#FFFFFF", "#CCCCCC", 6)
                setPadding(dp(4), 0, dp(4), 0)
                layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(32))
            }
            cell.addView(et); prow.addView(cell)
            when (cap) {
                "短trend" -> etShort = et
                "长trend" -> etLong = et
                "周期L" -> etCycle = et
                "EMA" -> etEma = et
                "底仓%" -> etBase = et
                "K线根数" -> etBars = et
            }
        }
        hsv.addView(prow); inputCard0.addView(hsv)
        inputCard0.addView(hint("默认参数来自 PC 全池 172 票统计；高波趋势票建议 短10/长20/周期60；" +
            "底仓%=100 即只做大波段（斜率转正买、死叉卖）。"))
        autoFit = CheckBox(ctx).apply {
            text = "按票性自动预填推荐参数（趋势 t5/10+c60 · 混合/震荡 t30/60+c60 · 慢牛 +底仓30%）"
            textSize = 10.5f; setTextColor(BLACK); isChecked = true
            setPadding(dp(2), dp(2), dp(2), dp(2))
        }
        inputCard0.addView(autoFit)
        optFit = CheckBox(ctx).apply {
            text = "🔍 参数寻优（网格扫描全组合自动选最优，忽略上方 t/周期 手动值；默认开启）"
            textSize = 10.5f; setTextColor(BLACK); isChecked = true
            setPadding(dp(2), dp(2), dp(2), dp(2))
        }
        inputCard0.addView(optFit)
        cycCh = CheckBox(ctx).apply {
            text = "🌀 仅 cycle 拐点（谷底买 / 峰顶卖；1H 默认开启，不看 trend 斜率）"
            textSize = 10.5f; setTextColor(BLACK)
            isChecked = hourlyMode
            setPadding(dp(2), dp(2), dp(2), dp(2))
        }
        inputCard0.addView(cycCh)
        inputCard = inputCard0
        poolTools = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(6), 0, dp(2))
        }
        val addBtn = Button(ctx).apply {
            text = "＋添加"; textSize = 12f; setTextColor(Color.WHITE); setBackgroundColor(BLUE)
            layoutParams = LinearLayout.LayoutParams(0, dp(38), 1f).apply { marginEnd = dp(6) }
            setOnClickListener { onPoolAdd() }
        }
        val updBtn = Button(ctx).apply {
            text = "▶ 一键更新全部"; textSize = 12f; setTextColor(Color.WHITE); setBackgroundColor(TEAL)
            layoutParams = LinearLayout.LayoutParams(0, dp(38), 1f).apply { marginEnd = dp(6) }
            setOnClickListener { onPoolUpdate() }
        }
        poolTools.addView(addBtn); poolTools.addView(updBtn)
        box.addView(poolTools)
        poolTools.visibility = View.GONE
        lastUpdTv = TextView(ctx).apply {
            textSize = 10.5f; setTextColor(GRAY); setPadding(dp(2), dp(4), dp(2), 0)
        }
        box.addView(lastUpdTv)
        poolFilterRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, dp(4), 0, dp(2))
        }
        box.addView(poolFilterRow)
        poolFilterRow.visibility = View.GONE
        poolBox = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        box.addView(poolBox)
        poolBox.visibility = View.GONE

        // ── 每日荐股容器组 ──
        recoTools = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(6), 0, dp(2))
        }
        val recoBuildBtn = Button(ctx).apply {
            text = "🏗 全量构建"; textSize = 12f; setTextColor(Color.WHITE); setBackgroundColor(BLUE)
            layoutParams = LinearLayout.LayoutParams(0, dp(38), 1f).apply { marginEnd = dp(6) }
            setOnClickListener { onRecoBuild() }
        }
        val recoUpdBtn = Button(ctx).apply {
            text = "▶ 每日更新"; textSize = 12f; setTextColor(Color.WHITE); setBackgroundColor(TEAL)
            layoutParams = LinearLayout.LayoutParams(0, dp(38), 1f)
            setOnClickListener { onRecoRefresh() }
        }
        recoTools.addView(recoBuildBtn); recoTools.addView(recoUpdBtn)
        box.addView(recoTools)
        recoTools.visibility = View.GONE
        // 备份/恢复行（低频，第二行）
        recoTools2 = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(2), 0, dp(2))
        }
        val recoBakBtn = Button(ctx).apply {
            text = "💾 备份"; textSize = 11f; setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#78909C"))
            layoutParams = LinearLayout.LayoutParams(0, dp(34), 1f).apply { marginEnd = dp(6) }
            setOnClickListener { onRecoBackupPick() }
        }
        val recoRstBtn = Button(ctx).apply {
            text = "📥 恢复"; textSize = 11f; setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#78909C"))
            layoutParams = LinearLayout.LayoutParams(0, dp(34), 1f)
            setOnClickListener { restoreLauncher.launch(arrayOf("application/zip", "application/octet-stream")) }
        }
        val recoSecBtn = Button(ctx).apply {
            text = "📊 板块"; textSize = 11f; setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#5C6BC0"))
            layoutParams = LinearLayout.LayoutParams(0, dp(34), 1f).apply { marginStart = dp(6) }
            setOnClickListener { renderSectorList() }
        }
        val recoRepBtn = Button(ctx).apply {
            text = "📈 报告"; textSize = 11f; setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#8D6E63"))
            layoutParams = LinearLayout.LayoutParams(0, dp(34), 1f).apply { marginStart = dp(6) }
            setOnClickListener { showRecoReport() }
        }
        val recoOptBtn = Button(ctx).apply {
            text = "🔬 寻优"; textSize = 11f; setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#7B1FA2"))
            layoutParams = LinearLayout.LayoutParams(0, dp(34), 1f).apply { marginStart = dp(6) }
            setOnClickListener { confirmReoptimize() }
        }
        recoTools2.addView(recoBakBtn); recoTools2.addView(recoRstBtn)
        recoTools2.addView(recoSecBtn); recoTools2.addView(recoRepBtn); recoTools2.addView(recoOptBtn)
        box.addView(recoTools2)
        recoTools2.visibility = View.GONE
        recoInfoTv = TextView(ctx).apply {
            textSize = 10.5f; setTextColor(GRAY); setPadding(dp(2), dp(4), dp(2), 0)
        }
        box.addView(recoInfoTv)
        recoInfoTv.visibility = View.GONE
        recoFilterRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, dp(4), 0, dp(2))
        }
        box.addView(recoFilterRow)
        recoFilterRow.visibility = View.GONE
        recoProfRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, dp(2), 0, dp(2))
        }
        box.addView(recoProfRow)
        recoProfRow.visibility = View.GONE
        recoBox = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        box.addView(recoBox)
        recoBox.visibility = View.GONE
        // 视图切换：卡片列表 / 日历表
        recoCalSwitch = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; setPadding(0, dp(2), 0, dp(4))
        }
        box.addView(recoCalSwitch)
        recoCalSwitch.visibility = View.GONE
        recoCalBox = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        box.addView(recoCalBox)
        recoCalBox.visibility = View.GONE
        sectorBox = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        box.addView(sectorBox)
        sectorBox.visibility = View.GONE

        statusTv = TextView(ctx).apply { textSize = 11f; setTextColor(GRAY); setPadding(dp(2), dp(6), dp(2), dp(2)) }
        box.addView(statusTv)
        resultBox = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        box.addView(resultBox)
        box.addView(hint("⚠️ 逐K滚动 SSA，信号只用历史数据；SSA 为历史时序分解不预测精准价格；" +
            "末尾 L 根K有边缘效应；结果不构成投资建议。"))
        return root
    }

    // ═══════════════════════ 执行 ═══════════════════════

    private fun onRun() {
        val raw = codeInput.text?.toString()?.trim().orEmpty()
        if (raw.isEmpty()) { status("请输入股票代号或名称"); return }
        val s = etShort.text.toString().trim().toIntOrNull()
        val l = etLong.text.toString().trim().toIntOrNull()
        val c = etCycle.text.toString().trim().toIntOrNull()
        val ema = etEma.text.toString().trim().toIntOrNull()
        val basePct = etBase.text.toString().trim().toDoubleOrNull()
        val nbars = etBars.text.toString().trim().toIntOrNull()
        if (s == null || l == null || c == null || ema == null || basePct == null || nbars == null) {
            status("⚠️ 参数需全部为数字"); return
        }
        var p = SsaHybridEngine.Params(s, l, c, ema, (basePct / 100.0).coerceIn(0.0, 1.0))
        p = withFast(p)
        p.validate()?.let { status("⚠️ $it"); return }
        val auto = autoFit.isChecked
        runBtn.isEnabled = false
        resultBox.removeAllViews()
        val hourly = hourlyMode
        lifecycleScope.launch {
            try {
                status("⏳ 解析股票 / 加载${if (hourly) "1H" else "日"}K…")
                val (code, name) = withContext(Dispatchers.IO) { resolveCode(raw) }
                if (code == null) { status("⚠️ 未找到「$raw」"); return@launch }
                val all = withContext(Dispatchers.IO) {
                    if (hourly) loadHourly(code) else loadDaily(code)
                }
                if (all == null) { status("⚠️ $name ${if (hourly) "1H" else "日"}K不足"); return@launch }
                val bars = if (all.size > nbars) all.takeLast(nbars) else all
                if (auto) {
                    status("⏳ 票性识别中（L30 滚动 SSA）…")
                    val prof = withContext(Dispatchers.Default) { runCatching { SsaHybridEngine.classifyOnly(bars) } }
                        .getOrElse { status("⚠️ 票性识别失败：${it.message}"); return@launch }
                    p = withFast(SsaHybridEngine.recommendedParams(prof.label))
                    prefillParams(p)
                    status("🏷️ 识别为${labelCn(prof.label)} → 已预填 t${p.trendShort}/${p.trendLong}+c${p.cycleL}" +
                        " EMA${p.smoothSpan} 底仓${(p.baseFraction * 100).toInt()}%，开始回测")
                }
                if (optFit.isChecked) {
                    status("⏳ 参数寻优：滚动 SSA 网格扫描（trend×cycle 全组合，约 20~60 秒）…")
                    val t0 = System.currentTimeMillis()
                    val grid = withContext(Dispatchers.Default) {
                        runCatching { SsaHybridEngine.scanGrid(bars, p) }
                    }.getOrElse { status("⚠️ 寻优失败：${it.message}"); return@launch }
                    if (grid.isEmpty()) { status("⚠️ K线不足，无可扫描组合"); return@launch }
                    val best = grid[0]
                    p = withFast(best.params)
                    prefillParams(p)
                    val mono = TextView(requireContext()).apply {
                        typeface = Typeface.MONOSPACE; textSize = 11f; setTextColor(BLACK)
                        text = buildString {
                            appendLine("🔍 参数寻优 top5（共 ${grid.size} 组 · ${"%.1f".format((System.currentTimeMillis() - t0) / 1000.0)}s）")
                            grid.take(5).forEachIndexed { i, row ->
                                appendLine(String.format("%s t%-3d/%-3d c%-3d 收益%+7.1f%% 回撤%6.1f%% %2d笔 胜率%3.0f%%",
                                    if (i == 0) "🏆" else "  ",
                                    row.params.trendShort, row.params.trendLong, row.params.cycleL,
                                    row.total, row.mdd, row.tradeCount, row.winRate))
                            }
                        }
                    }
                    resultBox.addView(card { it.addView(mono) })
                    status("🏆 最优 t${p.trendShort}/${p.trendLong}+c${p.cycleL}（+${"%.1f".format(best.total)}%），已回填，开始完整回测")
                }
                if (bars.size < maxOf(p.trendLong, p.cycleL, 30) + 30) {
                    status("⚠️ K线仅 ${bars.size} 根，需 ≥${maxOf(p.trendLong, p.cycleL, 30) + 30}"); return@launch
                }
                status("⏳ 逐K滚动 SSA + 回测（${bars.size} 根，手机约需 10~40 秒）…")
                val r = withContext(Dispatchers.Default) { runCatching { SsaHybridEngine.run(bars, p) } }
                r.onSuccess { render(name ?: code, code, it, hourly) }
                    .onFailure { status("⚠️ 回测失败：${it.message}") }
                if (r.isSuccess) status("✅ 完成：${name ?: code}($code) 截至 ${r.getOrNull()?.latestDate}")
            } finally {
                runBtn.isEnabled = true
            }
        }
    }

    // ═══════════════════════ 持仓池 ═══════════════════════

    /** m: 0=单票分析 1=持仓池 2=每日荐股 */
    private fun switchMode(m: Int) {
        val pool = m == 1
        val reco = m == 2
        inPoolMode = pool
        inRecoMode = reco
        inputCard.visibility = if (pool || reco) View.GONE else View.VISIBLE
        resultBox.visibility = if (pool || reco) View.GONE else View.VISIBLE
        poolTools.visibility = if (pool) View.VISIBLE else View.GONE
        poolFilterRow.visibility = if (pool) View.VISIBLE else View.GONE
        poolBox.visibility = if (pool) View.VISIBLE else View.GONE
        recoTools.visibility = if (reco) View.VISIBLE else View.GONE
        recoTools2.visibility = if (reco) View.VISIBLE else View.GONE
        recoProgTv.visibility = View.VISIBLE
        recoSticky.visibility = if (reco) View.VISIBLE else View.GONE
        recoInfoTv.visibility = if (reco) View.VISIBLE else View.GONE
        recoFilterRow.visibility = if (reco) View.VISIBLE else View.GONE
        recoProfRow.visibility = if (reco) View.VISIBLE else View.GONE
        recoBox.visibility = if (reco && recoViewMode == 0) View.VISIBLE else View.GONE
        recoCalSwitch.visibility = if (reco) View.VISIBLE else View.GONE
        recoCalBox.visibility = if (reco && recoViewMode == 1) View.VISIBLE else View.GONE
        sectorBox.visibility = if (reco) View.VISIBLE else View.GONE
        if (reco) { inSectorDetail = false; sectorBox.removeAllViews() }
        val idle = Color.parseColor("#B0BEC5")
        modeBtnSingle.setBackgroundColor(if (!pool && !reco) TEAL else idle)
        modeBtnPool.setBackgroundColor(if (pool) TEAL else idle)
        modeBtnReco.setBackgroundColor(if (reco) TEAL else idle)
        if (pool) { resultBox.removeAllViews(); status(""); renderPool() }
        if (reco) { status(""); renderReco() }
    }

    private fun advWord(a: Int): Triple<String, Int, String> = when (a) {
        SsaHybridEngine.BUY -> Triple("买入", RED, "adv")
        SsaHybridEngine.SELL -> Triple("卖出", GREEN, "adv")
        SsaHybridEngine.HOLD_POS -> Triple("持有", BLUE, "adv")
        else -> Triple("观望", GRAY, "adv")
    }

    /** 添加持仓票：解析 → 票性识别 → 锁定推荐参数入库 → 立即跑一次生成快照 */
    private fun onPoolAdd() {
        val ctx = requireContext()
        val et = EditText(ctx).apply {
            hint = "股票代号 / 名称"; textSize = 13f; isSingleLine = true
            setTextColor(BLACK); setPadding(dp(10), dp(8), dp(10), dp(8))
        }
        androidx.appcompat.app.AlertDialog.Builder(ctx)
            .setTitle("＋ 添加持仓票（自动识别票性并锁定参数）")
            .setView(et)
            .setPositiveButton("加入") { _, _ ->
                val raw = et.text.toString().trim()
                if (raw.isEmpty()) return@setPositiveButton
                lifecycleScope.launch {
                    status("⏳ 解析 $raw …")
                    val (code, name) = withContext(Dispatchers.IO) { resolveCode(raw) }
                    if (code == null) { status("⚠️ 未找到「$raw」"); return@launch }
                    val members = SsaPoolStore.load(ctx)
                    if (members.any { it.code == code }) { status("⚠️ ${name ?: code} 已在池中"); return@launch }
                    val all = withContext(Dispatchers.IO) { loadDaily(code) }
                    if (all == null) { status("⚠️ ${name ?: code} 日K不足"); return@launch }
                    val bars = if (all.size > 300) all.takeLast(300) else all
                    status("🏷️ 识别 ${name ?: code} 票性…")
                    val prof = withContext(Dispatchers.Default) { runCatching { SsaHybridEngine.classifyOnly(bars) } }
                        .getOrElse { status("⚠️ 票性识别失败：${it.message}"); return@launch }
                    val p = SsaHybridEngine.recommendedParams(prof.label)
                    val today = java.text.SimpleDateFormat("yyyyMMdd", java.util.Locale.CHINA)
                        .format(java.util.Date())
                    val m = SsaPoolStore.PoolMember(code, name ?: code, today,
                        p.trendShort, p.trendLong, p.cycleL, p.smoothSpan, (p.baseFraction * 100).toInt())
                    SsaPoolStore.add(ctx, m)
                    status("✅ 已加入 ${name ?: code}($code) · ${labelCn(prof.label)} · t${p.trendShort}/${p.trendLong}+c${p.cycleL}，正在生成首份快照…")
                    val snap = updateOne(m, 300)
                    val snaps = SsaPoolStore.loadSnapshot(ctx).toMutableList()
                    snaps.removeAll { it.code == code }
                    if (snap != null) snaps.add(snap)
                    SsaPoolStore.saveSnapshot(ctx, snaps)
                    renderPool()
                    status(if (snap != null) "✅ ${name ?: code} 快照完成（建议：${advWord(snap.advice).first}）"
                           else "⚠️ ${name ?: code} 已入池，但首份快照生成失败（K线不足），可稍后一键更新")
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 单票更新：最新日K + 锁定参数重跑 → 快照（含近30日建议历史） */
    private suspend fun updateOne(m: SsaPoolStore.PoolMember, nbars: Int): SsaPoolStore.TicketSnapshot? {
        val all = withContext(Dispatchers.IO) { loadDaily(m.code) } ?: return null
        val bars = if (all.size > nbars) all.takeLast(nbars) else all
        if (bars.size < maxOf(m.tl, m.cy, 30) + 30) return null
        val r = withContext(Dispatchers.Default) { runCatching { SsaHybridEngine.run(bars, m.params()) } }
            .getOrElse { return null }
        val now = java.text.SimpleDateFormat("yyyyMMdd HH:mm", java.util.Locale.CHINA)
            .format(java.util.Date())
        return SsaPoolStore.TicketSnapshot(
            m.code, m.name, r.latestAdvice, r.latestDate, r.latestClose,
            r.stats.totalReturnPct, r.stats.maxDrawdownPct, r.profile.label, now,
            r.recentAdvices.map { SsaPoolStore.HistAdvice(it.date, it.advice, it.close, it.r1, it.r3, it.r5) })
    }

    /** 一键更新全部：逐票拉最新K线 → 锁定参数重跑 → 覆盖快照 */
    private fun onPoolUpdate() {
        val ctx = requireContext()
        val members = SsaPoolStore.load(ctx)
        if (members.isEmpty()) { status("⚠️ 池为空，先【＋添加】持仓票"); return }
        val nbars = etBars.text.toString().trim().toIntOrNull() ?: 300
        lifecycleScope.launch {
            members.forEachIndexed { i, m ->
                status("⏳ 池更新 ${i + 1}/${members.size}：${m.name}(${m.code})…")
                val snap = updateOne(m, nbars)
                val snaps = SsaPoolStore.loadSnapshot(ctx).toMutableList()
                snaps.removeAll { it.code == m.code }
                if (snap != null) snaps.add(snap)
                SsaPoolStore.saveSnapshot(ctx, snaps)
            }
            status("✅ 池更新完成（${members.size} 票）")
            renderPool()
        }
    }

    private fun renderPool() {
        val ctx = requireContext()
        poolBox.removeAllViews()
        val members = SsaPoolStore.load(ctx)
        val snaps = SsaPoolStore.loadSnapshot(ctx)
        lastUpdTv.text = "上次更新：${snaps.maxOfOrNull { it.updated } ?: "从未"} · 池内 ${members.size} 票 · 更新=拉最新K线重跑并刷新次日建议"
        // 票性筛选 chips（带计数；未生成快照的票仅在"全部"中显示）
        val profOf = { code: String -> snaps.find { it.code == code }?.prof }
        val cntTREND = members.count { profOf(it.code) == "TREND" }
        val cntMIXED = members.count { profOf(it.code) == "MIXED" }
        val cntOSC = members.count { profOf(it.code) == "OSCILLATION" }
        val cntSLOW = members.count { profOf(it.code) == "SLOWBULL" }
        poolFilterRow.removeAllViews()
        listOf("ALL" to "全部 ${members.size}", "TREND" to "趋势 $cntTREND",
            "MIXED" to "混合 $cntMIXED", "OSCILLATION" to "震荡 $cntOSC", "SLOWBULL" to "慢牛 $cntSLOW"
        ).forEach { (key, label) ->
            val on = poolFilter == key
            poolFilterRow.addView(Button(ctx).apply {
                text = label; textSize = 10.5f
                setTextColor(if (on) Color.WHITE else GRAY)
                setBackgroundColor(if (on) TEAL else Color.parseColor("#EFEFEF"))
                setPadding(dp(2), 0, dp(2), 0)
                layoutParams = LinearLayout.LayoutParams(0, dp(30), 1f).apply { marginEnd = dp(4) }
                setOnClickListener { poolFilter = key; renderPool() }
            })
        }
        val shown = members.filter { m ->
            poolFilter == "ALL" || profOf(m.code) == poolFilter
        }
        if (members.isEmpty()) {
            poolBox.addView(hint("池为空：点【＋添加】加入持仓票（自动识别票性并锁定参数），" +
                "之后每天点【▶ 一键更新全部】即可刷新图表、建议与建议历史验证。"))
            return
        }
        if (shown.isEmpty()) {
            poolBox.addView(hint("当前筛选「${labelCn(poolFilter)}」下暂无持仓票（未生成快照的票仅在「全部」中显示）"))
            return
        }
        shown.forEach { m -> poolBox.addView(poolRow(m, snaps.find { it.code == m.code })) }
    }

    private fun poolRow(m: SsaPoolStore.PoolMember, s: SsaPoolStore.TicketSnapshot?): View {
        val ctx = requireContext()
        return card {
            // 行1：名称+代码 | 建议徽章
            val row1 = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            }
            row1.addView(TextView(ctx).apply {
                text = "${m.name} (${m.code})"; textSize = 15f; setTextColor(BLACK)
                setTypeface(typeface, Typeface.BOLD)
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            })
            if (s != null) {
                val (w1, c1, _) = advWord(s.advice)
                row1.addView(TextView(ctx).apply {
                    text = "▶ $w1"; textSize = 15f; setTextColor(c1)
                    setTypeface(typeface, Typeface.BOLD); setPadding(dp(8), 0, 0, 0)
                })
            }
            it.addView(row1)
            // 行2：摘要
            it.addView(TextView(ctx).apply {
                text = if (s == null) "尚未生成快照：点【更新】跑一次"
                else "截至 ${s.date} 收盘 ${fmt2(s.close)} · ${labelCn(s.prof)} · 回测收益 ${pct(s.ret)} · 回撤 ${pct(s.mdd)}"
                textSize = 11f; setTextColor(GRAY); setPadding(0, dp(4), 0, 0)
            })
            // 行3：近30日建议命中摘要（3日口径）
            if (s != null && s.hist.isNotEmpty()) {
                val bh = s.hist.filter { it.advice == SsaHybridEngine.BUY && it.r3 != null }
                val sh = s.hist.filter { it.advice == SsaHybridEngine.SELL && it.r3 != null }
                val bHit = bh.count { (it.r3 ?: 0.0) > 0 }; val sHit = sh.count { (it.r3 ?: 0.0) < 0 }
                it.addView(TextView(ctx).apply {
                    text = "近30日建议 ${s.hist.size} 条 · 买入3日命中 $bHit/${bh.size}" +
                        (if (sh.isNotEmpty()) " · 卖出3日命中 $sHit/${sh.size}" else "") +
                        " · 最新 ${advWord(s.advice).first}"
                    textSize = 10.5f; setTextColor(GRAY); setPadding(0, dp(2), 0, dp(2))
                })
            }
            // 行4：操作按钮
            val row4 = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL; setPadding(0, dp(4), 0, 0) }
            fun smallBtn(text: String, color: Int, weight: Float, onClick: () -> Unit) =
                Button(ctx).apply {
                    this.text = text; textSize = 11f; setTextColor(Color.WHITE); setBackgroundColor(color)
                    layoutParams = LinearLayout.LayoutParams(0, dp(32), weight)
                        .apply { marginEnd = dp(6) }
                    setOnClickListener { onClick() }
                }
            row4.addView(smallBtn("📊 详情", TEAL, 1f) {
                switchMode(0)
                codeInput.setText(m.code)
                prefillParams(m.params())
                optFit.isChecked = false   // 用锁定参数，避免寻优覆盖导致与池子口径不一致
                status("已载入 ${m.name}(${m.code}) 锁定参数，分析中…")
                onRun()
            })
            row4.addView(smallBtn("🔄 更新", BLUE, 1f) {
                lifecycleScope.launch {
                    status("⏳ 更新 ${m.name}(${m.code})…")
                    val snap = updateOne(m, etBars.text.toString().trim().toIntOrNull() ?: 300)
                    val snaps = SsaPoolStore.loadSnapshot(ctx).toMutableList()
                    snaps.removeAll { it.code == m.code }
                    if (snap != null) snaps.add(snap)
                    SsaPoolStore.saveSnapshot(ctx, snaps)
                    renderPool()
                    status(if (snap != null) "✅ ${m.name} 已更新（建议：${advWord(snap.advice).first}）" else "⚠️ ${m.name} 更新失败")
                }
            })
            row4.addView(smallBtn("🗑 移除", RED, 1f) {
                SsaPoolStore.remove(ctx, m.code); renderPool(); status("已移除 ${m.name}(${m.code})")
            })
            it.addView(row4)
        }
    }



    // ═══════════════════════ 每日荐股 ═══════════════════════

    /** 当前核心池（旧池含创业板/科创板时自动迁移到新版主板行业热门池） */
    private suspend fun currentPool(): Set<String> = withContext(Dispatchers.IO) {
        val raw = HistoricalDataFetcher.getCoreStockPool(requireContext())
        if (raw.isEmpty() || raw.any { !HistoricalDataFetcher.isMainBoard(it) })
            HistoricalDataFetcher.resetCorePoolFromAsset(requireContext()) else raw
    }

    /** 每日荐股页：读缓存卡片即时渲染（无网络）；全量构建/每日更新手动触发 */
    private fun renderReco() {
        val ctx = requireContext()
        lifecycleScope.launch {
            val index = withContext(Dispatchers.IO) { recoPipeline.store.loadIndex() }
            val pool = currentPool()
            // 只显示当前核心池内的票（旧池的创业板/科创板卡片不再展示）
            val cards = withContext(Dispatchers.IO) { recoPipeline.store.loadLatestCards() }
                .filter { pool.isEmpty() || it.code in pool }
            val built = index.keys.count { it in pool }
            recoInfoTv.text = "已建 $built/${pool.size} 票 · 卡片 ${cards.size} 份 · 数据截至 " +
                (index.values.maxOfOrNull { it.lastDate } ?: "—") +
                " · 全量构建约40~70分钟（可中断续跑），每日更新约3~8分钟"
            renderResumeHint(built, pool.size)
            recoBox.removeAllViews()
            recoCalBox.removeAllViews()
            // 视图切换：卡片 / 日历表
            recoCalSwitch.removeAllViews()
            recoCalSwitch.addView(recoChip("📋 卡片", recoViewMode == 0) { recoViewMode = 0; renderReco() })
            recoCalSwitch.addView(recoChip("📅 日历表", recoViewMode == 1) { recoViewMode = 1; renderReco() })
            if (cards.isEmpty()) {
                recoBox.addView(hint("暂无荐股卡片。点【🏗 全量构建】初始化 ${pool.size} 只沪深主板行业热门池" +
                    "（逐票识别票性→锁定推荐参数→全量回测，可随时中断、下次自动续跑），" +
                    "之后每天点【▶ 每日更新】增量步进即可（无新K线自动跳过）。"))
                if (index.isEmpty()) return@launch
                recoBox.addView(hint("已建 ${index.size} 票但无卡片（构建中途停止），点【▶ 每日更新】补齐。"))
            }
            // 建议筛选 chips（带计数）
            val cntAdv = { a: Int -> cards.count { it.snap.advice == a } }
            recoFilterRow.removeAllViews()
            listOf(-1 to "全部 ${cards.size}",
                SsaHybridEngine.BUY to "买入 ${cntAdv(SsaHybridEngine.BUY)}",
                SsaHybridEngine.SELL to "卖出 ${cntAdv(SsaHybridEngine.SELL)}",
                SsaHybridEngine.HOLD_POS to "持有 ${cntAdv(SsaHybridEngine.HOLD_POS)}",
                SsaHybridEngine.HOLD_EMPTY to "观望 ${cntAdv(SsaHybridEngine.HOLD_EMPTY)}"
            ).forEach { (key, label) ->
                recoFilterRow.addView(recoChip(label, recoFilter == key) { recoFilter = key; renderReco() })
            }
            // 票性筛选 chips（带计数）
            val cntProf = { l: String -> cards.count { it.snap.profile.label == l } }
            recoProfRow.removeAllViews()
            listOf("ALL" to "全部", "TREND" to "趋势 ${cntProf("TREND")}",
                "MIXED" to "混合 ${cntProf("MIXED")}", "OSCILLATION" to "震荡 ${cntProf("OSCILLATION")}",
                "SLOWBULL" to "慢牛 ${cntProf("SLOWBULL")}"
            ).forEach { (key, label) ->
                recoProfRow.addView(recoChip(label, recoProfFilter == key) { recoProfFilter = key; renderReco() })
            }
            val order = mapOf(SsaHybridEngine.BUY to 0, SsaHybridEngine.SELL to 1,
                SsaHybridEngine.HOLD_POS to 2, SsaHybridEngine.HOLD_EMPTY to 3)
            val shown = cards.filter {
                (recoFilter == -1 || it.snap.advice == recoFilter) &&
                    (recoProfFilter == "ALL" || it.snap.profile.label == recoProfFilter)
            }.sortedWith(compareBy({ order[it.snap.advice] ?: 9 }, { it.code }))
            // 🏆 今日最值得买入 Top10（从「买入/持有」中按打分排序；不受上方筛选影响）
            val top10 = cards.filter {
                it.snap.advice == SsaHybridEngine.BUY || it.snap.advice == SsaHybridEngine.HOLD_POS
            }.sortedByDescending { recoScore(it) }.take(10)
            if (recoViewMode == 0 && shown.isEmpty() && top10.isEmpty()) {
                if (cards.isNotEmpty()) recoBox.addView(hint("当前筛选下暂无荐股卡片"))
                return@launch
            }
            // 历史荐股快照（日历表用）
            val history = withContext(Dispatchers.IO) { recoPipeline.store.loadHistory() }
            val histCodes = history.flatMap { it.picks }.map { it.code }
            // 名称解析（缓存优先，缺失的查基础库；覆盖列表 + Top10 + 历史）
            val missing = (shown + top10).map { it.code }.distinct().plus(histCodes)
                .distinct().filter { it !in recoNameCache }
            if (missing.isNotEmpty()) {
                val db = StockDatabase.getInstance(ctx)
                withContext(Dispatchers.IO) {
                    missing.forEach { c ->
                        val nm = runCatching { db.stockBasicDao().getByCode(c)?.name }.getOrNull()
                        if (!nm.isNullOrBlank()) recoNameCache[c] = nm
                    }
                }
            }
            // 板块解析（缓存优先；卡片列表用，日历表不强制）
            val secMissing = (shown + top10).map { it.code }.distinct().filter { it !in recoSectorCache }
            if (secMissing.isNotEmpty()) {
                withContext(Dispatchers.IO) {
                    secMissing.forEach { c ->
                        recoSectorCache[c] = com.chin.stockanalysis.common.StockReportHelper.getSector(ctx, c)
                    }
                }
            }
            if (recoViewMode == 0) {
                recoBox.visibility = View.VISIBLE
                recoCalBox.visibility = View.GONE
                if (top10.isNotEmpty()) recoBox.addView(top10Card(top10))
                shown.forEach { c -> recoBox.addView(recoRow(c, recoNameCache[c.code] ?: c.code, recoSectorCache[c.code])) }
            } else {
                recoBox.visibility = View.GONE
                recoCalBox.visibility = View.VISIBLE
                renderCalendar(history)
            }
        }
    }

    private fun shiftMonth(delta: Int) {
        var y = calYear; var m = calMonth + delta
        if (m < 1) { m = 12; y -= 1 }
        if (m > 12) { m = 1; y += 1 }
        calYear = y; calMonth = m
    }

    /** 月历视图：按日查看当日 Top10 快照 + 次日收益验证 */
    private fun renderCalendar(history: List<SsaRecoStore.DailyRecoSnapshot>) {
        val ctx = requireContext()
        val dark = com.chin.stockanalysis.config.UiTheme.isDark(ctx)
        val byDate = history.associateBy { it.date }
        if (calYear == 0) {
            val base = history.firstOrNull()?.date
                ?.let { runCatching { java.time.LocalDate.parse(it) }.getOrNull() }
                ?: java.time.LocalDate.now()
            calYear = base.year; calMonth = base.monthValue
        }
        if (calSelected == null) calSelected = history.firstOrNull()?.date
        recoCalBox.removeAllViews()

        // 汇总
        val allPicks = history.flatMap { it.picks }
        val filled = allPicks.filter { it.retPct != null }
        val winCnt = filled.count { it.retPct!! > 0 }
        val avgRet = if (filled.isNotEmpty()) filled.map { it.retPct!! }.average() else 0.0
        recoCalBox.addView(card { b ->
            b.addView(TextView(ctx).apply {
                text = "📊 ${history.size} 天快照 · ${filled.size} 只已结算 · 胜率 " +
                    "${if (filled.isNotEmpty()) winCnt * 100 / filled.size else 0}% · 均收益 ${"%.2f".format(avgRet)}%"
                textSize = 12f; setTextColor(BLACK)
            })
        })

        // 月历卡
        recoCalBox.addView(card { b ->
            fun nav(label: String, onClick: () -> Unit) = TextView(ctx).apply {
                text = label; textSize = 15f; setTextColor(BLUE)
                setPadding(dp(10), dp(2), dp(10), dp(2))
                setOnClickListener { onClick() }
            }
            val head = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            }
            head.addView(nav("◀") { shiftMonth(-1); renderCalendar(recoPipeline.store.loadHistory()) })
            head.addView(TextView(ctx).apply {
                text = "${calYear}年${calMonth}月"
                textSize = 14f; setTextColor(BLACK); gravity = Gravity.CENTER
                setTypeface(null, android.graphics.Typeface.BOLD)
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            })
            head.addView(nav("今") {
                val now = java.time.LocalDate.now()
                calYear = now.year; calMonth = now.monthValue
                renderCalendar(recoPipeline.store.loadHistory())
            })
            head.addView(nav("▶") { shiftMonth(1); renderCalendar(recoPipeline.store.loadHistory()) })
            b.addView(head)

            val week = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL }
            listOf("日", "一", "二", "三", "四", "五", "六").forEach { w ->
                week.addView(TextView(ctx).apply {
                    text = w; textSize = 10.5f; setTextColor(GRAY); gravity = Gravity.CENTER
                    layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
                })
            }
            b.addView(week)

            val first = java.time.LocalDate.of(calYear, calMonth, 1)
            val leading = first.dayOfWeek.value % 7
            val total = leading + first.lengthOfMonth()
            val padded = ((total + 6) / 7) * 7
            var row: LinearLayout? = null
            for (i in 0 until padded) {
                if (i % 7 == 0) {
                    row = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL }
                    b.addView(row!!)
                }
                if (i < leading || i >= total) {
                    row!!.addView(View(ctx).apply {
                        layoutParams = LinearLayout.LayoutParams(0, dp(46), 1f)
                    })
                } else {
                    val d = i - leading + 1
                    val dateStr = "%04d-%02d-%02d".format(calYear, calMonth, d)
                    row!!.addView(calendarCell(dateStr, d, byDate[dateStr], dark))
                }
            }
        })

        // 选中日详情
        val sel = calSelected
        recoCalBox.addView(card { b ->
            if (sel == null) {
                b.addView(TextView(ctx).apply {
                    text = "👆 点击上方日期，查看当日推荐快照与次日验证"; textSize = 12f; setTextColor(GRAY)
                })
                return@card
            }
            val snap = byDate[sel]
            if (snap == null) {
                b.addView(TextView(ctx).apply {
                    text = "📆 $sel\n该日无推荐快照（当日未执行「每日更新」）"; textSize = 12f; setTextColor(GRAY)
                })
                return@card
            }
            val settled = snap.picks.filter { it.retPct != null }
            val win = settled.count { it.retPct!! > 0 }
            val avg = if (settled.isNotEmpty()) settled.map { it.retPct!! }.average() else 0.0
            b.addView(TextView(ctx).apply {
                text = "📆 $sel · Top${snap.picks.size}"
                textSize = 13f; setTextColor(BLUE)
                setTypeface(null, android.graphics.Typeface.BOLD)
            })
            b.addView(TextView(ctx).apply {
                text = if (settled.isEmpty()) "⏳ 次日价格未出，暂无法验证"
                else "✅ 次日验证：$win/${settled.size} 上涨 · 均 ${"%.2f".format(avg)}%"
                textSize = 11.5f
                setTextColor(if (settled.isEmpty()) GRAY else if (avg > 0) RED else if (avg < 0) GREEN else GRAY)
            })
            snap.picks.forEach { p ->
                val name = recoNameCache[p.code] ?: p.code
                val (w, ac) = advWord(p.advice)
                val row = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                    setPadding(0, dp(3), 0, dp(3))
                }
                row.addView(TextView(ctx).apply {
                    text = "$name(${p.code})"; textSize = 11.5f; setTextColor(BLACK)
                    layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
                })
                row.addView(TextView(ctx).apply {
                    text = "$w ${fmt2(p.close)}"; textSize = 10.5f; setTextColor(ac)
                    setPadding(dp(4), 0, dp(4), 0)
                })
                row.addView(TextView(ctx).apply {
                    textSize = 11.5f
                    if (p.retPct != null) {
                        val r = p.retPct!!
                        text = "→ ${fmt2(p.nextClose!!)}  ${if (r > 0) "+" else ""}${"%.2f".format(r)}%"
                        setTextColor(if (r > 0) RED else if (r < 0) GREEN else GRAY)
                        setTypeface(null, android.graphics.Typeface.BOLD)
                    } else {
                        text = "⏳ 待验证"; setTextColor(GRAY)
                    }
                })
                row.setOnClickListener {
                    switchMode(0); codeInput.setText(p.code)
                    status("已载入 $name(${p.code})，分析中…"); onRun()
                }
                b.addView(row)
            }
        })
    }

    private fun calendarCell(
        dateStr: String, day: Int,
        snap: SsaRecoStore.DailyRecoSnapshot?,
        dark: Boolean
    ): View {
        val ctx = requireContext()
        val selected = dateStr == calSelected
        val hasSnap = snap != null
        val isToday = dateStr == java.time.LocalDate.now().toString()
        val fill = when {
            selected -> if (dark) "#1B3A5C" else "#BBDEFB"
            hasSnap -> if (dark) "#1C2833" else "#E8F2FB"
            else -> if (dark) "#1E1E1E" else "#FFFFFF"
        }
        val stroke = when {
            selected -> "#1565C0"
            hasSnap -> if (dark) "#2C4A63" else "#C5DFF5"
            else -> if (dark) "#2A2A2A" else "#F0F0F0"
        }
        val cell = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER
            background = roundedBg(fill, stroke, 6)
            layoutParams = LinearLayout.LayoutParams(0, dp(46), 1f).apply {
                setMargins(dp(1), dp(1), dp(1), dp(1))
            }
            setOnClickListener { calSelected = dateStr; renderCalendar(recoPipeline.store.loadHistory()) }
        }
        cell.addView(TextView(ctx).apply {
            text = day.toString(); textSize = 12f
            setTextColor(if (selected || isToday) BLUE else if (hasSnap) BLACK else GRAY)
            setTypeface(null, if (selected || isToday) android.graphics.Typeface.BOLD else android.graphics.Typeface.NORMAL)
        })
        if (snap != null) {
            val settled = snap.picks.filter { it.retPct != null }
            if (settled.isNotEmpty()) {
                val avg = settled.map { it.retPct!! }.average()
                cell.addView(TextView(ctx).apply {
                    text = (if (avg > 0) "+" else "") + "%.1f".format(avg)
                    textSize = 9f
                    setTextColor(if (avg > 0) RED else if (avg < 0) GREEN else GRAY)
                    setTypeface(null, android.graphics.Typeface.BOLD)
                })
            } else {
                cell.addView(TextView(ctx).apply {
                    text = "${snap.picks.size}只"; textSize = 9f; setTextColor(BLUE)
                })
            }
        }
        return cell
    }

    private fun recoChip(label: String, on: Boolean, onClick: () -> Unit): Button =
        Button(requireContext()).apply {
            text = label; textSize = 10.5f
            setTextColor(if (on) Color.WHITE else GRAY)
            setBackgroundColor(if (on) TEAL else Color.parseColor("#EFEFEF"))
            setPadding(dp(2), 0, dp(2), 0)
            layoutParams = LinearLayout.LayoutParams(0, dp(30), 1f).apply { marginEnd = dp(4) }
            setOnClickListener { onClick() }
        }

    private fun recoRow(c: SsaRecoStore.RecoCard, name: String, sector: String?): View {
        val ctx = requireContext()
        val s = c.snap
        val (w, ac, _) = advWord(s.advice)
        val p = s.params
        return card {
            // 行1：名称+代码 | 建议徽章
            val row1 = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            }
            val nameCol = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL;
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
            nameCol.addView(TextView(ctx).apply {
                text = "$name (${c.code})"; textSize = 15f; setTextColor(BLACK)
                setTypeface(typeface, Typeface.BOLD)
            })
            if (!sector.isNullOrBlank()) nameCol.addView(TextView(ctx).apply {
                text = "🏷 $sector"; textSize = 10.5f; setTextColor(Color.parseColor("#6D4C41"))
                setPadding(0, dp(1), 0, 0)
            })
            row1.addView(nameCol)
            row1.addView(TextView(ctx).apply {
                text = "▶ $w"; textSize = 15f; setTextColor(ac)
                setTypeface(typeface, Typeface.BOLD); setPadding(dp(8), 0, 0, 0)
            })
            it.addView(row1)
            // 行2：摘要
            it.addView(TextView(ctx).apply {
                text = "截至 ${s.date} 收盘 ${fmt2(s.close)} · ${labelCn(s.profile.label)} · " +
                    "t${p.trendShort}/${p.trendLong}+c${p.cycleL} 底仓${(p.baseFraction * 100).toInt()}%"
                textSize = 11f; setTextColor(GRAY); setPadding(0, dp(4), 0, 0)
            })
            // 行3：近30日建议命中摘要 + 建议5日均收益
            val hist = s.recentAdvices
            if (hist.isNotEmpty()) {
                val bh = hist.filter { it.advice == SsaHybridEngine.BUY && it.r3 != null }
                val sh = hist.filter { it.advice == SsaHybridEngine.SELL && it.r3 != null }
                val bHit = bh.count { (it.r3 ?: 0.0) > 0 }
                val sHit = sh.count { (it.r3 ?: 0.0) < 0 }
                it.addView(TextView(ctx).apply {
                    text = "近30日建议 ${hist.size} 条 · 买入3日命中 $bHit/${bh.size}" +
                        (if (sh.isNotEmpty()) " · 卖出3日命中 $sHit/${sh.size}" else "") +
                        " · 买5日均 ${pct(s.buyStat.avgRet5Pct)} · 卖5日均 ${pct(s.sellStat.avgRet5Pct)}"
                    textSize = 10.5f; setTextColor(GRAY); setPadding(0, dp(2), 0, dp(2))
                })
            }
            // 行3.5：近一月价格 + cycle 周期迷你图（快照自带 closes30/cy30Tail；旧存档为空则跳过）
            if (s.closes30.size >= 2) {
                it.addView(miniChart(s.closes30, s.cy30Tail))
                it.addView(TextView(ctx).apply {
                    text = "近30日 价格(黑实) + cycle周期(蓝虚) · ${cycleState(s.cy30Tail)}"
                    textSize = 10f; setTextColor(GRAY); setPadding(0, dp(1), 0, dp(2))
                })
            }
            // 行4：详情 / 报告
            val row4 = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL; setPadding(0, dp(4), 0, 0) }
            row4.addView(Button(ctx).apply {
                text = "📊 详情"; textSize = 11f; setTextColor(Color.WHITE); setBackgroundColor(TEAL)
                layoutParams = LinearLayout.LayoutParams(0, dp(32), 1f).apply { marginEnd = dp(6) }
                setOnClickListener {
                    switchMode(0)
                    codeInput.setText(c.code)
                    prefillParams(p)
                    optFit.isChecked = false   // 用卡片参数，避免寻优覆盖导致与荐股榜口径不一致
                    status("已载入 $name(${c.code}) 票性推荐参数，分析中…")
                    onRun()
                }
            })
            row4.addView(Button(ctx).apply {
                text = "📋 报告"; textSize = 11f; setTextColor(Color.WHITE)
                setBackgroundColor(Color.parseColor("#5D4037"))
                layoutParams = LinearLayout.LayoutParams(0, dp(32), 1f)
                setOnClickListener { showReportDialog(c.code, name, sector) }
            })
            it.addView(row4)
        }
    }

    // ─────────────────── 个股报告弹窗（板块 + 近一周消息 + AI 分析）───────────────────

    private fun showReportDialog(code: String, name: String, sector: String?) =
        com.chin.stockanalysis.common.StockReportHelper.showReportDialog(this, code, name, sector)

    /** 迷你图：近30日价格（黑实）+ L30 cycle（蓝虚线），各自 min-max 归一，轻量 Canvas 实现 */
    private fun miniChart(closes: List<Double>, cy: List<Double>): View {
        val ctx = requireContext()
        val v = MiniLineView(ctx)
        v.layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, dp(90)).apply { topMargin = dp(4) }
        val list = ArrayList<MiniLineView.Series>(2)
        list.add(MiniLineView.Series(closes, BLACK, 1.3f, dashed = false))
        if (cy.size >= 2) list.add(MiniLineView.Series(cy, BLUE, 1.0f, dashed = true))
        v.setData(list)
        return v
    }

    /** cycle 周期状态：近30日分位 + 3日斜率 → 阶段判定 */
    private fun cycleState(cy: List<Double>): String {
        if (cy.size < 6) return "数据不足"
        val lo = cy.min(); val sp = (cy.max() - lo).let { if (it < 1e-12) 1.0 else it }
        val pos = (cy.last() - lo) / sp
        val slope = cy.last() - cy[cy.size - 4]
        val phase = when {
            pos < 0.30 && slope > 0 -> "🟢谷底回升"
            pos < 0.30 -> "⚪低谷徘徊"
            pos > 0.70 && slope < 0 -> "🔴峰顶回落"
            pos > 0.70 -> "🟠高位钝化"
            slope > 0 -> "🔵上升段"
            else -> "⚫下降段"
        }
        return "周期位 ${(pos * 100).toInt()}% $phase"
    }

    /**
     * Top10 打分：委托给 [SsaRecoPipeline.recoScore]（UI 排序与日历归档共用同一口径）。
     */
    private fun recoScore(c: SsaRecoStore.RecoCard): Double = recoPipeline.recoScore(c)

    /** 🏆 今日最值得买入 Top10 卡片 */
    private fun top10Card(top10: List<SsaRecoStore.RecoCard>): View {
        val ctx = requireContext()
        val date = top10.maxOfOrNull { it.snap.date } ?: ""
        return card { box ->
            box.addView(TextView(ctx).apply {
                text = "🏆 今日最值得买入 Top10（$date）（买入/持有按打分排序）"
                textSize = 14f; setTextColor(ORANGE); setTypeface(typeface, Typeface.BOLD)
            })
            top10.forEachIndexed { i, c ->
                val s = c.snap
                val name = recoNameCache[c.code] ?: c.code
                val (w, ac, _) = advWord(s.advice)
                val row = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                    setPadding(0, dp(3), 0, dp(3))
                }
                row.addView(TextView(ctx).apply {
                    text = "${i + 1}. $name(${c.code})"
                    textSize = 12.5f; setTextColor(BLACK); setTypeface(typeface, Typeface.BOLD)
                    layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
                })
                row.addView(TextView(ctx).apply {
                    text = w; textSize = 12f; setTextColor(ac); setTypeface(typeface, Typeface.BOLD)
                })
                row.addView(TextView(ctx).apply {
                    text = " ★${fmt2(recoScore(c))}"
                    textSize = 12f; setTextColor(ORANGE); setTypeface(typeface, Typeface.BOLD)
                })
                box.addView(row)
                box.addView(TextView(ctx).apply {
                    text = "   买5日均 ${pct(s.buyStat.avgRet5Pct)} · 3日胜率 ${s.buyStat.win3Pct.toInt()}%" +
                        " · ${cycleState(s.cy30Tail)}"
                    textSize = 10f; setTextColor(GRAY)
                })
                row.setOnClickListener {
                    switchMode(0); codeInput.setText(c.code); prefillParams(s.params)
                    optFit.isChecked = false   // 用卡片参数，避免寻优覆盖导致与荐股榜口径不一致
                    status("已载入 $name(${c.code}) 参数，分析中…"); onRun()
                }
            }
        }
    }

    /** 全池参数重寻优确认 + 执行（未建档票自动补建后再寻优，可中断续跑） */
    private fun confirmReoptimize() {
        val ctx = requireContext()
        if (recoBusy) { status("荐股任务进行中，稍后再试"); return }
        android.app.AlertDialog.Builder(ctx)
            .setTitle("全池参数重寻优")
            .setMessage("先补齐池内未建档的票，再对每票跑参数网格扫描（trend×cycle×span），选历史最优参数并重建状态。\n\n荐股建议将改用寻优参数（与单票寻优同口径）。耗时取决于未建档数量，期间可正常退出，下次继续。")
            .setPositiveButton("开始") { _, _ -> runReoptimize() }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun runReoptimize() {
        recoBusy = true
        setRecoButtons(false)
        setTask(3, 0, 0, null, "补齐未建档")
        lifecycleScope.launch {
            try {
                status("⏳ 参数重寻优：先补齐未建档票…")
                val pool = currentPool()
                val changed = withContext(Dispatchers.IO) {
                    recoPipeline.ensureSeeded(pool) { d, t, c ->
                        launch { setTask(3, d + 1, t, c, "补建") }
                    }
                    recoPipeline.store.reoptimizeAll(only = pool) { d, t, c ->
                        launch { setTask(3, d, t, c, "寻优") }
                    }
                }
                finishTask("✅ 重寻优完成：$changed 票参数已更新")
                renderReco()
            } catch (e: kotlinx.coroutines.CancellationException) {
                taskPrefs.edit().putInt("last_kind", 3).apply()
                throw e
            } catch (e: Exception) {
                finishTask("⚠️ 重寻优中断：${e.message}（点「继续」可续跑）")
                taskPrefs.edit().putInt("last_kind", 3).apply()
                btnResume.visibility = View.VISIBLE
            } finally {
                recoBusy = false; setRecoButtons(true)
            }
        }
    }

    /** 📈 荐股准确性报告：总报告（全历史统计）+ 周报（近6周按周分组） */
    private fun showRecoReport() {
        val ctx = requireContext()
        val pool = HistoricalDataFetcher.getCoreStockPool(ctx)
        val cards = runCatching { recoPipeline.store.loadLatestCards() }.getOrDefault(emptyList())
            .filter { pool.isEmpty() || it.code in pool }
        if (cards.isEmpty()) { status("暂无荐股卡片，请先「全量构建」或「每日更新」"); return }
        // ── 总报告：聚合 AdviceStat（count 加权） ──
        data class Agg(var cnt: Int = 0, var w1: Double = 0.0, var w3: Double = 0.0, var r5: Double = 0.0)
        fun add(a: Agg, st: SsaHybridEngine.AdviceStat) {
            if (st.count <= 0) return
            a.cnt += st.count; a.w1 += st.win1Pct * st.count
            a.w3 += st.win3Pct * st.count; a.r5 += st.avgRet5Pct * st.count
        }
        val bAgg = Agg(); val sAgg = Agg(); val hpAgg = Agg(); val heAgg = Agg()
        cards.forEach { c ->
            add(bAgg, c.snap.buyStat); add(sAgg, c.snap.sellStat)
            add(hpAgg, c.snap.holdPosStat); add(heAgg, c.snap.holdEmptyStat)
        }
        fun fmtAgg(label: String, a: Agg, hitMode: Boolean): String {
            if (a.cnt == 0) return "$label：暂无样本"
            val w1 = a.w1 / a.cnt; val w3 = a.w3 / a.cnt; val r5 = a.r5 / a.cnt
            val m = if (hitMode) "1日涨 ${fmt2(w1)}% · 3日涨 ${fmt2(w3)}%" else
                "1日跌 ${fmt2(w1)}% · 3日跌 ${fmt2(w3)}%"
            return "$label：${a.cnt} 次 · $m · 5日均 ${pct(r5)}"
        }
        // ── 周报：recentAdvices 按 ISO 周（周一起）分组，取最近 6 周 ──
        val weekFmt = java.time.format.DateTimeFormatter.ISO_LOCAL_DATE
        val byWeek = java.util.TreeMap<String, MutableList<SsaHybridEngine.RecentAdvice>>()
        cards.forEach { c ->
            c.snap.recentAdvices.forEach { ra ->
                val wk = runCatching {
                    java.time.LocalDate.parse(ra.date, weekFmt)
                        .with(java.time.DayOfWeek.MONDAY).format(weekFmt)
                }.getOrNull() ?: return@forEach
                byWeek.getOrPut(wk) { mutableListOf() }.add(ra)
            }
        }
        val sb = StringBuilder()
        sb.append("【总报告 · 全历史建议统计（跨 ${cards.size} 票加权）】\n")
        sb.append(fmtAgg("买入", bAgg, true)).append("\n")
        sb.append(fmtAgg("卖出", sAgg, false)).append("\n")
        sb.append(fmtAgg("持有", hpAgg, true)).append("\n")
        sb.append(fmtAgg("观望", heAgg, false)).append("\n\n")
        sb.append("【周报 · 近6周建议准确性】\n")
        val weeks = byWeek.keys.toList().takeLast(6)
        if (weeks.isEmpty()) sb.append("暂无近期待验证建议\n")
        weeks.forEach { wk ->
            val list = byWeek[wk]!!
            val buys = list.filter { it.advice == SsaHybridEngine.BUY && it.r3 != null }
            val sells = list.filter { it.advice == SsaHybridEngine.SELL && it.r3 != null }
            val r5s = list.mapNotNull { it.r5 }
            sb.append("$wk 周 建议${list.size}条")
            if (buys.isNotEmpty())
                sb.append(" · 买3日命中 ${buys.count { (it.r3 ?: 0.0) > 0 }}/${buys.size}")
            if (sells.isNotEmpty())
                sb.append(" · 卖3日避跌 ${sells.count { (it.r3 ?: 0.0) < 0 }}/${sells.size}")
            if (r5s.isNotEmpty())
                sb.append(" · 5日均 ${pct(r5s.average())}")
            sb.append("\n")
        }
        sb.append("\n说明：买入命中=建议后3日收益>0；卖出避跌=建议后3日收益<0；r1/r3/r5 随每日更新逐步回填。")
        val tv = TextView(ctx).apply {
            text = sb.toString(); textSize = 12.5f; setTextColor(BLACK)
            typeface = Typeface.MONOSPACE
            setPadding(dp(14), dp(10), dp(14), dp(10))
        }
        android.app.AlertDialog.Builder(ctx)
            .setTitle("📈 荐股准确性报告（${cards.first().snap.date}）")
            .setView(ScrollView(ctx).apply { addView(tv) })
            .setPositiveButton("关闭", null)
            .show()
    }

    // ═══════════════════════ 板块分析 ═══════════════════════

    /** 板块趋势汇总：名称 + 成分股数 + 有荐股的成分数 + 买/卖/持有/观望计数 + 趋势分 */
    private data class SectorSummary(
        val name: String, val total: Int, val covered: Int,
        val buy: Int, val sell: Int, val hold: Int, val wait: Int,
        val score: Double
    )

    /** 渲染板块列表：从 sector_stocks 读全部板块→成分，与荐股卡片匹配，按趋势分降序 */
    private fun renderSectorList() {
        val ctx = requireContext()
        inSectorDetail = false
        sectorBox.removeAllViews()
        recoBox.visibility = View.GONE   // 板块分析时隐藏荐股列表
        lifecycleScope.launch {
            status("⏳ 加载板块成分与荐股数据…")
            val db = StockDatabase.getInstance(ctx)
            val (sectors, cards) = withContext(Dispatchers.IO) {
                val pairs = runCatching { db.sectorStockDao().getAllStockSectorPairs() }.getOrDefault(emptyList())
                val bySector = HashMap<String, MutableList<String>>()
                pairs.forEach { p ->
                    bySector.getOrPut(p.sector_name) { mutableListOf() }.add(p.stock_code)
                }
                // 只保留成分≥3 的板块（过滤零碎映射）
                val list = bySector.filter { it.value.size >= 3 }
                    .map { (name, codes) -> name to codes.distinct() }
                val c = runCatching { recoPipeline.store.loadLatestCards() }.getOrDefault(emptyList())
                list to c
            }
            // 返回荐股列表按钮
            val backRow = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL; setPadding(0, dp(2), 0, dp(4))
            }
            backRow.addView(Button(ctx).apply {
                text = "← 返回荐股列表"; textSize = 11f; setTextColor(Color.WHITE); setBackgroundColor(BLUE)
                layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, dp(34))
                setOnClickListener { recoBox.visibility = View.VISIBLE; sectorBox.removeAllViews() }
            })
            backRow.addView(Button(ctx).apply {
                text = "🌊 周期排行"; textSize = 11f; setTextColor(Color.WHITE); setBackgroundColor(TEAL)
                layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, dp(34))
                    .apply { marginStart = dp(6) }
                setOnClickListener { renderSectorCycle() }
            })
            sectorBox.addView(backRow)
            val cardMap = cards.associateBy { it.code }
            val summaries = sectors.map { (name, codes) ->
                var buy = 0; var sell = 0; var hold = 0; var wait = 0
                codes.forEach { code ->
                    when (cardMap[code]?.snap?.advice) {
                        SsaHybridEngine.BUY -> buy++
                        SsaHybridEngine.SELL -> sell++
                        SsaHybridEngine.HOLD_POS -> hold++
                        SsaHybridEngine.HOLD_EMPTY -> wait++
                    }
                }
                val covered = buy + sell + hold + wait
                // 趋势分：(买-卖)/覆盖数，乘100便于显示；覆盖为0则-100（排末尾）
                val score = if (covered > 0) (buy - sell) * 100.0 / covered else -100.0
                SectorSummary(name, codes.size, covered, buy, sell, hold, wait, score)
            }.sortedWith(compareByDescending<SectorSummary> { it.score }.thenBy { it.name })
            // 标题 + 统计
            sectorBox.addView(cardTitle("📊 板块趋势分析（${summaries.size} 个板块 · 按荐股趋势分降序）"))
            sectorBox.addView(hint("趋势分 = (买入数 − 卖出数) ÷ 有荐股成分数 × 100；" +
                "仅统计有荐股快照的成分股（需先完成全量构建）。点击板块查看成分股，点击成分股进入单票分析。"))
            if (summaries.isEmpty()) {
                sectorBox.addView(hint("⚠️ sector_stocks 无板块数据，请先在「数据」页预热板块成分，或完成荐股全量构建。"))
                status("")
                return@launch
            }
            // 板块列表
            summaries.forEachIndexed { i, s ->
                sectorBox.addView(card {
                    val row = LinearLayout(ctx).apply {
                        orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                        setPadding(0, dp(4), 0, dp(2))
                    }
                    row.addView(TextView(ctx).apply {
                        text = "${i + 1}"; textSize = 13f; setTextColor(GRAY)
                        layoutParams = LinearLayout.LayoutParams(dp(28), LinearLayout.LayoutParams.WRAP_CONTENT)
                    })
                    row.addView(TextView(ctx).apply {
                        text = s.name; textSize = 14f; setTextColor(BLACK)
                        setTypeface(typeface, Typeface.BOLD)
                        layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
                    })
                    val sc = when {
                        s.score > 20 -> GREEN
                        s.score > 0 -> Color.parseColor("#43A047")
                        s.score == 0.0 -> GRAY
                        s.score > -20 -> Color.parseColor("#E65100")
                        else -> RED
                    }
                    row.addView(TextView(ctx).apply {
                        text = "%+.0f".format(s.score); textSize = 14f; setTextColor(sc)
                        setTypeface(typeface, Typeface.BOLD); setPadding(dp(8), 0, dp(8), 0)
                    })
                    it.addView(row)
                    it.addView(TextView(ctx).apply {
                        text = "成分 ${s.total} · 已覆盖 ${s.covered} · " +
                            "🟢买入 ${s.buy} · 🔴卖出 ${s.sell} · 🔵持有 ${s.hold} · ⚪观望 ${s.wait}"
                        textSize = 10.5f; setTextColor(GRAY)
                    })
                }.apply {
                    setOnClickListener { renderSectorDetail(s) }
                })
            }
            status("板块分析完成：${summaries.size} 个板块")
        }
    }

    // ═══════════════ 板块周期排行（板块分类 × 混合策略 SSA） ═══════════════

    private data class SectorCycleRow(
        val name: String, val members: Int, val score: Double,
        val advice: Int, val posPct: Int, val slopeUp: Boolean, val bull: Boolean,
        val closes30: List<Double>, val cy30: List<Double>, val date: String
    )

    /** 板块周期排行视图：板块指数（成分等权日收益累乘）跑混合策略，按周期评分排队 */
    private fun renderSectorCycle(force: Boolean = false) {
        val ctx = requireContext()
        inSectorDetail = false
        sectorBox.removeAllViews()
        recoBox.visibility = View.GONE
        lifecycleScope.launch {
            val cacheFile = java.io.File(ctx.filesDir, "ssa_sector_cycle.json")
            val today = java.time.LocalDate.now().toString()
            var rows: List<SectorCycleRow>? = null
            if (!force) {
                val cached = withContext(Dispatchers.IO) {
                    runCatching { org.json.JSONObject(cacheFile.readText()) }.getOrNull()
                }
                if (cached != null && cached.optString("date") == today)
                    rows = parseSectorCycleCache(cached)
            }
            if (rows == null) {
                status("⏳ 板块周期计算中（解析成分股K线 + SSA，首次约 1~2 分钟）…")
                rows = withContext(Dispatchers.Default) { computeSectorCycles() }
                if (!rows.isNullOrEmpty()) withContext(Dispatchers.IO) {
                    runCatching { cacheFile.writeText(buildSectorCycleCache(today, rows!!).toString()) }
                }
            }
            // 返回行
            val backRow = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL; setPadding(0, dp(2), 0, dp(4))
            }
            backRow.addView(Button(ctx).apply {
                text = "← 返回荐股"; textSize = 11f; setTextColor(Color.WHITE); setBackgroundColor(BLUE)
                layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, dp(34))
                setOnClickListener { recoBox.visibility = View.VISIBLE; sectorBox.removeAllViews() }
            })
            backRow.addView(Button(ctx).apply {
                text = "🔥 趋势热度"; textSize = 11f; setTextColor(Color.WHITE)
                setBackgroundColor(Color.parseColor("#5C6BC0"))
                layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, dp(34))
                    .apply { marginStart = dp(6) }
                setOnClickListener { renderSectorList() }
            })
            backRow.addView(Button(ctx).apply {
                text = "↻ 重算"; textSize = 11f; setTextColor(Color.WHITE); setBackgroundColor(GRAY)
                layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, dp(34))
                    .apply { marginStart = dp(6) }
                setOnClickListener { renderSectorCycle(force = true) }
            })
            sectorBox.addView(backRow)
            if (rows.isNullOrEmpty()) {
                sectorBox.addView(hint("⚠️ 板块周期计算无结果：需先完成荐股全量构建（成分K线来自荐股存档）。"))
                status("")
                return@launch
            }
            sectorBox.addView(cardTitle("🌊 板块周期排行（${rows!!.size} 个板块 · 按周期评分降序）"))
            sectorBox.addView(hint("板块走势 = 成分股等权日收益累乘指数，跑混合策略（t10/30+c30）。" +
                "评分 = 周期低位(40) + 周期上行(20) + 趋势多头(20) + 建议(买20/持10)；越高越值得介入。点击板块看成分股。"))
            rows!!.forEachIndexed { i, r ->
                sectorBox.addView(card { box ->
                    val head = LinearLayout(ctx).apply {
                        orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                    }
                    head.addView(TextView(ctx).apply {
                        text = "${i + 1}"; textSize = 13f; setTextColor(GRAY)
                        layoutParams = LinearLayout.LayoutParams(dp(28), LinearLayout.LayoutParams.WRAP_CONTENT)
                    })
                    head.addView(TextView(ctx).apply {
                        text = r.name; textSize = 14f; setTextColor(BLACK)
                        setTypeface(typeface, Typeface.BOLD)
                        layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
                    })
                    val (w, ac, _) = advWord(r.advice)
                    head.addView(TextView(ctx).apply {
                        text = w; textSize = 11.5f; setTextColor(ac); setTypeface(typeface, Typeface.BOLD)
                    })
                    head.addView(TextView(ctx).apply {
                        text = " ★${fmt2(r.score)}"; textSize = 14f
                        setTextColor(if (r.score >= 60) GREEN else if (r.score >= 40) ORANGE else GRAY)
                        setTypeface(typeface, Typeface.BOLD)
                    })
                    box.addView(head)
                    box.addView(TextView(ctx).apply {
                        text = "成分 ${r.members} · 周期位 ${r.posPct}% " +
                            (if (r.slopeUp) "↗上行" else "↘下行") +
                            (if (r.bull) " · 趋势多头" else " · 趋势空头") + " · ${r.date}"
                        textSize = 10.5f; setTextColor(GRAY)
                    })
                    if (r.closes30.size >= 2) box.addView(miniChart(r.closes30, r.cy30))
                }.apply {
                    setOnClickListener {
                        renderSectorDetail(SectorSummary(r.name, r.members, 0, 0, 0, 0, 0, r.score), fromCycle = true)
                    }
                })
            }
            status("板块周期排行完成：${rows!!.size} 个板块（${rows!![0].date}）")
        }
    }

    /** 计算全部板块的周期评分：成分股 close（荐股存档）→ 等权指数 → SsaHybridEngine.run */
    private suspend fun computeSectorCycles(): List<SectorCycleRow>? {
        val ctx = context ?: return null
        val db = StockDatabase.getInstance(ctx)
        val pairs = withContext(Dispatchers.IO) {
            runCatching { db.sectorStockDao().getAllStockSectorPairs() }.getOrDefault(emptyList())
        }
        if (pairs.isEmpty()) return null
        val bySector = LinkedHashMap<String, MutableList<String>>()
        pairs.forEach { p -> bySector.getOrPut(p.sector_name) { mutableListOf() }.add(p.stock_code) }
        // 读成分股全历史 close 序列（升序）
        val seqs = HashMap<String, List<Pair<String, Double>>>()
        bySector.values.flatten().distinct().forEach { code ->
            val st = runCatching { recoPipeline.store.loadState(code) }.getOrNull() ?: return@forEach
            if (st.bars.size >= 130) seqs[code] = st.bars.map { it.date to it.close }
        }
        val params = SsaHybridEngine.Params(
            trendShort = 10, trendLong = 30, cycleL = 30, fastErThr = 0.0, fastDonN = 0)
        val out = ArrayList<SectorCycleRow>()
        bySector.forEach { (name, codes0) ->
            val codes = codes0.distinct().filter { seqs.containsKey(it) }
            if (codes.size < 3) return@forEach
            val axis = java.util.TreeSet<String>()
            codes.forEach { c -> seqs[c]!!.forEach { axis.add(it.first) } }
            if (axis.size < 150) return@forEach
            val win = axis.toList().takeLast(430)
            val n = win.size
            // 成分价矩阵（forward-fill）
            val mat = Array(codes.size) { DoubleArray(n) { Double.NaN } }
            codes.forEachIndexed { j, c ->
                val seq = seqs[c]!!
                var last = Double.NaN; var k = 0
                while (k < seq.size && seq[k].first < win[0]) { last = seq[k].second; k++ }
                for (i in 0 until n) {
                    while (k < seq.size && seq[k].first <= win[i]) { last = seq[k].second; k++ }
                    mat[j][i] = last
                }
            }
            // 等权日收益累乘 → 板块指数
            val idx = DoubleArray(n) { 1000.0 }
            for (i in 1 until n) {
                var s = 0.0; var cnt = 0
                for (j in mat.indices) {
                    val a = mat[j][i - 1]; val b = mat[j][i]
                    if (!a.isNaN() && !b.isNaN() && a > 0) { s += b / a - 1.0; cnt++ }
                }
                idx[i] = idx[i - 1] * (1.0 + if (cnt > 0) s / cnt else 0.0)
            }
            val tail = minOf(400, n)
            if (tail < 130) return@forEach   // SSA run 最低要求 max(L)+30=120，留余量
            val off = n - tail
            val bars = ArrayList<SsaHybridEngine.Bar>(tail)
            for (i in off until n) {
                val prev = if (i > 0) idx[i - 1] else idx[i]
                bars.add(SsaHybridEngine.Bar(win[i], prev, maxOf(prev, idx[i]), minOf(prev, idx[i]), idx[i]))
            }
            val r = runCatching { SsaHybridEngine.run(bars, params) }.getOrNull() ?: return@forEach
            val cyAll = r.cycleLine.filter { !it.isNaN() }
            if (cyAll.size < 10) return@forEach
            val cyTail = cyAll.takeLast(60)
            val last = cyTail.last()
            val pos = cyTail.count { it < last }.toDouble() / cyTail.size
            val slopeUp = cyTail.size >= 4 && last > cyTail[cyTail.size - 4]
            val ts = r.trendShortLine.lastOrNull { !it.isNaN() } ?: Double.NaN
            val tl = r.trendLongLine.lastOrNull { !it.isNaN() } ?: Double.NaN
            val bull = !ts.isNaN() && !tl.isNaN() && ts > tl
            val score = (1 - pos) * 40 + (if (slopeUp) 20.0 else 0.0) + (if (bull) 20.0 else 0.0) +
                when (r.latestAdvice) {
                    SsaHybridEngine.BUY -> 20.0
                    SsaHybridEngine.HOLD_POS -> 10.0
                    else -> 0.0
                }
            out.add(SectorCycleRow(
                name = name, members = codes.size, score = score, advice = r.latestAdvice,
                posPct = (pos * 100).toInt(), slopeUp = slopeUp, bull = bull,
                closes30 = bars.map { it.close }.takeLast(30), cy30 = cyAll.takeLast(30),
                date = win.last()
            ))
        }
        return out.sortedByDescending { it.score }
    }

    private fun buildSectorCycleCache(today: String, rows: List<SectorCycleRow>): org.json.JSONObject {
        val arr = org.json.JSONArray()
        rows.forEach { r ->
            arr.put(org.json.JSONObject().apply {
                put("name", r.name); put("members", r.members); put("score", r.score)
                put("advice", r.advice); put("pos", r.posPct)
                put("up", r.slopeUp); put("bull", r.bull); put("d", r.date)
                put("closes", org.json.JSONArray().apply { r.closes30.forEach { put(it) } })
                put("cy", org.json.JSONArray().apply { r.cy30.forEach { put(it) } })
            })
        }
        return org.json.JSONObject().apply { put("date", today); put("rows", arr) }
    }

    private fun parseSectorCycleCache(o: org.json.JSONObject): List<SectorCycleRow> {
        val arr = o.optJSONArray("rows") ?: return emptyList()
        return (0 until arr.length()).map { i ->
            val it = arr.getJSONObject(i)
            fun arr2(key: String): List<Double> =
                it.optJSONArray(key)?.let { a -> (0 until a.length()).map { k -> a.getDouble(k) } } ?: emptyList()
            SectorCycleRow(
                name = it.getString("name"), members = it.getInt("members"),
                score = it.getDouble("score"), advice = it.getInt("advice"),
                posPct = it.getInt("pos"), slopeUp = it.getBoolean("up"),
                bull = it.getBoolean("bull"), closes30 = arr2("closes"), cy30 = arr2("cy"),
                date = it.getString("d")
            )
        }
    }

    /** 板块详情：显示该板块所有成分股的荐股卡片（买入优先排序） */
    private fun renderSectorDetail(s: SectorSummary, fromCycle: Boolean = false) {
        val ctx = requireContext()
        inSectorDetail = true
        sectorBox.removeAllViews()
        lifecycleScope.launch {
            val db = StockDatabase.getInstance(ctx)
            val codes = withContext(Dispatchers.IO) {
                runCatching { db.sectorStockDao().getStockCodesBySector(s.name) }.getOrDefault(emptyList())
            }
            val cards = withContext(Dispatchers.IO) {
                runCatching { recoPipeline.store.loadLatestCards() }.getOrDefault(emptyList())
            }
            val cardMap = cards.associateBy { it.code }
            // 标题 + 返回
            val head = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                setPadding(0, dp(4), 0, dp(4))
            }
            head.addView(Button(ctx).apply {
                text = "← 返回板块"; textSize = 11f; setTextColor(Color.WHITE); setBackgroundColor(BLUE)
                layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, dp(34))
                setOnClickListener { if (fromCycle) renderSectorCycle() else renderSectorList() }
            })
            head.addView(TextView(ctx).apply {
                text = "  ${s.name}（趋势分 %+.0f）".format(s.score)
                textSize = 14f; setTextColor(BLACK); setTypeface(typeface, Typeface.BOLD)
                setPadding(dp(8), 0, 0, 0)
            })
            sectorBox.addView(head)
            val order = mapOf(SsaHybridEngine.BUY to 0, SsaHybridEngine.SELL to 1,
                SsaHybridEngine.HOLD_POS to 2, SsaHybridEngine.HOLD_EMPTY to 3)
            val rows = codes.mapNotNull { code -> cardMap[code] }
                .sortedWith(compareBy({ order[it.snap.advice] ?: 9 }, { it.code }))
            // 名称解析
            val missing = rows.map { it.code }.filter { it !in recoNameCache }
            if (missing.isNotEmpty()) {
                withContext(Dispatchers.IO) {
                    missing.forEach { c ->
                        val nm = runCatching { db.stockBasicDao().getByCode(c)?.name }.getOrNull()
                        if (!nm.isNullOrBlank()) recoNameCache[c] = nm
                    }
                }
            }
            if (rows.isEmpty()) {
                sectorBox.addView(hint("⚠️ 该板块 ${codes.size} 只成分股均无荐股快照，请先完成全量构建。"))
            } else {
                sectorBox.addView(hint("共 ${rows.size}/${codes.size} 只成分股有荐股快照，点击「📊 详情」进入单票 SSA 分析。"))
                val secMissing = rows.map { it.code }.distinct().filter { it !in recoSectorCache }
                if (secMissing.isNotEmpty()) {
                    withContext(Dispatchers.IO) {
                        secMissing.forEach { c ->
                            recoSectorCache[c] = com.chin.stockanalysis.common.StockReportHelper.getSector(ctx, c)
                        }
                    }
                }
                rows.forEach { c ->
                    sectorBox.addView(recoRow(c, recoNameCache[c.code] ?: c.code, recoSectorCache[c.code]))
                }
            }
        }
    }

    private fun setRecoButtons(enabled: Boolean) {
        for (i in 0 until recoTools.childCount) (recoTools.getChildAt(i) as? Button)?.isEnabled = enabled
    }

    // ── 常驻进度：taskKind 1=构建 2=每日更新 3=寻优 ──

    private fun taskLabel(kind: Int) = when (kind) {
        1 -> "构建"; 2 -> "每日更新"; 3 -> "参数寻优"; else -> "任务"
    }

    /** 更新吸顶进度条（可从任意线程调用）；[phase] 为阶段名（补建/补拉/重放…） */
    private fun setTask(kind: Int, done: Int, total: Int, code: String? = null, phase: String? = null) {
        if (!isAdded) return
        taskPrefs.edit().putInt("last_kind", kind).apply()
        val pct = if (total > 0) (done * 100 / total).coerceIn(0, 100) else 0
        view?.post {
            recoSticky.visibility = View.VISIBLE
            pbReco.progress = pct
            recoProgTv.text = buildString {
                append("⏳ ").append(taskLabel(kind))
                if (!phase.isNullOrEmpty()) append("·").append(phase)
                if (total > 0) append("  $pct%  ($done/$total)")
                if (!code.isNullOrEmpty()) append("  $code")
            }
            btnResume.visibility = View.GONE
        }
    }

    /** 任务结束：清中断标记，进度 100%，提示结果 */
    private fun finishTask(msg: String) {
        taskPrefs.edit().remove("last_kind").apply()
        if (!isAdded) return
        view?.post {
            pbReco.progress = 100
            recoProgTv.text = msg
            btnResume.visibility = View.GONE
        }
    }

    /** 中断任务续跑：按上次任务类型重新启动（已完成的票不会重跑） */
    private fun onResumeTask() {
        when (taskPrefs.getInt("last_kind", 0)) {
            1 -> onRecoBuild()
            2 -> onRecoRefresh()
            3 -> confirmReoptimize()
            else -> status("无中断任务")
        }
    }

    /** 渲染中断续跑入口：上次任务未完成时显示「继续」按钮 */
    private fun renderResumeHint(built: Int, total: Int) {
        val last = taskPrefs.getInt("last_kind", 0)
        val needResume = last != 0 && (last == 3 || built < total)
        if (!needResume || recoBusy) { btnResume.visibility = View.GONE; return }
        val pct = if (total > 0) (built * 100 / total).coerceIn(0, 100) else 0
        pbReco.progress = pct
        recoProgTv.text = "⏸ 上次「${taskLabel(last)}」中断：已建 $built/$total，可继续（已完成的票不会重跑）"
        btnResume.text = "⏵ 继续${taskLabel(last)}"
        btnResume.visibility = View.VISIBLE
    }

    /** 全量构建：核心池逐票识别票性→锁定推荐参数→seed 落盘（幂等可续跑可中断） */
    private fun onRecoBuild() {
        if (recoBusy) return
        // 从内置池重塑（已是沪深主板行业热门池），覆盖旧活池，排除创业板/科创板
        val codes = HistoricalDataFetcher.resetCorePoolFromAsset(requireContext()).sorted()
        if (codes.isEmpty()) { status("⚠️ 核心池为空，请检查 assets/core_stock_pool.json"); return }
        recoBusy = true; setRecoButtons(false)
        val builtBefore = recoPipeline.store.loadIndex().keys.count { it in codes.toSet() }
        setTask(1, builtBefore, codes.size)
        status("⏳ 全量构建 ${codes.size} 票启动（可离开页面中断，进度已存档）…")
        lifecycleScope.launch {
            try {
                val done = recoPipeline.buildAll(codes, isCancelled = { !isActive },
                    onProgress = { d, t, c -> setTask(1, builtBefore + d, codes.size, c) })
                finishTask("✅ 全量构建完成（本次新建 $done 票，共 $builtBefore+$done/${codes.size}）")
                renderReco()
            } catch (e: kotlinx.coroutines.CancellationException) {
                // 中断（离开页面/进程回收）：保留标记，下次进入显示「继续」
                taskPrefs.edit().putInt("last_kind", 1).apply()
                throw e
            } catch (e: Exception) {
                finishTask("⚠️ 构建中断：${e.message}（点「继续」可续跑）")
                taskPrefs.edit().putInt("last_kind", 1).apply()
                btnResume.visibility = View.VISIBLE
            } finally {
                recoBusy = false; setRecoButtons(true)
            }
        }
    }

    /** 每日更新：自动补建池内未建档票 → 并行补拉缺口日线 → 增量步进（幂等可续跑） */
    private fun onRecoRefresh() {
        if (recoBusy) return
        recoBusy = true; setRecoButtons(false)
        setTask(2, 0, 0, null, "检查缺口")
        status("⏳ 每日更新启动：检查未建档/缺口…")
        lifecycleScope.launch {
            try {
                val pool = currentPool()
                if (pool.isEmpty()) { finishTask("⚠️ 核心池为空，请检查 assets/core_stock_pool.json"); return@launch }
                val built = withContext(Dispatchers.IO) {
                    recoPipeline.store.loadIndex().keys.count { it in pool }
                }
                if (built < pool.size) setTask(2, built, pool.size, null, "补建")
                val cards = recoPipeline.refreshAll(
                    only = pool,
                    isCancelled = { !isActive },
                    onSeed = { d, t, c -> setTask(2, d + 1, t, c, "补建") },
                    onFetch = { d, t -> setTask(2, d, t, null, "补拉日线") },
                    onUpdate = { d, t, c -> setTask(2, d, t, c, "重放") })
                finishTask("✅ 每日更新完成（${cards.size} 份卡片）")
                renderReco()
            } catch (e: kotlinx.coroutines.CancellationException) {
                taskPrefs.edit().putInt("last_kind", 2).apply()
                throw e
            } catch (e: Exception) {
                finishTask("⚠️ 更新中断：${e.message}（点「继续」可续跑）")
                taskPrefs.edit().putInt("last_kind", 2).apply()
                btnResume.visibility = View.VISIBLE
            } finally {
                recoBusy = false; setRecoButtons(true)
            }
        }
    }

    // ── 荐股状态备份/恢复（防卸载重装丢失，zip 约 5~10MB） ──

    private fun onRecoBackupPick() {
        lifecycleScope.launch {
            val n = withContext(Dispatchers.IO) { recoPipeline.store.stateCount() }
            if (n == 0) { status("⚠️ 尚无荐股状态可备份"); return@launch }
            val ts = java.text.SimpleDateFormat("yyyyMMdd_HHmm", java.util.Locale.CHINA)
                .format(java.util.Date())
            backupLauncher.launch("ssa_reco_backup_$ts.zip")
        }
    }

    private fun onBackupTo(uri: android.net.Uri) {
        lifecycleScope.launch {
            try {
                status("⏳ 备份打包中…")
                val n = withContext(Dispatchers.IO) {
                    requireContext().contentResolver.openOutputStream(uri)?.use {
                        recoPipeline.store.exportZip(it)
                    } ?: throw IllegalStateException("无法写入所选位置")
                }
                status("✅ 备份完成：$n 个状态文件已写入所选位置（可在文件管理器查看）")
            } catch (e: Exception) {
                status("⚠️ 备份失败：${e.message}")
            }
        }
    }

    private fun confirmRestore(uri: android.net.Uri) {
        lifecycleScope.launch {
            val n = withContext(Dispatchers.IO) { recoPipeline.store.stateCount() }
            androidx.appcompat.app.AlertDialog.Builder(requireContext())
                .setTitle("📥 恢复荐股备份")
                .setMessage("将用备份文件覆盖当前荐股状态（当前已建 $n 票将被整体替换，中断安全）。确定继续？")
                .setPositiveButton("恢复") { _, _ -> doRestore(uri) }
                .setNegativeButton("取消", null)
                .show()
        }
    }

    private fun doRestore(uri: android.net.Uri) {
        lifecycleScope.launch {
            try {
                status("⏳ 恢复解包中…")
                val n = withContext(Dispatchers.IO) {
                    requireContext().contentResolver.openInputStream(uri)?.use {
                        recoPipeline.store.importZip(it)
                    } ?: throw IllegalStateException("无法读取所选文件")
                }
                recoNameCache.clear()
                recoFilter = -1; recoProfFilter = "ALL"
                status("✅ 恢复完成：$n 个状态文件，列表已刷新")
                renderReco()
            } catch (e: Exception) {
                status("⚠️ 恢复失败：${e.message}")
            }
        }
    }

    /** 按界面开关收敛参数：快通道已下线（固定清零）；「仅 cycle 拐点」直接透传 */
    private fun withFast(p: SsaHybridEngine.Params): SsaHybridEngine.Params =
        p.copy(fastErThr = 0.0, fastDonN = 0, cycleOnly = cycCh.isChecked)

    /** 自动配参后把推荐值写回输入框（K线根数不动） */
    private fun prefillParams(p: SsaHybridEngine.Params) {
        etShort.setText(p.trendShort.toString())
        etLong.setText(p.trendLong.toString())
        etCycle.setText(p.cycleL.toString())
        etEma.setText(p.smoothSpan.toString())
        etBase.setText((p.baseFraction * 100).toInt().toString())
    }

    private fun labelCn(label: String) = when (label) {
        "TREND" -> "趋势票"
        "OSCILLATION" -> "窄幅震荡票"
        "SLOWBULL" -> "慢牛票"
        else -> "震荡混合票"
    }

    private fun render(name: String, code: String, r: SsaHybridEngine.Result, hourly: Boolean = false) {
        resultBox.removeAllViews()

        // ① 次日建议大卡
        resultBox.addView(card {
            it.addView(cardTitle("🧭 次日操作建议（截至 ${r.latestDate} 收盘 ${fmt2(r.latestClose)}）"))
            val (word, color, desc) = when (r.latestAdvice) {
                SsaHybridEngine.BUY -> Quad("买 入", GREEN,
                    "短trend斜率转正（或多头窗口中 cycle 谷底确认）→ 次日开盘可买入")
                SsaHybridEngine.SELL -> Quad("卖 出", RED,
                    "cycle 峰顶/高位钝化拐头止盈（或 trend 死叉兜底离场）→ 次日开盘卖出")
                SsaHybridEngine.HOLD_POS -> Quad("持 有", BLUE, "波段未结束/仅剩底仓，持仓不动（底仓等死叉才清）")
                else -> Quad("观 望", GRAY, "无趋势/无买点信号，空仓等待")
            }
            it.addView(TextView(requireContext()).apply {
                text = word; textSize = 30f; setTextColor(color)
                setTypeface(typeface, Typeface.BOLD); gravity = Gravity.CENTER
                setPadding(0, dp(10), 0, dp(4))
            })
            it.addView(TextView(requireContext()).apply {
                text = "$name($code)　$desc"; textSize = 12f; setTextColor(BLACK)
                gravity = Gravity.CENTER; setPadding(dp(6), dp(2), dp(6), dp(8))
            })
        })

        // ② 票性识别（PC 172 票报告结论固化）
        val pf = r.profile
        resultBox.addView(card {
            it.addView(cardTitle("🏷️ 票性识别（L30+EMA2 固定口径 · 滞后5日无未来函数）"))
            val (word, color, tip) = when (pf.label) {
                "TREND" -> Quad("趋势票", GREEN,
                    "全池50只趋势票验证：买入建议5日均收益+1.69%（四类建议中最强），趋势票买信号可较高信任；" +
                        "参数可用 短5/长10+周期60（趋势票固定参数中位+36.3%）；" +
                        "不建议加底仓——底仓越重回撤越深（满仓底仓回撤中位-49.8% vs 纯波段-26.9%）。")
                "MIXED" -> Quad("震荡混合票", ORANGE,
                    "全池120只混合票验证：买入建议胜率仅50%（5日均+0.66%）建议轻仓试错；" +
                        "卖出建议价值最大（卖后5日均-0.40%避跌明显）；" +
                        "固定参数在全池为负收益，务必先用本页回测挑选本票参数。")
                "OSCILLATION" -> Quad("窄幅震荡票", GRAY,
                    "买卖信号质量均弱（买入5日均-0.05%），建议以观望为主，降低操作频率。")
                else -> Quad("慢牛票", BLUE,
                    "买持优于频繁波段（峰顶止盈易卖早，卖后5日基本持平）；" +
                        "如需操作，小底仓+低频波段更稳。")
            }
            it.addView(TextView(requireContext()).apply {
                text = word; textSize = 22f; setTextColor(color)
                setTypeface(typeface, Typeface.BOLD); gravity = Gravity.CENTER
                setPadding(0, dp(8), 0, dp(4))
            })
            it.addView(statGrid(listOf(
                "高噪后3日均" to pct(pf.hi3),
                "高噪后5日均" to pct(pf.hi5),
                "超跌后5日均" to pct(pf.lo5),
                "周期振幅比" to "%.1f%%".format(pf.cycAmp * 100)
            )))
            it.addView(TextView(requireContext()).apply {
                text = "口径：hi5>0.6 且振幅>4% → 趋势；hi5<-0.2 且振幅<3% → 震荡；" +
                    "-0.2≤hi5<0.4 且振幅<2.5% → 慢牛；其余混合。" +
                    "高噪样本 ${pf.hiCount} 个 / 超跌样本 ${pf.loCount} 个。$tip"
                textSize = 10.5f; setTextColor(GRAY); setPadding(dp(4), dp(6), dp(4), dp(2))
            })
        })

        // ③ 建议命中率
        resultBox.addView(card {
            it.addView(cardTitle("🎯 建议滚动命中率（次日开盘成交）"))
            it.addView(table(listOf(
                listOf("建议", "次数", "次日对", "3日对", "5日均收益"),
                adviceRow("买入", r.buyStat, true),
                adviceRow("卖出", r.sellStat, false),
                adviceRow("持有", r.holdPosStat, true),
                adviceRow("观望", r.holdEmptyStat, false)
            )))
        })

        // ④ 绩效
        val st = r.stats
        resultBox.addView(card {
            it.addView(cardTitle("📊 回测绩效（参数 t${r.params.trendShort}/${r.params.trendLong}+c${r.params.cycleL}" +
                " EMA${r.params.smoothSpan} 底仓${(r.params.baseFraction * 100).toInt()}%）"))
            it.addView(statGrid(listOf(
                "总收益" to pct(st.totalReturnPct),
                "买持基准" to pct(st.benchmarkReturnPct),
                "超额" to pct(st.excessReturnPct),
                "最大回撤" to pct(st.maxDrawdownPct),
                "交易笔数" to "${st.tradeCount} 笔",
                "胜率" to "%.1f%%".format(st.winRatePct),
                "盈亏比" to if (st.profitFactor.isInfinite()) "∞" else "%.2f".format(st.profitFactor),
                "均持仓" to "${st.avgHoldBars} 根K"
            )))
            it.addView(TextView(requireContext()).apply {
                text = "区间 ${st.startDate} ~ ${st.endDate}（${st.barCount} 根${if (hourly) "1H" else "日"}K）"
                textSize = 10f; setTextColor(GRAY); setPadding(dp(4), dp(6), dp(4), 0)
            })
        })

        // ⑤ 图（主图/副图联动：捏合缩放视口同步 + 十字光标竖线跨图）
        // 1H 模式：价格图只画价格 + 买卖点（不画 trend 双线），点击买卖点弹出该K详情卡
        val pointTv = TextView(requireContext()).apply {
            text = if (hourly) "👆 点击图中的买入/卖出点，查看该根K线详情" else ""
            textSize = 10.5f; setTextColor(GRAY)
            typeface = Typeface.MONOSPACE
            setPadding(dp(6), dp(6), dp(6), 0)
        }
        val pChart = priceChart(r, hourly)
        val cChart = lineChart(r) { _, _ -> null }
        val eChart = equityChart(r)
        // 右侧留白：lastX 之后多给 N 根的空间，便于把最后一根K拖到视野中间（三图一致，保持横轴对齐）
        val padBars = if (hourly) 15f else 10f
        listOf(pChart, cChart, eChart).forEach { ch ->
            // 三图横轴范围必须完全一致（auto 最小值会因 cycle 前段 NaN 被跳过而不同 → 窗口错位）
            ch.xAxis.axisMinimum = 0f
            ch.xAxis.axisMaximum = (r.bars.size - 1).toFloat() + padBars
        }
        // 首帧按可视窗口贴合 Y 轴（避免数据挤在中间、上下大片留白）
        pChart.post { fitYToVisible(pChart, force = true) }
        // 1H：点击（或十字光标扫过）买卖点所在K线时，更新下方详情卡
        linkCharts(
            listOf(pChart, cChart, eChart),
            onSelect = { src, idx ->
                if (hourly && src === pChart &&
                    r.trades.any { it.buyIndex == idx || it.sellIndex == idx }) {
                    pointTv.text = pointDesc(r, idx)
                }
            },
            onViewport = { src -> if (src === pChart) fitYToVisible(pChart) }
        )
        // 时间范围快捷：日线 全部/半年(120根)/三月(60根)；1H 全部/三月(240根)/一月(80根)
        val ranges: List<Pair<String, Int>> = if (hourly)
            listOf("全部" to 0, "三个月" to 240, "一个月" to 80)
        else
            listOf("全部" to 0, "半年" to 120, "三个月" to 60)
        val rangeRow = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER
            setPadding(dp(4), dp(2), dp(4), 0)
        }
        ranges.forEach { (label, cnt) ->
            rangeRow.addView(Button(requireContext()).apply {
                text = label; textSize = 11f; setTextColor(Color.WHITE)
                setBackgroundColor(if (cnt == 0) TEAL else Color.parseColor("#78909C"))
                layoutParams = LinearLayout.LayoutParams(0, dp(32), 1f)
                    .apply { marginStart = dp(4); marginEnd = dp(4) }
                setOnClickListener {
                    val total = r.bars.size
                    // 全部：显示到 axisMaximum（含 padBars 留白）；区间：最后一根K贴右侧留白前
                    val show = if (cnt <= 0) total.toFloat() + padBars else cnt.toFloat()
                    val from = if (cnt <= 0) 0f else (total - cnt).coerceAtLeast(0).toFloat()
                    listOf(pChart, cChart, eChart).forEach { ch ->
                        ch.setVisibleXRangeMaximum(show)
                        ch.moveViewToX(from)
                        ch.invalidate()
                    }
                    // 视口变了 → Y 轴贴合新区间
                    pChart.post { fitYToVisible(pChart, force = true) }
                }
            })
        }
        resultBox.addView(card {
            it.addView(cardTitle(if (hourly) "📈 1H 价格 + 买卖点" else "📈 价格 + trend 双线 + 买卖点"))
            it.addView(rangeRow)
            it.addView(pChart)
            if (hourly) it.addView(pointTv)
        })
        resultBox.addView(card {
            it.addView(cardTitle("🌊 周期分量 cycle L${r.params.cycleL}（EMA${r.params.smoothSpan}）+ 一阶速度(虚线)"))
            it.addView(cChart)
        })
        resultBox.addView(card {
            it.addView(cardTitle("💰 策略净值 vs 买持"))
            it.addView(eChart)
        })

        // ⑥ 交易明细
        resultBox.addView(card {
            it.addView(cardTitle("📝 交易明细（最多显示最近 40 笔）"))
            val head = listOf("#", "买入日", "买价", "方式", "卖出日", "卖价", "收益", "持仓", "离场")
            val rows = listOf(head) + r.trades.takeLast(40).mapIndexed { i, t ->
                listOf("${i + 1}", t.buyDate, fmt2(t.buyPrice), t.buyWhy, t.sellDate, fmt2(t.sellPrice),
                    pct(t.returnPct), "${t.barsHeld}", t.exitReason)
            }
            it.addView(table(rows))
        })

        // ⑦ 近30日建议验证（持仓跟踪：建议 vs 实际）
        val rec = r.recentAdvices.filter { it.r1 != null } // 只显示已收盘可验证的行（最新一条待验证）
        if (rec.isNotEmpty()) {
            val buyH = rec.filter { it.advice == SsaHybridEngine.BUY && it.r3 != null }
            val sellH = rec.filter { it.advice == SsaHybridEngine.SELL && it.r3 != null }
            resultBox.addView(card {
                it.addView(cardTitle("📜 近30日建议验证（t 收盘 → t+k 实际涨跌）"))
                val rows2 = mutableListOf(listOf("日期", "建议", "收盘", "次日%", "3日%", "5日%", "判定"))
                rec.reversed().forEach { a ->
                    val (w, _, _) = advWord(a.advice)
                    val r3 = a.r3
                    val judge = when {
                        r3 == null -> "…"
                        a.advice == SsaHybridEngine.BUY -> if (r3 > 0) "✅对" else "❌错"
                        a.advice == SsaHybridEngine.SELL -> if (r3 < 0) "✅对" else "❌错"
                        else -> "—"
                    }
                    rows2.add(listOf(a.date, w, fmt2(a.close),
                        a.r1?.let { "%+.2f".format(it) } ?: "-",
                        a.r3?.let { "%+.2f".format(it) } ?: "-",
                        a.r5?.let { "%+.2f".format(it) } ?: "-", judge))
                }
                it.addView(table(rows2))
                it.addView(TextView(requireContext()).apply {
                    text = "3日口径：买入命中 ${buyH.count { (it.r3 ?: 0.0) > 0 }}/${buyH.size}" +
                        " · 卖出命中 ${sellH.count { (it.r3 ?: 0.0) < 0 }}/${sellH.size}" +
                        "（确定性算法+锁定参数，历史建议与当日记录一致）"
                    textSize = 10f; setTextColor(GRAY); setPadding(dp(4), dp(6), dp(4), 0)
                })
            })
        }
    }

    private data class Quad(val a: String, val b: Int, val c: String)

    private fun adviceRow(label: String, s: SsaHybridEngine.AdviceStat, _up: Boolean) =
        listOf(label, "${s.count}", "%.0f%%".format(s.win1Pct), "%.0f%%".format(s.win3Pct), pct(s.avgRet5Pct))

    // ═══════════════════════ 图表 ═══════════════════════

    private var lastYFitAt = 0L

    /**
     * Y 轴贴合「当前可视窗口」的数据范围：拖动/缩放K线后不再上下大留白。
     * 取可视 X 区间内所有数据集的 y 极值，上下各留 6% 余量。
     */
    private fun fitYToVisible(chart: BarLineChartBase<*>, force: Boolean = false) {
        val data = chart.data ?: return
        if (data.dataSetCount == 0) return
        val now = System.currentTimeMillis()
        if (!force && now - lastYFitAt < 60) return
        lastYFitAt = now
        val l = chart.lowestVisibleX
        val r = chart.highestVisibleX
        if (r <= l) return
        var lo = Float.POSITIVE_INFINITY
        var hi = Float.NEGATIVE_INFINITY
        for (i in 0 until data.dataSetCount) {
            val ds = data.getDataSetByIndex(i) ?: continue
            val cnt = ds.entryCount
            for (j in 0 until cnt) {
                val e = ds.getEntryForIndex(j) ?: continue
                if (e.x < l - 0.5f || e.x > r + 0.5f) continue
                val y = e.y
                if (y.isNaN() || y.isInfinite()) continue
                if (y < lo) lo = y
                if (y > hi) hi = y
            }
        }
        if (lo > hi) return
        var span = hi - lo
        if (span < 1e-4f) span = kotlin.math.max(1f, kotlin.math.abs(hi) * 0.01f)
        val pad = span * 0.06f
        val newMin = lo - pad
        val newMax = hi + pad
        val ax = chart.axisLeft
        if (kotlin.math.abs(ax.axisMinimum - newMin) < span * 0.004f &&
            kotlin.math.abs(ax.axisMaximum - newMax) < span * 0.004f) return   // 变化微小不重绘
        ax.axisMinimum = newMin
        ax.axisMaximum = newMax
        chart.notifyDataSetChanged()
        chart.invalidate()
    }


    private fun baseChart(heightDp: Int = 230, setup: (LineChart) -> Unit): LineChart {
        val chart = LineChart(requireContext())
        chart.layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, dp(heightDp)
        ).apply { topMargin = dp(6) }
        chart.description.isEnabled = false
        chart.legend.textSize = 9f
        chart.setTouchEnabled(true); chart.isDragEnabled = true; chart.setScaleEnabled(true)
        chart.setPinchZoom(true)                  // 双指捏合缩放时间轴
        chart.isDoubleTapToZoomEnabled = false    // 双击缩放易误触 → 关（点击不再引起视口变化）
        chart.setAutoScaleMinMaxEnabled(false)    // 改由 fitYToVisible 精确贴合可视窗口（内置 autoScale 只在缩放时生效）
        chart.setVisibleXRangeMinimum(30f)        // 最多放大到 30 根K
        chart.axisRight.isEnabled = false
        chart.xAxis.position = XAxis.XAxisPosition.BOTTOM
        chart.xAxis.textSize = 8f
        chart.axisLeft.textSize = 9f
        // 三图绘图区（content 矩形）强制一致：Y 轴标签宽度不同会让 content 宽度/左边界不同，
        // 即使视口同步，十字竖线也会错开几像素
        chart.setViewPortOffsets(dp(48).toFloat(), dp(8).toFloat(), dp(8).toFloat(), dp(40).toFloat())
        // 创建时宽高=0，首次 layout 后重设一次偏移 —— 否则首帧 AUTO 模式渲染（无 Y 轴刻度），
        // 要等用户点击触发 invalidate 后才变回固定偏移，出现「初始图和点击后不一样」
        chart.addOnLayoutChangeListener(object : View.OnLayoutChangeListener {
            override fun onLayoutChange(v: View?, l: Int, t: Int, r: Int, b: Int,
                                        ol: Int, ot: Int, or2: Int, ob: Int) {
                if (r - l > 0) {
                    chart.setViewPortOffsets(dp(48).toFloat(), dp(8).toFloat(), dp(8).toFloat(), dp(40).toFloat())
                    chart.removeOnLayoutChangeListener(this)
                }
            }
        })
        setup(chart)
        return chart
    }

    /**
     * 十字光标统一样式：深灰粗实线（3dp，库内部 setHighlightLineWidth 入参为 dp）。
     * 逐条数据集统一设置 —— 高亮落在哪条数据集上都一样粗，不会出现「点到买卖点光标消失」。
     */
    private fun LineDataSet.crosshair(): LineDataSet = apply {
        highLightColor = Color.parseColor("#37474F")
        setHighlightLineWidth(3f)
        disableDashedHighlightLine()
        setDrawVerticalHighlightIndicator(true)
        setDrawHorizontalHighlightIndicator(true)
    }

    private fun dateFormatter(r: SsaHybridEngine.Result) = object : ValueFormatter() {
        override fun getFormattedValue(v: Float): String {
            val i = v.toInt()
            return if (i in r.bars.indices) r.bars[i].date.substring(4) else ""
        }
    }

    private fun priceChart(
        r: SsaHybridEngine.Result,
        simple: Boolean = false
    ): LineChart = baseChart(300) { chart ->
        val n = r.bars.size
        fun ds(vals: DoubleArray, label: String, color: Int, width: Float, skipNaN: Boolean = true): LineDataSet {
            val entries = ArrayList<Entry>()
            for (i in 0 until n) {
                val v = vals[i]
                if (skipNaN && v.isNaN()) continue
                entries.add(Entry(i.toFloat(), v.toFloat()))
            }
            return LineDataSet(entries, label).apply {
                this.color = color; lineWidth = width; setDrawCircles(false)
                setDrawValues(false); mode = LineDataSet.Mode.LINEAR
            }.crosshair()
        }
        val close = DoubleArray(n) { r.bars[it].close }
        val sets = ArrayList<com.github.mikephil.charting.interfaces.datasets.ILineDataSet>()
        sets.add(ds(close, "收盘", BLACK, 1.0f, false))
        if (!simple) {
            sets.add(ds(r.trendShortLine, "短trend", BLUE, 1.1f))
            sets.add(ds(r.trendLongLine, "长trend", ORANGE, 1.1f))
        }
        // 买卖点（A股习惯：红=买入，绿=卖出）
        val buys = ArrayList<Entry>(); val sells = ArrayList<Entry>()
        r.trades.forEach { t ->
            buys.add(Entry(t.buyIndex.toFloat(), t.buyPrice.toFloat()))
            sells.add(Entry(t.sellIndex.toFloat(), t.sellPrice.toFloat()))
        }
        sets.add(LineDataSet(buys, "买入").apply {
            setDrawValues(false); color = RED; setDrawCircles(true)
            setCircleColor(RED); circleRadius = 4f; lineWidth = 0f
        }.crosshair())
        sets.add(LineDataSet(sells, "卖出").apply {
            setDrawValues(false); color = GREEN; setDrawCircles(true)
            setCircleColor(GREEN); circleRadius = 4f; lineWidth = 0f
        }.crosshair())
        val data = LineData(sets)
        chart.data = data
        chart.xAxis.valueFormatter = dateFormatter(r)
        chart.invalidate()
    }

    /** 买卖点详情小卡文案：日期时间 + OHLC + 买卖价/原因 */
    private fun pointDesc(r: SsaHybridEngine.Result, idx: Int): String {
        val b = r.bars.getOrNull(idx) ?: return "—"
        val buy = r.trades.firstOrNull { it.buyIndex == idx }
        val sell = r.trades.firstOrNull { it.sellIndex == idx }
        return buildString {
            append("📌 ${b.date}\n")
            append("开 ${fmt2(b.open)}  高 ${fmt2(b.high)}  低 ${fmt2(b.low)}  收 ${fmt2(b.close)}\n")
            if (buy != null) append("🔴 买入 ${fmt2(buy.buyPrice)}  ·  ${buy.buyWhy}")
            if (buy != null && sell != null) append("\n")
            if (sell != null) append("🟢 卖出 ${fmt2(sell.sellPrice)}  ·  ${sell.exitReason}" +
                "  ·  收益 ${pct(sell.returnPct)}  持仓 ${sell.barsHeld} 根")
        }
    }

    private fun lineChart(r: SsaHybridEngine.Result, @Suppress("UNUSED_PARAMETER") unused: (Int, Int) -> Unit): LineChart =
        baseChart { chart ->
            val n = r.bars.size
            val entries = ArrayList<Entry>()
            val cycVals = ArrayList<Double>()
            for (i in 0 until n) if (!r.cycleLine[i].isNaN()) {
                entries.add(Entry(i.toFloat(), r.cycleLine[i].toFloat()))
                cycVals.add(r.cycleLine[i])
            }
            val ds = LineDataSet(entries, "cycle").apply {
                color = PURPLE; lineWidth = 1.0f; setDrawCircles(false); setDrawValues(false)
            }.crosshair()
            // 一阶速度导数 v[i]=cycle[i]−cycle[i−1]；量级远小于 cycle → 按 std 归一后同轴显示形状
            val rawVel = ArrayList<Entry>()
            val velVals = ArrayList<Double>()
            for (i in 1 until n) {
                val a = r.cycleLine[i - 1]; val b = r.cycleLine[i]
                if (!a.isNaN() && !b.isNaN()) {
                    rawVel.add(Entry(i.toFloat(), (b - a).toFloat()))
                    velVals.add(b - a)
                }
            }
            fun std(v: List<Double>): Double {
                if (v.size < 2) return 0.0
                val m = v.average()
                return kotlin.math.sqrt(v.sumOf { (it - m) * (it - m) } / (v.size - 1))
            }
            val k = std(velVals).let { if (it > 1e-12) std(cycVals) / it else 1.0 }
            val velNorm = ArrayList<Entry>(rawVel.size)
            rawVel.forEach { velNorm.add(Entry(it.x, (it.y * k).toFloat())) }
            val dsV = LineDataSet(velNorm, "速度Δcycle×归一").apply {
                color = TEAL; lineWidth = 0.9f; setDrawCircles(false); setDrawValues(false)
                enableDashedLine(6f, 4f, 0f)   // 虚线区分：上穿零=cycle加速向上，下穿=减速
            }.crosshair()
            chart.data = LineData(ds, dsV)
            chart.axisLeft.addLimitLine(LimitLine(0f, "").apply {
                lineColor = Color.parseColor("#CCCCCC"); lineWidth = 0.6f
                enableDashedLine(6f, 4f, 0f)
            })
            chart.xAxis.valueFormatter = dateFormatter(r)
            chart.invalidate()
        }

    /**
     * ## 主图/副图联动
     * - 捏合缩放/平移：任意图的手势把 X 视口（scaleX/transX）同步到其余图（Y 各自适应不复制）
     * - 十字光标：轻点或按住拖动出现（横线贴数据线、竖线为高亮指示线），
     *   任意图高亮变化时把同一 x 索引同步到其余图，竖线视觉上同时穿过主图与副图
     * - 单指拖动 = 十字扫描；双指 = 捏合缩放与平移
     */
    private fun linkCharts(
        charts: List<BarLineChartBase<*>>,
        onSelect: ((BarLineChartBase<*>, Int) -> Unit)? = null,
        onViewport: ((BarLineChartBase<*>) -> Unit)? = null
    ) {
        fun syncFrom(src: BarLineChartBase<*>) {
            val sv = FloatArray(9)
            src.viewPortHandler.matrixTouch.getValues(sv)
            // matrixTouch 作用在「value→px」之后的像素空间（Transformer: valueToPx → touch → offset），
            // 所以 scaleX 是缩放倍数、transX 是像素平移，不能把数据值直接当像素用。
            // 按可视跨度换算缩放、按左边界数据值反推平移，才能真正同窗口。
            val z = sv[Matrix.MSCALE_X]
            val sMin = src.xAxis.axisMinimum
            val sRange = src.xAxis.axisMaximum - sMin
            if (z <= 0f || sRange <= 0f) return
            val leftVal = src.lowestVisibleX
            charts.forEach { dst ->
                if (dst !== src) {
                    val vph = dst.viewPortHandler
                    val dm = Matrix(vph.matrixTouch)
                    val dv = FloatArray(9)
                    dm.getValues(dv)
                    val dMin = dst.xAxis.axisMinimum
                    val dRange = dst.xAxis.axisMaximum - dMin
                    if (dRange <= 0f) return@forEach
                    dv[Matrix.MSCALE_X] = z * dRange / sRange
                    dv[Matrix.MTRANS_X] =
                        -dv[Matrix.MSCALE_X] * (leftVal - dMin) * vph.contentWidth() / dRange
                    dm.setValues(dv)
                    vph.refresh(dm, dst, true)
                }
            }
        }
        var linkingHighlight = false
        charts.forEach { c ->
            c.setHighlightPerDragEnabled(false)   // 拖动 = 平移K线（十字光标仅单击触发）
            c.onChartGestureListener = object : OnChartGestureListener {
                override fun onChartGestureStart(me: MotionEvent?, lastPerformedGesture: ChartGesture?) {}
                override fun onChartGestureEnd(me: MotionEvent?, lastPerformedGesture: ChartGesture?) {
                    // 轻点/长按不改视口 → 跳过 syncFrom（否则 refresh+autoScale 会让其它图重算变形）
                    when (lastPerformedGesture) {
                        ChartGesture.SINGLE_TAP, ChartGesture.DOUBLE_TAP,
                        ChartGesture.LONG_PRESS, ChartGesture.NONE, null -> {}
                        else -> { syncFrom(c); onViewport?.invoke(c) }
                    }
                }
                override fun onChartLongPressed(me: MotionEvent?) {}
                override fun onChartDoubleTapped(me: MotionEvent?) {}
                override fun onChartSingleTapped(me: MotionEvent?) {}
                override fun onChartFling(me: MotionEvent?, me2: MotionEvent?, vx: Float, vy: Float) {}
                override fun onChartScale(me: MotionEvent?, scaleX: Float, scaleY: Float) {
                    syncFrom(c); onViewport?.invoke(c)
                }
                override fun onChartTranslate(me: MotionEvent?, dX: Float, dY: Float) {
                    syncFrom(c); onViewport?.invoke(c)
                }
            }
            c.setOnChartValueSelectedListener(object : OnChartValueSelectedListener {
                override fun onValueSelected(e: Entry, h: Highlight) {
                    if (linkingHighlight) return
                    linkingHighlight = true
                    charts.forEach { o ->
                        if (o !== c) {
                            // 用像素位置生成 Highlight：三参 highlightValue(x, dsi, ...) 构造的 Highlight
                            // dataIndex 恒为 -1，CombinedData.getEntryForHighlight 会 List.get(-1) 越界闪退
                            val pix = o.getTransformer(YAxis.AxisDependency.LEFT)
                                .getPixelForValues(h.x, 0f)
                            val px = pix.x.toFloat()
                            val content = o.viewPortHandler.contentRect
                            val hl = if (px >= content.left && px <= content.right)
                                o.getHighlightByTouchPoint(px, content.centerY()) else null
                            if (hl != null) o.highlightValue(hl, false)
                        }
                    }
                    linkingHighlight = false
                    onSelect?.invoke(c, e.x.toInt())
                }
                override fun onNothingSelected() {
                    if (linkingHighlight) return
                    linkingHighlight = true
                    charts.forEach { o -> if (o !== c) o.highlightValue(null, false) }
                    linkingHighlight = false
                }
            })
        }
    }

    private fun equityChart(r: SsaHybridEngine.Result): LineChart = baseChart { chart ->
        val n = r.bars.size
        val e1 = ArrayList<Entry>(); val e2 = ArrayList<Entry>()
        for (i in 0 until n) {
            e1.add(Entry(i.toFloat(), (r.equityCurve[i] / 10000.0).toFloat()))
            e2.add(Entry(i.toFloat(), (r.benchmarkCurve[i] / 10000.0).toFloat()))
        }
        val ds1 = LineDataSet(e1, "策略(万)").apply {
            color = RED; lineWidth = 1.2f; setDrawCircles(false); setDrawValues(false)
        }.crosshair()
        val ds2 = LineDataSet(e2, "买持(万)").apply {
            color = GRAY; lineWidth = 1.0f; setDrawCircles(false); setDrawValues(false)
        }.crosshair()
        chart.data = LineData(ds1, ds2)
        chart.xAxis.valueFormatter = dateFormatter(r)
        chart.invalidate()
    }

    // ═══════════════════════ 数据 ═══════════════════════

    private suspend fun resolveCode(raw: String): Pair<String?, String?> {
        val normalized = StockAnalysisAgent.normalizeStockCode(raw)
        val db = StockDatabase.getInstance(requireContext())
        if (normalized.startsWith("sh") || normalized.startsWith("sz") || normalized.startsWith("bj")) {
            val nm = runCatching { db.stockBasicDao().getByCode(normalized)?.name }.getOrNull()
            return normalized to (nm?.ifBlank { normalized })
        }
        val hits = runCatching { db.stockBasicDao().searchByName(raw) }.getOrDefault(emptyList())
        val pick = hits.firstOrNull { it.name == raw }
            ?: hits.firstOrNull { it.name.contains(raw) || raw.contains(it.name) }
            ?: hits.firstOrNull()
        return pick?.code to pick?.name
    }

    /** 当日已成功补拉过的票（code → 交易日），避免批量更新时重复拉网 */
    private val dailyRefreshedDay = HashMap<String, String>()

    private suspend fun loadDaily(code: String): List<Bar>? {
        val ctx = requireContext()
        val db = StockDatabase.getInstance(ctx)
        var local: List<DailySnapshotEntity> =
            runCatching { db.dailySnapshotDao().getByCode(code, 2000) }.getOrDefault(emptyList())

        // 缺口判定：不足 500 根，或本地末根早于最近交易日（原来只看根数，导致老票永远停更）
        val targetDay = runCatching { TradingDayPickerView.recentTradingDay().toString() }.getOrNull() ?: ""
        val lastDate = local.maxOfOrNull { it.date } ?: ""
        val stale = local.size < 500 || (targetDay.isNotEmpty() && lastDate < targetDay)
        if (stale && dailyRefreshedDay[code] != targetDay) {
            val ok = HistoricalDataFetcher(ctx).fetchStockLatest(code, 900)
            if (ok) {
                dailyRefreshedDay[code] = targetDay
                local = runCatching { db.dailySnapshotDao().getByCode(code, 2000) }.getOrDefault(emptyList())
            }
        }
        val bars = local.filter { it.close > 0 && it.high > 0 && it.low > 0 }
            .sortedBy { it.date }
            .map { Bar(it.date, it.open.ifZero(it.close), it.high, it.low, it.close) }
        return if (bars.size < 150) null else bars
    }

    private fun Double.ifZero(f: Double) = if (this == 0.0) f else this

    /** 1H 小时线：与缠论 Tab 同源（本地 IntradayKlineFetcher） */
    private suspend fun loadHourly(code: String): List<Bar>? {
        val full = if (code.startsWith("sh") || code.startsWith("sz")) code
        else (if (code[0] in "659") "sh" else "sz") + code
        val ents = runCatching {
            IntradayKlineFetcher(requireContext()).fetchHourlyHistory(full)
        }.getOrNull() ?: return null
        val bars = ents.filter { it.close > 0 && it.high > 0 && it.low > 0 }
            .sortedBy { it.datetime }
            .map { Bar(it.datetime, it.open, it.high, it.low, it.close) }
        return if (bars.size < 150) null else bars
    }

    // ═══════════════════════ UI 工具 ═══════════════════════

    private fun fmt2(v: Double) = "%.2f".format(v)
    private fun pct(v: Double) = "${if (v > 0) "+" else ""}%.2f%%".format(v)

    private fun table(rows: List<List<String>>): View {
        val hsv = HorizontalScrollView(requireContext())
        val ll = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        rows.forEachIndexed { ri, row ->
            val rl = LinearLayout(requireContext()).apply { orientation = LinearLayout.HORIZONTAL }
            val widths = intArrayOf(34, 78, 60, 64, 78, 60, 66, 44, 80)
            row.forEachIndexed { ci, txt ->
                val w = widths.getOrElse(ci) { 60 }
                rl.addView(TextView(requireContext()).apply {
                    text = txt; textSize = 9.5f
                    setTextColor(if (ri == 0) GRAY else BLACK)
                    if (ci == 6 && ri > 0) setTextColor(if (txt.startsWith("+")) GREEN else RED)
                    setPadding(dp(4), dp(3), dp(4), dp(3))
                    background = GradientDrawable().apply {
                        setColor(if (ri == 0) Color.parseColor("#F2F2F2") else Color.TRANSPARENT)
                    }
                    layoutParams = LinearLayout.LayoutParams(dp(w), LinearLayout.LayoutParams.WRAP_CONTENT)
                })
            }
            ll.addView(rl)
        }
        hsv.addView(ll)
        return hsv
    }

    private fun statGrid(cells: List<Pair<String, String>>): View {
        val gl = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL; setPadding(dp(2), dp(6), dp(2), dp(2))
        }
        cells.chunked(4).forEach { rowCells ->
            val rl = LinearLayout(requireContext()).apply { orientation = LinearLayout.HORIZONTAL }
            rowCells.forEach { (k, v) ->
                val cell = LinearLayout(requireContext()).apply {
                    orientation = LinearLayout.VERTICAL
                    setPadding(dp(6), dp(6), dp(6), dp(6))
                    layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
                }
                cell.addView(TextView(requireContext()).apply { text = k; textSize = 9f; setTextColor(GRAY) })
                cell.addView(TextView(requireContext()).apply {
                    text = v; textSize = 14f; setTextColor(BLACK); setTypeface(typeface, Typeface.BOLD)
                    setPadding(0, dp(2), 0, 0)
                })
                rl.addView(cell)
            }
            gl.addView(rl)
        }
        return gl
    }

    private fun card(build: (LinearLayout) -> Unit) = LinearLayout(requireContext()).apply {
        orientation = LinearLayout.VERTICAL
        background = roundedBg("#FFFFFF", "#E4E4E4", 8)
        setPadding(dp(10), dp(8), dp(10), dp(10))
        layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { topMargin = dp(8) }
        build(this)
    }

    private fun cardTitle(t: String) = TextView(requireContext()).apply {
        text = t; textSize = 13f; setTextColor(TEAL)
        setTypeface(typeface, Typeface.BOLD); setPadding(dp(2), dp(2), dp(2), dp(6))
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()
    private fun roundedBg(fill: String, stroke: String, r: Int) = GradientDrawable().apply {
        cornerRadius = r.toFloat(); setColor(Color.parseColor(fill))
        setStroke(dp(1), Color.parseColor(stroke))
    }
    private fun sectionTitle(t: String) = TextView(requireContext()).apply {
        text = t; textSize = 17f; setTextColor(BLACK)
        setTypeface(typeface, Typeface.BOLD); setPadding(dp(2), dp(8), dp(2), dp(4))
    }
    private fun hint(t: String) = TextView(requireContext()).apply {
        text = t; textSize = 10.5f; setTextColor(GRAY)
        setPadding(dp(2), dp(4), dp(2), dp(4))
    }
    private fun status(t: String) {
        // 进度回调来自 IO 线程，统一切回主线程再更新 UI
        if (android.os.Looper.myLooper() != android.os.Looper.getMainLooper()) {
            view?.post { status(t) }
            return
        }
        statusTv.text = t
        // 荐股页任务进度同步到顶部（卡片多时底部状态看不到）
        if (inRecoMode && ::recoProgTv.isInitialized) recoProgTv.text = t
    }
}
