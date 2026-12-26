package com.chin.stockanalysis.strategy.trade.ui

import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.TechBar

/**
 * 共振交易算法（2026-11-18）——PC smalltools/_resonance_trade.py 的 Kotlin 镜像，口径必须逐条一致。
 *
 * 解决用户 4 个根本问题：
 *  ① 信号确认日（图上圈）= raw 共振日；但**执行在次日开盘**（收盘确认信号，当天 low 买不到=未来函数）；
 *  ② 涨停/一字板买不到 → 次日开盘≥前收×阈值(主板9.5%/创业科创19.5%) 跳过；
 *  ③ 卖共振同样次日开盘卖，站 MA20 且次日不低开可延后 1 日（动态止盈）；
 *  ④ 个股历史「买共振→T+1开盘→卖共振/到期」均收益≤0 → 共振买入无效，不推荐。
 */
object ResonanceTradeAlgo {

    data class Entry(val ok: Boolean, val price: Double, val reason: String)
    data class Exit(val price: Double, val reason: String, val exitIdx: Int)
    data class BuyRange(val low: Double, val high: Double, val tiers: List<Double>, val note: String,
                        val enough: Boolean = true)
    data class OrderPlan(val action: String, val price: Double, val trend: String, val reason: String)

    /** 2026-11-18 动态挂单（镜像 PC _resonance_order.dynamic_order，2026-11-18 审查补 ORDER_TAIL）：
     *  BUY_NOW / ORDER_LOW / ORDER_MID / ORDER_TAIL(尾盘≥14:30抢成交) 四分支。 */
    fun dynamicOrder(bars: List<TechBar>, strength: Int, livePrice: Double,
                     idx: Int = bars.size - 1, nowHm: Pair<Int, Int>? = null,
                     tailBias: Double? = null): OrderPlan {
        val at = idx.coerceIn(0, bars.size - 1)
        val r = buyRange(bars, at, strength)
        if (r.high <= 0 || !r.enough) return OrderPlan("SKIP", 0.0, "未知", r.note)
        val cl = bars.take(at + 1).map { it.close.toDouble() }
        val ma10 = if (cl.size >= 10) cl.takeLast(10).average() else 0.0
        val ma10p = if (cl.size >= 13) cl.subList(cl.size - 13, cl.size - 3).average() else ma10
        val trend = if (ma10 < ma10p * 0.999 || cl.last() < ma10 * 0.995) "向下"
                    else if (ma10 > ma10p * 1.001 && cl.last() >= ma10) "向上" else "平"
        if (livePrice > 0 && livePrice <= r.low)
            return OrderPlan("BUY_NOW", livePrice, trend,
                "实时价${"%.2f".format(livePrice)}≤低吸下沿${"%.2f".format(r.low)}：直接买")
        if (trend == "向下")
            return OrderPlan("ORDER_LOW", r.tiers[0], trend,
                "趋势向下：挂低吸档${"%.2f".format(r.tiers[0])}，等更低/尾盘")
        // Kotlin Pair 无 CompareTo，用分钟数比较（与 PC 的 now_hm tuple 比较等价）
        val nowMin = nowHm?.let { it.first * 60 + it.second } ?: -1
        val tailMin = 14 * 60 + 30
        // 趋势向上 + 该票低点偏尾盘 + 未到14:30 → 低吸档等尾盘（与 PC 一致）
        if (trend == "向上" && (tailBias ?: 0.0) >= 0.6 &&
            (nowHm == null || nowMin < tailMin))
            return OrderPlan("ORDER_LOW", r.tiers[0], trend,
                "趋势向上但低点偏尾盘${"%.0f".format((tailBias ?: 0.0) * 100)}%：挂低吸档等尾盘")
        // 尾盘≥14:30 仍未成交 → 上调最高档抢成交（与 PC ORDER_TAIL 一致）
        if (nowMin >= tailMin)
            return OrderPlan("ORDER_TAIL", r.tiers[2], trend,
                "尾盘≥14:30：上调最高档${"%.2f".format(r.tiers[2])}抢成交")
        return OrderPlan("ORDER_MID", r.tiers[1], trend,
            "趋势$trend：挂中档${"%.2f".format(r.tiers[1])}，怕踏空")
    }

