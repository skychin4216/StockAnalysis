package com.chin.stockanalysis.strategy.review

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.trade.TTradeRecordEntity
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.time.LocalDate

/**
 * 2026-11-14 用户口径：APK 端**本机自动复盘**（不依赖 PC、不调 LLM）。
 *
 * 分期（用户要求一期二期同时实现）：
 *  - 一期：pmLoad（读本机选股/做T台账）→ pmSnaps（用 daily_snapshot 补前向收益）→ pmState（基线+分桶）
 *          → pmOut（文本摘要 + filesDir/postmortem_local.json）
 *  - 二期：分桶细化（周期×趋势×位置×评分）、反事实对照（紧止损/只做多头/只做低位/只做高分）、
 *          规则归因（确定性假设 + 置信度），全部在 pmState 内一次算完。
 *
 * 触发点（三处，结果同一份文件，统计页与对话框都读它）：
 *  1. 每日收盘后（AutoPickDaemon.afterClose）自动跑一次；
 *  2. 统计页加载/下拉刷新时直接渲染已生成结果；
 *  3. AI 对话框输入含「复盘」的句子 → 立即重算并把摘要回显到对话框（同时落盘供统计页使用）。
 */
object LocalPostmortem {
    private const val TAG = "LocalPostmortem"

    /** 统计页/对话框共用结果文件（本机） */
    const val JSON_NAME = "postmortem_local.json"

    /** 前向收益口径（交易日） */
    val HORIZONS = listOf(1, 3, 5, 10, 20)

    /** 硬止损对照口径（与生产短线 stopLossPct 同档） */
    private const val STOP_PCT = -5.0

    data class Pick(
        val code: String,
        val name: String,
        val date: String,
        val entry: Double,
        val score: Int,
        val src: String
    )

    data class Sample(
        val pick: Pick,
        val fwd: Map<Int, Double>,
        val stop5: Double?,
        val pos60: Double,
        val trend: String,
        val amp20: Double
    )

    // ───────────────────────────── 一期：pmLoad ─────────────────────────────

    /** 读本机「我的选股」台账（ai_selected_stock），近 days 自然日。 */
    suspend fun pmLoad(ctx: Context, days: Int = 60): List<Pick> = withContext(Dispatchers.IO) {
        val out = mutableListOf<Pick>()
        runCatching {
            val db = StockDatabase.getInstance(ctx)
            val since = LocalDate.now().minusDays(days.toLong()).toString()
            val rows = db.aiSelectedStockDao().getRecentDays(since)
            val seen = HashSet<String>()
            for (r in rows) {
                if (r.buyPrice <= 0.0) continue
                val key = r.stockCode.takeLast(6) + "|" + r.selectedDate
                if (!seen.add(key)) continue
                out.add(
                    Pick(
                        code = r.stockCode.takeLast(6),
                        name = r.stockName,
                        date = r.selectedDate,
                        entry = r.buyPrice,
                        score = r.score,
                        src = r.source
                    )
                )
            }
        }.onFailure { Log.w(TAG, "pmLoad 失败: ${it.message}") }
        out.sortedBy { it.date }
    }

    /** 读本机「做T」已配对记录（t_trade_records CLOSED），近 days 自然日。 */
    suspend fun pmLoadTrades(ctx: Context, days: Int = 60): List<TTradeRecordEntity> =
        withContext(Dispatchers.IO) {
            runCatching {
                val db = StockDatabase.getInstance(ctx)
                val since = LocalDate.now().minusDays(days.toLong()).toString()
                db.tTradeRecordDao().getClosedSince(since)
            }.getOrElse {
                Log.w(TAG, "pmLoadTrades 失败: ${it.message}")
                emptyList()
            }
        }

    // ───────────────────── 三期：持仓管理复盘（收盘 + 次日行情） ─────────────────────

