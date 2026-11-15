package com.chin.stockanalysis.strategy.trade

import android.graphics.Color

import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
import android.graphics.Paint
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.util.Log
import android.view.Gravity
import android.view.LayoutInflater
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.CheckBox
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.data.StockPoolAggregator
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Eval
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Outcome
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Plot
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Sig
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.TechBar
import com.github.mikephil.charting.charts.CombinedChart
import com.chin.stockanalysis.ui.SafeCombinedChart
import com.github.mikephil.charting.charts.LineChart
import com.github.mikephil.charting.components.LimitLine
import com.github.mikephil.charting.components.XAxis
import com.github.mikephil.charting.data.BarData
import com.github.mikephil.charting.data.BarDataSet
import com.github.mikephil.charting.data.BarEntry
import com.github.mikephil.charting.data.CandleData
import com.github.mikephil.charting.data.CandleDataSet
import com.github.mikephil.charting.data.CandleEntry
import com.github.mikephil.charting.data.CombinedData
import com.github.mikephil.charting.data.Entry
import com.github.mikephil.charting.data.LineData
import com.github.mikephil.charting.data.LineDataSet
import com.github.mikephil.charting.formatter.ValueFormatter
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * ## 量化选股 →「技术指标」Tab（与 短线/中线/长线 平级）
 *
 * 7 个技术信号（MACD6139 / WR / RSI / OBV / SKDJ / BIAS-QL / BOLL）各自可开关，
 * 每个买入确认计 20 分；扫描本地股票池，结果含每信号评分；点击股票查看 K线 + 7 个信号副图。
 */
class TechIndicatorQuantFragment : Fragment() {

    private val RED = Color.parseColor("#E53935")
    private val GREEN = Color.parseColor("#43A047")
    private val ORANGE = Color.parseColor("#E65100")
    private val BLUE = Color.parseColor("#1976D2")
    private val GRAY = Color.parseColor("#999999")

    private data class StockResult(
        val code: String,
        val name: String,
        val bars: List<TechBar>,   // 绘图用（最近60根≈3个月，升序）
        val outcome: Outcome,
        val close: Double,
        val changePct: Double
    )

    private lateinit var statusTv: TextView
    private lateinit var bodyBox: LinearLayout
    /** 顶部「刷新」胶囊（原「扫描」按钮） */
    private var scanBtn: TextView? = null
    // 2026-10-31 用户口径：顶部参考 ETF 页重建（仅主板 / 时间 / 刷新 + tab / 搜索）
    private var onlyMain: Boolean
        get() = QuantWorkbenchState.mainBoardOnly
        set(v) { QuantWorkbenchState.mainBoardOnly = v }
    private var filterQuery = ""
    /** 结果展示上限（2026-11-06 用户口径：满分/高分票太多，最多显示 30 只）。
     *  可由 backtest_params.json 的 tech_extras.max_shown 下发覆盖。 */
    private val MAX_SHOWN_DEFAULT = 30

    // 2026-11-01：tab 与 ETF 页统一 —— 0=持仓成分（只看实仓）、1=可埋伏（全池，默认）
    private var holdOnly = false
    private var holdCodes: Set<String> = emptySet()
    private var techBar: QuantUiKit.RadarBar? = null