    /** 次日低吸区间（镜像 PC _resonance_range.predict_resonance_range，用户口径：锁在均线以下）。
     *  只用 idx 及之前数据，无未来函数。 */
    fun buyRange(bars: List<TechBar>, idx: Int, strength: Int = 3): BuyRange {
        if (bars.size < 41) return BuyRange(0.0, 0.0, emptyList(), "数据不足")
        val i = idx.coerceIn(0, bars.size - 1)
        val sub = bars.take(i + 1)
        val cl = sub.map { it.close.toDouble() }
        // 近20日振幅中位 + 上行占比
        val amps = mutableListOf<Double>(); val ups = mutableListOf<Double>()
        for (k in (sub.size - 20) until sub.size) {
            if (k <= 0) continue
            val hi = sub[k].high.toDouble(); val lo = sub[k].low.toDouble()
            val op = if (sub[k].open > 0) sub[k].open.toDouble() else cl[k]
            val pc = cl[k - 1]
            if (pc > 0 && hi > lo) {
                amps.add((hi - lo) / pc * 100)
                ups.add((hi - op) / (hi - lo))   // 2026-11-18：先不 clamp，取中位后再 clamp（与 PC 一致）
            }
        }
        if (amps.isEmpty()) return BuyRange(0.0, 0.0, emptyList(), "振幅数据不足", false)
        // 2026-11-18 审查修：Python 偶数样本取两中位平均，Kotlin 旧版取上中位数——必现差异。
        fun median(xs: List<Double>): Double {
            val s = xs.sorted(); val m = s.size / 2
            return if (s.size % 2 == 1) s[m] else (s[m - 1] + s[m]) / 2.0
        }
        val amp = median(amps)
        val up = median(ups).coerceIn(0.15, 0.85)
        if (amp < 2.5) return BuyRange(0.0, 0.0, emptyList(), "振幅${"%.2f".format(amp)}%<2.5%·空间不足", false)
        val base = cl.last()
        val predLow = base * (1 - amp * (1 - up) / 100)
        val predHigh = base * (1 + amp * up / 100)
        // 均线锚：MA10/MA20 更低者；MA10 下行再降 1%
        fun ma(n: Int): Double? = if (cl.size >= n) cl.takeLast(n).average() else null
        val ma10 = ma(10); val ma20 = ma(20)
        val ma10prev = if (cl.size >= 13) cl.subList(cl.size - 13, cl.size - 3).average() else null
        val falling = ma10 != null && ma10prev != null && ma10 < ma10prev * 0.999
        var anchor = listOfNotNull(ma10, ma20).minOrNull() ?: base
        if (falling) anchor *= 0.99
        var buyHigh = minOf(predHigh, anchor * 0.998)
        var buyLow = minOf(predLow, buyHigh * 0.995)
        if (buyLow >= buyHigh) { buyHigh = anchor * 0.998; buyLow = buyHigh * (1 - amp / 100 * 0.6) }
        val span = buyHigh - buyLow
        val skew = if (strength >= 4) 0.35 else 0.65
        val tiers = (0..2).map { buyLow + span * (skew + (1 - skew) * it / 2.0) }
        val note = (if (falling) "MA10下行·区间下移; " else "") + "低吸上界锁MA${if ((ma10 ?: 0.0) <= (ma20 ?: 0.0)) 10 else 20}下方"
        return BuyRange(buyLow, buyHigh, tiers, note)
    }

    /** 执行模式：CLOSE=收盘复盘(次日开盘买)；INTRADAY=盘中实时(当前价即刻买)。 */
    enum class Mode { CLOSE, INTRADAY }

    private fun isStar(code: String) =
        code.startsWith("sh688") || code.startsWith("sh689") ||
            code.startsWith("sz300") || code.startsWith("sz301")
    private fun limitPct(code: String) = when {
        code.startsWith("bj") -> 0.295
        isStar(code) -> 0.195
        else -> 0.095
    }

