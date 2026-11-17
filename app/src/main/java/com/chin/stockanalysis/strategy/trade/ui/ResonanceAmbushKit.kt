package com.chin.stockanalysis.strategy.trade.ui

import android.content.Context
import android.graphics.Color
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.stock.database.UserWatchlistEntity
import com.chin.stockanalysis.strategy.ResonanceAlgo
import com.chin.stockanalysis.strategy.gate.BenchGate
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * ## 强共振「埋伏」扫描 + 面板（2026-11-16 用户需求①，股池四页签共用）
 *
 * 口径（用户原话）：找**近 1~3 个交易日出现强共振买入信号、但股价没怎么涨**的股票
 * （甚至随大盘一起下跌），或**当日刚出强共振信号**的票；先显示信号最新的，
 * 不同交易日中间隔开。可一键加入自选（source=resonance_ambush）。
 *
 * 单一来源：扫描器 + 面板 + 加自选只在本文件实现，龙头/行业/概念/备选池四页只持有一个
 * [Controller]，点「埋伏」调 [Controller.show]、点「持仓成分」调 [Controller.hide]。
 *
 * 数据源约束：只扫**本机** daily_snapshot（APK 本机口径），不读任何 PC 下发候选名单。
 * 强共振判定直接复用 [ResonanceAlgo.resonance]（=做T闸同一实现，避免双端口径分裂）。
 */
object ResonanceAmbushKit {

    const val MAX_GAIN_PCT = 3.0      // 仅展示用（涨幅不再筛选，用户口径）
    const val LOOKBACK_DAYS = 0       // 2026-11-16 用户最终口径：**只看交易日当天**（前几日太远不要）
    const val MIN_RESONANCE = 3       // ≥3 个信号同日共振才显示

    data class Hit(
        val code: String,
        val name: String,
        val price: Double,
        val signalDate: String,
        val gainPct: Double,        // 信号日涨幅（原列）
        val buyCount: Int,          // 买共振信号数
        val benchText: String,
        val latestGainPct: Double = 0.0,  // 2026-11-17：最新交易日涨幅（表格新增列）
        val score: Int = 0                // 2026-11-17：综合排序分（共振×10 + 涨幅惩罚）
    )

    data class Group(val date: String, val hits: List<Hit>)

    data class ScanResult(val groups: List<Group>, val scanned: Int, val note: String)

