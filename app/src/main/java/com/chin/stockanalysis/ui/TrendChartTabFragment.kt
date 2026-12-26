package com.chin.stockanalysis.ui

import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.webkit.WebView
import android.webkit.WebViewClient
import android.app.AlertDialog
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import androidx.recyclerview.widget.RecyclerView
import androidx.viewpager2.widget.ViewPager2
import com.github.mikephil.charting.charts.CombinedChart
import com.chin.stockanalysis.ui.SafeCombinedChart
import com.github.mikephil.charting.charts.LineChart
import com.github.mikephil.charting.listener.OnChartGestureListener
import com.github.mikephil.charting.data.CandleData
import com.github.mikephil.charting.data.CandleDataSet
import com.github.mikephil.charting.data.CombinedData
import com.github.mikephil.charting.data.Entry
import com.github.mikephil.charting.data.LineData
import com.github.mikephil.charting.data.LineDataSet
import com.chin.stockanalysis.ai.AiProviderPool
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.analysis.TrendPatternEngine
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.trade.TechIndicatorQuantFragment
import com.chin.stockanalysis.strategy.data.HistoricalDataFetcher
import com.chin.stockanalysis.strategy.data.StockPoolAggregator
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.text.TextRecognition
import com.google.mlkit.vision.text.chinese.ChineseTextRecognizerOptions
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.ConcurrentHashMap
import android.graphics.BitmapFactory

/**
 * ## 股票栏目 — 「K线趋势」页签（v1）
 *
 * 页内两个子页（点击顶部按钮切换 / 左右滑动切换）：
 * - 子页 0「📡 扫描股票池」：一键扫描（自选/AI精选/备选池/龙头池/实仓/持仓 → 去重
 *   → 增量更新K线 → 本地形态识别 → 注入趋势图谱）。扫描结果以列表展示，
 *   每行 = 该股的 K 线形态卡片。
 * - 子页 1「📈 趋势图」：WebView 加载 trend_charts/index.html 形态图谱。
 *
 * 交互约定：
 * - 点击扫描结果「左侧（股票名称区域）」→ 直接在该行下方展开：该股 K 线图 + 匹配的图谱迷你图
 *   （再点一次收起），无需离开扫描结果。
 * - 点击扫描结果「右侧 SAR / 📈形态 标签」→ 自动滑到「趋势图」子页，
 *   并 focusPatternByEn 自动匹配定位到该股对应的图谱 index（高亮 + 滚动到视野中央）。
 * - 输入股票名称或代码 → 自动补数据并注入/定位该股形态。
 * - 「📷 选择截图」→ OCR 识别截图 K 线形态，AI 解析后注入图谱并定位。
 */
class TrendChartTabFragment : Fragment() {

    private lateinit var statusTv: TextView
    private lateinit var scanToggle: TextView
    private lateinit var trendToggle: TextView
    private lateinit var pager: ViewPager2

    private var scanToolRow: LinearLayout? = null   // 仅「扫描股票池」子页显示的扫描/截图/搜索工具行

    // 2026-10-25 用户需求：热力图从「热门行情」移回本页，与「趋势图 / 轮动」并列。
    // 顶部子页切换 = 扫描股票池 / 趋势图 / 轮动 / 热力图（纯文本标签，无 emoji）。
    // rotation / heatmap 都是 Fragment，用 featureHost + featureShown 挂载显隐切换（WebView 重建代价高）。
    private var rotationToggle: TextView? = null
    private var heatmapToggle: TextView? = null
    /** 2026-11-08：「指标」由雷达迁入技术扫描，作为第三个子页。 */
    private var indicatorToggle: TextView? = null
    private var featureHost: FrameLayout? = null
    private var featureShown: String? = null      // null / "rotation" / "heatmap" / "indicator"

    private var webView: WebView? = null
    private var webReady = false
    private var lastFocusEn: String? = null
    private var scanListBox: LinearLayout? = null
    private var scanScroll: ScrollView? = null
    private var scanSerial = 0
    // 下拉刷新 5 分钟节流（手动点「扫描」不受限）
    private var lastPullRefreshAt = 0L
    // 2026-11-25：固定在排序栏下方的表头（不随列表滚动）
    private var fixedHeadRow: android.view.View? = null
    // 2026-11-24 用户要求：所有扫描入口统一 5 分钟节流（自动/按钮/下拉），避免一进页面就重扫
    private var lastAnyScanAt = 0L
    // 排序模式：0=波段低吸/高抛 1=上升优先 2=下降优先
    private var scanSortMode = 0
    // 2026-11-24：波段低吸/高抛 toggle 状态
    private var buyModeOn = false
    private var sellModeOn = false
    private var upModeOn = false
    private var downModeOn = false
    // 2026-12-19：wave谷双拐优先（BB谷拐+OBV谷拐+买点≥3）toggle
    private var waveModeOn = false
    // 2026-12-25：股池→埋伏精选 TOP10（按评分最高前10）裸码集合，用于收敛扫描显示
    private var ambushTop10Codes: Set<String> = emptySet()
    private fun updateToggleStyle(btn: TextView?, on: Boolean, label: String) {
        btn ?: return
        btn.text = (if (on) "☑ " else "☐ ") + label
        btn.setTextColor(Color.parseColor(if (on) "#FFFFFF" else "#607D8B"))
        (btn.background as? GradientDrawable)?.setColor(
            Color.parseColor(if (on) "#E65100" else "#EEEEEE"))
    }
    private var sortBtns = arrayOfNulls<TextView>(5)
    /** 每行携带的排序元数据（放在 cell.tag 上） */
    private data class RowMeta(val bull: Boolean, val score: Int, val wave: Boolean = false,
                               val buyPoint: Int = 0, val sellPoint: Int = 0,
                               val waveValley: Boolean = false)

    private val trendScanMemory = ConcurrentHashMap<String, Long>()

    // ── 扫描结果落盘缓存 ──
    private fun scanCacheFile() = java.io.File(requireContext().filesDir, "trend_scan_cache.json")
    private suspend fun refreshAmbushTop10(ctx: android.content.Context) {
        ambushTop10Codes = runCatching {
            com.chin.stockanalysis.strategy.trade.AmbushRank.rank(ctx, 10)
                .map { it.code.takeLast(6) }.toSet()
        }.getOrDefault(emptySet())
    }

    /** BB/OBV 拐头状态：+1=波谷拐头向上，-1=波峰拐头向下，0=无拐头 */
    data class TurnInfo(val bbPct: Double?, val obvAbove: Boolean?, val obvUp: Boolean?,
                        val bbTurn: Int, val obvTurn: Int)

    /** 计算 BB(%B 20,2) 与 OBV(相对MA10 + 方向) + 六维拐头判定（2026-11-24） */
    private fun calcBbObv(asc: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>):
        TurnInfo {
        // 2026-11-26 P1修：pctAt(n-3) 需 idx>=19 → n>=22，原来 n=20/21 越界崩溃
        if (asc.size < 22) return TurnInfo(null, null, null, 0, 0)
        // BB %B（近3日序列，用于拐头）
        fun pctAt(idx: Int): Double {
            val w = asc.subList(idx - 19, idx + 1).map { it.close }
            val ma = w.average()
            val sd = Math.sqrt(w.sumOf { (it - ma) * (it - ma) } / w.size)
            val up = ma + 2 * sd; val dn = ma - 2 * sd
            return if (up - dn > 1e-9) (asc[idx].close - dn) / (up - dn) * 100.0 else 50.0
        }
        val n = asc.size
        val bbPct = pctAt(n - 1)
        // 拐头：前2日下降+今日上升=波谷拐头向上；前2日上升+今日下降=波峰拐头向下
        val bbTurn = if (n >= 3) {
            val b0 = pctAt(n - 3); val b1 = pctAt(n - 2); val b2 = pctAt(n - 1)
            when {
                b1 <= b0 && b2 > b1 -> 1
                b1 >= b0 && b2 < b1 -> -1
                else -> 0
            }
        } else 0
        // OBV
        val obv = DoubleArray(n)
        for (k in 1 until n) {
            val v = (asc[k].volume ?: 0).toDouble()
            obv[k] = obv[k - 1] + when {
                asc[k].close > asc[k - 1].close -> v
                asc[k].close < asc[k - 1].close -> -v
                else -> 0.0
            }
        }
        val obvMa10 = obv.takeLast(minOf(10, n)).average()
        val obvAbove = obv[n - 1] > obvMa10
        val obvUp = if (n >= 3) obv[n - 1] > obv[n - 2] && obv[n - 2] > obv[n - 3] else null
        val obvTurn = if (n >= 3) {
            when {
                obv[n-2] <= obv[n-3] && obv[n-1] > obv[n-2] -> 1
                obv[n-2] >= obv[n-3] && obv[n-1] < obv[n-2] -> -1
                else -> 0
            }
        } else 0
        return TurnInfo(bbPct, obvAbove, obvUp, bbTurn, obvTurn)
    }
    /** 本轮扫描命中（供保存缓存 / 排序），仅在内存里用。 */
    private var lastScanHits: List<ScanHit> = emptyList()

    /** 大盘4指数叠加折叠卡（子页1“趋势图”顶部），2026-09-06 */
    private var indexCardHeader: TextView? = null
    private var indexCardBody: LinearLayout? = null
    private var indexChartArea: LinearLayout? = null
    private var indexCardLoaded = false

