package com.chin.stockanalysis.ui

import android.graphics.Color
import android.graphics.DashPathEffect
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.github.mikephil.charting.charts.BarLineChartBase
import com.github.mikephil.charting.charts.CombinedChart
import com.github.mikephil.charting.charts.LineChart
import com.github.mikephil.charting.components.LimitLine
import com.github.mikephil.charting.components.XAxis
import com.github.mikephil.charting.components.YAxis
import com.github.mikephil.charting.data.CandleData
import com.github.mikephil.charting.data.CandleDataSet
import com.github.mikephil.charting.data.CandleEntry
import com.github.mikephil.charting.data.CombinedData
import com.github.mikephil.charting.data.Entry
import com.github.mikephil.charting.data.LineData
import com.github.mikephil.charting.data.LineDataSet
import com.github.mikephil.charting.data.ScatterData
import com.github.mikephil.charting.data.ScatterDataSet
import com.github.mikephil.charting.formatter.ValueFormatter
import com.github.mikephil.charting.highlight.Highlight
import com.github.mikephil.charting.listener.ChartTouchListener.ChartGesture
import com.github.mikephil.charting.listener.OnChartGestureListener
import com.github.mikephil.charting.listener.OnChartValueSelectedListener
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlin.math.abs

/**
 * ## 📉 布林极限（BB）策略页
 *
 * 通达信口径：MID=EMA(C,12)，UPPER/LOWER=MID±2·STD(C,12)，UB/LB 取前一日；
 * RAWBB = (C−LB)/(UB−LB)×100（无界）；BB = clamp(RAWBB, −30, 120)；MA6 = MA(RAWBB,6)。
 * 策略：BB 上穿 MA6 买入；**BB < MA6 − 缓冲带(10)** 才卖出（容忍主升段小回调，不被洗下车）。
 * 主图 K线+布林三轨+买卖点 ▲▼；副图 BB/MA6/缓冲线；十字光标两图联动；逐K全屏回放。
 * 回测口径（与 PC 统一）：t 收盘出信号 → t+1 开盘成交，单边 0.08%，只做多。
 */
class BollingerFragment : Fragment() {

    private val RED = Color.parseColor("#E53935")
    private val GREEN = Color.parseColor("#43A047")
    private val BLUE = Color.parseColor("#1976D2")
    private val ORANGE = Color.parseColor("#E65100")
    private val GRAY get() = com.chin.stockanalysis.config.UiTheme.textSecondary(requireContext())
    private val BLACK get() = com.chin.stockanalysis.config.UiTheme.textPrimary(requireContext())

    private lateinit var codeEt: EditText
    private lateinit var btn: Button
    private lateinit var btnPlay: Button
    private lateinit var status: TextView
    private lateinit var etN: EditText
    private lateinit var etK: EditText
    private lateinit var etM: EditText
    private lateinit var etBuf: EditText
    /** P_break 提前止损开关 */
    private lateinit var cbPBreak: android.widget.CheckBox
    /** P_break 入场确认开关（下跌段等收盘站上阈值价＝MA6 将转升才买） */
    private lateinit var cbPBreakIn: android.widget.CheckBox
    private lateinit var statBox: LinearLayout
    /** 警示价横幅（明日 MA6 转升临界价，价格接近时颜色加深） */
    private lateinit var warnBox: LinearLayout
    private lateinit var chart: CombinedChart
    private lateinit var pctbChart: LineChart
    private lateinit var pctbInfoTv: TextView
    /** 副图2：中位价方案（px=(开+收)/2） */
    private lateinit var pctbChartM: LineChart
    private lateinit var pctbInfoMTv: TextView
    /** 副图3：收盘价 + BBI(3,6,12,24) + 交叉买卖文字 */
    private lateinit var bbiChart: CombinedChart

    /** 策略口径：0=收盘C（通达信标准） 1=中位M 2=中位买+收盘卖（稳进快出） */
    private var stratMode = 2
    /** 副图1=收盘口径，副图2=中位口径 */
    private var lastBollC: Boll? = null
    private var lastBollM: Boll? = null

    private var replayDlg: android.app.Dialog? = null
    private var replayJob: kotlinx.coroutines.Job? = null
    private var replaySpeedMs = 300L
    private var lastYFitAt = 0L   // fitYToVisible 节流

    // ── 每日荐股（MA6 拐点策略）──
    private var inRecoMode = false
    private var recoBusy = false
    private var recoFilter = -1   // -1=全部，否则 BbRecoCore.BUY/SELL/HOLD_POS/HOLD_EMPTY
    private var recoViewMode = 0  // 0=卡片列表，1=日历表
    private var calYear = 0       // 日历当前年（0=未初始化）
    private var calMonth = 0      // 日历当前月 1-12
    private var calSelected: String? = null  // 选中的日期 yyyy-MM-dd
    private lateinit var singleBox: LinearLayout
    private lateinit var recoBox: LinearLayout
    private lateinit var recoListBox: LinearLayout
    private lateinit var recoCalBox: LinearLayout
    private lateinit var recoFilterRow: LinearLayout
    private lateinit var recoProgTv: TextView
    private lateinit var recoInfoTv: TextView
    private lateinit var modeBtnSingle: Button
    private lateinit var modeBtnReco: Button
    private val recoNameCache = HashMap<String, String>()
    private val recoSectorCache = HashMap<String, String?>()
    private val bbPipeline by lazy { com.chin.stockanalysis.strategy.bb.BbRecoPipeline(requireContext()) }

    // ── 数据缓存 ──
    private data class Bars(val time: String, val open: Double, val high: Double,
                            val low: Double, val close: Double)
    private var bars = ArrayList<Bars>()
    private var dates = ArrayList<String>()
    /** false=日线（1H聚合） true=直接 60 分钟 */
    private var hourlyMode = false

    // ── 布林指标（NaN 填充暖机段）──
    /** pb = P_break 阈值价：明日收盘价高于它，MA6 才会继续上升 */
    private data class Boll(val mid: DoubleArray, val up: DoubleArray, val dn: DoubleArray,
                            val pctb: DoubleArray, val ma: DoubleArray, val pb: DoubleArray)

