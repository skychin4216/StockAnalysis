package com.chin.stockanalysis.strategy.trade

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase
import java.time.DayOfWeek
import java.time.LocalDate
import kotlin.math.sqrt

/**
 * 做T / 解套 「参数」列补全（2026-10-14）。
 *
 * 背景：对照 docs/持仓管理/股票功能参数实战分析_做T_解套_选股.md，
 * 做T 缺 MACD / WR / RSI / BOLL下轨 / 风控项；
 * 解套 缺 筹码峰 / MA20-60 / 周线MACD / 资金连续性 / 换手 / 量比 / 成交额。
 * 这里用**本地日K**把这些算出来，统一追加进「参数」列（用户可点按拷贝）。
 *
 * 说明：资金连续性（主力5/10/20日累计净流入）需要资金流历史，本机日K算不出，标「—」。
 */
object TradeTechExtras {

    data class Extras(
        val ma20: Double = Double.NaN,
        val ma60: Double = Double.NaN,
        val bollLow: Double = Double.NaN,
        val bollUp: Double = Double.NaN,
        val macdText: String = "—",
        val rsi6: Double = Double.NaN,
        val wr10: Double = Double.NaN,       // 文档口径：越大越超卖（0~100）
        val volRatio: Double = Double.NaN,   // 量比 = 今量 / 近5日均量
        val chipPeak: Double = Double.NaN,   // 筹码峰 ≈ 近120日 VWAP（成交密集区代理）
        val weeklyMacd: String = "—",
        val amount: Double = Double.NaN,     // 最新成交额（元）
        val amp20: Double = Double.NaN       // 近20日平均振幅%
    )

    suspend fun compute(ctx: Context, code: String): Extras {
        return try {
            val db = StockDatabase.getInstance(ctx)
            val snaps = db.dailySnapshotDao().getByCode(code, 250)
            if (snaps.isEmpty()) return Extras()
            val closes = snaps.map { it.close }
            val highs = snaps.map { it.high }
            val lows = snaps.map { it.low }
            val vols = snaps.map { it.volume }
            val n = closes.size

            fun ma(k: Int): Double = if (n >= k) closes.takeLast(k).average() else Double.NaN
            val m20 = ma(20); val m60 = ma(60)

            var bollLow = Double.NaN; var bollUp = Double.NaN
            if (n >= 20 && !m20.isNaN()) {
                val w = closes.takeLast(20)
                val sd = sqrt(w.map { (it - m20) * (it - m20) }.average())
                bollLow = m20 - 2 * sd; bollUp = m20 + 2 * sd
            }

            // MACD(12,26,9)
            val macdText = macdTextOf(closes)

            // RSI6（2026-10-28 统一口径：**Wilder 平滑**，与 vnpy ArrayManager.rsi /
            // PC `smalltools/_indicators.py::rsi` 同一公式；原实现是 6 根累计涨跌比，
            // 与专业口径差 1~2 个点，会让超卖判定在阈值附近抖动）
            var rsi = Double.NaN
            if (n >= 7) {
                val p = 6
                var g = 0.0
                var l = 0.0
                for (i in 1..p) {
                    val d = closes[i] - closes[i - 1]
                    if (d > 0) g += d else l += -d
                }
                g /= p
                l /= p
                for (i in p + 1 until n) {
                    val d = closes[i] - closes[i - 1]
                    g = (g * (p - 1) + maxOf(0.0, d)) / p
                    l = (l * (p - 1) + maxOf(0.0, -d)) / p
                }
                rsi = if (l == 0.0) 100.0 else 100.0 - 100.0 / (1 + g / l)
            }

            // WR10：文档口径 越大越超卖 = (10日最高 - 今收) / (10日最高 - 10日最低) * 100
            var wr = Double.NaN
            if (n >= 10) {
                val hh = highs.takeLast(10).maxOrNull() ?: Double.NaN
                val ll = lows.takeLast(10).minOrNull() ?: Double.NaN
                if (!hh.isNaN() && !ll.isNaN() && hh > ll) wr = (hh - closes.last()) / (hh - ll) * 100
            }

            // 量比
            var vr = Double.NaN
            if (n >= 6) {
                val base = vols.takeLast(6).dropLast(1).average()
                if (base > 0) vr = vols.last() / base
            }

            // 筹码峰 ≈ 近120日 VWAP
            var chip = Double.NaN
            val w120 = snaps.takeLast(120)
            val sumV = w120.sumOf { it.volume }
            if (sumV > 0) {
                var num = 0.0
                for (s in w120) num += s.close * s.volume
                chip = num / sumV
            }

            val weekly = weeklyMacdOf(snaps.map { it.date to it.close })
            val amt = if (n > 0) vols.last() * closes.last() * 100.0 else Double.NaN  // volume 按手 → ×100 股

            var amp20 = Double.NaN
            if (n >= 21) {
                var s = 0.0; var c = 0
                for (i in n - 20 until n) {
                    val prev = closes[i - 1]
                    if (prev > 0) { s += (highs[i] - lows[i]) / prev * 100; c++ }
                }
                if (c > 0) amp20 = s / c
            }

            Extras(m20, m60, bollLow, bollUp, macdText, rsi, wr, vr, chip, weekly, amt, amp20)
        } catch (_: Exception) {
            Extras()
        }
    }

