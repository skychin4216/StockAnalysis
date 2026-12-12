package com.chin.stockanalysis.strategy.trade

import com.chin.stockanalysis.stock.database.StockDatabase

/**
 * 2026-11-08 用户需求：选股结果区把「当日选股 · 技术假设」整体换成「信号巡诊」——
 * 按周期窗口列出该周期最近选到的票 + 它们在窗口内的**实际走势**
 * （不再摆 11 列技术指标，那只是选股当时的静态假设）。
 *
 * 窗口（用户口径）：
 *   · 短线 ShortTermQuant → 近 10 个交易日
 *   · 中线 MidTermQuant   → 近 1~6 个月（≈120 交易日）
 *   · 长线 LongTermQuant  → 近 6~24 个月（≈480 交易日）
 *   · 基金 FundQuant      → 近 20 个交易日（= SimulatedPickEngine.FUND_MIN_HOLD_DAYS）
 *
 * 走势用 Unicode 块字符 sparkline（▁▂▃▄▅▆▇█）画在单元格里，手机窄屏也能一眼看出斜率。
 */
object PickSignalReview {

    private const val SPARK = "▁▂▃▄▅▆▇█"
    private const val MAX_POINTS = 14

    data class Row(
        val name: String,
        val code: String,
        val period: String,     // 2026-12-12：入选周期（短线/中线/长线/基金）
        val date: String,      // 入选日
        val entry: Double,     // 成本（入选时的价格）
        val last: Double,      // 最新收盘（窗口内最后一个交易日）
        val pct: Double,       // 至今涨跌 %
        val spark: String,     // 走势 sparkline
        val days: Int,         // 窗口内实际交易日数
        // 2026-11-13 用户口径：除成本/现价外，还要看到「近 10 个交易日的具体收盘价」（升序）
        val prices: List<Double>
    )

    val HEADER = listOf("名称", "代码", "周期", "入选日", "成本", "现价", "涨跌%", "走势", "近10日价")

    /**
     * 2026-12-12：source → 周期中文名（与 PC `smalltools/review/review_tools.py` 的
     * 「周期」列口径一致）。source 取值见下（全部来自实际写库处）：
     *   · watchlist：`shortterm` / `midterm` / `long_term` / `etf_five_condition`
     *     （[com.chin.stockanalysis.strategy.trade.QuantFragmentBase.getWatchlistSource]）
     *   · ai_selected_stock：`auto_pc_<period>` / `auto_auction_<period>`（PC 推送主表「周期」列
     *     本身就是 short/mid/long 英文）、`auto_<watchlistSource>`、`auto_<useCaseId>`、
     *     `auto_wbo_short`、`auto_local_first_limit` / `auto_local_shrink_smallcap`、
     *     `agent` / `deep_pipeline` / `deep_closed_loop`。
     * 精确匹配失败时按**包含关系**兜底（含 short → 短线，含 mid → 中线…），
     * 避免新 source 前缀出现时周期列退化成英文原文。
     */
    fun periodOf(source: String): String {
        val s = source.trim()
        if (s.isEmpty()) return "—"
        when (s) {
            "shortterm", "short", "auto_pc_short", "auto_local_short", "auto_auction_short" -> return "短线"
            "midterm", "mid", "auto_pc_mid", "auto_local_mid", "auto_auction_mid" -> return "中线"
            "long_term", "long", "auto_pc_long", "auto_local_long", "auto_auction_long" -> return "长线"
            "etf_five_condition", "fund", "auto_pc_fund", "auto_auction_fund" -> return "基金"
            "ShortTermQuant", "UltraShortQuant" -> return "短线"
            "MidTermQuant" -> return "中线"
            "LongTermQuant" -> return "长线"
            "FundQuant" -> return "基金"
        }
        val low = s.lowercase()
        return when {
            low.contains("short") -> "短线"
            low.contains("mid") -> "中线"
            low.contains("long") -> "长线"
            low.contains("fund") || low.contains("etf") -> "基金"
            else -> s
        }
    }

    /** 周期 → (窗口交易日数, 窗口文案) */
    fun windowOf(quantType: String): Pair<Int, String> = when (quantType) {
        "MidTermQuant" -> 120 to "近 1~6 个月"
        "LongTermQuant" -> 480 to "近 6~24 个月"
        "FundQuant" -> 20 to "近 20 个交易日"
        else -> 10 to "近 10 个交易日"
    }