    /** 扫描本机全池。所有重活在 IO 线程。 */
    suspend fun scan(ctx: Context): ScanResult = withContext(Dispatchers.IO) {
        val db = StockDatabase.getInstance(ctx.applicationContext)
        val dao = db.dailySnapshotDao()
        // 2026-11-17 修复「华贸物流 603128 无共振信号」：该票不在 kline_store 727 池，
        // 本机日线为空 → getAllCodes 扫不到。补数：用户自选里本机日线不足 40 根的票，
        // 联网补近 2 年日线（限量 30 只，避免首次进入埋伏页长时间等待）。
        var replenished = 0
        try {
            val watch = db.userWatchlistDao().getAll().map { it.stockCode }.distinct().take(30)
            val fetcher = com.chin.stockanalysis.strategy.data.HistoricalDataFetcher(ctx.applicationContext)
            val endDate = java.time.LocalDate.now()
            val startDate = endDate.minusDays(800)
            for (wc in watch) {
                if (dao.getByCode(wc, 40).size >= 40) continue
                val (fetched, _) = fetcher.fetchOneStock(wc, startDate, endDate)
                if (fetched.isNotEmpty()) { dao.insertAll(fetched); replenished++ }
            }
        } catch (e: Exception) {
            android.util.Log.w("ResonanceAmbush", "自选日线补数失败: ${e.message}")
        }
        val codes = try { dao.getAllCodes() } catch (_: Exception) { emptyList() }
        if (codes.isEmpty()) {
            return@withContext ScanResult(emptyList(), 0, "⚠ 本机无日线数据（kline_universe 未同步）")
        }
        val hits = mutableListOf<Hit>()
        // 基准状态最多算 3 次（科创50/创业板/上证），避免每只票都查一次指数日线
        val benchCache = HashMap<String, String>()
        var scanned = 0
        for (code in codes) {
            val snaps = try {
                dao.getByCode(code, 80).sortedBy { it.date }
            } catch (_: Exception) { emptyList() }
            if (snaps.size < 40) continue
            scanned++
            val n = snaps.size
            // 2026-11-16 用户口径：埋伏只是「详情页共振 + 一个涨幅过滤」，共振算法必须**完全一致**。
            // 直接用详情页的 TechSignalEngine.evaluate + TechChartKit.resonanceStrength（图上红圈同源），
            // 得到逐日买共振强度图（key=bar下标, value=不同信号数，>=2 算共振），不再用 ResonanceAlgo。
            val bars = ResonanceAlgo.toBars(snaps)
            val outcome = com.chin.stockanalysis.strategy.techsignal.TechSignalEngine
                .evaluate(bars, com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Sig.values().toSet())
                ?: continue
            // 2026-11-16 用户最终口径：
            //   埋伏 = 最近 1~3 日出现 **≥3 信号同日共振买** 且 **无卖出信号**；不看涨幅。
            //   用 resonanceStrengthRaw（不 compress）——避免簇代表日漂移把 4 天前的共振算进窗口
            //   （潞安环能 11-09 的2信号共振就被错误算进近3日）。≥2 命中全池26%太泛，用户要求≥3。
            val (buyMap, sellMap) = TechChartKit.resonanceStrengthRaw(outcome, n)
            val lowest = maxOf(0, n - 1 - LOOKBACK_DAYS)
            val lastBuyD = (n - 1 downTo lowest).firstOrNull { (buyMap[it] ?: 0) >= MIN_RESONANCE }
            val lastSellD = (n - 1 downTo lowest).firstOrNull { (sellMap[it] ?: 0) >= MIN_RESONANCE }
            if (lastBuyD == null) continue                       // 近3日无 ≥3 信号共振买
            if (lastSellD != null && lastSellD > lastBuyD) continue  // 最新共振是卖 → 排除
            val d = lastBuyD
            val strength = buyMap[d] ?: 0
            val sigDate = snaps[d].date
            val sigClose = snaps[d].close
            val gain = if (d >= 1 && sigClose > 0 && snaps[d - 1].close > 0) {
                (sigClose / snaps[d - 1].close - 1.0) * 100.0   // 仅展示：共振日相对前一日涨幅
            } else 0.0
            val last = snaps.last()
            // 2026-11-17：最新交易日涨幅（表格新增列）+ 综合排序分
            val latestGain = if (n >= 2 && snaps[n - 2].close > 0) {
                (last.close / snaps[n - 2].close - 1.0) * 100.0
            } else 0.0
            val score = strength * 10 - kotlin.math.abs(latestGain).toInt().coerceAtMost(50)
            val benchCode = com.chin.stockanalysis.strategy.trade.PositionAdvice.boardIndex(code).first
            val bench: String = benchCache[benchCode] ?: try {
                BenchGate.evaluate(ctx.applicationContext, code, last.name).text
            } catch (_: Exception) { "" }.also { benchCache[benchCode] = it }
            hits.add(Hit(code, last.name, last.close, sigDate, gain, strength, bench,
                latestGainPct = latestGain, score = score))
        }
        // 按信号交易日分组（日期倒序 = 最新在前），组内按涨幅升序（越没涨/跌得越多越靠前）
        val groups = hits.groupBy { it.signalDate }
            .toSortedMap(compareByDescending { it })
            .map { (date, list) -> Group(date, list.sortedBy { it.gainPct }) }
        val replenishNote = if (replenished > 0) " · 已补自选日线 $replenished 只" else ""
        val note = if (groups.isEmpty())
            "今日无「≥${MIN_RESONANCE}信号共振买且无卖」的票$replenishNote"
        else "扫描 $scanned 只 · 今日命中 ${hits.size} 只（≥${MIN_RESONANCE}信号共振买且无卖）$replenishNote"
        ScanResult(groups, scanned, note)
    }

    /** 排序列：默认按共振信号数降序；点表头切换升/降。 */
    private enum class SortKey(val label: String) {
        RESONANCE("共振"), GAIN("涨幅"), PRICE("现价"), CODE("代码"), DATE("信号日"), NAME("股票")
    }

