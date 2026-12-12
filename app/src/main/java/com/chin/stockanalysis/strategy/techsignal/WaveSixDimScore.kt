package com.chin.stockanalysis.strategy.techsignal

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import kotlin.math.abs
import kotlin.math.sqrt

/**
 * 六维波谷评分（APK 端独立实现，2026-11-24 用户任务1）。
 *
 * 与 PC `smalltools/_wave_point6.py` 同口径（§84/§87）：
 *  硬前提：价格波谷后 1~3 天的回升确认点（t+2 <= i，杜绝未来函数）
 *  ① OBV 波谷回升（2分，硬附加）
 *  ② WR1(10) > WR2(6)（1分，位置组）
 *  ③ BB 低位抬升 或 BB > BBMA5（1分）
 *  ④ MACD 绿柱连续2根缩短（1分，硬附加）
 *  ⑤ RSI1(6) < RSI2(12) 且收窄<2或转正（1分，位置组）
 *  ⑥ BIAS1(6) 负值回升 或 BIAS1 > BIAS2(12)（1分，位置组）
 *  位置组②③④⑤⑥中 WR/RSI/BIAS 合计最多2分
 *  总分 >= 5 且 三个硬条件(价格波谷 + OBV + MACD)全满足 → 买点
 *
 * 所有指标本机计算，不依赖 PC。输入需按日期升序。
 */
object WaveSixDimScore {

    data class Result(
        val score: Int,
        val ok: Boolean,
        val parts: List<String>,
        val priceTrough: Boolean,
        val obvOk: Boolean,
        val macdOk: Boolean,
        val wrOk: Boolean,
        val bbOk: Boolean,
        val rsiOk: Boolean,
        val biasOk: Boolean
    ) {
        val grade: String get() = when {
            score >= 6 && ok -> "S"
            score >= 5 && ok -> "A"
            score >= 4 -> "B"
            else -> "C"
        }
    }

    private fun sma(v: List<Double>, n: Int): Double? =
        if (v.size >= n) v.takeLast(n).average() else null

    /** RSI(Wilder 简化：N日涨跌均值比) */
    private fun rsi(c: List<Double>, n: Int, i: Int): Double? {
        if (i < n) return null
        var g = 0.0; var l = 0.0
        for (k in i - n + 1..i) {
            val d = c[k] - c[k - 1]
            if (d > 0) g += d else l += -d
        }
        return if (g + l > 0) 100.0 * g / (g + l) else 50.0
    }

    /** WR：n日内最高价距离当前收盘的百分比 */
    private fun wr(h: List<Double>, l: List<Double>, c: List<Double>, n: Int, i: Int): Double? {
        if (i < n - 1) return null
        val hh = h.subList(i - n + 1, i + 1).maxOrNull() ?: return null
        val ll = l.subList(i - n + 1, i + 1).minOrNull() ?: return null
        return if (hh > ll) (hh - c[i]) / (hh - ll) * 100 else 50.0
    }

    /** MACD 柱 = 2×(DIF - DEA) */
    private fun macdHist(c: List<Double>): List<Double?> {
        val out = MutableList<Double?>(c.size) { null }
        if (c.size < 35) return out
        fun ema(n: Int): List<Double> {
            val a = 2.0 / (n + 1)
            val r = mutableListOf(c[0])
            for (i in 1 until c.size) r.add(c[i] * a + r[i - 1] * (1 - a))
            return r
        }
        val e12 = ema(12); val e26 = ema(26)
        var dea = 0.0
        for (i in 25 until c.size) {
            val dif = e12[i] - e26[i]
            dea = dif * (2.0 / 10) + dea * (1 - 2.0 / 10)
            out[i] = 2 * (dif - dea)
        }
        return out
    }

    /** BB %B(20,2) */
    private fun percentB(c: List<Double>, i: Int): Double? {
        if (i < 19) return null
        val w = c.subList(i - 19, i + 1)
        val ma = w.average()
        val sd = sqrt(w.sumOf { (it - ma) * (it - ma) } / w.size)
        val up = ma + 2 * sd; val dn = ma - 2 * sd
        return if (up - dn > 1e-9) (c[i] - dn) / (up - dn) * 100 else 50.0
    }