    /**
     * 2026-11-18 用户口径②：共振定「要不要买」，BOLL/WR 定「挂什么价」。
     * 目标挂单价 = BOLL 下轨 与 信号日 low 之间（超卖 WR>65 取靠近 low，否则取下轨略上），
     * 且不超过信号日收盘×0.99（不追高）。取不到 BOLL 时回落 low×1.005。
     */
    fun bestBuyPrice(
        bars: List<TechBar>, outcome: TechSignalEngine.Outcome?, idx: Int
    ): Pair<Double, String> {
        if (idx < 0 || idx >= bars.size) return 0.0 to "无信号bar"
        val low = bars[idx].low.toDouble()
        val close = bars[idx].close.toDouble()
        val ceiling = close * 0.99            // 硬上限：不追高
        // ── 三因子支撑价（2026-11-18 用户问"BOLL/WR够不够"→ 不够，加 MA10 + BIAS）──
        // ① BOLL 下轨：波动率下沿；下跌趋势中会持续下移，单独用会接飞刀 → 需其它因子交叉验证
        val loBoll = outcome?.plots?.get(TechSignalEngine.Sig.BOLL)
            ?.lines?.firstOrNull { it.first == "下轨" }?.second?.getOrNull(idx) ?: Double.NaN
        // ② WR 超卖度：>65 深度超卖，>80 极度超卖（下跌途中会钝化，仅作加权不作唯一依据）
        val wr1 = outcome?.plots?.get(TechSignalEngine.Sig.WR)
            ?.lines?.firstOrNull { it.first == "WR1" }?.second?.getOrNull(idx) ?: Double.NaN
        // ③ MA10 支撑（用户已回测验证 MA10 最优档）：买价不宜低于 MA10 太多，否则是下跌趋势接刀
        val ma10 = if (idx - 9 >= 0) (idx - 9..idx).map { bars[it].close.toDouble() }.average() else Double.NaN
        // ④ BIAS6 负乖离：close 偏离 MA6 的程度，<-4% 才算超跌可低吸（避免温和回调就买）
        val ma6 = if (idx - 5 >= 0) (idx - 5..idx).map { bars[it].close.toDouble() }.average() else Double.NaN
        val bias6 = if (ma6 > 0) (close - ma6) / ma6 * 100 else Double.NaN
        val deepOversold = wr1 > 65.0 && bias6.isFinite() && bias6 < -3.0

        // 支撑候选：取所有有效支撑里**最高的**（最接近现价的有效支撑 = 强支撑，不接飞刀）
        val supports = mutableListOf<Double>()
        if (loBoll.isFinite() && loBoll > 0 && loBoll >= low * 0.9) supports.add(loBoll)
        if (ma10.isFinite() && ma10 > 0 && ma10 <= close * 1.01) supports.add(ma10 * 0.995)
        if (deepOversold) supports.add(low + (close - low) * 0.2)   // 极致超卖：靠近日内低点挂单
        supports.add(low * 1.005)                                   // 兜底：日内低点上方
        val target = minOf(ceiling, supports.maxOrNull() ?: (low * 1.005))
        val factors = mutableListOf<String>()
        if (loBoll.isFinite()) factors.add("BOLL下轨${"%.2f".format(loBoll)}")
        if (ma10.isFinite()) factors.add("MA10${"%.2f".format(ma10)}")
        if (wr1.isFinite()) factors.add("WR${"%.0f".format(wr1)}")
        if (bias6.isFinite()) factors.add("BIAS${"%.1f".format(bias6)}%")
        return target to factors.joinToString("·")
    }

    /**
     * 买共振确认 → 可执行买入。
     * - CLOSE 模式（收盘复盘）：执行价=次日开盘（无未来函数）；涨停买不到跳过。
     * - INTRADAY 模式（盘中实时）：用户口径①——信号确认后当即可按实时价买，不追高（实时价 > 目标价×1.02 放弃）。
     */
    fun planEntry(
        bars: List<TechBar>, idx: Int, code: String,
        mode: Mode = Mode.CLOSE, livePrice: Double = 0.0,
        outcome: TechSignalEngine.Outcome? = null
    ): Entry {
        if (idx < 0 || idx >= bars.size) return Entry(false, 0.0, "无信号bar")
        val closeD = bars[idx].close.toDouble()
        val lim = limitPct(code)
        val (target, basis) = bestBuyPrice(bars, outcome, idx)
        if (mode == Mode.INTRADAY) {
            if (livePrice <= 0) return Entry(false, 0.0, "盘中模式需实时价")
            if (livePrice >= closeD * (1 + lim))
                return Entry(false, livePrice, "已封涨停/涨超阈值(${"%.1f".format(lim * 100)}%)：买不到")
            if (livePrice > target * 1.02)
                return Entry(false, livePrice, "实时价${"%.2f".format(livePrice)}>目标${"%.2f".format(target)}×1.02：不追高，放弃")
            return Entry(true, livePrice, "盘中即时买入（$basis，目标${"%.2f".format(target)}）")
        }
        // CLOSE 模式：收盘确认 → 次日开盘
        if (idx + 1 >= bars.size) return Entry(false, 0.0, "信号在最后一根/无次日")
        val openNext = bars[idx + 1].open.toDouble()
        if (closeD <= 0 || openNext <= 0) return Entry(false, 0.0, "价格数据缺失")
        if (openNext >= closeD * (1 + lim))
            return Entry(false, openNext, "次日开盘≥涨停阈值(${"%.1f".format(lim * 100)}%)：买不到")
        if (openNext > target * 1.02)
            return Entry(true, openNext, "次日高开>目标($basis ${"%.2f".format(target)})×1.02：可买但追高警惕")
        return Entry(true, openNext, "次日开盘买入（$basis 目标${"%.2f".format(target)}）")
    }

    private fun ma(bars: List<TechBar>, endExclusive: Int, period: Int): Double {
        if (endExclusive - period < 0) return Double.NaN
        var s = 0.0
        for (i in endExclusive - period until endExclusive) s += bars[i].close.toDouble()
        return s / period
    }

