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
import com.chin.stockanalysis.cloud.CloudSyncManager
import com.chin.stockanalysis.strategy.data.DividendScanner
import com.chin.stockanalysis.strategy.gate.BoardPosGate
import com.chin.stockanalysis.strategy.topology.nodes.EtfHoldingsStore
import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit

/**
 * ## 📡 雷达（原提议名「埋伏」，2026-11-05 用户定名「雷达」）
 *
 * 工作台右侧的独立页：把原先散在「我的工作台」的 抄底 / ETF / 高息 / 因子 / 指标 收拢到这里，
 * 最前面加「埋伏 TOP10」—— 五路结果综合打分选出最值得埋伏的 5 只票
 * （PC smalltools/_ambush_rank.py 产出 data/_ambush_top5.json，经 COS 镜像到 filesDir，
 *  本页只展示不自算，保证 PC/APK 口径一致）。
 *
 * 二级页签：埋伏TOP10 | 抄底 | ETF | 高息 | 因子 | 指标（子页复用已有 Fragment）
 */
class AmbushFragment : Fragment() {

    private lateinit var tabRow: LinearLayout
    private lateinit var host: FrameLayout
    // 2026-11-08 用户需求：删掉「📡 雷达图标」那一格，文案简化为「雷达top10」；
    // 同时这一行页签与工作台顶部一级导航（选股/持仓/回测…）统一为：等分屏宽、高度 dp(32)、textSize=10f。
    private val tabs = listOf("雷达top10", "抄底", "ETF", "高息", "因子", "指标")
    private var current = -1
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
        select(if (current < 0) 0 else current)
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
            4 -> FactorInsightFragment()
            else -> TechIndicatorQuantFragment()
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

