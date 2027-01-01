package com.chin.stockanalysis.strategy.trade

import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.text.Editable
import android.text.TextWatcher
import android.util.Log
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.EditorInfo
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.data.DividendScanner
import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
import com.chin.stockanalysis.util.StockSearch
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * 工作台「💰 高息」页（mode 10；2026-10-29 由「股息」更名「高息」，与 exe 同步）—— 2026-10-27 改为 **APK 端自算**。
 *
 * ## 控制条（与 ETF 页统一，2026-11-07 重构）
 * - **行1**：仅主板(Switch) | 时间 | spacer | 刷新
 * - **行2**：📊持仓成分 | 🌐可埋伏 | 🧧分红操作 | ✅精选 | spacer | 🔍搜索
 *
 * ## 各控件
 * - **仅主板**：只显示沪/深主板票（过滤创业板/科创板/北交所）。
 * - **刷新**：本机用 `DividendScanner.scan()` 现算（东财分红 + 腾讯实时价 + 设备端日线）。
 * - **持仓成分**：仅在「实仓」里的高息票（与 real_positions 取交集）。
 * - **可埋伏**：全部候选（默认），按股息率降序、≥5% 高息线与 2%~5% 参考段用分隔行隔开。
 * - **分红操作**（2026-11-08 改）：**针对高息精选候选**（不是实仓）——按评分给出的建议金额折算拟建仓手数，
 *   再算除权/红利税/填权概率/做T降本，回答「现在买这只高息票怎么操作收益最大」，见 [showHoldPlan]。
 * - **✅精选**：严苛高股息池（股息率≥4% + 连续分红≥5年 + 负债≤65% + 距52周高≤-15% + 经营现金流为正），
 *   一键写入股票池中心（user_watchlist, source=highdiv），自选页可按来源筛选。
 * - **🔍搜索**：模糊搜索（代码/名称/拼音/板块）。
 *
 * 口径与 exe「💰 高息」完全一致（打分 35/40/15/10，S≥70 A≥55 B≥42；股息率底线 2.0%
 * = 银行定存参考，未过**高息线 5.0%** 的只给 B 级并排在分隔线下方；pos60≤0.45 才算埋伏区）。
 */
class DividendWatchFragment : Fragment() {

    private var p = QuantUiKit.DARK
    // 2026-11-08：控制条统一走 QuantUiKit.radarBar（六页共用，禁止各页手写）
    private lateinit var rootScroll: ScrollView
    private lateinit var inner: LinearLayout
    private lateinit var tableHost: LinearLayout
    private lateinit var statusTv: TextView
    private lateinit var dwBar: QuantUiKit.RadarBar

    private var scanning = false
    private var doc: JSONObject? = null
    private var highDivDoc: JSONObject? = null
    /** 数据来源：apk=本机扫描 / pc=PC 下发（dividend_watch.json）。状态行会标注。 */
    private var docSource = "apk"
    /** 自动扫描只触发一次，防止空数据 → 扫描 → 仍空 → 再扫描 的死循环。 */
    private var onlyMain: Boolean
        get() = QuantWorkbenchState.mainBoardOnly
        set(v) { QuantWorkbenchState.mainBoardOnly = v }
    private var mode = 1                  // 0=持仓成分 1=可埋伏 2=精选 3=全部(取消埋伏过滤)（-1=分红操盘卡片）
    private var holdPlanShown = false
    private var searchActive = false
    private var searchQuery = ""
    // 2026-11-09 用户需求：点表头排序（首点=降序 → 再点=升序 → 三点=取消）；排序时平铺不分组
    private var sortIdx = -1
    private var sortAsc = false
    /** 列索引 → JSON 键（排序键）。 */
    private val sortKeys = arrayOf(
        "grade", "name", "code", "sector", "price", "div_yield", "div_fin_ratio", "pos60", "dist52w",
        "grade_score", "state_score", "suggest_amount", "div_yield", "debt", "dist52w_adj", "ocf",
        "payout", "dist52w_adj", "high52_adj", "tt_hint"
    )
    /** 数值列（按数字比，其余按字符串比）。 */
    private val numericSortCols = setOf(4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18)
    private var holdingsCodes: Set<String> = emptySet()

