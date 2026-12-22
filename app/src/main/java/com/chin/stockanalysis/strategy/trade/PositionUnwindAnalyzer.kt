package com.chin.stockanalysis.strategy.trade

import android.content.Context
import com.chin.stockanalysis.stock.StockRealtime
import com.chin.stockanalysis.strategy.analysis.CandlePatternDetector
import com.chin.stockanalysis.strategy.analysis.RsiCalculator
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity

/**
 * 持仓解套分析器（Position Unwind Analyzer）
 *
 * 解决「持仓被套（现价 < 持仓成本）如何解套」的决策问题。核心原则来自网上经典解套思路：
 *   ① 下跌途中绝不补仓——越跌越补会越套越深，必须等「跌不动了」（止跌）再设计解套方案；
 *   ② 止跌判定借鉴量价经典信号：地量见地价、缩量止跌、低位见底K线（锤子/十字星）、
 *      站上短期均线且均线拐头、RSI超卖、乖离率(BIAS)过大、RSI底背离；
 *   ③ 解套两主流算法：
 *      - 补仓解套（金字塔/等额）：在支撑位附近补仓拉低持仓均价，反弹到新成本即解套。
 *        新成本 = (原成本×原数量 + 补仓价×补仓数量) / (原数量 + 补仓数量)；
 *        解套需反弹幅度 = (新成本 − 现价) / 现价。
 *      - 做T降成本解套（不增本金）：用现有底仓高抛低吸，每轮T赚到的价差直接抵扣成本，
 *        估算解套所需T次数 = 套牢幅度 / 单轮T可降成本%。适合无闲资或深套不想加仓。
 *   ④ 弱势且无基本面支撑的长期阴跌票，可能需考虑换股解套（本模块仅提示，不自动换股）。
 *
 * 与 AutoQuantAgentRunner 的「自主决策」通知联动：被套持仓(pnlPct<0 且未到止损)走本分析器，
 * 输出「等待止跌」或具体「补仓/做T解套」方案，进入通知明细。
 */
object PositionUnwindAnalyzer {

    data class UnwindPlan(
        val lossPct: Double,          // 套牢幅度（正=被套）
        val depth: String,            // 浅套(<10%)/中套(10~30%)/深套(>30%)
        val state: String,            // 状态：下跌中·等待止跌 / 止跌·可解套
        val bottoming: Boolean,       // 是否已跌不动（止跌确认）
        val signals: List<String>,    // 观测到的止跌/下跌信号
        val support: Double,          // 关键支撑位
        val summary: String           // 人类可读解套建议
    )

