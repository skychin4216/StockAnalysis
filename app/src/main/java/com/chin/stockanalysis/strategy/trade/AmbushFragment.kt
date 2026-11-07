package com.chin.stockanalysis.strategy.trade

import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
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
    private val tabs = listOf("📡雷达TOP10", "抄底", "ETF", "高息", "因子", "指标")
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
            setPadding(dp(6), dp(4), dp(6), dp(4))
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
                textSize = 11f
                setPadding(dp(8), dp(4), dp(8), dp(4))
                isClickable = true
                setOnClickListener { select(i) }
            }
        }
        tabViews.forEachIndexed { i, tv ->
            tabRow.addView(tv)
            if (i < tabViews.size - 1) {
                tabRow.addView(View(ctx).apply {
                    layoutParams = LinearLayout.LayoutParams(0, 1, 1f)
                })
            }
        }
    }
    private fun styleTabs() {
        tabViews.forEachIndexed { i, tv ->
            val on = i == current
            tv.setTextColor(Color.parseColor(if (on) "#E65100" else "#90A4AE"))
            tv.background = android.graphics.drawable.GradientDrawable().apply {
                setColor(Color.parseColor(if (on) "#1B2430" else "#0E1116"))
                cornerRadius = dp(10).toFloat()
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

    private fun buildTop5View(): View {
        val ctx = requireContext()
        val scroll = ScrollView(ctx).apply { isFillViewport = true }
        val col = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(8), dp(10), dp(24))
        }
        scroll.addView(col)

        // ── ① ETF 风格控制条：仅主板 | 日期 | spacer | 刷新（与 ETF 页第一行一致）──
        val ctrl = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, dp(6))
        }
        val mb = Switch(ctx).apply {
            text = "仅主板"; textSize = 11f; isChecked = onlyMain
            setOnCheckedChangeListener { _, c ->
                onlyMain = c
                statusTv?.let { s -> bodyBox?.let { b -> loadTop5(s, b) } }
            }
        }
        dateTv = TextView(ctx).apply {
            text = "—"; textSize = 11f; setTextColor(Color.parseColor("#90A4AE"))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { leftMargin = dp(8) }
        }
        ctrl.addView(mb); ctrl.addView(dateTv)
        ctrl.addView(View(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        })
        ctrl.addView(TextView(ctx).apply {
            text = "刷新"; textSize = 13f; setTextColor(Color.WHITE)
            gravity = Gravity.CENTER
            setPadding(dp(14), dp(3), dp(14), dp(3)); isClickable = true
            background = android.graphics.drawable.GradientDrawable().apply {
                setColor(Color.parseColor("#1565C0")); cornerRadius = dp(8).toFloat()
            }
            setOnClickListener { refreshRadar() }
        })
        col.addView(ctrl)

        // ── ② 标题 ──
        val head = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        head.addView(TextView(ctx).apply {
            text = "📡 雷达 TOP10"
            textSize = 13f; setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#FFB74D"))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        })
        col.addView(head, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { bottomMargin = dp(2) })

        val status = TextView(ctx).apply {
            text = "⏳ 聚合中（抄底 × ETF持仓 × 高息 × ETF低吸 + 趋势加分）…"
            textSize = 10.5f; setTextColor(Color.parseColor("#90A4AE"))
            setPadding(0, 0, 0, dp(6))
        }
        col.addView(status)
        val body = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        col.addView(body)
        statusTv = status
        bodyBox = body
        loadTop5(status, body)
        // ── ③ PC 推送精选（统一 19 列，item 2 2026-11-08）──
        addPcPushSection(col)
        return scroll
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
    /** 雷达默认显示全部候选（含创业板/科创板）；与 ETF 页不同，雷达要覆盖所有埋伏候选。 */
    private var onlyMain = false

    /**
     * 本机自算 TOP10（AmbushRank，与 PC `_ambush_rank.py` 同口径）；无候选时回落到 PC 下发的名单。
     *
     * 2026-11-05 用户问「点重算是不是真的重算」：**排序每次都会重算**（重新读四路缓存 → 重新打分排序），
     * 但输入是四个**落盘文件**，如果那些文件没被刷新，结果当然一模一样。所以这里把
     * ① 每路输入的日期/时间 ② "重算≠刷新数据，刷新去对应页" 直接写在状态行里。
     */
    private fun loadTop5(status: TextView, body: LinearLayout) {
        status.text = "⏳ 聚合中（抄底 × ETF持仓 × 高息 × ETF低吸 + 趋势加分）…"
        body.removeAllViews()          // 立刻清空，避免让人以为"没反应"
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
            dateTv?.text = dataDateText()
            body.removeAllViews()
            val shown = if (onlyMain) rows.filter { isMainBoard(it.code) } else rows
            if (rows.isEmpty()) {
                val pc = readPcTop5()
                if (pc.isNotEmpty()) {
                    status.text = "本地暂无候选，显示 PC 下发的名单（远程 → 下载 → 雷达TOP10）"
                    renderRows(body, pc)
                } else {
                    status.text = "本地暂无候选：先点「刷新」更新各路数据源，或在「抄底/高息」页刷新一次\n" + inputsAgeText()
                }
                return@launch
            }
            status.text = "聚合 · ${rows.size} 只（仅主板 $onlyMain 显示 ${shown.size} 只）· 多路共振加权 + 趋势加分（与 PC _ambush_rank 同口径）" +
                "\n" + inputsAgeText() +
                "\n（点「刷新」= 先更新各路数据源再重新聚合重算）"
            renderRows(body, shown)
        }
    }

    /**
     * 刷新联动：点「刷新」先刷新各路数据源（高息本机现算 + 抄底云端缓存 + ETF持仓重载），
     * 再用最新数据重算雷达并重新渲染。失败非致命，状态行告知。
     * 覆盖雷达四路来源里的三个可刷新源（ETF低吸为 PC 推送，无法本机重算，跳过重拉）。
     */
    private fun refreshRadar() {
        val s = statusTv ?: return
        val b = bodyBox ?: return
        s.text = "🔄 刷新各路数据源（高息本机扫描 + 抄底缓存 + ETF持仓）…"
        b.removeAllViews()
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

    private fun renderRows(body: LinearLayout, rows: List<AmbushRank.Row>) {
        val ctx = requireContext()
        rows.forEachIndexed { i, r ->
            val card = LinearLayout(ctx).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(dp(8), dp(6), dp(8), dp(6))
                setBackgroundColor(Color.parseColor("#141C26"))
            }
            card.addView(TextView(ctx).apply {
                text = "%d. %s（%s）  埋伏分 %.0f".format(i + 1, r.name, r.code, r.score)
                textSize = 12f; setTypeface(null, Typeface.BOLD)
                setTextColor(Color.parseColor("#E0E0E0"))
            })
            if (r.reason.isNotBlank()) card.addView(TextView(ctx).apply {
                text = r.reason; textSize = 10.5f
                setTextColor(Color.parseColor("#90A4AE")); setPadding(0, dp(2), 0, 0)
            })
            if (r.price > 0) card.addView(TextView(ctx).apply {
                text = "现价 %.2f · 参考买区 %s".format(r.price, r.zone)
                textSize = 10.5f; setTextColor(Color.parseColor("#4DB6AC"))
                setPadding(0, dp(2), 0, 0)
            })
            // #5（2026-11-05）趋势加分：均线多头 12 / 均线向上 8 / 站上MA20 5（只加不扣，PC 同口径）
            if (r.trendBonus > 0) card.addView(TextView(ctx).apply {
                text = "📈 趋势 +%.0f · %s".format(r.trendBonus, r.trendLabel)
                textSize = 10.5f; setTextColor(Color.parseColor("#69F0AE"))
                setPadding(0, dp(2), 0, 0)
            })
            // §37 A 软标注：连板提示（N=2 ⚠ 不新开仓 / N≥4 ⛔ 禁入），只展示不改打分。
            if (r.limitHint.isNotBlank()) card.addView(TextView(ctx).apply {
                text = r.limitHint
                textSize = 10.5f; setTextColor(Color.parseColor("#FFB74D"))
                setPadding(0, dp(2), 0, 0)
            })
            body.addView(card, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(6) })
        }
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