    /**
     * 2026-12-13 用户口径：统计页要复盘**本机持仓管理**在「收盘」和「次日行情」里的表现。
     *
     * 全部本机口径，不依赖 PC / 不调 LLM：
     *  · 收盘：最新一根日线收盘 vs 成本 → 浮盈%；当日涨跌 = 最后一根 / 前一根 − 1
     *  · 次日：只有本机日线真的到了「持仓基准日之后」才给次日涨跌，否则明确写「次日未到」
     *          （绝不拿未来数据凑，与回测同一条纪律）
     *  · 做T复盘：把该票已配对做T记录并进来，看「做T有没有把好票做飞」
     */
    suspend fun pmHoldings(ctx: Context, trades: List<TTradeRecordEntity> = emptyList()): JSONObject =
        withContext(Dispatchers.IO) {
            val out = JSONObject()
            val db = runCatching { StockDatabase.getInstance(ctx) }.getOrNull()
            if (db == null) { out.put("n", 0); out.put("text", "持仓复盘：本机库不可用"); return@withContext out }
            val pos = runCatching { db.realPositionDao().getAllActive() }.getOrDefault(emptyList())
            if (pos.isEmpty()) {
                out.put("n", 0)
                out.put("text", "持仓复盘：本机当前无持仓（先在「持仓」页录入或同步）")
                return@withContext out
            }
            val rows = JSONArray()
            val lines = StringBuilder()
            var mv = 0.0
            var costSum = 0.0
            var wins = 0
            var belowMa20 = 0
            for (p in pos) {
                if (p.quantity <= 0) continue
                val code = p.stockCode
                var bars = runCatching { db.dailySnapshotDao().getByCode(code, 250) }.getOrDefault(emptyList())
                if (bars.isEmpty()) bars = runCatching { db.dailySnapshotDao().getByCode("sh${code.takeLast(6)}", 250) }.getOrDefault(emptyList())
                if (bars.isEmpty()) bars = runCatching { db.dailySnapshotDao().getByCode("sz${code.takeLast(6)}", 250) }.getOrDefault(emptyList())
                bars = bars.sortedBy { it.date }
                if (bars.size < 2) {
                    lines.append("  · ").append(p.stockName).append(" ").append(code)
                        .append("：本机无日线（去「远程→下载→行情库」补齐）\n")
                    continue
                }
                val last = bars.last()
                val prev = bars[bars.size - 2]
                val close = last.close
                if (close <= 0) continue
                val cost = if (p.avgBuyPrice > 0) p.avgBuyPrice else close
                val pnl = (close / cost - 1.0) * 100.0
                val dayChg = if (prev.close > 0) (close / prev.close - 1.0) * 100.0 else 0.0
                // 持仓基准日之后是否已有新日线（= 真的拿到了「次日行情」）；buyDate 缺失就不猜
                val baseIdx = if (p.buyDate.isBlank()) -1 else bars.indexOfFirst { it.date >= p.buyDate }
                val nextBar = if (baseIdx >= 0 && baseIdx + 1 < bars.size) bars[baseIdx + 1] else null
                val nextChg = if (nextBar != null && prev.close > 0) (nextBar.close / prev.close - 1.0) * 100.0 else null
                val closes = bars.map { it.close }
                val ma20 = if (closes.size >= 20) closes.takeLast(20).average() else 0.0
                val w60 = closes.takeLast(60)
                val pos60 = if (w60.size >= 20) {
                    val hi = w60.max(); val lo = w60.min()
                    if (hi > lo) ((close - lo) / (hi - lo)).coerceIn(0.0, 1.0) else 0.5
                } else 0.5
                val below = ma20 > 0 && close < ma20
                if (below) belowMa20++
                if (pnl > 0) wins++
                mv += close * p.quantity
                costSum += cost * p.quantity
                val tOf = trades.filter { it.stockCode.takeLast(6) == code.takeLast(6) }
                val advice = when {
                    pnl <= -8.0 -> "⚠ 深亏·查止损"
                    below && pos60 <= 0.35 -> "跌破MA20·低位可留"
                    below -> "跌破MA20·减仓"
                    pnl >= 15.0 && pos60 >= 0.8 -> "高位·分批兑现"
                    else -> "持有"
                }
                rows.put(JSONObject().apply {
                    put("code", code); put("name", p.stockName); put("qty", p.quantity)
                    put("cost", Math.round(cost * 1000.0) / 1000.0)
                    put("close", Math.round(close * 1000.0) / 1000.0)
                    put("pnlPct", Math.round(pnl * 100.0) / 100.0)
                    put("dayChg", Math.round(dayChg * 100.0) / 100.0)
                    put("nextChg", if (nextChg == null) JSONObject.NULL else Math.round(nextChg * 100.0) / 100.0)
                    put("ma20", Math.round(ma20 * 1000.0) / 1000.0)
                    put("pos60", Math.round(pos60 * 100.0) / 100.0)
                    put("advice", advice)
                    put("tN", tOf.size)
                    put("tMean", if (tOf.isEmpty()) 0.0 else Math.round(tOf.map { it.profitPct }.average() * 100.0) / 100.0)
                })
                lines.append("  · ").append(p.stockName).append(" ").append(code.takeLast(6))
                    .append(" ").append(p.quantity).append("股 成本").append(fmt(cost))
                    .append(" 收盘").append(fmt(close))
                    .append(" ｜ 浮盈").append(fmt(pnl)).append("%")
                    .append(" ｜ 当日").append(fmt(dayChg)).append("%")
                    .append(" ｜ ")
                    .append(if (below) "MA20下" else "MA20上")
                if (nextChg != null) lines.append(" ｜ 次日").append(fmt(nextChg)).append("%")
                else lines.append(" ｜ 次日未到")
                if (tOf.isNotEmpty()) lines.append(" ｜ 做T").append(tOf.size).append("笔")
                lines.append(" ｜ ").append(advice).append("\n")
            }
            val totalPnl = if (costSum > 0) (mv / costSum - 1.0) * 100.0 else 0.0
            val head = "持仓复盘（" + rows.length() + " 只 · 市值 " + fmt(mv / 10000.0) + " 万 · 浮盈 " +
                fmt(totalPnl) + "%）\n"
            val tail = "汇总：盈利 " + wins + " / 亏损 " + (rows.length() - wins) +
                " ｜ 跌破MA20 " + belowMa20 + " 只\n"
            out.put("n", rows.length())
            out.put("mv", Math.round(mv * 100.0) / 100.0)
            out.put("pnlPct", Math.round(totalPnl * 100.0) / 100.0)
            out.put("win", wins)
            out.put("belowMa20", belowMa20)
            out.put("rows", rows)
            out.put("text", head + lines.toString() + tail)
            return@withContext out
        }

