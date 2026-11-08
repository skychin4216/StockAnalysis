package com.chin.stockanalysis.strategy.trade

import android.graphics.Color
import android.os.Bundle
import android.text.InputType
import android.util.Log
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

/**
 * 工作台「🧪 因子」页（mode 11）—— 2026-10-28，对齐 exe「🧪 因子」。
 *
 * ## 为什么手机版不是 PC 那套
 * PC「🧪 因子」= **158 个 Alpha158 因子的 IC/ICIR 体检 + LightGBM 排序回测**，需要
 * 150~700 只票 × 8 年面板 + lightgbm，手机端算不动、也没必要重复算（结论应沉淀到
 * `backtest_params.json` 由 PC 拟合）。所以手机端做的是**它最有价值的那一小块**：
 * **单票因子画像** —— 对一只票，用本机日线算 12 个核心因子的当前值，并给出该值在
 * 近 250 日里的**历史分位**，直接回答「这只票现在在哪些维度上极端」。
 *
 * 用途：选股清单里挑票时先看一眼——动量分位 95 的别追、反转分位 5 的才叫超跌、
 * 量比分位 90+ 说明资金已经进场。
 */
class FactorInsightFragment : Fragment() {

    private var p = QuantUiKit.DARK
    private lateinit var rootScroll: ScrollView
    private lateinit var inner: LinearLayout
    private lateinit var codeEdt: EditText
    private lateinit var statusTv: TextView
    private lateinit var statsTv: TextView
    private lateinit var tableHost: LinearLayout

    // 2026-10-29：全池打分结果缓存 —— 切页回来不重复扫 700 只（1 小时内复用）
    private var uniCache: List<UniRow>? = null
    private var uniCacheAt = 0L
    // 2026-11-05：扫描进度（边扫边出表用）
    private var uniTotal = 0
    /** 盘缓存的数据日期（首帧展示它，明确告诉用户"这是缓存，正在刷新"）。 */
    private var uniCacheDate = ""

    // 2026-10-30 用户口径：全池综合打分表加「仅主板」开关，且**默认打开**
    // （排除创业板 sz300/sz301、科创板 sh688、北交所 bj）。缓存里存全量，切换只重渲染。
    // 2026-10-30 二次：开关移到输入行、紧贴 ↩︎ 右侧（输入框相应缩短），不再单独占一行。
    private var onlyMain = true
    private lateinit var mbSwitch: Switch

    // 2026-10-31 用户口径：顶部控制区对齐 ETF 页两行版式
    //   行1：仅主板 | 时间 | spacer | 刷新
    //   行2：📊持仓成分 | 🌐全池打分 | spacer | 🔍搜索（点它才展开输入行）
    private var mode = 1                     // 0=持仓成分，1=全池打分（默认）
    private var holdOnly = false             // 持仓成分：只显示当前实仓票
    private var holdCodes: Set<String> = emptySet()
    private lateinit var ctrlDateTv: TextView
    private lateinit var searchBar: LinearLayout
    private lateinit var tabViews: List<TextView>
    private var uniQuery = ""                // 全池表过滤词（搜索用）

    /** 因子定义：名称、取数 lambda、白话解释。 */
    private data class F(val name: String, val fmt: String, val hint: String)

/**
 * 2026-10-28：因子计算结果包 —— 除因子明细外，带上「基本行情」行需要的字段
 * （名称/代码/现价/MA5/MA10/MA60/股息率/是否周期股）。
 */
private data class FactorPack(
    val code: String,
    val name: String,
    val price: Double,
    val ma5: Double,
    val ma10: Double,
    val ma60: Double,
    val sector: String?,      // 股息池板块；null = 不在池内
    val yieldPct: Double?,    // 股息率%
    val rows: List<Triple<F, Double, Double>>
)

    private val defs = listOf(
        F("动量5", "%.2f%%", "近5日涨幅；>+8% 短线已热，注意回撤"),
        F("动量20", "%.2f%%", "近20日涨幅；趋势票核心，>+15% 属强势"),
        F("动量60", "%.2f%%", "近60日涨幅；>+30% 已走完主升，追高危险"),
        F("反转20", "%.2f%%", "= -(动量20)；分位极低=超跌，适合低吸而非追涨"),
        F("波动20", "%.2f%%", "近20日收益标准差；高波动=做T空间大但止损要更紧"),
        F("量比5/20", "%.2f", "5日均量/20日均量；>1.5 放量（资金进场或出货）"),
        F("RSI6", "%.1f", "<20 超卖 / >80 超买，低吸信号常用"),
        F("MA20乖离", "%.2f%%", "现价/MA20-1；<-5% 偏离均线过远易反抽"),
        F("距60日高", "%.2f%%", "负值=离60日高点还有多远；≈0 就是新高"),
        F("距250日高", "%.2f%%", "年内位置；>-5% 属年内高位"),
        F("振幅20", "%.2f%%", "近20日振幅中位数；做T区间宽度参考"),
        F("换手均值", "%.2f%%", "近20日换手率均值（有数据才算）")
    )

