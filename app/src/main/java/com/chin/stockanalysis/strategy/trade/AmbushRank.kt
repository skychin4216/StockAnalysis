package com.chin.stockanalysis.strategy.trade

import android.content.Context
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File

/**
 * ## 📡 雷达 TOP10 —— **APK 纯本机实现**。
 *
 * 2026-11-08 用户口径：「雷达板块只使用 apk 的数据，PC 的抄底候选大概率是亏的」。
 * 四路输入全部改为本机，不再读任何 PC 下发文件：
 *
 * | 来源 | 本机数据 | 加分 |
 * |---|---|---|
 * | 抄底 | `daily_snapshot` 全池扫连跌/超跌（连跌≥5 / 段跌≥10+RSI6≤30 / 连跌≥4+段跌≥8），取最深 40 只 | 15 |
 * | ETF持仓 | **assets 内置** `data/_etf_holdings.json` 只取清单与共持数，pos60 由本机日线现算；≤-35 加 20，否则 14，≥2 只共持再 +6 | 14~26 |
 * | 高息 | `filesDir/dividend_local.json`（本机 `DividendScanner`），S 25 / A 18 / 入场 10，股息率≥5% 再 +5 | 10~30 |
 * | 本机低吸 | 本机日线算 60 日回撤 + RSI6：dd60∈[-25,-12] 且 RSI6<30 → 22；dd60∈[-12,-8] 且 RSI6<40 → 10 | 10~22 |
 *
 * ⑤ 趋势加分同样用本机日线现算（MA5/10/20/60，只加不扣）。
 * 打分：基础 50 + 各路加分 + 多路共振（每多一路 +8）+ 趋势，上限 99，取前 N。
 * ⚠ 纯展示层排序，不参与也不改动任何选股链路。
 *
 * 已移除的 PC 依赖：`dip_universe_cache.json`、`etf_live_picks.json`、
 * `filesDir/_etf_holdings.json`（PC 推的覆盖副本）、`dividend_watch.json`。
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
        /** 兼容旧字段（原 PC 连板提示），本机自算恒为空。纯展示，不参与打分。 */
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

    /** 本机全池日线算出的精简指标，避免把 700 只 × 90 根 Entity 常驻内存。 */
    private data class M(
        val code: String,
        val bare: String,
        val name: String,
        val price: Double,
        val streak: Int,
        val drop: Double,
        val rsi6: Double,
        val pos60: Double,
        val trend: Double,
        val trendLabel: String
    )

    /**
     * #5 趋势加分（原 PC `_ambush_rank._trend_of` 同口径）：
     * MA5>MA10>MA20>MA60 且 MA20 上行 → 12「趋势多头」；MA5>MA20 且 MA20 上行 → 8「均线向上」；
     * 站上 MA20 且 MA20 上行 → 5。均线没走顺 = 0，**不扣分**（只在雷达排序里加分，不进选股 DAG）。
     */
    private fun trendOf(bars: List<DailySnapshotEntity>): Pair<Double, String> {
        if (bars.size < 65) return 0.0 to ""
        val c = bars.map { it.close }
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

    /** 近 6 日涨跌额口径的 RSI（与 DipPageFragment / EtfDipNodes 的 RSI6 一致）。 */
    private fun rsi6(c: List<Double>): Double {
        if (c.size < 7) return 50.0
        var up = 0.0
        var dn = 0.0
        for (i in c.size - 6 until c.size) {
            val d = c[i] - c[i - 1]
            if (d > 0) up += d else dn -= d
        }
        val s = up + dn
        return if (s <= 0) 50.0 else up / s * 100
    }

    private fun readJson(f: File): JSONObject? = try {
        if (f.exists() && f.length() > 2L) JSONObject(f.readText()) else null
    } catch (_: Exception) {
        null
    }

    /** 只读 APK 内置 ETF 持仓清单（**不看 filesDir 里 PC 推的覆盖副本**）。 */
    private fun builtInEtfHoldings(ctx: Context): JSONObject? = try {
        ctx.assets.open("data/_etf_holdings.json").bufferedReader().use { JSONObject(it.readText()) }
    } catch (_: Exception) {
        null
    }

    suspend fun rank(ctx: Context, top: Int = 10): List<Row> = withContext(Dispatchers.IO) {
        // ── ⓪ 一次全池扫描，本机算出所有后续要用的指标 ──
        val metrics = LinkedHashMap<String, M>()   // bare 6 位 -> 指标
        val dao = runCatching {
            com.chin.stockanalysis.stock.database.StockDatabase.getInstance(ctx).dailySnapshotDao()
        }.getOrNull()
        if (dao != null) {
            val codes = runCatching { dao.getAllCodes() }.getOrDefault(emptyList())
            for (code in codes) {
                val desc = runCatching { dao.getByCode(code, 90) }.getOrDefault(emptyList())
                if (desc.size < 25) continue
                val bars = desc.sortedBy { it.date }
                val c = bars.map { it.close }
                val last = c.last()
                if (last <= 0) continue
                val chg = bars.map { it.changePct }
                // 连跌天数：从最新往前数收阴，平盘不打断、收阳即停，上限 15
                var streak = 0
                for (i in chg.size - 1 downTo 0) {
                    if (chg[i] < 0) streak++ else if (chg[i] > 0) break
                    if (streak >= 15) break
                }
                val baseIdx = (c.size - 1 - streak).coerceAtLeast(0)
                val drop = if (streak > 0 && c[baseIdx] > 0) (last / c[baseIdx] - 1) * 100 else 0.0
                val max60 = c.takeLast(60).maxOrNull() ?: last
                val pos60 = if (max60 > 0) (last / max60 - 1) * 100 else 0.0
                val (tb, tl) = trendOf(bars)
                val bare = code.takeLast(6)
                metrics[bare] = M(
                    code = code, bare = bare, name = bars.last().name, price = last,
                    streak = streak, drop = drop, rsi6 = rsi6(c), pos60 = pos60,
                    trend = tb, trendLabel = tl
                )
            }
        }

        val pool = LinkedHashMap<String, Acc>()
        fun put(bare: String, name: String, price: Double, src: String, why: String, bonus: Double) {
            val a = pool.getOrPut(bare) { Acc(bare) }
            if (a.name.isBlank() && name.isNotBlank()) a.name = name
            if (a.price <= 0 && price > 0) a.price = price
            a.add(src, why, bonus)
        }

        // ── ① 本机抄底（连跌 / 超跌），只取跌得最深的前 40 只，避免淹没其它路 ──
        val dip = metrics.values.filter { m ->
            m.streak >= 5 ||
                (m.streak >= 4 && m.drop >= 10 && m.rsi6 <= 30) ||
                (m.streak >= 4 && m.drop >= 8)
        }.sortedBy { it.drop }.take(40)
        for (m in dip) {
            val cat = when {
                m.streak >= 4 && m.drop >= 10 && m.rsi6 <= 30 -> "超跌"
                m.streak >= 5 -> "连跌"
                else -> "短线连跌"
            }
            put(
                m.bare, m.name, m.price, "抄底",
                "$cat ${m.streak}连跌 段跌%.1f%% RSI6=%.1f".format(m.drop, m.rsi6), 15.0
            )
        }

        // ── ② ETF 持仓低位：清单来自 APK 内置 assets，pos60 由本机日线现算 ──
        builtInEtfHoldings(ctx)?.optJSONObject("stocks")?.let { stocks ->
            val keys = stocks.keys()
            while (keys.hasNext()) {
                val key = keys.next()
                val bare = key.takeLast(6)
                val m = metrics[bare] ?: continue
                if (m.pos60 > -25) continue
                val v = stocks.optJSONObject(key) ?: continue
                val n = v.optInt("n", 0)
                var bonus = if (m.pos60 <= -35) 20.0 else 14.0
                var why = "距60高%.1f%%(本机)".format(m.pos60)
                if (n >= 2) {
                    bonus += 6
                    why += " ${n}只ETF共持"
                }
                put(bare, v.optString("name").ifBlank { m.name }, m.price, "ETF持仓", why, bonus)
            }
        }

        // ── ③ 高息（本机 DividendScanner 结果，不回落 PC 包）──
        readJson(File(ctx.filesDir, "dividend_local.json"))
            ?.optJSONArray("rows")?.let { rows ->
                for (i in 0 until rows.length()) {
                    val r = rows.optJSONObject(i) ?: continue
                    val g = r.optString("grade")
                    val st = r.optString("state")
                    if (g != "S" && g != "A" && !st.contains("入场")) continue
                    val dy = r.optDouble("div_yield", 0.0)
                    var bonus = when (g) {
                        "S" -> 25.0
                        "A" -> 18.0
                        else -> 10.0
                    }
                    if (dy >= 5) bonus += 5
                    put(
                        r.optString("code").takeLast(6), r.optString("name"),
                        r.optDouble("price", 0.0), "高息",
                        "股息%.2f%% %s".format(dy, st.ifBlank { g }), bonus
                    )
                }
            }

        // ── ④ 本机低吸（60 日回撤 + RSI6），替代 PC 下发的 etf_live_picks.json ──
        val signal = metrics.values.filter { m -> m.pos60 in -25.0..-12.0 && m.rsi6 < 30 }
            .sortedBy { it.rsi6 }.take(40)
        val signalSet = HashSet<String>()
        for (m in signal) {
            signalSet.add(m.bare)
            put(
                m.bare, m.name, m.price, "本机低吸",
                "回撤60日%.1f%% RSI6=%.1f".format(m.pos60, m.rsi6), 22.0
            )
        }
        metrics.values.filter { m ->
            m.bare !in signalSet && m.pos60 in -12.0..-8.0 && m.rsi6 < 40
        }.sortedBy { it.rsi6 }.take(15).forEach { m ->
            put(
                m.bare, m.name, m.price, "本机低吸",
                "接近低吸区 回撤%.1f%%".format(m.pos60), 10.0
            )
        }

        // ── ⑤ 趋势加分 + 名称/现价兜底（复用 ⓪ 的结果，不再查库）──
        for ((bare, a) in pool) {
            val m = metrics[bare] ?: continue
            a.trendBonus = m.trend
            a.trendLabel = m.trendLabel
            if (a.price <= 0) a.price = m.price
            if (a.name.isBlank() || a.name == bare) a.name = m.name.ifBlank { bare }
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
