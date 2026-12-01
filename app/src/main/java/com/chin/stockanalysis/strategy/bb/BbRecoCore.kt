package com.chin.stockanalysis.strategy.bb

/**
 * ## BB（布林极限）每日荐股核心（纯 Kotlin，可 JVM 单测）
 *
 * 指标（通达信口径，与 BollingerFragment 一致）：
 *  MID=EMA(C,N)；STD=样本标准差(C,N)；UPPER/LOWER=MID±K·STD；UB/LB=REF(…,1)；
 *  RAWBB=(C−LB)/(UB−LB)×100；MA6=MA(RAWBB,M)。
 *
 * 信号（2026-11-20 切换，48 票回测中位 +9.8%/MDD -45%，优于旧 MA6 拐点 -4.6%/-42%）：
 *  - BB 上穿 MA6（RAWBB[t-1]≤MA6[t-1] 且 RAWBB[t]>MA6[t]）→ 买入；
 *  - 跌破 MA6 下方 10（RAWBB[t] < MA6[t]−10，缓冲带避免小回调洗出）→ 卖出。
 * 另加趋势闸门（Top10 过滤）：MA6 中期下行且收盘低于价格 MA20 的票不进榜。
 *
 * 回测口径：t 收盘出信号 → t+1 开盘成交，单边费率，只做多满仓进出。
 * 全量重放实现：状态文件只存 bars+参数，每日更新时全史重算，天然与一次性全量一致。
 */
object BbRecoCore {

    const val BUY = 1
    const val SELL = 2
    const val HOLD_POS = 3
    const val HOLD_EMPTY = 4

    data class Params(
        val n: Int = 12, val k: Double = 2.0, val m: Int = 6,
        val feeRate: Double = 0.0008
    )

    data class Bar(val date: String, val open: Double, val high: Double,
                   val low: Double, val close: Double)

    data class RecentAdvice(val date: String, val advice: Int, val close: Double,
                            val r1: Double?, val r3: Double?, val r5: Double?)

    data class Stat(val count: Int, val win3Pct: Double, val avgRet5Pct: Double)

    /** 荐股卡片快照 */
    data class Snapshot(
        val advice: Int, val reason: String, val date: String, val close: Double,
        val bb: Double, val ma6: Double,
        val closes30: List<Double>, val bb30: List<Double>, val ma30: List<Double>,
        val recent: List<RecentAdvice>, val buyStat: Stat, val sellStat: Stat,
        val totalRetPct: Double, val mddPct: Double, val trades: Int
    )

    fun ema(x: DoubleArray, n: Int): DoubleArray {
        val out = DoubleArray(x.size) { Double.NaN }
        if (x.isEmpty() || n <= 0) return out
        val a = 2.0 / (n + 1.0)
        var prev = x[0]
        out[0] = prev
        for (i in 1 until x.size) {
            prev = a * x[i] + (1.0 - a) * prev
            out[i] = prev
        }
        return out
    }

    /** 样本标准差（分母 w-1，通达信 STD 口径） */
    fun rollingStdSample(x: DoubleArray, w: Int): DoubleArray {
        val n = x.size
        val out = DoubleArray(n) { Double.NaN }
        for (t in w - 1 until n) {
            var s = 0.0; var s2 = 0.0
            for (i in t - w + 1..t) { s += x[i]; s2 += x[i] * x[i] }
            val mu = s / w
            val v = (s2 - w * mu * mu) / (w - 1)
            out[t] = if (v > 0) kotlin.math.sqrt(v) else 0.0
        }
        return out
    }

    /** RAWBB / MA6 序列（RAWBB 不截断；暖机段为 NaN）。[px] = 用于指标计算的价格（开收中位价 (O+C)/2，减毛刺） */
    fun series(px: DoubleArray, p: Params): Pair<DoubleArray, DoubleArray> {
        val sz = px.size
        val mid = ema(px, p.n)
        val sd = rollingStdSample(px, p.n)
        val rawbb = DoubleArray(sz) { Double.NaN }
        for (t in 1 until sz) {
            if (!sd[t - 1].isNaN()) {
                val ub = mid[t - 1] + p.k * sd[t - 1]
                val lb = mid[t - 1] - p.k * sd[t - 1]
                val span = ub - lb
                if (span > 1e-12) rawbb[t] = (px[t] - lb) / span * 100.0
            }
        }
        val ma6 = DoubleArray(sz) { Double.NaN }
        var first = -1
        for (i in 0 until sz) if (!rawbb[i].isNaN()) { first = i; break }
        if (first >= 0) {
            var s = 0.0; var cnt = 0
            for (i in first until sz) {
                if (rawbb[i].isNaN()) continue
                s += rawbb[i]; cnt++
                if (cnt > p.m) { s -= rawbb[i - p.m]; cnt-- }
                if (cnt == p.m) ma6[i] = s / p.m
            }
        }
        return rawbb to ma6
    }