    /** 截图 OCR 选择器 */
    private val ocrPicker = registerForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        uri?.let { processTrendOcr(it) }
    }

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View {
        // 2026-11-23 用户需求：back 键在趋势图页(pager第1页)→返回扫描结果页(第0页)，不直接退出App
        requireActivity().onBackPressedDispatcher.addCallback(viewLifecycleOwner,
            object : androidx.activity.OnBackPressedCallback(true) {
                override fun handleOnBackPressed() {
                    if (pager.currentItem != 0) {
                        pager.setCurrentItem(0, true)
                    } else {
                        isEnabled = false
                        requireActivity().onBackPressedDispatcher.onBackPressed()
                    }
                }
            })

        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.WHITE)
        }

        // ── 工具行：扫描 | 拍照 | 搜索（带文字的小胶囊，尺寸只包文字）──
        val toolRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(10), dp(3), dp(10), dp(3))
            setBackgroundColor(Color.WHITE)
        }
        fun toolBtn(label: String, color: String, onClick: () -> Unit): View = TextView(ctx).apply {
            text = label
            textSize = 12f
            setTextColor(Color.parseColor(color))
            setPadding(dp(12), dp(4), dp(12), dp(4))
            isClickable = true
            background = GradientDrawable().apply {
                cornerRadius = dp(14).toFloat()
                setColor(Color.parseColor("#F5F5F5"))
            }
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { marginEnd = dp(6) }
            setOnClickListener { onClick() }
        }
        toolRow.addView(toolBtn("扫描", "#E65100") { scanPoolsAndUpdateTrends() })
        toolRow.addView(toolBtn("拍照", "#6200EA") { ocrPicker.launch("image/*") })
        toolRow.addView(toolBtn("搜索", "#1976D2") { openSearchDialog() })
        scanToolRow = toolRow
        // index=0 → 插在整页最上方，位于「扫描股票池」等子页控件之上
        root.addView(toolRow, 0)

        // ── 2026-11-23 用户要求：指标列开关行（BB / OBV / 组合）──


        // ── 子页切换：扫描股票池 | 趋势图 | 指标 ──
        val toggleRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER
            setPadding(8, 4, 8, 4)
            setBackgroundColor(Color.WHITE)
        }
        scanToggle = createToggle("扫描股票池", selected = true) { showPage(0) }
        trendToggle = createToggle("趋势图", selected = false) { showPage(1) }
        // 2026-11-08 用户口径：「指标」由雷达迁入技术扫描，作为第三个子页。
        indicatorToggle = createToggle("指标", selected = false) {
            showFeature("indicator") { TechIndicatorQuantFragment() }
        }
        rotationToggle = createToggle("轮动", selected = false) { showFeature("rotation") { SectorRotationChartFragment() } }
        heatmapToggle = createToggle("热力图", selected = false) { showFeature("heatmap") { SectorFlowHeatmapFragment() } }
        toggleRow.addView(scanToggle)
        toggleRow.addView(trendToggle)
        toggleRow.addView(indicatorToggle)
        root.addView(toggleRow)

        // ── 状态栏（单行小字，过长省略） ──
        statusTv = TextView(ctx).apply {
            textSize = 11f
            setTextColor(Color.parseColor("#888888"))
            setPadding(dp(12), dp(2), dp(12), dp(3))
            maxLines = 1
            ellipsize = android.text.TextUtils.TruncateAt.END
            text = "点股票名看详情 · 波段低吸/高抛开关筛选 · 点「扫描」重算"
        }
        root.addView(statusTv)

        // ── 内容区：ViewPager2（扫描股票池 / 趋势图），支持左右滑动 ──
        val scanPage = buildScanPage()
        val trendPage = buildTrendPage()
        pager = ViewPager2(ctx).apply {
            adapter = ViewPageAdapter(scanPage, trendPage)
            offscreenPageLimit = 1
            registerOnPageChangeCallback(object : ViewPager2.OnPageChangeCallback() {
                override fun onPageSelected(position: Int) {
                    syncToggle(position == 0, position == 1)
                }
            })
        }
        root.addView(pager, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))

        // 功能页容器（指标 / 轮动 / 热力图）：与 pager 同占内容区，互斥显隐
        featureHost = FrameLayout(ctx).apply {
            id = View.generateViewId()
            visibility = View.GONE
        }
        root.addView(featureHost, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))

        // 2026-11-08：切进页面默认显示上一次的缓存，不自动重扫（用户口径）
        restoreScanCache()
        return root
    }

    /** 切到 ViewPager2 的某个子页（并隐藏功能页容器）。 */
    private fun showPage(pos: Int) {
        featureHost?.visibility = View.GONE
        pager.visibility = View.VISIBLE
        pager.setCurrentItem(pos, true)
        syncToggle(pos == 0, pos == 1)
        // 切回扫描页：若结果区是空的（页面重建过），直接铺上次缓存，不自动重扫
        if (pos == 0 && (scanListBox?.childCount ?: 0) == 0) restoreScanCache()
    }

    /**
     * 切到某个功能页（`rotation` 轮动 / `heatmap` 热力图）。
     *
     * 只在目标变化时才 replace —— 两个页面都含 WebView，重建代价高，
     * 来回点击时保持已挂载的实例。
     */
    private fun showFeature(which: String, factory: () -> Fragment) {
        pager.visibility = View.GONE
        val host = featureHost ?: return
        host.visibility = View.VISIBLE
        if (featureShown != which) {
            featureShown = which
            childFragmentManager.beginTransaction()
                .replace(host.id, factory())
                .commitAllowingStateLoss()
        }
        syncToggle(false, false, which)
    }

    // ═══════════════════════════ 子页构建 ═══════════════════════════

    /** 子页 0：扫描股票池（2026-11-08 用户口径：左右 + 上下都能滚） */
    private fun buildScanPage(): View {
        val ctx = requireContext()
        // 外层横滚套内层竖滚：内容盒最小宽 = 屏宽 - padding，默认正好贴满整屏，
        // 只有结果行内容超宽才横向溢出（apk-ui-style §3 例外写法）。
        val outerRoot = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        val hsv = HorizontalScrollView(ctx).apply {
            isHorizontalScrollBarEnabled = true
            isScrollbarFadingEnabled = false
        }
        val scroll = ScrollView(ctx).apply { isFillViewport = true }
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(8, 2, 8, 12)
            minimumWidth = resources.displayMetrics.widthPixels - dp(16)
        }
        scroll.addView(box)

        // 趋势排序栏：组合分 / 上升优先 / 下降优先（只重排当前结果，不重扫）
        val sortRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(2), dp(2), dp(2), dp(4))
        }
        // 2026-12-19 用户要求：去掉「排序」二字，改为 wave谷双拐 优先 toggle。
        // 2026-11-24 用户要求：两个独立 toggle（波段低吸/波段高抛），带 enable/disable 视觉效果
        fun toggleBtn(label: String, isOn: () -> Boolean, setOn: (Boolean) -> Unit): TextView =
            TextView(ctx).apply {
                text = "☐ $label"; textSize = 11f
                setPadding(dp(10), dp(4), dp(10), dp(4))
                isClickable = true
                background = GradientDrawable().apply { cornerRadius = dp(12).toFloat() }
                setOnClickListener { v ->
                    val now = !isOn()
                    setOn(now)
                    updateSortBtnStyle()
                    applyScanSort()
                }
            }
        val lowBtn = toggleBtn("波段低吸", { buyModeOn }, { buyModeOn = it })
        val highBtn = toggleBtn("波段高抛", { sellModeOn }, { sellModeOn = it })
        sortBtns[0] = lowBtn
        sortBtns[1] = highBtn
        sortRow.addView(lowBtn, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { marginEnd = dp(5) })
        sortRow.addView(highBtn, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { marginEnd = dp(5) })
        // 上升优先/下降优先也做成同款 toggle（用户要求4个控件样式一致）
        val upBtn = toggleBtn("上升优先", { upModeOn }, { upModeOn = it; if (it) downModeOn = false })
        val downBtn = toggleBtn("下降优先", { downModeOn }, { downModeOn = it; if (it) upModeOn = false })
        sortBtns[2] = upBtn; sortBtns[3] = downBtn
        sortRow.addView(upBtn, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { marginEnd = dp(5) })
        sortRow.addView(downBtn, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { marginEnd = dp(5) })
        // 2026-12-19：wave谷双拐 优先 toggle —— 选中后把「BB谷拐↑+OBV谷拐↑+买点≥3」的票排最前。
        val waveBtn = toggleBtn("wave谷双拐", { waveModeOn }, { waveModeOn = it })
        sortBtns[4] = waveBtn
        sortRow.addView(waveBtn, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { marginEnd = dp(5) })
        box.addView(sortRow)
        updateSortBtnStyle()

        // 2026-11-24 用户要求：扫描股票池加表头（股票名称/BB/OBV/趋势）
        val headRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(dp(8), dp(3), dp(8), dp(3))
            setBackgroundColor(Color.parseColor("#ECEFF1"))
        }
        fun th(txt: String, w: Int) {
            headRow.addView(TextView(ctx).apply {
                text = txt; textSize = 9.5f
                setTextColor(Color.parseColor("#546E7A"))
                gravity = Gravity.CENTER
                layoutParams = LinearLayout.LayoutParams(dp(w), ViewGroup.LayoutParams.WRAP_CONTENT)
            })
        }
        th("股票名称", 84); th("BB", 66); th("OBV", 72); th("趋势", 140)
        fixedHeadRow = headRow
        outerRoot.addView(headRow)

        val listBox = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, 2, 0, 0)
        }
        box.addView(listBox)
        scanListBox = listBox
        scanScroll = scroll
        hsv.addView(scroll, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT
        ))
        // 2026-12-13 用户口径：不要提示「下拉已停用」。下拉=重新扫描（与上方按钮等价），
        // 页面先显示上次扫描结果，用户主动下拉才重跑。统一走公共 attachLazyRefresh。
        val swipe = QuantUiKit.attachLazyRefresh(requireContext(), hsv, onRefresh = {
            scanPoolsAndUpdateTrends()
        })
        // 2026-11-25：表头固定在 swipe 上方，永远可见（用户不用下拉找标题）
        outerRoot.addView(swipe, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        return outerRoot
    }

    /** 子页 1：大盘4指数叠加折叠卡 + 趋势图谱 WebView（2026-09-06） */
    private fun buildTrendPage(): View {
        val ctx = requireContext()
        val page = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.WHITE)
        }
        // ── 大盘强弱折叠卡（上证/深证/科创/创业板 归一化K线叠加 + 历史经验分析） ──
        indexCardHeader = TextView(ctx).apply {
            text = "📊 大盘K线：上证/深证/科创/创业板 叠加 ▾"
            textSize = 12f
            setTextColor(Color.parseColor("#E65100"))
            setTypeface(null, android.graphics.Typeface.BOLD)
            setBackgroundColor(Color.parseColor("#FFF8E1"))
            setPadding(dp(10), dp(8), dp(10), dp(8))
            setOnClickListener {
                val body = indexCardBody ?: return@setOnClickListener
                if (body.visibility == View.VISIBLE) {
                    body.visibility = View.GONE
                    indexCardHeader?.text = "📊 大盘K线：上证/深证/科创/创业板 叠加 ▸"
                } else {
                    body.visibility = View.VISIBLE
                    indexCardHeader?.text = "📊 大盘K线：上证/深证/科创/创业板 叠加 ▾"
                    if (!indexCardLoaded) {
                        indexCardLoaded = true
                        loadIndexOverview()
                    }
                }
            }
        }
        page.addView(indexCardHeader)
        indexCardBody = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
            setPadding(dp(6), dp(2), dp(6), dp(2))
            setBackgroundColor(Color.WHITE)
        }
        indexChartArea = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        indexCardBody?.addView(indexChartArea)
        page.addView(indexCardBody)

        val wv = WebView(ctx).apply {
            settings.javaScriptEnabled = true
            settings.loadWithOverviewMode = true
            settings.useWideViewPort = true
            webViewClient = object : WebViewClient() {
                override fun onPageFinished(view: WebView?, url: String?) {
                    webReady = true
                    lastFocusEn?.let { focusPattern(it) }
                }
            }
        }
        try {
            val html = ctx.assets.open("trend_charts/index.html")
                .bufferedReader().use { it.readText() }
            wv.loadDataWithBaseURL(
                "file:///android_asset/trend_charts/", html, "text/html", "UTF-8", null
            )
        } catch (e: Exception) {
            status("⚠️ 趋势图谱加载失败: ${e.message}")
        }
        webView = wv
        // 2026-11-08 用户口径：趋势图也要左右 + 上下滚动。
        // 横向 = 外层 HorizontalScrollView（图谱画布给 1.6 倍屏宽），纵向 = WebView 自身滚动。
        val wvHost = HorizontalScrollView(ctx).apply {
            isHorizontalScrollBarEnabled = true
            isScrollbarFadingEnabled = false
            isFillViewport = true
        }
        wv.minimumWidth = (resources.displayMetrics.widthPixels * 1.6f).toInt()
        wvHost.addView(wv, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT
        ))
        page.addView(wvHost, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        return QuantUiKit.swipeWrap(requireContext(), page, onRefresh = { webView?.reload() })
    }

    /** 极简 ViewPager2 适配器（两个预构建 View 页面） */
    private class ViewPageAdapter(
        private val scanPage: View,
        private val trendPage: View
    ) : RecyclerView.Adapter<ViewPageAdapter.PageHolder>() {

        class PageHolder(view: View) : RecyclerView.ViewHolder(view)

        override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): PageHolder {
            val page = if (viewType == 0) scanPage else trendPage
            if (page.layoutParams == null) {
                page.layoutParams = ViewGroup.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.MATCH_PARENT
                )
            }
            return PageHolder(page)
        }

        override fun onBindViewHolder(holder: PageHolder, position: Int) {}

        override fun getItemCount() = 2

        override fun getItemViewType(position: Int) = position
    }

    // ═══════════════════════════ UI 工具 ═══════════════════════════

    private fun createToggle(text: String, selected: Boolean, onClick: () -> Unit): TextView {
        val ctx = requireContext()
        return TextView(ctx).apply {
            this.text = text
            textSize = 13f
            gravity = Gravity.CENTER
            setPadding(0, dp(4), 0, dp(4))
            isClickable = true
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            setOnClickListener { onClick() }
            val bg = GradientDrawable().apply {
                cornerRadius = dp(18).toFloat()
            }
            background = bg
            setTypeface(typeface, android.graphics.Typeface.BOLD)
            val sel = selected
            updateToggleStyle(this, bg, sel)
        }
    }

    private fun updateToggleStyle(tv: TextView, bg: GradientDrawable, selected: Boolean) {
        if (selected) {
            tv.setTextColor(Color.parseColor("#E65100"))
            bg.setColor(Color.parseColor("#FFF3E0"))
            tv.setTypeface(null, android.graphics.Typeface.BOLD)
        } else {
            tv.setTextColor(Color.parseColor("#666666"))
            bg.setColor(Color.parseColor("#F5F5F5"))
            tv.setTypeface(null, android.graphics.Typeface.NORMAL)
        }
    }

    /**
     * 同步 4 个切换按钮的选中态。
     *
     * @param feature 当前展示的功能页：null / "rotation" / "heatmap"。
     *   功能页不是 ViewPager2 的页，故单独按 key 高亮（不再靠"两个 pager 都没选中"推断，
     *   否则加了第二个功能页后会同时点亮两个）。
     */
    private fun syncToggle(scanSel: Boolean, trendSel: Boolean, feature: String? = null) {
        val scanBg = scanToggle.background as GradientDrawable
        val trendBg = trendToggle.background as GradientDrawable
        updateToggleStyle(scanToggle, scanBg, scanSel)
        updateToggleStyle(trendToggle, trendBg, trendSel)
        indicatorToggle?.let {
            updateToggleStyle(it, it.background as GradientDrawable, feature == "indicator")
        }
        rotationToggle?.let {
            updateToggleStyle(it, it.background as GradientDrawable, feature == "rotation")
        }
        heatmapToggle?.let {
            updateToggleStyle(it, it.background as GradientDrawable, feature == "heatmap")
        }
        // 工具行只属于「扫描股票池」子页
        scanToolRow?.visibility = if (scanSel) View.VISIBLE else View.GONE
    }

    private fun status(s: String) {
        val a = activity ?: return
        a.runOnUiThread {
            if (!isAdded || view == null) return@runOnUiThread
            statusTv.apply {
                // 单行显示：过长省略，禁止堆成一坨
                text = s
                maxLines = 1
                ellipsize = android.text.TextUtils.TruncateAt.END
                visibility = View.VISIBLE
            }
        }
    }

    private fun toast(s: String) {
        val a = activity ?: return
        a.runOnUiThread {
            if (!isAdded) return@runOnUiThread
            Toast.makeText(a, s, Toast.LENGTH_SHORT).show()
        }
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    /** 在扫描结果列表中加入一行；左侧点击 → 行内展开K线+匹配图谱。
     *  @param jumpable 该行的图谱是否已注入 WebView 趋势图库（手动搜索/截图注入为 true，
     *                  扫描自动命中为 false —— 扫描结果不再写入趋势图库）。 */
    private fun addScanRow(
        code: String,
        name: String,
        en: String,
        tag: String,
        stateLabel: String? = null,
        stateBull: Boolean = false,
        jumpable: Boolean = true,
        score: Int = 0,
        extra: String = "",
        // 2026-11-23 用户要求：三列显示 名称 | BB | OBV
        bbPct: Double? = null,
        obvAbove: Boolean? = null,
        obvUp: Boolean? = null,
        bbTurn: Int = 0,
        obvTurn: Int = 0
    ) {
        val ctx = requireContext()
        requireActivity().runOnUiThread {
            if (!isAdded) return@runOnUiThread
            val listBox = scanListBox ?: return@runOnUiThread
            scanSerial++
            // 2026-12-25 用户口径：只显示两类结果（其余不铺行）：
            //   ① 股池→埋伏精选 TOP10（超过10只取评分最高前10）；
            //   ② 同时满足「波段低吸」+「wave谷·双拐买」。
            val buyScoreNow = (if (obvTurn == 1) 2 else 0) + (if (bbTurn == 1) 1 else 0) +
                              (if (obvAbove == true) 1 else 0)
            val waveValleyNow = bbTurn == 1 && obvTurn == 1 && buyScoreNow >= 3
            val lowBuyNow = buyScoreNow >= 2
            val keep = code.takeLast(6) in ambushTop10Codes || (lowBuyNow && waveValleyNow)
            if (!keep) return@runOnUiThread
            // 2026-11-08 用户反馈「结果只有代码、没有股票名称」：
            // 名称为空时明确写「名称待补」，不再把代码塞进名称列造成「两列都是代码」的错觉。
            val displayName = name.ifBlank { "名称待补" }

            // cell = 卡片行 + 行内展开区（默认隐藏）
            val cell = LinearLayout(ctx).apply {
                orientation = LinearLayout.VERTICAL
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT
                ).apply { bottomMargin = dp(5) }
            }

            val row = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(dp(8), dp(6), dp(8), dp(6))
                layoutParams = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT,
                    LinearLayout.LayoutParams.WRAP_CONTENT
                )
                val bg = GradientDrawable().apply { cornerRadius = dp(10).toFloat() }
                bg.setColor(Color.parseColor("#FAFAFA"))
                bg.setStroke(dp(1), Color.parseColor("#EEEEEE"))
                background = bg
            }

            // ── 左侧可点击区：方向曲线 + 名称/代码（上下两行）+ 展开箭头 ──
            val left = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                isClickable = true
                isFocusable = true
                layoutParams = LinearLayout.LayoutParams(dp(84), ViewGroup.LayoutParams.WRAP_CONTENT)
            }
            // 2026-11-20 用户口径：去掉左侧小曲线图标（太难看），趋势改为独立一行展示
            // 名称与代码上下两行：窄屏也能同时看见，不会被右侧标签挤没。
            val nameCol = LinearLayout(ctx).apply {
                orientation = LinearLayout.VERTICAL
                layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
            }
            nameCol.addView(TextView(ctx).apply {
                text = displayName
                textSize = 13f
                setTextColor(Color.parseColor("#333333"))
                setTypeface(typeface, android.graphics.Typeface.BOLD)
                maxLines = 1
                ellipsize = android.text.TextUtils.TruncateAt.END
            })
            nameCol.addView(TextView(ctx).apply {
                text = code
                textSize = 10f
                setTextColor(Color.parseColor("#888888"))
                maxLines = 1
            })
            // 2026-11-26 用户要求：周期性 wave 票 + 买入信号 → 突出标记。
            // BB/OBV 双谷拐上 = 波谷确认；叠加下方 toggle 的 buyPoint 视为有效买点。
            val _buyScoreNow = (if (obvTurn == 1) 2 else 0) + (if (bbTurn == 1) 1 else 0) +
                               (if (obvAbove == true) 1 else 0)
            // 2026-12-19：wave谷双拐命中 = BB谷拐↑ + OBV谷拐↑ + 买点≥3（与下方标记同口径）。
            val waveValleyHit = bbTurn == 1 && obvTurn == 1 && _buyScoreNow >= 3
            if (waveValleyHit) {
                nameCol.addView(TextView(ctx).apply {
                    text = "🌊 wave谷·双拐买"
                    textSize = 9f
                    setTextColor(Color.parseColor("#FF1744"))
                    setTypeface(null, android.graphics.Typeface.BOLD)
                    setBackgroundColor(Color.parseColor("#3A0008"))
                    setPadding(dp(3), dp(1), dp(3), dp(1))
                })
            }
            left.addView(nameCol)
            val chev = TextView(ctx).apply {
                text = "▾"
                textSize = 12f
                setTextColor(Color.parseColor("#AAAAAA"))
                setPadding(dp(2), 0, dp(4), 0)
            }
            left.addView(chev)
            val info = ExpandInfo(code, displayName, en, tag, stateLabel, stateBull, jumpable)
            // 2026-11-11 用户需求：扫描池点股票 → 直接打开股票详情页（不再行内展开K线/趋势）
            left.setOnClickListener {
                openStockDetail(info.code, info.name)
            }
            row.addView(left)

            // 2026-11-22 用户口径：两列 = 名称(左) | 详情(右，趋势/形态/依据如实并列，用户自行排除矛盾)
            val bull = when (stateLabel) {
                "绿翻红", "多头" -> true
                "红翻绿", "空头" -> false
                else -> stateBull
            }
            // Wave近似：下降趋势 + 看涨形态（下跌中的买点）
            val waveLike = !bull && tag in setOf("看涨吞没", "锤子线", "早晨之星", "红三兵", "穿刺线", "阳包阴")
            cell.tag = RowMeta(bull = bull, score = score, wave = waveLike, waveValley = waveValleyHit)


            // 第二列(右)：趋势 + 形态 + 依据如实显示
            val prob = com.chin.stockanalysis.strategy.analysis.PatternProbability.of(tag, stateLabel)
            val rightCol = LinearLayout(ctx).apply {
                orientation = LinearLayout.VERTICAL
                gravity = Gravity.END
                layoutParams = LinearLayout.LayoutParams(dp(150), ViewGroup.LayoutParams.WRAP_CONTENT)
            }
            // 2026-11-23 用户要求：原「形态标签」并入第三列，改成 BB 列 + OBV 列
            // 第一列(名称/代码) 已有；这里放 BB 与 OBV 两列
            val tagView = TextView(ctx).apply {
                text = tag + (if (score != 0) " · 分$score" else "")
                textSize = 10.5f
                setTextColor(Color.parseColor("#E65100"))
                gravity = Gravity.END
                setPadding(dp(4), dp(2), dp(4), dp(2))
                setOnClickListener { openStockDetail(code, displayName) }
            }
            // 2026-11-24：买卖点评分写入 RowMeta（不再单独占一列）
            val buyScore = (if (obvTurn == 1) 2 else 0) + (if (bbTurn == 1) 1 else 0) +
                           (if (obvAbove == true) 1 else 0)
            val sellScore = (if (obvTurn == -1) 2 else 0) + (if (bbTurn == -1) 1 else 0) +
                            (if (obvAbove == false) 1 else 0)
            cell.tag = RowMeta(bull = bull, score = score, wave = waveLike,
                               buyPoint = buyScore, sellPoint = sellScore, waveValley = waveValleyHit)

            // ── BB 列（%B + 六维拐头）──
            if (bbPct != null) {
                val (bbTxt, bbColor) = when {
                    bbPct >= 90 -> "BB:%.0f 上轨".format(bbPct) to "#D32F2F"
                    bbPct >= 70 -> "BB:%.0f 偏上".format(bbPct) to "#F57C00"
                    bbPct >= 30 -> "BB:%.0f 中轨".format(bbPct) to "#616161"
                    bbPct >= 10 -> "BB:%.0f 偏下".format(bbPct) to "#1976D2"
                    else -> "BB:%.0f 下轨".format(bbPct) to "#2E7D32"
                }
                val bbTurnTxt = when (bbTurn) {
                    1 -> "\n谷↑拐头"
                    -1 -> "\n峰↓拐头"
                    else -> ""
                }
                row.addView(TextView(ctx).apply {
                    text = bbTxt + bbTurnTxt
                    textSize = 9f
                    setTextColor(Color.parseColor(bbColor))
                    gravity = Gravity.CENTER
                    maxLines = 2
                    layoutParams = LinearLayout.LayoutParams(dp(66),
                        ViewGroup.LayoutParams.WRAP_CONTENT)
                })
            }

            // ── OBV 列（方向 + 均线位置）──
            if (obvAbove != null) {
                val arrow = when {
                    obvUp == true -> "↑"
                    obvUp == false -> "↓"
                    else -> "→"
                }
                val pos = if (obvAbove) "线上" else "线下"
                val color = if (obvAbove && obvUp == true) "#2E7D32"
                            else if (obvAbove) "#558B2F"
                            else if (obvUp == true) "#F57C00" else "#C62828"
                val obvTurnTxt = when (obvTurn) {
                    1 -> "\n谷↑拐头"
                    -1 -> "\n峰↓拐头"
                    else -> ""
                }
                row.addView(TextView(ctx).apply {
                    text = "OBV$arrow$pos" + obvTurnTxt
                    textSize = 9f
                    setTextColor(Color.parseColor(color))
                    gravity = Gravity.CENTER
                    maxLines = 2
                    layoutParams = LinearLayout.LayoutParams(dp(72), ViewGroup.LayoutParams.WRAP_CONTENT)
                })
            }
            rightCol.addView(TextView(ctx).apply {
                val dirTxt = if (stateLabel.isNullOrBlank()) "" else "${if (bull) "上升" else "下降"}·BB${if (bull) "上" else "下"}方 "
                val basis = if (stateLabel.isNullOrBlank()) patternTip(tag)
                    else dirTxt + stateLabel
                text = basis + (prob?.let { " · " + com.chin.stockanalysis.strategy.analysis.PatternProbability.format(it) } ?: "")
                textSize = 9f
                setTextColor(Color.parseColor("#78909C"))
                gravity = Gravity.END
                maxLines = 2
                ellipsize = android.text.TextUtils.TruncateAt.END
                setPadding(dp(4), 0, dp(4), dp(2))
            })
            row.addView(rightCol)
            cell.addView(row)

            // 2026-11-12：结果行补关键信息，不必点进详情页才知道数据是否新鲜/是否真在涨
            // （旧行只有 SAR 标签 + 形态名，保利发展「绿翻红」误导就是这样被放大的）
            if (extra.isNotBlank()) {
                cell.addView(TextView(ctx).apply {
                    text = extra
                    textSize = 9.5f
                    setTextColor(Color.parseColor("#546E7A"))
                    setPadding(dp(10), dp(1), dp(8), dp(3))
                })
            }

            // 行内展开区：该股K线图 + 匹配的图谱（懒加载）
            val expand = LinearLayout(ctx).apply {
                orientation = LinearLayout.VERTICAL
                visibility = View.GONE
                setPadding(dp(8), dp(6), dp(8), dp(6))
                val bg = GradientDrawable().apply { cornerRadius = dp(8).toFloat() }
                bg.setColor(Color.parseColor("#FFFDF7"))
                bg.setStroke(dp(1), Color.parseColor("#FFE0B2"))
                background = bg
            }
            cell.addView(expand)
            listBox.addView(cell)
        }
    }

    private class ExpandInfo(
        val code: String,
        val name: String,
        val en: String,
        val tag: String,
        val stateLabel: String?,
        val stateBull: Boolean,
        val jumpable: Boolean
    )

    /** 扫描命中记录（用于组合打分排序 + 落盘缓存） */
    private data class ScanHit(
        val code: String,
        val name: String,
        val candles: List<DailySnapshotEntity>,
        val weight: Int,
        val bull: Boolean,
        val tag: String = "",
        val stateLabel: String? = null
    ) {
        /**
         * 2026-11-08 用户口径的组合分（分数越高越靠前）：
         *   SAR 绿翻红(100) > SAR 多头(60) > 上升趋势(30) > 其它形态权重；
         *   空头/红翻绿为负分，「SAR 空头 + 非上升趋势」再扣 30 → 全池最低。
         * 方向完全由 SAR 实际状态决定，形态名只作次级权重（三白兵在空头下照样排后面）。
         */
        fun score(): Int {
            var s = when (stateLabel) {
                "绿翻红" -> 100
                "多头" -> 60
                "红翻绿" -> -60
                "空头" -> -40
                else -> if (bull) 20 else -20
            }
            s += when (tag) {
                "上升趋势" -> 30
                "三白兵" -> 12
                "看涨吞没" -> 8
                "锤子线(反转)" -> 4
                else -> 0
            }
            s += weight
            if ((stateLabel == "空头" || stateLabel == "红翻绿") && tag != "上升趋势") s -= 30

            // 2026-11-12：不能让「旧数据 + 误标绿翻红 + 最新一根下跌」顶到第一名。
            // 旧 score() 完全不读 candles，只看状态标签；本次补两道硬约束：
            // ① 单票日线未到最近交易日 → 直接压到最后（不再参与置顶）
            // ② 最新一根相对前一根下跌 → 按跌幅扣分
            val asc = candles.sortedBy { it.date }
            val lastBar = asc.lastOrNull() ?: return s - 150
            val prevBar = asc.getOrNull(asc.size - 2)
            val expected = runCatching {
                com.chin.stockanalysis.ui.TradingDayPickerView.recentTradingDay()
                    .format(java.time.format.DateTimeFormatter.ISO_LOCAL_DATE)
            }.getOrDefault("")
            if (expected.isNotBlank() && lastBar.date < expected) return s - 150
            if (prevBar != null && prevBar.close > 0) {
                val chg = (lastBar.close / prevBar.close - 1.0) * 100
                if (chg <= -1.0) s -= 60 else if (chg < 0) s -= 25
            }
            return s
        }
    }

    /** 一句话形态口径（用户问「锤子线(反转)是什么意思」→ 直接写在结果行里）。 */
    private fun patternTip(tag: String): String = when (tag) {
        "锤子线(反转)" -> "下影线≥2倍实体、收盘偏强，低位可能止跌；空头趋势下不采信"
        "三白兵" -> "连续3根阳线且收盘依次抬高，多头推进（方向仍以 SAR 为准）"
        "看涨吞没" -> "阳线实体包住前一根阴线实体，短线转强"
        "上升趋势" -> "MA5>MA20 且收盘站上 MA5"
        else -> "形态识别结果，方向以 SAR 实际状态为准"
    }

    /** 扫描结束后按组合分重排结果行（若某行正展开则不打扰，直接跳过重排） */
    /** 按当前排序模式重排结果行（依据 cell.tag 的 RowMeta，不依赖 hits 列表）。 */
    private fun resortScanRows(@Suppress("UNUSED_PARAMETER") hits: List<ScanHit>) {
        applyScanSort()
    }

    /** 设置排序模式并立即重排当前结果（不重新扫描）。 */
    private fun setScanSortMode(mode: Int) {
        scanSortMode = mode.coerceIn(0, 3)
        updateSortBtnStyle()
        applyScanSort()
    }

    private fun updateSortBtnStyle() {
        // 4 个控件统一 toggle 样式（用户要求一致）
        updateToggleStyle(sortBtns[0], buyModeOn, "波段低吸")
        updateToggleStyle(sortBtns[1], sellModeOn, "波段高抛")
        updateToggleStyle(sortBtns[2], upModeOn, "上升优先")
        updateToggleStyle(sortBtns[3], downModeOn, "下降优先")
        updateToggleStyle(sortBtns[4], waveModeOn, "wave谷双拐")
    }

    /** 按 scanSortMode 重排 scanListBox 现有行；0=组合分 1=上升优先 2=下降优先。 */
    private fun applyScanSort() {
        val box = scanListBox ?: return
        val cells = (0 until box.childCount).map { box.getChildAt(it) }
        if (cells.size < 2) return
        requireActivity().runOnUiThread {
            if (!isAdded) return@runOnUiThread
            val key: (View) -> Int = { v ->
                val meta = v.tag as? RowMeta
                // 2026-11-24：4个 toggle 决定排序权重（低吸=买点票优先，高抛=卖点票优先）
                var k = meta?.score ?: 0
                // 2026-12-19：wave谷双拐优先——权重最高，命中票直接压到最前。
                if (waveModeOn && meta?.waveValley == true) k += 2000
                if (buyModeOn && (meta?.buyPoint ?: 0) >= 2) k += 1000
                if (sellModeOn && (meta?.sellPoint ?: 0) >= 2) k += 1000
                if (upModeOn && meta?.bull == true) k += 500
                if (downModeOn && meta?.bull == false) k += 500
                k
            }
            val sorted = cells.sortedWith(
                compareByDescending<View> { key(it) }
                    .thenByDescending { (it.tag as? RowMeta)?.score ?: 0 }
            )
            box.removeAllViews()
            for (c in sorted) box.addView(c)
        }
    }

    private fun toggleRowExpand(cell: LinearLayout, chev: TextView, info: ExpandInfo) {
        val expand = cell.getChildAt(1) as? LinearLayout ?: return
        if (expand.visibility == View.VISIBLE) {
            expand.visibility = View.GONE
            chev.rotation = 0f
            return
        }
        // 收起其它已展开的行，保持同时只展开一个
        scanListBox?.let { box ->
            for (i in 0 until box.childCount) {
                val c = box.getChildAt(i) as? LinearLayout ?: continue
                if (c === cell) continue
                (c.getChildAt(1) as? View)?.visibility = View.GONE
                val r = c.getChildAt(0) as? LinearLayout
                val l = r?.getChildAt(0) as? LinearLayout
                (l?.getChildAt(2) as? TextView)?.rotation = 0f
            }
        }
        if (expand.tag == null) {
            expand.tag = true
            loadExpandContent(expand, info)
        }
        chev.rotation = 180f
        expand.visibility = View.VISIBLE
        // 展开后尽量滚动到该行可见
        scanScroll?.post {
            val loc = IntArray(2)
            cell.getLocationInWindow(loc)
            val sloc = IntArray(2)
            scanScroll?.getLocationInWindow(sloc)
            scanScroll?.smoothScrollBy(0, loc[1] - sloc[1] - dp(20))
        }
    }

    /** 行内展开：显示 标题 → 40日K线(MA5/10/20) → 20日匹配图谱(MA5) → 操作按钮 */
    private fun loadExpandContent(expand: LinearLayout, info: ExpandInfo) {
        val ctx = requireContext()
        expand.removeAllViews()
        expand.addView(TextView(ctx).apply {
            text = "⏳ 加载 ${info.name}(${info.code}) K线…"
            textSize = 11f
            setTextColor(Color.parseColor("#999999"))
            setPadding(0, 0, 0, dp(2))
        })
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            val snaps = try {
                StockDatabase.getInstance(ctx).dailySnapshotDao()
                    .getByCode(info.code, 60).sortedBy { it.date }
            } catch (e: Exception) { emptyList() }
            withContext(Dispatchers.Main) {
                if (!isAdded) return@withContext
                if (expand.visibility != View.VISIBLE) return@withContext
                expand.removeAllViews()
                if (snaps.size < 20) {
                    expand.addView(TextView(ctx).apply {
                        text = "⚠️ ${info.name}(${info.code}) 本地K线不足 20 根，无法展示"
                        textSize = 11f
                        setTextColor(Color.parseColor("#E65100"))
                    })
                    return@withContext
                }
                expand.addView(TextView(ctx).apply {
                    text = "${info.name}(${info.code}) · 识别形态：${info.tag}"
                    textSize = 11f
                    setTextColor(Color.parseColor("#333333"))
                    setTypeface(typeface, android.graphics.Typeface.BOLD)
                    setPadding(0, 0, 0, dp(4))
                })
                // K线图（最近40根）
                expand.addView(TextView(ctx).apply {
                    text = "K线图（最近 ${snaps.takeLast(40).size} 根 · MA5/10/20 · 可拖动/双指缩放）"
                    textSize = 10f
                    setTextColor(Color.parseColor("#666666"))
                    setPadding(0, dp(2), 0, dp(2))
                })
                expand.addView(buildStaticKline(snaps.takeLast(40), 180, listOf(5, 10, 20)))
                // 匹配趋势图：K线 + 未来5日情景预测（2026-09-06 替换原“20根裁剪K线”）
                expand.addView(buildTrendMatchBox(snaps.takeLast(40), info))
                // 操作行
                val act = LinearLayout(ctx).apply {
                    orientation = LinearLayout.HORIZONTAL
                    gravity = Gravity.CENTER_VERTICAL
                    setPadding(0, dp(6), 0, 0)
                }
                act.addView(smallBtn("📄 个股详情") {
                    openStockDetail(info.code, info.name)
                })
                act.addView(smallBtn("🧭 趋势图定位") {
                    jumpToTrendAndFocus(info.name, info.code, info.en, info.tag)
                })
                act.addView(TextView(ctx).apply {
                    text = "再次点名称收起 ▲"
                    textSize = 9f
                    setTextColor(Color.parseColor("#AAAAAA"))
                    gravity = Gravity.END
                    layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
                })
                expand.addView(act)
            }
        }
    }

    private fun smallBtn(text: String, onClick: () -> Unit): TextView {
        val ctx = requireContext()
        return TextView(ctx).apply {
            this.text = text
            textSize = 10f
            setTextColor(Color.WHITE)
            setBackgroundColor(Color.parseColor("#1976D2"))
            setPadding(dp(8), dp(4), dp(8), dp(4))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { marginEnd = dp(6) }
            isClickable = true
            setOnClickListener { onClick() }
        }
    }

    /** 静态迷你K线图（蜡烛 + MA 线），纯展示不缩放 */
    private fun buildStaticKline(
        snaps: List<DailySnapshotEntity>, heightDp: Int, lines: List<Int>
    ): CombinedChart {
        val ctx = requireContext()
        val chart = SafeCombinedChart(ctx)
        chart.layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, dp(heightDp)
        )
        chart.setBackgroundColor(Color.WHITE)
        chart.description.isEnabled = false
        chart.legend.isEnabled = lines.isNotEmpty()
        chart.legend.textSize = 8f
        chart.legend.textColor = Color.parseColor("#999999")
        // 可交互：上下左右拖动 + 双指缩放；手势结束后 Y 轴自动贴合当前可见区间
        chart.setScaleEnabled(true)
        chart.setPinchZoom(true)
        chart.isScaleXEnabled = true
        chart.isScaleYEnabled = true
        chart.setDragEnabled(true)
        chart.setDoubleTapToZoomEnabled(true)
        chart.setHighlightPerTapEnabled(false)
        chart.setHighlightPerDragEnabled(false)
        chart.setVisibleXRangeMaximum((snaps.size + 2).toFloat())
        chart.setVisibleXRangeMinimum((snaps.size / 6).coerceAtLeast(6).toFloat())
        chart.moveViewToX(0f)
        chart.drawOrder = arrayOf(CombinedChart.DrawOrder.CANDLE, CombinedChart.DrawOrder.LINE)

        val entries = ArrayList<com.github.mikephil.charting.data.CandleEntry>(snaps.size)
        for (i in snaps.indices) {
            val s = snaps[i]
            entries.add(
                com.github.mikephil.charting.data.CandleEntry(
                    i.toFloat(), s.high.toFloat(), s.low.toFloat(), s.open.toFloat(), s.close.toFloat()
                )
            )
        }
        val cds = CandleDataSet(entries, "").apply {
            color = Color.parseColor("#333333")
            shadowColor = Color.parseColor("#999999")
            shadowWidth = 1f
            increasingPaintStyle = android.graphics.Paint.Style.FILL
            decreasingPaintStyle = android.graphics.Paint.Style.FILL
            increasingColor = Color.parseColor("#E53935")
            decreasingColor = Color.parseColor("#43A047")
            isHighlightEnabled = false
            setDrawValues(false)
        }
        val closes = snaps.map { it.close }
        val lineData = LineData()
        val lineColors = mapOf(
            5 to Color.parseColor("#FF9800"),
            10 to Color.parseColor("#2196F3"),
            20 to Color.parseColor("#9C27B0")
        )
        for (p in lines) {
            val en = maEntries(closes, p)
            if (en.isEmpty()) continue
            lineData.addDataSet(LineDataSet(en, "MA$p").apply {
                color = lineColors[p] ?: Color.parseColor("#FF9800")
                lineWidth = 1f
                setDrawCircles(false)
                setDrawValues(false)
                isHighlightEnabled = false
            })
        }
        val combined = CombinedData()
        combined.setData(CandleData(cds))
        combined.setData(lineData)
        chart.data = combined
        chart.xAxis.apply {
            position = com.github.mikephil.charting.components.XAxis.XAxisPosition.BOTTOM
            granularity = (snaps.size / 4).coerceAtLeast(1).toFloat()
            textSize = 8f
            textColor = Color.parseColor("#999999")
            labelCount = 4
            setDrawGridLines(false)
            setAvoidFirstLastClipping(true)
            valueFormatter = object : com.github.mikephil.charting.formatter.ValueFormatter() {
                override fun getFormattedValue(value: Float): String {
                    val ix = value.toInt()
                    return if (ix in snaps.indices) snaps[ix].date.takeLast(5) else ""
                }
            }
        }
        chart.axisLeft.apply {
            textSize = 8f
            textColor = Color.parseColor("#999999")
            setDrawGridLines(true)
            gridColor = Color.parseColor("#EEEEEE")
            valueFormatter = object : com.github.mikephil.charting.formatter.ValueFormatter() {
                override fun getFormattedValue(value: Float): String = "%.2f".format(value)
            }
        }
        chart.axisRight.isEnabled = false
        // 手势结束 → Y 轴贴合当前可见区间（放大横向看区间，纵向涨跌始终清晰可辨）
        val fitY = Runnable { fitVisibleY(chart, snaps) }
        chart.setOnChartGestureListener(object : OnChartGestureListener {
            override fun onChartGestureStart(
                e: android.view.MotionEvent?,
                lastPerformedGesture: com.github.mikephil.charting.listener.ChartTouchListener.ChartGesture?
            ) {}
            override fun onChartGestureEnd(
                e: android.view.MotionEvent?,
                lastPerformedGesture: com.github.mikephil.charting.listener.ChartTouchListener.ChartGesture?
            ) { fitY.run() }
            override fun onChartLongPressed(e: android.view.MotionEvent?) {}
            override fun onChartDoubleTapped(e: android.view.MotionEvent?) {}
            override fun onChartSingleTapped(e: android.view.MotionEvent?) {}
            override fun onChartFling(
                e1: android.view.MotionEvent?, e2: android.view.MotionEvent?, vx: Float, vy: Float
            ) {}
            override fun onChartScale(e: android.view.MotionEvent?, scaleX: Float, scaleY: Float) {}
            override fun onChartTranslate(e: android.view.MotionEvent?, dx: Float, dy: Float) {}
        })
        chart.post { fitY.run() }
        chart.invalidate()
        return chart
    }

    /** Y 轴随可见区自适应：按当前窗口内K线最低-最高重新定轴（避免涨跌被压成一条线） */
    private fun fitVisibleY(chart: CombinedChart, snaps: List<DailySnapshotEntity>) {
        if (snaps.size < 4) return
        val low = chart.lowestVisibleX.toInt().coerceIn(0, snaps.size - 1)
        val high = chart.highestVisibleX.toInt().coerceIn(0, snaps.size - 1)
        if (high - low + 1 < 3) return
        var mn = Double.MAX_VALUE
        var mx = -Double.MAX_VALUE
        for (i in low..high) {
            val s = snaps[i]
            if (s.low < mn) mn = s.low
            if (s.high > mx) mx = s.high
        }
        if (mn >= mx) return
        val pad = (mx - mn) * 0.06
        chart.axisLeft.axisMinimum = (mn - pad).toFloat()
        chart.axisLeft.axisMaximum = (mx + pad).toFloat()
        chart.invalidate()
    }

    /** 简单移动平均序列（x 对齐 K 线下标） */
    private fun maEntries(closes: List<Double>, period: Int): List<Entry> {
        val out = ArrayList<Entry>()
        if (closes.size < period) return out
        var sum = 0.0
        for (i in closes.indices) {
            sum += closes[i]
            if (i >= period) sum -= closes[i - period]
            if (i >= period - 1) out.add(Entry(i.toFloat(), (sum / period).toFloat()))
        }
        return out
    }

    /** 行内「匹配趋势图」：真实40根K线 + 形态识别说明 + 未来5日情景虚线（2026-09-06） */
    private fun buildTrendMatchBox(real: List<DailySnapshotEntity>, info: ExpandInfo): LinearLayout {
        val ctx = requireContext()
        com.chin.stockanalysis.strategy.analysis.PatternProbability.load(ctx)
        val box = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        val lastDate = real.lastOrNull()?.date ?: "—"
        box.addView(TextView(ctx).apply {
            text = "📅 数据截至 $lastDate"
            textSize = 9f
            setTextColor(Color.parseColor("#757575"))
            setPadding(0, dp(2), 0, dp(2))
        })
        var tag = info.tag
        var state = info.stateLabel
        var bullish = !(info.stateLabel == "红翻绿")
        try {
            val m = com.chin.stockanalysis.strategy.analysis.TrendPatternEngine.match(real)
            if (m != null) {
                tag = m.tag
                state = m.stateLabel ?: state
                if (m.stateBull) bullish = true
            }
        } catch (_: Exception) {}
        box.addView(TextView(ctx).apply {
            // 2026-11-20：SAR→BB 口径统一
            text = "匹配趋势：$tag" +
                (if (!state.isNullOrBlank()) " · BB·${if (bullish) "中轨上方" else "中轨下方"}" else "") +
                (if (bullish) " · 方向:偏多" else " · 方向:震荡/谨慎") +
                (com.chin.stockanalysis.strategy.analysis.PatternProbability.of(tag, state)
                    ?.let { " · " + com.chin.stockanalysis.strategy.analysis.PatternProbability.format(it) } ?: "")
            textSize = 10f
            setTextColor(Color.parseColor("#E65100"))
            setTypeface(typeface, android.graphics.Typeface.BOLD)
            setPadding(0, dp(6), 0, dp(2))
        })
        val (up, mid, dn) = forecastScenarioPaths(real.map { it.close }, bullish)
        box.addView(buildForecastChart(real, 170, listOf(5, 10, 20), up, mid, dn))
        box.addView(TextView(ctx).apply {
            text = "虚线=未来5日情景(乐观/中性/谨慎) · 基于形态统计外推，仅供参考，不构成投资建议"
            textSize = 9f
            setTextColor(Color.parseColor("#AAAAAA"))
            setPadding(0, dp(2), 0, 0)
        })
        return box
    }

    /** 未来5日情景路径：以最近真实日波动为带宽，按形态方向温和外推 */
    private fun forecastScenarioPaths(
        closes: List<Double>, bullish: Boolean
    ): Triple<List<Double>, List<Double>, List<Double>> {
        if (closes.isEmpty()) return Triple(emptyList(), emptyList(), emptyList())
        val base = closes.last()
        val w = closes.takeLast(6)
        val avgAmp = (if (w.size >= 2) {
            w.zipWithNext().map { (a, b) -> if (a > 0) kotlin.math.abs(b - a) / a else 0.0 }.average()
        } else 0.01).coerceIn(0.004, 0.045)
        // 偏多形态温和上行漂移；偏空形态小幅阴跌（历史统计：形态成立后5日倾向延续方向）
        val drift = if (bullish) avgAmp * 0.45 else -avgAmp * 0.15
        val up = ArrayList<Double>()
        val mid = ArrayList<Double>()
        val dn = ArrayList<Double>()
        for (i in 1..5) {
            val f = i.toDouble()
            val m = base * (1 + drift * f * 0.5)
            mid.add(m)
            val half = avgAmp * 0.55 * kotlin.math.sqrt(f)
            up.add(m * (1 + half))
            dn.add(m * (1 - half))
        }
        return Triple(up, mid, dn)
    }

    /** K线 + 未来5日情景虚线（真实蜡烛右侧追加 T+1~T+5 虚拟交易日） */
    private fun buildForecastChart(
        snaps: List<DailySnapshotEntity>, heightDp: Int, lines: List<Int>,
        up: List<Double>, mid: List<Double>, dn: List<Double>
    ): CombinedChart {
        val ctx = requireContext()
        val future = 5
        val chart = SafeCombinedChart(ctx)
        chart.layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, dp(heightDp)
        )
        chart.setBackgroundColor(Color.WHITE)
        chart.description.isEnabled = false
        chart.legend.textSize = 8f
        chart.legend.textColor = Color.parseColor("#999999")
        chart.setScaleEnabled(true)
        chart.setPinchZoom(true)
        chart.isScaleXEnabled = true
        chart.isScaleYEnabled = true
        chart.setDragEnabled(true)
        chart.setDoubleTapToZoomEnabled(true)
        chart.setHighlightPerTapEnabled(false)
        chart.setHighlightPerDragEnabled(false)
        chart.setVisibleXRangeMaximum((snaps.size + future + 1).toFloat())
        chart.setVisibleXRangeMinimum((snaps.size / 6).coerceAtLeast(6).toFloat())
        chart.moveViewToX(0f)
        chart.drawOrder = arrayOf(CombinedChart.DrawOrder.CANDLE, CombinedChart.DrawOrder.LINE)

        val entries = ArrayList<com.github.mikephil.charting.data.CandleEntry>(snaps.size)
        for (i in snaps.indices) {
            val s = snaps[i]
            entries.add(
                com.github.mikephil.charting.data.CandleEntry(
                    i.toFloat(), s.high.toFloat(), s.low.toFloat(), s.open.toFloat(), s.close.toFloat()
                )
            )
        }
        val cds = CandleDataSet(entries, "").apply {
            color = Color.parseColor("#333333")
            shadowColor = Color.parseColor("#999999")
            shadowWidth = 1f
            increasingPaintStyle = android.graphics.Paint.Style.FILL
            decreasingPaintStyle = android.graphics.Paint.Style.FILL
            increasingColor = Color.parseColor("#E53935")
            decreasingColor = Color.parseColor("#43A047")
            isHighlightEnabled = false
            setDrawValues(false)
        }
        val closes = snaps.map { it.close }
        val lineData = LineData()
        val lineColors = mapOf(
            5 to Color.parseColor("#FF9800"),
            10 to Color.parseColor("#2196F3"),
            20 to Color.parseColor("#9C27B0")
        )
        for (p in lines) {
            val en = maEntries(closes, p)
            if (en.isEmpty()) continue
            lineData.addDataSet(LineDataSet(en, "MA$p").apply {
                color = lineColors[p] ?: Color.parseColor("#FF9800")
                lineWidth = 1f
                setDrawCircles(false)
                setDrawValues(false)
                isHighlightEnabled = false
            })
        }
        // 未来情景线：起点锚定最后一根真实收盘
        val lastIx = (snaps.size - 1).toFloat()
        val lastClose = snaps.last().close.toFloat()
        fun path(values: List<Double>, color: Int, label: String, dashed: Boolean): LineDataSet {
            val es = ArrayList<Entry>(values.size + 1)
            es.add(Entry(lastIx, lastClose))
            values.forEachIndexed { k, v -> es.add(Entry(lastIx + 1 + k, v.toFloat())) }
            return LineDataSet(es, label).apply {
                this.color = color
                lineWidth = if (dashed) 1f else 1.6f
                setDrawCircles(false)
                setDrawValues(false)
                isHighlightEnabled = false
                if (dashed) enableDashedLine(6f, 4f, 0f)
            }
        }
        if (up.isNotEmpty() && mid.isNotEmpty() && dn.isNotEmpty()) {
            lineData.addDataSet(path(up, Color.parseColor("#FB8C00"), "乐观", true))
            lineData.addDataSet(path(mid, Color.parseColor("#1976D2"), "中性", false))
            lineData.addDataSet(path(dn, Color.parseColor("#90A4AE"), "谨慎", true))
        }
        val combined = CombinedData()
        combined.setData(CandleData(cds))
        combined.setData(lineData)
        chart.data = combined
        chart.xAxis.apply {
            position = com.github.mikephil.charting.components.XAxis.XAxisPosition.BOTTOM
            granularity = (snaps.size / 4).coerceAtLeast(1).toFloat()
            textSize = 8f
            textColor = Color.parseColor("#999999")
            labelCount = 4
            setDrawGridLines(false)
            setAvoidFirstLastClipping(true)
            valueFormatter = object : com.github.mikephil.charting.formatter.ValueFormatter() {
                override fun getFormattedValue(value: Float): String {
                    val ix = value.toInt()
                    if (ix in snaps.indices) return snaps[ix].date.takeLast(5)
                    val d = ix - (snaps.size - 1)
                    return if (d in 1..future) "T+$d" else ""
                }
            }
        }
        chart.axisLeft.apply {
            textSize = 8f
            textColor = Color.parseColor("#999999")
            setDrawGridLines(true)
            gridColor = Color.parseColor("#EEEEEE")
            valueFormatter = object : com.github.mikephil.charting.formatter.ValueFormatter() {
                override fun getFormattedValue(value: Float): String = "%.2f".format(value)
            }
        }
        chart.axisRight.isEnabled = false
        chart.invalidate()
        return chart
    }

    /** 点击结果行 → 打开大盘股票详情页（展示最新K线 + 下方匹配趋势区） */
    private fun openStockDetail(code: String, name: String) {
        status("📄 打开 $name($code) 详情页…")
        StockDetailNavigator.navigateFromFragment(this, code, name)
    }

    /** 点击形态/状态标签 → 跳到「趋势图」子页并自动定位该股图谱 */
    private fun jumpToTrendAndFocus(name: String, code: String, en: String, tag: String) {
        pager.setCurrentItem(1, true)
        lastFocusEn = en
        if (webReady) {
            focusPattern(en)
            status("🔍 $name($code) → $tag，正在定位图谱…")
        } else {
            status("⏳ 图谱加载中，$name($code)($tag) 定位将在完成后自动执行…")
        }
    }

    // ═══════════════════════════ 图谱注入 / 定位 ═══════════════════════════

    /** 在 WebView 中定位某个形态（按 en 精确匹配） */
    private fun focusPattern(en: String) {
        val wv = webView ?: return
        if (!webReady) return
        wv.evaluateJavascript("focusPatternByEn('$en')") { result ->
            requireActivity().runOnUiThread {
                if (isAdded) {
                    val r = (result ?: "").trim().trim('"')
                    if (r.startsWith("NOT_FOUND") || r.startsWith("INDEX_NOT_FOUND") || r.startsWith("ERR")) {
                        status("⚠️ 未找到该股对应图谱（$r），请先截图导入或在图谱库中查找")
                    } else {
                        status("✅ 已匹配图谱 #$r：$en（点击扫描结果卡片即自动定位此处）")
                    }
                }
            }
        }
    }

    /** 将形态 JSON 注入 WebView（en 为唯一标识） */
    private fun injectPatternToWebView(patternJson: JSONObject) {
        val wv = webView ?: return
        val jsonStr = patternJson.toString().replace("'", "\\'")
        wv.post {
            wv.evaluateJavascript(
                "addPatternFromApp('$jsonStr')",
                android.webkit.ValueCallback<String> { result ->
                    android.util.Log.i("TrendChart", "注入结果: $result")
                }
            )
        }
    }

    /**
     * 供 OCR / 输入跳转 / 扫描共用：
     * 为单只股票补数据 → 本地形态识别 → 注入 → 返回 en 用于定位
     */
    private suspend fun injectSingleStock(
        code: String, nameHint: String? = null
    ): Pair<String, String>? {
        val ctx = requireContext()
        val db = StockDatabase.getInstance(ctx)
        val name = nameHint
            ?: try { db.stockBasicDao().getByCode(code)?.name } catch (e: Exception) { null }
            ?: code
        val fetcher = HistoricalDataFetcher(ctx)
        val have = try {
            db.dailySnapshotDao().getMaxDateByCode().associate { it.code to it.maxDate }[code]
        } catch (e: Exception) { null }
        val recentDay = com.chin.stockanalysis.ui.TradingDayPickerView
            .recentTradingDay().format(java.time.format.DateTimeFormatter.ofPattern("yyyy-MM-dd"))
        if (have == null || have < recentDay) {
            if (!fetcher.fetchStockLatest(code)) return null
        }
        val candles = try { db.dailySnapshotDao().getByCode(code, 40) } catch (e: Exception) { emptyList() }
        if (candles.size < 20) return null
        val pat = detectTrendPattern(candles) ?: return null
        val en = buildAndInject(code, name, candles, pat)
        return en to pat.second
    }

    private fun buildAndInject(
        code: String, name: String, candles: List<DailySnapshotEntity>, pat: Pair<String, String>
    ): String {
        val k = candles.take(40).reversed()
        val data = JSONArray()
        k.forEach { c ->
            data.put(JSONObject().apply {
                put("o", c.open); put("h", c.high); put("l", c.low); put("c", c.close)
                put("label", c.date)
            })
        }
        val json = JSONObject().apply {
            put("cat", pat.first)
            put("type", "bullish")
            put("name", "$name($code) ${pat.second}")
            put("en", "${pat.first}_$code")
            put("data", data)
            put("desc", "自动扫描识别：${pat.second}（K线趋势）")
            put("rules", "${pat.second}形态，来源：K线趋势页")
        }
        injectPatternToWebView(json)
        return json.optString("en")
    }

    // ═══════════════════════════ 扫描主流程 ═══════════════════════════

    private fun scanPoolsAndUpdateTrends() {
        // 2026-11-24：统一 5 分钟节流（覆盖自动扫描/按钮/下拉全部入口）
        // 2026-12-14 用户口径：**不要弹「扫描间隔 5 分钟」提示**（下拉时本来就在扫描，弹窗只会打扰）——
        //   节流本身保留（防连点重扫），命中时静默返回。
        val _nowScan = System.currentTimeMillis()
        if (_nowScan - lastAnyScanAt < 5 * 60 * 1000L) return
        lastAnyScanAt = _nowScan
        val ctx = requireContext()
        status("📡 正在整合 7 类股票池…")
        lifecycleScope.launch(Dispatchers.IO) {
            refreshAmbushTop10(ctx)
            val db = StockDatabase.getInstance(ctx)
            // ① 统一池整合：自选/AI精选/备选池/龙头池/实仓/持仓 + 板块精选池(每板块5大+5小) → 去重
            val pool = try {
                StockPoolAggregator.collect(ctx)
            } catch (e: Exception) {
                status("⚠️ 股票池整合失败: ${e.message}")
                return@launch
            }
            val codes = pool.codes
            if (codes.isEmpty()) {
                status("⚠️ 各股票池均为空，无法扫描")
                return@launch
            }
            val countText = pool.countBySource.entries.joinToString("+") { "${it.key}${it.value}" }
            status("📡 池内共 ${codes.size} 只（$countText）…")

            // ② 名称解析：stock_basics 优先；缺失名称的用「最新一根日K」的名称回填
            //    （解决扫描后部分股票只有代码、没有名称：该类股在 stock_basics 无行但日K有数据）
            val nameMap = HashMap<String, String>()
            try {
                db.stockBasicDao().getByCodes(codes).forEach { if (it.name.isNotBlank()) nameMap[it.code] = it.name }
            } catch (e: Exception) {}
            try {
                val missing = codes.filter { nameMap[it].isNullOrBlank() }
                if (missing.isNotEmpty()) {
                    db.dailySnapshotDao().getLastNames(missing)
                        .forEach { if (nameMap[it.code].isNullOrBlank() && it.name.isNotBlank()) nameMap[it.code] = it.name }
                }
            } catch (e: Exception) {}

            // ②b 剔除 ST/*ST/退市 风险股（板块精选池等引入成分股时无 ST 过滤，这里统一拦截）
            val stCount = codes.count { isRiskName(nameMap[it] ?: "") }
            val targets = codes.filterNot { isRiskName(nameMap[it] ?: "") }

            // ②c/③ 逐只处理：先增量补K线 → 命中形态立即注入并追加结果行（一边扫描一边显示）
            val fetcher = HistoricalDataFetcher(ctx)
            // 名称首次导入（2026-09-06）：若 basics 与日K都无名称（如恢复出厂/新装），
            // 自动联网批量补齐一次，避免扫描池里大量只有代码没有名称
            try {
                val stillMissing = targets.filter { nameMap[it].isNullOrBlank() }
                if (stillMissing.isNotEmpty()) {
                    val fixedN = fetcher.fillNamesForCodes(stillMissing)
                    if (fixedN > 0) {
                        db.stockBasicDao().getByCodes(stillMissing).forEach {
                            if (nameMap[it.code].isNullOrBlank() && it.name.isNotBlank()) nameMap[it.code] = it.name
                        }
                        android.util.Log.i("TrendChart", "📛 首次导入补齐 $fixedN 只股票名称")
                    }
                }
            } catch (e: Exception) {}
            val recentDay = com.chin.stockanalysis.ui.TradingDayPickerView
                .recentTradingDay().format(java.time.format.DateTimeFormatter.ofPattern("yyyy-MM-dd"))
            var updated = 0; var skipped = 0; var failed = 0
            val hits = ArrayList<ScanHit>()
            // 新一轮扫描：先清空上次结果列表，随后逐行实时追加
            com.chin.stockanalysis.strategy.analysis.PatternProbability.load(requireContext())
            val box0 = scanListBox
            if (box0 != null) requireActivity().runOnUiThread { if (isAdded) box0.removeAllViews() }
            for ((i, code) in targets.withIndex()) {
                val nm = nameMap[code] ?: code
                status("📡 扫描 ${i + 1}/${targets.size}：$nm ($code)")
                // 2026-11-12：内存池加 10 分钟 TTL。旧逻辑无 TTL、命中即跳过补线，
                // 导致单票日线停在旧日期也永远不再更新（保利发展陈旧数据的固化路径之一）。
                val memAt = trendScanMemory[code]
                if (memAt != null && System.currentTimeMillis() - memAt < 10 * 60 * 1000L) {
                    skipped++
                } else {
                    val have = try {
                        db.dailySnapshotDao().getMaxDateByCode().associate { it.code to it.maxDate }[code]
                    } catch (e: Exception) { null }
                    if (have != null && have >= recentDay) {
                        trendScanMemory[code] = System.currentTimeMillis(); skipped++
                    } else if (fetcher.fetchStockLatest(code)) {
                        updated++; trendScanMemory[code] = System.currentTimeMillis()
                    } else failed++
                }
                // 形态识别（数据齐全的股票命中后立即出结果行，无需等全量扫完）
                // 2026-09-05：命中只进本页列表（行内展开本地K线），不再注入趋势图 WebView 库
                // —— 趋势图库只保留模板/手动搜索注入的图谱，避免扫描结果刷屏污染模板区
                val candles = try { db.dailySnapshotDao().getByCode(code, 40) } catch (e: Exception) { emptyList() }
                if (candles.size < 20) continue
                // 2026-11-08 补名称：stock_basics 缺行时，daily_snapshot 自身带 name 字段，
                // 用它做最后一道兜底，避免结果行「只有代码没有股票名称」。
                val showName = when {
                    nm.isNotBlank() && nm != code -> nm
                    else -> candles.lastOrNull()?.name
                        ?.takeIf { it.isNotBlank() && it != code } ?: ""
                }
                val match = TrendPatternEngine.match(candles.take(40).reversed()) ?: continue
                val hit = ScanHit(code, showName, candles, match.weight, match.stateBull,
                    match.tag, match.stateLabel)
                hits.add(hit)
                // 2026-11-12：行内关键信息（数据截至 / 最新涨跌 / 均线 / 量能 / 状态判据）
                val asc = candles.sortedBy { it.date }
                val lb = asc.lastOrNull()
                val pb = asc.getOrNull(asc.size - 2)
                val chg = if (lb != null && pb != null && pb.close > 0)
                    (lb.close / pb.close - 1.0) * 100 else 0.0
                val ma5 = asc.takeLast(5).map { it.close }.average()
                val ma20 = asc.takeLast(20).map { it.close }.average()
                val volWan = (lb?.volume?.toDouble() ?: 0.0) / 10000.0
                // 数据日期 + 涨跌 + 均线 + 量：只放该股独有的关键信息，全局新鲜度已并入状态行
                val extra = "数据 ${lb?.date ?: "—"} · 涨跌 ${"%+.2f".format(chg)}% · " +
                    "MA5 ${"%.2f".format(ma5)}/MA20 ${"%.2f".format(ma20)} · " +
                    "量 ${"%.0f".format(volWan)}万手"
                val _ti = calcBbObv(asc)
                addScanRow(
                    code = code,
                    name = showName,
                    en = "",
                    tag = match.tag,
                    stateLabel = match.stateLabel,
                    stateBull = match.stateBull,
                    jumpable = false,
                    score = hit.score(),
                    extra = extra,
                    bbPct = _ti.bbPct,
                    obvAbove = _ti.obvAbove,
                    obvUp = _ti.obvUp,
                    bbTurn = _ti.bbTurn,
                    obvTurn = _ti.obvTurn
                )
            }
            // 全部扫完 → 按组合分重排（SAR 绿翻红 > 多头 > 上升趋势）
            resortScanRows(hits)
            lastScanHits = hits.sortedByDescending { it.score() }
            saveScanCache(lastScanHits)
            val top3 = lastScanHits.take(3).joinToString(" / ") {
                "${it.name.ifBlank { it.code }} ${it.tag} 分${it.score()}"
            }
            val stNote = if (stCount > 0) " · 剔除ST $stCount" else ""
            status("扫描完成 ${hits.size} 只命中$stNote · 更新 $updated/复用 $skipped/失败 $failed" +
                if (top3.isBlank()) "" else " · 前三：$top3")
        }
    }

    /** 名称/代码定位：支持 代码(002384/sz002384) 或 股票名称 模糊匹配 */
    private fun onSearchAction(query: String) {
        val q = query.trim()
        if (q.isEmpty()) { toast("请输入股票名称或代码"); return }
        lifecycleScope.launch(Dispatchers.IO) {
            val ctx = requireContext()
            val db = StockDatabase.getInstance(ctx)
            var code: String? = null
            var name: String? = null
            try {
                // 数字/带前缀代码
                val digits = q.replace(Regex("[^0-9]"), "")
                if (digits.length >= 6) {
                    val cands = listOf("sz$digits", "sh$digits")
                    for (c in cands) {
                        db.stockBasicDao().getByCode(c)?.let { code = c; name = it.name; return@let }
                        if (code != null) break
                    }
                }
                if (code == null) {
                    val hits = db.stockBasicDao().searchByName(q).take(3)
                    if (hits.isNotEmpty()) {
                        code = hits.first().code
                        name = hits.first().name
                    }
                }
            } catch (e: Exception) { }
            if (code == null) {
                status("⚠️ 未找到「$q」，请尝试输入完整名称或 6 位代码")
                return@launch
            }
            status("🔍 ${name}($code)：正在补数据并生成形态…")
            val enPat = injectSingleStock(code!!, name)
            if (enPat == null) {
                status("⚠️ ${name}($code) 数据不足或未识别出形态，请先截图导入")
                return@launch
            }
            withContext(Dispatchers.Main) {
                if (isAdded) {
                    pager.setCurrentItem(1, true)
                    lastFocusEn = enPat.first
                    if (webReady) focusPattern(enPat.first)
        
                    status("✅ ${name}($code)：${enPat.second} 已注入，正在定位图谱…")
                }
            }
        }
    }

    /** 🔍 搜索：点击后弹出输入框，输入股票名称或代码后定位 */
    private fun openSearchDialog() {
        val ctx = requireContext()
        val input = EditText(ctx).apply {
            hint = "股票名称 / 代码"
            textSize = 14f
            isSingleLine = true
            setPadding(dp(12), dp(10), dp(12), dp(10))
        }
        AlertDialog.Builder(ctx).apply {
            setTitle("搜索股票")
            setView(input)
            setPositiveButton("定位") { _, _ -> onSearchAction(input.text.toString()) }
            setNegativeButton("取消", null)
        }.create().show()
    }

    /**
     * 外部跳转入口（个股详情页 / 其他页联动）：把指定股票 补数据→识别→注入趋势图谱 并定位。
     * @param code 股票代码（如 sh600519 / 600519）
     * @param nameHint 股票名称提示（可空，空则从库中查询）
     */
    fun focusStockOnTrend(code: String, nameHint: String?) {
        if (!isAdded) return
        val label = nameHint?.takeIf { it.isNotBlank() } ?: code
        status("📈 $label($code)：正在生成形态并定位…")
        lifecycleScope.launch(Dispatchers.IO) {
            val pat = try {
                withTimeoutOrNull(90_000L) { injectSingleStock(code, label) }
            } catch (e: Exception) { null }
            withContext(Dispatchers.Main) {
                if (!isAdded) return@withContext
                if (pat == null) {
                    status("⚠️ $label($code)：数据不足或暂未识别出看多形态")
                    return@withContext
                }
                pager.setCurrentItem(1, true)
                lastFocusEn = pat.first
                if (webReady) focusPattern(pat.first)
                status("✅ $label($code)：${pat.second} 已注入，正在定位图谱…")
            }
        }
    }

    // ═══════════════════════════ OCR 识别 ═══════════════════════════

    private fun processTrendOcr(uri: android.net.Uri) {
        val ctx = requireContext()
        status("🔄 正在识别截图…")
        try {
            val inputStream = ctx.contentResolver.openInputStream(uri)
            val bitmap = BitmapFactory.decodeStream(inputStream)
            inputStream?.close()
            if (bitmap == null) { status("❌ 无法读取图片"); return }
            val image = InputImage.fromBitmap(bitmap, 0)
            val recognizer = TextRecognition.getClient(ChineseTextRecognizerOptions.Builder().build())
            recognizer.process(image)
                .addOnSuccessListener { visionText ->
                    if (!isAdded) return@addOnSuccessListener
                    val rawText = visionText.text
                    status("🤖 AI 正在分析 K 线形态…")
                    viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                        val patternJson = parseTrendWithAi(rawText)
                        withContext(Dispatchers.Main) {
                            if (!isAdded) return@withContext
                            if (patternJson != null) {
                                val en = patternJson.optString("en")
                                injectPatternToWebView(patternJson)
                                pager.setCurrentItem(1, true)
                                if (en.isNotEmpty()) {
                                    lastFocusEn = en
                                    if (webReady) focusPattern(en)
                                }
                
                                status("✅ 已添加形态：${patternJson.optString("name")}（$en）")
                            } else {
                                status("⚠️ 未能识别K线形态，请确保截图包含清晰的K线图表")
                            }
                        }
                    }
                }
                .addOnFailureListener { e ->
                    if (!isAdded) return@addOnFailureListener
                    status("❌ OCR 识别失败: ${e.message}")
                }
        } catch (e: Exception) {
            status("❌ 图片处理失败: ${e.message}")
        }
    }

    /** 使用 AI 从 OCR 文字中提取 K 线形态数据（JSONObject） */
    private suspend fun parseTrendWithAi(ocrText: String): JSONObject? {
        val slot = AiProviderPool.acquire(
            requireContext(),
            callerTag = "TrendOcr",
            timeoutMs = 60_000L
        ) ?: return null
        try {
            val prompt = buildString {
                appendLine("你是一个专业的K线形态分析助手。")
                appendLine("以下是从K线截图中OCR识别出的文字，可能包含K线走势、价格数据、技术指标等信息。")
                appendLine()
                appendLine("OCR文字内容：")
                appendLine("---")
                appendLine(ocrText)
                appendLine("---")
                appendLine()
                appendLine("请分析这些内容，识别出K线形态，并返回JSON格式数据：")
                appendLine("{")
                appendLine("  \"cat\": \"single|two|three|five|trend|complex\",")
                appendLine("  \"type\": \"bull|bear|neutral\",")
                appendLine("  \"name\": \"形态中文名称\",")
                appendLine("  \"en\": \"English Pattern Name\",")
                appendLine("  \"data\": [{\"o\":开盘价,\"h\":最高价,\"l\":最低价,\"c\":收盘价,\"label\":\"D1\"}, ...],")
                appendLine("  \"desc\": \"形态描述（含<strong>标签</strong>）\",")
                appendLine("  \"rules\": \"识别要点\"")
                appendLine("}")
                appendLine()
                appendLine("cat分类规则：")
                appendLine("- single: 单根K线（大阳线、锤子线、十字星等）")
                appendLine("- two: 双K线组合（吞没、孕线等）")
                appendLine("- three: 三K线组合（早晨之星、红三兵等）")
                appendLine("- five: 多K线组合（4-5根K线形态）")
                appendLine("- trend: 趋势形态（上升/下跌趋势、通道等）")
                appendLine("- complex: 复杂形态（10-30日的大型形态）")
                appendLine()
                appendLine("data中的价格应为合理的相对价格，反映截图中的走势。")
                appendLine("如果无法确定准确价格，请根据走势描述估算合理的OHLC数据。")
                appendLine("只返回JSON，不要其他文字。")
            }
            val response = withTimeoutOrNull(90_000L) {
                kotlinx.coroutines.suspendCancellableCoroutine<String> { cont ->
                    slot.provider.sendMessageStream(
                        messages = emptyList(),
                        systemPrompt = prompt,
                        onSuccess = {},
                        onComplete = { full -> cont.resumeWith(Result.success(full)) },
                        onError = { err -> cont.resumeWith(Result.failure(Exception(err))) }
                    )
                }
            }
            if (response.isNullOrBlank()) return null
            val jsonMatch = Regex("\\{[\\s\\S]*\\}").find(response)
            if (jsonMatch == null) return null
            return try {
                JSONObject(jsonMatch.value)
            } catch (e: Exception) { null }
        } catch (e: Exception) {
            android.util.Log.e("TrendChart", "AI 解析失败: ${e.message}", e)
            return null
        } finally {
            AiProviderPool.releaseNonBlocking(slot)
        }
    }

    // ═══════════════════════════ 本地形态识别 ═══════════════════════════

    /** 本地 K 线形态识别（与趋势图分类对齐；基于共享引擎，含 SAR 状态加权拦截/放行） */
    private fun detectTrendPattern(candles: List<DailySnapshotEntity>): Pair<String, String>? =
        TrendPatternEngine.match(candles.take(40).reversed())?.let { it.cat to it.tag }

    /** ST与退市风险股判断（名称含 ST 或 退，扫描与池过滤统一口径） */
    private fun isRiskName(name: String): Boolean =
        name.contains("ST", ignoreCase = true) || name.contains("退")

    /** 大盘指数方向：沪/深/创 最新一根日K相对上一交易日的涨跌，给扫描结果提供大盘上下文 */
    private suspend fun indexTrendText(db: StockDatabase): String {
        val parts = mutableListOf<String>()
        val indices = listOf(
            Triple("sh000001", "上证", true),
            Triple("sz399001", "深成", true),
            Triple("sz399006", "创业板", true)
        )
        for ((code, label, _) in indices) {
            try {
                // getByCode 返回日期倒序（最新在前）
                val snaps = db.dailySnapshotDao().getByCode(code, 2)
                if (snaps.size < 2) continue
                val prev = snaps[1].close
                val last = snaps[0].close
                if (prev <= 0 || last <= 0) continue
                val pct = (last / prev - 1) * 100
                parts.add("$label${if (pct >= 0) "▲" else "▼"}${if (pct >= 0) "+" else ""}${"%.2f".format(pct)}%")
            } catch (e: Exception) {}
        }
        return if (parts.isEmpty()) "" else "📊 大盘 " + parts.joinToString("  ")
    }

    // ═══════════════════════════ 大盘4指数叠加 ═══════════════════════════

    /** 加载上证/深证/科创50/创业板指K线：本地优先，不足30根自动联网补充 */
    private fun loadIndexOverview() {
        val ctx = requireContext()
        indexChartArea?.removeAllViews()
        indexChartArea?.addView(TextView(ctx).apply {
            text = "⏳ 加载 上证/中证A500/科创50/创业板/沪深300 K线（本地优先，不足自动联网补充）…"
            textSize = 11f
            setTextColor(Color.parseColor("#999999"))
            setPadding(0, dp(4), 0, dp(4))
        })
        lifecycleScope.launch(Dispatchers.IO) {
            val db = StockDatabase.getInstance(ctx)
            val fetcher = HistoricalDataFetcher(ctx)
            val defs = listOf(
                "sh000001" to "上证指数",
                "sh000510" to "中证A500",
                "sh000688" to "科创50",
                "sz399006" to "创业板指",
                "sh000300" to "沪深300"
            )
            val series = mutableListOf<Pair<String, List<DailySnapshotEntity>>>()
            for ((code, label) in defs) {
                try {
                    // getByCode 返回日期倒序 → 翻转成升序绘制
                    var snaps = db.dailySnapshotDao().getByCode(code, 80).sortedBy { it.date }
                    if (snaps.size < 30) {
                        val end = java.time.LocalDate.now()
                        val start = end.minusDays(420)
                        val (fetched, _) = fetcher.fetchOneStock(code, start, end)
                        if (fetched.size > snaps.size) {
                            db.dailySnapshotDao().insertAll(fetched)
                            snaps = db.dailySnapshotDao().getByCode(code, 80).sortedBy { it.date }
                        }
                    }
                    series.add(label to snaps)
                } catch (e: Exception) {
                    android.util.Log.w("TrendChart", "指数K线获取失败 $code: ${e.message}")
                }
            }
            withContext(Dispatchers.Main) {
                if (!isAdded) return@withContext
                renderIndexOverview(series)
            }
        }
    }

    /** 绘制归一化4指数叠加折线 + 强弱分析文案 */
    private fun renderIndexOverview(series: List<Pair<String, List<DailySnapshotEntity>>>) {
        val ctx = requireContext()
        indexChartArea?.removeAllViews()
        val usable = series.filter { it.second.isNotEmpty() }
        if (usable.isEmpty()) {
            indexChartArea?.addView(TextView(ctx).apply {
                text = "⚠️ 本地无指数K线，且联网补充失败。\n请先同步数据（远程 → 📥 下载）后再刷新，或稍后重试。"
                textSize = 11f
                setTextColor(Color.parseColor("#E65100"))
                setPadding(0, dp(4), 0, dp(4))
            })
            return
        }
        // 对齐到公共交易日长度（各指数交易日基本一致，取最短）
        val len = usable.minOf { it.second.size }
        if (len < 8) {
            indexChartArea?.addView(TextView(ctx).apply {
                text = "⚠️ 指数K线不足 8 根（$len），暂无法绘制叠加走势，请先同步数据。"
                textSize = 11f
                setTextColor(Color.parseColor("#E65100"))
                setPadding(0, dp(4), 0, dp(4))
            })
            return
        }
        val colors = mapOf(
            "上证指数" to Color.parseColor("#E53935"),
            "中证A500" to Color.parseColor("#1565C0"),
            "科创50" to Color.parseColor("#7E57C2"),
            "创业板指" to Color.parseColor("#43A047"),
            "沪深300" to Color.parseColor("#FB8C00")
        )
        val chart = LineChart(ctx)
        chart.layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, dp(170)
        )
        chart.setBackgroundColor(Color.WHITE)
        chart.description.isEnabled = false
        chart.legend.textSize = 8f
        chart.legend.textColor = Color.parseColor("#999999")
        chart.setScaleEnabled(true)
        chart.setPinchZoom(true)
        chart.setDragEnabled(true)
        chart.setHighlightPerTapEnabled(false)
        chart.setVisibleXRangeMaximum(len.toFloat())
        chart.moveViewToX(0f)
        val ld = LineData()
        for ((label, snapsAll) in usable) {
            val arr = snapsAll.takeLast(len)
            val base = arr.first().close
            if (base <= 0) continue
            val entries = arr.mapIndexed { i, s ->
                Entry(i.toFloat(), (s.close / base * 100).toFloat())
            }
            ld.addDataSet(LineDataSet(entries, label).apply {
                color = colors[label] ?: Color.parseColor("#1976D2")
                lineWidth = 1.4f
                setDrawCircles(false)
                setDrawValues(false)
                isHighlightEnabled = false
            })
        }
        if (ld.dataSetCount == 0) {
            indexChartArea?.addView(TextView(ctx).apply {
                text = "⚠️ 指数价格数据异常，无法绘制。"
                textSize = 11f
                setTextColor(Color.parseColor("#E65100"))
                setPadding(0, dp(4), 0, dp(4))
            })
            return
        }
        chart.data = ld
        val dates = usable.first().second.takeLast(len).map { it.date }
        chart.xAxis.apply {
            position = com.github.mikephil.charting.components.XAxis.XAxisPosition.BOTTOM
            granularity = (len / 4).coerceAtLeast(1).toFloat()
            textSize = 8f
            textColor = Color.parseColor("#999999")
            labelCount = 4
            setDrawGridLines(false)
            setAvoidFirstLastClipping(true)
            valueFormatter = object : com.github.mikephil.charting.formatter.ValueFormatter() {
                override fun getFormattedValue(value: Float): String {
                    val ix = value.toInt()
                    return if (ix in dates.indices) dates[ix].takeLast(5) else ""
                }
            }
        }
        chart.axisLeft.apply {
            textSize = 8f
            textColor = Color.parseColor("#999999")
            setDrawGridLines(true)
            gridColor = Color.parseColor("#EEEEEE")
            valueFormatter = object : com.github.mikephil.charting.formatter.ValueFormatter() {
                override fun getFormattedValue(value: Float): String = "%.0f".format(value)
            }
        }
        chart.axisRight.isEnabled = false
        chart.invalidate()
        indexChartArea?.addView(chart)
        indexChartArea?.addView(TextView(ctx).apply {
            text = indexAnalysisText(usable)
            textSize = 11f
            setTextColor(Color.parseColor("#333333"))
            setPadding(0, dp(6), 0, 0)
        })
    }

    /**
     * 大盘强弱分析（基于近5/10日累计涨跌 + MA5/MA20 排列）。
     * 强弱优先级（结合历史经验）：
     *   上证↑+科创↑ 最强共振 → 上证↑+科创震荡 权重搭台 → 科创↑+上证↓/震荡 题材结构性 → 双弱防御
     * 深成/创业板作为辅助印证。
     */
    private fun indexAnalysisText(series: List<Pair<String, List<DailySnapshotEntity>>>): String {
        fun pctN(snaps: List<DailySnapshotEntity>, n: Int): Double? {
            if (snaps.size <= n) return null
            val a = snaps[snaps.size - 1 - n].close
            val b = snaps.last().close
            if (a <= 0) return null
            return (b / a - 1) * 100
        }
        fun maP(snaps: List<DailySnapshotEntity>, p: Int): Double? {
            if (snaps.size < p) return null
            return snaps.takeLast(p).map { it.close }.average()
        }
        fun stateOf(snaps: List<DailySnapshotEntity>): String {
            val p5 = pctN(snaps, 5) ?: return "数据不足"
            val m5 = maP(snaps, 5)
            val m20 = maP(snaps, 20)
            val maUp = m5 != null && m20 != null && m5 > m20
            return when {
                p5 > 0.8 && maUp -> "强势"
                p5 < -0.8 && !maUp -> "弱势"
                p5 > 1.5 -> "强势"
                p5 < -1.5 -> "弱势"
                else -> "震荡"
            }
        }
        fun line(label: String, snaps: List<DailySnapshotEntity>): String {
            val p5 = pctN(snaps, 5)
            val p10 = pctN(snaps, 10)
            val s5 = if (p5 != null && p5 >= 0) "+" else ""
            val s10 = if (p10 != null && p10 >= 0) "+" else ""
            return "$label ${stateOf(snaps)} · 5日${s5}${"%.2f".format(p5 ?: 0.0)}% · 10日${s10}${"%.2f".format(p10 ?: 0.0)}%"
        }
        fun byLabel(label: String): List<DailySnapshotEntity>? = series.firstOrNull { it.first == label }?.second

        val sb = StringBuilder()
        for ((label, snaps) in series) {
            sb.appendLine(line(label, snaps))
        }
        // 主判据：上证 × 科创50
        val sh = byLabel("上证指数")
        val kc = byLabel("科创50")
        val sz = byLabel("深证成指")
        val cy = byLabel("创业板指")
        val shUp = sh?.let { pctN(it, 5) ?: 0.0 } ?: 0.0
        val kcUp = kc?.let { pctN(it, 5) ?: 0.0 } ?: 0.0
        val szUp = sz?.let { pctN(it, 5) ?: 0.0 } ?: 0.0
        val cyUp = cy?.let { pctN(it, 5) ?: 0.0 } ?: 0.0
        val shS = stateOf(sh ?: emptyList())
        val kcS = stateOf(kc ?: emptyList())
        val verdict: String = when {
            shUp > 0.8 && kcUp > 0.8 ->
                "共振强势（上证+科创同涨）：历史经验最利于做多，量能配合时普涨概率大。可提高仓位至 6-8 成，围绕强势板块低吸龙头，避免盘中追高。"
            shUp > 0.8 && kcS == "震荡" ->
                "权重搭台、科创休整：指数稳但缺赚钱效应，适合精选低吸而非追涨，仓位 5-6 成。若深成/创业板同步走强可视为共振确认。"
            kcUp > 0.8 && shUp <= 0.8 ->
                "题材结构行情（科创强、上证弱/震荡）：科技成长活跃但指数不稳，以快进快出为主，仓位 3-5 成，严守止损。"
            shUp <= 0.8 && kcUp <= 0.8 && shS != "弱势" ->
                "弱势整理/存量博弈：控制仓位（3 成内），只做确定性高的强势股，等待上证重新站上 MA20。"
            else ->
                "防御状态（指数偏弱）：历史经验宜降低仓位（0-2 成）或空仓等待企稳信号；反弹需站稳 MA5 后再参与。"
        }
        sb.append("结论：").append(verdict)
        val _sz = szUp
        val _cy = cyUp
        sb.append("（深成5日${if (_sz >= 0) "+" else ""}${"%.2f".format(_sz)}%，创业板5日${if (_cy >= 0) "+" else ""}${"%.2f".format(_cy)}% 佐证）")
        return sb.toString()
    }

    /** 扫描结果按最终排序落盘，下次进「扫描股票池」直接铺出来（用户口径：默认显示上次缓存）。 */
    private fun saveScanCache(hits: List<ScanHit>) {
        runCatching {
            val arr = JSONArray()
            for (h in hits) {
                // 2026-11-23：连带存 BB/OBV，供开关切换后重绘
                val _asc = h.candles.sortedBy { it.date }
                val (bbP, obvA, obvU, bbT, obvT) = calcBbObv(_asc)
                arr.put(JSONObject()
                    .put("code", h.code)
                    .put("name", h.name)
                    .put("tag", h.tag)
                    .put("state", h.stateLabel ?: "")
                    .put("bull", h.bull)
                    .put("score", h.score())
                    .put("asof_date", h.candles.maxOfOrNull { it.date } ?: "")
                    .put("bb_pct", bbP ?: JSONObject.NULL)
                    .put("obv_above", obvA ?: JSONObject.NULL)
                    .put("obv_up", obvU ?: JSONObject.NULL)
                    // 2026-12-25：收敛显示依赖 bb_turn/obv_turn，必须随缓存落盘
                    .put("bb_turn", bbT)
                    .put("obv_turn", obvT))
            }
            val stamp = java.text.SimpleDateFormat(
                "yyyy-MM-dd HH:mm", java.util.Locale.CHINA
            ).format(java.util.Date())
            scanCacheFile().writeText(
                JSONObject().put("as_of", stamp).put("hits", arr).toString()
            )
        }
    }

    private fun restoreScanCache() {
        val appCtx = requireContext().applicationContext
        lifecycleScope.launch(Dispatchers.IO) {
            refreshAmbushTop10(appCtx)
            // 2026-11-12：缓存日期之外再校验本机日线日期。
            // 旧逻辑只看 as_of 是不是今天 → 「今天早些时候扫过 + 日线停在昨天」会一直铺旧结果。
            val fresh = com.chin.stockanalysis.strategy.data.DataFreshness.check(appCtx)
            val text = runCatching { scanCacheFile().readText() }.getOrNull()
            if (text == null) {
                withContext(Dispatchers.Main) {
                    if (isAdded) status("${fresh.label} · 暂无扫描缓存，点最上方「扫」开始")
                }
                return@launch
            }
            val o = runCatching { JSONObject(text) }.getOrNull() ?: return@launch
            val arr = o.optJSONArray("hits") ?: return@launch
            val stamp = o.optString("as_of", "")
            val cached = ArrayList<JSONObject>()
            for (i in 0 until arr.length()) arr.optJSONObject(i)?.let { cached.add(it) }
            withContext(Dispatchers.Main) {
                if (!isAdded) return@withContext
                val box = scanListBox ?: return@withContext
                if (box.childCount > 0) return@withContext    // 已有本轮结果，不覆盖
                if (cached.isEmpty()) {
                    status("暂无上次扫描缓存，点最上方「扫」开始扫描")
                    return@withContext
                }
                // 2026-11-12：双闸门 = 缓存非今日 OR 本机日线落后于最近交易日。
                // 旧逻辑先铺旧 tag/state/score 再判重扫 → 用户第一眼就是「保利发展绿翻红排第一」，
                // 即使后台随后重扫也已造成误导。现在需要重扫就完全不展示旧行。
                val today = java.text.SimpleDateFormat("yyyy-MM-dd", java.util.Locale.CHINA)
                    .format(java.util.Date())
                val cacheDate = stamp.take(10)
                val needRescan = cacheDate != today || !fresh.fresh ||
                    cached.any { !it.has("bb_turn") || !it.has("obv_turn") }
                if (needRescan) {
                    box.removeAllViews()
                    val why = when {
                        cacheDate != today && !fresh.fresh -> "缓存来自 $stamp（非今日）且 ${fresh.label}"
                        cacheDate != today -> "缓存来自 $stamp（非今日）"
                        else -> fresh.label
                    }
                    status("⚠️ $why，正在按最新日线重新扫描…（不展示旧状态）")
                    scanPoolsAndUpdateTrends()
                    return@withContext
                }
                for (c in cached) {
                    val asofDate = c.optString("asof_date").ifBlank { "—" }
                    addScanRow(
                        code = c.optString("code"),
                        name = c.optString("name"),
                        en = "",
                        tag = c.optString("tag"),
                        stateLabel = c.optString("state").ifBlank { null },
                        stateBull = c.optBoolean("bull"),
                        jumpable = false,
                        score = c.optInt("score"),
                        extra = "数据 $asofDate",
                        bbPct = if (c.isNull("bb_pct")) null else c.optDouble("bb_pct"),
                        obvAbove = if (c.isNull("obv_above")) null else c.optBoolean("obv_above"),
                        obvUp = if (c.isNull("obv_up")) null else c.optBoolean("obv_up"),
                        bbTurn = c.optInt("bb_turn", 0),
                        obvTurn = c.optInt("obv_turn", 0)
                    )
                }
                status("已载入上次扫描（收敛后 ${box.childCount} 只 / 缓存 ${cached.size} 只）· $stamp · 点「扫描」重算")
            }
        }
    }

    override fun onDestroyView() {
        webView?.removeAllViews()
        webView?.destroy()
        webView = null
        super.onDestroyView()
    }
}
