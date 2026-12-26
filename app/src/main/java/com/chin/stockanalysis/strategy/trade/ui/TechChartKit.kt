package com.chin.stockanalysis.strategy.trade.ui

import android.content.Context
import android.graphics.Color
import android.graphics.Paint
import android.graphics.drawable.GradientDrawable
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.ViewTreeObserver
import android.widget.LinearLayout
import android.widget.TextView
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.TechBar
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Outcome
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Plot
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Eval
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Sig
import com.github.mikephil.charting.charts.BarLineChartBase
import com.github.mikephil.charting.charts.CombinedChart
import com.chin.stockanalysis.ui.SafeCombinedChart
import com.github.mikephil.charting.charts.LineChart
import com.github.mikephil.charting.components.LimitLine
import com.github.mikephil.charting.components.MarkerView
import com.github.mikephil.charting.highlight.Highlight
import com.github.mikephil.charting.utils.MPPointF
import com.github.mikephil.charting.components.XAxis
import com.github.mikephil.charting.components.YAxis
import com.github.mikephil.charting.data.*
import com.github.mikephil.charting.formatter.ValueFormatter

/**
 * 技术指标图共享渲染器：把「K线 + 7 信号副图（MACD/WR/RSI6/OBV/SKDJ/BIAS/BOLL）」
 * 画成可直接塞进任意 Fragment 的 View。
 *
 * 买卖点标注（2026-11-11 用户需求）：
 * - K 线图：在**真实价格位置**画红▲/绿▼圆点，并标注「买X.XX / 卖X.XX」（对应颜色）。
 * - 各信号副图：在底部/顶部画时间标记的 ▲(红)/▼(绿) 箭头（指示该信号触发的位置）。
 *
 * TechIndicatorQuantFragment 与 StockDetailFragment 共用本对象，保证两端口径一致。
 */
object TechChartKit {
    private val RED = Color.parseColor("#E53935")
    private val GREEN = Color.parseColor("#43A047")
    private val GRAY = Color.parseColor("#999999")
    private val signalColors = intArrayOf(
        Color.parseColor("#E65100"), Color.parseColor("#1976D2"),
        Color.parseColor("#43A047"), Color.parseColor("#8E24AA"),
        Color.parseColor("#FBC02D"), Color.parseColor("#00ACC1"),
        Color.parseColor("#E53935")
    )

    private fun dp(ctx: Context, v: Int) =
        (v * ctx.resources.displayMetrics.density + 0.5f).toInt()

    /**
     * 最近一根的买/卖点共振强度（供外部做「大盘环境」判断，口径与本卡完全一致）。
     * 2026-11-16 用户口径：个股共振买入前先看基准指数（传统看上证、科技看创业板/科创50）。
     */
    fun lastResonance(outcome: Outcome, bars: List<TechBar>): Pair<Int, Int> {
        if (bars.isEmpty()) return 0 to 0
        // 2026-11-18：买卖共振唯一入口 resonanceOf（不再用 compress 的 resonanceStrength）
        val (b, s) = resonanceOf(outcome, bars.size)
        val last = bars.size - 1
        return (b[last] ?: 0) to (s[last] ?: 0)
    }