    /**
     * 卖共振确认 → 卖出。
     * - CLOSE 模式：次日开盘卖（收盘复盘口径）；
     * - INTRADAY 模式：用户口径①——盘中确认卖共振即刻按实时价卖（跌停卖不出则标注）。
     */
    fun planExit(
        bars: List<TechBar>, sellIdx: Int, code: String, trailing: Boolean = true,
        mode: Mode = Mode.CLOSE, livePrice: Double = 0.0
    ): Exit? {
        val n = bars.size
        if (sellIdx < 0 || sellIdx >= n) return null
        if (mode == Mode.INTRADAY) {
            if (livePrice <= 0) return null
            val lim = limitPct(code)
            if (livePrice <= bars[sellIdx].close.toDouble() * (1 - lim))
                return Exit(livePrice, "已跌停/跌超阈值：卖不出，挂单等开板", sellIdx)
            return Exit(livePrice, "盘中卖共振即时卖出", sellIdx)
        }
        if (sellIdx + 1 >= n) return null
        fun nextOpen(i: Int): Double? = if (i + 1 < n) bars[i + 1].open.toDouble() else null
        var px = nextOpen(sellIdx) ?: return null
        var reason = "卖共振次日开盘卖出"
        var exitIdx = sellIdx + 1
        if (trailing) {
            // 2026-11-18 修未来函数：只在卖信号日收盘判「站MA20」就决定延后，
            // 执行价固定 open[sellIdx+2]，不偷看该开盘价做条件（旧版 nxt>=px 是 look-ahead）。
            val ma20 = ma(bars, sellIdx, 20)
            val closeSell = bars[sellIdx].close.toDouble()
            if (ma20.isFinite() && closeSell > ma20 && sellIdx + 2 < n) {
                val deferred = nextOpen(sellIdx + 1)
                if (deferred != null) {
                    px = deferred; exitIdx = sellIdx + 2
                    reason = "卖共振日站MA20→延后1日卖(动态止盈，收盘决策)"
                }
            }
        }
        return Exit(px, reason, exitIdx)
    }

    /** 个股历史共振买入有效性：返回 (均收益%, 胜率%, 笔数, 是否有效)。 */
    fun effectiveness(
        bars: List<TechBar>, buyMap: Map<Int, Int>, sellMap: Map<Int, Int>,
        code: String, minStrong: Int = 3, maxHold: Int = 10
    ): EffectiveResult {
        // 2026-12-26 信号日细化口径（与埋伏/选股/共振闸统一）：
        //   ① 信号日当天必须 主方向>=minStrong 且 当天无反向点（同日反向→失效）；
        //   ② 次日出现反向点且价格反向运行（买：次日收盘<信号日收盘；卖：次日收盘>信号日收盘）→ 前一日失效。
        //   信号日之后不再做「无卖共振/无买共振」后视过滤。
        fun dayOk(mainN: Int, oppN: Int): Boolean = oppN == 0 && mainN >= minStrong
        fun nextInvalid(d: Int, oppMap: Map<Int, Int>, sellSide: Boolean): Boolean {
            if (d < 0 || d + 1 >= bars.size) return false
            val opp1 = oppMap[d + 1] ?: 0
            if (opp1 <= 0) return false
            val c0 = bars[d].close.toDouble()
            val c1 = bars[d + 1].close.toDouble()
            if (c0 <= 0.0 || c1 <= 0.0) return false
            return if (sellSide) c1 > c0 else c1 < c0
        }
        val sells = sellMap.filter { (d, v) ->
            dayOk(v, buyMap[d] ?: 0) && !nextInvalid(d, buyMap, true)
        }.keys.sorted()
        val rets = mutableListOf<Double>()
        for (b in buyMap.filter { (d, v) -> dayOk(v, sellMap[d] ?: 0) && !nextInvalid(d, sellMap, false) }.keys.sorted()) {
            val e = planEntry(bars, b, code)
            if (!e.ok || e.price <= 0) continue
            val s = sells.firstOrNull { it > b && it <= b + maxHold }
            val exitPx: Double
            if (s != null) {
                exitPx = planExit(bars, s, code, trailing = false)?.price ?: continue
            } else {
                val ei = minOf(b + maxHold, bars.size - 1)
                exitPx = bars[ei].close.toDouble()
            }
            if (exitPx <= 0) continue
            rets.add((exitPx - e.price) / e.price * 100.0)
        }
        if (rets.isEmpty()) return EffectiveResult(0.0, 0.0, 0, false)
        val avg = rets.average()
        val win = rets.count { it > 0 } * 100.0 / rets.size
        return EffectiveResult(avg, win, rets.size, avg > 0 && rets.size >= 2)
    }

    data class EffectiveResult(
        val avgPct: Double, val winPct: Double, val n: Int, val valid: Boolean
    )
}