    fun analyze(
        context: Context,
        pos: RealPositionEntity,
        snaps: List<DailySnapshotEntity>,
        rt: StockRealtime?
    ): UnwindPlan? {
        val cost = pos.avgBuyPrice
        val price = rt?.price ?: pos.currentPrice
        val qty = pos.quantity
        if (cost <= 0 || price <= 0 || snaps.size < 10) return null

        val lossPct = (cost - price) / cost * 100.0
        if (lossPct <= 0) return null   // 未套牢不归本模块管（走做T/持有）

        val depth = when {
            lossPct < 10 -> "浅套"
            lossPct < 30 -> "中套"
            else -> "深套"
        }

        // ── 基础指标 ──
        val closes = snaps.map { it.close }
        val vols = snaps.map { it.volume }
        val ma5 = closes.takeLast(5).average()
        val ma10 = closes.takeLast(10).average()
        val ma20 = closes.takeLast(minOf(20, closes.size)).average()
        val rsi = RsiCalculator.compute(closes)
        val vol5 = vols.takeLast(5).average()
        val curVol = rt?.volume?.toDouble() ?: vol5
        val volRatio = if (vol5 > 0) curVol / vol5 else 1.0
        val window20 = snaps.takeLast(minOf(20, snaps.size))
        val recentLow = window20.minOfOrNull { it.low } ?: price
        val ma5Prev = if (closes.size >= 6) closes.take(closes.size - 1).takeLast(5).average() else ma5
        val ma5Up = ma5 > ma5Prev
        val priceAboveMa5 = price > ma5
        val bias = if (ma20 > 0) (price - ma20) / ma20 * 100 else 0.0

        // ── 趋势是否还在跌（下跌通道判定）──
        val maBearish = ma5 < ma10 && ma10 < ma20        // 均线空头排列
        val priceBelowMa = price < ma5 && ma5 < ma10     // 价格空头排列
        val last3 = snaps.takeLast(3)
        val chg3 = if (last3.size >= 2 && last3.first().close > 0)
            (last3.last().close - last3.first().close) / last3.first().close * 100 else 0.0
        val stillFalling = (maBearish || priceBelowMa) && chg3 < 0

        // ── 止跌信号（跌不动了）──
        val signals = mutableListOf<String>()
        val minVol = window20.minOfOrNull { it.volume }?.toDouble() ?: 0.0
        val isLowVol = volRatio < 0.7 || curVol <= minVol
        if (isLowVol) signals += "地量(量比${"%.2f".format(volRatio)})"
        val patterns = CandlePatternDetector.detect(snaps)
        val bullish = patterns.firstOrNull { it.direction == CandlePatternDetector.Direction.BULLISH }
        if (bullish != null) signals += "低位${bullish.patternName}见底形态"
        if (priceAboveMa5 && ma5Up) signals += "站上MA5且MA5拐头"
        if (rsi < 30) signals += "RSI超卖${"%.0f".format(rsi)}"
        if (bias < -8) signals += "乖离率${"%.1f".format(bias)}%(超跌)"
        if (isRsiBullDiv(closes, rsi)) signals += "RSI底背离"

        val bottoming = !stillFalling && signals.isNotEmpty()

        // ── 关键支撑位 ──
        // 2026-11-11：深跌票 MA10/MA20 仍在现价上方 → max(...) 会把「支撑」抬到市价之上，
        // 文案给出「于 19.93 补仓」而现价 18.00，挂低价单永远不可能以更高价成交。
        // 与 PC smalltools/_unwind.py 同口径：补仓参考必须落在现价下方。
        val supportRaw = listOf(recentLow, ma10 * 0.99, ma20 * 0.98).maxOrNull() ?: price
        val support = supportRaw.coerceIn(price * 0.90, price * 0.995)

        return if (!bottoming) {
            // 下跌中：禁止补仓，等待止跌
            val watch = if (signals.isEmpty())
                "地量/低位见底K线/站上MA5且拐头/RSI底背离" else signals.joinToString("、")
            UnwindPlan(
                lossPct = lossPct, depth = depth,
                state = "$depth·下跌中·等待止跌",
                bottoming = false, signals = signals,
                support = support,
                summary = "套牢${"%.1f".format(lossPct)}%仍处下跌通道，禁止补仓摊薄(越跌越补越套越深)。" +
                    "观察止跌信号:$watch；关键支撑${"%.2f".format(support)}。跌不动了再设计解套。"
            )
        } else {
            // 止跌：设计解套方案（补仓 / 做T降成本）
            val p = com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader.tTradeParams(context)
            val addPrice = maxOf(support, price * 0.985)
            val addQty = suggestAddQty(qty)
            val newCost = (cost * qty + addPrice * addQty) / (qty + addQty)
            val rebPct = (newCost - price) / price * 100
            val amp = avgDailyAmplitudePct(snaps)
            val tQtyRatio = p.tQtyRatio
            val tProfitPerRound = amp * tQtyRatio * 0.6   // 单轮T可降成本%（捕获率0.6）
            val rounds = if (tProfitPerRound > 0.05) kotlin.math.ceil(lossPct / tProfitPerRound).toInt() else -1
            val plan = buildString {
                append("套牢${"%.1f".format(lossPct)}%已现止跌(${signals.joinToString("、")})。两方案: ")
                append("①补仓解套:于${"%.2f".format(addPrice)}补${addQty}股→新成本${"%.2f".format(newCost)}，反弹${"%.1f".format(rebPct)}%即解套; ")
                if (rounds > 0)
                    append("②做T降成本:每轮约降${"%.2f".format(tProfitPerRound)}%，约需${rounds}次T解套(不增本金)。")
                else
                    append("②做T降成本:当前振幅不足(${"%.2f".format(amp)}%)，先做T积累价差。")
            }
            UnwindPlan(
                lossPct = lossPct, depth = depth,
                state = "$depth·止跌·可解套",
                bottoming = true, signals = signals,
                support = support, summary = plan.toString()
            )
        }
    }

    /** 补仓量建议：不超过底仓一半，取整手；不足一手按1手 */
    private fun suggestAddQty(qty: Int): Int {
        val raw = (qty * 0.5 / 100).toInt() * 100
        return if (raw >= 100) raw else 100
    }

    /** RSI底背离（简化）：价格创新低但RSI未创新低 */
    private fun isRsiBullDiv(closes: List<Double>, rsiNow: Double): Boolean {
        if (closes.size < 12) return false
        val rsiPrev = RsiCalculator.compute(closes.take(closes.size - 5))
        val priceNow = closes.last()
        val pricePrev = closes[closes.size - 6]
        return priceNow < pricePrev && rsiNow > rsiPrev
    }

    /** 20日平均日振幅（%），与 TTradeEngine.avgDailyAmplitudePct 同口径 */
    private fun avgDailyAmplitudePct(snaps: List<DailySnapshotEntity>): Double {
        if (snaps.size < 2) return 0.0
        val w = snaps.takeLast(20)
        var sum = 0.0; var n = 0
        for (i in w.indices) {
            val s = w[i]
            val pre = if (i > 0) w[i - 1].close else s.open
            if (pre > 0 && s.high >= s.low) { sum += (s.high - s.low) / pre * 100; n++ }
        }
        return if (n > 0) sum / n else 0.0
    }
}