    /** 切 tab：true=持仓成分（只看实仓），false=埋伏（全池，默认）。只改展示，不改信号口径。 */
    private fun setTab(hold: Boolean) {
        holdOnly = hold
        techBar?.setSelected(hold)
        if (hold && holdCodes.isEmpty()) {
            viewLifecycleOwner.lifecycleScope.launch {
                holdCodes = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                    runCatching {
                        StockDatabase.getInstance(requireContext().applicationContext)
                            .realPositionDao().getAllActive().map { it.stockCode }.toSet()
                    }.getOrDefault(emptySet())
                }
                if (!isAdded) return@launch
                status(if (holdCodes.isEmpty()) "当前无实仓" else "持仓 ${holdCodes.size} 只（只显示落在扫描结果里的）")
                if (lastResults.isNotEmpty()) rerenderResultRows()
            }
        }
        if (lastResults.isNotEmpty()) rerenderResultRows()
    }

    /** 主板口径（与因子页一致）：排除创业板 sz300/sz301、科创板 sh688、北交所 bj。 */
    private fun isMainBoard(code: String): Boolean =
        !(code.startsWith("sz300") || code.startsWith("sz301") ||
            code.startsWith("sh688") || code.startsWith("bj"))

    /** 结果行的展示过滤（仅主板 + 搜索词 + 持仓成分），不改扫描/入账口径。 */
    private fun visibleResults(): List<StockResult> {
        var list = lastResults
        if (onlyMain) list = list.filter { isMainBoard(it.code) }
        // 2026-11-08 用户定稿：pos120 开 = 只留 pos120<0.5（板块高位直接筛掉）
        if (com.chin.stockanalysis.strategy.gate.BoardPosGate.on(requireContext()))
            list = list.filterNot { com.chin.stockanalysis.strategy.gate.BoardPosGate.isHigh(requireContext(), it.code) }
        // 2026-11-01：持仓成分 = 只过滤展示，信号判定口径与全池完全一致
        if (holdOnly) list = list.filter { holdCodes.contains(it.code) }
        if (filterQuery.isNotBlank()) {
            list = com.chin.stockanalysis.util.StockSearch.rank(filterQuery, list) {
                listOf(it.code, it.name)
            }
        }
        return list
    }
    // 2026-10-31 用户口径：删掉「全选/全不选」与 6 信号勾选列表，信号固定全开
    private val sigChecks = LinkedHashMap<Sig, CheckBox>()
    private var lastResults: List<StockResult> = emptyList()
    private var scanSerial = 0

    private val signalColors = intArrayOf(
        Color.parseColor("#E65100"), Color.parseColor("#1976D2"),
        Color.parseColor("#9C27B0"), Color.parseColor("#00897B"),
        Color.parseColor("#6A1B9A"), Color.parseColor("#5D4037")
    )

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            // 2026-11-08 用户报「指标页背景是白色，跟其他页面合不来」：
            // 全站深色页统一 #0E1116（ETF/抄底/因子/雷达同色），浅灰 #F5F6FA 已下线。
            setBackgroundColor(Color.parseColor("#0E1116"))
            // 2026-10-30 防回归：显式 MATCH_PARENT。程序化 root 若被宿主按 WRAP 量高，
            // 下面 weight=1 的结果区就分不到空间（历史上 ETF 页白屏就是这个坑）。
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT
            )
        }

        // ── 固定配置区 ──
        // 2026-10-30 二次修（logcat 实证：root=1080x1636 / config=1080x1636 / scroll=1080x0）：
        // 上一版「配置区(wrap) + 结果区(height=0,weight=1)」在真机上配置区被量成整页高度、结果区被挤成 0。
        // 现整页改成 ETF/分红页那套：root → ScrollView → column(配置区 + 结果区)，**全链路不用 weight**，
        // 任何一级都不可能被挤成 0。
        val configBox = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            // 2026-11-08：配置区白底同样改深色（否则顶部一条白、下面深色，割裂感更重）
            setBackgroundColor(Color.parseColor("#0E1116"))
            setPadding(dp(10), dp(8), dp(10), dp(8)
            )
            // 2026-10-31 用户口径：顶部区域**参考 ETF 页重建**
            //   行1：仅主板 | 时间 | spacer | 刷新
            //   行2：6 信号全开 | spacer | 🔍搜索
            //   行3（默认隐藏）：搜索框（只过滤结果行，不改扫描口径）
            // 2026-11-08 用户定稿：控制条统一走 QuantUiKit.radarBar（六页共用，禁止各页手写）
            //   行1：持仓成分  仅主板●  pos120●  🔍  埋伏   ……   刷新
            //   不再显示日期（用户口径：彻底删掉）
            val irb = QuantUiKit.radarBar(
                ctx,
                onlyMain = onlyMain,
                onOnlyMain = { c -> onlyMain = c; if (lastResults.isNotEmpty()) rerenderResultRows() },
                holdSelected = holdOnly,
                onHold = { setTab(true) },
                onAmbush = { setTab(false) },
                onSearchText = { q ->
                    filterQuery = q
                    if (lastResults.isNotEmpty()) rerenderResultRows()
                },
                searchHint = "代码/名称/拼音 · 模糊搜索",
                onPos120 = { if (lastResults.isNotEmpty()) rerenderResultRows() }
            )
            techBar = irb
            scanBtn = null
            // ⚠ 显式 MATCH×WRAP：复用自带 lp 会被 ScrollView 量成整页高
            addView(irb.root, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ))
            statusTv = TextView(ctx).apply {
                textSize = 10f; setTextColor(GRAY)
                setPadding(dp(2), dp(4), dp(2), 0)
            }
            addView(statusTv, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ))
            irb.setSelected(holdOnly)   // 初始选中「埋伏」（全池）
        }

        // ── 单滚动结构：配置区与结果区同在一个 ScrollView 的 column 里（无 weight，永不塌陷）──
        val column = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        column.addView(configBox, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT
        ))
        bodyBox = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(8), dp(10), dp(16))
        }
        column.addView(bodyBox, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT
        ))
        val scroll = ScrollView(ctx)
        scroll.addView(column, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ))
        // 2026-11-09 用户需求③：指标页下拉刷新（重扫全池）
        root.addView(com.chin.stockanalysis.strategy.trade.ui.QuantUiKit.swipeWrap(ctx, scroll) {
            startScan()
        }, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.MATCH_PARENT
        ))
        renderIdleHint()
        // 自检（2026-10-30）：任何一级为 0 就是塌陷点，一次 logcat 即可定位。
        // 正常应为 config≈100dp、op≈26dp、每个勾选框 h>0 且 w>0、scroll>0。
        root.post {
            Log.i(
                "TechIndicator",
                "布局自检 root=${root.width}x${root.height} sv=${scroll.width}x${scroll.height} " +
                    "col=${column.width}x${column.height} config=${configBox.width}x${configBox.height} " +
                    "body=${bodyBox.width}x${bodyBox.height} " +
                    "cb=${sigChecks.values.map { "${it.width}x${it.height}" }}"
            )
        }
        // 2026-11-03 用户口径：进页默认自动刷新，不再等用户手动点「刷新」
        // （首次切到本页 onCreateView 只执行一次；之后切回由 refresh() 兜底）
        root.post { if (isAdded) startScan() }
        return root
    }

    /** 工作台切回本页时回调（结果已在内存，无需重扫；首次由 onCreateView 自动扫） */
    fun refresh() { /* no-op */ }

    private fun status(s: String) {
        if (!isAdded) return
        activity?.runOnUiThread { if (isAdded && ::statusTv.isInitialized) statusTv.text = s }
    }

    private fun renderIdleHint() {
        bodyBox.removeAllViews()
        bodyBox.addView(TextView(requireContext()).apply {
            text = "勾选上方信号后点「扫描」。\n数据来自本地日K（建议先在 PC/守护同步行情）。"
            textSize = 11f
            setTextColor(GRAY)
            setPadding(0, dp(12), 0, 0)
        })
    }

    // ═══════════════════════ 扫描 ═══════════════════════

    private fun startScan() {
        // 2026-10-31 用户口径：不再让用户勾选信号 —— 7 个信号默认全部启用
        val enabled: Set<Sig> = Sig.values().toSet()
        val serial = ++scanSerial
        scanBtn?.isEnabled = false
        scanBtn?.alpha = 0.5f
        bodyBox.removeAllViews()
        lifecycleScope.launch {
            val ctx = requireContext()
            try {
                status("📡 正在整合股票池…")
                val pool = withContext(Dispatchers.IO) { StockPoolAggregator.collect(ctx) }
                if (pool.codes.isEmpty()) {
                    status("⚠️ 各股票池均为空"); renderIdleHint(); return@launch
                }
                val db = StockDatabase.getInstance(ctx)
                val nameMap = HashMap<String, String>()
                runCatching { db.stockBasicDao().getByCodes(pool.codes).forEach { if (it.name.isNotBlank()) nameMap[it.code] = it.name } }
                runCatching {
                    val missing = pool.codes.filter { nameMap[it].isNullOrBlank() }
                    if (missing.isNotEmpty()) db.dailySnapshotDao().getLastNames(missing)
                        .forEach { if (nameMap[it.code].isNullOrBlank() && it.name.isNotBlank()) nameMap[it.code] = it.name }
                }
                val targets = pool.codes.filterNot { isRiskName(nameMap[it] ?: "") }
                status("📡 池内 ${targets.size} 只，开始计算信号…")

                val results = ArrayList<StockResult>()
                var scanned = 0; var skipped = 0
                for (code in targets) {
                    if (serial != scanSerial) return@launch
                    val nm = nameMap[code] ?: code
                    scanned++
                    if (scanned % 20 == 0) status("⏳ $scanned/${targets.size} · 命中 ${results.size}")
                    val candles = withContext(Dispatchers.IO) {
                        runCatching { db.dailySnapshotDao().getByCode(code, 250) }.getOrDefault(emptyList())
                    }
                    if (candles.size < 60) { skipped++; continue }
                    val asc = candles.sortedBy { it.date }
                    val bars = asc.map { TechBar(it.date, it.open.ifZero(it.close), it.high, it.low, it.close, it.volume.toDouble()) }
                    val outcome = withContext(Dispatchers.Default) {
                        runCatching { TechSignalEngine.evaluate(bars, enabled, techWeights()) }.getOrNull()
                    } ?: continue
                    if (outcome.total <= 0) continue
                    val last = asc.last(); val prev = asc.getOrNull(asc.size - 2)
                    val chg = if (last.changePct != 0.0) last.changePct
                    else if (prev != null && prev.close > 0) (last.close - prev.close) / prev.close * 100 else 0.0
                    val r = StockResult(code, nm, bars.takeLast(60), outcome, last.close, chg)
                    results.add(r)
                    // 实时插入（按分排序位）
                    withContext(Dispatchers.Main) {
                        if (serial != scanSerial || !isAdded) return@withContext
                        insertResultRow(r)
                    }
                }
                if (serial != scanSerial) return@launch
                val sorted = results.sortedWith(
                    compareByDescending<StockResult> { it.outcome.total }
                        .thenByDescending { it.outcome.hitCount }
                        .thenBy { it.code }
                )
                // 2026-11-06 用户口径：高分票太多 → 最多显示 30 只；
                // 上限与权重都从 backtest_params.json 下发，APK 下载拟合参数后立即生效。
                val capped = sorted.take(maxShown())
                lastResults = capped
                rerenderResultRows()
                status("✅ 扫描 ${targets.size} 只（K线不足跳过 $skipped）→ 命中 ${results.size} 只，展示前 ${capped.size} 只（${weightTag()} · 按总分分档）")
            } catch (e: Exception) {
                status("⚠️ 扫描失败：${e.message}")
            } finally {
                if (serial == scanSerial) { scanBtn?.isEnabled = true; scanBtn?.alpha = 1f }
            }
        }
    }

    /**
     * 2026-11-06：指标权重从「矩阵拟合参数」下发。
     * `backtest_params.json` 的 tech_signal_weights 由 _tech_signal_weight_fit.py 三段回测拟合；
     * APK「下载拟合参数」(BacktestParamsLoader.importParams) 后内存立即生效，无需重新打包。
     * 未配置 → 空 Map → TechSignalEngine 回退等权 20×7（旧行为）。
     */
    private var cachedWeights: Map<String, Int>? = null
    private fun techWeights(): Map<String, Int> {
        if (cachedWeights == null) {
            cachedWeights = runCatching {
                com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader
                    .techSignalWeights(requireContext())
            }.getOrDefault(emptyMap())
        }
        return cachedWeights ?: emptyMap()
    }
    private fun maxShown(): Int = runCatching {
        com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader
            .techIntExtra(requireContext(), "max_shown", MAX_SHOWN_DEFAULT)
    }.getOrDefault(MAX_SHOWN_DEFAULT)
    private fun weightTag() = if (techWeights().isEmpty()) "等权20×7" else "拟合权重"

    private fun isRiskName(name: String) =
        name.contains("ST", ignoreCase = true) || name.contains("退")

    private fun Double.ifZero(f: Double) = if (this == 0.0) f else this

    // ═══════════════════════ 结果列表 ═══════════════════════

    private fun insertResultRow(r: StockResult) {
        // 简化：逐条追加到末尾，扫描结束后统一按分重排（rerenderResultRows）
        bodyBox.addView(buildResultRow(r))
    }

    private fun rerenderResultRows() {
        bodyBox.removeAllViews()
        bodyBox.addView(summaryHeader())
        // 2026-10-30 用户需求：指标页统计「总分分桶 + 5 日内最高点成功率 + 平均日振幅」
        // —— 振幅就是做T空间（<2.5% 做T是负贡献），分数越高且振幅够大才值得做T。
        val stv = TextView(requireContext()).apply {
            text = "指标成功率：统计中…"
            textSize = 10.5f
            setTextColor(Color.parseColor("#FFB74D"))
            setPadding(0, 0, 0, dp(6))
        }
        bodyBox.addView(stv)
        syncLedger(stv)
        // 2026-10-31：展示按「仅主板 + 搜索词」过滤（扫描与入账口径不变）
        val shown = visibleResults()
        if (shown.isEmpty() && lastResults.isNotEmpty()) {
            bodyBox.addView(TextView(requireContext()).apply {
                text = "（当前筛选无结果：仅主板/搜索词 过滤了 ${lastResults.size} 只）"
                textSize = 11f; setTextColor(GRAY); setPadding(0, dp(6), 0, 0)
            })
        }
        // 2026-11-01：按总分分档展示（相对最高分），一眼看出强弱分层
        // 注意：outcome.total 是 Int，必须先 toDouble 再算比例（否则 maxOfOrNull ?: 1.0
        // 会把类型推成 Number，比例乘法直接编译不过）
        val topScore = ((shown.maxOfOrNull { it.outcome.total } ?: 1).toDouble()).coerceAtLeast(1.0)
        val strong = shown.filter { it.outcome.total.toDouble() >= topScore * 0.80 }
        val mid = shown.filter {
            it.outcome.total.toDouble() < topScore * 0.80 && it.outcome.total.toDouble() >= topScore * 0.60
        }
        val weak = shown.filter { it.outcome.total.toDouble() < topScore * 0.60 }
        fun section(title: String, list: List<StockResult>) {
            if (list.isEmpty()) return
            bodyBox.addView(TextView(requireContext()).apply {
                text = "$title （${list.size}）"
                textSize = 11.5f
                setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#FFB74D"))
                setPadding(dp(2), dp(10), dp(2), dp(2))
            })
            list.forEach { bodyBox.addView(buildResultRow(it)) }
        }
        section("🔥 强信号（≥80% 最高分）", strong)
        section("⭐ 中等（60~80%）", mid)
        section("○ 观察（<60%）", weak)
    }

    /** 记录当前入选票（总分做分桶）并刷新成功率；幂等，重复渲染不会重复入账。 */
    private fun syncLedger(tv: TextView) {
        if (!isAdded || lastResults.isEmpty()) return
        val ctx = requireContext().applicationContext
        val items = lastResults.map {
            PickSignalLedger.Item(
                code = it.code, name = it.name, entry = it.close,
                score = it.outcome.total.toDouble(), tag = "短线"
            )
        }
        viewLifecycleOwner.lifecycleScope.launch {
            PickSignalLedger.syncAndReport(
                ctx, PickSignalLedger.SRC_TECH, items, horizon = 5, tv = tv,
                bands = PickSignalLedger.bands(listOf(100.0, 80.0, 60.0, 40.0)),
                needScore = true, title = "指标总分成功率"
            )
        }
    }

    /** 2026-11-06：满分 = 启用信号的权重之和；未下发权重时回退 en×20（旧口径）。 */
    private fun fullScore(o: Outcome): Int {
        val w = techWeights()
        if (w.isEmpty()) return o.enabledCount * 20
        return o.evals.filter { it.enabled }.sumOf { w[it.sig.key] ?: 20 }
    }
    private fun weightOf(key: String): Int = techWeights()[key] ?: 20

    private fun summaryHeader(): TextView = TextView(requireContext()).apply {
        val en = lastResults.firstOrNull()?.outcome?.enabledCount ?: 0
        val full = lastResults.firstOrNull()?.let { fullScore(it.outcome) } ?: (en * 20)
        text = "入选 ${lastResults.size} 只（上限 ${maxShown()}）· 满分 $full（${weightTag()}）· 按总分降序\n" +
            "⚠ 回测：按指标总分取 Top30 无正向超额（手册 §41），本页仅作打分/做T观察，不作买入信号"
        textSize = 11f
        setTypeface(typeface, Typeface.BOLD)
        setTextColor(ORANGE)
        setPadding(0, dp(2), 0, dp(6))
    }

    private fun buildResultRow(r: StockResult): View {
        val ctx = requireContext()
        val o = r.outcome
        return LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            background = GradientDrawable().apply {
                // 2026-10-31 卡片化：结果行也是 #0E1116 卡片（原先白卡深字，与 ETF 页不一致）
                setColor(Color.parseColor("#121A24"))
                cornerRadius = dp(10).toFloat()
                setStroke(dp(1), Color.parseColor("#1C2530"))
            }
            setPadding(dp(8), dp(6), dp(8), dp(6))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(8) }
            isClickable = true
            // 顶部行：名称代码 + 总分 + 涨跌
            val top = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
            top.addView(TextView(ctx).apply {
                text = "${r.name} ${r.code.takeLast(6)}"
                textSize = 13f; setTypeface(typeface, Typeface.BOLD)
                setTextColor(Color.parseColor("#E6EDF3"))
                layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
            })
            top.addView(TextView(ctx).apply {
                text = "${o.total}分"
                textSize = 15f; setTypeface(typeface, Typeface.BOLD); setTextColor(RED)
                setPadding(dp(6), 0, dp(6), 0)
            })
            top.addView(TextView(ctx).apply {
                text = "${if (r.changePct >= 0) "+" else ""}${"%.2f".format(r.changePct)}%"
                textSize = 12f
                setTextColor(if (r.changePct >= 0) RED else GREEN)
            })
            addView(top)
            // 每信号评分 chips
            val chips = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                setPadding(0, dp(6), 0, 0)
            }
            o.evals.forEach { ev ->
                chips.addView(TextView(ctx).apply {
                    val enTxt = if (ev.enabled) "${shortName(ev.sig)} ${ev.score}" else "${shortName(ev.sig)} ·"
                    text = enTxt
                    textSize = 9f
                    val (bg, fg) = when {
                        // 深色卡片下的 chip 配色（2026-10-31 卡片化）
                        !ev.enabled -> Color.parseColor("#161D28") to Color.parseColor("#66707C")
                        ev.bullish -> Color.parseColor("#3A1418") to Color.parseColor("#FF7B7B")
                        else -> Color.parseColor("#1B2430") to Color.parseColor("#9AA7B4")
                    }
                    setBackgroundColor(bg)
                    setTextColor(fg)
                    setPadding(dp(6), dp(2), dp(6), dp(2))
                    layoutParams = LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
                    ).apply { marginEnd = dp(5) }
                })
            }
            addView(chips)
            setOnClickListener { showDetail(r) }
        }
    }

    private fun shortName(s: Sig) = when (s) {
        Sig.MACD -> "MACD"; Sig.WR -> "WR"; Sig.RSI -> "RSI"
        Sig.OBV -> "OBV"; Sig.SKDJ -> "SKDJ"; Sig.BIAS -> "BIAS"; Sig.BOLL -> "BOLL"
    }

    // ═══════════════════════ 详情（K线 + 6 信号副图） ═══════════════════════

    private fun showDetail(r: StockResult) {
        val ctx = requireContext()
        bodyBox.removeAllViews()
        val o = r.outcome

        // 返回按钮
        bodyBox.addView(TextView(ctx).apply {
            text = "← 返回扫描结果"
            textSize = 13f; setTypeface(typeface, Typeface.BOLD); setTextColor(Color.WHITE)
            setBackgroundColor(BLUE); gravity = Gravity.CENTER
            setPadding(dp(12), dp(8), dp(12), dp(8))
            isClickable = true
            setOnClickListener { rerenderResultRows(); scrollTop() }
        })
        // 标题 + 总分
        bodyBox.addView(card { c ->
            c.addView(TextView(ctx).apply {
                text = "${r.name} ${r.code.takeLast(6)}"
                textSize = 13f; setTypeface(typeface, Typeface.BOLD)
                setTextColor(Color.parseColor("#E6EDF3"))
            })
            c.addView(TextView(ctx).apply {
                text = "技术指标总分 ${o.total} / ${fullScore(o)} · 命中 ${o.hitCount}/${o.enabledCount} 信号" +
                    " · ${r.bars.first().date} ~ ${r.bars.last().date}"
                textSize = 11f; setTextColor(GRAY); setPadding(0, dp(2), 0, dp(6))
            })
            // 每信号评分 + 状态
            o.evals.forEach { ev -> c.addView(evalLine(ev)) }
        })
        // K线
        bodyBox.addView(card { c ->
            c.addView(cardTitle("📈 K线（最近 ${r.bars.size} 根）"))
            c.addView(buildCandle(r.bars, 220))
        })
        // 7 个信号副图（按引擎顺序，含未勾选的也展示以便观察；评分仅对勾选生效）
        for (sig in Sig.values()) {
            val plot = o.plots[sig] ?: continue
            val ev = o.evals.first { it.sig == sig }
            bodyBox.addView(card { c ->
                c.addView(cardTitle(chartTitle(sig, ev)))
                c.addView(buildPlot(r.bars, plot, sig == Sig.MACD || plot.bars != null, 150))
            })
        }
        scrollTop()
    }

    private fun chartTitle(sig: Sig, ev: Eval): String {
        val scoreTxt = if (ev.enabled) "${ev.score}分" else "未启用"
        val flag = if (ev.enabled && ev.bullish) "🔴 买入确认" else if (!ev.enabled) "⚪" else "⚫"
        return "$flag ${sig.label} · $scoreTxt · ${ev.state}"
    }

    private fun evalLine(ev: Eval): View {
        val ctx = requireContext()
        return LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(3), 0, dp(3))
            addView(TextView(ctx).apply {
                text = if (ev.enabled && ev.bullish) "🔴" else if (ev.enabled) "⚫" else "⚪"
                textSize = 12f
                layoutParams = LinearLayout.LayoutParams(dp(24), ViewGroup.LayoutParams.WRAP_CONTENT)
            })
            addView(TextView(ctx).apply {
                text = ev.sig.label
                textSize = 11f; setTextColor(Color.parseColor("#C7D0DA"))
                layoutParams = LinearLayout.LayoutParams(dp(110), ViewGroup.LayoutParams.WRAP_CONTENT)
            })
            addView(TextView(ctx).apply {
                // 2026-11-06：显示该信号的**实际权重分**（不再是统一 20 分）
                text = if (ev.enabled) (if (ev.bullish) "${weightOf(ev.sig.key)} 分" else "0 分") else "—"
                textSize = 12f; setTypeface(typeface, Typeface.BOLD)
                setTextColor(if (ev.enabled && ev.bullish) RED else Color.parseColor("#9AA7B4"))
                layoutParams = LinearLayout.LayoutParams(dp(48), ViewGroup.LayoutParams.WRAP_CONTENT)
            })
            addView(TextView(ctx).apply {
                text = ev.state
                textSize = 11f; setTextColor(GRAY)
            })
        }
    }

    private fun scrollTop() {
        var v: View? = bodyBox.parent as? View
        while (v != null && v !is ScrollView) v = v.parent as? View
        (v as? ScrollView)?.post { v.fullScroll(View.FOCUS_UP) }
    }

    // ═══════════════════════ 图表 ═══════════════════════

    /**
     * 指标页图表交互（2026-11-15 用户口径）：Zoom **只放大 X 轴**（时间轴），
     * Y 轴锁定全量范围不放大，蜡烛/线的视觉大小也不随缩放变化。
     * 横向拖拽平移（把边缘内容拖入可视中心）。双指/拖拽时抢占父容器拦截，避免被外层 ScrollView 吃掉。
     */
    private fun enableChartInteraction(chart: com.github.mikephil.charting.charts.BarLineChartBase<*>) {
        chart.setScaleEnabled(true)
        chart.setPinchZoom(false)              // 双指分别控 X/Y；关掉 Y 缩放后，捏合只放大 X
        chart.setScaleXEnabled(true)
        chart.setScaleYEnabled(false)          // ★ Y 轴不放大
        chart.setDragEnabled(true)             // 横向拖拽平移
        chart.setDoubleTapToZoomEnabled(false) // 关闭双击放大，避免误触
        chart.setHighlightPerTapEnabled(false)
        chart.setHighlightPerDragEnabled(false)
        chart.setVisibleXRangeMinimum(8f)      // 限制最大放大程度，避免单根占满
        chart.isAutoScaleMinMaxEnabled = false // Y 固定，不随可见 X 区间重算
        chart.setOnTouchListener { _, e ->
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN, MotionEvent.ACTION_POINTER_DOWN, MotionEvent.ACTION_MOVE ->
                    chart.parent?.requestDisallowInterceptTouchEvent(true)
                MotionEvent.ACTION_UP, MotionEvent.ACTION_POINTER_UP, MotionEvent.ACTION_CANCEL ->
                    chart.parent?.requestDisallowInterceptTouchEvent(false)
            }
            false // 交回 MPAndroidChart 处理缩放/平移
        }
    }

    /** Y 轴锁定为全量数据 min/max（+上下 6% 呼吸），X 缩放不牵动 Y。 */
    private fun lockFullRangeY(chart: com.github.mikephil.charting.charts.BarLineChartBase<*>) {
        try {
            val d = chart.data ?: return
            var mn = Double.MAX_VALUE; var mx = -Double.MAX_VALUE
            for (k in 0 until d.dataSetCount) {
                val ds = d.getDataSetByIndex(k) ?: continue
                if (!ds.isVisible || ds.entryCount == 0) continue
                for (j in 0 until ds.entryCount) {
                    val y = ds.getEntryForIndex(j)?.y?.toDouble() ?: continue
                    if (y < mn) mn = y
                    if (y > mx) mx = y
                }
            }
            if (mn >= mx) return
            val pad = (mx - mn) * 0.06
            chart.axisLeft.axisMinimum = (mn - pad).toFloat()
            chart.axisLeft.axisMaximum = (mx + pad).toFloat()
        } catch (_: Exception) {
        }
    }

    private fun buildCandle(bars: List<TechBar>, h: Int): CombinedChart {
        val chart = SafeCombinedChart(requireContext())
        chart.layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(h))
        chart.setBackgroundColor(Color.parseColor("#0E1116"))
        chart.description.isEnabled = false
        chart.legend.isEnabled = false
        // 原生 pinch 缩放（聚焦手势中心、只缩放数据、不放大整卡）+ 横向拖拽平移（把边缘内容拖入可视中心）
        enableChartInteraction(chart)
        // 只显示近段窗口：横向拖拽可把更早的历史（边缘内容）拖入可视中心；不启用 pinch 放大
        chart.setVisibleXRangeMaximum(Math.min(bars.size, 150).toFloat())
        chart.moveViewToX((bars.size - 1).toFloat())
        val es = ArrayList<CandleEntry>(bars.size)
        bars.forEachIndexed { i, b -> es.add(CandleEntry(i.toFloat(), b.high.toFloat(), b.low.toFloat(), b.open.toFloat(), b.close.toFloat())) }
        val ds = CandleDataSet(es, "").apply {
            shadowColor = Color.parseColor("#999999"); shadowWidth = 1f
            increasingPaintStyle = Paint.Style.FILL; decreasingPaintStyle = Paint.Style.FILL
            increasingColor = RED; decreasingColor = GREEN
            isHighlightEnabled = false; setDrawValues(false)
            barSpace = 0.8f   // 蜡烛占比固定，X 缩小时不因每单位变宽而被"拉宽"
        }
        chart.data = CombinedData().apply { setData(CandleData(ds)) }
        styleX(chart, bars)
        lockFullRangeY(chart)
        chart.axisLeft.textSize = 8f; chart.axisLeft.textColor = GRAY
        chart.axisLeft.gridColor = Color.parseColor("#222B36")
        chart.axisRight.isEnabled = false
        chart.post { chart.invalidate() }
        return chart
    }

    /** 通用信号副图：bars!=null 用柱+线组合（MACD），否则纯多线；带参考线/买卖箭头 */
    private fun buildPlot(bars: List<TechBar>, plot: Plot, combined: Boolean, h: Int): View {
        val n = bars.size
        // 全量值的上下界，用于放置买卖箭头
        var yMin = Double.MAX_VALUE; var yMax = -Double.MAX_VALUE
        fun consider(v: Double) { if (!v.isNaN()) { if (v < yMin) yMin = v; if (v > yMax) yMax = v } }
        plot.lines.forEach { ln -> ln.second.forEach { consider(it) } }
        plot.bars?.forEach { consider(it) }
        if (yMin == Double.MAX_VALUE) { yMin = 0.0; yMax = 100.0 }
        val pad = (yMax - yMin).coerceAtLeast(1.0) * 0.06

        val dates = bars.map { it.date }
        fun xAxisFormatter() = object : ValueFormatter() {
            override fun getFormattedValue(value: Float): String {
                val i = value.toInt(); return if (i in dates.indices) dates[i].takeLast(5) else ""
            }
        }

        val lineData = LineData()
        plot.lines.forEachIndexed { li, (name, arr) ->
            val es = ArrayList<Entry>()
            arr.forEachIndexed { i, v -> if (!v.isNaN()) es.add(Entry(i.toFloat(), v.toFloat())) }
            lineData.addDataSet(LineDataSet(es, name).apply {
                color = signalColors[li % signalColors.size]; lineWidth = 1.2f
                setDrawCircles(false); setDrawValues(false); isHighlightEnabled = false
            })
        }
        // 3f：买卖点默认隐藏，放大到 ≤40 根时才显示
        val buyDs = arrowSet(plot.buys.map { Entry(it.toFloat(), (yMin - pad).toFloat()) }, true, RED)
        val sellDs = arrowSet(plot.sells.map { Entry(it.toFloat(), (yMax + pad).toFloat()) }, false, GREEN)
        lineData.addDataSet(buyDs)
        lineData.addDataSet(sellDs)

        val refs = plot.refs

        if (combined) {
            val chart = SafeCombinedChart(requireContext())
            chart.layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(h))
            chart.setBackgroundColor(Color.parseColor("#0E1116"))
            chart.description.isEnabled = false
            chart.legend.isEnabled = false
            enableChartInteraction(chart)
            // 只显示近段窗口：横向拖拽可把更早的历史（边缘内容）拖入可视中心；不启用 pinch 放大
            chart.setVisibleXRangeMaximum(Math.min(n, 150).toFloat())
            chart.moveViewToX((n - 1).toFloat())
            chart.drawOrder = arrayOf(CombinedChart.DrawOrder.BAR, CombinedChart.DrawOrder.LINE)
            if (plot.bars != null) {
                val be = ArrayList<BarEntry>(); val cs = ArrayList<Int>()
                plot.bars.forEachIndexed { i, v ->
                    if (!v.isNaN()) {
                        be.add(BarEntry(i.toFloat(), v.toFloat()))
                        cs.add(if (v >= 0) RED else GREEN)
                    }
                }
                val bds = BarDataSet(be, "MACD柱").apply { setColors(cs); setDrawValues(false); isHighlightEnabled = false }
                val bd = BarData(bds).apply { barWidth = 0.6f }
                val cd = CombinedData()
                cd.setData(bd); cd.setData(lineData)
                chart.data = cd
            } else {
                chart.data = CombinedData().apply { setData(lineData) }
            }
            styleX(chart, bars)
            applyAxis(chart.axisLeft, refs, plot.inverted)
            if (!plot.inverted) lockFullRangeY(chart)  // Y 锁定全量，X 缩放不放大 Y
            chart.axisRight.isEnabled = false

            chart.post { chart.invalidate() }
            return chart
        } else {
            val chart = LineChart(requireContext())
            chart.layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(h))
            chart.setBackgroundColor(Color.parseColor("#0E1116"))
            chart.description.isEnabled = false
            chart.legend.isEnabled = false
            enableChartInteraction(chart)
            // 只显示近段窗口：横向拖拽可把更早的历史（边缘内容）拖入可视中心；不启用 pinch 放大
            chart.setVisibleXRangeMaximum(Math.min(n, 150).toFloat())
            chart.moveViewToX((n - 1).toFloat())
            chart.data = lineData
            styleX(chart, bars)
            applyAxis(chart.axisLeft, refs, plot.inverted)
            if (!plot.inverted) lockFullRangeY(chart)  // Y 锁定全量，X 缩放不放大 Y
            chart.axisRight.isEnabled = false

            chart.post { chart.invalidate() }
            return chart
        }
    }

    private fun arrowSet(es: List<Entry>, up: Boolean, color: Int): LineDataSet =
        LineDataSet(es, if (up) "买" else "卖").apply {
            this.color = Color.TRANSPARENT
            setDrawCircles(true); circleRadius = 3f; setCircleColor(color)
            // 买卖点圆点常显（不再随缩放显隐）
            setDrawValues(false)
            valueTextColor = color; valueTextSize = 7f
            val label = if (up) "买" else "卖"
            valueFormatter = object : ValueFormatter() {
                override fun getPointLabel(e: Entry?): String = label
            }
            isVisible = true
            isHighlightEnabled = false
        }

    private fun styleX(chart: com.github.mikephil.charting.charts.BarLineChartBase<*>, bars: List<TechBar>) {
        chart.xAxis.apply {
            position = XAxis.XAxisPosition.BOTTOM
            granularity = (bars.size / 5).coerceAtLeast(1).toFloat()
            labelCount = 5; textSize = 8f; textColor = GRAY
            setDrawGridLines(false); setAvoidFirstLastClipping(true)
            val dates = bars.map { it.date }
            valueFormatter = object : ValueFormatter() {
                override fun getFormattedValue(value: Float): String {
                    val i = value.toInt(); return if (i in dates.indices) dates[i].takeLast(5) else ""
                }
            }
        }
    }

    private fun applyAxis(axis: com.github.mikephil.charting.components.YAxis, refs: List<Pair<Double, String>>, inverted: Boolean) {
        axis.textSize = 8f; axis.textColor = GRAY
        axis.gridColor = Color.parseColor("#222B36")
        axis.removeAllLimitLines()
        refs.forEach { (v, lbl) ->
            axis.addLimitLine(LimitLine(v.toFloat(), lbl).apply {
                lineColor = Color.parseColor("#3A4756"); lineWidth = 1f
                textSize = 7f; textColor = GRAY
            })
        }
        if (inverted) { axis.axisMinimum = 0f; axis.axisMaximum = 100f; axis.isInverted = true }
    }

    // ═══════════════════════ 通用 UI ═══════════════════════

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density + 0.5f).toInt()

    /** 卡片标题：对齐 ETF 页（13f / #FFB74D / 不加粗）。 */
    private fun cardTitle(t: String) = TextView(requireContext()).apply {
        text = t; textSize = 13f
        setTextColor(Color.parseColor("#FFB74D")); setPadding(0, 0, 0, dp(4))
    }

    /**
     * 2026-10-31 用户需求：整页卡片化 —— 与 ETF 页同观感：
     * `#0E1116` 卡片 + 13f `#FFB74D` 标题 + 10f 数据行（原先这里是**白卡 12f 深字**）。
     */
    private fun card(build: (LinearLayout) -> Unit) = LinearLayout(requireContext()).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(dp(8), dp(6), dp(8), dp(6))
        background = GradientDrawable().apply {
            setColor(Color.parseColor("#0E1116")); cornerRadius = dp(10).toFloat()
            setStroke(dp(1), Color.parseColor("#1C2530"))
        }
        layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { topMargin = dp(8) }
        build(this)
    }
}
