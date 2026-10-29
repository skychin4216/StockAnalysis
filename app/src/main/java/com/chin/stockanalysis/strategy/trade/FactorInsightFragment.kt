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
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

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
    private lateinit var tableHost: LinearLayout

    // 2026-10-29：全池打分结果缓存 —— 切页回来不重复扫 700 只（1 小时内复用）
    private var uniCache: List<UniRow>? = null
    private var uniCacheAt = 0L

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
        rootScroll = ScrollView(ctx).apply {
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
            )
            setBackgroundColor(if (embedded) Color.TRANSPARENT else Color.parseColor(p.bg))
            isFillViewport = true
        }
        inner = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            if (embedded) setPadding(0, 0, 0, 0) else setPadding(dp(10), dp(10), dp(10), dp(24))
        }
        rootScroll.addView(inner)

        codeEdt = EditText(ctx).apply {
            hint = "代码，如 600188 / sz002156"
            textSize = 13f
            inputType = InputType.TYPE_CLASS_TEXT
            setSingleLine()
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        if (!embedded) {
            // 2026-10-29 用户口径：「查看因子」文字按钮 → 输入框 + 右侧 ↩︎ 图标（点图标即查，不加宽按钮）
            val titleRow = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
            }
            titleRow.addView(codeEdt)
            titleRow.addView(Button(ctx).apply {
                text = "↩︎"
                textSize = 15f
                setTextColor(Color.parseColor(p.accent))
                // 只包住图标本身：压掉默认 minHeight/minWidth 与按钮背景
                minHeight = 0; minimumHeight = 0; minWidth = 0; minimumWidth = 0
                setPadding(dp(8), dp(2), dp(2), dp(2))
                background = null
                setOnClickListener { calc() }
            })
            inner.addView(titleRow)
            // 键盘回车/搜索键同样触发查询
            codeEdt.imeOptions = EditorInfo.IME_ACTION_SEARCH
            codeEdt.setOnEditorActionListener { _, actionId, _ ->
                if (actionId == EditorInfo.IME_ACTION_SEARCH || actionId == EditorInfo.IME_ACTION_DONE) {
                    calc(); true
                } else false
            }
        }

        statusTv = TextView(ctx).apply {
            textSize = 10.5f
            setTextColor(Color.parseColor(p.subText))
            setPadding(0, dp(2), 0, dp(6))
        }
        inner.addView(statusTv)

        tableHost = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        inner.addView(tableHost)

        if (!embedded) {
            inner.addView(QuantUiKit.note(
                ctx, p,
                "口径：全部用本机日线（daily_snapshot）离线计算，分位=当前值在近 250 日同类值中的百分位。" +
                    "分位 ≥80 标红、≤20 标绿：极端值才是信息，中间值不必看。",
                textSize = 10f, colorHex = p.tip
            ))
        }

        statusTv.text = "输入代码，点右侧 ↩︎（或键盘回车）查看因子"
        // 2026-10-29：支持被「股票详情页」内嵌 —— 传入代码即自动出结果（无需再点「查看因子」）。
        // 注意 calc() 走 viewLifecycleOwner，必须等 onCreateView 返回后才能调，故 post 到消息队列。
        if (embedded) {
            codeEdt.setText(preset)
            codeEdt.isEnabled = false        // 内嵌场景固定标的，避免误改
            if (arguments?.getBoolean(ARG_AUTO, true) != false) {
                rootScroll.post { if (isAdded && view != null) calc() }
            }
        } else {
            // 2026-10-29 用户需求：不输代码时，搜索框下方默认出「全池综合打分」三段表
            // （>0 偏多 / =0 中性 / <0 回避，段间加分隔行）；输入代码后仍是单票画像。
            rootScroll.post { if (isAdded && view != null) scanUniverse() }
        }
        return rootScroll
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
    private fun scanUniverse() {
        val cached = uniCache
        if (cached != null && System.currentTimeMillis() - uniCacheAt < 3600_000L) {
            renderUniverse(cached)      // 1 小时内复用，避免每次切页都扫 700 只
            return
        }
        val appCtx = requireContext().applicationContext
        statusTv.text = "全池扫描中…（本机日线全样本）"
        viewLifecycleOwner.lifecycleScope.launch {
            val res = withContext(Dispatchers.IO) {
                try {
                    val dao = StockDatabase.getInstance(appCtx).dailySnapshotDao()
                    val date = dao.getAvailableDates(1).firstOrNull() ?: return@withContext null
                    var codes = dao.getStockCodesByDate(date).toMutableList()
                    runCatching {
                        val f = java.io.File(appCtx.filesDir, "kline_universe.txt")
                        if (f.exists()) {
                            val list = f.readLines().map { it.trim() }.filter { it.isNotBlank() }
                            if (list.size > codes.size) codes = list.toMutableList()
                        }
                    }
                    if (codes.isEmpty()) return@withContext null
                    val total = codes.size
                    val out = ArrayList<UniRow>()
                    var i = 0
                    for (raw in codes) {
                        i++
                        if (i % 50 == 0) {
                            val p2 = i
                            withContext(Dispatchers.Main) {
                                if (isAdded) statusTv.text = "全池扫描中… $p2/$total"
                            }
                        }
                        val code = fullCode(raw)
                        val bars = runCatching { dao.getByCode(code, 320) }.getOrDefault(emptyList())
                            .sortedBy { it.date }
                        val rows = factorRows(bars) ?: continue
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
                    out
                } catch (e: Exception) {
                    Log.w("FactorInsight", "全池扫描失败: ${e.message}")
                    null
                }
            }
            if (!isAdded) return@launch
            if (res == null) {
                statusTv.text = "全池扫描失败：本机还没有日线数据（先做一次数据同步）"
                return@launch
            }
            uniCache = res
            uniCacheAt = System.currentTimeMillis()
            renderUniverse(res)
        }
    }

    private fun lastOr0(s: List<Double>): Double = s.lastOrNull()?.takeIf { !it.isNaN() } ?: 0.0

    /** 三段渲染：>0 偏多 / =0 中性 / <0 回避；每段之间插一条分隔行（与高息页同版式）。 */
    private fun renderUniverse(all: List<UniRow>) {
        val ctx = requireContext()
        tableHost.removeAllViews()
        val pos = all.filter { it.score > 0 }.sortedByDescending { it.score }
        val zero = all.filter { it.score == 0 }
        val neg = all.filter { it.score < 0 }.sortedBy { it.score }
        statusTv.text = ("全池 %d 只 ｜ >0：%d ｜ =0：%d ｜ <0：%d"
            + " ｜ 输入代码可看单票因子画像").format(all.size, pos.size, zero.size, neg.size)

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
            tableHost.addView(dividerRow(title))
            if (list.isEmpty()) {
                tableHost.addView(
                    QuantUiKit.note(ctx, p, "（本段 0 只）", colorHex = p.subText, textSize = 10.5f)
                )
                return
            }
            val cap = 40
            val t = QuantUiKit.table(ctx, p, cols, widths, tableHost)
            for (r in list.take(cap)) {
                val sv = r.score
                t.addView(
                    QuantUiKit.row(
                        ctx, p,
                        listOf(
                            r.name, r.code.takeLast(6), "%.2f".format(r.price),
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
                tableHost.addView(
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
    }

    /** 分段分隔行（高息页同观感：细边框 + 高亮文字，不加 ▶/▼ 三角）。 */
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
        val rows = pack.rows
        statusTv.text = "${pack.code} 因子画像（%d 个因子，分位=近250日百分位）".format(rows.size)

        // ── ① 基本行情（表头 + 一行数据）──
        val headCols = listOf("名称", "代码", "现价", "MA5", "MA10", "MA60", "高息", "周期")
        val headW = intArrayOf(52, 52, 50, 44, 44, 44, 50, 58)
        val head = QuantUiKit.table(ctx, p, headCols, headW, tableHost)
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

        // ── ② 因子明细：因子 | 当前 | 分位 | 参数 | 备注 ──
        val cols = listOf("因子", "当前", "分位", "参数", "备注")
        val widths = intArrayOf(64, 64, 44, 130, 118)
        val table = QuantUiKit.table(ctx, p, cols, widths, tableHost)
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
        tableHost.addView(TextView(ctx).apply {
            text = "📌 综合打分 $score → $verdict\n" +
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