    suspend fun build(
        db: StockDatabase,
        source: String,
        windowDays: Int,
        limit: Int = 12,
        ctx: android.content.Context? = null
    ): List<Row> {
        val dates = runCatching { db.dailySnapshotDao().getAvailableDates(windowDays) }
            .getOrDefault(emptyList())
        if (dates.isEmpty()) return emptyList()
        val start = dates.last()
        // 2026-11-09 用户口径：同一只票多次入选只显示一行（保留最早入选日），
        // 名称后加 (N) 标注入选次数，如「光迅科技(2)」= 入选过 2 次。
        val picks = runCatching { db.userWatchlistDao().getBySource(source) }
            .getOrDefault(emptyList())
            .filter { it.addedDate >= start }
            .groupBy { bare(it.stockCode) }
            .mapNotNull { (_, list) -> list.minByOrNull { it.addedDate }?.let { it to list.size } }
            .sortedByDescending { it.first.addedDate }
            .take(limit)
        // 2026-12-09：巡诊取价前按需补最新交易日（原来直接用 daily_snapshot 末根，
        // 部分票末根停在 12-07 → 显示旧价甚至整行消失）。
        if (ctx != null && picks.isNotEmpty()) {
            runCatching { SnapshotRefresher.refresh(ctx, picks.map { it.first.stockCode }) }
        }
        return picks.mapNotNull { (p, cnt) ->
            val snaps = snapsOf(db, p.stockCode, windowDays + 5)
            if (snaps.isEmpty()) return@mapNotNull null
            val after = snaps.filter { it.first >= p.addedDate }.ifEmpty { snaps }
            val entry = if (p.buyPrice > 0) p.buyPrice else after.first().second
            val last = after.last().second
            val nm = p.stockName.ifBlank { bare(p.stockCode) }
            Row(
                name = if (cnt > 1) "$nm($cnt)" else nm,
                code = bare(p.stockCode),
                period = periodOf(p.source.ifBlank { source }),
                date = p.addedDate,
                entry = entry,
                last = last,
                pct = if (entry > 0) (last / entry - 1) * 100 else 0.0,
                spark = sparkline(after.map { it.second }),
                days = after.size,
                prices = after.takeLast(10).map { it.second }
            )
        }
    }

    /** 表体单元格（与 [HEADER] 一一对应）。 */
    fun cells(r: Row): List<String> = listOf(
        r.name, r.code, r.period, r.date,
        fmt(r.entry), fmt(r.last),
        String.format("%+.2f", r.pct),
        r.spark,
        if (r.prices.isEmpty()) "—" else r.prices.joinToString(" ") { fmt(it) }
    )

    private fun fmt(v: Double): String =
        if (v <= 0) "—" else String.format("%.2f", v)

    private fun bare(code: String): String {
        val digits = code.filter { it.isDigit() }
        return if (digits.length > 6) digits.takeLast(6) else digits
    }

    private suspend fun snapsOf(
        db: StockDatabase,
        code: String,
        limit: Int
    ): List<Pair<String, Double>> {
        val b = bare(code)
        val tries = listOf(code, b, "sh$b", "sz$b", "bj$b").distinct()
        for (t in tries) {
            val rows = runCatching { db.dailySnapshotDao().getByCode(t, limit) }
                .getOrDefault(emptyList())
            if (rows.isNotEmpty()) return rows.sortedBy { it.date }.map { it.date to it.close }
        }
        return emptyList()
    }

    private fun sparkline(values: List<Double>): String {
        if (values.isEmpty()) return "—"
        val step = maxOf(1, (values.size + MAX_POINTS - 1) / MAX_POINTS)
        val sampled = values.filterIndexed { i, _ -> i % step == 0 || i == values.lastIndex }
        val mn = sampled.min()
        val mx = sampled.max()
        val span = mx - mn
        return buildString {
            for (v in sampled) {
                val idx = if (span <= 1e-9) SPARK.length / 2
                else ((v - mn) / span * (SPARK.length - 1)).toInt().coerceIn(0, SPARK.length - 1)
                append(SPARK[idx])
            }
        }
    }
}