    private fun macdTextOf(closes: List<Double>): String {
        val n = closes.size
        if (n < 27) return "—（数据不足）"
        val a12 = 2.0 / 13.0; val a26 = 2.0 / 27.0
        var x12 = closes.take(12).average(); var x26 = closes.take(26).average()
        val difs = ArrayList<Double>()
        for (i in 26 until n) {
            x12 = a12 * closes[i] + (1 - a12) * x12
            x26 = a26 * closes[i] + (1 - a26) * x26
            difs.add(x12 - x26)
        }
        if (difs.isEmpty()) return "—"
        val a9 = 2.0 / 10.0
        var dea = difs.first()
        for (i in 1 until difs.size) dea = a9 * difs[i] + (1 - a9) * dea
        val dif = difs.last()
        return when {
            dif > dea && dif > 0 -> "零轴上金叉"
            dif > dea -> "金叉(零轴下)"
            dif < dea && dif < 0 -> "零轴下死叉"
            else -> "死叉"
        }
    }

    /** 日K 聚合到周（每周最后一根收盘）后算 MACD(12,26,9)。 */
    private fun weeklyMacdOf(rows: List<Pair<String, Double>>): String {
        val byWeek = LinkedHashMap<String, Double>()
        for ((d, c) in rows) {
            val k = try {
                LocalDate.parse(d).with(DayOfWeek.MONDAY).toString()
            } catch (_: Exception) { d }
            byWeek[k] = c
        }
        val closes = byWeek.values.toList()
        if (closes.size < 27) return "—（周线不足）"
        val t = macdTextOf(closes)
        return if (t == "—（数据不足）" || t == "—") "—（周线不足）" else "周线$t"
    }

    /** 按 tab 组装补充参数串：做T=MACD/RSI/WR/BOLL下轨/风控；解套=MA20-60/周线/筹码峰/换手/量比/成交额/资金连续性。 */
    fun formatFor(isTt: Boolean, e: Extras, turnover: Double): String {
        // 注意：Java/Kotlin 的 Formatter 不支持 C 风格的 "%.*f"，必须拼出精度数字
        fun f(v: Double, n: Int = 2): String =
            if (v.isNaN() || v.isInfinite()) "—" else "%.${n}f".format(v)
        return if (isTt) {
            "MACD=${e.macdText} RSI6=${f(e.rsi6, 1)} WR10=${f(e.wr10, 1)} " +
                "BOLL下=${f(e.bollLow)} 量比=${f(e.volRatio)} " +
                "风控:仓位≤30%/跌破买回点止损/震荡市不过夜"
        } else {
            "MA20=${f(e.ma20)} MA60=${f(e.ma60)} ${e.weeklyMacd} " +
                "筹码峰≈${f(e.chipPeak)} 换手=${if (turnover > 0) "%.2f%%".format(turnover) else "—"} " +
                "量比=${f(e.volRatio)} 成交额=${fmtAmount(e.amount)} 资金连续性=—(需资金流数据)"
        }
    }

    private fun fmtAmount(v: Double): String = when {
        v.isNaN() || v <= 0 -> "—"
        v >= 1e8 -> "%.2f亿".format(v / 1e8)
        v >= 1e4 -> "%.0f万".format(v / 1e4)
        else -> "%.0f".format(v)
    }
}