    // ───────────────────────────── 一期：pmSnaps ─────────────────────────────

    /** 用本机日线补前向收益 + 止损路径 + 入选时位置/趋势/振幅（无未来函数：只用 asof 当日及之前做特征）。 */
    suspend fun pmSnaps(ctx: Context, picks: List<Pick>): List<Sample> = withContext(Dispatchers.IO) {
        val db = StockDatabase.getInstance(ctx)
        val barCache = HashMap<String, List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>>()
        val barOf: suspend (String) -> List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity> = { code ->
            barCache.getOrPut(code) {
                runCatching {
                    var bars = db.dailySnapshotDao().getByCode(code, 220)
                    if (bars.isEmpty()) bars = db.dailySnapshotDao().getByCode("sh$code", 220)
                    if (bars.isEmpty()) bars = db.dailySnapshotDao().getByCode("sz$code", 220)
                    bars.sortedBy { it.date }
                }.getOrDefault(emptyList())
            }
        }
        val out = mutableListOf<Sample>()
        for (p in picks) {
            val bars = barOf(p.code)
            if (bars.size < 25) continue
            // asof 索引 = 选股日（找不到则跳过，避免用未来数据）
            val i0 = bars.indexOfFirst { it.date >= p.date }
            if (i0 <= 0) continue
            val entry = if (p.entry > 0) p.entry else bars[i0 - 1].close
            if (entry <= 0) continue
            val fwd = HashMap<Int, Double>()
            for (h in HORIZONS) {
                val idx = i0 + h - 1
                if (idx in bars.indices) fwd[h] = (bars[idx].close / entry - 1.0) * 100.0
            }
            // -5% 硬止损路径（跳空按开盘、否则按止损价成交；持满 5 日则按收盘）
            var stop5: Double? = null
            var stopped = false
            var lastIdx = -1
            for (k in 0 until 5) {
                val idx = i0 + k
                if (idx !in bars.indices) break
                lastIdx = idx
                val bar = bars[idx]
                if (bar.low <= entry * (1.0 + STOP_PCT / 100.0)) {
                    val fill = if (bar.open <= entry * (1.0 + STOP_PCT / 100.0)) bar.open
                    else entry * (1.0 + STOP_PCT / 100.0)
                    stop5 = (fill / entry - 1.0) * 100.0
                    stopped = true
                    break
                }
            }
            if (!stopped && lastIdx >= 0) {
                stop5 = (bars[lastIdx].close / entry - 1.0) * 100.0
            }
            // 入选时特征（截至 i0-1，不含当日未来信息）
            val prev = bars.subList(0, i0)
            val closes = prev.map { it.close }
            val ma = { n: Int -> if (closes.size >= n) closes.takeLast(n).average() else 0.0 }
            val ma5 = ma(5); val ma10 = ma(10); val ma20 = ma(20)
            val c = closes.last()
            val trend = when {
                ma5 > 0 && ma10 > 0 && ma20 > 0 && c > ma5 && ma5 > ma10 && ma10 > ma20 -> "多头"
                ma20 > 0 && c < ma20 -> "下跌"
                else -> "走平"
            }
            val w60 = closes.takeLast(60)
            val pos60 = if (w60.size >= 20) {
                val hi = w60.max(); val lo = w60.min()
                if (hi > lo) ((c - lo) / (hi - lo)).coerceIn(0.0, 1.0) else 0.5
            } else 0.5
            val w20 = prev.takeLast(20)
            val amp20 = if (w20.size >= 5) {
                w20.sumOf { if (it.close > 0) (it.high - it.low) / it.close * 100.0 else 0.0 } / w20.size
            } else 0.0
            out.add(Sample(p, fwd, stop5, pos60, trend, amp20))
        }
        out
    }

