package com.chin.stockanalysis.strategy.trade

import android.content.Context
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File

/**
 * ## 📡 雷达 TOP10 —— **APK 端实现**（2026-11-05 用户要求「apk 端自己也实现自己的雷达算法」）
 *
 * 与 PC `smalltools/_ambush_rank.py` **同口径**（同样的四路来源、同样的加分表、同样的多路共振 +8），
 * 只是数据全部取自本机文件，不依赖 PC 实时推送：
 *
 * | 来源 | APK 数据 | 加分 |
 * |---|---|---|
 * | 抄底 | `filesDir/dip_universe_cache.json` 的 `groups`（ETF低吸 22 / 埋伏 18 / 连跌·超跌 15 / 主力 15 / 其他 10） | 见左 |
 * | ETF持仓 | `EtfHoldingsStore`（assets 或 PC 推的 `_etf_holdings.json`），`pos60 ≤ -25` 才收；≤-35 加 20，否则 14；≥2 只 ETF 共持再 +6 | 14~26 |
 * | 高息 | `filesDir/dividend_local.json`（本机 `DividendScanner` 计算），S 25 / A 18 / 入场 10，股息率 ≥5% 再 +5 | 10~30 |
 * | ETF低吸 | `filesDir/etf_live_picks.json`（若存在），今日信号 22 / 观察池 10 | 10~22 |
 *
 * 打分：基础 50 + 各路加分 + 多路共振（每多一路 +8），上限 99，取前 N。
 * ⚠ 纯展示层排序，不参与也不改动任何选股链路。
 */
object AmbushRank {

    data class Row(
        val code: String,
        val name: String,
        val score: Double,
        val price: Double,
        val zone: String,
        val reason: String,
        val sources: List<String>,
        /** §37 A 软标注：连板提示文案（PC 下发；本机自算为空）。纯展示，不参与打分。 */
        val limitHint: String = "",
        /** #5（2026-11-05）：趋势加分（12 趋势多头 / 8 均线向上 / 5 站上MA20），只加不扣。 */
        val trendBonus: Double = 0.0,
        val trendLabel: String = ""
    )

    private class Acc(val code: String) {
        var name: String = ""
        var price: Double = 0.0
        var trendBonus: Double = 0.0
        var trendLabel: String = ""
        val hits = mutableListOf<Triple<String, String, Double>>()
        val sources = mutableListOf<String>()

        fun add(src: String, why: String, bonus: Double) {
            if (src !in sources) sources.add(src)
            hits.add(Triple(src, why, bonus))
        }
    }

    /** 裸 6 位补市场前缀（daily_snapshot 的 code 带前缀）。 */
    private fun fullCode(bare: String): String {
        if (bare.length != 6 || !bare.all { it.isDigit() }) return bare
        return (if (bare[0] in "56") "sh" else if (bare[0] in "013") "sz" else "bj") + bare
    }

    /**
     * #5 趋势加分（与 PC `_ambush_rank._trend_of` **同口径**）：
     * MA5>MA10>MA20>MA60 且 MA20 上行 → 12「趋势多头」；MA5>MA20 且 MA20 上行 → 8「均线向上」；
     * 站上 MA20 且 MA20 上行 → 5。均线没走顺 = 0，**不扣分**（只在雷达排序里加分，不进选股 DAG）。
     */
    private fun trendOf(bars: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>): Pair<Double, String> {
        if (bars.size < 65) return 0.0 to ""
        val c = bars.sortedBy { it.date }.map { it.close.toDouble() }
        fun ma(off: Int, n: Int): Double {
            val end = c.size - off
            if (end - n < 0) return Double.NaN
            var s = 0.0
            for (i in end - n until end) s += c[i]
            return s / n
        }
        val ma5 = ma(0, 5)
        val ma10 = ma(0, 10)
        val ma20 = ma(0, 20)
        val ma60 = ma(0, 60)
        val prev20 = ma(5, 20)
        if (ma5.isNaN() || ma10.isNaN() || ma20.isNaN() || ma60.isNaN() || prev20.isNaN()) return 0.0 to ""
        val up20 = ma20 > prev20
        val price = c.last()
        return when {
            ma5 > ma10 && ma10 > ma20 && ma20 > ma60 && up20 -> 12.0 to "趋势多头"
            ma5 > ma20 && up20 -> 8.0 to "均线向上"
            price > ma20 && up20 -> 5.0 to "站上MA20"
            else -> 0.0 to ""
        }
    }

    private fun readJson(f: File): JSONObject? = try {
        if (f.exists() && f.length() > 2L) JSONObject(f.readText()) else null
    } catch (_: Exception) {
        null
    }