    /** 策略回测统计（口径同 PC：sig[t-1] → open[t+1]，单边 fee，只做多） */
    private data class Stat(val total: Double, val mdd: Double, val trades: Int,
                            val win: Double, val expo: Double)

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val ctx = requireContext()
        val scroll = ScrollView(ctx)
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(8), dp(10), dp(16))
            setBackgroundColor(com.chin.stockanalysis.config.UiTheme.bgColor(ctx))
        }
        scroll.addView(box)

        box.addView(tv("📉 布林极限（BB）策略", BLACK, 16f, true))
        box.addView(tv("BB=(px−LB)/(UB−LB)×100，截断于 −30~120；100≈上轨、50≈中轨、0≈下轨。" +
            "两套口径：副图1=收盘C（通达信标准），副图2=开收中位M（px=(开+收)/2，减毛刺）；" +
            "策略口径可在下方切换。主副图捏合缩放/十字光标四图联动；逐K回放为全屏推进。", GRAY, 11f))

        // ── 模式切换：单票分析 / 每日荐股 ──
        val modeRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER
            setPadding(0, dp(4), 0, dp(2))
        }
        modeBtnSingle = Button(ctx).apply {
            text = "🔍 单票分析"; textSize = 12f; setTextColor(Color.WHITE); setBackgroundColor(BLUE)
            layoutParams = LinearLayout.LayoutParams(0, dp(38), 1f).apply { marginEnd = dp(6) }
            setOnClickListener { switchMode(0) }
        }
        modeBtnReco = Button(ctx).apply {
            text = "📈 每日荐股"; textSize = 12f; setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#B0BEC5"))
            layoutParams = LinearLayout.LayoutParams(0, dp(38), 1f)
            setOnClickListener { switchMode(1) }
        }
        modeRow.addView(modeBtnSingle); modeRow.addView(modeBtnReco)
        box.addView(modeRow)

        // ══ 单票分析视图 ══
        singleBox = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        box.addView(singleBox)

        // ── 输入行 ──
        val row = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(6), 0, dp(4))
        }
        codeEt = EditText(ctx).apply {
            hint = "股票代号，如 600176"; textSize = 13f; isSingleLine = true
            setText("600176")
            setTextColor(BLACK); setHintTextColor(Color.parseColor("#AAAAAA"))
            val dark = com.chin.stockanalysis.config.UiTheme.isDark(ctx)
            background = roundedBg(if (dark) "#2A2A2A" else "#F5F5F5", if (dark) "#444444" else "#DDDDDD", 6)
            setPadding(dp(10), 0, dp(8), 0)
            layoutParams = LinearLayout.LayoutParams(0, dp(40), 1f).apply { marginEnd = dp(8) }
        }
        btn = Button(ctx).apply {
            text = "分析"; textSize = 13f; setTextColor(Color.WHITE); setBackgroundColor(BLUE)
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, dp(40))
        }
        btnPlay = Button(ctx).apply {
            text = "▶ 回放"; textSize = 13f; setTextColor(Color.WHITE); setBackgroundColor(ORANGE)
            layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, dp(40))
                .apply { marginStart = dp(6) }
        }
        row.addView(codeEt); row.addView(btn); row.addView(btnPlay)
        singleBox.addView(row)

        // ── 参数行 ──
        val prow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
        }
        fun pe(def: String): EditText = EditText(ctx).apply {
            setText(def); textSize = 12f; isSingleLine = true; setTextColor(BLACK)
            inputType = android.text.InputType.TYPE_CLASS_NUMBER or
                android.text.InputType.TYPE_NUMBER_FLAG_DECIMAL or
                android.text.InputType.TYPE_NUMBER_FLAG_SIGNED
            val dark = com.chin.stockanalysis.config.UiTheme.isDark(ctx)
            background = roundedBg(if (dark) "#2A2A2A" else "#F5F5F5", if (dark) "#444444" else "#DDDDDD", 6)
            setPadding(dp(6), 0, dp(6), 0)
            layoutParams = LinearLayout.LayoutParams(dp(52), dp(34))
        }
        fun pl(s: String) = tv(s, GRAY, 11f).apply { setPadding(dp(8), 0, dp(4), 0) }
        etN = pe("12"); etK = pe("2"); etM = pe("6"); etBuf = pe("10")
        prow.addView(pl("布林N")); prow.addView(etN)
        prow.addView(pl("Kσ")); prow.addView(etK)
        prow.addView(pl("MA")); prow.addView(etM)
        prow.addView(pl("缓冲带")); prow.addView(etBuf)
        singleBox.addView(prow)

        // ── 策略口径可选项 ──
        val stRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
        }
        stRow.addView(pl("策略口径"))
        val stGroup = android.widget.RadioGroup(ctx).apply { orientation = android.widget.RadioGroup.HORIZONTAL }
        val rbC = android.widget.RadioButton(ctx).apply {
            text = "收盘C"; textSize = 11.5f; id = 3001; isChecked = (stratMode == 0)
        }
        val rbM = android.widget.RadioButton(ctx).apply {
            text = "中位M"; textSize = 11.5f; id = 3002; isChecked = (stratMode == 1)
        }
        val rbMC = android.widget.RadioButton(ctx).apply {
            text = "中位买+收盘卖"; textSize = 11.5f; id = 3003; isChecked = (stratMode == 2)
        }
        stGroup.addView(rbC); stGroup.addView(rbM); stGroup.addView(rbMC)
        stGroup.setOnCheckedChangeListener { _, id ->
            stratMode = when (id) {
                3001 -> 0; 3002 -> 1; else -> 2
            }
            if (bars.isNotEmpty()) runAnalysis()   // 切换口径自动重算
        }
        stRow.addView(stGroup)
        singleBox.addView(stRow)

        // ── P_break 提前止损开关 ──
        cbPBreak = android.widget.CheckBox(ctx).apply {
            text = "P_break 提前止损（收盘价跌破 MA6 上升阈值价即离场，比缓冲带更早）"
            textSize = 11f; setTextColor(BLACK); isChecked = false
            setPadding(0, 0, 0, 0)
            setOnCheckedChangeListener { _, _ -> if (bars.isNotEmpty()) runAnalysis() }
        }
        singleBox.addView(cbPBreak)

        // ── P_break 入场确认开关（下跌段等 MA6 将转升）──
        cbPBreakIn = android.widget.CheckBox(ctx).apply {
            text = "P_break 入场确认（买入需收盘站上阈值价＝明日 MA6 将转升，下跌段更稳）"
            textSize = 11f; setTextColor(BLACK); isChecked = false
            setPadding(0, 0, 0, 0)
            setOnCheckedChangeListener { _, _ -> if (bars.isNotEmpty()) runAnalysis() }
        }
        singleBox.addView(cbPBreakIn)

        // ── 数据级别：日线 / 60分钟（通达信截图常用 60 分）──
        val lvRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
        }
        lvRow.addView(pl("数据级别"))
        val lvGroup = android.widget.RadioGroup(ctx).apply { orientation = android.widget.RadioGroup.HORIZONTAL }
        val rbDay = android.widget.RadioButton(ctx).apply { text = "日线"; textSize = 11.5f; isChecked = true; id = 2001 }
        val rbHour = android.widget.RadioButton(ctx).apply { text = "60分钟"; textSize = 11.5f; id = 2002 }
        lvGroup.addView(rbDay); lvGroup.addView(rbHour)
        lvGroup.setOnCheckedChangeListener { _, id -> hourlyMode = (id == rbHour.id) }
        lvRow.addView(lvGroup)
        singleBox.addView(lvRow)

        status = tv("输入代码点「分析」", GRAY, 11f).apply { setPadding(0, dp(4), 0, dp(4)) }
        singleBox.addView(status)

        // ── 警示价横幅（大字 + 接近阈值时颜色加深）──
        warnBox = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
        }
        singleBox.addView(warnBox)

        statBox = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        singleBox.addView(statBox)

        // ── 主图：K线 + 布林三轨 + 买卖点 ──
        singleBox.addView(tv("主图：K线 + 布林轨；▲买 ▼卖（B缓冲带信号）", GRAY, 11f))
        chart = CombinedChart(ctx)
        singleBox.addView(chart, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(320)))

        // ── 副图1：收盘口径 BB + MA6 + 缓冲线（通达信标准 −30~120 口径）──
        singleBox.addView(tv("副图1（收盘C）：BB（黑，截断 −30~120）/ MA6（蓝）/ 缓冲线（蓝虚线=MA6−缓冲带）；100≈上轨 50≈中轨 0≈下轨", GRAY, 11f))
        pctbChart = LineChart(ctx)
        // 左上角十字光标读数（BB / MA6 + 升降箭头）
        pctbInfoTv = TextView(ctx).apply {
            textSize = 11f; setTextColor(BLACK)
            setPadding(dp(56), dp(2), dp(6), dp(2))
            setBackgroundColor(Color.argb(210, 255, 255, 255))
            visibility = View.GONE
        }
        val subWrap = android.widget.FrameLayout(ctx)
        subWrap.addView(pctbChart, android.widget.FrameLayout.LayoutParams(
            android.widget.FrameLayout.LayoutParams.MATCH_PARENT,
            android.widget.FrameLayout.LayoutParams.MATCH_PARENT))
        subWrap.addView(pctbInfoTv, android.widget.FrameLayout.LayoutParams(
            android.widget.FrameLayout.LayoutParams.WRAP_CONTENT,
            android.widget.FrameLayout.LayoutParams.WRAP_CONTENT))
        singleBox.addView(subWrap, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(160)))

        // ── 副图2：中位价方案 BB + MA6 + 缓冲线 ──
        singleBox.addView(tv("副图2（中位M）：px=(开+收)/2 口径，带宽更平滑、毛刺更少", GRAY, 11f))
        pctbChartM = LineChart(ctx)
        pctbInfoMTv = TextView(ctx).apply {
            textSize = 11f; setTextColor(BLACK)
            setPadding(dp(56), dp(2), dp(6), dp(2))
            setBackgroundColor(Color.argb(210, 255, 255, 255))
            visibility = View.GONE
        }
        val subWrapM = android.widget.FrameLayout(ctx)
        subWrapM.addView(pctbChartM, android.widget.FrameLayout.LayoutParams(
            android.widget.FrameLayout.LayoutParams.MATCH_PARENT,
            android.widget.FrameLayout.LayoutParams.MATCH_PARENT))
        subWrapM.addView(pctbInfoMTv, android.widget.FrameLayout.LayoutParams(
            android.widget.FrameLayout.LayoutParams.WRAP_CONTENT,
            android.widget.FrameLayout.LayoutParams.WRAP_CONTENT))
        singleBox.addView(subWrapM, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(160)))

        // ── 副图3：收盘价 + BBI + CROSS 买卖文字 ──
        singleBox.addView(tv("副图3：收盘价（黑）/ BBI(3,6,12,24)（橙）；收盘价上穿BBI=红↑买，下穿=绿↓卖", GRAY, 11f))
        bbiChart = CombinedChart(ctx)
        singleBox.addView(bbiChart, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(160)))

        setupMainChart(chart)
        setupPctbChart(pctbChart)
        setupPctbChart(pctbChartM)
        setupBbiChart(bbiChart)
        linkCharts(listOf(chart, pctbChart, pctbChartM, bbiChart),
            onSelect = { x ->
                if (x == null) {
                    pctbInfoTv.visibility = View.GONE
                    pctbInfoMTv.visibility = View.GONE
                } else {
                    showPctbInfo(x); showPctbInfoM(x)
                }
            },
            onViewport = { src ->
                // 拖动/缩放后主图 Y 轴贴可视区间重算
                if (src === chart) fitYToVisible(chart)
            })

        btn.setOnClickListener { runAnalysis() }
        btnPlay.setOnClickListener {
            if (bars.size < 60) { status.text = "请先点「分析」加载K线（需≥60根）"; return@setOnClickListener }
            openReplayDialog()
        }

        // ══ 每日荐股视图（MA6 拐点策略，默认隐藏）══
        recoBox = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL; visibility = View.GONE
        }
        box.addView(recoBox)
        buildRecoUi(ctx)
        return scroll
    }

    // ═══════════════════ 每日荐股 UI（MA6 拐点）═══════════════════

    private fun switchMode(m: Int) {
        inRecoMode = (m == 1)
        modeBtnSingle.setBackgroundColor(if (inRecoMode) Color.parseColor("#B0BEC5") else BLUE)
        modeBtnReco.setBackgroundColor(if (inRecoMode) BLUE else Color.parseColor("#B0BEC5"))
        singleBox.visibility = if (inRecoMode) View.GONE else View.VISIBLE
        recoBox.visibility = if (inRecoMode) View.VISIBLE else View.GONE
        if (inRecoMode) renderReco()
    }

    private fun buildRecoUi(ctx: android.content.Context) {
        // 工具行
        val tools = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(4), 0, dp(2))
        }
        val btnBuild = Button(ctx).apply {
            text = "🏗 全量构建"; textSize = 11.5f; setTextColor(Color.WHITE); setBackgroundColor(ORANGE)
            layoutParams = LinearLayout.LayoutParams(0, dp(36), 1f).apply { marginEnd = dp(6) }
            setOnClickListener { onRecoBuild() }
        }
        val btnRefresh = Button(ctx).apply {
            text = "🔄 每日更新"; textSize = 11.5f; setTextColor(Color.WHITE); setBackgroundColor(BLUE)
            layoutParams = LinearLayout.LayoutParams(0, dp(36), 1f)
            setOnClickListener { onRecoRefresh() }
        }
        tools.addView(btnBuild); tools.addView(btnRefresh)
        recoBox.addView(tools)
        // 进度（置顶）
        recoProgTv = TextView(ctx).apply {
            textSize = 12f; setTextColor(BLUE); setPadding(dp(2), dp(3), dp(2), dp(1))
        }
        recoBox.addView(recoProgTv)
        // 概要
        recoInfoTv = TextView(ctx).apply {
            textSize = 11f; setTextColor(GRAY); setPadding(dp(2), 0, dp(2), dp(3))
        }
        recoBox.addView(recoInfoTv)
        // 建议筛选
        recoFilterRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; setPadding(0, dp(2), 0, dp(2))
        }
        recoBox.addView(recoFilterRow)
        // 视图切换：卡片列表 / 日历表
        val viewSwitch = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; setPadding(0, dp(2), 0, dp(4))
        }
        viewSwitch.addView(recoChip("📋 卡片", recoViewMode == 0) {
            recoViewMode = 0; renderReco()
        })
        viewSwitch.addView(recoChip("📅 日历表", recoViewMode == 1) {
            recoViewMode = 1; renderReco()
        })
        recoBox.addView(viewSwitch)
        // 卡片列表
        recoListBox = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        recoBox.addView(recoListBox)
        // 日历表
        recoCalBox = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        recoBox.addView(recoCalBox)
    }

    private fun recoProg(t: String) {
        if (android.os.Looper.myLooper() != android.os.Looper.getMainLooper()) {
            view?.post { recoProg(t) }; return
        }
        recoProgTv.text = t
    }

    /** 当前核心池（旧池含创业板/科创板时自动迁移到主板热门池） */
    private suspend fun currentPool(): Set<String> = withContext(Dispatchers.IO) {
        val raw = com.chin.stockanalysis.strategy.data.HistoricalDataFetcher.getCoreStockPool(requireContext())
        if (raw.isEmpty() || raw.any { !com.chin.stockanalysis.strategy.data.HistoricalDataFetcher.isMainBoard(it) })
            com.chin.stockanalysis.strategy.data.HistoricalDataFetcher.resetCorePoolFromAsset(requireContext()) else raw
    }

    /** 荐股页：读缓存卡片即时渲染（无网络）；全量构建/每日更新手动触发 */
    private fun renderReco() {
        val ctx = requireContext()
        lifecycleScope.launch {
            val index = withContext(Dispatchers.IO) { bbPipeline.store.loadIndex() }
            val pool = currentPool()
            val all = withContext(Dispatchers.IO) { bbPipeline.store.loadLatestCards() }
                .filter { it.code in pool }
            recoInfoTv.text = "已建 ${index.keys.count { it in pool }}/${pool.size} 票 · " +
                "BB上穿MA6买入、跌破MA6−10卖出（t+1开盘成交，单边0.08%）· 全量构建约40~70分钟（可中断续跑）"
            if (all.isEmpty()) {
                recoProgTv.text = "尚未构建：点【🏗 全量构建】开始（可中断续跑）"
                return@launch
            }
            // 筛选 chips
            recoFilterRow.removeAllViews()
            val defs = listOf(-1 to "全部", com.chin.stockanalysis.strategy.bb.BbRecoCore.BUY to "买入",
                com.chin.stockanalysis.strategy.bb.BbRecoCore.HOLD_POS to "持有",
                com.chin.stockanalysis.strategy.bb.BbRecoCore.SELL to "卖出",
                com.chin.stockanalysis.strategy.bb.BbRecoCore.HOLD_EMPTY to "观望")
            defs.forEach { (id, label) ->
                val cnt = if (id == -1) all.size else all.count { it.snap.advice == id }
                recoFilterRow.addView(recoChip("$label $cnt", recoFilter == id) {
                    recoFilter = if (recoFilter == id) -1 else id; renderReco()
                })
            }
            // 排序：买入 > 持有 > 观望 > 卖出；同档按打分降序
            fun rank(a: Int) = when (a) {
                com.chin.stockanalysis.strategy.bb.BbRecoCore.BUY -> 0
                com.chin.stockanalysis.strategy.bb.BbRecoCore.HOLD_POS -> 1
                com.chin.stockanalysis.strategy.bb.BbRecoCore.HOLD_EMPTY -> 2
                else -> 3
            }
            val shown = all.filter { recoFilter == -1 || it.snap.advice == recoFilter }
                .sortedWith(compareBy({ rank(it.snap.advice) }, { -bbRecoScore(it) }))
            // Top10：只取买入/持有且趋势健康（MA6 中期不下行或收盘站上 MA6），剔除下跌段反弹
            val top10 = all.filter {
                (it.snap.advice == com.chin.stockanalysis.strategy.bb.BbRecoCore.BUY ||
                    it.snap.advice == com.chin.stockanalysis.strategy.bb.BbRecoCore.HOLD_POS) &&
                    com.chin.stockanalysis.strategy.bb.BbRecoCore.trendOk(it.snap)
            }.sortedByDescending { bbRecoScore(it) }.take(10)
            // 名称解析
            val missing = (shown + top10).map { it.code }.distinct().filter { it !in recoNameCache }
            if (missing.isNotEmpty()) {
                val db = com.chin.stockanalysis.stock.database.StockDatabase.getInstance(ctx)
                withContext(Dispatchers.IO) {
                    missing.forEach { c ->
                        val nm = runCatching { db.stockBasicDao().getByCode(c)?.name }.getOrNull()
                        if (!nm.isNullOrBlank()) recoNameCache[c] = nm
                    }
                }
            }
            // 板块解析（缓存优先）
            val secMissing = (shown + top10).map { it.code }.distinct().filter { it !in recoSectorCache }
            if (secMissing.isNotEmpty()) {
                withContext(Dispatchers.IO) {
                    secMissing.forEach { c ->
                        recoSectorCache[c] = com.chin.stockanalysis.common.StockReportHelper.getSector(ctx, c)
                    }
                }
            }
            recoListBox.removeAllViews()
            recoCalBox.removeAllViews()
            if (recoViewMode == 0) {
                recoListBox.visibility = View.VISIBLE
                recoCalBox.visibility = View.GONE
                if (top10.isNotEmpty()) recoListBox.addView(top10Card(top10))
                shown.forEach { c -> recoListBox.addView(recoRow(c, recoNameCache[c.code] ?: c.code, recoSectorCache[c.code])) }
            } else {
                recoListBox.visibility = View.GONE
                recoCalBox.visibility = View.VISIBLE
                renderCalendar()
            }
        }
    }

    private fun recoChip(label: String, on: Boolean, onClick: () -> Unit): Button {
        val ctx = requireContext()
        val dark = com.chin.stockanalysis.config.UiTheme.isDark(ctx)
        return Button(ctx).apply {
            text = label; textSize = 10.5f
            setTextColor(if (on) Color.WHITE else GRAY)
            setBackgroundColor(if (on) BLUE else if (dark) Color.parseColor("#333333") else Color.parseColor("#EFEFEF"))
            setPadding(dp(2), 0, dp(2), 0)
            layoutParams = LinearLayout.LayoutParams(0, dp(30), 1f).apply { marginEnd = dp(4) }
            setOnClickListener { onClick() }
        }
    }

    private fun advWordBb(a: Int): Pair<String, Int> = when (a) {
        com.chin.stockanalysis.strategy.bb.BbRecoCore.BUY -> "买入" to RED
        com.chin.stockanalysis.strategy.bb.BbRecoCore.SELL -> "卖出" to GREEN
        com.chin.stockanalysis.strategy.bb.BbRecoCore.HOLD_POS -> "持有" to BLUE
        else -> "观望" to GRAY
    }

    private fun recoRow(c: com.chin.stockanalysis.strategy.bb.BbRecoStore.RecoCard, name: String, sector: String?): View {
        val ctx = requireContext()
        val s = c.snap
        val (w, ac) = advWordBb(s.advice)
        return recoCard {
            // 行1：名称+代码 | 建议徽章
            val row1 = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            }
            val nameCol = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL;
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f) }
            nameCol.addView(TextView(ctx).apply {
                text = "$name (${c.code})"; textSize = 15f; setTextColor(BLACK)
                setTypeface(typeface, android.graphics.Typeface.BOLD)
            })
            if (!sector.isNullOrBlank()) nameCol.addView(TextView(ctx).apply {
                text = "🏷 $sector"; textSize = 10.5f; setTextColor(Color.parseColor("#6D4C41"))
                setPadding(0, dp(1), 0, 0)
            })
            row1.addView(nameCol)
            row1.addView(TextView(ctx).apply {
                text = "▶ $w"; textSize = 15f; setTextColor(ac)
                setTypeface(typeface, android.graphics.Typeface.BOLD); setPadding(dp(8), 0, 0, 0)
            })
            it.addView(row1)
            // 行2：摘要
            it.addView(TextView(ctx).apply {
                text = "截至 ${s.date} 收盘 ${fmt2(s.close)} · BB=${fmtPct(s.bb)} MA6=${fmtPct(s.ma6)} · ${s.reason}"
                textSize = 11f; setTextColor(GRAY); setPadding(0, dp(4), 0, 0)
            })
            // 行3：近30日建议命中摘要
            val hist = s.recent
            if (hist.isNotEmpty()) {
                val bh = hist.filter { it.advice == com.chin.stockanalysis.strategy.bb.BbRecoCore.BUY && it.r3 != null }
                val sh = hist.filter { it.advice == com.chin.stockanalysis.strategy.bb.BbRecoCore.SELL && it.r3 != null }
                val bHit = bh.count { (it.r3 ?: 0.0) > 0 }
                val sHit = sh.count { (it.r3 ?: 0.0) < 0 }
                it.addView(TextView(ctx).apply {
                    text = "近30日建议 ${hist.size} 条 · 买入3日命中 $bHit/${bh.size}" +
                        (if (sh.isNotEmpty()) " · 卖出3日命中 $sHit/${sh.size}" else "") +
                        " · 买5日均 ${pctFmt(s.buyStat.avgRet5Pct)} · 卖5日避跌 ${pctFmt(s.sellStat.avgRet5Pct)}"
                    textSize = 10.5f; setTextColor(GRAY); setPadding(0, dp(2), 0, dp(2))
                })
            }
            // 行3.5：近一月价格 + BB/MA6 迷你图
            if (s.closes30.size >= 2) {
                it.addView(bbMiniChart(s.closes30, s.bb30, s.ma30))
                it.addView(TextView(ctx).apply {
                    text = "近30日 价格(黑实) + BB(灰点) + MA6(蓝虚) · ${bbPhase(s.ma30)}"
                    textSize = 10f; setTextColor(GRAY); setPadding(0, dp(1), 0, dp(2))
                })
            }
            // 行4：详情 / 报告
            val row4 = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL; setPadding(0, dp(4), 0, 0) }
            row4.addView(Button(ctx).apply {
                text = "📊 详情"; textSize = 11f; setTextColor(Color.WHITE); setBackgroundColor(BLUE)
                layoutParams = LinearLayout.LayoutParams(0, dp(32), 1f).apply { marginEnd = dp(6) }
                setOnClickListener {
                    switchMode(0)
                    codeEt.setText(c.code)
                    status.text = "已载入 $name(${c.code})，分析中…"
                    runAnalysis()
                }
            })
            row4.addView(Button(ctx).apply {
                text = "📋 报告"; textSize = 11f; setTextColor(Color.WHITE)
                setBackgroundColor(Color.parseColor("#5D4037"))
                layoutParams = LinearLayout.LayoutParams(0, dp(32), 1f)
                setOnClickListener {
                    com.chin.stockanalysis.common.StockReportHelper.showReportDialog(this@BollingerFragment, c.code, name, sector)
                }
            })
            it.addView(row4)
        }
    }

    /** 迷你图：近30日价格（黑实）+ BB（灰虚）+ MA6（蓝虚），各自 min-max 归一，轻量 Canvas 实现 */
    private fun bbMiniChart(closes: List<Double>, bb: List<Double>, ma: List<Double>): View {
        val ctx = requireContext()
        val v = MiniLineView(ctx)
        v.layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, dp(90)).apply { topMargin = dp(4) }
        val list = ArrayList<MiniLineView.Series>(3)
        list.add(MiniLineView.Series(closes, BLACK, 1.3f, dashed = false))
        if (bb.filter { !it.isNaN() }.size >= 2) list.add(MiniLineView.Series(bb, GRAY, 1.0f, dashed = true))
        if (ma.filter { !it.isNaN() }.size >= 2) list.add(MiniLineView.Series(ma, BLUE, 1.0f, dashed = true))
        v.setData(list)
        return v
    }

    /** MA6 阶段：近30日分位 + 3日斜率 → 阶段判定 */
    private fun bbPhase(ma: List<Double>): String {
        val v = ma.filter { !it.isNaN() }
        if (v.size < 6) return "数据不足"
        val lo = v.min(); val sp = (v.max() - lo).let { if (it < 1e-12) 1.0 else it }
        val pos = (v.last() - lo) / sp
        val slope = v.last() - v[v.size - 4]
        val phase = when {
            pos < 0.30 && slope > 0 -> "🟢谷底回升"
            pos < 0.30 -> "⚪低谷徘徊"
            pos > 0.70 && slope < 0 -> "🔴峰顶回落"
            pos > 0.70 -> "🟠高位钝化"
            slope > 0 -> "🔵上升段"
            else -> "⚫下降段"
        }
        return "MA6位 ${(pos * 100).toInt()}% $phase"
    }

    /**
     * Top10 打分：统一走 [BbRecoCore.recoScore]
     *  历史买入质量 + 建议类型 + 低位拐头（要求 10 日趋势不向下）
     *  − 下降段重罚（MA6 中期下行且收盘低于 MA6：−10）
     *  + 收盘站上 MA6 的右侧确认（+3）
     */
    private fun bbRecoScore(c: com.chin.stockanalysis.strategy.bb.BbRecoStore.RecoCard): Double =
        com.chin.stockanalysis.strategy.bb.BbRecoCore.recoScore(c.snap)

    /** 🏆 今日最值得买入 Top10 卡片 */
    private fun top10Card(top10: List<com.chin.stockanalysis.strategy.bb.BbRecoStore.RecoCard>): View {
        val ctx = requireContext()
        val date = top10.maxOfOrNull { it.snap.date } ?: ""
        return recoCard { box2 ->
            box2.addView(TextView(ctx).apply {
                text = "🏆 今日最值得买入 Top10（$date）\n已剔除下跌段反弹票（MA6 中期下行且收盘在 MA6 下方不进榜）"
                textSize = 14f; setTextColor(ORANGE); setTypeface(typeface, android.graphics.Typeface.BOLD)
            })
            top10.forEachIndexed { i, c ->
                val s = c.snap
                val name = recoNameCache[c.code] ?: c.code
                val (w, ac) = advWordBb(s.advice)
                val row = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                    setPadding(0, dp(3), 0, dp(3))
                }
                row.addView(TextView(ctx).apply {
                    text = "${i + 1}. $name (${c.code})"; textSize = 12.5f; setTextColor(BLACK)
                    layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
                })
                row.addView(TextView(ctx).apply {
                    text = "$w · ${com.chin.stockanalysis.strategy.bb.BbRecoCore.trendPhase(s)}"; textSize = 11f; setTextColor(ac)
                })
                row.setOnClickListener {
                    switchMode(0); codeEt.setText(c.code)
                    status.text = "已载入 $name(${c.code})，分析中…"; runAnalysis()
                }
                box2.addView(row)
            }
        }
    }

    // ═════════════  📅 月历：选日期看当日推荐快照 + 次日验证  ═════════════

    private fun shiftMonth(delta: Int) {
        var y = calYear; var m = calMonth + delta
        while (m < 1) { m += 12; y-- }
        while (m > 12) { m -= 12; y++ }
        calYear = y; calMonth = m
    }

    private fun renderCalendar() {
        val ctx = requireContext()
        val dark = com.chin.stockanalysis.config.UiTheme.isDark(ctx)
        lifecycleScope.launch {
            val history = withContext(Dispatchers.IO) { bbPipeline.store.loadHistory() }
            val byDate = history.associateBy { it.date }
            // 首次进入：定位到最近有快照的月份
            if (calYear == 0) {
                val base = history.firstOrNull()?.date
                    ?.let { runCatching { java.time.LocalDate.parse(it) }.getOrNull() }
                    ?: java.time.LocalDate.now()
                calYear = base.year; calMonth = base.monthValue
            }
            if (calSelected == null) calSelected = history.firstOrNull()?.date
            recoCalBox.removeAllViews()

            // —— 汇总 ——
            val allPicks = history.flatMap { it.picks }
            val filled = allPicks.filter { it.retPct != null }
            val winCnt = filled.count { it.retPct!! > 0 }
            val avgRet = if (filled.isNotEmpty()) filled.map { it.retPct!! }.average() else 0.0
            recoCalBox.addView(recoCard { b ->
                b.addView(TextView(ctx).apply {
                    text = "📊 ${history.size} 天快照 · ${filled.size} 只已结算 · 胜率 ${if (filled.isNotEmpty()) winCnt * 100 / filled.size else 0}% · 均收益 ${"%.2f".format(avgRet)}%"
                    textSize = 12f; setTextColor(BLACK)
                })
            })

            // —— 月历卡 ——
            recoCalBox.addView(recoCard { b ->
                // 月份切换头
                fun nav(label: String, onClick: () -> Unit) = TextView(ctx).apply {
                    text = label; textSize = 15f; setTextColor(BLUE)
                    setPadding(dp(10), dp(2), dp(10), dp(2))
                    setOnClickListener { onClick() }
                }
                val head = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
                }
                head.addView(nav("◀") { shiftMonth(-1); renderCalendar() })
                head.addView(TextView(ctx).apply {
                    text = "${calYear}年${calMonth}月"
                    textSize = 14f; setTextColor(BLACK); gravity = Gravity.CENTER
                    setTypeface(null, android.graphics.Typeface.BOLD)
                    layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
                })
                head.addView(nav("今") {
                    val now = java.time.LocalDate.now()
                    calYear = now.year; calMonth = now.monthValue; renderCalendar()
                })
                head.addView(nav("▶") { shiftMonth(1); renderCalendar() })
                b.addView(head)

                // 星期头
                val week = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL }
                listOf("日", "一", "二", "三", "四", "五", "六").forEach { w ->
                    week.addView(TextView(ctx).apply {
                        text = w; textSize = 10.5f; setTextColor(GRAY); gravity = Gravity.CENTER
                        layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
                    })
                }
                b.addView(week)

                // 日期格（末行补空格，避免最后几天被拉伸）
                val first = java.time.LocalDate.of(calYear, calMonth, 1)
                val leading = first.dayOfWeek.value % 7   // 周日=0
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

            // —— 选中日详情 ——
            val sel = calSelected
            recoCalBox.addView(recoCard { b ->
                if (sel == null) {
                    b.addView(TextView(ctx).apply {
                        text = "👆 点击上方日期，查看当日推荐快照与次日验证"; textSize = 12f; setTextColor(GRAY)
                    })
                    return@recoCard
                }
                val snap = byDate[sel]
                if (snap == null) {
                    b.addView(TextView(ctx).apply {
                        text = "📆 $sel\n该日无推荐快照（当日未执行「每日更新」）"; textSize = 12f; setTextColor(GRAY)
                    })
                    return@recoCard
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
                    val (w, ac) = advWordBb(p.advice)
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
                        switchMode(0); codeEt.setText(p.code)
                        status.text = "已载入 $name(${p.code})，分析中…"; runAnalysis()
                    }
                    b.addView(row)
                }
            })
        }
    }

    /** 月历单个日期格：日号 + 当日快照收益标记（红涨绿跌） */
    private fun calendarCell(
        dateStr: String, day: Int,
        snap: com.chin.stockanalysis.strategy.bb.BbRecoStore.DailyRecoSnapshot?,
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
            setOnClickListener { calSelected = dateStr; renderCalendar() }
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

    /** 全量构建：对池内全部票补建（幂等可续跑） */
    private fun onRecoBuild() {
        if (recoBusy) { recoProg("荐股任务进行中，稍后再试"); return }
        recoBusy = true
        recoProg("⏳ 全量构建启动（可中断续跑）…")
        lifecycleScope.launch {
            try {
                val pool = currentPool().toList().sorted()
                val done = bbPipeline.buildAll(pool, isCancelled = { !isActive }) { d, t, c ->
                    recoProg("⏳ 构建 ${d + 1}/$t：$c")
                }
                recoProg("✅ 全量构建完成：新建 $done 票")
                renderReco()
            } catch (e: Exception) {
                recoProg("⚠️ 构建中断：${e.message}（已完成的票已保存，重新点击可续跑）")
            } finally {
                recoBusy = false
            }
        }
    }

    /** 每日更新：自动补建未建档票 → 并行补拉缺口 → 全史重放评估 */
    private fun onRecoRefresh() {
        if (recoBusy) { recoProg("荐股任务进行中，稍后再试"); return }
        recoBusy = true
        recoProg("⏳ 每日更新启动：检查未建档/缺口…")
        lifecycleScope.launch {
            try {
                val pool = currentPool()
                if (pool.isEmpty()) { recoProg("⚠️ 核心池为空"); return@launch }
                bbPipeline.refreshAll(
                    only = pool,
                    isCancelled = { !isActive },
                    onSeed = { d, t, c -> recoProg("⏳ 补建 ${d + 1}/$t：$c") },
                    onFetch = { d, t -> recoProg("⏳ 补拉日线 $d/$t…") },
                    onUpdate = { d, t, c -> recoProg("⏳ 重放评估 $d/$t：$c") })
                recoProg("✅ 每日更新完成")
                renderReco()
            } catch (e: Exception) {
                recoProg("⚠️ 更新中断：${e.message}（已完成的票已保存，重新点击可续跑）")
            } finally {
                recoBusy = false
            }
        }
    }

    private fun recoCard(build: (LinearLayout) -> Unit) = LinearLayout(requireContext()).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(10), dp(8), dp(10), dp(8))
        val ctx = requireContext()
        val fill = if (com.chin.stockanalysis.config.UiTheme.isDark(ctx)) "#1E1E1E" else "#FFFFFF"
        val stroke = if (com.chin.stockanalysis.config.UiTheme.isDark(ctx)) "#333333" else "#E0E0E0"
        background = roundedBg(fill, stroke, 8)
        layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { topMargin = dp(6) }
        build(this)
    }

    private fun pctFmt(v: Double) = "${if (v > 0) "+" else ""}%.2f%%".format(v)

    // ══════════════════ 指标计算（与 PC _bollinger_limit 同口径）══════════════════
    private fun rollingMean(x: DoubleArray, w: Int): DoubleArray {
        val n = x.size
        val out = DoubleArray(n) { Double.NaN }
        if (n < w) return out
        var s = 0.0
        for (i in 0 until n) {
            s += x[i]
            if (i >= w) s -= x[i - w]
            if (i >= w - 1) out[i] = s / w
        }
        return out
    }

    private fun rollingStd(x: DoubleArray, w: Int): DoubleArray {
        val n = x.size
        val out = DoubleArray(n) { Double.NaN }
        for (t in w - 1 until n) {
            var s = 0.0; var s2 = 0.0
            for (i in t - w + 1..t) { s += x[i]; s2 += x[i] * x[i] }
            val m = s / w
            val v = (s2 - w * m * m) / (w - 1)
            out[t] = if (v > 0) kotlin.math.sqrt(v) else 0.0
        }
        return out
    }

    /** 滚动均值（跳过开头 NaN 段，供 %B 的 MA 用） */
    private fun rollingMeanNan(x: DoubleArray, w: Int): DoubleArray {
        val n = x.size
        val out = DoubleArray(n) { Double.NaN }
        var first = -1
        for (i in 0 until n) if (!x[i].isNaN()) { first = i; break }
        if (first < 0) return out
        var s = 0.0; var cnt = 0
        for (i in first until n) {
            if (x[i].isNaN()) continue
            s += x[i]; cnt++
            if (cnt > w) { s -= x[i - w]; cnt = w }
            if (cnt == w) out[i] = s / w
        }
        return out
    }

    /** EMA（通达信 EMA(X,N)：α=2/(N+1)） */
    private fun ema(x: DoubleArray, n: Int): DoubleArray {
        val out = DoubleArray(x.size) { Double.NaN }
        if (x.isEmpty() || n <= 0) return out
        val a = 2.0 / (n + 1.0)
        var prev = x[0]
        out[0] = prev
        for (i in 1 until x.size) {
            prev = a * x[i] + (1.0 - a) * prev
            out[i] = prev
        }
        return out
    }

    /**
     * 通达信布林极限口径：
     * MID:=EMA(C,N); VART3:=STD(C,N); UPPER:=MID+K*VART3; LOWER:=MID−K*VART3;
     * UB:=REF(UPPER,1); LB:=REF(LOWER,1); RAWBB:=(C−LB)/(UB−LB)*100;
     * BB:IF(RAWBB>120,120,IF(RAWBB<−30,−30,RAWBB)); MA6:=MA(RAWBB,M)
     * → pctb 存 RAWBB（未截断，供信号/MA 用），ma 存 MA(RAWBB,M)，up/dn 存 REF 后的 UB/LB。
     */
    /** [px] = 指标输入价（开收中位 (O+C)/2），轨道=EMA(px,N)±K·STD(px,N)，REF 前一日，RAWBB=(px−LB)/(UB−LB)×100 */
    private fun bollinger(px: DoubleArray, n: Int, k: Double, m: Int): Boll {
        val sz = px.size
        val mid = ema(px, n)
        val sd = rollingStd(px, n)          // 样本标准差 = 通达信 STD(X,N)
        val rawUp = DoubleArray(sz) { Double.NaN }
        val rawDn = DoubleArray(sz) { Double.NaN }
        for (t in 0 until sz) {
            if (!sd[t].isNaN()) {
                rawUp[t] = mid[t] + k * sd[t]
                rawDn[t] = mid[t] - k * sd[t]
            }
        }
        // REF(UPPER,1) / REF(LOWER,1)：用前一根的轨道算今日 BB（无未来函数）
        val up = DoubleArray(sz) { Double.NaN }
        val dn = DoubleArray(sz) { Double.NaN }
        val pctb = DoubleArray(sz) { Double.NaN }
        for (t in 1 until sz) {
            if (!rawUp[t - 1].isNaN()) {
                up[t] = rawUp[t - 1]; dn[t] = rawDn[t - 1]
                val span = up[t] - dn[t]
                if (span > 1e-12) pctb[t] = (px[t] - dn[t]) / span * 100.0
            }
        }
        // P_break 阈值价：明日 MA6 继续上升所需的今日收盘临界价
        // MA6[t+1] > MA6[t] ⟺ RAWBB[t+1] > RAWBB[t−m+1]
        // ⟹ px[t+1] > LOWER[t] + RAWBB[t−m+1]·(2K·STD[t])/100
        // 其中 LOWER[t]=MID[t]−K·STD[t]（今日轨道，未 REF），上轨−下轨 = 2K·STD[t]
        val pb = DoubleArray(sz) { Double.NaN }
        for (t in (m - 1) until sz) {
            if (sd[t].isNaN() || mid[t].isNaN() || pctb[t - (m - 1)].isNaN()) continue
            val lowerT = mid[t] - k * sd[t]
            pb[t] = lowerT + pctb[t - (m - 1)] * (2.0 * k) * sd[t] / 100.0
        }
        return Boll(mid, up, dn, pctb, rollingMeanNan(pctb, m), pb)
    }

    // ══════════════════ 策略信号 ══════════════════
    /** 原版：BB>MA 持多 */
    private fun sigBase(b: Boll): IntArray {
        val n = b.pctb.size
        val out = IntArray(n)
        for (t in 0 until n) {
            val p = b.pctb[t]; val m = b.ma[t]
            out[t] = if (!p.isNaN() && !m.isNaN() && p > m) 1 else 0
        }
        return out
    }

    /** B缓冲带：BB>MA 买；BB < MA−buf 才卖。pxExit≠null 叠加 P_break 提前止损；pxEntry≠null 要求入场站上阈值价 */
    private fun sigBuffer(b: Boll, buf: Double, pxExit: DoubleArray? = null,
                          pxEntry: DoubleArray? = null): IntArray {
        val n = b.pctb.size
        val out = IntArray(n)
        var pos = 0
        for (t in 0 until n) {
            val p = b.pctb[t]; val m = b.ma[t]
            if (p.isNaN() || m.isNaN()) { out[t] = pos; continue }
            if (pos == 0 && p > m && pbAbove(b, pxEntry, t)) pos = 1
            else if (pos == 1 && (p < m - buf || pbSell(b, pxExit, t))) pos = 0
            out[t] = pos
        }
        return out
    }

    /** P_break 领先止损：今日价跌破阈值价 → 明日 MA6 必跌，今日就离场 */
    private fun pbSell(b: Boll, px: DoubleArray?, t: Int): Boolean {
        if (px == null) return false
        val v = b.pb[t]
        return t in px.indices && !v.isNaN() && px[t] < v
    }

    /** 入场确认：今日价站上阈值价 → 明日 MA6 将转升（暖机段 pb 为 NaN 时放行） */
    private fun pbAbove(b: Boll, px: DoubleArray?, t: Int): Boolean {
        if (px == null) return true
        val v = b.pb[t]
        if (v.isNaN()) return true
        return t in px.indices && px[t] >= v
    }

    /** 稳进快出：用 [bIn]（中位口径）确认买入，用 [bOut]（收盘口径）跌破才卖出 */
    private fun sigBlend(bIn: Boll, bOut: Boll, buf: Double, pxExit: DoubleArray? = null,
                         pxEntry: DoubleArray? = null): IntArray {
        val n = bIn.pctb.size
        val out = IntArray(n)
        var pos = 0
        for (t in 0 until n) {
            if (pos == 0) {
                val p = bIn.pctb[t]; val m = bIn.ma[t]
                if (!p.isNaN() && !m.isNaN() && p > m && pbAbove(bIn, pxEntry, t)) pos = 1
            } else {
                val p = bOut.pctb[t]; val m = bOut.ma[t]
                if (!p.isNaN() && !m.isNaN() && (p < m - buf || pbSell(bOut, pxExit, t))) pos = 0
            }
            out[t] = pos
        }
        return out
    }

    // ══════════════════ 回测（口径同 PC sim）══════════════════
    private fun sim(sig: IntArray, open: DoubleArray, start: Int, fee: Double = 0.0008): Stat {
        val n = open.size
        var eq = 1.0; var peak = 1.0; var mdd = 0.0
        var prev = 0; var entry = Double.NaN
        var trades = 0; var expo = 0
        val eps = ArrayList<Double>()
        for (t in start until n - 1) {
            val h = if (t >= 1) sig[t - 1] else 0
            if (h != prev) {
                eq *= (1 - fee)
                if (h == 1) { trades++; entry = eq }
                else if (!entry.isNaN()) { eps.add(eq / entry - 1); entry = Double.NaN }
            }
            if (h == 1) { eq *= open[t + 1] / open[t]; expo++ }
            prev = h
            peak = maxOf(peak, eq)
            mdd = minOf(mdd, eq / peak - 1)
        }
        if (!entry.isNaN()) eps.add(eq / entry - 1)
        val span = maxOf(1, n - 1 - start)
        val win = if (eps.isEmpty()) Double.NaN else eps.count { it > 0 } * 100.0 / eps.size
        return Stat((eq - 1) * 100, mdd * 100, trades, win, expo * 100.0 / span)
    }

    // ══════════════════ 数据加载 ══════════════════
    /** 取原始 60 分钟；hourly=true 直接使用，false 聚合成日线 */
    private suspend fun fetchBars(code0: String, hourly: Boolean): List<Bars> = withContext(Dispatchers.IO) {
        val full = if (code0.startsWith("sh") || code0.startsWith("sz")) code0
        else (if (code0[0] in "659") "sh" else "sz") + code0
        val entities = com.chin.stockanalysis.strategy.data.IntradayKlineFetcher(requireContext())
            .fetchHourlyHistory(full)
        val out = ArrayList<Bars>()
        if (entities.isEmpty()) return@withContext out
        if (hourly) {
            for (e in entities) out.add(Bars(e.datetime, e.open, e.high, e.low, e.close))
            return@withContext out
        }
        // 1H → 日线聚合
        var day = entities[0].datetime.substring(0, 10)
        var o = entities[0].open; var h = entities[0].high
        var l = entities[0].low; var c = entities[0].close
        for (i in 1 until entities.size) {
            val e = entities[i]; val d = e.datetime.substring(0, 10)
            if (d == day) { h = maxOf(h, e.high); l = minOf(l, e.low); c = e.close }
            else { out.add(Bars(day, o, h, l, c)); day = d; o = e.open; h = e.high; l = e.low; c = e.close }
        }
        out.add(Bars(day, o, h, l, c))
        out
    }

    private fun runAnalysis() {
        val code = codeEt.text.toString().trim()
        if (code.isEmpty()) return
        btn.isEnabled = false
        status.text = "计算中…"
        viewLifecycleOwner.lifecycleScope.launch {
            try {
                val bs = fetchBars(code, hourlyMode)
                if (bs.size < 60) { status.text = "数据不足（${bs.size}根）"; btn.isEnabled = true; return@launch }
                bars.clear(); bars.addAll(bs)
                dates.clear(); dates.addAll(bs.map { it.time })
                val n = etN.text.toString().toIntOrNull() ?: 12
                val k = etK.text.toString().toDoubleOrNull() ?: 2.0
                val m = etM.text.toString().toIntOrNull() ?: 6
                val buf = etBuf.text.toString().toDoubleOrNull() ?: 10.0
                val close = bars.map { it.close }.toDoubleArray()
                val open = bars.map { it.open }.toDoubleArray()
                // 两套口径：C=收盘价（通达信标准），M=开收中位价 (O+C)/2（减毛刺）
                val px = DoubleArray(bars.size) { (bars[it].open + bars[it].close) / 2.0 }
                val calc = withContext(Dispatchers.Default) {
                    val ma3 = rollingMean(close, 3)
                    val ma6 = rollingMean(close, 6)
                    val ma12 = rollingMean(close, 12)
                    val ma24 = rollingMean(close, 24)
                    val bbi = DoubleArray(close.size) { i ->
                        if (ma24[i].isNaN()) Double.NaN else (ma3[i] + ma6[i] + ma12[i] + ma24[i]) / 4.0
                    }
                    Triple(bollinger(close, n, k, m), bollinger(px, n, k, m), bbi)
                }
                val bC = calc.first; val bM = calc.second; val bbi = calc.third
                lastBollC = bC; lastBollM = bM
                pctbInfoTv.visibility = View.GONE
                pctbInfoMTv.visibility = View.GONE

                // 按所选策略口径出信号（两个 P_break 开关：止损 / 入场确认）
                val pb = cbPBreak.isChecked
                val pbIn = cbPBreakIn.isChecked
                val pxExit = if (pb) close else null    // 阈值价是价格口径，跌破判定用收盘价
                val pxEntry = if (pbIn) close else null
                val sig = when (stratMode) {
                    0 -> sigBuffer(bC, buf, pxExit, pxEntry)
                    1 -> sigBuffer(bM, buf, pxExit, pxEntry)
                    else -> sigBlend(bM, bC, buf, pxExit, pxEntry)
                }
                val sBase = sigBase(if (stratMode == 0) bC else bM)
                val sHold = IntArray(close.size) { 1 }
                val start = n + 150
                val stHold = sim(sHold, open, start)
                val stBase = sim(sBase, open, start)
                val stC = sim(sigBuffer(bC, buf), open, start)
                val stM = sim(sigBuffer(bM, buf), open, start)
                val stMC = sim(sigBlend(bM, bC, buf), open, start)
                val stCur = sim(sig, open, start)

                // 主图轨道跟随策略口径（保证买卖点与轨道自洽）
                renderMain(chart, if (stratMode == 0) bC else bM, sig, close.size)
                renderPctb(pctbChart, bC, close.size)    // 副图1：收盘口径
                renderPctb(pctbChartM, bM, close.size)   // 副图2：中位口径
                renderBbi(bbiChart, close, bbi, close.size)
                renderStats(stHold, stBase, stC, stM, stMC, stCur, buf)
                renderWarn(bC, bM, close, sig)
                val modeName = when (stratMode) {
                    0 -> "收盘C"; 1 -> "中位M"; else -> "中位买+收盘卖"
                }
                status.text = "${bars.size}根K线  口径=$modeName  买${countEdge(sig, true)} 卖${countEdge(sig, false)}"
            } catch (e: Exception) {
                status.text = "失败: ${e.message}"
            }
            btn.isEnabled = true
        }
    }

    private fun countEdge(sig: IntArray, buy: Boolean): Int {
        var c = 0
        for (t in 1 until sig.size)
            if (sig[t] == (if (buy) 1 else 0) && sig[t - 1] == (if (buy) 0 else 1)) c++
        return c
    }

    // ══════════════════ 图表配置 ══════════════════
    private fun dateFmt() = object : ValueFormatter() {
        override fun getFormattedValue(v: Float): String {
            val i = v.toInt()
            if (i !in dates.indices) return ""
            val d = dates[i]                       // 日线 "2026-11-03"；60分 "2026-11-03 15:00:00"
            return if (d.length >= 10) d.substring(2, 10) else d
        }
    }

    private fun setupMainChart(c: CombinedChart) {
        c.description.isEnabled = false
        c.legend.isEnabled = false
        c.setScaleEnabled(true)
        c.setPinchZoom(true)
        c.isDoubleTapToZoomEnabled = false
        c.setDrawGridBackground(false)
        c.setAutoScaleMinMaxEnabled(false)   // 拖动后不重算 → 手写 fitYToVisible 贴合可视区间
        c.xAxis.position = XAxis.XAxisPosition.BOTTOM
        c.xAxis.setDrawGridLines(false)
        c.xAxis.valueFormatter = dateFmt()
        c.xAxis.labelCount = 5
        c.axisRight.isEnabled = false
        c.axisLeft.textColor = GRAY
        c.axisLeft.textSize = 9f
        c.extraBottomOffset = 4f
        // 与混合策略页一致：固定视口偏移 → 点击/高亮/缩放后 content 宽度恒定，
        // 不会因 AUTO 偏移重算而缩小；主副图同偏移保证十字竖线对齐
        c.setViewPortOffsets(dp(48).toFloat(), dp(8).toFloat(), dp(8).toFloat(), dp(36).toFloat())
    }

    /**
     * 根据当前可视区间重算主图 Y 轴范围，使 K 线尽量撑满绘图区（与混合策略一致）。
     * 拖动/缩放后调用；[force] 跳过 60ms 节流（首帧/切换周期时用）。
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
            kotlin.math.abs(ax.axisMaximum - newMax) < span * 0.004f) return
        ax.axisMinimum = newMin
        ax.axisMaximum = newMax
        chart.notifyDataSetChanged()
        chart.invalidate()
    }

    private fun setupPctbChart(c: LineChart) {
        c.description.isEnabled = false
        c.legend.isEnabled = false
        c.setScaleEnabled(true)
        c.setPinchZoom(true)
        c.isDoubleTapToZoomEnabled = false
        c.setDrawGridBackground(false)
        c.xAxis.position = XAxis.XAxisPosition.BOTTOM
        c.xAxis.setDrawLabels(false)
        c.xAxis.setDrawGridLines(false)
        c.axisRight.isEnabled = false
        c.axisLeft.textColor = GRAY
        c.axisLeft.textSize = 9f
        // 通达信口径：BB 截断 −30~120，100=上轨 50=中轨 0=下轨 三条参考线
        for (lv in listOf(-30f, 0f, 50f, 100f)) {
            c.axisLeft.addLimitLine(LimitLine(lv, "").apply {
                lineColor = Color.parseColor("#CCCCCC"); lineWidth = 0.6f
                if (lv == 0f) enableDashedLine(6f, 4f, 0f)
            })
        }
        c.axisLeft.axisMinimum = -35f
        c.axisLeft.axisMaximum = 125f
        // 与主图同一固定偏移：两图 content 左边界/宽度完全一致，十字竖线不错位
        c.setViewPortOffsets(dp(48).toFloat(), dp(8).toFloat(), dp(8).toFloat(), dp(36).toFloat())
    }

    /** BBI 与收盘价同属价格量纲，Y 轴随可视区间自适应，不能套用 BB 的固定刻度。 */
    private fun setupBbiChart(c: CombinedChart) {
        c.description.isEnabled = false
        c.legend.isEnabled = false
        c.setScaleEnabled(true)
        c.setPinchZoom(true)
        c.setDragEnabled(true)
        c.isDoubleTapToZoomEnabled = false
        c.setDrawGridBackground(false)
        c.setAutoScaleMinMaxEnabled(true)
        c.xAxis.position = XAxis.XAxisPosition.BOTTOM
        c.xAxis.setDrawLabels(false)
        c.xAxis.setDrawGridLines(false)
        c.axisRight.isEnabled = false
        c.axisLeft.textColor = GRAY
        c.axisLeft.textSize = 9f
        c.setViewPortOffsets(dp(48).toFloat(), dp(8).toFloat(), dp(8).toFloat(), dp(36).toFloat())
    }

    private fun styleLine(ds: LineDataSet, color: Int, w: Float = 1.0f, dashed: Boolean = false): LineDataSet {
        ds.color = color
        ds.lineWidth = w
        ds.setDrawCircles(false)
        ds.setDrawValues(false)
        ds.isHighlightEnabled = false
        if (dashed) ds.enableDashedLine(8f, 5f, 0f)
        return ds
    }

    private fun toEntries(arr: DoubleArray, off: Int, cnt: Int): ArrayList<Entry> {
        val out = ArrayList<Entry>()
        for (i in off until off + cnt) {
            val v = arr[i]
            if (!v.isNaN()) out.add(Entry(i.toFloat(), v.toFloat()))
        }
        return out
    }

    // ══════════════════ 渲染 ══════════════════
    private fun renderMain(c: CombinedChart, b: Boll, sig: IntArray, upto: Int) {
        val off = 0
        val n = upto
        // K线
        val ces = ArrayList<CandleEntry>()
        for (i in off until n) {
            val k = bars[i]
            ces.add(CandleEntry(i.toFloat(), k.high.toFloat(), k.low.toFloat(), k.open.toFloat(), k.close.toFloat()))
        }
        val cds = CandleDataSet(ces, "K").apply {
            increasingColor = RED; increasingPaintStyle = Paint.Style.FILL
            decreasingColor = GREEN; decreasingPaintStyle = Paint.Style.FILL
            neutralColor = GRAY
            shadowColor = Color.parseColor("#888888"); shadowWidth = 0.8f
            setDrawValues(false)
            // 主图十字挂点：蜡烛覆盖全部 bar（三轨暖机段有 NaN 挂不住）
            isHighlightEnabled = true
            highLightColor = Color.parseColor("#555555")
            highlightLineWidth = 0.8f
        }
        // 买卖点（信号日 K 线位置）
        val buys = ArrayList<Entry>(); val sells = ArrayList<Entry>()
        for (t in maxOf(1, off) until n) {
            if (sig[t] == 1 && sig[t - 1] == 0) buys.add(Entry(t.toFloat(), (bars[t].low * 0.985).toFloat()))
            else if (sig[t] == 0 && sig[t - 1] == 1) sells.add(Entry(t.toFloat(), (bars[t].high * 1.015).toFloat()))
        }
        val line = LineData(
            styleLine(LineDataSet(toEntries(b.mid, off, n), "MID"), Color.parseColor("#AAAAAA"), 1.0f),
            styleLine(LineDataSet(toEntries(b.up, off, n), "UP"), Color.parseColor("#D0D0D0"), 0.8f),
            styleLine(LineDataSet(toEntries(b.dn, off, n), "DN"), Color.parseColor("#D0D0D0"), 0.8f),
        )
        val sc = ScatterData(
            ScatterDataSet(buys, "买").apply {
                setScatterShape(com.github.mikephil.charting.charts.ScatterChart.ScatterShape.TRIANGLE); scatterShapeSize = 16f
                color = RED; setDrawValues(false); isHighlightEnabled = false
            },
            ScatterDataSet(sells, "卖").apply {
                setScatterShape(com.github.mikephil.charting.charts.ScatterChart.ScatterShape.CHEVRON_DOWN); scatterShapeSize = 16f
                color = GREEN; setDrawValues(false); isHighlightEnabled = false
            },
        )
        val data = CombinedData()
        data.setData(CandleData(cds))
        data.setData(line)
        data.setData(sc)
        c.data = data
        c.xAxis.axisMinimum = off - 1f
        c.xAxis.axisMaximum = n + 1f
        val show = minOf(63, n)   // 默认显示约 3 个月（63 个交易日）
        c.setVisibleXRangeMaximum(show.toFloat())
        c.moveViewToX((n - show).toFloat())
        c.post { fitYToVisible(c, force = true) }
    }

    /** 通达信 BB：IF(RAWBB>120,120,IF(RAWBB<−30,−30,RAWBB)) */
    private fun tdxBB(arr: DoubleArray): DoubleArray =
        DoubleArray(arr.size) {
            when {
                arr[it].isNaN() -> Double.NaN
                arr[it] > 120.0 -> 120.0
                arr[it] < -30.0 -> -30.0
                else -> arr[it]
            }
        }

    private fun renderPctb(c: LineChart, b: Boll, upto: Int) {
        val off = 0; val n = upto
        val buf = etBuf.text.toString().toDoubleOrNull() ?: 10.0
        val bb = tdxBB(b.pctb)
        val ma = b.ma
        val bufLine = DoubleArray(ma.size) { if (ma[it].isNaN()) Double.NaN else ma[it] - buf }
        // 只有第一条线允许高亮（十字竖线挂点）
        val dsPctb = styleLine(LineDataSet(toEntries(bb, off, n), "BB"), BLACK, 1.2f)
            .apply { isHighlightEnabled = true; highLightColor = Color.parseColor("#555555") }
        c.data = LineData(
            dsPctb,
            styleLine(LineDataSet(toEntries(ma, off, n), "MA"), BLUE, 1.0f),
            styleLine(LineDataSet(toEntries(bufLine, off, n), "MA−buf"), BLUE, 0.8f, dashed = true),
        )
        c.xAxis.axisMinimum = off - 1f
        c.xAxis.axisMaximum = n + 1f
        val show = minOf(63, n)   // 与主图一致：默认 3 个月
        c.setVisibleXRangeMaximum(show.toFloat())
        c.moveViewToX((n - show).toFloat())
        c.invalidate()
    }

    /** BBI=(MA3+MA6+MA12+MA24)/4；CROSS(C,BBI) 红买，CROSS(BBI,C) 绿卖。 */
    private fun renderBbi(c: CombinedChart, close: DoubleArray, bbi: DoubleArray, upto: Int) {
        val off = 0; val n = upto
        val buys = ArrayList<Entry>(); val sells = ArrayList<Entry>()
        for (t in 1 until n) {
            if (bbi[t].isNaN() || bbi[t - 1].isNaN()) continue
            val buyCross = close[t - 1] <= bbi[t - 1] && close[t] > bbi[t]
            val sellCross = bbi[t - 1] <= close[t - 1] && bbi[t] > close[t]
            // 文字在收盘价附近略作偏移，避免压住价格线
            if (buyCross) buys.add(Entry(t.toFloat(), (close[t] * 0.985).toFloat()))
            else if (sellCross) sells.add(Entry(t.toFloat(), (close[t] * 1.015).toFloat()))
        }
        val dsClose = styleLine(LineDataSet(toEntries(close, off, n), "CLOSE"), BLACK, 1.2f)
            .apply { isHighlightEnabled = true; highLightColor = Color.parseColor("#555555") }
        val line = LineData(
            dsClose,
            styleLine(LineDataSet(toEntries(bbi, off, n), "BBI"), ORANGE, 1.2f),
        )
        val sc = ScatterData(
            ScatterDataSet(buys, "↑买").apply {
                setScatterShape(com.github.mikephil.charting.charts.ScatterChart.ScatterShape.CIRCLE)
                scatterShapeSize = 7f
                color = RED; setDrawValues(true); valueTextColor = RED; valueTextSize = 11f
                isHighlightEnabled = false
                valueFormatter = object : ValueFormatter() {
                    override fun getPointLabel(entry: Entry?): String = "↑买"
                }
            },
            ScatterDataSet(sells, "↓卖").apply {
                setScatterShape(com.github.mikephil.charting.charts.ScatterChart.ScatterShape.CIRCLE)
                scatterShapeSize = 7f
                color = GREEN; setDrawValues(true); valueTextColor = GREEN; valueTextSize = 11f
                isHighlightEnabled = false
                valueFormatter = object : ValueFormatter() {
                    override fun getPointLabel(entry: Entry?): String = "↓卖"
                }
            },
        )
        val data = CombinedData()
        data.setData(line)
        data.setData(sc)
        c.data = data
        c.xAxis.axisMinimum = off - 1f
        c.xAxis.axisMaximum = n + 1f
        val show = minOf(63, n)
        c.setVisibleXRangeMaximum(show.toFloat())
        c.moveViewToX((n - show).toFloat())
        c.invalidate()
    }

    // ══════════════════ 主副图联动（缩放同步 + 十字光标跨图）══════════════════
    /** [onSelect]：任一图出现十字光标（x=bar 索引）或清除（null）时回调，用于左上角读数 */
    private fun linkCharts(charts: List<BarLineChartBase<*>>,
                           onSelect: ((Float?) -> Unit)? = null,
                           onViewport: ((BarLineChartBase<*>) -> Unit)? = null) {
        if (charts.size <= 1) return
        fun syncFrom(src: BarLineChartBase<*>) {
            val sv = FloatArray(9)
            src.viewPortHandler.matrixTouch.getValues(sv)
            charts.forEach { dst ->
                if (dst !== src) {
                    val dm = Matrix(dst.viewPortHandler.matrixTouch)
                    val dv = FloatArray(9)
                    dm.getValues(dv)
                    dv[Matrix.MSCALE_X] = sv[Matrix.MSCALE_X]
                    dv[Matrix.MTRANS_X] = sv[Matrix.MTRANS_X]
                    dm.setValues(dv)
                    dst.viewPortHandler.refresh(dm, dst, true)
                }
            }
        }
        var linking = false
        charts.forEach { c ->
            // 关闭「拖动=十字扫描」，单指拖动改为平移 K 线（与混合策略一致）
            c.setHighlightPerDragEnabled(false)
            c.onChartGestureListener = object : OnChartGestureListener {
                override fun onChartGestureStart(me: MotionEvent?, g: ChartGesture?) {}
                override fun onChartGestureEnd(me: MotionEvent?, g: ChartGesture?) {
                    // 轻点/长按不改视口 → 跳过同步（否则 refresh 会因两图宽度差钳位变形）
                    when (g) {
                        ChartGesture.SINGLE_TAP, ChartGesture.DOUBLE_TAP,
                        ChartGesture.LONG_PRESS, ChartGesture.NONE, null -> {}
                        else -> { syncFrom(c); onViewport?.invoke(c) }
                    }
                }
                override fun onChartLongPressed(me: MotionEvent?) {}
                override fun onChartDoubleTapped(me: MotionEvent?) {}
                override fun onChartSingleTapped(me: MotionEvent?) {}
                override fun onChartFling(me: MotionEvent?, me2: MotionEvent?, vx: Float, vy: Float) {}
                override fun onChartScale(me: MotionEvent?, scaleX: Float, scaleY: Float) { syncFrom(c); onViewport?.invoke(c) }
                override fun onChartTranslate(me: MotionEvent?, dX: Float, dY: Float) { syncFrom(c); onViewport?.invoke(c) }
            }
            c.setOnChartValueSelectedListener(object : OnChartValueSelectedListener {
                override fun onValueSelected(e: Entry, h: Highlight) {
                    onSelect?.invoke(h.x)
                    if (linking) return
                    linking = true
                    charts.forEach { o -> if (o !== c) syncHighlight(o, h.x) }
                    linking = false
                }
                override fun onNothingSelected() {
                    onSelect?.invoke(null)
                    if (linking) return
                    linking = true
                    charts.forEach { o -> if (o !== c) o.highlightValue(null, false) }
                    linking = false
                }
            })
        }
    }

    /** CombinedChart 需手工构造带 dataIndex 的 Highlight，否则三参重载 get(-1) 崩 */
    private fun syncHighlight(chart: BarLineChartBase<*>, x: Float) {
        val combined = chart.data as? CombinedData
        if (combined != null) {
            val all = combined.allData
            for (i in all.indices) {
                val dsi = all[i].dataSets.indexOfFirst { it.isHighlightEnabled }
                if (dsi >= 0) {
                    val hl = Highlight(x, Float.NaN, dsi)
                    hl.dataIndex = i
                    chart.highlightValue(hl, false)
                    return
                }
            }
            return
        }
        val dsi = chart.data?.dataSets?.indexOfFirst { it.isHighlightEnabled } ?: -1
        if (dsi >= 0) chart.highlightValue(x, dsi, false)
    }

    /** 副图1左上角读数（收盘口径） */
    private fun showPctbInfo(x: Float) = fillInfo(lastBollC, pctbInfoTv, x)

    /** 副图2左上角读数（中位口径） */
    private fun showPctbInfoM(x: Float) = fillInfo(lastBollM, pctbInfoMTv, x)

    /** 左上角十字光标读数：BB(截断值) / MA6 + 相对前一根的升降箭头（红升绿降） */
    private fun fillInfo(b: Boll?, tv: TextView, x: Float) {
        if (b == null) return
        val i = x.toInt()
        if (i !in b.pctb.indices) { tv.visibility = View.GONE; return }
        val bb = b.pctb[i].coerceIn(-30.0, 120.0)
        val ma = b.ma[i]
        if (bb.isNaN() || ma.isNaN()) { tv.visibility = View.GONE; return }
        val prevBb = if (i > 0) b.pctb[i - 1].coerceIn(-30.0, 120.0) else Double.NaN
        val prevMa = if (i > 0) b.ma[i - 1] else Double.NaN
        val sb = android.text.SpannableStringBuilder()
        fun add(label: String, v: Double, prev: Double) {
            sb.append("$label ${fmtPct(v)} ")
            if (prev.isNaN()) return
            val (arrow, color) = when {
                v > prev -> "▲" to RED
                v < prev -> "▼" to GREEN
                else -> "—" to GRAY
            }
            val start = sb.length
            sb.append(arrow)
            sb.setSpan(android.text.style.ForegroundColorSpan(color), start, sb.length,
                android.text.Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
        }
        add("BB", bb, prevBb)
        sb.append("  ")
        add("MA6", ma, prevMa)
        tv.text = sb
        tv.visibility = View.VISIBLE
    }

    // ══════════════════ 警示价横幅 ══════════════════
    /**
     * 明日 MA6 转升所需的收盘临界价（P_break），两个口径各一行。
     * 价格越接近阈值，底色/字色越深：≤0.5% 深红 → ≤1.5% 红 → ≤3% 橙 → 其余蓝。
     */
    private fun renderWarn(bC: Boll?, bM: Boll?, close: DoubleArray, sig: IntArray) {
        val ctx = requireContext()
        warnBox.removeAllViews()
        if (bC == null || bM == null || close.isEmpty()) { warnBox.visibility = View.GONE; return }
        val last = close.last()
        warnBox.visibility = View.VISIBLE
        warnBox.addView(tv("⚠ 警示价 · 明日 MA6 转升所需收盘价", BLACK, 12f, true)
            .apply { setPadding(dp(2), dp(2), dp(2), dp(2)) })

        fun line(label: String, pbArr: DoubleArray) {
            val pb = pbArr.lastOrNull { !it.isNaN() } ?: return
            val need = (pb / last - 1) * 100
            val a = abs(need)
            // 越接近阈值，颜色越深、字号越大
            val (fg, bg, stroke) = when {
                a <= 0.5 -> Triple(Color.parseColor("#B71C1C"), "#FFEBEE", "#E53935")
                a <= 1.5 -> Triple(Color.parseColor("#E53935"), "#FFEBEE", "#FFCDD2")
                a <= 3.0 -> Triple(Color.parseColor("#E65100"), "#FFF3E0", "#FFE0B2")
                else -> Triple(BLUE, "#F5F5F5", "#E0E0E0")
            }
            val sz = when {
                a <= 0.5 -> 19f
                a <= 1.5 -> 18f
                a <= 3.0 -> 17f
                else -> 15f
            }
            val row = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                background = roundedBg(bg, stroke, 8)
                setPadding(dp(8), dp(6), dp(8), dp(6))
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT).apply { topMargin = dp(3) }
            }
            row.addView(tv(label, GRAY, 12f).apply {
                layoutParams = LinearLayout.LayoutParams(dp(50), LinearLayout.LayoutParams.WRAP_CONTENT)
            })
            row.addView(tv("%.2f".format(pb), fg, sz, true).apply {
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            })
            val hint = if (need >= 0) "需涨 ${"%.2f".format(need)}%" else "已高出 ${"%.2f".format(-need)}%"
            row.addView(tv(hint, fg, 12.5f, a <= 1.5).apply {
                gravity = Gravity.END
            })
            warnBox.addView(row)
        }
        line("收盘C", bC.pb)
        line("中位M", bM.pb)

        // ── 买卖提示（阈值双向解读）──
        val pb = bC.pb.lastOrNull { !it.isNaN() }
        val lastSig = sig.lastOrNull() ?: 0
        val holding = lastSig == 1
        val stateTxt = if (holding) "持仓中" else "空仓"
        if (pb != null) {
            val below = last < pb
            val distPct = abs(last / pb - 1) * 100
            val near = distPct <= 1.5
            val (txt, col) = when {
                below && holding -> "🔴 已跌破阈值 → MA6 转跌，触发卖出" to Color.parseColor("#B71C1C")
                below -> "🔴 低于阈值 → MA6 转跌，暂不买入" to Color.parseColor("#E53935")
                near && holding -> "🟡 贴近阈值 → 一旦跌破即卖，注意止损" to Color.parseColor("#E65100")
                near -> "🟡 贴近阈值 → 明日 MA6 可能转升，关注入场" to Color.parseColor("#E65100")
                holding -> "🟢 站上阈值 → MA6 转升，继续持有" to GREEN
                else -> "🟢 站上阈值 → MA6 转升，可考虑入场" to GREEN
            }
            warnBox.addView(tv(txt, col, 13f, true).apply {
                val dark = com.chin.stockanalysis.config.UiTheme.isDark(ctx)
                background = roundedBg(if (dark) "#2A2A2A" else "#FAFAFA", if (dark) "#444444" else "#EEEEEE", 6)
                setPadding(dp(8), dp(6), dp(8), dp(6))
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT).apply { topMargin = dp(4) }
            })
            warnBox.addView(tv("现价 ${"%.2f".format(last)}　当前状态：$stateTxt（按最近一根K线信号）",
                GRAY, 10f).apply { setPadding(dp(2), dp(2), 0, 0) })
        } else {
            warnBox.addView(tv("现价 ${"%.2f".format(last)}", GRAY, 10f)
                .apply { setPadding(dp(2), dp(2), 0, 0) })
        }
    }

    // ══════════════════ 统计卡 ══════════════════
    private fun renderStats(hold: Stat, base: Stat, stC: Stat, stM: Stat, stMC: Stat,
                            stCur: Stat, bufV: Double) {
        val ctx = requireContext()
        statBox.removeAllViews()
        fun f1(v: Double) = if (v.isNaN()) "-" else "%.1f".format(v)
        val head = arrayOf("策略", "收益%", "MDD%", "笔数", "胜率%", "持仓%")
        val rows = arrayOf(
            arrayOf("买持", f1(hold.total), f1(hold.mdd), "1", "-", "100"),
            arrayOf("BB×MA(${if (stratMode == 0) "C" else "M"})", f1(base.total), f1(base.mdd), "${base.trades}", f1(base.win), f1(base.expo)),
            arrayOf("收盘C B带", f1(stC.total), f1(stC.mdd), "${stC.trades}", f1(stC.win), f1(stC.expo)),
            arrayOf("中位M B带", f1(stM.total), f1(stM.mdd), "${stM.trades}", f1(stM.win), f1(stM.expo)),
            arrayOf("中位买+收盘卖", f1(stMC.total), f1(stMC.mdd), "${stMC.trades}", f1(stMC.win), f1(stMC.expo)),
            arrayOf("当前设置", f1(stCur.total), f1(stCur.mdd), "${stCur.trades}", f1(stCur.win), f1(stCur.expo)),
        )
        val highlight = 5
        val tbl = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            background = roundedBg("#FFFFFF", "#E0E0E0", 8)
            setPadding(dp(6), dp(4), dp(6), dp(4))
        }
        fun rowLine(cells: Array<String>, bold: Boolean, hi: Boolean) {
            val r = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL }
            cells.forEachIndexed { i, s ->
                r.addView(tv(s, if (hi) BLUE else BLACK, 11f, bold).apply {
                    layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT,
                        if (i == 0) 1.9f else 1f)
                    gravity = if (i == 0) Gravity.START else Gravity.CENTER
                })
            }
            tbl.addView(r)
        }
        rowLine(head, true, false)
        rows.forEachIndexed { i, r -> rowLine(r, i == highlight, i == highlight) }
        statBox.addView(tbl)
        val sw = buildString {
            append(when (stratMode) { 0 -> "收盘C"; 1 -> "中位M"; else -> "中位买+收盘卖" })
            if (cbPBreak.isChecked) append(" + 阈值止损")
            if (cbPBreakIn.isChecked) append(" + 阈值入场确认")
        }
        statBox.addView(tv("当前设置：$sw   缓冲带=${fmt2(bufV)}", GRAY, 10f)
            .apply { setPadding(dp(2), dp(2), 0, 0) })
    }

    // ══════════════════ 逐K全屏回放 ══════════════════
    private fun openReplayDialog() {
        val ctx = requireContext()
        val n = etN.text.toString().toIntOrNull() ?: 12
        val k = etK.text.toString().toDoubleOrNull() ?: 2.0
        val m = etM.text.toString().toIntOrNull() ?: 6
        val buf = etBuf.text.toString().toDoubleOrNull() ?: 10.0
        val close = bars.map { it.close }.toDoubleArray()
        val px = DoubleArray(bars.size) { (bars[it].open + bars[it].close) / 2.0 }   // 开收中位价
        val bC = bollinger(close, n, k, m)
        val bM = bollinger(px, n, k, m)
        val b = if (stratMode == 0) bC else bM   // 布林只用历史，可全量预计算（无未来函数）
        val bbAll = tdxBB(b.pctb)
        val pxExit = if (cbPBreak.isChecked) close else null
        val pxEntry = if (cbPBreakIn.isChecked) close else null
        val sig = when (stratMode) {
            0 -> sigBuffer(bC, buf, pxExit, pxEntry)
            1 -> sigBuffer(bM, buf, pxExit, pxEntry)
            else -> sigBlend(bM, bC, buf, pxExit, pxEntry)
        }

        val dlg = android.app.Dialog(ctx, android.R.style.Theme_Material_Light_NoActionBar_Fullscreen)
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(8), dp(6), dp(8), dp(8))
            setBackgroundColor(com.chin.stockanalysis.config.UiTheme.bgColor(ctx))
        }
        val dProg = tv("", GRAY, 11f).apply {
            maxLines = 1; isSingleLine = true
            ellipsize = android.text.TextUtils.TruncateAt.END
        }
        root.addView(dProg, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(18)))
        val dMain = CombinedChart(ctx)
        root.addView(dMain, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))
        val dSub = LineChart(ctx)
        root.addView(dSub, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(110)))
        val dLog = tv("", GRAY, 10f)
        val dLogScroll = ScrollView(ctx).apply { addView(dLog) }
        root.addView(dLogScroll, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(84)))
        val ctrl = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        val btnPause = Button(ctx).apply { text = "⏸ 暂停"; textSize = 11f }
        val btnSpeed = Button(ctx).apply { text = speedText(); textSize = 11f }
        val btnReset = Button(ctx).apply { text = "⏮ 重置"; textSize = 11f }
        val btnExit = Button(ctx).apply { text = "✕ 退出"; textSize = 11f }
        ctrl.addView(btnPause); ctrl.addView(btnSpeed); ctrl.addView(btnReset); ctrl.addView(btnExit)
        root.addView(ctrl)
        dlg.setContentView(root)

        setupMainChart(dMain)
        setupPctbChart(dSub)
        linkCharts(listOf(dMain, dSub))

        var paused = false
        val WIN = 120   // 固定窗口推进（视口不动 → 无闪烁）
        fun renderAt(idx: Int) {
            val off = maxOf(0, idx - WIN + 1)
            val cnt = idx - off + 1
            // 主图（窗口段）
            val ces = ArrayList<CandleEntry>()
            for (i in off..idx) {
                val kBar = bars[i]
                ces.add(CandleEntry(i.toFloat(), kBar.high.toFloat(), kBar.low.toFloat(),
                    kBar.open.toFloat(), kBar.close.toFloat()))
            }
            val cds = CandleDataSet(ces, "K").apply {
                increasingColor = RED; increasingPaintStyle = Paint.Style.FILL
                decreasingColor = GREEN; decreasingPaintStyle = Paint.Style.FILL
                neutralColor = GRAY
                shadowColor = Color.parseColor("#888888"); shadowWidth = 0.8f
                setDrawValues(false); isHighlightEnabled = false
            }
            val buys = ArrayList<Entry>(); val sells = ArrayList<Entry>()
            for (t in maxOf(1, off)..idx) {
                if (sig[t] == 1 && sig[t - 1] == 0) buys.add(Entry(t.toFloat(), (bars[t].low * 0.985).toFloat()))
                else if (sig[t] == 0 && sig[t - 1] == 1) sells.add(Entry(t.toFloat(), (bars[t].high * 1.015).toFloat()))
            }
            val line = LineData(
                styleLine(LineDataSet(toEntries(b.mid, off, cnt), "MID"), Color.parseColor("#AAAAAA"), 1.0f),
                styleLine(LineDataSet(toEntries(b.up, off, cnt), "UP"), Color.parseColor("#D0D0D0"), 0.8f),
                styleLine(LineDataSet(toEntries(b.dn, off, cnt), "DN"), Color.parseColor("#D0D0D0"), 0.8f),
            )
            val sc = ScatterData(
                ScatterDataSet(buys, "买").apply {
                    setScatterShape(com.github.mikephil.charting.charts.ScatterChart.ScatterShape.TRIANGLE); scatterShapeSize = 15f
                    color = RED; setDrawValues(false); isHighlightEnabled = false
                },
                ScatterDataSet(sells, "卖").apply {
                    setScatterShape(com.github.mikephil.charting.charts.ScatterChart.ScatterShape.CHEVRON_DOWN); scatterShapeSize = 15f
                    color = GREEN; setDrawValues(false); isHighlightEnabled = false
                },
            )
            val data = CombinedData()
            data.setData(CandleData(cds)); data.setData(line); data.setData(sc)
            dMain.data = data
            dMain.xAxis.axisMinimum = off - 1f
            dMain.xAxis.axisMaximum = idx + 2f
            dMain.fitScreen()
            dMain.invalidate()
            // 副图（窗口段，通达信 −30~120 口径）
            val bb = bbAll
            val maD = b.ma
            val bufLine = DoubleArray(maD.size) { if (maD[it].isNaN()) Double.NaN else maD[it] - buf }
            val dsPctb = styleLine(LineDataSet(toEntries(bb, off, cnt), "BB"), BLACK, 1.2f)
                .apply { isHighlightEnabled = true; highLightColor = Color.parseColor("#555555") }
            dSub.data = LineData(
                dsPctb,
                styleLine(LineDataSet(toEntries(maD, off, cnt), "MA"), BLUE, 1.0f),
                styleLine(LineDataSet(toEntries(bufLine, off, cnt), "MA−buf"), BLUE, 0.8f, dashed = true),
            )
            dSub.xAxis.axisMinimum = off - 1f
            dSub.xAxis.axisMaximum = idx + 2f
            dSub.fitScreen()
            dSub.invalidate()
        }

        fun startJob() {
            paused = false; btnPause.text = "⏸ 暂停"
            var idx = (n + 30).coerceAtMost(bars.size - 1)   // 暖机段后起步
            var prevB = 0; var prevS = 0
            replayJob = viewLifecycleOwner.lifecycleScope.launch {
                while (isActive && idx < bars.size) {
                    while (isActive && paused) delay(120)
                    if (!isActive) break
                    renderAt(idx)
                    dProg.text = "${idx + 1}/${bars.size}  ${bars[idx].time}  收${fmt2(bars[idx].close)}  " +
                        "BB=${fmtPct(bbAll[idx])}  MA=${fmtPct(b.ma[idx])}"
                    // 信号事件 diff
                    val sb = StringBuilder()
                    var cb = 0; var cs = 0
                    for (t in 1..idx) {
                        if (sig[t] == 1 && sig[t - 1] == 0) cb++
                        else if (sig[t] == 0 && sig[t - 1] == 1) cs++
                    }
                    if (cb > prevB) {
                        sb.append("🔴 买入 @${fmt2(bars[idx].close)}（${bars[idx].time}）\n"); prevB = cb
                    }
                    if (cs > prevS) {
                        sb.append("🟢 卖出 @${fmt2(bars[idx].close)}（${bars[idx].time}）\n"); prevS = cs
                    }
                    if (sb.isNotEmpty()) {
                        dLog.append(sb.toString())
                        dLogScroll.post { dLogScroll.fullScroll(View.FOCUS_DOWN) }
                    }
                    idx++
                    delay(replaySpeedMs)
                }
                if (idx >= bars.size) { dProg.text = "回放完成 ${bars.size}/${bars.size}"; replayJob = null }
            }
        }
        btnPause.setOnClickListener {
            if (replayJob == null) return@setOnClickListener
            paused = !paused
            btnPause.text = if (paused) "▶ 继续" else "⏸ 暂停"
        }
        btnSpeed.setOnClickListener {
            replaySpeedMs = when (replaySpeedMs) { 1200L -> 500L; 500L -> 300L; 300L -> 120L; 120L -> 60L; else -> 1200L }
            btnSpeed.text = speedText()
        }
        btnReset.setOnClickListener { replayJob?.cancel(); replayJob = null; dLog.text = ""; startJob() }
        btnExit.setOnClickListener { dlg.dismiss() }
        dlg.setOnDismissListener { replayJob?.cancel(); replayJob = null; replayDlg = null }

        dlg.show()
        replayDlg = dlg
        startJob()
    }

    private fun speedText() = when (replaySpeedMs) {
        1200L -> "速度 慢"; 500L -> "速度 中"; 300L -> "速度 快"; 120L -> "速度 极快"; else -> "速度 飞快"
    }

    // ══════════════════ 小工具 ══════════════════
    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()
    private fun fmt2(v: Double) = "%.2f".format(v)
    private fun fmtPct(v: Double) = if (v.isNaN()) "-" else "%.2f".format(v)
    private fun tv(s: String, color: Int, size: Float, bold: Boolean = false): TextView {
        val t = TextView(requireContext())
        t.text = s; t.setTextColor(color); t.textSize = size
        if (bold) t.setTypeface(null, android.graphics.Typeface.BOLD)
        return t
    }

    private fun roundedBg(fill: String, stroke: String, r: Int) = GradientDrawable().apply {
        setColor(Color.parseColor(fill))
        setStroke(dp(1), Color.parseColor(stroke))
        cornerRadius = dp(r).toFloat()
    }
}