    /**
     * 2026-11-07：严苛标准列（股息率≥4% / 负债≤65% / 距52周高≤-15% / 经营现金流为正 / 派息率 30~70%）。
     * 2026-12-02 用户口径：「年≥5」列删除（连续分红年数对选票几乎无区分度，已在评分里按连续性计分）；
     * 「投资比」紧跟股息率，表头短名，全称见表格下方备注。
     */
    private val cols = listOf(
        "级", "名称", "代码", "板块", "现价", "股息率", "投资比", "pos60", "距高①", "综合分",
        "状态", "建议买入", "息≥4%", "债%", "距≤-15", "现流+", "派息%",
        "叠距高②", "叠高/低②", "做T提示"
    )
    private val widths = intArrayOf(
        // 2026-12-02：投资比紧跟股息率；做T提示在最后
        26, 56, 66, 46, 48, 48, 48, 40, 42, 36, 60, 48, 32, 42, 36, 28, 38,
        46, 62, 96
    )

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        p = QuantUiKit.DARK
        // 与因子页同构：根 View = 整屏不透明容器；ScrollView 不设 fillViewport
        // （短内容/空结果也不会被拉伸挤到页面中间）。
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor(p.bg))
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT
            )
        }
        rootScroll = ScrollView(ctx).apply { isFillViewport = false }
        inner = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(6), dp(10), dp(24))
        }
        rootScroll.addView(
            inner,
            ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
            )
        )
        // 2026-11-09 用户需求③：高息页下拉刷新（本机扫描）
        // 2026-12-13：统一走公共 attachLazyRefresh（与抄底/雷达/因子同一入口）
        root.addView(
            com.chin.stockanalysis.strategy.trade.ui.QuantUiKit.attachLazyRefresh(ctx, rootScroll) { scanLocal() },
            ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT
            )
        )

        // ① 统一控制条（2026-11-08 用户定稿，公共函数 QuantUiKit.radarBar）
        //   行1：持仓成分  仅主板●  pos120●  🔍  埋伏   ……   刷新
        //   行2：精选  分红操作   ← 只有高息页有这一行
        //   不再显示日期（用户口径：彻底删掉）
        dwBar = QuantUiKit.radarBar(
            ctx,
            onlyMain = onlyMain,
            onOnlyMain = { c -> onlyMain = c; renderContent() },
            holdSelected = mode == 0,
            onHold = { selectMode(0) },
            onAmbush = { selectMode(1) },
            // 2026-12-19：埋伏已高亮时再点一次 → 取消埋伏过滤，回「全部候选」(mode 3)。
            onAmbushCancel = { selectMode(3) },
            onSearchText = { q ->
                searchQuery = q
                searchActive = q.isNotEmpty()
                if (!holdPlanShown) renderContent()
            },
            searchHint = "代码/名称/拼音/板块 · 输入即筛选",
            actions = listOf(
                "精选" to { if (mode == 2) selectMode(1) else selectMode(2) },
                "分红操作" to { showHoldPlan() }
            ),
            onPos120 = { renderContent() }
        )
        inner.addView(dwBar.root, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ))
        updateTab()

        statusTv = TextView(ctx).apply {
            textSize = 10.5f
            setTextColor(Color.parseColor(p.subText))
            setPadding(0, dp(2), 0, dp(6))
        }
        inner.addView(statusTv)

        tableHost = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        inner.addView(tableHost)

        loadLocal()
        refreshHoldings()
        return root
    }

    // ── 切页刷新 ──
    override fun onResume() {
        super.onResume()
        if (::tableHost.isInitialized) loadLocal()
    }

    override fun onHiddenChanged(hidden: Boolean) {
        super.onHiddenChanged(hidden)
        if (!hidden && ::tableHost.isInitialized) loadLocal()
    }

    // ── 通用 Tab / 动作按钮 ──
    private fun selectMode(m: Int) {
        mode = m
        holdPlanShown = false
        updateTab()
        if (m == 2) {
            if (highDivDoc == null) loadHighDiv() else renderContent()
        } else {
            renderContent()
        }
    }

    private fun updateTab() {
        if (!::dwBar.isInitialized) return
        when (mode) {
            2 -> { dwBar.setNone(); dwBar.setActionSelected(0) }      // 精选（行2 第1个动作）
            3 -> { dwBar.setNone(); dwBar.setActionSelected(-1) }    // 全部（取消埋伏，两个 tab 都不亮）
            -1 -> { dwBar.setNone(); dwBar.setActionSelected(-1) }    // 分红操盘卡片（都不亮）
            else -> { dwBar.setSelected(mode == 0); dwBar.setActionSelected(-1) }
        }
    }

    // ── 数据加载 ──
    /**
     * 2026-11-08 用户口径（三次强调）：「不要用 PC 传的数据，雷达下所有功能都改成 APK 自己算」。
     * → **删除 `dividend_watch.json`（PC 下发）回落**，只看本机 `dividend_local.json`：
     *   ① 有可用 rows（rows 非空）→ 直接渲染；
     *   ② 没有 / 是空文件 → 自动本机扫一次（只自动一次，防死循环）。
     * 本机扫描失败时 `DividendScanner.scan` 会沿用上次成功的 rows（stale=true），不会把表清空。
     */
    private fun loadLocal() {
        val ctx = requireContext()
        val local = CyclicalLowPosition.upgradeDoc(ctx, readDoc(DividendScanner.localFile(ctx)))
        doc = local
        docSource = "apk"
        renderContent()
        // 2026-12-13：统一判据 —— 有可用 rows 就只显示（等下拉），没有才自动扫一次
        if (!usable(local) && QuantUiKit.shouldAutoRefresh("dividend", false)) {
            scanLocal()
        }
    }

    private fun readDoc(f: File): JSONObject? = try {
        if (f.exists() && f.length() >= 4) JSONObject(f.readText()) else null
    } catch (e: Exception) {
        null
    }

    /** 可用 = rows 非空（空 rows 的 doc 只用来显示「为什么空」的错误原因）。 */
    private fun usable(d: JSONObject?): Boolean =
        d != null && (d.optJSONArray("rows")?.length() ?: 0) > 0

    /** 拉取实仓代码集合（持仓成分筛选用），拉完若处于持仓成分模式则重渲染。 */
    private fun refreshHoldings() {
        viewLifecycleOwner.lifecycleScope.launch {
            val pos = runCatching {
                StockDatabase.getInstance(requireContext()).realPositionDao().getAllActive()
            }.getOrDefault(emptyList())
            holdingsCodes = pos.map { bare(it.stockCode) }.toSet()
            if (mode == 0 && isAdded) renderContent()
        }
    }

    private fun scanLocal() {
        if (scanning) return
        scanning = true
        statusTv.text = "⟳ 正在本机扫描（分红接口 + 实时价 + 日线位置，约 10~30 秒）…"
        // 2026-11-08 用户报「刷新一下就没了」：原实现在扫描**开始前**就 removeAllViews()，
        // 扫描期间/失败时整张表直接空白。现在不动已有表，扫完（无论成功失败）都重新 render。
        viewLifecycleOwner.lifecycleScope.launch {
            try {
                val r = DividendScanner.scan(requireContext(), capital = 100000.0)
                doc = r
                // 日期由 render() 用 doc.data_date（本机日线最新交易日）回填，不再写「今天」
                renderContent()
            } catch (e: Exception) {
                Log.w(TAG, "本机扫描失败: ${e.message}")
                statusTv.text = "扫描失败（已保留上次结果）：${e.message}"
                renderContent()
            } finally {
                scanning = false
            }
        }
    }

    /** 严苛高股息池：扫描 + 写入股票池中心（user_watchlist, source=highdiv）。 */
    private fun loadHighDiv() {
        if (scanning) return
        scanning = true
        statusTv.text = "✅ 正在生成严苛高股息池（股息率≥4% + 连续分红≥5年 + 负债≤65% + 距52周高≤-15% + 经营现金流为正）…"
        tableHost.removeAllViews()
        viewLifecycleOwner.lifecycleScope.launch {
            try {
                val d = DividendScanner.scanHighDiv(requireContext())
                highDivDoc = d
                val n = DividendScanner.writeHighDivPool(requireContext(), d)
                statusTv.text = "✅ 已筛选 %d 只严苛高股息池并写入股票池中心（自选页可按来源 highdiv 筛选）".format(
                    d.optInt("n_hit", 0)
                )
                android.widget.Toast.makeText(
                    requireContext(), "已保存 $n 只到股票池中心", android.widget.Toast.LENGTH_SHORT
                ).show()
                if (isAdded && mode == 2) renderContent()
            } catch (e: Exception) {
                Log.w(TAG, "严苛高股息池失败: ${e.message}")
                statusTv.text = "严苛高股息池失败：${e.message}"
                tableHost.removeAllViews()
                tableHost.addView(
                    QuantUiKit.emptyHint(requireContext(), p, "严苛高股息池生成失败，请检查网络后重试")
                )
            } finally {
                scanning = false
            }
        }
    }

    // ── 渲染调度 ──
    private fun renderContent() {
        if (holdPlanShown) return   // 分红操盘卡片由 showHoldPlan 直接渲染
        val d = when (mode) {
            2 -> highDivDoc
            else -> doc
        }
        if (d == null) {
            tableHost.removeAllViews()
            tableHost.addView(
                QuantUiKit.emptyHint(
                    requireContext(), p,
                    if (mode == 2) "严苛高股息池尚未生成（点「✅精选」生成并写入股票池中心）"
                    else "点「刷新」在手机上现算一遍（约 10~30 秒，需本机有日线快照）。"
                )
            )
            return
        }
        render(d, cached = (mode != 2))
    }

    private fun render(obj: JSONObject, cached: Boolean) {
        tableHost.removeAllViews()
        val rows = obj.optJSONArray("rows") ?: JSONArray()
        val all = ArrayList<JSONObject>(rows.length())
        for (i in 0 until rows.length()) rows.optJSONObject(i)?.let { all.add(it) }
        if (onlyMain) all.retainAll { isMainBoard(it.optString("code")) }
        // 2026-12-06：可埋伏/精选 tab 统一叠加当日共振买点（龙头豁免）
        // 2026-12-19：mode 3 = 取消埋伏后回「全部候选」，不再叠共振闸。
        if (mode == 1 || mode == 2) all.retainAll {
            com.chin.stockanalysis.strategy.techsignal.ResonanceGate.pass(requireContext(), it.optString("code"))
        }
        // 2026-11-08 用户定稿：pos120 开 = 只留 pos120<0.5（板块高位直接筛掉）
        if (com.chin.stockanalysis.strategy.gate.BoardPosGate.on(requireContext()))
            all.retainAll { !com.chin.stockanalysis.strategy.gate.BoardPosGate.isHigh(requireContext(), it.optString("code")) }
        if (mode == 0 && holdingsCodes.isNotEmpty())
            all.retainAll { holdingsCodes.contains(bare(it.optString("code"))) }
        val list = if (searchActive && searchQuery.isNotBlank()) {
            StockSearch.rank(searchQuery, all) {
                listOf(it.optString("code"), it.optString("name"), it.optString("sector"))
            }.toMutableList()
        } else {
            all.toMutableList()
        }
        // 2026-11-11 用户需求⑥：默认按综合分 grade_score 降序（派息概率+股息率+距低位+
        // 距高位+板块前景）。state 只是状态标签，不参与排序。旧数据无综合分时回落 score。
        // 板块位置开启时仍作为小幅加减分叠加（0.5 折算，一票不删）。
        fun gs(o: org.json.JSONObject): Double =
            if (o.isNull("grade_score")) o.optDouble("score", 0.0)
            else o.optDouble("grade_score", 0.0)
        if (sortIdx < 0) {
            if (com.chin.stockanalysis.strategy.gate.BoardPosGate.on(requireContext())) {
                list.sortWith(compareByDescending<org.json.JSONObject> {
                    gs(it) + 0.5 * com.chin.stockanalysis.strategy.gate.BoardPosGate
                        .bonusOf(requireContext(), it.optString("code"))
                }.thenByDescending { it.optDouble("div_yield", 0.0) })
            } else {
                list.sortWith(compareByDescending<org.json.JSONObject> { gs(it) }
                    .thenByDescending { it.optDouble("div_yield", 0.0) })
            }
        } else {
            // 2026-11-09 用户需求：点表头排序（首次点=降序，再点=升序，第三次=取消），排序时平铺不分组
            sortList(list)
        }

        val gen = obj.optString("generated_at")
        // 2026-11-08：日期口径统一 ——「数据日期」优先 data_date，其次 generated_at，再退到第一行的交易日；
        // 并且标注来源（本机扫描 / PC 下发）与「本次刷新失败（显示上次数据）」，不再只显示一个孤立日期。
        val srcTag = if (docSource == "pc") "PC下发" else "本机"
        val stale = obj.optBoolean("stale", false)
        val dataDate = obj.optString("data_date").ifBlank {
            if (gen.length >= 10) gen.take(10)
            else (obj.optJSONArray("rows")?.optJSONObject(0)?.optString("date") ?: "")
        }
        val pool = obj.optInt("n_pool", 0)
        val skip = obj.optInt("skipped_no_bars", 0)
        val noDiv = obj.optInt("n_no_div", 0)
        val stSkip = obj.optInt("n_st", 0)
        val lowY = obj.optInt("n_low_yield", 0)
        val divErr = obj.optString("div_error")
        // 2026-11-08 用户定稿：第一行不再放日期（dateTv 已删），数据日期仍由状态行 gen 显示
        val tag = if (mode == 2) "严苛高股息池"
        else (if (mode == 3) "全部候选(未叠埋伏闸)" else if (cached) "结果" else "刚算完") +
              "·" + srcTag + (if (stale) "·本次刷新失败(显示上次)" else "")
        // 2026-11-08 用户报「高息只要一点几」：停在「✅精选」（严苛池：股息率≥4%+连红≥5年+
        // 负债≤65%+距52周高≤-15%+现金流为正）时天然只剩几只，很容易被当成「没数据」。
        // 命中很少时直接把去处写进状态行。
        val switchHint = if (mode == 2 && list.size < 5) " ｜ 严苛池条件极严，切『埋伏』看全量" else ""
        statusTv.text = "%s %s ｜ 池 %d ｜ 命中 %d ｜ 无价 %d ｜ 无分红 %d ｜ 息<2%% %d%s%s".format(
            tag, gen, pool, list.size, skip, noDiv, lowY, switchHint,
            when {
                divErr.isNotBlank() -> " ｜ ⚠ 分红接口失败：$divErr"
                stSkip > 0 -> " ｜ ST跳过 $stSkip"
                searchActive && searchQuery.isNotBlank() -> " ｜ 搜索:$searchQuery"
                else -> ""
            }
        ) + com.chin.stockanalysis.strategy.gate.BoardPosGate.statusHint(requireContext())
            .let { if (it.isNotBlank()) "\n" + it else "" } +
            (if (sortIdx >= 0) " ｜ 排序:${cols[sortIdx]} ${if (sortAsc) "↑" else "↓"}（再点切升序/取消）" else "")

        if (list.isEmpty()) {
            tableHost.addView(
                QuantUiKit.emptyHint(
                    requireContext(), p,
                    when {
                        divErr.isNotBlank() -> "分红数据源失败：$divErr（网络恢复后点「刷新」重算）"
                        mode == 0 -> "「持仓成分」筛选后为空（当前持仓里没有高息票，或持仓代码不匹配）"
                        searchActive -> "没有匹配「$searchQuery」的高息票"
                        skip >= pool && pool > 0 -> "池内 ${pool} 只全部拿不到现价（腾讯/东财行情都没返回），请检查网络后重试"
                        (skip + noDiv + lowY) > 0 -> "池 $pool 只里：无现价 $skip、近4年无分红记录 $noDiv、" +
                            "股息率<2% $lowY —— 所以 0 命中"
                        else -> "本次 0 只命中（都不在埋伏区，或本机缺日线数据）。"
                    }
                )
            )
            return
        }

        if (mode == 2) {
            // 严苛高股息池：单组 + 顶部说明
            tableHost.addView(
                QuantUiKit.note(
                    requireContext(), p,
                    "严苛高股息池：股息率≥4% + 连续分红≥5年 + 资产负债率≤65% + 距52周高≤-15% + 经营现金流为正（已写入股票池中心，自选页可按来源 highdiv 筛选）",
                    textSize = 10f, colorHex = p.tip
                )
            )
            var table = QuantUiKit.table(requireContext(), p, cols, widths, tableHost)
            for (o in list) table.addView(addRow(o))
            attachHeaderSort(table, cols)
        } else if (sortIdx >= 0) {
            // 排序模式：平铺单表，不打断分组
            val table = QuantUiKit.table(requireContext(), p, cols, widths, tableHost)
            for (o in list) table.addView(addRow(o))
            attachHeaderSort(table, cols)
        } else {
            // 2026-11-11：默认已按综合分降序，高息线上下会交错；再按股息率分段会来回
            // 插分隔行 → 改为平铺单表。想看高息线分段可点「股息率」表头排序。
            val table = QuantUiKit.table(requireContext(), p, cols, widths, tableHost)
            for (o in list) table.addView(addRow(o))
            attachHeaderSort(table, cols)
        }

        tableHost.addView(
            QuantUiKit.note(
                requireContext(), p,
                "口径（2026-11-08 起 5 维评分，与 PC 同步）：股息率(绝对)25 + 相对银行利息的超额收益15 + 位置35 + 距52周高(深跌)15 + 分红连续性10；" +
                    "股息率≥2% 入池（≈银行定存），≥5% 为「合格高息线」标签（不再硬压级）；评级完全由评分决定，" +
                    "低位高息票即便<5% 也可达 A 级/建议买入；pos60≤0.45 且距 52 周高≤-25% 属入场区；" +
                    "「建议买入」= 评分 × 资金档位；持有到 pos60≥0.85 再走（埋伏段做T是负贡献）。" +
                    "严苛列：息≥4%=当前TTM股息率≥4%；距≤-15/现流+ 绿✓；债%≤65 绿、>65 红；派息% 30~70 绿。" +
                    "投资比 = 股息分红投资比 = 累计现金分红 / 累计股权融资（IPO+定增+配股+可转债）：>1 绿（分红已覆盖融资）、≤1 红；显示「—」= 本机无融资明细，不是 0。" +
                    "高低点双口径：①「距高」= 原始纯价格；②「叠距高/叠高·低」= 叠加当日上证指数后" +
                    "等效的距高%与 52 周高低点（剥离大盘牛熊）。埋伏区/深度埋伏判定已改用②。",
                textSize = 10f, colorHex = p.tip
            )
        )
    }

    /** 2026-11-09：表头点按排序。首点=降序，再点=升序，第三点=取消（恢复默认股息率排序）。 */
    private fun attachHeaderSort(table: android.widget.TableLayout, cols: List<String>) {
        val head = table.getChildAt(0) as? android.widget.TableRow ?: return
        for (i in 0 until head.childCount) {
            val cell = head.getChildAt(i)
            // 2026-11-18：加升/降序方向箭头 —— 当前排序列显示 ↑(升序)/↓(降序)，其余列无箭头。
            // 与雷达/ETF/因子页方向约定统一：↑=升序(小→大)，↓=降序(大→小)。
            if (i < cols.size && cell is android.widget.TextView) {
                val base = cols[i]
                cell.text = base + when {
                    sortIdx == i && sortAsc -> " ↑"
                    sortIdx == i && !sortAsc -> " ↓"
                    else -> ""
                }
            }
            cell.setOnClickListener {
                if (sortIdx != i) { sortIdx = i; sortAsc = false }
                else if (!sortAsc) sortAsc = true
                else sortIdx = -1
                renderContent()
            }
        }
    }

    private fun gradeRank(g: String): Int = when (g) {
        "S" -> 3; "A" -> 2; "B" -> 1; else -> 0
    }

    private fun sortList(list: MutableList<JSONObject>) {
        if (sortIdx < 0 || sortIdx >= sortKeys.size) return
        val key = sortKeys[sortIdx]
        val cmp: Comparator<JSONObject> = when (sortIdx) {
            0 -> compareBy { gradeRank(it.optString("grade")) }
            in numericSortCols -> compareBy {
                val d = it.optDouble(key, Double.NaN)
                if (d.isNaN() || it.isNull(key)) -Double.MAX_VALUE else d
            }
            else -> compareBy { it.optString(key) }
        }
        val sorted = if (sortAsc) list.sortedWith(cmp) else list.sortedWith(cmp.reversed())
        list.clear(); list.addAll(sorted)
    }

    /** 单行：17 基础+严苛列 + 2 叠加指数列（②）。2026-12-02 删「年≥5」列。 */
    private fun addRow(o: JSONObject): android.widget.TableRow {
        val divY = o.optDouble("div_yield", 0.0)
        val debt = o.optDouble("debt", Double.NaN)
        val distRaw = o.optDouble("dist52w", Double.NaN)
        val distAdj = o.optDouble("dist52w_adj", Double.NaN)
        val dist = if (!distAdj.isNaN()) distAdj else distRaw     // 距高判定优先叠指数后值
        val ocf = o.optDouble("ocf", Double.NaN)
        val payout = o.optDouble("payout", 0.0)
        val posV = o.optDouble("pos60", Double.NaN)
        val highAdj = o.optDouble("high52_adj", Double.NaN)
        val lowAdj = o.optDouble("low52_adj", Double.NaN)
        val finRatio = com.chin.stockanalysis.util.LongValueTable
            .ratioOf(requireContext(), o.optString("code"))
        // 2026-11-08：🧭板块位置开启时名称后加 🧭（中位/高位票），不改列宽
        val gateTag = if (com.chin.stockanalysis.strategy.gate.BoardPosGate.on(requireContext()))
            com.chin.stockanalysis.strategy.gate.BoardPosGate.tagOf(requireContext(), o.optString("code"))
        else ""
        val vals = listOf(
            o.optString("grade"),
            o.optString("name") + gateTag,
            o.optString("code"),
            o.optString("sector"),
            fmt("%.2f", o.optDouble("price", Double.NaN)),
            fmt("%.2f%%", divY),
            if (finRatio == null) "—" else "%.2f".format(finRatio),
            if (posV.isNaN()) "—" else fmt("%.2f", posV),
            if (distRaw.isNaN()) "—" else fmt("%.0f%%", distRaw * 100),
            fmt("%.1f", if (o.isNull("grade_score")) o.optDouble("score", Double.NaN)
                        else o.optDouble("grade_score", Double.NaN)),
            o.optString("state"),
            fmt("%.0f", o.optDouble("suggest_amount", Double.NaN)),
            if (divY >= 4) "✓" else "✗",
            if (debt.isNaN()) "—" else "%.1f".format(debt),
            if (!dist.isNaN() && dist <= -0.15) "✓" else "✗",
            if (!ocf.isNaN() && ocf > 0) "✓" else "✗",
            if (payout > 0) "%.0f".format(payout) else "—",
            if (distAdj.isNaN()) "—" else fmt("%.0f%%", distAdj * 100),
            if (highAdj.isNaN() || lowAdj.isNaN()) "—" else "%.2f/%.2f".format(highAdj, lowAdj),
            o.optString("tt_hint")
        )
        val tr = QuantUiKit.row(
            requireContext(), p, vals, widths,
            aligns = intArrayOf(
                Gravity.CENTER, Gravity.START, Gravity.START, Gravity.CENTER,
                Gravity.END, Gravity.END, Gravity.END, Gravity.END, Gravity.END, Gravity.END,
                Gravity.CENTER, Gravity.END,
                Gravity.CENTER, Gravity.END, Gravity.CENTER, Gravity.CENTER, Gravity.END,
                Gravity.END, Gravity.END, Gravity.START
            ),
            colorOf = { idx, v ->
                when {
                    idx == 0 && v == "S" -> Color.parseColor(p.bad)
                    idx == 0 && v == "A" -> Color.parseColor(p.warn)
                    idx == 10 && v.contains("埋伏") -> Color.parseColor(p.ok)
                    idx == 10 && v.contains("观望") -> Color.parseColor(p.subText)
                    idx == 12 || idx == 14 || idx == 15 ->
                        Color.parseColor(if (v == "✓") p.ok else p.bad)
                    idx == 13 ->
                        Color.parseColor(if (debt.isNaN() || debt <= 65) p.ok else p.bad)
                    idx == 16 ->
                        Color.parseColor(if (payout > 0 && payout in 30.0..70.0) p.ok else p.text)
                    idx == 6 ->
                        if (finRatio == null) Color.parseColor(p.subText)
                        else Color.parseColor(if (finRatio > 1.0) p.ok else p.bad)
                    idx == 17 ->   // 叠距高②：越负（越埋伏）越绿，越接近 0（高位）越红
                        Color.parseColor(
                            if (v == "—") p.text
                            else {
                                val d = v.replace("%", "").toDoubleOrNull() ?: 0.0
                                when {
                                    d <= -20 -> p.ok
                                    d <= -10 -> p.warn
                                    else -> p.bad
                                }
                            }
                        )
                    else -> null
                }
            }
        )
        // 2026-11-13 用户口径：高息逐行点击跳股票详情页
        tr.isClickable = true
        tr.setOnClickListener {
            com.chin.stockanalysis.ui.StockDetailNavigator.navigateFromFragment(
                this@DividendWatchFragment, o.optString("code"), o.optString("name"))
        }
        return tr
    }

    // ── 🧧 分红操盘（2026-10-28：APK 本机自算，不再依赖 PC 上传/COS 下载）──
    /**
     * 🧧 分红操盘（2026-11-08 用户口径变更）
     *
     * 原来算的是**实仓持仓**的分红方案；改为算**高息精选候选 / 埋伏票**——
     * 即「如果现在按建议金额买进这只高息票，除权能拿多少、打多少税、填权概率多少、
     * 需不需要做T摊薄」，回答「怎么操作获取最大效益」。
     * 拟持手数 = 评分给出的建议金额 / 现价（向下取整到手），不读实仓。
     */
    private fun showHoldPlan() {
        val ctx = requireContext()
        mode = -1
        holdPlanShown = true
        updateTab()
        val src = doc ?: highDivDoc
        val rows = src?.optJSONArray("rows")
        if (rows == null || rows.length() == 0) {
            tableHost.removeAllViews()
            tableHost.addView(
                QuantUiKit.emptyHint(ctx, p, "还没有高息候选（先点「刷新」或「✅精选」算一遍）")
            )
            statusTv.text = "🧧 分红操盘：暂无可操作的高息候选"
            return
        }
        statusTv.text = "🧧 分红操盘（高息精选候选）：本机计算中…"
        viewLifecycleOwner.lifecycleScope.launch {
            try {
                // 候选排序：评级 S>A>B，再按评分降序；取前 8 只（够看够操作）
                val cands = (0 until rows.length()).mapNotNull { rows.optJSONObject(it) }
                    .sortedWith(
                        compareBy<JSONObject> {
                            when (it.optString("grade")) { "S" -> 0; "A" -> 1; else -> 2 }
                        }.thenByDescending { it.optDouble("score", 0.0) }
                    ).take(8)
                val today = LocalDate.now().toString()
                val holds = cands.map { o ->
                    val price = o.optDouble("price", 0.0)
                    val budget = o.optDouble("suggest_amount", 0.0).takeIf { it > 0 } ?: 10000.0
                    val qty = if (price > 0) {
                        ((budget / price / 100).toInt() * 100).coerceAtLeast(100)
                    } else 0
                    DividendScanner.HoldInput(
                        name = o.optString("name"),
                        bare = o.optString("code").takeLast(6),
                        qty = qty,
                        cost = price,          // 按现价建仓
                        buyDate = today,
                        price0 = price
                    )
                }.filter { it.qty > 0 }
                if (holds.isEmpty()) {
                    tableHost.removeAllViews()
                    tableHost.addView(QuantUiKit.emptyHint(ctx, p, "候选缺少现价，无法折算手数（请点刷新重算）"))
                    statusTv.text = "🧧 分红操盘：候选无现价"
                    return@launch
                }
                val cap = try {
                    HoldingsAccountStore.getCapital(ctx, HoldingsAccountStore.ID_MAIN)
                } catch (e: Exception) {
                    0.0
                }
                val d = DividendScanner.holdPlan(ctx, holds, cap)
                renderHold(d)
            } catch (e: Exception) {
                android.util.Log.e("DividendWatch", "分红操盘计算失败", e)
                statusTv.text = "分红操盘计算失败：${e.javaClass.simpleName}: ${e.message?.take(200)}"
            }
        }
    }

    private fun renderHold(doc: JSONObject) {
        tableHost.removeAllViews()
        val arr = doc.optJSONArray("cards")
        val n = arr?.length() ?: 0
        statusTv.text = "🧧 高息埋伏分红操盘 %d 只（拟建仓口径）｜ 生成 %s（红利税差别化：<1月20%% / 1月~1年10%% / ≥1年0）"
            .format(n, doc.optString("generated_at"))
        if (n == 0) {
            tableHost.addView(
                QuantUiKit.emptyHint(
                    requireContext(), p, "还没有分红方案数据（点「🧧 分红操盘」重算一次）"
                )
            )
            return
        }
        for (i in 0 until n) {
            val c = arr!!.optJSONObject(i) ?: continue
            val name = c.optString("name")
            val bare = c.optString("bare")
            val qty = c.optDouble("qty", 0.0)
            val cost = c.optDouble("cost", 0.0)
            val price = c.optDouble("price", 0.0)
            val pnl = c.optDouble("pnl_pct", 0.0)
            tableHost.addView(TextView(requireContext()).apply {
                val titleName = if (name.isBlank()) bare else "$name $bare"
                text = "🧧 %s ｜ %d股 成本%.3f→现价%.3f（%s） %+.1f%%".format(
                    titleName, qty.toInt(), cost, price, c.optString("price_src"), pnl)
                textSize = 12.5f
                setTypeface(typeface, android.graphics.Typeface.BOLD)
                setTextColor(Color.parseColor(if (pnl >= 0) p.up else p.down))
                setPadding(0, dp(if (i == 0) 2 else 10), 0, dp(3))
            })
            val lines = ArrayList<String>()
            if (c.optBoolean("div_pending")) {
                lines.add("🧾 下次除权 %s ｜ 每股派息 %.4f 元（股息率 %.2f%%）".format(
                    c.optString("next_ex_date"), c.optDouble("dps_next"),
                    c.optDouble("div_yield")))
                lines.add("💰 按现持仓能拿：税前 %.0f → 税后 %.0f 元（红利税 %d%%%s）".format(
                    c.optDouble("gross_div"), c.optDouble("net_div"), c.optInt("tax_rate"),
                    if (c.optString("tax_free_day").isNotBlank())
                        "，免税日 " + c.optString("tax_free_day") else ""))
                lines.add("⚠️ 除权参考价 %.3f（=现价−派息），那天跌是机械除权，别当破位".format(
                    c.optDouble("ex_ref_price")))
                val fp = c.optJSONObject("fill_prob")
                lines.add("📈 填权概率 5/10/20日 = %s/%s/%s%%".format(
                    fp?.optString("5") ?: "-", fp?.optString("10") ?: "-", fp?.optString("20") ?: "-"))
            } else {
                lines.add("🧾 最近已除权 %s ｜ 派息 %.4f 元/股（年化股息率 %.2f%%）".format(
                    c.optString("last_ex_date"), c.optDouble("dps_next"),
                    c.optDouble("div_yield")))
                if (c.optDouble("gross_div") > 0) {
                    lines.add("💰 若按本次派息再持一年：约 税前 %.0f / 税后 %.0f 元（税 %d%%）".format(
                        c.optDouble("gross_div"), c.optDouble("net_div"), c.optInt("tax_rate")))
                }
            }
            lines.add("🔁 做T摊薄：近20日振幅中位 %.2f%%，动1/3仓一次约降本 %.0f 元%s".format(
                c.optDouble("amp20"), c.optDouble("one_t_benefit"),
                if (c.optInt("t_times_needed") > 0)
                    "，摊平约需 %d 次".format(c.optInt("t_times_needed")) else "（已浮盈，增厚）"))
            val sug = c.optInt("suggest_lots", 0)
            val bat = c.optInt("batch_lots", 0).coerceAtLeast(1)
            if (sug > 0) {
                lines.add("🛒 建议买入 %d手｜目标 %d手 / 现有 %d手｜分 3 批，每批约 %d手".format(
                    sug, c.optInt("target_lots", 0), c.optInt("hold_lots", 0), bat))
            } else {
                lines.add("🛒 现有 %d手已达目标 %d手 → 不追加（有闲钱优先小仓做T降本）".format(
                    c.optInt("hold_lots", 0), c.optInt("target_lots", 0)))
            }
            lines.add("🎯 " + c.optString("tt_hint"))
            if (c.optString("note").isNotBlank()) lines.add("ℹ️ " + c.optString("note"))
            lines.add("👉 点这一行直接看做T方案（低吸/高抛价 + 股数）")
            tableHost.addView(TextView(requireContext()).apply {
                text = lines.joinToString("\n")
                textSize = 11f
                setTextColor(Color.parseColor(p.subText))
                setLineSpacing(dp(3).toFloat(), 1f)
                setPadding(dp(2), 0, dp(2), dp(2))
                isClickable = true
                setOnClickListener { showTPlan(c) }
            })
        }
    }

    /** 点击卡片 → 直接弹「做T 方案」。 */
    private fun showTPlan(c: JSONObject) {
        val name = c.optString("name")
        val bare = c.optString("bare")
        val price = c.optDouble("price")
        val amp = c.optDouble("amp20")
        val tLow = c.optDouble("t_low", price * 0.99)
        val tHigh = c.optDouble("t_high", price * 1.01)
        val tQty = c.optInt("t_qty", 100)
        val sb = StringBuilder()
        sb.append("现价 %.3f ｜ 近20日振幅中位 %.2f%%\n".format(price, amp))
        sb.append("低吸挂单 %.3f（-%.2f%%）\n".format(tLow, (1 - tLow / price) * 100))
        sb.append("高抛挂单 %.3f（+%.2f%%）\n".format(tHigh, (tHigh / price - 1) * 100))
        sb.append("每次 %d 股（约 %.0f 元）\n".format(tQty, tQty * tLow))
        sb.append("一进一出价差约 %.0f 元/次（未扣费约 0.35%%）\n".format((tHigh - tLow) * tQty))
        if (amp < 2.5) sb.append("\n⚠ 振幅 <2.5%：做T空间不足，可不做（回测：窄幅做T是负贡献）\n")
        val pcRange = try {
            TPlanCache.rangeFor(bare)
        } catch (e: Exception) {
            null
        }
        if (!pcRange.isNullOrBlank()) sb.append("\n次日预测区间：").append(pcRange)
        val sug = c.optInt("suggest_lots", 0)
        if (sug > 0) sb.append("\n\n🛒 另：建议买入 %d手（分 3 批，每批 %d手）"
            .format(sug, c.optInt("batch_lots", 0).coerceAtLeast(1)))
        android.app.AlertDialog.Builder(requireContext())
            .setTitle("🎯 %s %s 做T方案".format(name, bare))
            .setMessage(sb.toString())
            .setPositiveButton("知道了", null)
            .show()
    }

    // ── 小工具 ──
    private fun dividerRow(text: String): View {
        val ctx = requireContext()
        return TextView(ctx).apply {
            this.text = text
            textSize = 9.5f
            setTextColor(Color.parseColor(p.warn))
            setPadding(dp(6), dp(3), dp(6), dp(3))
            background = GradientDrawable().apply {
                setColor(Color.parseColor("#1E2530"))
                setStroke(1, Color.parseColor(p.warn))
            }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(4); bottomMargin = dp(2) }
        }
    }

    private fun bare(code: String): String = if (code.length > 6) code.takeLast(6) else code

    private fun isMainBoard(code: String): Boolean {
        // 2026-12-13：统一走 BoardUtils
        return com.chin.stockanalysis.util.BoardUtils.isMainBoard(code)
    }

    private fun fmt(f: String, v: Double): String =
        if (v.isNaN()) "—" else String.format(java.util.Locale.US, f, v)

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    companion object {
        private const val TAG = "DividendWatch"
        // 与 DividendScanner.HIGH_DIV_YIELD / MIN_DIV_YIELD 同值（改一处必须同步）
        private const val HIGH_YIELD_LINE = 5.0
        private const val LOW_YIELD_LINE = 2.0
    }
}
