package com.chin.stockanalysis.strategy.trade

import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.text.Editable
import android.text.TextWatcher
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.EditorInfo
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.io.File
import com.chin.stockanalysis.strategy.data.DividendScanner
import com.chin.stockanalysis.strategy.gate.BoardPosGate
import com.chin.stockanalysis.strategy.trade.ui.PageResultCache
import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit

/**
 * ## 📡 雷达（原提议名「埋伏」，2026-11-05 用户定名「雷达」）
 *
 * 工作台右侧的独立页：把原先散在「我的工作台」的 抄底 / ETF / 高息 / 因子 / 指标 收拢到这里，
 * 最前面加「埋伏 TOP10」—— 本机 AmbushRank.rank() 自算（不读 PC 下发的雷达名单）。
 * 2026-11-08 用户口径：雷达页只保留「🖥 PC 推送精选（统一 19 列）」这一处 PC 展示，
 * 其余 PC 兜底 / PC 包回落全部删除；四路输入缓存仍是本机聚合所需的数据源。
 *
 * 二级页签：雷达top10 | 抄底 | ETF | 高息 | 因子（子页复用已有 Fragment）
 * 2026-11-08 用户口径：「指标」移到「技术扫描」下（TrendChartTabFragment 第三个子页）。
 * 2026-11-16：「共振埋伏」并入雷达top10——当日≥3信号共振买为必要条件+新增「共振」列，
 *              独立 ResonanceAmbushFragment 页签已删除。
 */
class AmbushFragment : Fragment() {

    private lateinit var tabRow: LinearLayout
    private lateinit var host: FrameLayout
    // 2026-11-08 用户需求：删掉「📡 雷达图标」那一格，文案简化为「雷达top10」；
    // 同时这一行页签与工作台顶部一级导航（选股/持仓/回测…）统一为：等分屏宽、高度 dp(32)、textSize=10f。
    // 2026-11-16：共振埋伏已并入「雷达top10」(共振>=3为必要条件+共振列)，删除独立页签
    // 2026-12-02 用户口径：强势龙头不新增页面，改到「股池→备选池」联合展示
    private val tabs = listOf("雷达top10", "抄底", "ETF", "高息", "因子")
    private var current = -1
    // 2026-12-01：新增「级别」列并作为默认排序（S共振热点>A震荡热点>B共振/震荡>C观察）；
    // 原「共振」列保留，仍可点表头按共振数/埋伏分/现价排序。
    private var topSortKey = "level"      // level / score / resonance / price
    private var topSortAsc = false
    private var tabViews: List<TextView> = emptyList()

