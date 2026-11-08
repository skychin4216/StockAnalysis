package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.graphics.Color
import android.os.Bundle
import android.text.Editable
import android.text.TextWatcher
import android.util.Log
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.EditText
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.data.StockDataSourceFactory
import com.chin.stockanalysis.strategy.topology.nodes.EtfHoldingsStore
import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
import com.chin.stockanalysis.ui.MainActivity
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * 工作台「ETF」页（mode 9）—— 第三版重构（2026-10-24）。
 *
 * 与前两版的本质区别（v8 log 实证：inner.h=16848 但 scroll.h=0，视口高度塌陷）：
 *  · 根布局直接就是 ScrollView（MATCH_PARENT），内部【不再使用 weight 分配高度】——
 *    weight 依赖父布局有"剩余空间"，父布局一旦 wrap/塌陷整页就归零；
 *  · 自愈兜底：布局完成后若根高度 < 200px，强制把直属容器（工作台的 FrameLayout 容器）
 *    改为 MATCH_PARENT 并触发重排，容器塌陷也能现场修复；
 *  · 每次渲染后打印「高度链」log（内→外每级 View 的真实高度），任何一级为 0 都会在
 *    logcat 里直接点名。
 *
 * 布局：ScrollView └ 栏（控制条 / Tab行 / 搜索行 / 内容区）
 * 数据源：assets/data/_etf_holdings.json（[EtfHoldingsStore]）。
 * 点搜索键 → [MainActivity.switchToChatAndSend] 跳聊天 Tab 发问。
 */
class EtfHoldingsFragment : Fragment() {

    private var onlyMain = true             // 2026-10-28 用户口径：ETF 页默认打开「仅主板」
    private var tabMode = 0                    // 0=持仓成分 1=可埋伏
    private var searchActive = false
    private var searchQuery = ""
    private var rawJson: JSONObject? = null
    private var lastCtx: Context? = null

    /**
     * 2026-10-29：现价列（bare code -> TextView 列表），表格渲染完后一次性批量取实时价回填。
     *
     * 2026-11-05 修「很多股票现价是空的」：原来是 `Map<String, TextView>`，**同一只票被多只 ETF
     * 同时持有**（如茅台/宁德在十几个基金里）时旧值被新行覆盖 → 只有最后一行被回填，前面全是 "—"。
     * 现在一个代码对应多个 TextView，回填时全部写入。
     */
    private val priceViews = LinkedHashMap<String, MutableList<TextView>>()
    private var priceSeq = 0

    private lateinit var rootScroll: ScrollView
    private lateinit var inner: LinearLayout
    private lateinit var dateTv: TextView
    private lateinit var tabViews: List<TextView>
    private lateinit var searchBar: LinearLayout
    private lateinit var searchEt: EditText

    private data class HoldingRow(
        val code: String, val name: String, val ratio: Double,
        val ctype: String, val cpct: Double, val cdate: String, val sugg: String
    )

    private data class SearchHit(
        val fundLabel: String, val ratio: Double,
        val ctype: String, val cpct: Double, val cdate: String
    )

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        lastCtx = ctx

        // 根 = ScrollView 本身，显式 MATCH_PARENT，不依赖任何 weight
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