        // ── ① 行1：仅主板 | 日期 | 🧭板块位置 | spacer | 刷新（ETF 同款）──
        val ctrl = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, dp(6))
        }
        ctrl.addView(Switch(ctx).apply {
            text = "仅主板"; textSize = 11f; isChecked = onlyMain
            // 深色底：Switch 文字默认深色会看不见 → 统一 #E0E0E0
            setTextColor(Color.parseColor("#E0E0E0"))
            setOnCheckedChangeListener { _, c -> onlyMain = c; reloadTop() }
        })
        // 2026-11-08 用户报「板块位置胶囊先在『数据时间』那块、过一会又跳到新位置」：
        // 根因 = 这里初值是 "—"（很窄），loadTop5 完成后被改成「数据 2026-11-07」（变宽），
        // 同一行里后面的胶囊就被右推 → 表现为「控件自己跑位」。改成**固定宽度**（不随文本变化），
        // 超出部分省略，行内后续控件的 x 坐标恒定。
        dateTv = TextView(ctx).apply {
            text = "—"; textSize = 11f; setTextColor(Color.parseColor("#90A4AE"))
            maxLines = 1
            ellipsize = android.text.TextUtils.TruncateAt.END
            layoutParams = LinearLayout.LayoutParams(
                dp(110), LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { leftMargin = dp(8) }
        }
        ctrl.addView(dateTv)
        // 2026-11-08 二次：去掉 🧭 图标，关闭态改透明 + 淡边框（用户报「关的时候是黑色的」）
        ctrl.addView(QuantUiKit.pillToggle(ctx, "板块位置", BoardPosGate.on(ctx), offBg = "clear") { on ->
            BoardPosGate.setOn(ctx, on)
            reloadTop()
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
            setOnClickListener { refreshRadar() }
        })
        column.addView(ctrl)

        // ── ② 标题 ──
        column.addView(TextView(ctx).apply {
            text = "📡 雷达 TOP10"
            textSize = 13f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#FFB74D"))
            setPadding(0, 0, 0, dp(2))
        })

        // ── ③ 状态行 ──
        statusTv = TextView(ctx).apply {
            text = "⏳ 聚合中（抄底 × ETF持仓 × 高息 × ETF低吸 + 趋势加分）…"
            textSize = 10.5f; setTextColor(Color.parseColor("#90A4AE"))
            setPadding(0, 0, 0, dp(6))
        }
        column.addView(statusTv)

        // ── ④ 行2：📊持仓成分 | 🌐可埋伏 | spacer | 🔍搜索 ──
        val tabRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, dp(6))
        }
        tabViews = listOf(
            makeTab(ctx, "📊持仓成分") { holdOnly = true; updateTabHighlight(); hideSearch(); reloadTop() },
            makeTab(ctx, "🌐可埋伏") { holdOnly = false; updateTabHighlight(); hideSearch(); reloadTop() }
        )
        tabViews.forEachIndexed { i, tv ->
            tv.layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { if (i > 0) leftMargin = dp(6) }
            tabRow.addView(tv)
        }
        tabRow.addView(View(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        })
        tabRow.addView(TextView(ctx).apply {
            text = "🔍搜索"; textSize = 12f; gravity = Gravity.CENTER
            setPadding(dp(10), dp(6), dp(10), dp(6)); setTextColor(Color.WHITE)
            background = android.graphics.drawable.GradientDrawable().apply {
                setColor(Color.parseColor("#37474F")); cornerRadius = dp(14).toFloat()
            }
            isClickable = true
            setOnClickListener { toggleSearch() }
        })
        column.addView(tabRow)
        updateTabHighlight()

        // ── ⑤ 搜索行（默认隐藏；**必须走共享构件 wrapSearchBar**，禁止各页手搓）──
        searchEt = QuantUiKit.searchEditText(ctx, "代码/名称/拼音 · 模糊搜索")
        searchBar = QuantUiKit.wrapSearchBar(
            ctx,
            searchEt,
            onSubmit = { q -> searchQuery = q; reloadTop() },
            onTextChanged = { q -> searchQuery = q; reloadTop() }
        )
        column.addView(searchBar)

        // ── ⑥ 内容区（雷达表；只替换这里，页面结构不动 → 无闪帧）──
        inner = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        column.addView(inner, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ))
        bodyBox = inner

        // ── ⑦ PC 推送精选（统一 19 列，item 2 2026-11-08）──
        addPcPushSection(column)

        loadTop5(statusTv!!, inner)
        installSelfHeal()
        return rootScroll
    }

    // ══════════════════════ ETF 同款小件（tab / 搜索 / 横滑 / 自愈） ══════════════════════

    private fun makeTab(ctx: android.content.Context, label: String, onClick: () -> Unit): TextView =
        TextView(ctx).apply {
            text = label; textSize = 12f; gravity = Gravity.CENTER
            setPadding(dp(10), dp(6), dp(10), dp(6)); isClickable = true
            setOnClickListener { onClick() }
        }

    private fun updateTabHighlight() {
        tabViews.forEachIndexed { i, tv ->
            val on = (i == 0) == holdOnly
            tv.setTextColor(if (on) Color.WHITE else Color.parseColor("#90A4AE"))
            tv.background = android.graphics.drawable.GradientDrawable().apply {
                setColor(Color.parseColor(if (on) "#1565C0" else "#37474F"))
                cornerRadius = dp(14).toFloat()
            }
        }
    }

    private fun toggleSearch() {
        val show = searchBar.visibility != View.VISIBLE
        searchBar.visibility = if (show) View.VISIBLE else View.GONE
        if (show) {
            searchEt.requestFocus()
        } else {
            searchEt.setText("")
            searchQuery = ""
            reloadTop()
        }
    }

    private fun hideSearch() {
        searchBar.visibility = View.GONE
    }

    private fun submitSearch() {
        searchQuery = searchEt.text?.toString()?.trim() ?: ""
        reloadTop()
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
                table.addView(
                    QuantUiKit.row(
                        ctx, QuantUiKit.DARK, fixed, widths,
                        aligns = aligns, padV = 5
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
    private var dateTv: TextView? = null

    // 2026-11-08：ETF 同款结构件（控制条在 buildTop5View 里只建一次，点击只重渲染 inner）
    private lateinit var rootScroll: ScrollView
    private lateinit var inner: LinearLayout
    private lateinit var searchBar: LinearLayout
    private lateinit var searchEt: EditText
    /** 雷达默认显示全部候选（含创业板/科创板）；与 ETF 页不同，雷达要覆盖所有埋伏候选。 */
    private var onlyMain = false
    /** 2026-11-08：与 ETF 页口径对齐的两个展示过滤（只影响展示，不改打分/聚合口径）。 */
    private var holdOnly = false                  // 📊持仓成分（只看实仓票）
    private var searchQuery = ""                  // 🔍搜索（代码/名称包含匹配）
    private var lastRows: List<AmbushRank.Row> = emptyList()

    private fun bare(c: String): String =
        c.removePrefix("sh").removePrefix("sz").removePrefix("bj")

    /** 用当前过滤条件重渲染（不重新聚合，避免每次点开关都重算）。 */
    private fun reloadTop() {
        val s = statusTv ?: return
        val b = bodyBox ?: return
        loadTop5(s, b)
    }

    /**
     * 本机自算 TOP10（AmbushRank，与 PC `_ambush_rank.py` 同口径）；无候选时回落到 PC 下发的名单。
     *
     * 2026-11-05 用户问「点重算是不是真的重算」：**排序每次都会重算**（重新读四路缓存 → 重新打分排序），
     * 但输入是四个**落盘文件**，如果那些文件没被刷新，结果当然一模一样。所以这里把
     * ① 每路输入的日期/时间 ② "重算≠刷新数据，刷新去对应页" 直接写在状态行里。
     */
    private fun loadTop5(status: TextView, body: LinearLayout) {
        // 2026-11-08：**不再先清空表格**（清了会「表消失→表出现」闪一下）。
        // 只在状态行加「聚合中…」提示，旧表原样留在屏幕上，新结果到了再整体替换。
        status.text = "⏳ 聚合中（抄底 × ETF持仓 × 高息 × ETF低吸 + 趋势加分）…" +
            if (body.childCount > 0) "（下方为上次结果）" else ""
        viewLifecycleOwner.lifecycleScope.launch {
            val rows = try {
                kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                    AmbushRank.rank(requireContext(), 10)
                }
            } catch (e: Exception) {
                android.util.Log.w("Ambush", "聚合失败: ${e.message}")
                emptyList()
            }
            if (!isAdded) return@launch
            dateTv?.text = "数据 " + dataDateText()
            body.removeAllViews()
            lastRows = rows
            if (rows.isEmpty()) {
                val pc = readPcTop5()
                if (pc.isNotEmpty()) {
                    status.text = "本地暂无候选，显示 PC 下发的名单（远程 → 下载 → 雷达TOP10）"
                    renderRows(body, applyFilters(pc))
                } else {
                    status.text = "本地暂无候选：先点「刷新」更新各路数据源，或在「抄底/高息」页刷新一次\n" + inputsAgeText()
                }
                return@launch
            }
            val shown = applyFilters(rows)
            val fnote = buildString {
                if (holdOnly) append(" · 持仓成分")
                if (searchQuery.isNotBlank()) append(" · 搜索\"$searchQuery\"")
            }
            val gHint = BoardPosGate.statusHint(requireContext())
            status.text = "聚合 · ${rows.size} 只（仅主板 $onlyMain$fnote 显示 ${shown.size} 只）" +
                "· 多路共振加权 + 趋势加分（与 PC _ambush_rank 同口径）" +
                (if (gHint.isNotBlank()) "\n" + gHint else "") +
                "\n" + inputsAgeText() +
                "\n（点「刷新」= 先更新各路数据源再重新聚合重算）"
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
            list = list.filter { it.code.contains(q, true) || it.name.contains(q, true) }
        }
        // 2026-11-08：🧭板块位置（开启时按 分×系数 降序稳定重排，一票不删）
        list = BoardPosGate.order(requireContext(), list, { it.code }, { it.score })
        return list
    }

    /**
     * 刷新联动：点「刷新」先刷新各路数据源（高息本机现算 + 抄底云端缓存 + ETF持仓重载），
     * 再用最新数据重算雷达并重新渲染。失败非致命，状态行告知。
     * 覆盖雷达四路来源里的三个可刷新源（ETF低吸为 PC 推送，无法本机重算，跳过重拉）。
     */
    private fun refreshRadar() {
        val s = statusTv ?: return
        val b = bodyBox ?: return
        s.text = "🔄 刷新各路数据源（高息本机扫描 + 抄底缓存 + ETF持仓）…" +
            if (b.childCount > 0) "（下方为上次结果）" else ""
        viewLifecycleOwner.lifecycleScope.launch {
            val ctx = requireContext()
            val msgs = mutableListOf<String>()
            kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
                // ① 高息：本机 DividendScanner 现算（最可靠，不依赖网络），落盘 dividend_local.json
                runCatching {
                    DividendScanner.scan(ctx)
                    msgs.add("高息✓")
                }.onFailure { msgs.add("高息✗") }
                // ② 抄底 / ETF持仓：云端配置则重拉缓存
                runCatching {
                    val mgr = CloudSyncManager(ctx)
                    val cfg = mgr.loadConfig()
                    if (mgr.isConfigured(cfg)) {
                        val r = mgr.downloadDipUniverse(cfg) {}
                        msgs.add(if (r.isSuccess) "抄底✓" else "抄底✗")
                        EtfHoldingsStore.load(ctx) // 按文件时间缓存，重调即重载
                        msgs.add("ETF持仓↻")
                    } else msgs.add("云未配置")
                }.onFailure { msgs.add("云✗") }
            }
            if (!isAdded) return@launch
            s.text = "🔄 已刷新：${msgs.joinToString(" ")} · 正在重算雷达…"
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

    /** 数据日期：取抄底缓存的 as_of（最代表"数据截止日"）。 */
    private fun dataDateText(): String {
        val f = java.io.File(requireContext().filesDir, "dip_universe_cache.json")
        if (f.exists()) {
            try {
                val asOf = org.json.JSONObject(f.readText()).optString("as_of")
                if (asOf.isNotBlank()) return asOf.take(10)
            } catch (_: Exception) { }
        }
        return "—"
    }

    /** 四路输入的"新鲜度"文案 —— 让用户一眼看出重算结果为什么没变化。 */
    private fun inputsAgeText(): String {
        val ctx = requireContext()
        val fmt = java.text.SimpleDateFormat("MM-dd HH:mm", java.util.Locale.CHINA)
        fun stamp(f: File): String = fmt.format(java.util.Date(f.lastModified()))
        val parts = mutableListOf<String>()
        try {
            val f = File(ctx.filesDir, "dip_universe_cache.json")
            if (f.exists()) {
                val asOf = org.json.JSONObject(f.readText()).optString("as_of")
                parts.add("抄底 " + asOf.ifBlank { stamp(f) })
            } else parts.add("抄底 无缓存")
        } catch (_: Exception) { }
        val divLocal = File(ctx.filesDir, "dividend_local.json")
        val divPc = File(ctx.filesDir, "dividend_watch.json")
        val div = if (divLocal.exists()) divLocal else divPc
        parts.add(if (div.exists()) "高息 " + stamp(div) else "高息 无缓存")
        val etf = File(ctx.filesDir, "etf_live_picks.json")
        if (etf.exists()) parts.add("ETF低吸 " + stamp(etf))
        parts.add("ETF持仓 " + (if (etfStoreLoaded(ctx)) "已加载" else "缺"))
        return "输入：" + parts.joinToString(" · ")
    }

    private fun etfStoreLoaded(ctx: android.content.Context): Boolean =
        runCatching {
            com.chin.stockanalysis.strategy.topology.nodes.EtfHoldingsStore.load(ctx) != null
        }.getOrDefault(false)

    /**
     * 雷达 TOP10 表格（2026-11-08：**ETF 页表格同款**——一张深色卡片 + 横向可滑的固定列宽表，
     * 不再是「每只票一张卡片」）。列按雷达需要：名称｜代码｜现价｜埋伏分｜趋势｜买区｜依据(含连板提示)。
     *
     * 🧭板块位置开启时：名称后加档位标记，且「依据」列前缀档位说明（与其它页统一口径）。
     */
    private fun renderRows(body: LinearLayout, rows: List<AmbushRank.Row>) {
        val ctx = requireContext()
        body.removeAllViews()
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
            text = "TOP ${rows.size} · 多路共振加权 + 趋势加分" +
                (if (gateOn) " · 板块位置已加减分" else "")
            textSize = 12f; setTextColor(Color.parseColor("#FFB74D")); setPadding(0, 0, 0, dp(4))
        })
        val tbl = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        tbl.addView(
            radarRow(ctx, "名称", "代码", "现价", "埋伏分", "趋势", "买区", "依据", header = true)
        )
        rows.forEachIndexed { i, r ->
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
            tbl.addView(
                radarRow(
                    ctx,
                    "%d.%s%s".format(i + 1, r.name, tag),
                    r.code,
                    if (r.price > 0) "%.2f".format(r.price) else "—",
                    "%.0f".format(r.score),
                    if (r.trendBonus > 0) "+%.0f %s".format(r.trendBonus, r.trendLabel) else "—",
                    r.zone.ifBlank { "—" },
                    why,
                    header = false,
                    score = r.score
                )
            )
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
        header: Boolean,
        score: Double = 0.0
    ): LinearLayout {
        val row = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL }
        fun cell(t: String, w: Int, gravity: Int): TextView = TextView(ctx).apply {
            text = t; textSize = 10f; this.gravity = gravity; maxLines = 1
            setEllipsize(android.text.TextUtils.TruncateAt.END)
            setPadding(dp(3), dp(2), dp(3), dp(2))
            layoutParams = LinearLayout.LayoutParams(dp(w), LinearLayout.LayoutParams.WRAP_CONTENT)
        }
        val v1 = cell(c1, 104, Gravity.START)
        val v2 = cell(c2, 54, Gravity.START)
        val v3 = cell(c3, 52, Gravity.END)
        val v4 = cell(c4, 50, Gravity.END)
        val v5 = cell(c5, 78, Gravity.START)
        val v6 = cell(c6, 70, Gravity.END)
        val v7 = cell(c7, 150, Gravity.START)
        if (header) {
            listOf(v1, v2, v3, v4, v5, v6, v7).forEach {
                it.setTextColor(Color.parseColor("#90A4AE"))
            }
        } else {
            v1.setTextColor(Color.parseColor("#E0E0E0"))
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
        }
        listOf(v1, v2, v3, v4, v5, v6, v7).forEach { row.addView(it) }
        return row
    }

    /** PC 下发兜底：远程 → 下载 → 雷达TOP10（PC `_ambush_rank.py --save --upload`）。 */
    private fun readPcTop5(): List<AmbushRank.Row> {
        val out = ArrayList<AmbushRank.Row>()
        try {
            val f = File(requireContext().filesDir, "ambush_top5.json")
            if (!f.exists()) return out
            val arr = JSONObject(f.readText()).optJSONArray("items") ?: return out
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                out.add(AmbushRank.Row(
                    code = o.optString("code"), name = o.optString("name"),
                    score = o.optDouble("score", 0.0), price = o.optDouble("price", 0.0),
                    zone = o.optString("zone", "—"), reason = o.optString("reason"),
                    sources = listOf("PC"),
                    limitHint = o.optString("limit_hint", "")
                ))
            }
        } catch (e: Exception) {
            android.util.Log.w("Ambush", "读取 PC 雷达名单失败: ${e.message}")
        }
        return out
    }
}