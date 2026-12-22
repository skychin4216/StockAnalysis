package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.topology.core.*

/**
 * ## 拉高出货风险识别（distribution_risk，2026-11-20）
 *
 * APK 镜像 smalltools/_distribution_risk.py（算法单一事实源），供选股/做T多 usecase 共用。
 * 统计依据 data/stats_archive/distribution_risk_bt.json（8266急拉事件）：出货特征组后10日均+0.6~0.9%
 * （中位转负、下跌占比54%）弱于全样本+1.96%；强势续涨组+2.31%。区分度有限→降权非否决。
 *
 * 输出 context.stageOutputs["n_distribution_risk"] = Map<code, RiskResult>
 * 参数 mode: report(只标记) / boost(降权 score) / filter(剔除高风险)
 */
class DistributionRiskNode(
    private val mode: String = "report",
    private val sourceNode: String = "",
    private val highCut: Double = 5.0,
    private val midCut: Double = 2.5
) : BaseNode<Any, Any>("distribution_risk", "拉高出货风险识别", NodeType.ENRICHMENT) {

    data class RiskResult(val risk: String, val score: Double, val reasons: List<String>, val mult: Double)

    override suspend fun execute(context: PipelineContext, input: Any): Any {
        val pool: List<*> = when {
            sourceNode.isNotBlank() -> (context.stageOutputs[sourceNode] as? List<*>) ?: emptyList<Any?>()
            input is List<*> -> input
            else -> emptyList<Any?>()
        }
        val out = LinkedHashMap<String, RiskResult>()
        for (item in pool) {
            val code = when (item) {
                is String -> item
                is Map<*, *> -> item["code"] as? String
                else -> null
            } ?: continue
            val snaps = context.stageOutputs["bars_$code"] as? List<DailySnapshotEntity>
                ?: context.stageOutputs["snaps_$code"] as? List<DailySnapshotEntity>
                ?: emptyList()
            val r = scoreSnaps(snaps)
            out[code] = r
            if (item is MutableMap<*, *>&& mode != "report") {
                @Suppress("UNCHECKED_CAST")
                val m = item as MutableMap<String, Any>
                m["risk_score"] = r.score
                m["risk_label"] = r.risk
                if (mode == "boost") {
                    val sc = (m["score"] as? Number)?.toDouble() ?: 0.0
                    m["score"] = sc * r.mult
                }
            }
        }
        context.stageOutputs["n_distribution_risk"] = out
        return out
    }

    /** 与 Python _distribution_risk.score 同口径。 */
    private fun scoreSnaps(snaps: List<DailySnapshotEntity>): RiskResult {
        if (snaps.size < 25) return RiskResult("low", 0.0, listOf("数据不足"), 1.05)
        val s = snaps.last(); val prev = snaps[snaps.size - 2]
        val c = snaps.map { it.close }
        val v = snaps.map { it.volume.toDouble() }
        val hi = s.high; val lo = s.low; val op = s.open; val cl = s.close
        val rng = if (hi > lo) hi - lo else 1.0
        val upper = (hi - maxOf(op, cl)) / rng
        val pos = (cl - lo) / rng
        val chg = if (prev.close > 0) (cl / prev.close - 1) * 100 else 0.0
        val v5 = v.takeLast(6).take(5).sum()
        val volr = if (v5 > 0) v.last() / (v5 / 5) else 1.0
        val chg20 = if (c.size >= 21) (cl / c[c.size - 21] - 1) * 100 else 0.0
        var ups = 0
        for (j in snaps.size - 3 until snaps.size) {
            val x = snaps[j]; val r = x.high - x.low
            if (r > 0&& (x.high - maxOf(x.open, x.close)) / r > 0.3) ups++
        }
        var sc = 0.0
        val reasons = mutableListOf<String>()
        if (chg20 > 20) { sc += 2.0; reasons.add("高位20日涨${chg20.toInt()}%+2") }
        if (ups >= 2) { sc += 2.0; reasons.add("连续上影${ups}根+2") }
        if (volr > 2&& pos < 0.5) { sc += 2.0; reasons.add("放量滞涨+2") }
        if (upper > 0.4) { sc += 1.5; reasons.add("长上影+1.5") }
        if (rsi(c) > 70) { sc += 1.0; reasons.add("RSI超买+1") }
        if (chg >= 7&& pos < 0.6) { sc += 1.5; reasons.add("急拉收盘弱+1.5") }
        if (pos > 0.85&& volr > 1.2) { sc -= 2.0; reasons.add("强势续涨-2") }
        sc = sc.coerceIn(0.0, 10.0)
        val risk = if (sc >= highCut) "high" else if (sc >= midCut) "mid" else "low"
        val mult = if (risk == "high") 0.7 else if (risk == "mid") 1.0 else 1.05
        return RiskResult(risk, sc, reasons.ifEmpty { listOf("无出货特征") }, mult)
    }

    private fun rsi(c: List<Double>, n: Int = 6): Double {
        if (c.size < n + 1) return 50.0
        var g = 0.0; var l = 0.0
        for (i in c.size - n until c.size) {
            g += maxOf(c[i] - c[i - 1], 0.0); l += maxOf(c[i - 1] - c[i], 0.0)
        }
        return if (g + l > 0) 100.0 * g / (g + l) else 50.0
    }
}