        // ── ① 控制条：仅主板 | 日期 | spacer | 刷新 ──
        val ctrl = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, dp(6))
        }
        val mb = Switch(ctx).apply {
            text = "仅主板"; textSize = 11f; isChecked = onlyMain
            // 2026-11-08 用户报「黑底上『仅主板』看不到」：Switch 文字在 DayNight 主题下默认深色，
            // 必须显式给浅色（深色页统一 #E0E0E0）。
            setTextColor(Color.parseColor("#E0E0E0"))
            setOnCheckedChangeListener { _, c -> onlyMain = c; renderContent() }
        }
        dateTv = TextView(ctx).apply {
            text = "—"; textSize = 11f; setTextColor(Color.parseColor("#90A4AE"))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { leftMargin = dp(8) }
        }
        ctrl.addView(mb); ctrl.addView(dateTv)
        // 2026-11-08：板块位置胶囊（默认关；开=成分股按板块位置重排 + 名称后加档位标记）
        // 2026-11-08 二次：去掉 🧭 图标，关闭态改透明 + 淡边框
        ctrl.addView(QuantUiKit.pillToggle(
            ctx, "板块位置", com.chin.stockanalysis.strategy.gate.BoardPosGate.on(ctx),
            offBg = "clear"
        ) { on ->
            com.chin.stockanalysis.strategy.gate.BoardPosGate.setOn(ctx, on)
            renderContent()
        })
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
            setOnClickListener { reload() }
        })
        column.addView(ctrl)

        // ── ② Tab行：持仓成分 | 可埋伏 | spacer | 🔍搜索 ──
        val tabRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            setPadding(0, 0, 0, dp(6))
        }
        tabViews = listOf(
            makeTab(ctx, "📊持仓成分") { tabMode = 0; hideSearch(); renderContent() },
            makeTab(ctx, "🌐可埋伏") { tabMode = 1; hideSearch(); renderContent() }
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

        // ── ③ 搜索行（默认隐藏）：标签 + 输入框 + 🔍 ──
        searchBar = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL
            visibility = View.GONE; setPadding(0, 0, 0, dp(6))
        }
        searchBar.addView(TextView(ctx).apply {
            text = "输入股票代码/名称"; textSize = 11f; setTextColor(Color.parseColor("#90A4AE"))
        })
        searchEt = com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
            .searchEditText(ctx, "代码/名称/拼音 · 模糊搜索").apply {
            imeOptions = EditorInfo.IME_ACTION_SEARCH
            layoutParams = LinearLayout.LayoutParams(
                0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f
            ).apply { leftMargin = dp(6) }
            setOnEditorActionListener { _, actionId, _ ->
                if (actionId == EditorInfo.IME_ACTION_SEARCH) { submitSearch(); true } else false
            }
            addTextChangedListener(object : TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, st: Int, c: Int, a: Int) {}
                override fun onTextChanged(s: CharSequence?, st: Int, b: Int, c: Int) {}
                override fun afterTextChanged(s: Editable?) {
                    if (searchActive) {
                        searchQuery = s?.toString()?.trim() ?: ""
                        rawJson?.let { renderSearch(it, inner, searchQuery) }
                    }
                }
            })
        }
        searchBar.addView(searchEt)
        searchBar.addView(TextView(ctx).apply {
            text = "🔍"; textSize = 14f; gravity = Gravity.CENTER; setTextColor(Color.WHITE)
            setPadding(dp(12), dp(6), dp(12), dp(6)); setBackgroundColor(Color.parseColor("#1565C0"))
            isClickable = true
            setOnClickListener { submitSearch() }
        })
        column.addView(searchBar)

        // ── ④ 内容区（WRAP_CONTENT，随内容增长，由外层 ScrollView 滚动）──
        inner = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        column.addView(inner, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ))

        // 加载数据
        lifecycleScope.launch(Dispatchers.IO) {
            val j = runCatching { EtfHoldingsStore.load(ctx) }.getOrNull()
            rawJson = j
            withContext(Dispatchers.Main) {
                dateTv.text = todayLabel()
                renderContent()
            }
        }
        installSelfHeal()
        return rootScroll
    }

    /** 自愈：若整页高度被宿主容器压塌（<200px），强制容器 MATCH_PARENT 并重排。 */
    private fun installSelfHeal() {
        rootScroll.post {
            if (!isAdded) return@post
            if (rootScroll.height >= 200) return@post
            val p = rootScroll.parent as? View ?: return@post
            Log.w("EtfHoldings", "自愈触发: root.h=${rootScroll.height}, 容器=${p.javaClass.simpleName}.h=${p.height}")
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

    // ══════════════════════════ 数据加载 / 渲染调度 ══════════════════════════

    private fun reload() {
        val ctx = lastCtx ?: return
        lifecycleScope.launch(Dispatchers.IO) {
            val j = runCatching { EtfHoldingsStore.load(ctx) }.getOrNull()
            rawJson = j
            withContext(Dispatchers.Main) {
                dateTv.text = todayLabel()
                renderContent()
            }
        }
    }

    private fun renderContent() {
        if (!isAdded) return
        val j = rawJson
        if (j == null) {
            inner.removeAllViews(); inner.addView(hint("无 ETF 持仓数据（EtfHoldingsStore 为空）")); return
        }
        if (searchActive) renderSearch(j, inner, searchQuery) else renderHoldings(j, inner)
        // 渲染后打印完整高度链（内→外），任何一级为 0 都会在 log 里点名
        inner.post {
            val sb = StringBuilder()
            var v: View? = inner
            while (v != null) {
                sb.append("${v.javaClass.simpleName}:h${v.height} ")
                if (sb.length > 300) { sb.append("…"); break }
                v = v.parent as? View
            }
            Log.d("EtfHoldings", "高度链: $sb")
        }
    }

    // ══════════════════════════ 搜索 ══════════════════════════

    private fun toggleSearch() {
        searchActive = !searchActive
        searchBar.visibility = if (searchActive) View.VISIBLE else View.GONE
        searchEt.setText(""); searchQuery = ""
        if (searchActive) searchEt.requestFocus()
        renderContent()
    }

    private fun hideSearch() {
        if (!searchActive && searchBar.visibility == View.GONE) return
        searchActive = false; searchQuery = ""; searchEt.setText("")
        searchBar.visibility = View.GONE
    }

    /** 点搜索键：刷新结果 + 跳聊天 Tab 发问（MainActivity.switchToChatAndSend）。 */
    private fun submitSearch() {
        val q = searchEt.text.toString().trim()
        if (q.isBlank()) { toast("请输入股票代码或名称"); return }
        searchQuery = q
        rawJson?.let { renderSearch(it, inner, q) }
        val name = resolveStock(rawJson, q)?.second ?: q
        val prompt = "分析$name 基本面/资金面/PE估值/成长潜力 → 操作建议(低吸/埋伏/回避)+大致低吸区间"
        (activity as? MainActivity)?.switchToChatAndSend(prompt)
    }

    /** 搜索词 → (code, name)，优先在 ETF 持仓 JSON 内匹配，否则 6 位纯数字兜底。 */
    private fun resolveStock(j: JSONObject?, q: String): Pair<String, String>? {
        if (j == null || q.isBlank()) return null
        val funds = j.optJSONArray("funds") ?: return null
        val ql = q.trim()
        for (i in 0 until funds.length()) {
            val top = funds.optJSONObject(i)?.optJSONArray("top") ?: continue
            for (k in 0 until top.length()) {
                val s = top.optJSONObject(k) ?: continue
                val code = s.optString("code", "")
                val name = s.optString("name", "?")
                if (com.chin.stockanalysis.util.FuzzySearch.matches(ql, code, name)) return Pair(code, name)
            }
        }
        if (ql.all { it.isDigit() } && ql.length == 6) return Pair(ql, ql)
        return null
    }

    /** 搜索结果：持有该股票的基金列表（基金名/占比%/机构增减/变动日期）+ 实时价/低吸区间。 */
    private fun renderSearch(j: JSONObject, container: LinearLayout, q: String) {
        container.removeAllViews()
        if (q.isBlank()) { container.addView(hint("🔍 输入股票代码或名称，查看哪些基金持有它")); return }
        val funds = j.optJSONArray("funds")
        if (funds == null) { container.addView(hint("无 ETF 持仓数据")); return }

        val hits = ArrayList<SearchHit>()
        for (i in 0 until funds.length()) {
            val f = funds.optJSONObject(i) ?: continue
            val top = f.optJSONArray("top") ?: continue
            val fname = f.optString("name", "")
            val fcode = f.optString("code", "")
            for (k in 0 until top.length()) {
                val s = top.optJSONObject(k) ?: continue
                val scode = s.optString("code", "")
                val sname = s.optString("name", "?")
                val bare = if (scode.length >= 6) scode.takeLast(6) else scode
                if (com.chin.stockanalysis.util.FuzzySearch.matches(q, scode, sname)) {
                    hits.add(SearchHit(
                        "$fname($fcode)",
                        s.optDouble("ratio", Double.NaN),
                        s.optString("chg_type", ""),
                        s.optDouble("chg_pct", Double.NaN),
                        s.optString("chg_date", "")
                    ))
                }
            }
        }
        if (hits.isEmpty()) {
            container.addView(hint("未找到持有「$q」的基金（代码/名称不匹配）")); return
        }
        container.addView(title("🔍 「$q」被以下基金持有（共 ${hits.size} 处）"))
        // 2026-10-29：搜索结果表整张放进横滑容器
        val stbl = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL }
        stbl.addView(searchRow("基金名", "占比%", "机构增减", "变动日期", header = true))
        for (h in hits) {
            val ratioTxt = if (h.ratio.isNaN()) "—" else "%.2f%%".format(h.ratio)
            val chgTxt = h.ctype + if (h.cpct.isNaN()) "" else "%+.2f%%".format(h.cpct)
            stbl.addView(searchRow(h.fundLabel, ratioTxt, chgTxt, h.cdate.ifBlank { "—" }, header = false))
        }
        container.addView(hscroll(stbl))
        // 实时价 + 参考低吸区间（现价 × 0.94~0.97，仅参考）
        val stock = resolveStock(j, q)
        if (stock != null) {
            val code = stock.first
            val bare = if (code.length >= 6) code.takeLast(6) else code
            val q1 = prefixOf(bare) + bare
            lifecycleScope.launch(Dispatchers.IO) {
                val price = runCatching {
                    val map = StockDataSourceFactory.createDefaultRepository(requireContext())
                        .getRealtime(listOf(q1, "sh$bare", "sz$bare"))
                    listOf(q1, "sh$bare", "sz$bare")
                        .firstNotNullOfOrNull { map[it]?.price?.takeIf { p -> p > 0 } } ?: 0.0
                }.getOrDefault(0.0)
                withContext(Dispatchers.Main) {
                    if (price > 0 && isAdded) {
                        container.addView(TextView(requireContext()).apply {
                            text = "实时价 ¥%.2f ｜ 参考低吸区间 ¥%.2f~%.2f"
                                .format(price, price * 0.94, price * 0.97)
                            textSize = 11f; setTextColor(Color.parseColor("#80CBC4"))
                            setPadding(dp(4), dp(6), dp(4), dp(2))
                        })
                    }
                }
            }
        }
    }

    // ══════════════════════════ 普通持仓渲染 ══════════════════════════

    private fun renderHoldings(j: JSONObject, container: LinearLayout) {
        container.removeAllViews()
        priceViews.clear()
        val funds = j.optJSONArray("funds")
        if (funds == null) { container.addView(hint("无 ETF 持仓数据")); return }
        var anyShown = false
        for (i in 0 until funds.length()) {
            val f = funds.optJSONObject(i) ?: continue
            val code = f.optString("code", "")
            val name = f.optString("name", "")
            val theme = f.optString("theme", "")
            val top = f.optJSONArray("top") ?: continue
            val rows = ArrayList<HoldingRow>()
            for (k in 0 until top.length()) {
                val s = top.optJSONObject(k) ?: continue
                val scode = s.optString("code", "")
                val sname = s.optString("name", "?")
                val ratio = s.optDouble("ratio", Double.NaN)
                val ctype = s.optString("chg_type", "")
                val cpct = s.optDouble("chg_pct", Double.NaN)
                val cdate = s.optString("chg_date", "")
                if (onlyMain && !isMainBoard(scode)) continue
                val sugg = suggest(ctype, ratio)
                if (tabMode == 1 && sugg !in listOf("买入", "埋伏", "低吸", "关注")) continue
                rows.add(HoldingRow(scode, sname, ratio, ctype, cpct, cdate, sugg))
            }
            if (rows.isEmpty()) continue
            anyShown = true
            // 2026-11-08：🧭板块位置开启时按档位系数稳定重排（一票不删）
            val ordered = com.chin.stockanalysis.strategy.gate.BoardPosGate
                .order(requireContext(), rows, { it.code })
            container.addView(fundCard(name, code, theme, ordered))
        }
        if (!anyShown) {
            container.addView(hint(if (tabMode == 1) "「可埋伏」暂无候选（切换回「持仓成分」查看全部）" else "无数据"))
        } else {
            loadPrices()
        }
    }

    private fun fundCard(fname: String, fcode: String, theme: String, rows: List<HoldingRow>): LinearLayout {
        val ctx = requireContext()
        val card = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(8), dp(6), dp(8), dp(6))
            setBackgroundColor(Color.parseColor("#0E1116"))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(8) }
        }
        card.addView(TextView(ctx).apply {
            text = "$fname($fcode)" + if (theme.isNotBlank()) " · $theme" else ""
            textSize = 13f; setTextColor(Color.parseColor("#FFB74D")); setPadding(0, 0, 0, dp(4))
        })
        // 2026-10-29：整张表放进横滑容器（表头与数据行同宽，一起左右滑动）
        val tbl = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        tbl.addView(etfRow(ctx, "股票", "现价", "占比%", "操作", "建议", header = true))
        // 2026-11-08：🧭板块位置开启时给成分股名称加 🧭 标记（中位/高位票），不改列宽
        val gateOn = com.chin.stockanalysis.strategy.gate.BoardPosGate.on(ctx)
        for (r in rows) {
            val ratioTxt = if (r.ratio.isNaN()) "—" else "%.2f".format(r.ratio)
            val chgTxt = buildString {
                append(r.ctype)
                if (!r.cpct.isNaN()) append("%+.2f".format(r.cpct))
                if (r.cdate.isNotBlank()) append(" · ${r.cdate}")
            }
            val bare = if (r.code.length >= 6) r.code.takeLast(6) else r.code
            // 2026-11-05：港股(00700)/美股(PDD) 没有腾讯 A 股行情，直接标市场名，
            // 否则这两个格永远是空/“—”，看着像 bug（_etf_holdings.json 里这类共 10 只）。
            val isA = bare.length == 6 && bare.all { it.isDigit() }
            val gateTag = if (gateOn)
                com.chin.stockanalysis.strategy.gate.BoardPosGate.tagOf(ctx, r.code) else ""
            tbl.addView(
                etfRow(
                    ctx, "${r.name}$gateTag(${r.code})", if (isA) "—" else nonAShareLabel(bare),
                    ratioTxt, chgTxt, r.sugg,
                    header = false, priceKey = if (isA) bare else null
                )
            )
        }
        card.addView(hscroll(tbl))
        return card
    }

    /**
     * 一行：股票 / 现价 / 占比% / 操作 / 建议。
     * 2026-10-29 用户口径：ETF 表也要有「现价」列 —— 渲染时先占位 "—"，
     * 表格建完由 [loadPrices] 批量取实时价回填（成分股可能上百只，不能逐只请求）。
     */
    private fun etfRow(
        ctx: Context, c1: String, price: String, c2: String, c3: String, c4: String,
        header: Boolean, priceKey: String? = null
    ): LinearLayout {
        val row = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL }
        val col1 = TextView(ctx).apply { text = c1; textSize = 10f; gravity = Gravity.START; setPadding(0, 2, 0, 2) }
        val colP = TextView(ctx).apply { text = price; textSize = 10f; gravity = Gravity.END; setPadding(dp(4), 2, dp(4), 2) }
        val col2 = TextView(ctx).apply { text = c2; textSize = 10f; gravity = Gravity.CENTER; setPadding(dp(4), 2, dp(4), 2) }
        // 2026-10-30 用户口径：机构增减列改左对齐 + 单行省略（原来 CENTER 两侧留白，与前后列之间出现大空隙）
        val col3 = TextView(ctx).apply {
            text = c3; textSize = 10f; gravity = Gravity.START; maxLines = 1
            setEllipsize(android.text.TextUtils.TruncateAt.END); setPadding(dp(4), 2, dp(4), 2)
        }
        val col4 = TextView(ctx).apply { text = c4; textSize = 10f; gravity = Gravity.START; setPadding(dp(4), 2, 0, 2) }
        if (header) {
            listOf(col1, colP, col2, col3, col4).forEach { it.setTextColor(Color.parseColor("#90A4AE")) }
        } else {
            col1.setTextColor(Color.parseColor("#E0E0E0")); colP.setTextColor(Color.parseColor("#B0BEC5"))
            col2.setTextColor(Color.parseColor("#B0BEC5"))
            // 2026-10-30 用户口径：机构增减按方向着色（增持=绿 / 减持=红 / 不变=灰），一眼可辨
            col3.setTextColor(instChgColor(c3)); col4.setTextColor(suggColor(c4))
        }
        // 2026-10-30 用户口径：列宽收窄到「刚好放下内容」（原 150/148dp 让名称与现价、占比与操作、
        // 操作与建议之间出现大片空白）；固定 dp 保证表头与数据行对齐，外层 [hscroll] 仍可左右拖动。
        row.addView(col1, LinearLayout.LayoutParams(dp(116), LinearLayout.LayoutParams.WRAP_CONTENT))
        row.addView(colP, LinearLayout.LayoutParams(dp(52), LinearLayout.LayoutParams.WRAP_CONTENT))
        row.addView(col2, LinearLayout.LayoutParams(dp(44), LinearLayout.LayoutParams.WRAP_CONTENT))
        row.addView(col3, LinearLayout.LayoutParams(dp(112), LinearLayout.LayoutParams.WRAP_CONTENT))
        row.addView(col4, LinearLayout.LayoutParams(dp(72), LinearLayout.LayoutParams.WRAP_CONTENT))
        // 2026-11-05：一个代码可能出现在多只基金里 → 必须登记**所有**行，否则只有最后一行被回填
        if (!header && priceKey != null) {
            priceViews.getOrPut(priceKey) { ArrayList(2) }.add(colP)
        }
        return row
    }

    /**
     * 批量取实时价回填「现价」列。
     *
     * 2026-11-05 两点修正：
     * ① 一个 bare 代码 → **多个** TextView（同一只票被多只 ETF 持有），全部回填；
     * ② 原来对每个代码都同时请求 `shX / X(前缀) / szX` 三种写法（请求量 ×3），
     *    现在先用正确前缀批量拿一次，只有没拿到的少数票才补另一侧前缀。
     */
    private fun loadPrices() {
        if (priceViews.isEmpty()) return
        val ctx = lastCtx ?: return
        val targets = LinkedHashMap(priceViews)
        val seq = ++priceSeq
        viewLifecycleOwner.lifecycleScope.launch {
            val repo = runCatching { StockDataSourceFactory.createDefaultRepository(ctx) }.getOrNull()
                ?: return@launch
            val primary = targets.keys.map { prefixOf(it) + it }.distinct()
            val quotes = HashMap<String, com.chin.stockanalysis.stock.StockRealtime>()
            quotes.putAll(
                withContext(Dispatchers.IO) {
                    runCatching { repo.getRealtime(primary) }.getOrDefault(emptyMap())
                }
            )
            // 没拿到的（前缀判断错 / 深沪混淆）再补另一侧前缀
            val missing = targets.keys.filter { b ->
                val q = quotes[prefixOf(b) + b]
                q == null || q.price <= 0
            }
            if (missing.isNotEmpty() && seq == priceSeq) {
                val alt = missing.flatMap { b -> listOf("sh$b", "sz$b") }.distinct()
                quotes.putAll(
                    withContext(Dispatchers.IO) {
                        runCatching { repo.getRealtime(alt) }.getOrDefault(emptyMap())
                    }
                )
            }
            if (seq != priceSeq || !isAdded) return@launch
            for ((bare, views) in targets) {
                val q = quotes[prefixOf(bare) + bare] ?: quotes["sh$bare"] ?: quotes["sz$bare"] ?: continue
                if (q.price <= 0) continue
                val txt = "%.2f".format(q.price)
                val col = Color.parseColor(if (q.changePercent >= 0) "#EF5350" else "#26A69A")
                views.forEach { v -> v.text = txt; v.setTextColor(col) }
            }
        }
    }

    /** 搜索结果行：基金名 / 占比% / 机构增减 / 变动日期 */
    private fun searchRow(c1: String, c2: String, c3: String, c4: String, header: Boolean): LinearLayout {
        val ctx = requireContext()
        val row = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL }
        val col1 = TextView(ctx).apply { text = c1; textSize = 10f; gravity = Gravity.START; setPadding(0, 2, 0, 2) }
        val col2 = TextView(ctx).apply { text = c2; textSize = 10f; gravity = Gravity.CENTER; setPadding(dp(4), 2, dp(4), 2) }
        val col3 = TextView(ctx).apply { text = c3; textSize = 10f; gravity = Gravity.CENTER; setPadding(dp(4), 2, dp(4), 2) }
        val col4 = TextView(ctx).apply { text = c4; textSize = 10f; gravity = Gravity.END; setPadding(0, 2, 0, 2) }
        if (header) {
            listOf(col1, col2, col3, col4).forEach { it.setTextColor(Color.parseColor("#90A4AE")) }
        } else {
            col1.setTextColor(Color.parseColor("#E0E0E0")); col2.setTextColor(Color.parseColor("#B0BEC5"))
            col3.setTextColor(Color.parseColor("#80CBC4")); col4.setTextColor(Color.parseColor("#B0BEC5"))
        }
        // 2026-10-29 用户口径：固定列宽 + 横滑（同上，搜索表也要能左右拖动）
        row.addView(col1, LinearLayout.LayoutParams(dp(170), LinearLayout.LayoutParams.WRAP_CONTENT))
        row.addView(col2, LinearLayout.LayoutParams(dp(56), LinearLayout.LayoutParams.WRAP_CONTENT))
        row.addView(col3, LinearLayout.LayoutParams(dp(104), LinearLayout.LayoutParams.WRAP_CONTENT))
        row.addView(col4, LinearLayout.LayoutParams(dp(82), LinearLayout.LayoutParams.WRAP_CONTENT))
        return row
    }

    /**
     * 2026-10-29 用户需求：表格横滑容器。
     *
     * ETF 页原来用 weight 把 5 列压进屏宽 —— 列一多（或名称长）就把文字挤没。
     * 现在列宽固定 dp（见 [etfRow] / [searchRow]），外面套这一层，屏幕放不下时可左右拖动看全列，
     * 与高息页 / 因子页（[com.chin.stockanalysis.strategy.trade.ui.QuantUiKit.table]）观感一致。
     */
    private fun hscroll(content: View): HorizontalScrollView {
        val ctx = requireContext()
        return HorizontalScrollView(ctx).apply {
            isFillViewport = false
            isHorizontalScrollBarEnabled = true
            addView(
                content,
                ViewGroup.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT)
            )
        }
    }

    // ══════════════════════════ 小工具 ══════════════════════════

    /** 建议：规则初筛（机构增减动作 + 占比）。最终以 AI 分析页结论为准。 */
    private fun suggest(chgType: String, ratio: Double): String = when {
        chgType.contains("减持") -> "回避"
        chgType.contains("新进") || chgType.contains("增持") -> when {
            ratio >= 8.0 -> "埋伏"
            ratio >= 3.0 -> "低吸"
            else -> "关注"
        }
        else -> "持有"
    }

    /** 2026-10-30：机构增减文本着色（增持/新进/加仓=绿，减持/退出/清仓=红，不变=灰） */
    private fun instChgColor(s: String): Int = when {
        s.contains("增持") || s.contains("新进") || s.contains("加仓") || s.contains("买入") -> Color.parseColor("#66BB6A")
        s.contains("减持") || s.contains("退出") || s.contains("清仓") || s.contains("减仓") -> Color.parseColor("#EF5350")
        s.contains("不变") || s.contains("—") || s.isBlank() -> Color.parseColor("#B0BEC5")
        else -> Color.parseColor("#80CBC4")
    }

    private fun suggColor(s: String): Int = when (s) {
        "买入", "埋伏", "低吸" -> Color.parseColor("#66BB6A")
        "关注" -> Color.parseColor("#FFD54F")
        "回避" -> Color.parseColor("#EF5350")
        else -> Color.parseColor("#B0BEC5")
    }

    private fun isMainBoard(code: String): Boolean {
        val bare = if (code.length >= 6) code.takeLast(6) else code
        return when (bare.take(3)) {
            "600", "601", "603", "605", "000", "001", "002", "003" -> true
            else -> false
        }
    }

    /** 非 A 股代码的市场标签（ETF 成分里会混进港美股，取不到 A 股实时价）。 */
    private fun nonAShareLabel(bare: String): String =
        if (bare.isNotEmpty() && bare.all { it.isDigit() }) "港股" else "美股"

    private fun prefixOf(bare: String): String {
        if (bare.isEmpty()) return "sh"
        return when (bare[0]) {
            '6' -> "sh"
            '0', '3' -> "sz"
            '4', '8' -> "bj"
            else -> "sh"
        }
    }

    private fun makeTab(ctx: Context, label: String, onClick: () -> Unit): TextView =
        TextView(ctx).apply {
            text = label; textSize = 12f; gravity = Gravity.CENTER
            setPadding(dp(10), dp(6), dp(10), dp(6)); setTextColor(Color.WHITE)
            background = android.graphics.drawable.GradientDrawable().apply {
                setColor(Color.parseColor("#37474F")); cornerRadius = dp(14).toFloat()
            }
            isClickable = true
            setOnClickListener { onClick() }
        }

    private fun updateTabHighlight() {
        tabViews.forEachIndexed { i, tv ->
            (tv.background as? android.graphics.drawable.GradientDrawable)
                ?.setColor(Color.parseColor(if (i == tabMode) "#6A1B9A" else "#37474F"))
        }
    }

    private fun todayLabel(): String = try {
        LocalDate.now().format(DateTimeFormatter.ofPattern("yyyy-MM-dd E", Locale.CHINA))
    } catch (_: Exception) { "—" }

    private fun hint(msg: String): TextView = TextView(requireContext()).apply {
        text = msg; textSize = 12f; setTextColor(Color.parseColor("#90A4AE"))
        setPadding(0, dp(8), 0, dp(8))
    }

    private fun title(msg: String): TextView = TextView(requireContext()).apply {
        text = msg; textSize = 12f; setTextColor(Color.parseColor("#FFB74D"))
        setPadding(0, dp(4), 0, dp(6))
    }

    private fun toast(msg: String) {
        android.widget.Toast.makeText(requireContext(), msg, android.widget.Toast.LENGTH_SHORT).show()
    }

    private fun dp(v: Int): Int = (v * requireContext().resources.displayMetrics.density).toInt()
}