    /**
     * 计算第 i 根（末根或历史某根）的六维评分。
     * bars 必须按日期升序、至少 80 根。
     */
    fun evaluate(bars: List<DailySnapshotEntity>, i: Int = bars.size - 1): Result {
        val n = bars.size
        if (n < 80 || i < 45 || i >= n) return Result(0, false, emptyList(), false, false, false, false, false, false, false)
        val c = bars.map { it.close }
        val h = bars.map { if (it.high > 0) it.high else it.close }
        val l = bars.map { if (it.low > 0) it.low else it.close }
        val v = bars.map { (it.volume ?: 0).toDouble() }
        val parts = mutableListOf<String>()

        // ── 硬前提：价格波谷后 1~3 天确认（t+2 <= i）──
        var troughLag = -1
        for (lag in 2..4) {
            val t = i - lag
            if (t < 3) continue
            val isLow = l[t] <= (l.subList(maxOf(0, t-2), minOf(n, t+3)).minOrNull() ?: l[t])
            if (isLow) { troughLag = lag; break }
        }
        val priceTrough = troughLag > 0 && c[i] > c[i - troughLag]

        // ── ① OBV（2分 + 硬附加）──
        val obv = DoubleArray(n)
        for (k in 1 until n) {
            obv[k] = obv[k-1] + when {
                c[k] > c[k-1] -> v[k]
                c[k] < c[k-1] -> -v[k]
                else -> 0.0
            }
        }
        val obvMa = sma(obv.take(i + 1).toList(), 20)
        var obvOk = false
        if (priceTrough) {
            // OBV 自身波谷后拐头
            for (lag in 1..4) {
                val t = i - lag
                if (t < 2) continue
                val tIsLow = obv[t] <= ((maxOf(0, t-2)..minOf(i, t+2)).map { obv[it] }.minOrNull() ?: obv[t])
                if (tIsLow && obv[t+1] > obv[t]) { obvOk = true; break }
            }
            // 退一步：OBV 连续2升且高于20日均值
            if (!obvOk && i >= 2 && obv[i] > obv[i-1] && obv[i-1] > obv[i-2] &&
                obvMa != null && obv[i] > obvMa) obvOk = true
        }
        var score = 0
        if (obvOk) { score += 2; parts.add("OBV波谷回升") }

        // ── ② WR1(10) > WR2(6) ──
        val w1 = wr(h, l, c, 10, i)
        val w2 = wr(h, l, c, 6, i)
        val wrOk = w1 != null && w2 != null && w1 > w2
        if (wrOk) parts.add("WR1>WR2")

        // ── ③ BB 低位抬升 / BB>BBMA5 ──
        val bb = percentB(c, i)
        val bbPrev = percentB(c, i - 1)
        val bbMa = if (i >= 4) (0..4).mapNotNull { percentB(c, i - it) }.average() else null
        val bbOk = bb != null && ((bb <= 15 && bbPrev != null && bb > bbPrev) ||
                                  (bbMa != null && bb > bbMa))
        if (bbOk) { score += 1; parts.add("BB抬升") }

        // ── ④ MACD 绿柱连续2根缩短 ──
        val mh = macdHist(c)
        val m0 = mh[i]; val m1 = mh[i-1]; val m2 = mh[i-2]
        val macdOk = m0 != null && m1 != null && m2 != null &&
                     ((m0 < 0 && m0 > m1 && m1 > m2) || (m0 > 0 && m0 < m1))
        if (macdOk) { score += 1; parts.add("MACD绿柱缩短") }

        // ── ⑤ RSI1<RSI2 且收窄/转正 ──
        val r1 = rsi(c, 6, i); val r2 = rsi(c, 12, i)
        val p1 = rsi(c, 6, i-1); val p2 = rsi(c, 12, i-1)
        val rsiOk = r1 != null && r2 != null && p1 != null && p2 != null &&
                    r1 < r2 && ((r2 - r1) < 2 || (r2 - r1) < (p2 - p1))
        if (rsiOk) parts.add("RSI空头收窄")

        // ── ⑥ BIAS1 负值回升 / BIAS1>BIAS2 ──
        // 2026-11-25 审查P1修：BIAS 必须只用截至 i 的数据（原来 sma(c,6) 取全序列末6根
        // = 混入 i+1 次日数据 → 未来函数，与 PC _phase4_indicators 口径分叉）
        val ma6 = sma(c.subList(0, i + 1), 6); val ma12 = sma(c.subList(0, i + 1), 12)
        val ma6p = sma(c.subList(0, i), 6)
        val bias1 = if (ma6 != null && ma6 > 0) (c[i]/ma6 - 1)*100 else null
        val bias1p = if (ma6p != null && ma6p > 0) (c[i-1]/ma6p - 1)*100 else null
        val bias2 = if (ma12 != null && ma12 > 0) (c[i]/ma12 - 1)*100 else null
        val biasOk = bias1 != null && ((bias1 < 0 && bias1p != null && bias1 > bias1p) ||
                                       (bias2 != null && bias1 > bias2))
        if (biasOk) parts.add("BIAS回升")

        // 位置组 WR/RSI/BIAS 合计最多 2 分
        val posScore = minOf(2, listOf(wrOk, rsiOk, biasOk).count { it })
        score += posScore

        val ok = score >= 5 && priceTrough && obvOk && macdOk
        return Result(score, ok, parts, priceTrough, obvOk, macdOk, wrOk, bbOk, rsiOk, biasOk)
    }
}