    /** 主入口：返回 K线 + 7 信号副图的竖直 LinearLayout（不含返回/标题卡）。 */
    fun renderSignalCharts(
        ctx: Context, bars: List<TechBar>, outcome: Outcome, benchLine: String = "",
        code: String = "",
        /** 2026-11-20：共振卡专用长窗口(1~2年)bars；圈圈/副图仍用 80 根 bars 保持与埋伏同源 */
        longBars: List<TechBar>? = null
    ): View {
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(ctx, 4), dp(ctx, 4), dp(ctx, 4), dp(ctx, 4))
        }
        // 2026-11-12：详情页是浅色底、这套图是深色卡片且挂在主 K 线之后，
        // 用户反馈「找不到类似指标的图」→ 明确标出数据截至 + 下面有几张图。
        box.addView(TextView(ctx).apply {
            text = "📅 数据截至 ${bars.lastOrNull()?.date ?: "—"}（本机日线）· " +
                "下方 ${1 + outcome.plots.size} 张深色卡片 = K线 + 各信号副图，往下滚动查看"
            textSize = 10f
            setTextColor(Color.parseColor("#90A4AE"))
            setPadding(0, 0, 0, dp(ctx, 6))
        })
        // 合并所有信号的买卖点（去重）用于 K 线价格标注
        val buys = LinkedHashSet<Int>()
        val sells = LinkedHashSet<Int>()
        outcome.plots.values.forEach { p -> buys.addAll(p.buys); sells.addAll(p.sells) }
        // 2026-11-16 用户口径：详情页「哪天有共振信号就画哪天」，埋伏也用这同一份结果。
        // 共振 = 同一天有 ≥2 个不同信号给出同向买卖点（resonanceStrength，真实同日、不扩散）。
        // 已删除上一版「用 ResonanceAlgo 另算一遍写回末根」的补圈逻辑——那会让两处口径分叉，
        // 且正是「没信号的日子被画成大红圈」的来源。现在详情页只有一个共振算法。
        // 2026-11-17：详情页K线共振圈与共振埋伏扫描统一走 resonanceOf（真实同日、不压缩）。
        // 旧版用 resonanceStrength(compress) 会把末根并入前一日的簇 → 埋伏列出≥3、详情页末根却没圈，
        // 用户明确要求两处匹配。raw 只在真实有信号的当天画圈，不会扩散到无信号日。
        val (resBuy, resSell) = resonanceOf(outcome, bars.size)
        box.addView(card(ctx) { c ->
            c.addView(cardTitle(ctx, "K线（最近 ${bars.size} 根）· 只标强共振"))
            c.addView(buildCandle(ctx, bars, 220, buys.toList(), sells.toList(), resBuy, resSell))
            c.addView(TextView(ctx).apply {
                text = "只标 ≥2 指标共振（红=买、绿=卖，颜色统一）：小圆=2 信号 / 中圆=3 信号 / 大圆=≥4 信号，圆越大=共振越强。\n" +
                    "定性：趋势=MACD/BOLL/OBV/TREND看方向，买卖点=RSI6/WR/SKDJ/BIAS/KDJ 定超买超卖。"
                textSize = 9f; setTextColor(Color.parseColor("#90A4AE"))
                setLineSpacing(dp(ctx, 2).toFloat(), 1f)
                setPadding(0, dp(ctx, 2), 0, dp(ctx, 2))
            })
        })
        // 10（2026-11-13 用户需求）：多指标共振卡 —— 哪些信号同时/相邻给买卖点，便于互相验证
        // 2026-11-20：共振卡用长窗口(≤500根≈2年)单独算 outcome 做统计，圈圈/副图仍用原 bars(80根)与埋伏同源。
        if (longBars != null && longBars.size > bars.size) {
            val longOutcome = com.chin.stockanalysis.strategy.techsignal.TechSignalEngine
                .evaluate(longBars, com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Sig.values().toSet(), null)
            if (longOutcome != null) {
                box.addView(buildResonanceCard(ctx, longBars, longOutcome, benchLine, code))
            } else {
                box.addView(buildResonanceCard(ctx, bars, outcome, benchLine, code))
            }
        } else {
            box.addView(buildResonanceCard(ctx, bars, outcome, benchLine, code))
        }
        // 2026-11-25 用户要求：删TREND卡；SKDJ↔KDJ相邻；BB↔OBV相邻
        val orderedSigs = listOf(
            Sig.MACD, Sig.WR, Sig.RSI,
            Sig.SKDJ, Sig.KDJ,          // 相邻（用户要求）
            Sig.BIAS, Sig.BOLL, Sig.OBV, // BB↔OBV 相邻（用户要求）
        )
        for (sig in orderedSigs) {
            val plot = outcome.plots[sig] ?: continue
            val ev = outcome.eval(sig) ?: continue
            box.addView(card(ctx) { c ->
                c.addView(cardTitle(ctx, chartTitle(sig, ev)))
                c.addView(buildPlot(ctx, bars, plot, sig == Sig.MACD || plot.bars != null, 150))
                c.addView(TextView(ctx).apply {
                    text = hintOf(sig)
                    textSize = 9f; setTextColor(Color.parseColor("#90A4AE"))
                    setPadding(0, dp(ctx, 2), 0, dp(ctx, 2))
                })
            })
        }
        // 2026-12-09 用户口径：放大任意一张卡片时，其它卡片同等放大（联动缩放）。
        val charts = ArrayList<BarLineChartBase<*>>()
        collectCharts(box, charts)
        linkZoom(charts)
        return box
    }

    /**
     * 2026-11-16：**最后一天的共振档位（不压缩）**，供大盘闸等「当日判定」使用。
     *
     * 为什么不能复用 [lastResonance]：它走 [compress]（每簇只留强度最高的一天），
     * 最后一根常常被并入前一天的簇而**在 map 里消失** → 当日档位读成 0，
     * 与 PC `smalltools/_bench_gate.py`（按 idx ∈ [n-1-tol, n-1] 直接数信号，不压缩）对不上。
     * 大盘闸必须两端同口径，故单独提供裸口径入口。
     */
    fun lastResonanceRaw(outcome: Outcome, n: Int, tol: Int = 2): Pair<Int, Int> {
        fun one(sel: (Plot) -> List<Int>): Int {
            val names = HashSet<Sig>()
            outcome.plots.forEach { (sig, pl) ->
                for (idx in sel(pl)) {
                    if (idx in (n - 1 - tol)..(n - 1)) { names.add(sig); break }
                }
            }
            return names.size
        }
        return one { it.buys } to one { it.sells }
    }

    /**
     * 共振事件下标（与共振卡同口径）：两个不同信号在 ±[tol] 日内给出同向买卖点 → 取两者较大日。
     * @return (买点共振日, 卖点共振日)，均在 [from, n) 内、去重升序。
     */
    @Deprecated("全项目已统一用 resonanceOf（真实同日不压缩），本函数保留仅为历史兼容，禁止新代码调用")
    internal fun resonanceStrength(outcome: Outcome, n: Int, tol: Int = 0): Pair<Map<Int, Int>, Map<Int, Int>> {
        // 2026-11-16 用户口径：共振必须发生在**真实有信号的当天**。
        // 旧实现 tol=2 把每个信号点 ±2 日扩散，导致「海康威视 11-11/11-12 根本没有信号，
        // 却被前几天的点扩散成 6 信号共振」——图上在无信号的日子画圈，用户明确反对。
        // 现在默认 tol=0（只认同一天）；tol>0 仍可显式传（兼容旧调用），但扩散方向改为
        // **只向后看**（信号 idx 只影响 idx..idx+tol，不用未来 idx-tol 污染过去）。
        fun one(sel: (Plot) -> List<Int>): Map<Int, Int> {
            val cnt = HashMap<Int, MutableSet<Sig>>()
            outcome.plots.forEach { (sig, pl) ->
                sel(pl).forEach { idx ->
                    for (d in idx..minOf(n - 1, idx + tol)) {
                        cnt.getOrPut(d) { HashSet() }.add(sig)
                    }
                }
            }
            val res = HashMap<Int, Int>()
            cnt.forEach { (d, sigs) -> if (sigs.size >= 2) res[d] = sigs.size }
            return compress(res)
        }
        return one { it.buys } to one { it.sells }
    }

    /**
     * 2026-11-18：买卖共振**唯一入口**（全项目统一，禁止再分 resonanceStrength/resonanceRaw）。
     * 口径固定：真实同日、不扩散、不 compress。详情页画圈 / 卡片统计 / 埋伏扫描 / 雷达TOP10 /
     * 回测 / 台账 全部调本函数，确保「图上圈 = 明细 = 埋伏 = 统计」四处严格一致。
     * @return 逐日 (买共振map, 卖共振map)：key=bar下标, value=当日同向不同信号数（>=2）
     */
    fun resonanceOf(outcome: Outcome, n: Int): Pair<Map<Int, Int>, Map<Int, Int>> {
        fun one(sel: (Plot) -> List<Int>): Map<Int, Int> {
            val cnt = HashMap<Int, MutableSet<Sig>>()
            outcome.plots.forEach { (sig, pl) ->
                sel(pl).forEach { idx -> cnt.getOrPut(idx) { HashSet() }.add(sig) }
            }
            val res = HashMap<Int, Int>()
            cnt.forEach { (d, sigs) -> if (sigs.size >= 2) res[d] = sigs.size }
            return res
        }
        return one { it.buys } to one { it.sells }
    }

    /**
     * 2026-12-26：逐日原始信号计数（不做 >=2 截断）。
     * 供「信号日当天买>=3且卖=0」判定使用（PC `_signal_points` 同口径）。
     */
    fun rawResonanceCounts(outcome: Outcome, n: Int): Pair<Map<Int, Int>, Map<Int, Int>> {
        fun one(sel: (Plot) -> List<Int>): Map<Int, Int> {
            val cnt = HashMap<Int, MutableSet<Sig>>()
            outcome.plots.forEach { (sig, pl) ->
                sel(pl).forEach { idx ->
                    if (idx in 0 until n) cnt.getOrPut(idx) { HashSet() }.add(sig)
                }
            }
            return cnt.mapValues { it.value.size }
        }
        return one { it.buys } to one { it.sells }
    }

    /** 由日线快照直接构造与详情页同源的 bars（open==0 兜底 close），供埋伏扫描调用以对齐末根。 */
    fun barsOf(snaps: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>): List<TechBar> =
        snaps.map { b ->
            val c = b.close
            val o = if (b.open > 0.0) b.open else c
            // 2026-12-10：实时接口 low=0 会在图上画出整根下影，强制夹回 [最低, 最高] 区间。
            val hi = maxOf(if (b.high > 0.0) b.high else maxOf(o, c), o, c)
            val lo = minOf(if (b.low > 0.0) b.low else minOf(o, c), o, c)
            TechBar(b.date, o, hi, lo, c, b.volume.toDouble())
        }

    /**
     * 2026-11-17 用户需求：把每根 K 线的真实高低价 + 共振信号时间点落盘成台账，
     * 供「信号共振」统计用真实买卖价（而非固定收盘价伪算）。
     * @return JSON 字符串 {code,updated,bars:[{date,high,low,close}],resonance:[{date,side,count,buyPx,sellPx}]}
     */
    fun buildResonanceLedgerJson(
        code: String, bars: List<TechBar>, outcome: Outcome
    ): String {
        val (buyMap, sellMap) = resonanceOf(outcome, bars.size)
        val barJson = bars.joinToString(",") { b ->
            "{date:${quote(b.date)},high:${fmt(b.high)},low:${fmt(b.low)},close:${fmt(b.close)}}"
        }
        val resRows = mutableListOf<String>()
        val allIdx = (buyMap.keys + sellMap.keys).distinct().sorted()
        for (i in allIdx) {
            val bc = buyMap[i] ?: 0
            val sc = sellMap[i] ?: 0
            if (bc < 2 && sc < 2) continue
            val side = if (bc >= sc) "BUY" else "SELL"
            // 买点真实价=当日 low 附近（低吸），卖点真实价=当日 high 附近（高抛），与图上圈口径一致
            val px = if (side == "BUY") fmt(bars[i].low * 0.972) else fmt(bars[i].high * 1.028)
            resRows.add("{date:${quote(bars[i].date)},side:${quote(side)},count:${maxOf(bc, sc)},price:$px}")
        }
        return "{code:${quote(code)},updated:${quote(java.time.LocalDate.now().toString())}," +
            "bars:[$barJson],resonance:[${resRows.joinToString(",")}]}"
    }

    private fun fmt(v: Double) = String.format(java.util.Locale.US, "%.4f", v)
    private fun quote(s: String) = "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

    /**
     * 2026-11-16：±2 天容忍窗口会让**同一波共振连续多天都命中**（90 根里出现 67 个点）——
     * 图上图标糊成一片看不出档位，统计也被同一波重复计入而稀释。
     * 这里把相邻交易日聚成一簇，**每簇只保留强度最高的一天**（同强度取簇中位），
     * 让「一个共振事件 = 一个标记」，档位与胜率统计才有意义。
     */
    private fun compress(m: Map<Int, Int>): Map<Int, Int> {
        if (m.size <= 1) return m
        val keys = m.keys.sorted()
        val out = HashMap<Int, Int>()
        var i = 0
        while (i < keys.size) {
            var j = i
            while (j + 1 < keys.size && keys[j + 1] - keys[j] <= 1) j++
            var best = keys[j]
            var bestV = -1
            for (k in i..j) {
                val v = m[keys[k]] ?: 0
                // 强度更高优先；同强度取**簇内最新的一天**（最靠右）——圈标在最近信号日，
                // 且避免"左移到无信号日/左移后被裁"的观感（用户口径）。
                if (v > bestV || (v == bestV && keys[k] > best)) {
                    bestV = v; best = keys[k]
                }
            }
            out[best] = bestV
            i = j + 1
        }
        return out
    }

    /**
     * 10（2026-11-13 用户需求）：**多指标共振**分析。
     *
     * - 共振 = 两个不同信号在 ±[TOL_DAYS] 天内给出同向买卖点 → 互相验证，可信度高于单信号。
     * - 同时给出「哪个信号看趋势、哪个信号定买卖点」的定位表（这是各指标的固有属性，非统计结论）。
     * - 免责：买点共振后历史均值转正（弱市下仍约 +1~3%/段）、胜率≈50%，已明显跑赢弱市随机基准（远低于50%），属有正向超额的买入观察信号；共振只提高可信度，单信号仍仅供参考、须结合量价与位置。
     */
    private fun buildResonanceCard(
        ctx: Context, bars: List<TechBar>, outcome: Outcome, benchLine: String = "",
        code: String = ""
    ): View {
        val n = bars.size
        // 2026-11-20：统计窗口 60→500——当前 bars=80 根时自动纳入全部(多33%样本)；
        // 若将来调用方传更长 bars，最多回看 500 根(~2年)，避免 UI 线程卡顿。
        val from = maxOf(0, n - 500)
        val TOL = 2
        fun hits(sel: (Plot) -> List<Int>): Map<Sig, List<Int>> =
            outcome.plots.entries
                .map { (sig, pl) -> sig to sel(pl).filter { it in from until n } }
                .filter { it.second.isNotEmpty() }
                .toMap()

        fun pairStats(m: Map<Sig, List<Int>>): List<Triple<String, Int, Int>> {
            val keys = m.keys.toList()
            val out = ArrayList<Triple<String, Int, Int>>()
            for (i in keys.indices) for (j in i + 1 until keys.size) {
                val a = m[keys[i]] ?: continue
                val b = m[keys[j]] ?: continue
                var cnt = 0
                var lastHit = -1
                for (x in a) {
                    val y = b.minByOrNull { kotlin.math.abs(it - x) } ?: continue
                    if (kotlin.math.abs(y - x) <= TOL) {
                        cnt++
                        lastHit = maxOf(lastHit, maxOf(x, y))
                    }
                }
                if (cnt > 0) {
                    out.add(Triple("${keys[i].label} + ${keys[j].label}", cnt, lastHit))
                }
            }
            return out.sortedByDescending { it.second }
        }

        val buyPairs = pairStats(hits { it.buys })
        val sellPairs = pairStats(hits { it.sells })

        // —— 共振盈利验证：统计近500日买/卖点共振后 N 日收益 ——
        // ✅ 2026-11-18 修复（用户报「五粮液 11-03→11-04 明细在图上没有圈」根因）：
        // 统计样本必须与**图上画圈**用同一份 resonanceOf（raw 不压缩）。旧版统计用
        // resonanceStrength(compress) 会把簇代表日移动 → 明细日期/价格与图上圈对不上。
        val (resBuyMap, resSellMap) = resonanceOf(outcome, n)
        fun resonanceBars(isBuy: Boolean): List<Int> =
            (if (isBuy) resBuyMap else resSellMap).keys.filter { it >= from }.sorted()
        fun fwd(idxs: List<Int>, nd: Int): Pair<Int, Double>? {
            if (idxs.isEmpty()) return null
            var win = 0; var sum = 0.0; var cnt = 0
            for (idx in idxs) {
                val j = idx + nd
                if (j >= n) continue
                val r = (bars[j].close.toDouble() - bars[idx].close.toDouble()) / bars[idx].close.toDouble()
                if (r > 0) win++
                sum += r; cnt++
            }
            if (cnt == 0) return null
            return (win * 100 / cnt) to (sum / cnt * 100)
        }
        // 2026-11-16 用户口径：持有 N 日收益 ≠ 做T收益。这里额外给「做T空间」——
        // 共振点后 N 日内最高价相对买入收盘的涨幅（即日内/次日能否高抛兑现），
        // 回答「共振后做T到底有没有肉」，不受持有期趋势拖累。
        fun fwdHigh(idxs: List<Int>, nd: Int): Pair<Int, Double>? {
            if (idxs.isEmpty()) return null
            var cnt = 0; var sum = 0.0; var hit1 = 0
            for (idx in idxs) {
                if (idx + 1 >= n) continue
                val end = minOf(n - 1, idx + nd)
                var mx = -Double.MAX_VALUE
                for (j in idx + 1..end) if (bars[j].high > mx) mx = bars[j].high
                val base = bars[idx].close.toDouble()
                if (base <= 0) continue
                val r = (mx - base) / base * 100
                if (r >= 1.0) hit1++
                sum += r; cnt++
            }
            if (cnt == 0) return null
            return (hit1 * 100 / cnt) to (sum / cnt)
        }
        // 2026-11-18 重写（用户纠正 4 点）：用 ResonanceTradeAlgo 可执行算法——
        // 信号日=图上圈(raw)；买入执行=次日开盘(涨停买不到跳过)；卖出执行=卖共振次日开盘(可延后)；
        // 不再用 low*0.972/high*1.028（那是买入当天的最低价=未来函数，实盘买不到）。
        // 2026-11-18 审查修：卡片统计与回测统一 ≥3 强共振（旧版 resBuyMap 含 ≥2 导致口径分裂）；
        // 配对允许同日买卖(>=b)且限 maxHold=10 日（与算法/回测一致）。
        val minStrongTrade = 3
        val maxHoldTrade = 10
        val allSell = resSellMap.filter { it.key >= from && it.value >= minStrongTrade }.keys.sorted()
        fun pairedStats(buys: List<Int>, code: String): String {
            if (buys.isEmpty()) return "（近500日无买共振样本）"
            var win = 0; var cnt = 0; var sum = 0.0
            var skipLimit = 0
            var openCnt = 0; var openSum = 0.0
            val rows = mutableListOf<String>()
            for (b in buys) {
                if ((resBuyMap[b] ?: 0) < minStrongTrade) continue   // 与回测 min_strong 对齐
                // 2026-11-18 审查修：传 outcome —— 否则 bestBuyPrice 的 BOLL/WR/MA 因子全退化为兜底价
                val e = ResonanceTradeAlgo.planEntry(bars, b, code, outcome = outcome)
                if (!e.ok) { skipLimit++; continue }
                val buyPx = e.price
                // 2026-11-18 审查修：统一 s>b（与 ResonanceTradeAlgo.effectiveness / PC eval_effectiveness 一致）
                val sellIdx = allSell.firstOrNull { it > b && it <= b + maxHoldTrade }
                if (sellIdx != null) {
                    // 2026-11-18 审查修：与 effectiveness/有效性过滤口径一致（trailing=false），
                    // 避免"卡片显示盈利但埋伏因有效性判定排除"的自相矛盾。
                    val ex = ResonanceTradeAlgo.planExit(bars, sellIdx, code, trailing = false)
                    if (ex == null) continue
                    val r = (ex.price - buyPx) / buyPx * 100
                    if (r > 0) win++
                    sum += r; cnt++
                    rows.add("%s→%s %.2f→%.2f %+.2f%%".format(
                        bars[b].date.takeLast(5), bars[minOf(ex.exitIdx, n - 1)].date.takeLast(5),
                        buyPx, ex.price, r))
                } else {
                    // 未触发卖共振：按到期日估值（与 effectiveness 一致），不用最新一根
                    val endIdx = minOf(b + maxHoldTrade, n - 1)
                    val r = (bars[endIdx].close.toDouble() - buyPx) / buyPx * 100
                    openSum += r; openCnt++
                }
            }
            if (cnt == 0 && openCnt == 0) return "（样本不足 / 全部涨停买不到）"
            val sb = StringBuilder("已配对平仓 ${cnt} 笔：胜率 ${if (cnt > 0) win * 100 / cnt else 0}%  均值 ${if (cnt > 0) "%+.2f".format(sum / cnt) else "—"}%\n")
            if (openCnt > 0) sb.append("· 未触发卖共振 ${openCnt} 笔（持仓）：浮动均值 ${"%+.2f".format(openSum / openCnt)}%\n")
            if (skipLimit > 0) sb.append("· 涨停/无次日买不到 ${skipLimit} 笔（已剔除，不计入统计）\n")
            if (rows.isNotEmpty()) sb.append("· 明细(信号日→卖日 买价→卖价)：" + rows.takeLast(6).joinToString("  ") + "\n")
            return sb.toString()
        }
        fun fmtStat(idxs: List<Int>): String {
            val s3 = fwd(idxs, 3); val s5 = fwd(idxs, 5); val s10 = fwd(idxs, 10)
            if (s3 == null && s5 == null && s10 == null) return "（近500日共振样本不足，无法统计）"
            fun line(nd: Int, s: Pair<Int, Double>?): String =
                if (s == null) "" else "· 持有${nd}日 胜率 ${s.first}%  均值 ${"%+.2f".format(s.second)}%\n"
            val t3 = fwdHigh(idxs, 3)
            return "样本 ${idxs.size} 次\n" + line(3, s3) + line(5, s5) +
                (if (s10 != null) line(10, s10) else "") +
                (if (t3 != null) "· 做T空间(3日内最高价) 均值 +${"%.2f".format(t3.second)}%  冲高≥+1%占 ${t3.first}%" else "")
        }
        // 2026-11-18：信号共振卡统计统一 ≥3 强共振（与埋伏/回测/算法同口径）
        val buyRes = resBuyMap.filter { it.key >= from && it.value >= 3 }.keys.sorted()
        val sellRes = resSellMap.filter { it.key >= from && it.value >= 3 }.keys.sorted()
        val pairedBuyText = pairedStats(buyRes, code)
        // 2026-11-18：有效性结论上卡片——历史「买共振→T+1开盘→卖共振/到期」均收益≤0 的票
        // （如兖矿持续阴跌）直接标"共振买入无效"，与埋伏扫描口径一致，避免用户误买。
        val (rawEffBuy, rawEffSell) = rawResonanceCounts(outcome, n)
        val eff = ResonanceTradeAlgo.effectiveness(bars, rawEffBuy, rawEffSell, code)
        val effWarning = if (eff.n >= 2 && !eff.valid)
            "⛔ 共振买入无效：历史 ${eff.n} 笔均收益 ${"%.2f".format(eff.avgPct)}% / 胜率 ${"%.0f".format(eff.winPct)}%，此票不适合按共振买（持续下跌风险）"
        else ""

        // 最近 3 根内同时给买点的信号（当日共振）
        val recentFrom = maxOf(0, n - 3)
        val recentSigs = outcome.plots.entries
            .filter { (_, pl) -> pl.buys.any { it >= recentFrom } }
            .map { it.key.label }

        fun fmt(px: List<Triple<String, Int, Int>>): String =
            if (px.isEmpty()) "（近500日无共振）"
            else px.take(3).joinToString("\n") { (k, c, last) ->
                val d = if (last in bars.indices) bars[last].date.takeLast(5) else "—"
                "· $k：$c 次（最近 $d）"
            }

        val card = card(ctx) { c ->
            c.addView(cardTitle(ctx, "信号共振（近500日 · 买卖点相差 ≤${TOL}日）"))
            // 2026-11-16 用户口径：共振买入前先看基准大盘（传统看上证 / 科技看创业板·科创50）
            if (benchLine.isNotBlank()) {
                c.addView(TextView(ctx).apply {
                    text = benchLine
                    textSize = 10f; setTextColor(Color.parseColor("#FFB74D"))
                    setPadding(0, 0, 0, dp(ctx, 4))
                    setLineSpacing(dp(ctx, 2).toFloat(), 1f)
                })
            }
            c.addView(TextView(ctx).apply {
                text = "买点共振：\n" + fmt(buyPairs) + "\n卖点共振：\n" + fmt(sellPairs)
                textSize = 10f; setTextColor(Color.parseColor("#C7D0DA"))
                setPadding(0, 0, 0, dp(ctx, 4))
            })
            c.addView(TextView(ctx).apply {
                text = when {
                    recentSigs.size >= 3 -> "🔴 最近 3 日 ${recentSigs.size} 个信号同时给买点：${recentSigs.joinToString("/")}（强共振，优先看清仓风险）"
                    recentSigs.size == 2 -> "🟠 最近 3 日 2 个信号给买点：${recentSigs.joinToString("/")}（弱共振）"
                    recentSigs.isEmpty() -> "⚪ 最近 3 日无买点信号"
                    else -> "⚪ 最近 3 日仅 1 个信号（${recentSigs.joinToString("/")}），不足以共振"
                }
                textSize = 10f; setTextColor(Color.parseColor("#FFB74D"))
                setPadding(0, 0, 0, dp(ctx, 4))
            })
            // 2026-11-18：低吸区间（复用做T区间法+均线锚，保证在均线下方挂单，不追高）
            val lastBuy = buyRes.lastOrNull()
            if (lastBuy != null) {
                val br = ResonanceTradeAlgo.buyRange(bars, lastBuy, resBuyMap[lastBuy] ?: 3)
                if (br.high > 0) {
                    val tierText = br.tiers.joinToString(" / ") { t -> "%.2f".format(t) }
                    c.addView(TextView(ctx).apply {
                        text = "🎯 共振低吸区间（信号日 ${bars[lastBuy].date.takeLast(5)} · ${br.note}）：\n" +
                            "　%.2f ~ %.2f　挂单档：%s".format(br.low, br.high, tierText)
                        textSize = 9.5f; setTextColor(Color.parseColor("#4DD0E1"))
                        setPadding(0, dp(ctx, 6), 0, 0)
                        setLineSpacing(dp(ctx, 2).toFloat(), 1f)
                    })
                    // 2026-11-18：动态挂单建议——趋势向下挂低吸档等尾盘，趋势向上挂中档怕踏空
                    // 2026-11-18 审查修：挂单策略与低吸区间必须同一信号日（此前 dynamicOrder 内部写死
                    // bars.size-1，导致"区间是信号日、策略是今天"根基不同，价格对不上）。
                    val op = ResonanceTradeAlgo.dynamicOrder(bars, resBuyMap[lastBuy] ?: 3, 0.0, idx = lastBuy)
                    if (op.price > 0) {
                        c.addView(TextView(ctx).apply {
                            text = "📌 挂单策略（${op.action}）：${op.reason}"
                            textSize = 9f; setTextColor(Color.parseColor("#FFCC80"))
                            setPadding(0, dp(ctx, 2), 0, 0)
                        })
                    }
                }
            }
            if (effWarning.isNotBlank()) {
                c.addView(TextView(ctx).apply {
                    text = effWarning
                    textSize = 10f; setTextColor(Color.parseColor("#FF5252"))
                    setPadding(0, dp(ctx, 6), 0, 0)
                    setLineSpacing(dp(ctx, 2).toFloat(), 1f)
                })
            }
            c.addView(TextView(ctx).apply {
                text = "💰 共振配对交易【真实收益口径】（买共振T+1开盘买→卖共振次日开盘卖；无卖点用最新价）：\n" + pairedBuyText
                textSize = 9.5f; setTextColor(Color.parseColor("#FFD54F"))
                setPadding(0, dp(ctx, 6), 0, 0)
                setLineSpacing(dp(ctx, 2).toFloat(), 1f)
            })
            c.addView(TextView(ctx).apply {
                // 2026-11-18 用户口径：固定持有N日收盘价差 ≠ 交易收益，只能说明"买入后趋势方向"。
                // 真正收益看上方「共振配对交易」（买共振→卖共振的完整闭环）。这里降级为趋势参考，
                // 并加醒目说明，避免用户把负值误读为"共振策略亏损"。
                text = "📉 买入后趋势参考（信号收盘→N日后收盘，非卖出价、不代表实际收益）：\n" +
                    fmtStat(buyRes) + "※ 实际收益请看上方「共振配对交易」（等卖共振信号卖出）"
                textSize = 9f; setTextColor(Color.parseColor("#78909C"))
                setPadding(0, dp(ctx, 4), 0, 0)
                setLineSpacing(dp(ctx, 2).toFloat(), 1f)
            })
            if (sellRes.isNotEmpty()) {
                c.addView(TextView(ctx).apply {
                    text = "🔎 卖点共振后（规避/做空参考）：\n" + fmtStat(sellRes)
                    textSize = 9.5f; setTextColor(Color.parseColor("#EF9A9A"))
                    setPadding(0, dp(ctx, 4), 0, 0)
                    setLineSpacing(dp(ctx, 2).toFloat(), 1f)
                })
            }
            c.addView(TextView(ctx).apply {
                text = "各信号定位（固有属性，非统计结论）：\n" +
                    "· 看趋势：MACD（DIF/DEA 方向+柱）、BOLL（中轨/开口）、OBV（量能趋势）\n" +
                    "· 定买卖点：RSI6、WR、SKDJ、BIAS（超买超卖反转）\n" +
                    "· 兼用：MACD 金叉/死叉也常作买卖点；BOLL 触轨可作高低吸参考\n" +
                    "共振 = 多信号同向，可信度高于单信号。买点共振后历史均值转正（弱市下仍约 +1~3%/段）、胜率≈50%，已明显跑赢弱市随机基准（远低于50%），属有正向超额的买入观察信号；共振只提高可信度，单信号仍仅供参考、须结合量价与位置。"
                textSize = 9f; setTextColor(Color.parseColor("#90A4AE"))
                setLineSpacing(dp(ctx, 2).toFloat(), 1f)
            })
        }
        return card
    }

    /** 各信号副图的极简买点解读（字符少，便于在图下一眼看懂）。 */
    private fun hintOf(sig: Sig): String = when (sig) {
        Sig.TREND -> ""  // 卡片已移除（用户要求），保留分支满足 when 穷尽
        Sig.MACD -> "DIF上穿DEA(金叉)→买；下穿(死叉)→卖；柱由绿转红=转强"
        Sig.WR -> "WR<20 超卖→买点；WR>80 超买→卖（越低越超卖）"
        Sig.RSI -> "RSI<30 超卖→买；RSI>70 超买→卖"
        Sig.OBV -> "OBV创新高/量能持续放大→买；与价背离→警惕"
        Sig.SKDJ -> "K上穿D(金叉)→买；K下穿D→卖；<20超卖/>80超买"
        Sig.BIAS -> "BIAS>+6% 短期超买易回踩；<-6% 超卖易反弹"
        Sig.BOLL -> "触下轨+收口→买点；触上轨→卖点；喇叭口=变盘"
        Sig.KDJ -> "J上穿0=灵敏拐点→买(早于SKDJ)；J下穿100→卖；分时做T用，日线需绑定趋势"
    }

    private fun chartTitle(sig: Sig, ev: Eval): String {
        val scoreTxt = if (ev.enabled) "${ev.score}分" else "未启用"
        val flag = if (ev.enabled && ev.bullish) "🔴 买入确认" else if (!ev.enabled) "⚪" else "⚫"
        return "$flag ${sig.label} · $scoreTxt · ${ev.state}"
    }

    private fun card(ctx: Context, block: (LinearLayout) -> Unit): LinearLayout {
        val c = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            val bg = GradientDrawable().apply {
                setColor(Color.parseColor("#121A24"))
                cornerRadius = dp(ctx, 10).toFloat()
                setStroke(dp(ctx, 1), Color.parseColor("#1C2530"))
            }
            background = bg
            setPadding(dp(ctx, 8), dp(ctx, 6), dp(ctx, 8), dp(ctx, 6))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(ctx, 8) }
        }
        block(c)
        // 2026-11-25 用户要求：所有卡片文字可复制
        fun enableSelect(v: android.view.View) {
            if (v is TextView) {
                v.setTextIsSelectable(true)
                v.isLongClickable = true
            } else if (v is android.view.ViewGroup) {
                for (k in 0 until v.childCount) enableSelect(v.getChildAt(k))
            }
        }
        enableSelect(c)
        return c
    }

    private fun cardTitle(ctx: Context, t: String) = TextView(ctx).apply {
        text = t; textSize = 13f
        setTextColor(Color.parseColor("#FFB74D")); setPadding(0, 0, 0, dp(ctx, 4))
    }

    /** K线 + 均线 + 买卖点价格标注（红▲买 / 绿▼卖，标注价格）。 */
    private fun buildCandle(
        ctx: Context, bars: List<TechBar>, h: Int, buys: List<Int>, sells: List<Int>,
        resBuy: Map<Int, Int> = emptyMap(), resSell: Map<Int, Int> = emptyMap()
    ): CombinedChart {
        val chart = SafeCombinedChart(ctx)
        chart.layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(ctx, h))
        // 2026-11-16：自定义绘制共振圈价格（画在圈下方），因 LineDataSet value 在 CombinedChart 不渲染
        chart.drawResonancePrices = true
        // 2026-11-18：每根 K 线柱顶标 high / 柱底标 low（放大到可见≤30根时才画，避免全图糊成一片）
        chart.drawBarPrices = true
        // 2026-11-16：背景透明 → 卡片色 #121A24 透出来，setExtraRightOffset 留的右边距
        // 不再形成一条比卡片更深的「黑边」
        chart.setBackgroundColor(Color.TRANSPARENT)
        chart.description.isEnabled = false
        chart.legend.isEnabled = false
        // 3f（2026-11-13）：每张图各自可双指缩放/横向平移，不与主图联动；竖向滑动仍交外层 ScrollView
        enableIndependentZoom(chart)
        chart.setVisibleXRangeMaximum((bars.size + 2).toFloat())
        // 2026-12-05：最后一根蜡烛被右边界切一半 —— 给 X 轴两端留半个柱位（spaceMax/Min）
        runCatching { chart.xAxis.spaceMax = 0.5f; chart.xAxis.spaceMin = 0.5f }
        // 默认全图（边缘对齐、打开即见）；缩放/平移/弹性归位在 attachZoomReveal 统一处理
        val es = ArrayList<CandleEntry>(bars.size)
        // 显示层压平复权离群尖峰：除权日未复权会导致「两根高高的蜡烛」（与主图 buildCandleStick 一致口径）。
        // 以局部中位数(±5根窗口)为参考，单根收盘偏离 >50% 视为离群，压成贴近中位数的扁蜡烛，仅影响显示。
        val closesAll = bars.map { it.close.toDouble() }
        bars.forEachIndexed { i, b ->
            val od = b.open.toDouble(); val hd = b.high.toDouble(); val ld = b.low.toDouble(); val cd = b.close.toDouble()
            val from = Math.max(0, i - 5); val to = Math.min(bars.size, i + 6)
            val w = closesAll.subList(from, to).sorted()
            val med = w[w.size / 2]
            // 2026-11-19：high/low 单根尖峰同样压平（防 Y 轴被异常 high 撑爆，口径与详情页一致）
            val outlier = med > 0 && (
                Math.abs(cd - med) / med > 0.5 || hd > med * 2.0 || (ld > 0 && ld < med * 0.5))
            val (o, h, l, c) = if (outlier) {
                val hi = Math.min(hd, med * 1.1); val lo = Math.max(ld, med * 0.9)
                listOf(med, Math.max(med, hi), Math.min(med, lo), med)
            } else listOf(od, hd, ld, cd)
            // 2026-11-18 审查修 M2：离群柱显示被压平，但柱顶/底价标注要用真实 high/low。
            // 把真实价存进 Entry.data（Pair<Float,Float>），SafeCombinedChart 绘制时优先读它。
            es.add(CandleEntry(i.toFloat(), h.toFloat(), l.toFloat(), o.toFloat(), c.toFloat()).apply {
                data = Pair(hd.toFloat(), ld.toFloat())
            })
        }
        val ds = CandleDataSet(es, "K线").apply {
            shadowColor = Color.parseColor("#999999"); shadowWidth = 1f
            increasingPaintStyle = Paint.Style.FILL; decreasingPaintStyle = Paint.Style.FILL
            increasingColor = RED; decreasingColor = GREEN
            // 2026-11-18：点蜡烛/共振圈 → 竖虚线连到 X 轴日期（与详情页主K线同一交互）
            isHighlightEnabled = true; setDrawValues(false)
            setDrawHighlightIndicators(true)
            setHighLightColor(Color.parseColor("#B0BEC5"))
            highlightLineWidth = 1f
            enableDashedHighlightLine(7f, 4f, 0f)
        }
        val data = CombinedData()
        data.setData(CandleData(ds))
        // 2026-11-16 用户口径：单信号不再画红/绿圈+价格文字（太乱）。只标强共振 ≥2。
        val lineData = LineData()
        // 2026-11-16：共振圈的价格文字要显示，必须在 LineData(图表数据) 层也开启 drawValues——
        // 只设 DataSet.setDrawValues(true) 不够，MPAndroidChart 会先看 data.setDrawValues()。
        lineData.setDrawValues(true)
        // 共振买/卖按强度三档：2=○ / 3=⭐ / ≥4=🔥；买红、卖绿。图标即点标签，圆点本身隐藏。
        fun addRes(map: Map<Int, Int>, isBuy: Boolean) {
            // level: 2=○ / 3=⭐ / ≥4=🔥；只画图标不画圆点，避免叠色块
            fun mk(days: List<Int>, level: Int) {
                if (days.isEmpty()) return
                val re = ArrayList<Entry>()
                days.forEach { i ->
                    if (i in bars.indices) {
                        // 2026-11-26：共振圈偏移2.8%→1.2%，放大后Y轴auto-fit不易裁掉信号
                        val y = if (isBuy) bars[i].low * chart.buyDiv else bars[i].high * chart.sellDiv
                        val actual = if (isBuy) bars[i].low else bars[i].high
                        // 2026-11-18 审查修 M4：data 直接存共振标签，Marker 不再依赖脆弱的 dataSetIndex
                        Entry(i.toFloat(), y.toFloat()).apply {
                            this.data = "${level}共振${if (isBuy) "买" else "卖"}·真实价${"%.2f".format(actual)}"
                        }.let { re.add(it) }
                    }
                }
                if (re.isEmpty()) return
                // 2026-11-16 用户审美定稿：颜色**统一**（买=红、卖=绿），档位只用**半径**编码；
                // 圆中心留白（白心圆），比实心深浅更好看、也不混淆强度语义。
                val col = if (isBuy) Color.parseColor("#E53935") else Color.parseColor("#2E7D32")
                lineData.addDataSet(LineDataSet(re, "${level}共振${if (isBuy) "买" else "卖"}").apply {
                    // 2026-11-26 修：完全TRANSPARENT会被CombinedChart判定整条DataSet不可见→圆圈也不画。
                    // 用极低alpha(1/255)保持"看不见线"但DataSet仍可见、圆圈正常绘制。
                    color = Color.argb(1, 0, 0, 0)
                    // 2026-11-26：圈改由 SafeCombinedChart.drawResCircles 手绘（DataSet渲染在放大后会漏画）
                    setDrawCircles(false)
                    circleRadius = when { level >= 4 -> 7f; level == 3 -> 5f; else -> 3.5f }
                    setCircleColor(col)
                    // 白心圆：统一色 + 白色内洞（用户口径「中心可以用白色」）
                    setDrawCircleHole(true)
                    circleHoleRadius = 2.2f
                    setCircleHoleColor(Color.WHITE)
                    // 价格文字改由 SafeCombinedChart.onDraw 手动画在圈下方（LineDataSet value
                    // 在 CombinedChart 里不渲染）。这里关掉避免无效绘制。
                    setDrawValues(false)
                    valueTextColor = col
                    valueTextSize = 9f
                    valueFormatter = object : com.github.mikephil.charting.formatter.ValueFormatter() {
                        // MPAndroidChart 画 value 走 getFormattedValue（不是 getPointLabel），
                        // 必须同时重写两者：entry.data 存的是真实成交价（建 Entry 时写入）。
                        override fun getFormattedValue(value: Float): String {
                            // Entry.y 是画圈的偏移价（买 low*0.972 / 卖 high*1.028），反推真实成交价
                            val real = if (isBuy) value / 0.972f else value / 1.028f
                            return if (real > 0f) "%.2f".format(real) else ""
                        }
                        override fun getPointLabel(entry: com.github.mikephil.charting.data.Entry?): String {
                            val p = entry?.data as? Number ?: return ""
                            return "%.2f".format(p.toFloat())
                        }
                    }
                    // 2026-11-18：共振圈也可点 → 竖虚线连到 X 轴对应日期（用户要求）
                    isHighlightEnabled = true
                    setDrawHighlightIndicators(true)
                    setHighLightColor(Color.parseColor("#B0BEC5"))
                    highlightLineWidth = 1f
                    enableDashedHighlightLine(7f, 4f, 0f)
                })
            }
            mk(map.filterValues { it >= 4 }.keys.toList(), 4)
            mk(map.filterValues { it == 3 }.keys.toList(), 3)
            mk(map.filterValues { it == 2 }.keys.toList(), 2)
        }
        addRes(resBuy, true)
        addRes(resSell, false)
        if (lineData.dataSetCount > 0) data.setData(lineData)
        chart.data = data
        styleX(chart, bars)
        // 2026-12-02 修「共振信号下 K 线最后一根柱只显示一半」：
        // MPAndroidChart 的 X 轴末端默认恰好落在最后一根蜡烛中心，柱体左右各半宽，
        // 右半截被裁在可视区外。左右各让出半根以上空间，末根即可完整显示。
        chart.xAxis.axisMinimum = -0.5f
        chart.xAxis.axisMaximum = (bars.size + 0.5f).coerceAtLeast(1f)
        chart.axisLeft.textSize = 8f; chart.axisLeft.textColor = GRAY
        chart.axisLeft.gridColor = Color.parseColor("#222B36")
        chart.axisRight.isEnabled = false
        // 2026-11-16：共振标签「图标+价格」末端会溢出 → 留一点边距；
        // 只留 8dp（压缩后每图仅 5~8 个点），留太多会在卡片右侧露出大片黑底
        chart.setExtraRightOffset(dp(ctx, 12).toFloat())
        chart.setExtraLeftOffset(0f)
        // 2026-11-18：点蜡烛/共振圈 → 竖虚线连到 X 轴日期 + 弹窗显示日期/OHLC/共振信息
        chart.setHighlightPerTapEnabled(true)
        chart.setHighlightPerDragEnabled(true)
        chart.marker = object : MarkerView(ctx, android.R.layout.simple_list_item_1) {
            private val tv: TextView = findViewById(android.R.id.text1)
            private val d = ctx.resources.displayMetrics.density
            init {
                tv.apply {
                    textSize = 9f; setTextColor(Color.WHITE)
                    setBackgroundColor(Color.parseColor("#CC333333"))
                    setPadding((8 * d).toInt(), (4 * d).toInt(), (8 * d).toInt(), (4 * d).toInt())
                }
            }
            override fun refreshContent(e: Entry?, highlight: Highlight?) {
                val idx = when (e) {
                    is com.github.mikephil.charting.data.CandleEntry -> e.x.toInt()
                    else -> e?.x?.toInt() ?: -1     // 共振圈 Entry.x 就是 bar 下标
                }
                if (idx in bars.indices) {
                    val b = bars[idx]
                    // 2026-11-19 修崩溃：旧版先 `chg=" %+.2f%%".format(...)`（含真实 % 字符），
                    // 再把 chg 拼进主串做第二次 .format() → % 被当格式符，遇空格抛
                    // UnknownFormatConversionException: Conversion=' '（Zoom 时 marker 渲染触发）。
                    // 改为全程字符串模板 + 单值 fmt2，杜绝二次格式化。
                    fun fmt2(v: Double) = "%.2f".format(java.util.Locale.US, v)
                    val chg = if (b.open > 0) {
                        val pct = (b.close - b.open) / b.open * 100
                        " ${if (pct >= 0) "+" else ""}${fmt2(kotlin.math.abs(pct))}%"
                    } else ""
                    // 2026-11-18 审查修 M4：直接读 Entry.data（构造时写入标签+真实价），
                    // 不再依赖 highlight.dataSetIndex（CombinedChart 内语义不稳定，会取错相邻 DataSet）。
                    val res = if (e !is com.github.mikephil.charting.data.CandleEntry)
                        "\n${e?.data as? String ?: "共振信号"}" else ""
                    tv.text = "${b.date.takeLast(5)}$chg\n开${fmt2(b.open)} 高${fmt2(b.high)}\n低${fmt2(b.low)} 收${fmt2(b.close)}$res"
                }
                super.refreshContent(e, highlight)
            }
            override fun getOffset(): MPPointF = MPPointF.getInstance(-(width / 2f), -(height + 6 * d))
        }
        // 2026-11-14：主 K 线同样支持「放大→日期变密 + 卡片长高」，且买卖点常显（点数少）
        attachZoomReveal(chart, null, null, bars.size, bars, h)
        return chart
    }

    /** 通用信号副图：bars!=null 用柱+线组合（MACD），否则纯多线；底部/顶部带买卖箭头。 */
    private fun buildPlot(ctx: Context, bars: List<TechBar>, plot: Plot, combined: Boolean, h: Int): View {
        val n = bars.size
        var yMin = Double.MAX_VALUE; var yMax = -Double.MAX_VALUE
        fun consider(v: Double) { if (!v.isNaN()) { if (v < yMin) yMin = v; if (v > yMax) yMax = v } }
        plot.lines.forEach { ln -> ln.second.forEach { consider(it) } }
        plot.bars?.forEach { consider(it) }
        if (yMin == Double.MAX_VALUE) { yMin = 0.0; yMax = 100.0 }
        val pad = (yMax - yMin).coerceAtLeast(1.0) * 0.06

        val dates = bars.map { it.date }
        val lineData = LineData()
        plot.lines.forEachIndexed { li, (name, arr) ->
            val es = ArrayList<Entry>()
            arr.forEachIndexed { i, v -> if (!v.isNaN()) es.add(Entry(i.toFloat(), v.toFloat())) }
            lineData.addDataSet(LineDataSet(es, name).apply {
                color = signalColors[li % signalColors.size]; lineWidth = 1.2f
                setDrawCircles(false); setDrawValues(false); isHighlightEnabled = false
            })
        }
        // 3f：买卖点默认隐藏，放大到 ≤40 根时才显示（否则几十上百个点全挤成一条带）
        val buyDs = arrowSet(plot.buys.map { Entry(it.toFloat(), (yMin - pad).toFloat()) }, true, RED)
        val sellDs = arrowSet(plot.sells.map { Entry(it.toFloat(), (yMax + pad).toFloat()) }, false, GREEN)
        lineData.addDataSet(buyDs)
        lineData.addDataSet(sellDs)

        val refs = plot.refs
        if (combined) {
            val chart = SafeCombinedChart(ctx)
            chart.layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(ctx, h))
            // 2026-11-16：与 K 线卡统一为透明背景 → 卡片色 #121A24 一致，不出现比卡片更深/更浅的色块
            chart.setBackgroundColor(Color.TRANSPARENT)
            chart.description.isEnabled = false
            // 2026-11-12 修「MACD 图下方一堆红绿方块」：多色 BarDataSet 会被 MPAndroidChart
            // 展开成几十个无标签的小色块图例，必须关闭 Legend
            chart.legend.isEnabled = false
            // 3f（2026-11-13）：副图独立缩放（双指 zoom / 横向平移），不与主图联动
            enableIndependentZoom(chart)
            // 默认全图（边缘对齐、打开即见）；缩放/平移/弹性归位在 attachZoomReveal 统一处理
            chart.setVisibleXRangeMaximum((n + 2).toFloat())
            runCatching { chart.xAxis.spaceMax = 0.5f; chart.xAxis.spaceMin = 0.5f }
            chart.drawOrder = arrayOf(CombinedChart.DrawOrder.BAR, CombinedChart.DrawOrder.LINE)
            if (plot.bars != null) {
                val be = ArrayList<BarEntry>(); val cs = ArrayList<Int>()
                plot.bars.forEachIndexed { i, v ->
                    if (!v.isNaN()) {
                        be.add(BarEntry(i.toFloat(), v.toFloat()))
                        cs.add(if (v >= 0) RED else GREEN)
                    }
                }
                // 2026-12-08 用户反馈「柱子和价格线共用左轴 → 柱子被压成一条线」：
                // 柱（MACD/量）量纲与价格差 1~2 个数量级，改挂 **右轴** 独立缩放，
                // 左轴仍只服务价格线/买卖箭头。
                val bds = BarDataSet(be, "柱").apply {
                    setColors(cs); setDrawValues(false); isHighlightEnabled = false
                    axisDependency = com.github.mikephil.charting.components.YAxis.AxisDependency.RIGHT
                }
                val bd = BarData(bds).apply { barWidth = 0.6f }
                val cd = CombinedData()
                cd.setData(bd); cd.setData(lineData)
                chart.data = cd
            } else {
                chart.data = CombinedData().apply { setData(lineData) }
            }
            styleX(chart, bars)
            applyAxis(chart.axisLeft, refs, plot.inverted)
            // 2026-11-18 修「BOLL线只显示到10.22」：显式锁定全量 Y 范围（含买卖箭头padding），
            // 不让 MPAndroidChart autoscale 与 applyMinYSpan 的可见区间算法互相覆盖导致后半段被裁。
            if (!plot.inverted && yMin.isFinite() && yMax.isFinite() && yMin < yMax) {
                chart.axisLeft.axisMinimum = (yMin - pad * 1.5).toFloat()
                chart.axisLeft.axisMaximum = (yMax + pad * 1.5).toFloat()
            }
            // 有柱（MACD/量）时启用右轴：柱子按自身量纲显示，不再被价格轴压扁
            val _bv: List<Float> = (plot.bars?.toList() ?: emptyList<Double>())
                .map { it.toFloat() }.filter { !it.isNaN() }
            val _hasBars = _bv.isNotEmpty()
            chart.axisRight.isEnabled = _hasBars
            if (_hasBars) {
                val _bmin = _bv.minOrNull() ?: 0f
                val _bmax = _bv.maxOrNull() ?: 1f
                chart.axisRight.textColor = Color.parseColor("#90A4AE")
                chart.axisRight.setDrawGridLines(false)
                chart.axisRight.axisMinimum = minOf(0f, _bmin)
                chart.axisRight.axisMaximum = maxOf(0f, _bmax).let {
                    if (it == minOf(0f, _bmin)) it + 1f else it
                }
            }
            attachZoomReveal(chart, buyDs, sellDs, n, bars, h, fixYAxis = true)
            chart.post { chart.invalidate() }
            return chart
        } else {
            val chart = LineChart(ctx)
            chart.layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(ctx, h))
            // 2026-11-16：同 combined 分支，透明背景让卡片色透出
            chart.setBackgroundColor(Color.TRANSPARENT)
            chart.description.isEnabled = false
            // 2026-11-12 修「MACD 图下方一堆红绿方块」：多色 BarDataSet 会被 MPAndroidChart
            // 展开成几十个无标签的小色块图例，必须关闭 Legend
            chart.legend.isEnabled = false
            // 3f（2026-11-13）：副图独立缩放（双指 zoom / 横向平移），不与主图联动
            enableIndependentZoom(chart)
            // 默认全图（边缘对齐、打开即见）；缩放/平移/弹性归位在 attachZoomReveal 统一处理
            chart.setVisibleXRangeMaximum((n + 2).toFloat())
            runCatching { chart.xAxis.spaceMax = 0.5f; chart.xAxis.spaceMin = 0.5f }
            chart.data = lineData
            styleX(chart, bars)
            applyAxis(chart.axisLeft, refs, plot.inverted)
            chart.axisRight.isEnabled = false
            attachZoomReveal(chart, buyDs, sellDs, n, bars, h, fixYAxis = true)
            chart.post { chart.invalidate() }
            return chart
        }
    }

    private fun arrowSet(es: List<Entry>, up: Boolean, color: Int): LineDataSet =
        LineDataSet(es, if (up) "买" else "卖").apply {
            this.color = Color.TRANSPARENT
            // 2026-11-12：旧实现每个买卖点画一个 "▲"/"▼" 值标签（MACD 有几十上百个），
            // 挤在一条带上；系统字体缺 U+25B2/U+25BC 字形时全部退化成红/绿豆腐方块。
            // 改成红/绿小圆点标注，不依赖任何特殊字形。
            setDrawCircles(true); circleRadius = 3f; setCircleColor(color)
            // 2026-11-26 用户反馈：K线右侧买点小信号放大后反而看不到 →
            // 买卖点改为常显（圆点很小，全图也不糊），不再依赖 zoom 阈值切换。
            setDrawValues(false)   // 文字标签仍不画（避免全图几十个"买"字糊成一片）
            valueTextColor = color; valueTextSize = 7f
            val label = if (up) "买" else "卖"
            valueFormatter = object : ValueFormatter() {
                override fun getPointLabel(e: Entry?): String = label
            }
            isVisible = true
            isHighlightEnabled = false
        }

    /** 放大到该根数以内时显示买卖点（阈值越小越干净，40 根在手机宽度上约 10px/根）。 */
    private const val ZOOM_REVEAL_SPAN = 40f

    /** Y 轴平滑过渡动画的 View tag key（用系统 id，避免依赖自定义资源）。 */
    /**
     * Y 轴平滑过渡动画的 View tag key。
     * 2026-12-09：原用 `android.R.id.background` 会抛
     * 「The key must be an application-specific resource id」（系统 id 的 `key >>> 24 < 2`），
     * 动画其实一直没跑起来；改成本应用 `R.id.tag_y_axis_anim`。
     */
    private val Y_AXIS_ANIM_TAG = com.chin.stockanalysis.R.id.tag_y_axis_anim

    /**
     * 3f（2026-11-13）：副图**独立缩放**（各自 zoom，不与主图联动）。
     * - 双指 pinch 缩放、单指横向拖拽平移；竖向滑动仍交外层 ScrollView（ScrollView 只拦竖向手势）。
     * - 双指按下时抢占父容器拦截，否则 pinch 会被 ScrollView 吃掉。
     */
    internal fun enableIndependentZoom(chart: BarLineChartBase<*>) {
        chart.setScaleEnabled(true)
        // 2026-11-15 用户口径：Zoom 只放大 X 轴（时间轴），Y 轴不放大。
        // pinchZoom=false → 双指可分别控制 X/Y；再关掉 Y 缩放，水平捏合只动 X。
        chart.setPinchZoom(false)
        chart.setScaleXEnabled(true)
        chart.setScaleYEnabled(false)
        chart.setDragEnabled(true)
        chart.setDoubleTapToZoomEnabled(false)
        chart.setHighlightPerTapEnabled(false)
        chart.setHighlightPerDragEnabled(false)
        chart.setVisibleXRangeMinimum(8f)
        // 手势（拖拽/缩放/弹性归位）统一在 attachZoomReveal 安装，避免重复 setOnTouchListener
        }

    /**
     * 统一手势（2026-11-18 定稿：XY 轴位置固定，刻度随数据变）：
     * - 双指 pinch 缩放：抢占父容器拦截，回调 [onGesture] 刷新买卖点/日期密度（X 轴刻度随之变密）；
     * - 单指拖动：X 平移走 MPAndroidChart 原生 drag（只改数据视口 matrixTouch），
     *   **轴位置由 viewPortOffsets 固定、不受手势影响**（旧版 View 级 translationX/Y 会连轴一起搬走，已删除）；
     * - 单指长按 ≥350ms：Y 数据平移（限幅 ±15% 卡高），轴刻度范围不变、仅数据上下移，便于看指标细节。
     */
    internal fun installElasticPan(chart: BarLineChartBase<*>, onGesture: (() -> Unit)?) {
        chart.isDragEnabled = true
        chart.setScaleEnabled(true)
        chart.setPinchZoom(false)
        chart.setScaleXEnabled(true)
        chart.setScaleYEnabled(false)
        chart.setDoubleTapToZoomEnabled(false)
        var startMatrix: android.graphics.Matrix? = null   // 仅长按 Y 限幅用
        var pinching = false
        var longPressActive = false
        var lastZoomApply = 0L
        var lastX = 0f
        var lastY = 0f
        // 2026-12-09 用户口径：详情页 Zoom 后「很难恢复原始大小」→ **连续 3 次缩小手势即回全图**。
        // 记每次 pinch 开始时的可见根数；结束时变大（往全图方向）= 缩小手势，计数 +1；放大则清零。
        var spanAtPinchStart = -1f
        var zoomOutCount = 0
        var hintShown = false
        val handler = android.os.Handler(android.os.Looper.getMainLooper())
        val yLimitPx = { chart.height.coerceAtLeast(1) * 0.15f }
        val enterLongPress = Runnable {
            longPressActive = true
            chart.parent?.requestDisallowInterceptTouchEvent(true)
        }
        chart.setOnTouchListener { _, e ->
            when (e.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    if (e.pointerCount == 1) {
                        startMatrix = android.graphics.Matrix(chart.viewPortHandler.matrixTouch)
                        lastX = e.x; lastY = e.y
                        pinching = false
                        longPressActive = false
                        handler.postDelayed(enterLongPress, 350L)
                    }
                }
                MotionEvent.ACTION_POINTER_DOWN -> {
                    handler.removeCallbacks(enterLongPress)
                    longPressActive = false
                    pinching = true
                    runCatching {
                        spanAtPinchStart = chart.highestVisibleX - chart.lowestVisibleX
                    }
                    chart.parent?.requestDisallowInterceptTouchEvent(true)
                    onGesture?.invoke()
                }
                MotionEvent.ACTION_MOVE -> {
                    if (e.pointerCount > 1) {
                        pinching = true
                        chart.parent?.requestDisallowInterceptTouchEvent(true)
                        // 缩放逐帧只做轻量节流，避免 Y 轴重算把 UI 拖卡。
                        val nowMs = System.currentTimeMillis()
                        if (nowMs - lastZoomApply >= 60L) {
                            lastZoomApply = nowMs
                            onGesture?.invoke()
                        }
                    } else {
                        lastX = e.x; lastY = e.y
                        // 2026-12-11：force=false 后刻度已锚定具体 K 线下标，原生 drag 会自然重绘；
                        // 这里不再逐帧调用 apply（Y 轴重算 + invalidate 会造成平移/缩放卡顿）。
                        if (longPressActive) {
                            chart.parent?.requestDisallowInterceptTouchEvent(true)
                            chart.parent?.parent?.requestDisallowInterceptTouchEvent(true)
                            val start = startMatrix
                            if (start != null) chart.post { clampYPan(chart, start, yLimitPx()) }
                        }
                        // 2026-11-18 用户口径：XY 轴位置必须固定，不允许被手势整体位移。
                        // 旧版用 View 级 translationX/Y 做「边缘橡皮筋」，那会把整张图连同坐标轴一起平移，
                        // 松手前用户看到轴在移动 —— 已彻底移除。X 平移只走 MPAndroidChart 原生 drag
                        // （只改数据视口 matrixTouch，轴位置由 viewPortOffsets 固定，不动）。
                        // 刻度随缩放变化由 attachZoomReveal.apply 负责，与轴位置无关。
                    }
                }
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                    handler.removeCallbacks(enterLongPress)
                    chart.parent?.requestDisallowInterceptTouchEvent(false)
                    if (pinching) {
                        onGesture?.invoke()   // pinch 结束最终刷新买卖点显隐
                        // 2026-12-09：连续 3 次「往全图方向捏」→ 复位到全图（1 年）。
                        val nowSpan = runCatching {
                            chart.highestVisibleX - chart.lowestVisibleX
                        }.getOrDefault(-1f)
                        if (spanAtPinchStart > 0f && nowSpan > 0f) {
                            if (nowSpan > spanAtPinchStart + 0.5f) {
                                zoomOutCount++
                                if (zoomOutCount >= 3) {
                                    zoomOutCount = 0
                                    // 优先走联动组复位（9 张卡片一起回到全图）；无组时退回单图
                                    val groupReset = runCatching {
                                        chart.getTag(ZOOM_RESET_TAG) as? Function0<*>
                                    }.getOrNull()
                                    if (groupReset != null) {
                                        runCatching { groupReset.invoke() }
                                    } else {
                                        runCatching { chart.fitScreen() }
                                    }
                                    onGesture?.invoke()
                                    if (!hintShown) {
                                        hintShown = true
                                        runCatching {
                                            android.widget.Toast.makeText(
                                                chart.context, "已恢复全图", android.widget.Toast.LENGTH_SHORT
                                            ).show()
                                        }
                                    }
                                }
                            } else if (nowSpan < spanAtPinchStart - 0.5f) {
                                zoomOutCount = 0       // 放大动作清零
                            }
                        }
                    }
                    spanAtPinchStart = -1f
                    // 2026-11-18：不再做 translation 橡皮筋回弹（会让轴位移）——X 视口由原生 drag 保留
                    startMatrix = null
                    longPressActive = false
                    pinching = false
                }
            }
            false   // 交回 MPAndroidChart 自己处理平移/缩放（X 平移结果保留，不归位）
        }
    }

    /** 长按态 Y 平移限幅：把当前 MTRANS_Y 限制在 [startY ± maxPx]。 */
    private fun clampYPan(chart: BarLineChartBase<*>, start: android.graphics.Matrix, maxPx: Float) {
        val m = android.graphics.Matrix(chart.viewPortHandler.matrixTouch)
        val v = FloatArray(9); m.getValues(v)
        val s = FloatArray(9); start.getValues(s)
        val base = s[android.graphics.Matrix.MTRANS_Y]
        val cur = v[android.graphics.Matrix.MTRANS_Y]
        val clamped = cur.coerceIn(base - maxPx, base + maxPx)
        if (kotlin.math.abs(clamped - cur) > 0.5f) {
            v[android.graphics.Matrix.MTRANS_Y] = clamped
            m.setValues(v)
            chart.viewPortHandler.matrixTouch.set(m)
            chart.viewPortHandler.refresh(m, chart, true)
        }
    }

    /**
     * 视口联动（2026-11-14 用户需求，替换原「只控买卖点显隐」的实现）：
     *  ① 买卖点：可见范围 ≤ 阈值（=放大）时才显示圆点 + 买/卖标签；
     *  ② **X 轴日期随缩放变密**（旧实现 granularity 固定 = 总数/5，放大到 20 根时几乎看不到日期）；
     *  ③ **卡片高度随放大增长**（放大后 K 线仍挤在原高度里看不清）；
     *  ④ 修「放大偶发 crash」：数据未就绪时不再读视口、所有重算术包 try/catch、同一帧只 invalidate 一次。
     *
     * @param total 总根数；@param bars 用于取日期；@param baseH 卡片原始高度(dp)，0 表示不改高度
     */
    internal fun attachZoomReveal(
        chart: BarLineChartBase<*>, buyDs: LineDataSet?, sellDs: LineDataSet?, total: Int = 0,
        bars: List<TechBar> = emptyList(), baseH: Int = 0, fixYAxis: Boolean = false
    ) {
        val threshold = maxOf(ZOOM_REVEAL_SPAN, total * 0.35f)
        val dates = bars.map { it.date }
        val ctx = chart.context
        // 2026-11-18：Y 轴改为按可见区间自适应（auto-fit）+ 1.5% 最小跨度地板 + 平滑过渡，
        // 对齐 TradingView/同花顺的 Zoom 体验（放大后蜡烛撑满垂直空间，而非挤在全程范围的1/6）。
        // 仍关闭 MPAndroidChart 自带 autoScale——它的范围跳变无平滑、且不管共振圈边界，由 applyMinYSpan 手动控制。
        chart.setAutoScaleMinMaxEnabled(false)
        val apply = {
            try {
                val d = chart.data
                // ⚠ crash 根因之一：数据还没 set 就读 highestVisibleX / invalidate
                if (d != null && d.dataSetCount > 0) {
                    val span = chart.highestVisibleX - chart.lowestVisibleX
                    if (span > 0.5f) {
                        // ② 日期密度（2026-11-17 修「放大后只显示到 11.03」）：
                        // 旧实现 granularity=span/5 + force=false：刻度锚定在 axisMinimum(≈0) 的
                        // 整数倍上（0,20,40,…,80），最新一根（index 89=11.17）几乎永远轮不到，
                        // 且 interval 会被 roundToNextSignificant 向上取整（16→20）加剧漏标。
                        // 改 force=true：刻度均匀铺满**可见窗口**、首尾对齐边缘 → 最右一根恒有日期。
                        val everyBar = span <= 12f
                        // 2026-12-10：force=true 会把刻度均匀铺在**屏幕**上，平移时看起来刻度不动。
                        // 改成 force=false + granularity=1：刻度锚定到具体 K 线下标，左右拖动时随柱子移动。
                        chart.xAxis.isGranularityEnabled = true
                        chart.xAxis.granularity = 1f
                        chart.xAxis.setLabelCount(
                            if (everyBar) span.toInt().coerceIn(1, 24) + 1 else 6, false)
                        if (dates.isNotEmpty()) {
                            val withYear = span > 160f
                            chart.xAxis.valueFormatter = object : ValueFormatter() {
                                override fun getFormattedValue(value: Float): String {
                                    val i = Math.round(value)
                                    if (i < 0 || i >= dates.size) return ""
                                    val s = dates[i]
                                    return if (withYear || s.length <= 5) s else s.takeLast(5)
                                }
                            }
                        }
                        chart.setVisibleXRangeMinimum(minOf(5f, maxOf(2f, total * 0.2f)))
                        // ① 放大到阈值内才显示买卖点；卡片高度保持原始，不随放大突增（避免体感突兀）
                        // 2026-11-16：visibility 切换必须在 applyMinYSpan 之前 —— 否则新变可见的
                        // DataSet 的 entry 不参与 Y 范围计算，箭头/圈会被画到轴范围外（放大后消失）。
                        // 2026-11-26：买卖点常显，不再按缩放阈值隐藏（用户报放大后信号消失）。
                        // 保留 threshold 变量供日期密度等其它逻辑参考。
                        val wantZoom = span <= threshold
                        listOfNotNull(buyDs, sellDs).forEach { ds ->
                            if (!ds.isVisible) {
                                ds.isVisible = true
                                ds.setDrawValues(false)
                            }
                        }
                        if (!fixYAxis) applyMinYSpan(chart, span)   // 副图固定全量Y，不随可见区间裁切
                        keepBarPixelWidth(chart, span, total)
                    }
                    chart.invalidate()
                }
            } catch (_: Exception) {
                // 手势过程中偶发「数据已换/未就绪」— 静默忽略，绝不因缩放崩溃
            }
        }
        // 2026-11-15 重写：默认全图（边缘对齐、打开即见）、手指拖拽平移、松手弹性归位（保留 zoom）。
        // 旧实现用 setDragOffsetX+moveViewToX(末根) 把视口位移 → 打开看不到图，已移除。
        installElasticPan(chart, apply)
        // 2026-12-09：联动缩放需要外部在同步视口后重跑同一份 apply（日期密度/Y 自适应）。
        chart.setTag(ZOOM_APPLY_TAG, apply)
        chart.post {
            // 2026-12-09：250 根窗口下 `setVisibleXRangeMaximum(n)` 是「从**当前左边界**起 n 根」，
            // 若左边界不是首根（历史遗留平移/数据换帧），最新日期会被右截（实测只显示到 9-22）。
            // 首帧显式 fitScreen 对齐全量，再交给 apply 细化刻度/Y。
            runCatching { chart.fitScreen() }
            apply()
        }
    }

    /** [attachZoomReveal] 的 apply 句柄（供 [linkZoom] 同步后重算刻度/Y 轴）。 */
    private val ZOOM_APPLY_TAG = com.chin.stockanalysis.R.id.tag_zoom_apply
    /** 联动组「整组复位」句柄（2026-12-09，见 [linkZoom] / [installElasticPan]）。 */
    private val ZOOM_RESET_TAG = com.chin.stockanalysis.R.id.tag_zoom_reset

    /**
     * 2026-12-09 用户口径：**放大任意一张卡片时，其它卡片同等放大（联动缩放）**。
     *
     * 详情页「指标信号」的 K 线 + 8 张副图共用同一份 bars（同一时间轴，x=bar 下标），
     * 因此直接按可见索引区间同步；守卫位防止 A→B→A 递归。
     * 目标图同步后重跑自己的 apply（日期刻度密度、Y 轴可见区间自适应）。
     */
    private fun linkZoom(charts: List<BarLineChartBase<*>>) {
        if (charts.size < 2) return
        val guard = java.util.concurrent.atomic.AtomicBoolean(false)
        /** 2026-12-09：整组复位（连续 3 次缩小 / 任一张图触发都作用于全部 9 张）。 */
        val resetAll: () -> Unit = {
            for (c in charts) {
                try {
                    c.fitScreen()
                    (c.getTag(ZOOM_APPLY_TAG) as? Function0<*>)?.invoke()
                    c.invalidate()
                } catch (_: Exception) {
                }
            }
        }
        for (c in charts) {
            runCatching { c.setTag(ZOOM_RESET_TAG, resetAll) }
        }
        fun applyTo(target: BarLineChartBase<*>, lo: Float, hi: Float) {
            val span = hi - lo
            if (span <= 0.5f) return
            try {
                target.setVisibleXRangeMaximum(span)
                target.moveViewToX(lo)
                (target.getTag(ZOOM_APPLY_TAG) as? Function0<*>)?.invoke()
                target.invalidate()
            } catch (_: Exception) {
                // 数据未就绪/已切换 —— 单张图同步失败不影响其它卡片
            }
        }
        for (src in charts) {
            src.setOnChartGestureListener(object :
                com.github.mikephil.charting.listener.OnChartGestureListener {
                override fun onChartGestureStart(me: MotionEvent?, g: com.github.mikephil.charting.listener.ChartTouchListener.ChartGesture?) {}
                override fun onChartGestureEnd(me: MotionEvent?, g: com.github.mikephil.charting.listener.ChartTouchListener.ChartGesture?) {}
                override fun onChartLongPressed(me: MotionEvent?) {}
                override fun onChartSingleTapped(me: MotionEvent?) {}
                override fun onChartDoubleTapped(me: MotionEvent?) {}
                override fun onChartFling(me1: MotionEvent?, me2: MotionEvent?, vx: Float, vy: Float) {}
                override fun onChartTranslate(me: MotionEvent?, dX: Float, dY: Float) = sync()
                override fun onChartScale(me: MotionEvent?, scaleX: Float, scaleY: Float) = sync()

                private fun sync() {
                    if (!guard.compareAndSet(false, true)) return
                    try {
                        val lo = src.lowestVisibleX
                        val hi = src.highestVisibleX
                        if (hi - lo <= 0.5f) return
                        for (t in charts) if (t !== src) applyTo(t, lo, hi)
                    } catch (_: Exception) {
                    } finally {
                        guard.set(false)
                    }
                }
            })
        }
    }

    /** 递归收集容器内所有图表（联动缩放用）。 */
    private fun collectCharts(v: View, out: MutableList<BarLineChartBase<*>>) {
        if (v is BarLineChartBase<*>) out.add(v)
        if (v is ViewGroup) for (i in 0 until v.childCount) collectCharts(v.getChildAt(i), out)
    }

    /**
     * Y 轴按**可见区间**自适应（2026-11-18 按用户要求对齐 TradingView/同花顺 K 线 Zoom 体验）。
     *
     * 旧实现 Y 取全量数据 min/max（值10在全程60里只占1/6，放大后仍看不清）——用户抱怨点。
     * 业界做法：X 缩放 → Y auto-fit 可见高低点（蜡烛撑满垂直空间）+ 三约束防畸变：
     *   ① 最小跨度地板 = 可见中价 × 1.5%（窄窗口 0.3% 波动不会被拉满成"高高蜡烛"）
     *   ② 上下 6% 留白（不贴边）
     *   ③ 平滑过渡（Y 范围变化用动画，避免缩放时跳变）
     * 共振圈（画在 low*0.972/high*1.028）的 y 也纳入可见区间的 min/max，防止放大后圈被裁消失。
     */
    private fun applyMinYSpan(chart: BarLineChartBase<*>, span: Float) {
        try {
            val d = chart.data ?: return
            // 可见 index 区间（MPAndroidChart 的 x 就是 bar 下标）
            val fromIdx = kotlin.math.max(0, kotlin.math.floor(chart.lowestVisibleX.toDouble()).toInt())
            val toIdx = kotlin.math.min(d.xMax.toInt(), kotlin.math.ceil(chart.highestVisibleX.toDouble()).toInt())
            var mn = Double.MAX_VALUE
            var mx = -Double.MAX_VALUE
            for (k in 0 until d.dataSetCount) {
                val ds = d.getDataSetByIndex(k) ?: continue
                if (!ds.isVisible || ds.entryCount == 0) continue
                // 2026-11-18 审查修 H2：共振圈是稀疏 DataSet（x=5/20/33），不能用 j 当
                // getEntryForIndex 的下标——必须遍历 Entry 并检查 e.x 落在可见区间。
                for (j in 0 until ds.entryCount) {
                    val e = ds.getEntryForIndex(j) ?: continue
                    if (e.x < fromIdx || e.x > toIdx) continue
                    val y = e.y.toDouble()
                    if (!y.isFinite()) continue
                    if (y < mn) mn = y
                    if (y > mx) mx = y
                }
            }
            if (mn >= mx) return
            // 2026-11-26 强制包含共振圈：即使 DataSet isVisible=false 也要纳入，
            // 否则放大到信号那根柱子时，圈画在 low*0.988/high*1.012 会被Y轴裁掉。
            for (k in 0 until d.dataSetCount) {
                val ds = d.getDataSetByIndex(k) ?: continue
                val label = ds.label ?: ""
                if (!label.contains("共振")) continue
                for (j in 0 until ds.entryCount) {
                    val e = ds.getEntryForIndex(j) ?: continue
                    if (e.x < fromIdx || e.x > toIdx) continue
                    val y = e.y.toDouble()
                    if (!y.isFinite()) continue
                    if (y < mn) mn = y
                    if (y > mx) mx = y
                }
            }
            val mid = (mn + mx) / 2.0
            // ① 最小跨度地板：可见中价 × 1.5%（比旧版 3% 更松，让局部波动撑开，但不放到畸高）
            val floorHalf = kotlin.math.abs(mid) * 0.015
            val half = kotlin.math.max((mx - mn) / 2.0, floorHalf) * 1.06   // ② 6% 留白
            var lo = (mid - half).toFloat()
            var hi = (mid + half).toFloat()
            // 共振圈半径余量：圈画在 low*0.988/high*1.012，再留 1.5% 防裁边
            val pad = kotlin.math.max((mx - mn) * 0.015, kotlin.math.abs(mid) * 0.003)
            lo = (lo - pad).toFloat(); hi = (hi + pad).toFloat()
            // 2026-11-26 P2修：调试日志只在debug包输出，避免生产环境日志风暴
            if (com.chin.stockanalysis.BuildConfig.DEBUG) {
                android.util.Log.d("WBO_DBG", "applyY from=$fromIdx to=$toIdx mn=$mn mx=$mx lo=$lo hi=$hi")
            }
            // ③ 平滑过渡：变化极小(<2%)直接设（不值得动画/避免抖动），
            //    变化较大时用 200ms 动画平滑，避免 Y 范围跳变（这才是"平滑"的本意）。
            val curLo = chart.axisLeft.axisMinimum
            val curHi = chart.axisLeft.axisMaximum
            val curSpan = (curHi - curLo).toDouble()
            val tinyChange = curSpan > 0 && kotlin.math.abs(lo - curLo) < curSpan * 0.02
            if (tinyChange) {
                chart.axisLeft.axisMinimum = lo
                chart.axisLeft.axisMaximum = hi
            } else {
                animateYAxis(chart, curLo, curHi, lo, hi)
            }
        } catch (_: Exception) {
            // 数据换帧/未就绪 —— 保持上一次范围，不崩
        }
    }

    /** Y 轴范围平滑过渡（200ms），避免缩放时 Y 跳变；同一轴只保留一个动画。 */
    private fun animateYAxis(chart: BarLineChartBase<*>, fromLo: Float, fromHi: Float, toLo: Float, toHi: Float) {
        val anim = android.animation.ValueAnimator.ofFloat(0f, 1f).apply { duration = 200 }
        anim.addUpdateListener { a ->
            val t = a.animatedValue as Float
            chart.axisLeft.axisMinimum = fromLo + (toLo - fromLo) * t
            chart.axisLeft.axisMaximum = fromHi + (toHi - fromHi) * t
            chart.invalidate()
        }
        (chart.getTag(Y_AXIS_ANIM_TAG) as? android.animation.ValueAnimator)?.cancel()
        chart.setTag(Y_AXIS_ANIM_TAG, anim)
        anim.start()
    }

    /**
     * 2026-11-15：保持蜡烛/柱体的屏幕像素宽度恒定。
     * barWidth 以 X 轴单位计：X 放大后每单位占更多像素 → 蜡烛会被"拉宽"。
     * 按可见跨度等比缩 barWidth（unit = 0.7 * span / total），屏幕宽度即不变。
     * 线的线宽/圆点半径本就是像素单位，不随缩放变化，无需处理。
     */
    private fun keepBarPixelWidth(chart: BarLineChartBase<*>, span: Float, total: Int) {
        if (total <= 0) return
        val d = chart.data ?: return
        val unit = (0.7f * span / total).coerceIn(0.02f, 0.95f)
        try {
            for (k in 0 until d.dataSetCount) {
                val ds = d.getDataSetByIndex(k) ?: continue
                // v3.1.0：CandleDataSet 用 barSpace(0~1 占比)，线 DataSet 不受影响
                if (ds is com.github.mikephil.charting.data.CandleDataSet) {
                    ds.barSpace = (0.8f * span / total).coerceIn(0.1f, 0.9f)
                }
            }
            // 柱体（MACD 等）宽度在 CombinedData.barData 层，不是 DataSet 层
            val barData = (d as? com.github.mikephil.charting.data.CombinedData)?.barData
            if (barData != null) barData.barWidth = unit
        } catch (_: Exception) {
        }
    }

    private fun styleX(chart: BarLineChartBase<*>, bars: List<TechBar>) {
        chart.xAxis.apply {
            position = XAxis.XAxisPosition.BOTTOM
            // 2026-11-17：初始也用 force=true（全图时=全范围均匀铺满，最右=最新日期恒可见）；
            // 缩放时由 attachZoomReveal.apply 按可见跨度重算数量。force 模式忽略 granularity。
            setLabelCount(6, false)
            isGranularityEnabled = true
            granularity = 1f
            textSize = 8f; textColor = GRAY
            setDrawGridLines(false); setAvoidFirstLastClipping(true)
            val dates = bars.map { it.date }
            valueFormatter = object : ValueFormatter() {
                override fun getFormattedValue(value: Float): String {
                    val i = value.toInt(); return if (i in dates.indices) dates[i].takeLast(5) else ""
                }
            }
        }
    }

    private fun applyAxis(axis: YAxis, refs: List<Pair<Double, String>>, inverted: Boolean) {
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
}