    /**
     * 2026-11-17 用户口径：埋伏表格加表头「股票 代码 涨幅 共振（现价/信号日）」，
     * 支持点任意列排序。为让排序生效，取消原「按信号日分组」，全部平铺，信号日作为一列。
     */
    fun buildPanel(ctx: Context, r: ScanResult, onOpen: (Hit) -> Unit, onAdd: (Hit) -> Unit): View {
        val scroll = android.widget.ScrollView(ctx).apply {
            isVerticalScrollBarEnabled = false
            setBackgroundColor(Color.parseColor("#0E1116"))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.MATCH_PARENT)
        }
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(ctx, 8), dp(ctx, 8), dp(ctx, 8), dp(ctx, 24))
        }
        scroll.addView(box, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))

        val allHits = r.groups.flatMap { it.hits }
        box.addView(TextView(ctx).apply {
            text = "🔥 共振埋伏 · ${r.note}\n≥${MIN_RESONANCE}指标共振买 + 无卖出 · 点表头排序 / 点行进详情"
            textSize = 11f; setTextColor(Color.parseColor("#FFB74D"))
            setPadding(dp(ctx, 4), 0, dp(ctx, 4), dp(ctx, 8))
        })
        if (allHits.isEmpty()) {
            box.addView(TextView(ctx).apply {
                text = "😴 ${r.note}\n可稍后下拉刷新，或调低共振阈值后再看。"
                textSize = 12f; setTextColor(Color.parseColor("#90A4AE"))
                setPadding(dp(ctx, 8), dp(ctx, 24), dp(ctx, 8), dp(ctx, 24))
            })
            return scroll
        }

        // 表头行（可点击排序）+ 箭头提示
        val headRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.parseColor("#1C2A3A"))
            setPadding(dp(ctx, 6), dp(ctx, 7), dp(ctx, 6), dp(ctx, 7))
        }
        val rowsBox = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        var sortKey = SortKey.RESONANCE
        var desc = true

        fun render() {
            rowsBox.removeAllViews()
            val sorted = allHits.sortedWith(
                compareBy<Hit> { h ->
                    when (sortKey) {
                        SortKey.RESONANCE -> h.buyCount
                        SortKey.GAIN -> h.latestGainPct
                        SortKey.PRICE -> h.price
                        SortKey.CODE -> h.code.takeLast(6)
                        SortKey.DATE -> h.signalDate
                        SortKey.NAME -> h.name
                    }
                }.let { if (desc) it.reversed() else it }
            )
            for (h in sorted) rowsBox.addView(buildTableRow(ctx, h, onOpen, onAdd))
        }

        for (key in SortKey.values()) {
            val w = when (key) {
                SortKey.NAME -> 92f; SortKey.CODE -> 58f; SortKey.GAIN -> 60f
                SortKey.RESONANCE -> 52f; SortKey.PRICE -> 58f; SortKey.DATE -> 56f
            }
            headRow.addView(TextView(ctx).apply {
                text = key.label
                textSize = 10f; setTextColor(Color.parseColor("#FFD54F"))
                gravity = Gravity.CENTER; isClickable = true
                layoutParams = LinearLayout.LayoutParams(dp(ctx, w.toInt()),
                    ViewGroup.LayoutParams.WRAP_CONTENT)
                setOnClickListener {
                    if (sortKey == key) desc = !desc
                    else { sortKey = key; desc = true }
                    render()
                }
            })
        }
        headRow.addView(TextView(ctx).apply {
            text = "＋"; textSize = 11f; setTextColor(Color.parseColor("#69F0AE"))
            gravity = Gravity.CENTER
            layoutParams = LinearLayout.LayoutParams(dp(ctx, 20), ViewGroup.LayoutParams.WRAP_CONTENT)
        })
        box.addView(headRow)
        box.addView(rowsBox)
        render()   // 默认按共振数降序
        return scroll
    }

    /** 表格数据行（与表头列宽一一对应）。 */
    private fun buildTableRow(
        ctx: Context, h: Hit, onOpen: (Hit) -> Unit, onAdd: (Hit) -> Unit
    ): View {
        val row = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(ctx, 6), dp(ctx, 7), dp(ctx, 6), dp(ctx, 7))
            background = GradientDrawable().apply { setColor(Color.parseColor("#121A24")) }
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(ctx, 3) }
            isClickable = true
            setOnClickListener { onOpen(h) }
        }
        fun cell(text: String, w: Int, color: String, size: Float = 10f): TextView =
            TextView(ctx).apply {
                this.text = text; textSize = size; setTextColor(Color.parseColor(color))
                gravity = Gravity.CENTER
                layoutParams = LinearLayout.LayoutParams(dp(ctx, w),
                    ViewGroup.LayoutParams.WRAP_CONTENT)
            }
        val resColor = if (h.buyCount >= 4) "#FF5252" else if (h.buyCount >= 3) "#FF8A65" else "#546E7A"
        val gainColor = if (h.latestGainPct <= 0) "#69F0AE" else "#FFB74D"
        row.addView(cell(h.name, 92, "#FFFFFF"))
        row.addView(cell(h.code.takeLast(6), 58, "#90A4AE"))
        row.addView(cell("%+.2f%%".format(h.latestGainPct), 60, gainColor))
        row.addView(cell("🔥${h.buyCount}", 52, resColor))
        row.addView(cell("%.2f".format(h.price), 58, "#CFD8DC"))
        row.addView(cell(h.signalDate.takeLast(5), 56, "#78909C"))
        row.addView(TextView(ctx).apply {
            text = "＋"; textSize = 15f; setTextColor(Color.parseColor("#69F0AE"))
            gravity = Gravity.CENTER; isClickable = true
            layoutParams = LinearLayout.LayoutParams(dp(ctx, 20),
                ViewGroup.LayoutParams.WRAP_CONTENT)
            setOnClickListener { onAdd(h) }
        })
        return row
    }

    private fun dp(ctx: Context, v: Int) = QuantUiKit.dp(ctx, v)

    /**
     * 页签控制器：在列表容器位置插入同名覆盖层，show/hide 切换。
     * 一个页签持有一个实例，四个页签行为完全一致。
     */
    class Controller(
        private val fragment: Fragment,
        private val root: LinearLayout,
        private val anchor: View
    ) {
        private var overlay: View? = null
        private var showing = false

        fun show() {
            if (!fragment.isAdded) return
            if (showing) { hide(); return }
            showing = true
            anchor.visibility = View.GONE
            if (overlay == null) {
                val lp = anchor.layoutParams
                val w = lp?.width ?: LinearLayout.LayoutParams.MATCH_PARENT
                val h = lp?.height ?: 0
                val wt = (lp as? LinearLayout.LayoutParams)?.weight ?: 1f
                overlay = LinearLayout(fragment.requireContext()).apply {
                    orientation = LinearLayout.VERTICAL
                    setBackgroundColor(Color.parseColor("#0E1116"))
                    layoutParams = LinearLayout.LayoutParams(w, h, wt)
                }
                val idx = root.indexOfChild(anchor).coerceAtLeast(0)
                root.addView(overlay, idx)
                val ctx = fragment.requireContext()
                val status = TextView(ctx).apply {
                    text = "⏳ 扫描本机全池近 ${LOOKBACK_DAYS} 日强共振信号…"
                    textSize = 12f; setTextColor(Color.parseColor("#90A4AE"))
                    setPadding(dp(ctx, 12), dp(ctx, 12), dp(ctx, 12), dp(ctx, 12))
                }
                (overlay as LinearLayout).addView(status)
                fragment.viewLifecycleOwner.lifecycleScope.launch {
                    val r = scan(ctx)
                    if (!fragment.isAdded || overlay == null) return@launch
                    val panel = buildPanel(ctx, r,
                        onOpen = { h ->
                            com.chin.stockanalysis.ui.StockDetailNavigator.navigateFromFragment(
                                fragment, h.code, h.name, h.price, 0.0
                            )
                        },
                        onAdd = { h -> addToWatchlist(ctx, h) }
                    )
                    (overlay as LinearLayout).removeAllViews()
                    (overlay as LinearLayout).addView(panel)
                }
            }
            overlay?.visibility = View.VISIBLE
        }

        fun hide() {
            showing = false
            overlay?.visibility = View.GONE
            anchor.visibility = View.VISIBLE
        }

        private fun addToWatchlist(ctx: Context, h: Hit) {
            fragment.viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                try {
                    val today = java.time.LocalDate.now().toString()
                    val dao = StockDatabase.getInstance(ctx.applicationContext).userWatchlistDao()
                    val exists = dao.getByCode(h.code)
                    if (exists != null) {
                        withContext(Dispatchers.Main) { Toast.makeText(ctx, "${h.name} 已在自选", Toast.LENGTH_SHORT).show() }
                        return@launch
                    }
                    dao.insertAll(listOf(UserWatchlistEntity(
                        stockCode = h.code, stockName = h.name, source = "resonance_ambush",
                        addedDate = today, buyPrice = 0.0, scoreAtAdd = 0,
                        status = "WATCHING", notes = "强共振埋伏(信号${h.signalDate})"
                    )))
                    withContext(Dispatchers.Main) { Toast.makeText(ctx, "✅ ${h.name} 已加入自选", Toast.LENGTH_SHORT).show() }
                } catch (e: Exception) {
                    withContext(Dispatchers.Main) { Toast.makeText(ctx, "加入失败：${e.message}", Toast.LENGTH_SHORT).show() }
                }
            }
        }
    }
}