    suspend fun rank(ctx: Context, top: Int = 10): List<Row> = withContext(Dispatchers.IO) {
        val pool = LinkedHashMap<String, Acc>()

        fun acc(code: String?): Acc? {
            val c = (code ?: "").trim()
            if (c.length < 6) return null
            val bare = c.takeLast(6)
            return pool.getOrPut(bare) { Acc(bare) }
        }

        // ── ① 抄底四路（groups: 分类 → [{code,name,price?}]）──
        readJson(File(ctx.filesDir, "dip_universe_cache.json"))
            ?.optJSONObject("groups")?.let { groups ->
                val keys = groups.keys()
                while (keys.hasNext()) {
                    val cat = keys.next()
                    val arr = groups.optJSONArray(cat) ?: continue
                    val bonus = when {
                        cat.contains("ETF低吸") -> 22.0
                        cat.contains("埋伏") -> 18.0
                        cat.contains("连跌") || cat.contains("超跌") -> 15.0
                        cat.contains("主力") -> 15.0
                        else -> 10.0
                    }
                    for (i in 0 until arr.length()) {
                        val o = arr.optJSONObject(i) ?: continue
                        val a = acc(o.optString("code")) ?: continue
                        if (a.name.isBlank()) a.name = o.optString("name")
                        if (a.price <= 0) a.price = o.optDouble("price", o.optDouble("close", 0.0))
                        a.add("抄底", cat, bonus)
                    }
                }
            }

        // ── ② ETF 持仓低位（季报级覆盖矩阵，PC 生成 / assets 内置）──
        com.chin.stockanalysis.strategy.topology.nodes.EtfHoldingsStore.load(ctx)
            ?.optJSONObject("stocks")?.let { stocks ->
                val keys = stocks.keys()
                while (keys.hasNext()) {
                    val code = keys.next()
                    val v = stocks.optJSONObject(code) ?: continue
                    val pos60 = v.optDouble("pos60", 0.0)
                    if (pos60 > -25) continue
                    val a = acc(code) ?: continue
                    if (a.name.isBlank()) a.name = v.optString("name")
                    val n = v.optInt("n", 0)
                    var bonus = if (pos60 <= -35) 20.0 else 14.0
                    var why = "距60高%.1f%%".format(pos60)
                    if (n >= 2) {
                        bonus += 6
                        why += " ${n}只ETF共持"
                    }
                    a.add("ETF持仓", why, bonus)
                }
            }

        // ── ③ 高息（本机优先，退回落盘的 PC 包）──
        (readJson(File(ctx.filesDir, "dividend_local.json"))
            ?: readJson(File(ctx.filesDir, "dividend_watch.json")))
            ?.optJSONArray("rows")?.let { rows ->
                for (i in 0 until rows.length()) {
                    val r = rows.optJSONObject(i) ?: continue
                    val g = r.optString("grade")
                    val st = r.optString("state")
                    if (g != "S" && g != "A" && !st.contains("入场")) continue
                    val a = acc(r.optString("code")) ?: continue
                    if (a.name.isBlank()) a.name = r.optString("name")
                    if (a.price <= 0) a.price = r.optDouble("price", 0.0)
                    val dy = r.optDouble("div_yield", 0.0)
                    var bonus = when (g) {
                        "S" -> 25.0
                        "A" -> 18.0
                        else -> 10.0
                    }
                    if (dy >= 5) bonus += 5
                    a.add("高息", "股息%.2f%% %s".format(dy, st.ifBlank { g }), bonus)
                }
            }

        // ── ④ ETF 低吸（PC 下发才有的包，缺失则跳过该路）──
        readJson(File(ctx.filesDir, "etf_live_picks.json"))?.let { j ->
            j.optJSONArray("signal_today")?.let { arr ->
                for (i in 0 until arr.length()) {
                    val o = arr.optJSONObject(i) ?: continue
                    val a = acc(o.optString("code")) ?: continue
                    if (a.name.isBlank()) a.name = o.optString("name")
                    if (a.price <= 0) a.price = o.optDouble("close", 0.0)
                    a.add("ETF低吸", "回撤60日%.1f%% RSI6=%.1f".format(
                        o.optDouble("dd60", 0.0), o.optDouble("rsi6", 0.0)), 22.0)
                }
            }
            j.optJSONArray("approach")?.let { arr ->
                for (i in 0 until minOf(arr.length(), 15)) {
                    val o = arr.optJSONObject(i) ?: continue
                    val a = acc(o.optString("code")) ?: continue
                    if (a.name.isBlank()) a.name = o.optString("name")
                    if (a.price <= 0) a.price = o.optDouble("close", 0.0)
                    a.add("ETF低吸", "接近低吸区 回撤%.1f%%".format(o.optDouble("dd60", 0.0)), 10.0)
                }
            }
        }

        // ── ⑤ #5 趋势加分（2026-11-05，本机 daily_snapshot 现算，与 PC `_trend_of` 同口径）──
        // 只对池内候选算（几十只），不扫全池；顺带补上缺失的现价（本地最新收盘）。
        val dao = runCatching {
            com.chin.stockanalysis.stock.database.StockDatabase.getInstance(ctx).dailySnapshotDao()
        }.getOrNull()
        if (dao != null) {
            for ((bare, a) in pool) {
                val bars = runCatching { dao.getByCode(fullCode(bare), 90) }.getOrDefault(emptyList())
                if (bars.isEmpty()) continue
                val (b, label) = trendOf(bars)
                a.trendBonus = b
                a.trendLabel = label
                if (a.price <= 0) {
                    a.price = bars.maxByOrNull { it.date }?.close?.toDouble() ?: 0.0
                }
            }
        }

        pool.values.map { a ->
            var score = 50.0 + a.hits.sumOf { it.third } + a.trendBonus
            val extra = a.sources.size - 1
            if (extra > 0) score += 8.0 * extra
            Row(
                code = a.code,
                name = a.name.ifBlank { a.code },
                score = minOf(score, 99.0),
                price = a.price,
                zone = if (a.price > 0) "%.2f~%.2f".format(a.price * 0.98, a.price * 1.02) else "—",
                reason = buildString {
                    append(a.hits.joinToString(" · ") { "${it.first}(${it.second})" })
                    if (a.trendLabel.isNotBlank()) {
                        append(" · 趋势+%d(%s)".format(a.trendBonus.toInt(), a.trendLabel))
                    }
                },
                sources = a.sources,
                trendBonus = a.trendBonus,
                trendLabel = a.trendLabel
            )
        }.sortedWith(
            compareByDescending<Row> { it.score }
                .thenByDescending { it.sources.size }
                .thenBy { it.code }
        ).take(top.coerceAtLeast(1))
    }
}