    companion object {
        /**
         * 子页容器 id：**进程级固定值**。
         * 原来每次 onCreateView 都 `View.generateViewId()`，宿主重建后 id 变化 → 之前入队/
         * 恢复的子 Fragment 事务找不到容器（No view found for id）→ 子页 View 根本挂不上，
         * 屏幕上只剩别处残留的控件（表现为「只有『仅主板/日期/刷新』一行」）。
         */
        private val HOST_ID = View.generateViewId()
    }

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#0E1116"))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.MATCH_PARENT
            )
        }
        tabRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(6), dp(3), dp(6), dp(3))
        }
        root.addView(tabRow)
        // ⚠ 2026-11-05 修：host 必须显式分配 id，否则 host.id == View.NO_ID(-1)，
        // 下面 replace(host.id, frag, ...) 会抛 IllegalArgumentException
        // 「No view found for id 0xffffffff」→ 切到 抄底/ETF/高息/因子/指标 任一子页直接崩。
        // 2026-11-05 二次修：id 必须是**稳定值**（原来每次 onCreateView 都 generateViewId()，
        // 重建时子 Fragment 事务仍在用旧 id → 「No view found for id」→ 子页 View 根本没挂上，
        // 屏幕上只剩别处残留的控件）。改成进程级常量，宿主重建也不变。
        host = FrameLayout(ctx).apply { id = HOST_ID }
        root.addView(host, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
        ))
        buildTabs()
        // 2026-11-05：宿主 View 重建后要恢复到用户原来那一路（原来固定 select(0)，
        // 会把正在看「抄底/ETF/高息/因子」的用户硬拽回 TOP10）。
        // 2026-11-08：指标页移出后 tabs 由 6 变 5，旧 current=5 要夹到最后一页，
        // 否则重建时会落进 else 分支且没有任何 tab 高亮。
        select(if (current < 0) 0 else current.coerceAtMost(tabs.size - 1))
        return root
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    private fun buildTabs() {
        val ctx = requireContext()
        tabViews = tabs.mapIndexed { i, label ->
            TextView(ctx).apply {
                text = label
                // 2026-11-08 用户需求：与一级导航（工作台顶部「选股/持仓/回测」）同规格
                textSize = 10f
                gravity = Gravity.CENTER
                setPadding(dp(2), 0, dp(2), 0)
                isClickable = true
                setOnClickListener { select(i) }
            }
        }
        tabViews.forEach { tv ->
            tabRow.addView(tv, LinearLayout.LayoutParams(0, dp(32), 1f).apply {
                leftMargin = dp(1); rightMargin = dp(1)
            })
        }
    }
    private fun styleTabs() {
        tabViews.forEachIndexed { i, tv ->
            val on = i == current
            tv.setTextColor(Color.parseColor(if (on) "#E65100" else "#90A4AE"))
            // 2026-11-08：选中加粗，与一级导航圆钮的「白字加粗」视觉权重对齐
            tv.setTypeface(null, if (on) Typeface.BOLD else Typeface.NORMAL)
            tv.background = android.graphics.drawable.GradientDrawable().apply {
                setColor(Color.parseColor(if (on) "#1B2430" else "#0E1116"))
                cornerRadius = dp(7).toFloat()
            }
        }
    }

    private fun select(index: Int) {
        // 2026-11-05：原来只要 index == current 就直接 return —— 一旦宿主 View 重建
        // （ViewPager2 detach/attach、Activity 重建），host 是空的新容器，而 current 还是旧值，
        // 于是**永远不再挂子 Fragment**，整页只剩背景色。必须把「host 里没 View」也算作需要重建。
        if (index == current && host.childCount > 0) return
        current = index
        styleTabs()
        childFragmentManager.fragments.forEach {
            childFragmentManager.beginTransaction().remove(it).commitNowAllowingStateLoss()
        }
        host.removeAllViews()
        if (index == 0) {
            host.addView(buildTop5View(), FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT
            ))
            return
        }
        val frag: Fragment = when (index) {
            // 2026-11-05 修「进来先闪一下选股页的『仅主板/刷新』控制条」：
            // 原来 postDelayed 600ms 才切 mode 8，期间显示的是工作台默认「选股」页参数条。
            // 改为把 mode 作为初始参数传给工作台，buildUI 末尾直接按 8 构建，不再有中间态。
            // 2026-11-05 抽离完成：抄底页不再复用工作台外壳（会带进选股/持仓/回测/统计/通知
            // 导航行与公共周期行，把本页控制条顶到屏幕中部），改用独立 DipPageFragment。
            1 -> DipPageFragment()
            2 -> EtfHoldingsFragment()
            3 -> DividendWatchFragment()
            else -> FactorInsightFragment()  // 4 = 因子
        }
        // commitNow：必须在本帧内把子页 View 挂进 host，否则 ViewPager2 本轮 layout 拿不到子页，
        // 会出现「顶栏画了、内容区全黑」的中间态（2026-11-05）。
        childFragmentManager.beginTransaction()
            .replace(host.id, frag, "ambush$index").commitNowAllowingStateLoss()
        // 2026-11-05 诊断：确认 host 高度与子页 View 是否真的挂上（确认后删除）
        host.post {
            val fv = if (host.childCount > 0) host.getChildAt(0) else null
            android.util.Log.e(
                "DIPDBG",
                "ambush select=$index host.h=${host.height} w=${host.width} " +
                    "childCount=${host.childCount} fv=${fv?.javaClass?.simpleName}.h=${fv?.height} " +
                    "lp=${fv?.layoutParams?.javaClass?.simpleName}"
            )
        }
    }

    /**
     * 雷达 TOP10 整页（2026-11-08 用户口径：**完全照抄 ETF 页的构造**）。
     *
     * 为什么不再用 `QuantUiKit.controlBar`：那条公共控制条每次「可埋伏 / 刷新 / 持仓成分」
     * 都会重建整页（col 里三行一起 add），重建的首帧里 `spacer(weight=1)` 还没拿到剩余宽度，
     * 「刷新」按钮就先停在行中央 → 用户看到的「中间闪一帧」。ETF 页之所以不闪，是因为它
     * 的控件**在 onCreateView 里一次性建好**，点击只重渲染 `inner` 内容区，从不重建控制条。
     *
     * 所以这里逐行照抄 ETF：
     *  rootScroll(MATCH×MATCH) → column(padding 10/6/10/6) →
     *  ①行1 仅主板 | 日期 | 🧭板块位置 | spacer | 刷新
     *  ②标题（雷达专属）
     *  ③状态行
     *  ④行2 📊持仓成分 | 🌐可埋伏 | spacer | 🔍搜索
     *  ⑤搜索行（默认 GONE）
     *  ⑥inner 内容区（WRAP_CONTENT，只替换这里）
     * 点击任何控件都只改 `inner`，页面结构永不重建 → 无闪帧。
     */
    private fun buildTop5View(): View {
        val ctx = requireContext()
        rootScroll = ScrollView(ctx).apply {
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT
            )
        }
        val column = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(6), dp(10), dp(6))
        }
        rootScroll.addView(column, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ))

        // ── ① 统一控制条（2026-11-08 用户定稿，公共函数 QuantUiKit.radarBar）──
        //   行1：持仓成分  仅主板●  pos120●  🔍  埋伏   ……   刷新
        //   不再显示日期（用户口径：删掉，避免挤动其它控件）
        val bar = QuantUiKit.radarBar(
            ctx,
            onlyMain = onlyMain,
            onOnlyMain = { c -> onlyMain = c; reloadTop() },
            holdSelected = holdOnly,
            onHold = { holdOnly = true; reloadTop() },
            onAmbush = { holdOnly = false; reloadTop() },
            onSearchText = { q -> searchQuery = q; reloadTop() },
            onPos120 = { reloadTop() }
        )
        column.addView(bar.root)
        // 状态行仅内部逻辑使用（聚合中/重算提示等文案已按用户要求全部删除，不挂树）
        statusTv = TextView(ctx).apply { visibility = View.GONE }

        // 2026-11-08 用户口径：标题「📡 雷达 TOP10」、状态行「聚合中…/TOP n · …/输入：…/重算=…」
        // 全部删除；第二行 tab 与搜索条已收进公共控制条（见 ①）。

        // ── ⑥ 内容区（雷达表；只替换这里，页面结构不动 → 无闪帧）──
        inner = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        column.addView(inner, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ))
        bodyBox = inner

        // ── ⑦ 2026-12-05 用户口径：删除「PC 推送精选」（已由远程页承载），
        //     改为一行「信号效益」统计（D+1~D+5 最高价 良好/优秀 + 收盘口径）──
        addRadarStatsLine(column)

        // 2026-12-13 用户口径：有上次结果先显示（不重新聚合）；没结果才自动跑一次；下拉必重算。
        val restored = restoreCachedRadar(inner)
        if (!restored && QuantUiKit.shouldAutoRefresh("ambush", false)) {
            loadTop5(statusTv!!, inner)
        }
        installSelfHeal()
        return QuantUiKit.attachLazyRefresh(requireContext(), rootScroll, onRefresh = { refreshRadar() })
    }

    /** 2026-12-13：进页先还原进程内上次聚合结果（切页会重建 Fragment，实例字段丢失）。 */
    private fun restoreCachedRadar(body: LinearLayout): Boolean {
        val rows = PageResultCache.get<List<AmbushRank.Row>>("ambush_rows") ?: return false
        if (rows.isEmpty()) return false
        lastRows = rows
        body.post {
            if (!isAdded) return@post
            viewLifecycleOwner.lifecycleScope.launch {
                val shown = applyFilters(rows)
                if (!isAdded) return@launch
                abnormal = runCatching {
                    com.chin.stockanalysis.strategy.data.AbnormalFlag.load(
                        requireContext(), rows.take(60).map { it.code })
                }.getOrDefault(emptyMap())
                statusTv?.text = "上次结果 · ${rows.size} 只（显示 ${shown.size} 只，用力下拉重算）\n" +
                    inputsAgeText()
                renderRows(body, shown)
            }
        }
        return true
    }

    /** 雷达信号效益行（2026-12-05）：APK 本地计算，不依赖 PC 下发。 */
    private fun addRadarStatsLine(parent: LinearLayout) {
        val ctx = requireContext()
        val tv = TextView(ctx).apply {
            textSize = 10f
            setTextColor(0xFFB0BEC5.toInt())
            setPadding(6, 6, 6, 6)
            text = "📈 信号效益：本地样本累计中…"
        }
        parent.addView(tv, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ))
        lifecycleScope.launch {
            runCatching {
                val m = RadarLocalStats.compute(ctx)
                if (isAdded) tv.text = RadarLocalStats.lineOf(m)
            }
        }
    }

    /** 表体横滑容器（表头与数据行同宽，一起左右拖动）——ETF 页同款。 */
    private fun hscroll(tbl: LinearLayout): HorizontalScrollView =
        HorizontalScrollView(requireContext()).apply {
            isHorizontalScrollBarEnabled = false
            addView(tbl, ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ))
        }

    /** 自愈：整页被宿主压塌（<200px）时强制容器 MATCH_PARENT 并重排 —— ETF 页同款。 */
    private fun installSelfHeal() {
        rootScroll.post {
            if (!isAdded) return@post
            if (rootScroll.height >= 200) return@post
            val p = rootScroll.parent as? View ?: return@post
            android.util.Log.w("Ambush", "自愈触发: root.h=${rootScroll.height} 容器=${p.javaClass.simpleName}.h=${p.height}")
            val lp = p.layoutParams ?: ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT
            )
            lp.width = ViewGroup.LayoutParams.MATCH_PARENT
            lp.height = ViewGroup.LayoutParams.MATCH_PARENT
            p.layoutParams = lp
            (p.parent as? ViewGroup)?.requestLayout()
            rootScroll.requestLayout()
        }
    }

    /**
     * item 2（2026-11-08）：雷达页下挂「PC 推送精选（统一 19 列）」。
     * 直接读 push_latest.json 的 items.picks —— 该文件是 PC `_useful_cols.project()`
     * 已投影成 19 列的主表（header + rows），与 PC 推送主表口径完全一致；
     * 复用 QuantUiKit.table（自带 HorizontalScrollView 横滑）。无文件/无候选时给提示。
     */
    private fun addPcPushSection(col: LinearLayout) {
        val ctx = requireContext()
        col.addView(TextView(ctx).apply {
            text = "🖥 PC 推送精选（统一 19 列）"
            textSize = 13f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#FFB74D"))
            setPadding(0, dp(12), 0, dp(2))
        })
        val f = File(ctx.filesDir, "push_latest.json")
        if (!f.exists()) {
            col.addView(TextView(ctx).apply {
                text = "本机无 push_latest.json：点「选股/做T推送表」下载，或等 PC 选股推送自动到达"
                textSize = 10.5f; setTextColor(Color.parseColor("#90A4AE"))
                setPadding(0, 0, 0, dp(6))
            })
            return
        }
        try {
            val sec = JSONObject(f.readText()).optJSONObject("items")
                ?.optJSONObject("picks")
            if (sec == null) {
                col.addView(TextView(ctx).apply {
                    text = "push_latest.json 无 items.picks（PC 尚未生成选股主表）"
                    textSize = 10.5f; setTextColor(Color.parseColor("#90A4AE"))
                })
                return
            }
            val hdr = sec.optJSONArray("header")
            val rows = sec.optJSONArray("rows")
            if (hdr == null || rows == null || hdr.length() == 0) {
                col.addView(TextView(ctx).apply {
                    text = "选股主表为空（本轮 PC 未选出候选）"
                    textSize = 10.5f; setTextColor(Color.parseColor("#90A4AE"))
                })
                return
            }
            val cols = (0 until hdr.length()).map { hdr.optString(it) }
            val widths = IntArray(cols.size) { colWidth(cols[it]) }
            val table = QuantUiKit.table(
                ctx, QuantUiKit.DARK, cols, widths, col,
                tip = "数据源 = PC 推送主表；列口径见 _useful_cols.COLS（定位5 / 机构国家队 / " +
                    "主力成本 / BB·WR·股息率 / 执行5 / 质量4）",
                withHeader = true
            )
            val aligns = IntArray(cols.size) { Gravity.CENTER }
            for (i in 0 until rows.length()) {
                val r = rows.optJSONArray(i) ?: continue
                val vals = (0 until r.length()).map { r.optString(it) }
                val fixed = List(cols.size) { j -> vals.getOrElse(j) { "—" } }
                val ci = cols.indexOf("代码")
                val ni = cols.indexOf("名称")
                table.addView(
                    QuantUiKit.row(
                        ctx, QuantUiKit.DARK, fixed, widths,
                        aligns = aligns, padV = 5,
                        onClick = {
                            // 2026-11-13 用户口径：PC 推送主表逐行点击跳股票详情页
                            val code = if (ci >= 0) fixed[ci] else ""
                            val name = if (ni >= 0) fixed[ni] else ""
                            if (code.isNotBlank() && code != "—")
                                com.chin.stockanalysis.ui.StockDetailNavigator.navigateFromFragment(
                                    this@AmbushFragment, code, name)
                        }
                    )
                )
            }
        } catch (e: Exception) {
            col.addView(TextView(ctx).apply {
                text = "解析 push_latest.json 失败：${e.message}"
                textSize = 10.5f; setTextColor(Color.parseColor("#E57373"))
            })
        }
    }

    /** 19 列各列建议最小宽度（dp）。按列名取，新增/改名列回落默认 56。 */
    /** 期货只读监控一行（PC 下发 push_latest.futures → filesDir/futures.json）。 */
    private fun futuresLine(): String = try {
        val f = java.io.File(requireContext().filesDir, "futures.json")
        if (!f.exists()) "" else {
            val o = org.json.JSONObject(f.readText())
            val idx = (0 until (o.optJSONArray("index_fut")?.length() ?: 0)).mapNotNull { i ->
                val it = o.optJSONArray("index_fut")!!.optJSONObject(i) ?: return@mapNotNull null
                val b = it.optDouble("basis_pct", Double.NaN)
                if (b.isNaN()) null else "%s%s%.1f%%".format(it.optString("code"), if (b < 0) "贴水" else "升水", kotlin.math.abs(b))
            }
            val us = (0 until (o.optJSONArray("us_fut")?.length() ?: 0)).mapNotNull { i ->
                val it = o.optJSONArray("us_fut")!!.optJSONObject(i) ?: return@mapNotNull null
                val c = it.optDouble("chg_pct", Double.NaN)
                if (c.isNaN()) null else "%s%+.1f%%".format(it.optString("code"), c)
            }
            val cm = (0 until (o.optJSONArray("commodity")?.length() ?: 0)).mapNotNull { i ->
                val it = o.optJSONArray("commodity")!!.optJSONObject(i) ?: return@mapNotNull null
                val c = it.optDouble("chg_pct", Double.NaN)
                if (c.isNaN() || kotlin.math.abs(c) < 1.0) null else "%s%+.1f%%".format(it.optString("code"), c)
            }
            val seg = listOf(idx.take(3).joinToString("｜"), us.take(3).joinToString("｜"), cm.take(2).joinToString("｜"))
                .filter { it.isNotBlank() }
            if (seg.isEmpty()) "" else "🧭 期货： " + seg.joinToString(" · ")
        }
    } catch (e: Exception) { "" }

    private fun colWidth(name: String): Int = when (name) {
        "名称" -> 72
        "代码" -> 52
        "分段/来源" -> 62
        "板块" -> 50
        "周期" -> 36
        "机构/国家队" -> 74
        "主力成本" -> 56
        "BB(BOLL)" -> 64
        "WR(10)" -> 44
        "股息率%" -> 44
        "入选价" -> 46
        "成本" -> 46
        "低吸" -> 62
        "高抛" -> 62
        "振幅%" -> 40
        "仓位建议/止损" -> 86
        "距60日高" -> 50
        "基本面(PE/PB/净利/ROE)" -> 98
        "入选理由" -> 92
        "备注" -> 80
        else -> 56
    }

    private var statusTv: TextView? = null
    private var bodyBox: LinearLayout? = null

    // 2026-11-08：控制条统一走 QuantUiKit.radarBar（只建一次，点击只重渲染 inner）
    private lateinit var rootScroll: ScrollView
    private lateinit var inner: LinearLayout
    /** 雷达默认显示全部候选（含创业板/科创板）；与 ETF 页不同，雷达要覆盖所有埋伏候选。 */
    private var onlyMain: Boolean
        get() = QuantWorkbenchState.mainBoardOnly
        set(v) { QuantWorkbenchState.mainBoardOnly = v }
    /** 2026-11-08：与 ETF 页口径对齐的两个展示过滤（只影响展示，不改打分/聚合口径）。 */
    private var holdOnly = false                  // 📊持仓成分（只看实仓票）
    private var searchQuery = ""                  // 🔍搜索（代码/名称包含匹配）
    private var lastRows: List<AmbushRank.Row> = emptyList()

    private fun bare(c: String): String =
        c.removePrefix("sh").removePrefix("sz").removePrefix("bj")

    /** 用当前过滤条件重渲染（不重新聚合，避免每次点开关都重算）。 */
    /** 2026-12-13：切过滤条件只重排展示，不再整轮聚合（重算只留给下拉/刷新）。 */
    private fun reloadTop() {
        val s = statusTv ?: return
        val b = bodyBox ?: return
        if (lastRows.isEmpty()) { loadTop5(s, b); return }
        viewLifecycleOwner.lifecycleScope.launch {
            val shown = applyFilters(lastRows)
            if (!isAdded) return@launch
            val fnote = buildString {
                if (holdOnly) append(" · 持仓成分")
                if (searchQuery.isNotBlank()) append(" · 搜索\"$searchQuery\"")
            }
            s.text = "上次结果 · ${lastRows.size} 只（仅主板 $onlyMain$fnote 显示 ${shown.size} 只）\n" +
                inputsAgeText()
            renderRows(b, shown)
        }
    }

    /**
     * 本机自算 TOP10（AmbushRank）；2026-11-08 用户口径：无候选时不再回落 PC 下发名单。
     *
     * 2026-11-05 用户问「点重算是不是真的重算」：**排序每次都会重算**（重新读四路缓存 → 重新打分排序），
     * 但输入是四个**落盘文件**，如果那些文件没被刷新，结果当然一模一样。所以这里把
     * ① 每路输入的日期/时间 ② "重算≠刷新数据，刷新去对应页" 直接写在状态行里。
     */
    private fun loadTop5(status: TextView, body: LinearLayout) {
        // 2026-11-08：**不再先清空表格**（清了会「表消失→表出现」闪一下）。
        // 只在状态行加「聚合中…」提示，旧表原样留在屏幕上，新结果到了再整体替换。
        status.text = "⏳ 聚合中（抄底 × ETF持仓 × 高息 × ETF低吸 × 涨停震荡 + 趋势加分）…" +
            if (body.childCount > 0) "（下方为上次结果）" else ""
        viewLifecycleOwner.lifecycleScope.launch {
            val rows = try {
                kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                    AmbushRank.rank(requireContext(), 10, mainBoardOnly = onlyMain)
                }
            } catch (e: Exception) {
                android.util.Log.w("Ambush", "聚合失败: ${e.message}")
                emptyList()
            }
            if (!isAdded) return@launch
            // 2026-11-12：**不要在异步结果前清空内容区**。旧写法在这里 removeAllViews，
            // 后面还有 suspend 的 applyFilters（内部又切 IO 查实仓），中间出现一帧空白
            // → 用户报「点刷新中间闪一下」。旧表一直留到 renderRows 构造完新表后整体替换。
            lastRows = rows
            if (rows.isNotEmpty()) PageResultCache.put("ambush_rows", rows)
            if (rows.isEmpty()) {
                status.text = "本机暂无候选：先点「刷新」用本机日线重算一次\n" + inputsAgeText()
                renderRows(body, emptyList())
                return@launch
            }
            val shown = applyFilters(rows)
            val fnote = buildString {
                if (holdOnly) append(" · 持仓成分")
                if (searchQuery.isNotBlank()) append(" · 搜索\"$searchQuery\"")
            }
            // 2026-12-08：预取异动标记（名称黄 + ❗），一屏最多 ~50 只 → Room 批量查很快
            abnormal = try {
                com.chin.stockanalysis.strategy.data.AbnormalFlag.load(
                    requireContext(), rows.take(60).map { it.code })
            } catch (_: Exception) { emptyMap() }
            val gHint = BoardPosGate.statusHint(requireContext())
            status.text = "聚合 · ${rows.size} 只（仅主板 $onlyMain$fnote 显示 ${shown.size} 只）" +
                "· 多路共振加权 + 趋势加分 + 涨停震荡热点（本机自算）" +
                (if (gHint.isNotBlank()) "\n" + gHint else "") +
                "\n" + inputsAgeText() +
                "\n（点「刷新」= 高息重扫 + 全池日线现算后重新聚合）"
            renderRows(body, shown)
        }
    }

    /**
     * 2026-11-08：雷达 TOP10 的展示过滤（与 ETF 页同口径：仅主板 / 持仓成分 / 搜索）。
     * **只过滤展示，不改聚合打分**——避免「过滤后分数变了」的误读。
     */
    private suspend fun applyFilters(rows: List<AmbushRank.Row>): List<AmbushRank.Row> {
        var list = if (onlyMain) rows.filter { isMainBoard(it.code) } else rows
        if (holdOnly) {
            val hc = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                runCatching {
                    com.chin.stockanalysis.stock.database.StockDatabase
                        .getInstance(requireContext().applicationContext)
                        .realPositionDao().getAllActive().map { bare(it.stockCode) }.toSet()
                }.getOrDefault(emptySet<String>())
            }
            list = list.filter { hc.contains(bare(it.code)) }
        }
        if (searchQuery.isNotBlank()) {
            val q = searchQuery.trim()
            list = com.chin.stockanalysis.util.StockSearch.rank(q, list) { listOf(it.code, it.name) }
        }
        // 2026-11-08：🧭板块位置（开启时按 分×系数 降序稳定重排，一票不删）
        list = BoardPosGate.order(requireContext(), list, { it.code }, { it.score })
        return list
    }

    /**
     * 刷新联动（2026-11-08 用户口径：雷达板块只用 APK 本机数据）。
     * 抄底 / 本机低吸 / ETF持仓 pos60 / 趋势加分全部是 daily_snapshot 实时现算，
     * 没有需要重拉的云端缓存；这里只重算高息本机扫描，再重跑一次雷达。
     */
    private fun refreshRadar() {
        val s = statusTv ?: return
        val b = bodyBox ?: return
        s.text = "🔄 本机重算（全池日线 + 高息扫描）…" +
            if (b.childCount > 0) "（下方为上次结果）" else ""
        viewLifecycleOwner.lifecycleScope.launch {
            val ctx = requireContext()
            val ok = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                runCatching { DividendScanner.scan(ctx) }.isSuccess
            }
            if (!isAdded) return@launch
            s.text = "🔄 高息" + (if (ok) "✓" else "✗") +
                " · 全池日线现算 · 正在重算雷达…"
            loadTop5(s, b)
        }
    }

    /** 与 ETF 页同口径：仅主板 = 沪市 60x / 深市 00x/002/003（剔除创业板 300/301、科创板 688、北交所）。 */
    private fun isMainBoard(code: String): Boolean {
        val bare = if (code.length >= 6) code.takeLast(6) else code
        return when (bare.take(3)) {
            "600", "601", "603", "605", "000", "001", "002", "003" -> true
            else -> false
        }
    }

    /** 输入新鲜度（2026-11-08：四路全本机，只报本机日线交易日 + 高息扫描时间）。 */
    private suspend fun inputsAgeText(): String {
        val ctx = requireContext()
        val fmt = java.text.SimpleDateFormat("MM-dd HH:mm", java.util.Locale.CHINA)
        val parts = mutableListOf<String>()
        val dao = runCatching {
            com.chin.stockanalysis.stock.database.StockDatabase
                .getInstance(ctx).dailySnapshotDao()
        }.getOrNull()
        val lastDate = runCatching { dao?.getAvailableDates(1)?.firstOrNull() }
            .getOrNull().orEmpty()
        parts.add(if (lastDate.isNotBlank()) "日线 $lastDate" else "日线 无")
        val div = File(ctx.filesDir, "dividend_local.json")
        parts.add(
            if (div.exists()) "高息 " + fmt.format(java.util.Date(div.lastModified()))
            else "高息 无缓存"
        )
        parts.add("ETF持仓 内置")
        parts.add("低吸 现算")
        val gate = AmbushRank.lastGateNote
        val cnt = AmbushRank.lastCountNote
        val fut = futuresLine()
        return "输入（全 APK 本机）：" + parts.joinToString(" · ") +
            (if (gate.isNotBlank()) "\n🧭 $gate" else "") +
            (if (cnt.isNotBlank()) "\n📊 $cnt（雷达固定展示前 ${10} 只，闸门会先剔除熊市/无衰竭票）" else "") +
            (if (fut.isNotBlank()) "\n$fut" else "")
    }

    /**
     * 雷达 TOP10 表格（2026-11-08：ETF 页表格同款——一张深色卡片 + 横向可滑的固定列宽表，
     * 不再是「每只票一张卡片」）。列按雷达需要：名称｜代码｜现价｜埋伏分｜趋势｜买区｜依据。
     *
     * 板块位置开启时：名称后加档位标记，且「依据」列前缀档位说明（与其它页统一口径）。
     */
    private fun renderRows(body: LinearLayout, rows: List<AmbushRank.Row>) {
        val ctx = requireContext()
        // 2026-11-12：整张表先在**离屏容器**构造完，再一次性替换内容区。
        // 旧写法清空后逐行 add，与前面的异步挂起点叠加，出现「表消失→表出现」的空白帧。
        val offscreen = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        renderInto(offscreen, rows)
        body.removeAllViews()
        body.addView(offscreen, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ))
    }

    /** 表格内容（只往给定容器 add，不要 removeAllViews）。 */
    /** 2026-12-08：异动票 code → tags（名称黄 + ❗） */
    private var abnormal: Map<String, List<String>> = emptyMap()

    private fun renderInto(body: LinearLayout, rows: List<AmbushRank.Row>) {
        val ctx = requireContext()
        if (rows.isEmpty()) {
            body.addView(TextView(ctx).apply {
                text = "（当前过滤条件下 0 只）"; textSize = 10.5f
                setTextColor(Color.parseColor("#90A4AE")); setPadding(0, dp(8), 0, dp(8))
            })
            return
        }
        val gateOn = BoardPosGate.on(ctx)
        val card = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(8), dp(6), dp(8), dp(6))
            setBackgroundColor(Color.parseColor("#0E1116"))
        }
        card.addView(TextView(ctx).apply {
            text = "TOP ${rows.size} · 级别优先(S共振热点>A震荡热点>B共振/震荡>C观察) + 趋势加分" +
                (if (gateOn) " · 板块位置已加减分" else "")
            textSize = 12f; setTextColor(Color.parseColor("#FFB74D")); setPadding(0, 0, 0, dp(4))
        })
        val tbl = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        // 2026-11-17：表头点列排序（埋伏分/共振/现价），箭头提示当前列与方向
        fun arrow(key: String) = if (topSortKey == key) (if (topSortAsc) "↑" else "↓") else ""
        val headRow = radarRow(ctx, "名称", "代码", "现价" + arrow("price"),
            "埋伏分" + arrow("score"), "趋势", "买区", "依据",
            c8 = "共振" + arrow("resonance"),
            c9 = "级别" + arrow("level"),
            c10 = "巡诊信号", header = true)
        fun bindSort(idx: Int, key: String) {
            (headRow.getChildAt(idx) as? android.widget.TextView)?.apply {
                isClickable = true
                setOnClickListener {
                    if (topSortKey == key) topSortAsc = !topSortAsc
                    else { topSortKey = key; topSortAsc = true }
                    reloadTop()  // 用新排序键重绘整个表格（避免嵌套容器）
                }
            }
        }
        bindSort(3, "score")      // 埋伏分（listOf 第4个）
        bindSort(4, "level")      // 级别（新增列）
        bindSort(5, "resonance")  // 共振（级别列后移一位）
        bindSort(2, "price")      // 现价
        tbl.addView(headRow)
        val sortedRows = when (topSortKey) {
            "level" -> rows.sortedBy { it.levelRank }
            "resonance" -> rows.sortedBy { it.resonanceBuy }
            "price" -> rows.sortedBy { it.price }
            else -> rows.sortedBy { it.score }
        }.let { if (topSortAsc) it else it.reversed() }
        sortedRows.forEachIndexed { i, r ->
            val tag = if (gateOn) BoardPosGate.tagOf(ctx, r.code) else ""
            val why = buildString {
                if (gateOn) {
                    val gd = BoardPosGate.describe(ctx, r.code)
                    if (gd.isNotBlank()) append(gd).append(" · ")
                }
                if (r.limitHint.isNotBlank()) append(r.limitHint).append(" · ")
                if (r.reason.isNotBlank()) append(r.reason)
                if (isBlank()) append("—")
            }
            val _abTags = abnormal[r.code]
            val _ab = !_abTags.isNullOrEmpty()
            val rr = radarRow(
                ctx,
                "%d.%s%s%s".format(i + 1, r.name, tag, if (_ab) "❗" else ""),
                r.code,
                if (r.price > 0) "%.2f".format(r.price) else "—",
                "%.0f".format(r.score),
                if (r.trendBonus > 0) "+%.0f %s".format(r.trendBonus, r.trendLabel) else "—",
                r.zone.ifBlank { "—" },
                why,
                c8 = if (r.resonanceBuy >= 3) "🔥${r.resonanceBuy}" else "—",
                c9 = r.level,
                c10 = r.patrol.ifBlank { "观察中" },
                header = false,
                score = r.score,
                resonance = r.resonanceBuy,
                levelRank = r.levelRank,
                abnormal = _ab
            )
            // 2026-11-13 用户口径：雷达 TOP10 逐行点击跳股票详情页
            rr.isClickable = true
            rr.setOnClickListener {
                com.chin.stockanalysis.ui.StockDetailNavigator.navigateFromFragment(
                    this@AmbushFragment, r.code, r.name, price = r.price)
            }
            tbl.addView(rr)
        }
        card.addView(hscroll(tbl))
        body.addView(card, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { bottomMargin = dp(8) })
    }

    /** ETF 页 etfRow 同款：固定 dp 列宽（表头与数据行对齐），超宽由外层 [hscroll] 横滑。 */
    private fun radarRow(
        ctx: android.content.Context,
        c1: String, c2: String, c3: String, c4: String, c5: String, c6: String, c7: String,
        c8: String = "", c9: String = "", c10: String = "",
        header: Boolean,
        score: Double = 0.0,
        resonance: Int = 0,
        levelRank: Int = 0,
        abnormal: Boolean = false
    ): LinearLayout {
        val row = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL }
        fun cell(t: String, w: Int, gravity: Int): TextView = TextView(ctx).apply {
            text = t; textSize = 10f; this.gravity = gravity; maxLines = 1
            setEllipsize(android.text.TextUtils.TruncateAt.END)
            setPadding(dp(3), dp(2), dp(3), dp(2))
            layoutParams = LinearLayout.LayoutParams(dp(w), LinearLayout.LayoutParams.WRAP_CONTENT)
        }
        // 2026-11-16：名称/代码间距收紧，共振列(两字)只需 44dp
        val v1 = cell(c1, 86, Gravity.START)
        val v2 = cell(c2, 48, Gravity.START)
        val v3 = cell(c3, 52, Gravity.END)
        val v4 = cell(c4, 50, Gravity.END)
        val v5 = cell(c5, 70, Gravity.START)
        val v6 = cell(c6, 66, Gravity.END)
        val v7 = cell(c7, 140, Gravity.START)
        val v8 = cell(c8, 44, Gravity.END)
        val v9 = cell(c9, 48, Gravity.CENTER)
        val v10 = cell(c10, 96, Gravity.START)
        if (header) {
            listOf(v1, v2, v3, v4, v5, v6, v7, v8, v9, v10).forEach {
                it.setTextColor(Color.parseColor("#90A4AE"))
            }
        } else {
            // 2026-12-08 异动票名称黄色（与 PC 推送表 ❗ 同口径）
            v1.setTextColor(
                if (abnormal) com.chin.stockanalysis.strategy.data.AbnormalFlag.COLOR_AMBER
                else Color.parseColor("#E0E0E0")
            )
            v2.setTextColor(Color.parseColor("#B0BEC5"))
            v3.setTextColor(Color.parseColor("#B0BEC5"))
            v4.setTextColor(
                if (score >= 80) Color.parseColor("#FF7043")
                else if (score >= 70) Color.parseColor("#FFB74D")
                else Color.parseColor("#90A4AE")
            )
            v5.setTextColor(Color.parseColor("#69F0AE"))
            v6.setTextColor(Color.parseColor("#4DD0E1"))
            v7.setTextColor(Color.parseColor("#90A4AE"))
            // 共振买信号数：>=4 大红圈级、=3 橙红，醒目
            v8.setTextColor(when {
                resonance >= 4 -> Color.parseColor("#FF5252")
                resonance >= 3 -> Color.parseColor("#FF8A65")
                else -> Color.parseColor("#546E7A")
            })
            v9.setTextColor(when (levelRank) {
                3 -> Color.parseColor("#FF5252")
                2 -> Color.parseColor("#FFB74D")
                1 -> Color.parseColor("#69F0AE")
                else -> Color.parseColor("#546E7A")
            })
        }
        // 2026-12-01：级别(v9)与共振(v8)紧跟埋伏分(v4)，避免被宽「依据」列挤出可视区
        listOf(v1, v2, v3, v4, v9, v8, v5, v6, v7, v10).forEach { row.addView(it) }
        return row
    }

}