    // ───────────────────────────── 一期+二期：pmState ─────────────────────────────

    private fun mean(xs: List<Double>) = if (xs.isEmpty()) 0.0 else xs.sum() / xs.size

    private fun win(xs: List<Double>) = if (xs.isEmpty()) 0.0 else xs.count { it > 0 } * 100.0 / xs.size

    private fun plRatio(xs: List<Double>): Double {
        val ups = xs.filter { it > 0 }
        val dns = xs.filter { it < 0 }
        if (ups.isEmpty() || dns.isEmpty()) return 0.0
        return (mean(ups)) / (-mean(dns))
    }

    private fun stat(label: String, xs: List<Double>, key: Int = 5): JSONObject = JSONObject().apply {
        val v = xs
        put("label", label)
        put("n", v.size)
        put("mean", if (v.isEmpty()) 0.0 else Math.round(mean(v) * 100.0) / 100.0)
        put("win", if (v.isEmpty()) 0.0 else Math.round(win(v) * 10.0) / 10.0)
        put("pl", Math.round(plRatio(v) * 100.0) / 100.0)
        put("horizon", key)
    }

    /** 本机复盘核心：基线 + 分桶 + 反事实 + 规则归因。 */
    fun pmState(samples: List<Sample>, trades: List<TTradeRecordEntity>, days: Int): JSONObject {
        val with5 = samples.filter { it.fwd.containsKey(5) }
        val base = with5.map { it.fwd[5]!! }
        val st = JSONObject()
        st.put("tag", LocalDate.now().toString() + " · 近" + days + "天 · 本机")
        st.put("picks", samples.size)
        st.put("settled", with5.size)
        st.put(
            "baseline", stat("全样本", base).apply {
                put("mean10", if (with5.isEmpty()) 0.0 else Math.round(mean(with5.mapNotNull { it.fwd[10] }) * 100.0) / 100.0)
                put("win10", if (with5.isEmpty()) 0.0 else Math.round(win(with5.mapNotNull { it.fwd[10] }) * 10.0) / 10.0)
            }
        )
        // 分桶：来源（PC 主算 / 本机兜底 / 各周期）、趋势、位置、评分
        val buckets = JSONArray()
        fun addBuckets(group: String, keyOf: (Sample) -> String) {
            val map = LinkedHashMap<String, MutableList<Double>>()
            for (s in with5) map.getOrPut(keyOf(s)) { mutableListOf() }.add(s.fwd[5]!!)
            for ((k, v) in map) buckets.put(stat("$group:$k", v).put("group", group))
        }
        addBuckets("来源") { srcKey(it.pick.src) }
        addBuckets("趋势") { it.trend }
        addBuckets("位置") { posKey(it.pos60) }
        addBuckets("评分") { scoreKey(it.pick.score) }
        st.put("buckets", buckets)

        // 反事实（代码重算，不改任何参数）
        val cf = JSONArray()
        cf.put(stat("基线（真实现有口径）", base))
        val withStop = with5.mapNotNull { it.stop5 }
        if (withStop.isNotEmpty()) cf.put(stat("反事实：-5% 硬止损", withStop))
        val bull = with5.filter { it.trend == "多头" }.map { it.fwd[5]!! }
        if (bull.isNotEmpty()) cf.put(stat("反事实：只做多头排列", bull))
        val low = with5.filter { it.pos60 <= 0.7 }.map { it.fwd[5]!! }
        if (low.isNotEmpty()) cf.put(stat("反事实：只做 60 日位置≤0.7", low))
        val medScore = if (with5.isEmpty()) 0 else with5.map { it.pick.score }.sorted()[with5.size / 2]
        val hiScore = with5.filter { it.pick.score >= medScore }.map { it.fwd[5]!! }
        if (hiScore.isNotEmpty()) cf.put(stat("反事实：只做评分≥$medScore", hiScore))
        st.put("counterfactual", cf)

        // 做T台账（本机已配对记录）
        val t = JSONObject()
        if (trades.isNotEmpty()) {
            val pcts = trades.map { it.profitPct }
            t.put("n", trades.size)
            t.put("win", Math.round(win(pcts) * 10.0) / 10.0)
            t.put("mean", Math.round(mean(pcts) * 100.0) / 100.0)
            t.put("pl", Math.round(plRatio(pcts) * 100.0) / 100.0)
            t.put("profit", Math.round(trades.sumOf { it.profit } * 100.0) / 100.0)
        } else {
            t.put("n", 0)
        }
        st.put("tStats", t)

        // 规则归因（确定性，无 LLM）：把反事实里最好的一条说清楚
        val hyps = JSONArray()
        fun bestOf(excludeLabel: String): JSONObject? {
            var best: JSONObject? = null
            for (i in 0 until cf.length()) {
                val o = cf.optJSONObject(i) ?: continue
                if (o.optString("label") == excludeLabel) continue
                if (o.optInt("n") < 5) continue
                if (best == null || o.optDouble("mean") > best!!.optDouble("mean")) best = o
            }
            return best
        }
        val b = bestOf("基线（真实现有口径）")
        val baseMean = st.getJSONObject("baseline").optDouble("mean")
        if (b != null) {
            val diff = b.optDouble("mean") - baseMean
            hyps.put(
                JSONObject().apply {
                    put("claim", "「" + b.optString("label") + "」把 5 日均值从 " +
                            fmt(baseMean) + "% 拉到 " + fmt(b.optDouble("mean")) + "%（" + fmtSigned(diff) + "pp）")
                    put("confidence", if (b.optInt("n") >= 30) 0.75 else if (b.optInt("n") >= 10) 0.6 else 0.45)
                    put("evidence", JSONArray().apply {
                        put("样本 n=" + b.optInt("n") + "，胜率 " + b.optDouble("win") + "%")
                        put("注意：同一批样本上的事后筛选，需下一批样本外验证")
                    })
                }
            )
        }
        if (with5.size < 30) {
            hyps.put(
                JSONObject().apply {
                    put("claim", "样本仅 " + with5.size + " 条，结论只能当参考，先攒到 30 条以上再改参数")
                    put("confidence", 0.9)
                    put("evidence", JSONArray().put("本机台账 ai_selected_stock 近" + days + "天已结算记录"))
                }
            )
        }
        st.put("hypotheses", hyps)
        return st
    }