    /**
     * 全量重放评估：BB 上穿 MA6 信号 + 满仓进出模拟 + 逐日建议链 + 命中统计。
     * @return 数据不足（<60 根）返回 null
     */
    fun evaluate(bars: List<Bar>, p: Params = Params()): Snapshot? {
        val n = bars.size
        if (n < 60) return null
        val close = DoubleArray(n) { bars[it].close }                  // 真实收盘：回测收益/持仓估值用
        val px = DoubleArray(n) { (bars[it].open + bars[it].close) / 2.0 }  // 开收中位价：指标计算用（减最高最低毛刺）
        val (rawbb, ma6) = series(px, p)

        var cash = 1.0; var sh = 0.0
        var pend = 0; var why = ""
        var eqPeak = 1.0; var mdd = 0.0; var trades = 0
        val recs = ArrayList<RecentAdvice>(n)
        var lastAdvice = HOLD_EMPTY; var lastReason = ""

        for (t in 0 until n) {
            // 1) 上一根信号 → 今日开盘成交
            if (pend == 1 && sh == 0.0 && bars[t].open > 0) {
                sh = cash * (1 - p.feeRate) / bars[t].open; cash = 0.0; trades++
            } else if (pend == 2 && sh > 0.0 && bars[t].open > 0) {
                cash = sh * bars[t].open * (1 - p.feeRate); sh = 0.0; trades++
            }
            pend = 0; why = ""
            // 2) 本根收盘信号：BB 上穿 MA6 买入，跌破 MA6−10 卖出（缓冲带，回测中位 +9.8%/MDD-45%）
            if (t >= 1 && !rawbb[t].isNaN() && !rawbb[t - 1].isNaN()
                && !ma6[t].isNaN() && !ma6[t - 1].isNaN()) {
                val crossUp = rawbb[t - 1] <= ma6[t - 1] && rawbb[t] > ma6[t]
                val breakDown = rawbb[t] < ma6[t] - 10.0
                if (sh == 0.0 && crossUp) { pend = 1; why = "BB上穿MA6" }
                else if (sh > 0.0 && breakDown) { pend = 2; why = "跌破MA6−10" }
            }
            // 3) 记录本日建议（pend=次日开盘执行）
            val adv = if (pend == 1) BUY else if (pend == 2) SELL
                else if (sh > 0.0) HOLD_POS else HOLD_EMPTY
            // 回填历史建议的 r1/r3/r5（以建议日收盘为基准）
            for (k in intArrayOf(1, 3, 5)) {
                val idx = t - k
                if (idx >= 0) {
                    val r = (close[t] / close[idx] - 1.0) * 100.0
                    val old = recs[idx]
                    recs[idx] = when (k) {
                        1 -> old.copy(r1 = r)
                        3 -> old.copy(r3 = r)
                        else -> old.copy(r5 = r)
                    }
                }
            }
            recs.add(RecentAdvice(bars[t].date, adv, close[t], null, null, null))
            if (t == n - 1) {
                lastAdvice = adv
                lastReason = when (adv) {
                    BUY -> why; SELL -> why
                    HOLD_POS -> "持仓中，跌破MA6−10才卖"
                    else -> "空仓中，等BB上穿MA6"
                }
            }
            // 4) 权益曲线（收盘估值）
            val eq = cash + sh * close[t]
            if (eq > eqPeak) eqPeak = eq
            val dd = eq / eqPeak - 1.0
            if (dd < mdd) mdd = dd
        }

        fun statOf(list: List<RecentAdvice>, isBuy: Boolean): Stat {
            val with3 = list.filter { it.r3 != null }
            val with5 = list.filter { it.r5 != null }
            val win3 = if (with3.isEmpty()) 0.0
                else with3.count { (it.r3!! > 0) == isBuy } * 100.0 / with3.size
            val a5 = if (with5.isEmpty()) 0.0
                else with5.map { if (isBuy) it.r5!! else -it.r5!! }.average()
            return Stat(list.size, win3, a5)
        }

        return Snapshot(
            advice = lastAdvice, reason = lastReason,
            date = bars[n - 1].date, close = close[n - 1],
            bb = rawbb[n - 1], ma6 = ma6[n - 1],
            closes30 = close.toList().takeLast(30),
            bb30 = rawbb.toList().takeLast(30),
            ma30 = ma6.toList().takeLast(30),
            recent = recs.takeLast(30),
            buyStat = statOf(recs.filter { it.advice == BUY }, true),
            sellStat = statOf(recs.filter { it.advice == SELL }, false),
            totalRetPct = ((cash + sh * close[n - 1]) - 1.0) * 100.0,
            mddPct = mdd * 100.0, trades = trades
        )
    }