    override fun onCreateView(
        inflater: android.view.LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        // 2026-10-29：被「股票详情页」内嵌时（传入代码）—— 透明背景、隐藏输入行，只出因子结果。
        // 内嵌场景必须换 LIGHT 调色板：DARK 的文字是 #E0E0E0、单元格 #171E28，放到浅色详情页
        // 白卡片上会变成「深色块 + 近白字」，与整页割裂且状态行几乎看不清。
        val preset = arguments?.getString(ARG_CODE).orEmpty()
        val embedded = preset.isNotBlank()
        p = if (embedded) QuantUiKit.LIGHT else QuantUiKit.DARK
        // ═══════════════════════════════════════════════════════════════════════
        // 2026-11-05 三次返工（用户口径：**照「指标」页实现**）——
        //   「指标」页（TechIndicatorQuantFragment）结构逐层是：
        //      root(LinearLayout MATCH×MATCH, 不透明底色)
        //        └ ScrollView(MATCH×MATCH, 不设 fillViewport)
        //            └ column(WRAP)：configBox(控制条 + 状态行 + 说明) + bodyBox(结果表)
        //   它切页时不闪，因为**根 View 是整屏不透明容器**，控制条永远贴顶，
        //   也不存在「先铺占位行、再被真表替换」的两段式。
        //   因子页原来是「直接把 ScrollView 当根返回 + 先塞 ⏳ 占位」，切页瞬间会看到
        //   「屏幕中间只剩一行 仅主板/日期/刷新」的中间态。现改成与指标页同构。
        // ═══════════════════════════════════════════════════════════════════════
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(if (embedded) Color.TRANSPARENT else Color.parseColor(p.bg))
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT
            )
        }
        rootScroll = ScrollView(ctx).apply { isFillViewport = false }
        // configBox = 控制条 + 状态行（对应指标页的 configBox）
        inner = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            if (embedded) setPadding(0, 0, 0, 0) else setPadding(dp(10), dp(6), dp(10), dp(4))
        }
        val column = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        column.addView(inner, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ))
        rootScroll.addView(column, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ))
        root.addView(rootScroll, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.MATCH_PARENT
        ))

        codeEdt = com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
            .searchEditText(ctx, "代码/名称/拼音 · 模糊搜索", 13f).apply {
            inputType = InputType.TYPE_CLASS_TEXT
            // 2026-10-30 用户口径：输入框缩短，给右侧「↩︎ + 仅主板」腾位置
            // 2026-11-06：颜色改由公共构造器统一 —— 原裸 EditText 在黑底上继承黑字，完全看不清
            layoutParams = LinearLayout.LayoutParams(dp(128), ViewGroup.LayoutParams.WRAP_CONTENT)
        }
        if (!embedded) buildTopBars(ctx)

        statusTv = TextView(ctx).apply {
            textSize = 10.5f
            setTextColor(Color.parseColor(p.subText))
            setPadding(0, dp(2), 0, dp(6))
        }
        inner.addView(statusTv)

        // 2026-10-30 用户需求：因子页「打分达到多少算买入」的分桶成功率
        statsTv = TextView(ctx).apply {
            text = "打分成功率：统计中…"
            textSize = 10.5f
            setTextColor(Color.parseColor(p.tip))
            setLineSpacing(dp(2).toFloat(), 1f)
            setPadding(0, 0, 0, dp(4))
        }
        inner.addView(statsTv)

        // 2026-10-30：「仅主板」开关已并入上方输入行（↩︎ 右侧），不再单独占一行。
        // tableHost（= 指标页的 bodyBox）挂在 column 里，和控制条分区，互不挤压。
        tableHost = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            if (!embedded) setPadding(dp(10), 0, dp(10), dp(10))
        }
        column.addView(tableHost, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ))
        // 2026-11-05 三改：**不再铺整块占位骨架**（那正是「中间一行刷新」的来源）。
        // 与指标页一致 —— 状态只写在状态行，表格区由 renderUniverse() 一次性填。
        tableHost.addView(QuantUiKit.note(
            ctx, p, "全池扫描中…（本机 daily_snapshot 离线计算，约 2~5 秒；有盘缓存则先出上次结果）",
            textSize = 10.5f, colorHex = p.subText
        ))

        if (!embedded) {
            inner.addView(QuantUiKit.note(
                ctx, p,
                "口径：全部用本机日线（daily_snapshot）离线计算，分位=当前值在近 250 日同类值中的百分位。" +
                    "分位 ≥80 标红、≤20 标绿：极端值才是信息，中间值不必看。" +
                    "下方综合打分表默认「仅主板」（排除科创/创业/北交所），关掉开关看全池。",
                textSize = 10f, colorHex = p.tip
            ))
        }

        statusTv.text = "全池扫描中…（切「🧪单票因子」+ 🔍搜索 可看单票画像）"
        // 2026-10-29：支持被「股票详情页」内嵌 —— 传入代码即自动出结果（无需再点「查看因子」）。
        // 注意 calc() 走 viewLifecycleOwner，必须等 onCreateView 返回后才能调，故 post 到消息队列。
        if (embedded) {
            codeEdt.setText(preset)
            codeEdt.isEnabled = false        // 内嵌场景固定标的，避免误改
            if (arguments?.getBoolean(ARG_AUTO, true) != false) {
                rootScroll.post { if (isAdded && view != null) calc() }
            }
        } else {
            // 2026-11-05 用户反馈「刚打开还有问题，过一会才正常」—— 根因不是布局，而是**每次都全池重扫**：
            // AmbushFragment.select() 切页时会 remove 旧 Fragment 再新建本页，`uniCache`（内存）随实例丢失，
            // 于是每次进页都要扫 700 只（2~5s，机型慢更久），期间只有占位行。
            // 抄底页之所以"正常"，是因为它**先读盘缓存**（dip_universe_cache.json）秒出。
            // 这里照抄同一范式：先读上次落盘结果秒出 → 再后台重扫刷新（quiet，不覆盖已显示的表格）。
            rootScroll.post {
                if (!isAdded || view == null) return@post
                val cached = readUniCache()
                if (cached != null && cached.isNotEmpty()) {
                    uniCache = cached
                    uniCacheAt = System.currentTimeMillis()
                    renderUniverse(cached)
                    // 明确标注这是缓存 + 正在刷新，避免用户把"昨天的收盘价"当成算错
                    statusTv.text = "缓存 " + uniCacheDate.ifBlank { "上次" } + "·后台刷新中… ｜ " + statusTv.text
                    scanUniverse(quiet = true)
                } else {
                    scanUniverse()
                }
            }
        }
        return root
    }

    // ═══════════════════════════════════════════════════════════
    // 顶部控制区（2026-10-31 用户口径：参考 ETF 页重建）
    //   行1：仅主板 | 时间 | spacer | 刷新
    //   行2：🧪单票因子 | 📊全池打分 | spacer | 🔍搜索
    //   行3（默认隐藏）：代码/名称输入 + ↩︎
    // ═══════════════════════════════════════════════════════════

    private fun buildTopBars(ctx: android.content.Context) {
        // ── 行1：仅主板 | 日期 | spacer | 刷新 ──
        // 2026-11-05 用户口径：**逐行照抄 ETF 页（EtfHoldingsFragment）的手写控制条，不再调用
        // QuantUiKit.topBar**。ETF 页不出问题的真正原因不是"长得对"，而是它压根没用公共 topBar：
        // topBar 返回的 root 自带 layoutParams（MATCH_PARENT×WRAP 之外的语义），在
        // ScrollView(isFillViewport=true) 的测量里会被量成整页高（实测 h≈1599px），
        // 把下面的 tab 行 / 表格全挤成 0 高 —— 只抄外观、却仍调 topBar 就会复现该 bug。
        // 结论已写进 .codebuddy/skills/apk-ui-style/SKILL.md「照抄 ETF 页」一节。
        val ctrl = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, dp(6))
        }
        mbSwitch = Switch(ctx).apply {
            text = "仅主板"; textSize = 11f; isChecked = onlyMain
            // 2026-11-08：p.subText(#8A8F98) 在黑底上偏暗，统一提到 #E0E0E0
            setTextColor(Color.parseColor("#E0E0E0"))
            setOnCheckedChangeListener { _, c -> onlyMain = c; uniCache?.let { renderUniverse(it) } }
        }
        ctrl.addView(mbSwitch)
        ctrlDateTv = TextView(ctx).apply {
            text = todayLabel(); textSize = 11f
            setTextColor(Color.parseColor(p.subText))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { leftMargin = dp(8) }
        }
        ctrl.addView(ctrlDateTv)
        // 2026-11-08：板块位置胶囊（默认关；开=打分 + 加减分后重排 + 名称后加档位标记）
        // 2026-11-08 二次：去掉 🧭 图标，关闭态改透明 + 淡边框
        ctrl.addView(QuantUiKit.pillToggle(
            ctx, "板块位置", com.chin.stockanalysis.strategy.gate.BoardPosGate.on(ctx),
            offBg = "clear"
        ) { on ->
            com.chin.stockanalysis.strategy.gate.BoardPosGate.setOn(ctx, on)
            uniCache?.let { renderUniverse(it) }
        })
        ctrl.addView(View(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        })
        ctrl.addView(TextView(ctx).apply {
            text = "刷新"; textSize = 13f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
            setPadding(dp(14), dp(3), dp(14), dp(3)); isClickable = true
            background = android.graphics.drawable.GradientDrawable().apply {
                setColor(Color.parseColor("#1565C0")); cornerRadius = dp(8).toFloat()
            }
            setOnClickListener {
                if (mode == 1) { uniCache = null; scanUniverse() } else calc()
            }
        })
        inner.addView(ctrl, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ))

        // ── 行2：持仓成分 | 全池打分 | 搜索（2026-11-01 统一为 ETF 页口径）──
        // 用户口径：去掉「单票因子」入口；默认就是全池打分。
        //   持仓成分 = 只把**当前实仓**在打分表里的行显示出来（打分口径与全池一致）
        //   全池打分 = 全样本扫描
        val tabRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, dp(6))
        }
        tabViews = listOf(
            makeTab(ctx, "📊持仓成分") { setMode(0) },
            makeTab(ctx, "🌐全池打分") { setMode(1) }
        )
        tabViews.forEachIndexed { i, tv ->
            tv.layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { if (i > 0) leftMargin = dp(6) }
            tabRow.addView(tv)
        }
        tabRow.addView(View(ctx), LinearLayout.LayoutParams(0, 1, 1f))
        tabRow.addView(pill(ctx, "🔍搜索", "#37474F", 14, 10, 6, 12f) { toggleSearch() })
        inner.addView(tabRow)
        updateTabs()

        // ── 行3：搜索条（默认隐藏）：与 ETF 页逐字一致的统一搜索框 ──
        searchBar = com.chin.stockanalysis.strategy.trade.ui.QuantUiKit.wrapSearchBar(
            ctx, codeEdt,
            onSubmit = { submitSearch() }
        )
        inner.addView(searchBar)
    }

    /** 胶囊按钮（刷新 / 搜索），只包住文字。 */
    private fun pill(
        ctx: android.content.Context, text: String, color: String,
        radius: Int, padH: Int, padV: Int, textSize: Float, onClick: () -> Unit
    ): TextView = TextView(ctx).apply {
        this.text = text; this.textSize = textSize
        setTextColor(Color.WHITE); gravity = Gravity.CENTER
        setPadding(dp(padH), dp(padV), dp(padH), dp(padV)); isClickable = true
        background = android.graphics.drawable.GradientDrawable().apply {
            setColor(Color.parseColor(color)); cornerRadius = dp(radius).toFloat()
        }
        setOnClickListener { onClick() }
    }

    /** 页签（单票因子 / 全池打分），选中态蓝底白字。 */
    private fun makeTab(ctx: android.content.Context, label: String, onClick: () -> Unit): TextView =
        TextView(ctx).apply {
            text = label; textSize = 12f; gravity = Gravity.CENTER
            setPadding(dp(10), dp(5), dp(10), dp(5)); isClickable = true
            setOnClickListener { onClick() }
        }

    private fun updateTabs() {
        if (!::tabViews.isInitialized) return
        tabViews.forEachIndexed { i, tv ->
            val sel = i == mode
            tv.background = android.graphics.drawable.GradientDrawable().apply {
                shape = android.graphics.drawable.GradientDrawable.RECTANGLE
                cornerRadius = dp(8).toFloat()
                setColor(Color.parseColor(if (sel) "#1565C0" else "#00000000"))
                if (!sel) setStroke(dp(1), Color.parseColor(if (p.dark) "#2A3542" else "#DDE3EA"))
            }
            tv.setTextColor(if (sel) Color.WHITE else Color.parseColor(p.subText))
        }
    }

    private fun setMode(m: Int) {
        mode = m
        holdOnly = (m == 0)
        updateTabs()
        searchBar.visibility = View.GONE
        mbSwitch.visibility = View.VISIBLE
        uniQuery = ""
        codeEdt.setText("")
        // 持仓成分：先取实仓代码，再走同一套全池扫描/缓存（打分口径不分叉）
        if (m == 0) loadHoldCodes { scanUniverse() } else scanUniverse()
    }

    /** 取当前实仓代码（带 sh/sz 前缀，与 UniRow.code 同格式）。 */
    private fun loadHoldCodes(onDone: () -> Unit = {}) {
        viewLifecycleOwner.lifecycleScope.launch {
            val s = withContext(Dispatchers.IO) {
                runCatching {
                    StockDatabase.getInstance(requireContext().applicationContext)
                        .realPositionDao().getAllActive().map { it.stockCode }.toSet()
                }.getOrDefault(emptySet())
            }
            holdCodes = s
            if (isAdded) onDone()
        }
    }

    private fun toggleSearch() {
        if (!::searchBar.isInitialized) return
        searchBar.visibility = if (searchBar.visibility == View.VISIBLE) View.GONE else View.VISIBLE
    }

    private fun submitSearch() {
        val raw = codeEdt.text.toString().trim()
        if (mode == 1) {
            uniQuery = raw
            uniCache?.let { renderUniverse(it) }
        } else {
            if (raw.isEmpty()) statusTv.text = "请输入代码/名称" else calc()
        }
    }

    private fun calc() {
        val raw = codeEdt.text.toString().trim()
        if (raw.isEmpty()) {
            // 2026-10-29 用户口径：不输代码 = 默认视图 → 回到全池综合打分三段表
            scanUniverse()
            return
        }
        statusTv.text = "正在解析 $raw …"
        viewLifecycleOwner.lifecycleScope.launch {
            try {
                // 2026-10-29 修：原来只认 6 位代码，输「兆易创新」会被当成代码去查日线
                // → 必然“本机无日线数据”。这里先做名称→代码解析（与股票详情页同一套 extractor）。
                val code = withContext(Dispatchers.IO) { resolveInput(raw) }
                if (code.isNullOrBlank()) {
                    statusTv.text = "无法识别「$raw」（可输 6 位代码 / sh|sz 前缀 / 股票名称）"
                    tableHost.removeAllViews()
                    return@launch
                }
                statusTv.text = "正在计算 $code …"
                val res = withContext(Dispatchers.IO) { compute(code) }
                if (res == null) {
                    statusTv.text = "$code 本机无日线数据（未同步该票）"
                    tableHost.removeAllViews()
                    return@launch
                }
                render(res)
            } catch (e: Exception) {
                Log.w(TAG, "因子计算失败: ${e.message}")
                statusTv.text = "计算失败：${e.message}"
            }
        }
    }

    /**
     * 输入归一化：6 位数字 → 补 sh/sz/bj 前缀；已是全码 → 原样；中文名 → 解析成代码。
     *
     * 解析两级：① `StockEntityExtractor`（名称 Trie / 内置映射，支持"兆易创新""兆易创新603986"）；
     * ② 兜底查本机 `stock_basics` 名称模糊匹配（Trie 未构建时也能命中）。
     */
    private suspend fun resolveInput(raw: String): String? {
        val direct = fullCode(raw)
        val looksCode = direct.length > 6 || (direct.length == 6 && direct.all { it.isDigit() })
        if (looksCode) return direct
        val resolved = try {
            com.chin.stockanalysis.ai.StockEntityExtractor.resolveSync(raw)
        } catch (e: Exception) {
            Log.w(TAG, "名称解析失败($raw): ${e.message}")
            null
        }
        if (!resolved.isNullOrBlank()) return fullCode(resolved)
        return try {
            val dao = StockDatabase.getInstance(requireContext()).stockBasicDao()
            dao.searchByName(raw).firstOrNull()?.let { fullCode(it.code) }
        } catch (e: Exception) {
            Log.w(TAG, "名称查库失败($raw): ${e.message}")
            null
        }
    }

    private fun fullCode(b: String): String {
        val s = b.lowercase()
        if (s.length > 6) return s
        if (s.length != 6 || !s.all { it.isDigit() }) return s
        return (if (s[0] in "56") "sh" else if (s[0] in "013") "sz" else "bj") + s
    }

    /** 返回因子明细 + 基本行情字段（名称/现价/MA/股息率/周期），数据不足返回 null。 */
    private suspend fun compute(code: String): FactorPack? {
        val dao = StockDatabase.getInstance(requireContext()).dailySnapshotDao()
        val bars = dao.getByCode(code, 420).sortedBy { it.date }
        val out = factorRows(bars) ?: return null
        val c = bars.map { it.close.toDouble() }
        val price = c.last()
        val stockName = bars.lastOrNull()?.name?.ifBlank { code } ?: code
        val sector = try { com.chin.stockanalysis.strategy.data.DividendScanner.sectorOf(code) } catch (e: Exception) { null }
        val yld = try {
            com.chin.stockanalysis.strategy.data.DividendScanner.yieldOf(requireContext(), code, price)
        } catch (e: Exception) { null }
        return FactorPack(
            code = code, name = stockName, price = price,
            ma5 = ma(c, 5).lastOrNull() ?: Double.NaN,
            ma10 = ma(c, 10).lastOrNull() ?: Double.NaN,
            ma60 = ma(c, 60).lastOrNull() ?: Double.NaN,
            sector = sector, yieldPct = yld, rows = out
        )
    }

    /**
     * bars → 12 因子（当前值 + 近 250 日分位）。数据不足（<80 根）或无有效因子返回 null。
     *
     * 2026-10-29 抽出：单票画像 [compute] 与全池扫描 [scanUniverse] 共用同一套因子/分位口径，
     * 避免「单票页」和「全池页」各算一套导致打分对不上。
     */
    private fun factorRows(bars: List<DailySnapshotEntity>): List<Triple<F, Double, Double>>? {
        if (bars.size < 80) return null
        val c = bars.map { it.close.toDouble() }
        val h = bars.map { it.high.toDouble() }
        val l = bars.map { it.low.toDouble() }
        val v = bars.map { it.volume.toDouble() }
        val turns = bars.map { it.turnoverRate }

        // 每个因子：先算「全序列」，再取最后一个做当前值 + 近250日分位
        val series = LinkedHashMap<String, List<Double>>()
        series["动量5"] = mom(c, 5)
        series["动量20"] = mom(c, 20)
        series["动量60"] = mom(c, 60)
        series["反转20"] = mom(c, 20).map { -it }
        series["波动20"] = volatility(c, 20)
        series["量比5/20"] = volRatio(v)
        series["RSI6"] = rsi(c, 6)
        series["MA20乖离"] = maDev(c, 20)
        series["距60日高"] = distHigh(c, h, 60)
        series["距250日高"] = distHigh(c, h, 250)
        series["振幅20"] = amp20(h, l, c)
        series["换手均值"] = ma(turns.map { it.toDouble() }, 20)

        val out = ArrayList<Triple<F, Double, Double>>()
        for (f in defs) {
            val s = series[f.name] ?: continue
            val cur = s.lastOrNull() ?: continue
            if (cur.isNaN()) continue
            val win = s.takeLast(250).filter { !it.isNaN() }
            if (win.size < 30) continue
            val le = win.count { it <= cur }
            out.add(Triple(f, cur, le * 100.0 / win.size))
        }
        if (out.isEmpty()) return null
        return out
    }

    // ═══════════════ 全池扫描：综合打分三段表（2026-10-29 用户需求）═══════════════

    /** 全池打分的一行。 */
    private data class UniRow(
        val code: String, val name: String, val price: Double,
        val mom20: Double, val dist60: Double, val amp20v: Double, val score: Int
    )

    /**
     * 扫描本机日线全样本（daily_snapshot），对每只票算 12 因子并累加**综合打分**
     * （每因子 -1/0/+1，范围 -12~+12），结果按综合打分 >0 / =0 / <0 分三段渲染，段间加分隔行。
     *
     * 股票池：优先 `filesDir/kline_universe.txt`（PC 从 kline_store 714 只导出的全样本清单，
     * 与 PC 选股同一宇宙），没有该文件时退回「最新交易日有日线的全部票」。
     * 触发：进页自动跑一次；用户在搜索框输入代码后走 [calc] 单票画像（不冲突）。
     */
    private fun scanUniverse(quiet: Boolean = false) {
        val cached = uniCache
        if (!quiet && cached != null && System.currentTimeMillis() - uniCacheAt < 3600_000L) {
            renderUniverse(cached)      // 1 小时内复用，避免每次切页都扫 700 只
            return
        }
        val appCtx = requireContext().applicationContext
        // quiet = 已经用盘缓存把表格画出来了，这时不要去改状态行/打断用户阅读
        if (!quiet) statusTv.text = "全池扫描中…（本机日线全样本）"
        viewLifecycleOwner.lifecycleScope.launch {
            val res = withContext(Dispatchers.IO) {
                try {
                    val dao = StockDatabase.getInstance(appCtx).dailySnapshotDao()
                    // 取本机 daily_snapshot 全部有数据的代码（等价于 PC 推的 kline_universe.txt 全样本宇宙）。
                    // 不依赖「最新一个交易日」的单日代码表——非交易日 / 部分同步时单日可能只有 1 只，
                    // 会误报「扫到 1 只代码但日线不足」。kline_universe.txt 若存在且更大则优先用它。
                    var codes = dao.getAllCodes().toMutableList()
                    runCatching {
                        val f = java.io.File(appCtx.filesDir, "kline_universe.txt")
                        if (f.exists()) {
                            val list = f.readLines().map { it.trim() }.filter { it.isNotBlank() }
                            if (list.size > codes.size) codes = list.toMutableList()
                        }
                    }
                    if (codes.isEmpty()) return@withContext null
                    val total = codes.size
                    uniTotal = total
                    val out = ArrayList<UniRow>()
                    var i = 0
                    for (raw in codes) {
                        i++
                        val code = fullCode(raw)
                        val bars = runCatching { dao.getByCode(code, 320) }.getOrDefault(emptyList())
                            .sortedBy { it.date }
                        val rows = factorRows(bars)
                        if (rows != null) {
                            var sc = 0
                            for ((f, _, pct) in rows) sc += judge(f, pct).first
                            val cl = bars.map { it.close.toDouble() }
                            val hi = bars.map { it.high.toDouble() }
                            val lo = bars.map { it.low.toDouble() }
                            out.add(
                                UniRow(
                                    code = code,
                                    name = bars.lastOrNull()?.name?.ifBlank { code } ?: code,
                                    price = cl.lastOrNull() ?: 0.0,
                                    mom20 = lastOr0(mom(cl, 20)),
                                    dist60 = lastOr0(distHigh(cl, hi, 60)),
                                    amp20v = lastOr0(amp20(hi, lo, cl)),
                                    score = sc
                                )
                            )
                        }
                        // 2026-11-05：**边扫边出表** —— 每 80 只把已有结果先渲染一次。
                        // 原来只在全部扫完才 removeAllViews 替换占位，首屏要空等 2~5s（慢机更久），
                        // 用户看到的就是"刚打开有问题、过一会才正常"。现在 0.3~1s 内就有内容，
                        // 之后每轮在原有表格上递增（partial=true 不写台账、不改统计）。
                        if (i % 80 == 0) {
                            if (!quiet) {
                                val snap = out.toList()
                                val p2 = i
                                withContext(Dispatchers.Main) {
                                    if (isAdded) renderUniverse(snap, partial = true, scanned = p2)
                                }
                            }
                        }
                    }
                    out
                } catch (e: Exception) {
                    Log.w("FactorInsight", "全池扫描失败: ${e.message}")
                    null
                }
            }
            if (!isAdded) return@launch
            if (res == null) {
                if (!quiet) {
                    // 2026-11-05：以前这里只改状态行就 return，占位那句「⏳ 正在扫描全池日线…」会**永远留着**，
                    // 看起来像卡死。现在把占位替换成明确的失败原因。
                    statusTv.text = "全池扫描失败：本机没有可用日线"
                    tableHost.removeAllViews()
                    tableHost.addView(
                        QuantUiKit.note(
                            requireContext(), p,
                            "⚠ 取不到本机日线数据（daily_snapshot 为空）。\n" +
                                "请先在「数据同步」里同步一次日线，或等 PC 端把 kline_universe.txt + 日线种子推到手机。",
                            textSize = 11f, colorHex = p.bad
                        )
                    )
                }
                return@launch
            }
            if (res.isEmpty()) {
                if (!quiet) {
                    statusTv.text = "扫描完成，但没有一只票满足条件"
                    tableHost.removeAllViews()
                    tableHost.addView(
                        QuantUiKit.note(
                            requireContext(), p,
                            "⚠ 扫到 $uniTotal 只代码，但每只的日线都少于 80 根（因子/分位算不出来）。\n" +
                                "先把日线同步完整再看（或关掉「仅主板」看全池）。",
                            textSize = 11f, colorHex = p.warn
                        )
                    )
                }
                return@launch
            }
            // 2026-11-05：留痕，排查"表是空的"时 logcat 里一眼能看到扫了多少 / 有效多少
            Log.i(TAG, "全池扫描完成: 代码 $uniTotal 只, 有效 ${res.size} 只, 盘缓存已更新")
            uniCache = res
            uniCacheAt = System.currentTimeMillis()
            renderUniverse(res)
            // 落盘：下次切页先读它秒出（抄底页 dip_universe_cache.json 同范式）
            if (res.isNotEmpty()) writeUniCache(res)
        }
    }

    // ── 全池扫描结果的盘缓存（2026-11-05）──
    // AmbushFragment 切页会销毁重建本页，内存 uniCache 不保留 → 必须落盘才能"秒出"。
    private fun uniCacheFile(): File = File(requireContext().applicationContext.filesDir, "factor_universe.json")

    /** 读盘缓存；没有/损坏返回 null。数据字段：code,name,price,mom20,dist60,amp20,score。 */
    private fun readUniCache(): List<UniRow>? {
        return try {
            val f = uniCacheFile()
            if (!f.exists() || f.length() < 20L) {
                null
            } else {
                val root = org.json.JSONObject(f.readText())
                uniCacheDate = root.optString("date")
                val rows = root.optJSONArray("rows")
                if (rows == null) {
                    null
                } else {
                    val out = ArrayList<UniRow>(rows.length())
                    for (i in 0 until rows.length()) {
                        val r = rows.optJSONArray(i) ?: continue
                        out.add(
                            UniRow(
                                code = r.optString(0),
                                name = r.optString(1),
                                price = r.optDouble(2, 0.0),
                                mom20 = r.optDouble(3, 0.0),
                                dist60 = r.optDouble(4, 0.0),
                                amp20v = r.optDouble(5, 0.0),
                                score = r.optInt(6, 0)
                            )
                        )
                    }
                    out
                }
            }
        } catch (e: Exception) {
            Log.w(TAG, "读因子缓存失败: ${e.message}")
            null
        }
    }

    /** 写盘缓存（IO 线程，失败静默）。 */
    private fun writeUniCache(rows: List<UniRow>) {
        val appCtx = context?.applicationContext ?: return
        val f = File(appCtx.filesDir, "factor_universe.json")
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            runCatching {
                val arr = org.json.JSONArray()
                for (r in rows) {
                    arr.put(
                        org.json.JSONArray()
                            .put(r.code).put(r.name).put(r.price).put(r.mom20)
                            .put(r.dist60).put(r.amp20v).put(r.score)
                    )
                }
                val root = org.json.JSONObject()
                    .put("date", java.time.LocalDate.now().toString())
                    .put("at", System.currentTimeMillis())
                    .put("rows", arr)
                f.writeText(root.toString())
            }.onFailure { Log.w(TAG, "写因子缓存失败: ${it.message}") }
        }
    }

    private fun lastOr0(s: List<Double>): Double = s.lastOrNull()?.takeIf { !it.isNaN() } ?: 0.0

    /** 主板口径（与全仓其它页一致）：排除创业板 sz300/sz301、科创板 sh688、北交所 bj。 */
    private fun isMainBoard(code: String): Boolean =
        !(code.startsWith("sz300") || code.startsWith("sz301") ||
            code.startsWith("sh688") || code.startsWith("bj"))

    /**
     * 三段渲染：>0 偏多 / =0 中性 / <0 回避；每段之间插一条分隔行（与高息页同版式）。
     *
     * @param partial 扫描过程中的中间态渲染（2026-11-05）：只画表、不写台账、不改统计，
     *                让首屏 0.3~1s 就有内容，而不是空等整池扫完。
     * @param scanned 已扫描的代码数（partial 时写进状态行）。
     */
    private fun renderUniverse(allRowsIn: List<UniRow>, partial: Boolean = false, scanned: Int = 0) {
        // 2026-11-01：持仓成分 = 只过滤展示，打分口径与全池完全一致（不做另一套算法）
        val allRows = if (holdOnly) allRowsIn.filter { holdCodes.contains(it.code) } else allRowsIn
        val ctx = requireContext()
        tableHost.removeAllViews()
        if (::mbSwitch.isInitialized) mbSwitch.visibility = View.VISIBLE
        // 2026-10-30：仅主板默认打开 → 只统计主板（沪 sh6 / 深 sz0、sz2），排除科创/创业/北交所。
        var all = if (onlyMain) allRows.filter { isMainBoard(it.code) } else allRows
        // 2026-10-31：搜索词（🔍搜索）只过滤展示，不影响缓存与统计口径
        if (uniQuery.isNotBlank()) {
            all = com.chin.stockanalysis.util.FuzzySearch.rank(uniQuery, all) {
                listOf(it.code, it.name)
            }
        }
        // 2026-11-08：板块位置开启时，排序键 = 打分 **+** 独立因子分（低位 +8 / 中位 −4 / 高位 −12），
        // 不再乘窄幅系数（用户 2026-11-08 定稿：乘系数不是有效手段）
        val gateOn = com.chin.stockanalysis.strategy.gate.BoardPosGate.on(ctx)
        fun sorted(list: List<UniRow>): List<UniRow> =
            if (gateOn) list.sortedByDescending {
                it.score + com.chin.stockanalysis.strategy.gate.BoardPosGate.bonusOf(ctx, it.code)
            } else list
        val pos = (if (gateOn) sorted(all.filter { it.score > 0 })
                   else all.filter { it.score > 0 }.sortedByDescending { it.score })
        val zero = all.filter { it.score == 0 }
        val neg = (if (gateOn) sorted(all.filter { it.score < 0 }).reversed()
                   else all.filter { it.score < 0 }.sortedBy { it.score })
        val scope = if (onlyMain) "仅主板 %d 只 ｜ 全池 %d 只" else "全池 %d 只"
        if (partial) {
            statusTv.text = "⏳ 扫描中… $scanned/$uniTotal 只 ｜ 有效 ${all.size} 只（表格会边扫边增长）"
        } else if (holdOnly && allRows.isEmpty()) {
            statusTv.text = "持仓成分为空：当前实仓没有落在已扫描样本里（先同步日线，或切「🌐全池打分」）"
        } else {
            val base = if (onlyMain) scope.format(all.size, allRows.size) else scope.format(allRows.size)
            val hold = if (holdOnly) " ｜ 持仓 %d 只".format(allRows.size) else ""
            // 带上「扫描了多少只」：排查"表是空的"时，一眼分清是没扫到还是被过滤/数据不足
            val scannedTxt = if (uniTotal > 0) "扫描 %d 只 ｜ ".format(uniTotal) else ""
            val gHint = com.chin.stockanalysis.strategy.gate.BoardPosGate.statusHint(ctx)
            statusTv.text = scannedTxt + base + hold +
                " ｜ >0：%d ｜ =0：%d ｜ <0：%d".format(pos.size, zero.size, neg.size) +
                (if (gHint.isNotBlank()) "\n$gHint" else "")
        }

        val cols = listOf("名称", "代码", "现价", "动量20", "距60高", "振幅20", "打分", "结论")
        val widths = intArrayOf(74, 60, 54, 54, 54, 54, 40, 66)
        val aligns = intArrayOf(
            Gravity.START, Gravity.START, Gravity.END, Gravity.END,
            Gravity.END, Gravity.END, Gravity.END, Gravity.START
        )

        fun verdict(s: Int): String = when {
            s >= 3 -> "偏多·可小仓"
            s >= 1 -> "中性偏多"
            s == 0 -> "观望"
            else -> "回避"
        }

        fun section(title: String, list: List<UniRow>) {
            // 2026-10-31 用户需求：整页卡片化（ETF 同款 #0E1116 卡片 + 10f 行）
            val card = cardView(title)
            tableHost.addView(card)
            if (list.isEmpty()) {
                card.addView(
                    QuantUiKit.note(ctx, p, "（本段 0 只）", colorHex = p.subText, textSize = 10.5f)
                )
                return
            }
            val cap = 40
            val t = QuantUiKit.table(ctx, p, cols, widths, card)
            for (r in list.take(cap)) {
                val sv = r.score
                t.addView(
                    QuantUiKit.row(
                        ctx, p,
                        listOf(
                            r.name + (if (com.chin.stockanalysis.strategy.gate.BoardPosGate.on(ctx))
                                com.chin.stockanalysis.strategy.gate.BoardPosGate.tagOf(ctx, r.code)
                            else ""),
                            r.code.takeLast(6), "%.2f".format(r.price),
                            "%.1f%%".format(r.mom20), "%.1f%%".format(r.dist60),
                            "%.1f%%".format(r.amp20v), sv.toString(), verdict(sv)
                        ),
                        widths, aligns = aligns,
                        colorOf = { idx, _ ->
                            when {
                                (idx == 6 || idx == 7) && sv > 0 -> Color.parseColor(p.ok)
                                (idx == 6 || idx == 7) && sv < 0 -> Color.parseColor(p.bad)
                                else -> null
                            }
                        }
                    )
                )
            }
            if (list.size > cap) {
                card.addView(
                    QuantUiKit.note(
                        ctx, p,
                        "… 同段还有 %d 只未列出（按打分排序取前 %d）".format(list.size - cap, cap),
                        colorHex = p.tip, textSize = 10f
                    )
                )
            }
        }

        section("✅ 综合打分 >0 ｜ 偏多（优先看）", pos)
        section("➖ 综合打分 =0 ｜ 中性（观望）", zero)
        section("⛔ 综合打分 <0 ｜ 回避（不追）", neg)

        // 中间态不写台账/不跑成功率统计，否则会把半截名单记进台账、并且反复查库
        if (!partial) syncLedger(all)
    }

    /**
     * 2026-10-30 用户需求：把「偏多」票（打分 ≥1）记进信号台账，按打分分桶统计
     * 5 日内最高点成功率 —— 回答「打分达到多少才算值得买入」。
     * 回避段（<0）不记，避免台账爆量；每日最多 200 只（按打分降序）。
     */
    private fun syncLedger(rows: List<UniRow>) {
        if (!isAdded) return
        val ctx = requireContext()
        val items = rows.filter { it.score >= 1 }
            .sortedByDescending { it.score }
            .take(200)
            .filter { it.price > 0 }
            .map {
                PickSignalLedger.Item(
                    code = it.code, name = it.name, entry = it.price,
                    score = it.score.toDouble(), tag = "短线"
                )
            }
        viewLifecycleOwner.lifecycleScope.launch {
            // 2026-11-05：统计失败不能把整页带崩（协程里抛异常会走默认 handler 直接闪退）
            runCatching {
                PickSignalLedger.syncAndReport(
                    ctx, PickSignalLedger.SRC_FACTOR, items, horizon = 5, tv = statsTv,
                    bands = PickSignalLedger.bands(listOf(8.0, 6.0, 4.0, 2.0)),
                    needScore = true, title = "因子打分成功率"
                )
            }.onFailure {
                Log.w(TAG, "打分成功率统计失败: ${it.message}")
                if (isAdded) statsTv.text = "打分成功率：统计失败（${it.message?.take(40)}）"
            }
        }
    }

    /**
     * 2026-10-31 用户需求：整页卡片化 —— 与 ETF 页（[EtfHoldingsFragment.fundCard]）同观感：
     * `#0E1116` 卡片 + 标题 13f `#FFB74D` + 10f 数据行。用于因子页各段与单票画像。
     */
    private fun cardView(title: String): LinearLayout {
        val ctx = requireContext()
        val card = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(8), dp(6), dp(8), dp(6))
            background = android.graphics.drawable.GradientDrawable().apply {
                setColor(Color.parseColor("#0E1116"))
                cornerRadius = dp(10).toFloat()
            }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(6); bottomMargin = dp(6) }
        }
        card.addView(TextView(ctx).apply {
            text = title
            textSize = 13f
            setTextColor(Color.parseColor("#FFB74D"))
            setPadding(0, 0, 0, dp(4))
        })
        return card
    }

    /** 分段分隔行（高息页同观感：细边框 + 高亮文字，不加 ▶/▼ 三角）。保留给未卡片化处。 */
    private fun dividerRow(text: String): View {
        val ctx = requireContext()
        return TextView(ctx).apply {
            this.text = text
            textSize = 10f
            setTextColor(Color.parseColor(p.warn))
            setPadding(dp(6), dp(4), dp(6), dp(4))
            background = android.graphics.drawable.GradientDrawable().apply {
                setColor(Color.parseColor(p.card))
                setStroke(1, Color.parseColor(p.warn))
            }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(8); bottomMargin = dp(2) }
        }
    }

    // ── 指标 ──
    private fun mom(c: List<Double>, n: Int): List<Double> =
        c.indices.map { i -> if (i < n || c[i - n] == 0.0) Double.NaN else (c[i] / c[i - n] - 1) * 100 }

    private fun volatility(c: List<Double>, n: Int): List<Double> {
        val rets = c.indices.map { i -> if (i == 0 || c[i - 1] == 0.0) 0.0 else c[i] / c[i - 1] - 1 }
        return c.indices.map { i ->
            if (i < n) Double.NaN else {
                val seg = rets.subList(i - n + 1, i + 1)
                val m = seg.average()
                Math.sqrt(seg.sumOf { (it - m) * (it - m) } / seg.size) * 100
            }
        }
    }

    private fun volRatio(v: List<Double>): List<Double> =
        v.indices.map { i ->
            if (i < 20) Double.NaN else {
                val a = v.subList(i - 4, i + 1).average()
                val b = v.subList(i - 19, i + 1).average()
                if (b <= 0) Double.NaN else a / b
            }
        }

    private fun rsi(c: List<Double>, n: Int): List<Double> {
        val out = MutableList(c.size) { Double.NaN }
        if (c.size <= n) return out
        var ag = 0.0
        var al = 0.0
        for (i in 1..n) {
            val d = c[i] - c[i - 1]
            if (d > 0) ag += d else al -= d
        }
        ag /= n
        al /= n
        out[n] = if (al == 0.0) 100.0 else 100 - 100 / (1 + ag / al)
        for (i in n + 1 until c.size) {
            val d = c[i] - c[i - 1]
            ag = (ag * (n - 1) + maxOf(0.0, d)) / n
            al = (al * (n - 1) + maxOf(0.0, -d)) / n
            out[i] = if (al == 0.0) 100.0 else 100 - 100 / (1 + ag / al)
        }
        return out
    }

    private fun ma(xs: List<Double>, n: Int): List<Double> =
        xs.indices.map { i -> if (i < n - 1) Double.NaN else xs.subList(i - n + 1, i + 1).average() }

    private fun maDev(c: List<Double>, n: Int): List<Double> {
        val m = ma(c, n)
        return c.indices.map { i ->
            if (m[i].isNaN() || m[i] == 0.0) Double.NaN else (c[i] / m[i] - 1) * 100
        }
    }

    private fun distHigh(c: List<Double>, h: List<Double>, n: Int): List<Double> =
        c.indices.map { i ->
            if (i < n) Double.NaN else {
                val hi = h.subList(i - n + 1, i + 1).max()
                if (hi <= 0) Double.NaN else (c[i] / hi - 1) * 100
            }
        }

    private fun amp20(h: List<Double>, l: List<Double>, c: List<Double>): List<Double> =
        c.indices.map { i ->
            if (i < 20) Double.NaN else {
                val amps = (i - 19..i).map { j -> if (c[j] > 0) (h[j] - l[j]) / c[j] * 100 else 0.0 }
                amps.sorted()[amps.size / 2]
            }
        }

    /**
     * 2026-10-28 用户口径重构：
     * ① 先两行基本行情（名称/代码/现价/MA5/MA10/MA60/高息(股息率)/周期），对齐「当日选股」表格式
     * ② 因子明细五列：因子 | 当前 | 分位 | 参数（原「读数」列改名）| 备注（单行，定性判读 + 打分）
     * ③ 末尾给综合打分与买入建议
     */
    private fun render(pack: FactorPack) {
        val ctx = requireContext()
        tableHost.removeAllViews()
        if (::mbSwitch.isInitialized) mbSwitch.visibility = View.GONE   // 单票画像不受「仅主板」影响
        val rows = pack.rows
        statusTv.text = "${pack.code} 因子画像（%d 个因子，分位=近250日百分位）".format(rows.size)

        // ── ① 基本行情（表头 + 一行数据）── 卡片化（2026-10-31）
        val headCols = listOf("名称", "代码", "现价", "MA5", "MA10", "MA60", "高息", "周期")
        val headW = intArrayOf(52, 52, 50, 44, 44, 44, 50, 58)
        val c1 = cardView("📊 基本行情")
        tableHost.addView(c1)
        val head = QuantUiKit.table(ctx, p, headCols, headW, c1)
        val yieldTxt = pack.yieldPct?.let { "%.2f%%".format(it) } ?: "—"
        head.addView(QuantUiKit.row(
            ctx, p,
            listOf(pack.name, pack.code.takeLast(6), fmt2(pack.price),
                fmt2(pack.ma5), fmt2(pack.ma10), fmt2(pack.ma60), yieldTxt,
                pack.sector?.let { "是·$it" } ?: "否"),
            headW,
            aligns = intArrayOf(Gravity.START, Gravity.START, Gravity.END, Gravity.END,
                Gravity.END, Gravity.END, Gravity.END, Gravity.END),
            colorOf = { idx, _ ->
                when {
                    // 高息标红口径 = 高息页「高息线」（2026-10-29 上调 4.0→5.0，原为 3.0 与高息页不一致）
                    idx == 6 && (pack.yieldPct ?: 0.0) >= com.chin.stockanalysis.strategy.data.DividendScanner.HIGH_DIV_YIELD ->
                        Color.parseColor(p.bad)
                    idx == 7 && pack.sector != null -> Color.parseColor(p.bad)
                    else -> null
                }
            }
        ))

        // ── ② 因子明细：因子 | 当前 | 分位 | 参数 | 备注 ── 卡片化（2026-10-31）
        val cols = listOf("因子", "当前", "分位", "参数", "备注")
        val widths = intArrayOf(64, 64, 44, 130, 118)
        val c2 = cardView("🧮 因子明细（%d 个）".format(rows.size))
        tableHost.addView(c2)
        val table = QuantUiKit.table(ctx, p, cols, widths, c2)
        var score = 0
        for ((f, cur, pct) in rows) {
            val (s, note) = judge(f, pct)
            score += s
            table.addView(QuantUiKit.row(
                ctx, p,
                listOf(f.name, String.format(java.util.Locale.US, f.fmt, cur),
                    "%.0f".format(pct), f.hint, note),
                widths,
                aligns = intArrayOf(Gravity.START, Gravity.END, Gravity.END, Gravity.START, Gravity.START),
                colorOf = { idx, _ ->
                    when {
                        idx == 2 && pct >= 80 -> Color.parseColor(p.bad)
                        idx == 2 && pct <= 20 -> Color.parseColor(p.ok)
                        idx == 4 && s > 0 -> Color.parseColor(p.ok)
                        idx == 4 && s < 0 -> Color.parseColor(p.bad)
                        else -> null
                    }
                }
            ))
        }

        // ── ③ 综合打分 + 建议 ──
        val strong = rows.filter { it.third >= 80 }.map { it.first.name }
        val weak = rows.filter { it.third <= 20 }.map { it.first.name }
        val verdict = when {
            score >= 3 -> "偏多 · 可小仓试（+$score）"
            score >= 1 -> "中性偏多 · 等回调（+$score）"
            score <= -2 -> "回避 · 等企稳（$score）"
            else -> "观望（$score）"
        }
        val c3 = cardView("📌 综合打分")
        tableHost.addView(c3)
        c3.addView(TextView(ctx).apply {
            text = "综合打分 $score → $verdict\n" +
                "极端维度：强 ${if (strong.isEmpty()) "无" else strong.joinToString("/")}" +
                " ｜ 弱 ${if (weak.isEmpty()) "无" else weak.joinToString("/")}\n" +
                "备注 = 该因子当前分位的定性判读（+1 利多 / 0 中性 / -1 利空）；" +
                "参数 = 该因子的判读口径。"
            textSize = 11f
            setTextColor(Color.parseColor(p.subText))
            setLineSpacing(dp(3).toFloat(), 1f)
            setPadding(dp(2), dp(8), dp(2), 0)
        })
    }

    private fun fmt2(v: Double): String =
        if (v.isNaN() || v.isInfinite()) "—" else "%.2f".format(v)

    /** 2026-10-28：按因子语义把「分位」翻译成定性判读 + 打分（-1/0/+1），备注保持单行。 */
    private fun judge(f: F, pct: Double): Pair<Int, String> = when (f.name) {
        "动量5", "动量20", "动量60" -> when {
            pct >= 95 -> 0 to "过热·0 别追"
            pct >= 80 -> 1 to "强势·+1 可持"
            pct <= 20 -> -1 to "走弱·-1 回避"
            else -> 0 to "中性·0 观望"
        }
        "反转20" -> when {
            pct <= 20 -> 1 to "超跌·+1 低吸"
            pct <= 40 -> 0 to "偏弱·0 等确认"
            else -> -1 to "已反弹·-1 勿追"
        }
        "波动20" -> when {
            pct <= 20 -> 0 to "收敛·0 变盘前"
            pct >= 80 -> 0 to "放大·0 风险升"
            else -> 0 to "常态·0"
        }
        "量比5/20" -> when {
            pct >= 90 -> 0 to "巨量·0 防出货"
            pct >= 70 -> 1 to "增量·+1 资金进"
            pct <= 20 -> -1 to "缩量·-1 无人气"
            else -> 0 to "平量·0"
        }
        "RSI6" -> when {
            pct >= 90 -> -1 to "超买·-1 减仓"
            pct <= 10 -> 1 to "超卖·+1 低吸"
            else -> 0 to "中性·0"
        }
        "MA20乖离" -> when {
            pct <= 20 -> 1 to "贴线·+1 低吸"
            pct >= 90 -> -1 to "远离·-1 追高险"
            else -> 0 to "中性·0"
        }
        "距60日高", "距250日高" -> when {
            pct >= 90 -> 1 to "近高·+1 强势"
            pct <= 10 -> 0 to "深跌·0 待反转"
            else -> 0 to "中位·0"
        }
        "振幅20" -> if (pct >= 70) 0 to "高振幅·0 宜做T" else 0 to "低振幅·0 难做T"
        "换手均值" -> if (pct >= 70) 1 to "活跃·+1" else 0 to "清淡·0"
        else -> 0 to "—"
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    /** 控制条日期（2026-11-05：手写控制条需要，与抄底/ETF 页同格式 `yyyy-MM-dd E`）。 */
    private fun todayLabel(): String = try {
        java.time.LocalDate.now()
            .format(java.time.format.DateTimeFormatter.ofPattern("yyyy-MM-dd E", java.util.Locale.CHINA))
    } catch (_: Exception) { "—" }

    companion object {
        private const val TAG = "FactorInsight"
        const val ARG_CODE = "arg_code"
        const val ARG_AUTO = "arg_auto"

        /** 2026-10-29：供「股票详情页」内嵌 —— 传入代码，进页即自动算并渲染。 */
        fun newInstance(code: String, autoCalc: Boolean = true): FactorInsightFragment =
            FactorInsightFragment().apply {
                arguments = Bundle().apply {
                    putString(ARG_CODE, code)
                    putBoolean(ARG_AUTO, autoCalc)
                }
            }
    }
}