    private fun fmt(x: Double) = "%.2f".format(x)
    private fun fmtSigned(x: Double) = (if (x >= 0) "+" else "") + "%.2f".format(x)

    private fun srcKey(src: String): String = when {
        src.contains("pc", true) -> "PC主算"
        src.contains("auction", true) -> "竞价直达"
        src.contains("local", true) -> "本机兜底"
        src.contains("short", true) -> "短线"
        src.contains("mid", true) -> "中线"
        src.contains("long", true) -> "长线"
        src.contains("fund", true) -> "基金"
        else -> if (src.isBlank()) "未知" else src.take(8)
    }

    private fun posKey(p: Double) = when {
        p <= 0.3 -> "低位≤0.3"
        p <= 0.7 -> "中位0.3~0.7"
        else -> "高位>0.7"
    }

    private fun scoreKey(s: Int) = when {
        s >= 75 -> "高分≥75"
        s >= 60 -> "中分60~75"
        else -> "低分<60"
    }

    // ───────────────────────────── 一期：pmOut ─────────────────────────────

    /** 文本摘要（对话框/统计页共用）+ 落盘 JSON。 */
    fun pmOut(ctx: Context, state: JSONObject): String {
        val sb = StringBuilder()
        val base = state.optJSONObject("baseline") ?: JSONObject()
        sb.append("🧠 本机自动复盘（").append(state.optString("tag", "")).append("）\n")
        sb.append("台账 ").append(state.optInt("picks")).append(" 条，已结算 ")
            .append(state.optInt("settled")).append(" 条\n")
        if (base.optInt("n") > 0) {
            sb.append("基线：5日均值 ").append(fmt(base.optDouble("mean"))).append("%")
                .append(" ｜ 胜率 ").append(base.optDouble("win")).append("%")
                .append(" ｜ 盈亏比 ").append(base.optDouble("pl")).append("\n")
            sb.append("　　　10日均值 ").append(fmt(base.optDouble("mean10"))).append("%")
                .append(" ｜ 胜率 ").append(base.optDouble("win10")).append("%\n")
        } else {
            sb.append("基线：本机还没有可结算的选股记录（需同日之后至少 5 个交易日日线）\n")
        }
        val cf = state.optJSONArray("counterfactual") ?: JSONArray()
        if (cf.length() > 0) {
            sb.append("\n反事实对照（代码重算，不改参数）：\n")
            for (i in 0 until cf.length()) {
                val o = cf.optJSONObject(i) ?: continue
                if (o.optInt("n") <= 0) continue
                sb.append("  · ").append(o.optString("label")).append("：n=").append(o.optInt("n"))
                    .append(" ｜ 均值 ").append(fmt(o.optDouble("mean"))).append("%")
                    .append(" ｜ 胜率 ").append(o.optDouble("win")).append("%\n")
            }
        }
        val bk = state.optJSONArray("buckets") ?: JSONArray()
        if (bk.length() > 0) {
            sb.append("\n分桶（5日）：\n")
            for (i in 0 until bk.length()) {
                val o = bk.optJSONObject(i) ?: continue
                sb.append("  · ").append(o.optString("label")).append("：n=").append(o.optInt("n"))
                    .append(" ｜ 均值 ").append(fmt(o.optDouble("mean"))).append("%")
                    .append(" ｜ 胜率 ").append(o.optDouble("win")).append("%\n")
            }
        }
        val t = state.optJSONObject("tStats") ?: JSONObject()
        if (t.optInt("n") > 0) {
            sb.append("\n做T台账：已配对 ").append(t.optInt("n")).append(" 笔")
                .append(" ｜ 做T成功率 ").append(t.optDouble("win")).append("%")
                .append(" ｜ 均值 ").append(fmt(t.optDouble("mean"))).append("%")
                .append(" ｜ 盈亏比 ").append(t.optDouble("pl")).append("\n")
        }
        // 2026-12-13 用户口径：持仓管理复盘（收盘 + 次日行情）
        val hdTxt = state.optJSONObject("holdings")?.optString("text", "").orEmpty()
        if (hdTxt.isNotBlank()) sb.append("\n").append(hdTxt).append("\n")
        val hy = state.optJSONArray("hypotheses") ?: JSONArray()
        if (hy.length() > 0) {
            sb.append("\n归因：\n")
            for (i in 0 until hy.length()) {
                val o = hy.optJSONObject(i) ?: continue
                sb.append("  ").append(i + 1).append(". ").append(o.optString("claim")).append("\n")
            }
        }
        val txt = sb.toString().trimEnd()
        runCatching {
            File(ctx.filesDir, JSON_NAME).writeText(
                JSONObject().apply {
                    put("tag", state.optString("tag"))
                    put("generatedAt", System.currentTimeMillis())
                    put("text", txt)
                    put("state", state)
                }.toString()
            )
        }.onFailure { Log.w(TAG, "写 $JSON_NAME 失败: ${it.message}") }
        return txt
    }

    /** 读已生成的复盘文本（统计页用）；没有则返回 null。 */
    fun cachedText(ctx: Context): String? = runCatching {
        val f = File(ctx.filesDir, JSON_NAME)
        if (!f.exists() || f.length() == 0L) null
        else JSONObject(f.readText()).optString("text").takeIf { it.isNotBlank() }
    }.getOrNull()

    /** 读原始 JSON（上传 COS 给 PC 用）；没有则 null。 */
    fun cachedJson(ctx: Context): String? = runCatching {
        val f = File(ctx.filesDir, JSON_NAME)
        if (!f.exists() || f.length() == 0L) null else f.readText()
    }.getOrNull()

    /** 全流程：读台账 → 补前向 → 统计 → 持仓复盘 → 落盘。返回文本摘要。 */
    suspend fun run(ctx: Context, days: Int = 60): String {
        val picks = pmLoad(ctx, days)
        val samples = pmSnaps(ctx, picks)
        val trades = pmLoadTrades(ctx, days)
        val state = pmState(samples, trades, days)
        // 2026-12-13：持仓管理复盘（收盘 + 次日行情）并进同一份结果，统计页/对话框一起读
        state.put("holdings", pmHoldings(ctx, trades))
        return pmOut(ctx, state)
    }
}