    // ═══════════════ 荐股排序：信号 + 历史命中 + 趋势质量 ═══════════════

    /** 价格 MA20（取快照内最近 20 个收盘价；快照只存 30 个） */
    private fun priceMa20(s: Snapshot): Double {
        val c = s.closes30.filter { it > 0 }
        if (c.size < 20) return Double.NaN
        return c.takeLast(20).average()
    }

    /**
     * 趋势是否健康（Top10 闸门）：
     * MA6 近 10 日明显下行且收盘还在价格 MA20 之下 → 下降段，单日拐头只是反弹，不进 Top10。
     */
    fun trendOk(s: Snapshot): Boolean {
        val ma = s.ma30.filter { !it.isNaN() }
        if (ma.size < 10) return true
        val slope10 = ma.last() - ma[ma.size - 10]
        val ma20 = priceMa20(s)
        if (ma20.isNaN()) return slope10 >= 0
        return slope10 >= 0 || s.close >= ma20
    }

    /**
     * 推荐打分：上涨趋势中的拐头才给高分；下降段即使出现 MA6 拐头也大幅降权，
     * 避免把「下跌中继」当成买入机会。
     * 回测口径（48 票日线）：无闸门 -4.6%/MDD-42%；加闸门 +1.9%/MDD-20%。
     */
    fun recoScore(s: Snapshot): Double {
        var sc = s.buyStat.avgRet5Pct * 2.0 + s.buyStat.win3Pct * 0.15
        sc += if (s.advice == BUY) 6.0 else 2.0
        val ma = s.ma30.filter { !it.isNaN() }
        val ma20 = priceMa20(s)
        val above = !ma20.isNaN() && s.close >= ma20
        if (ma.size >= 10) {
            val lo = ma.min(); val hi = ma.max()
            val sp = if (hi - lo < 1e-12) 1.0 else hi - lo
            val pos = (ma.last() - lo) / sp
            val slope4 = ma.last() - ma[ma.size - 4]
            val slope10 = ma.last() - ma[ma.size - 10]
            // 位置加分：低位拐头 + 中期趋势不向下，才算「底部转折」
            when {
                pos < 0.35 && slope4 > 0 && slope10 >= 0 -> sc += 8.0
                pos < 0.50 && slope4 > 0 && slope10 >= 0 -> sc += 3.0
                pos > 0.80 && slope4 < 0 -> sc -= 6.0
            }
            // 趋势闸门：MA6 中期下行 = 下降段，信号只算反弹
            if (slope10 < 0 && !above) sc -= 10.0
            if (slope10 < 0 && slope4 < 0) sc -= 6.0
            // 收盘站上价格 MA20 = 右侧确认
            if (above) sc += 3.0
        }
        val hits = s.recent.filter { it.advice == BUY && it.r3 != null }
        if (hits.isNotEmpty()) sc += hits.map { it.r3!! }.average() * 0.5
        return sc
    }

    /** 趋势阶段（与打分口径一致，用于展示） */
    fun trendPhase(s: Snapshot): String {
        val ma = s.ma30.filter { !it.isNaN() }
        if (ma.size < 10) return "数据不足"
        val lo = ma.min(); val hi = ma.max()
        val sp = if (hi - lo < 1e-12) 1.0 else hi - lo
        val pos = (ma.last() - lo) / sp
        val slope10 = ma.last() - ma[ma.size - 10]
        val ma20 = priceMa20(s)
        val above = !ma20.isNaN() && s.close >= ma20
        return when {
            slope10 >= 0 && above -> "🔵上升段"
            slope10 >= 0 && !above -> "🔵回升中(未站上MA20)"
            pos < 0.30 && above -> "🟢低位企稳"
            pos < 0.30 -> "⚫下跌中(低位)"
            else -> "⚫下降段"
        }
    }
}
