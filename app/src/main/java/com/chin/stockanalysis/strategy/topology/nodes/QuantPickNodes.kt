package com.chin.stockanalysis.strategy.topology.nodes

import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.stock.StockRealtime
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.topology.core.BaseNode
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import com.chin.stockanalysis.strategy.topology.core.StockPool
import org.json.JSONArray
import org.json.JSONObject

private const val QP_TAG = "QuantPickNodes"

private fun qpRows(context: PipelineContext, input: Any, sourceNode: String): JSONArray {
    val pool = (input as? StockPool) ?: (if (sourceNode.isNotBlank()) context.stageOutputs[sourceNode] as? StockPool else null)
    if (pool != null) {
        val a = JSONArray()
        for (s in pool.stocks) {
            val o = JSONObject()
            o.put("secid", s.code ?: "")
            o.put("name", s.name ?: "")
            a.put(o)
        }
        return a
    }
    val jo = (input as? JSONObject) ?: (if (sourceNode.isNotBlank()) context.stageOutputs[sourceNode] as? JSONObject else null)
    return jo?.optJSONArray("rows") ?: JSONArray()
}

private suspend fun qpSnaps(context: PipelineContext, code: String): List<DailySnapshotEntity>? {
    if (code.length != 6 || !code.all { it.isDigit() }) return null
    return try {
        StockDatabase.getInstance(context.androidContext).dailySnapshotDao().getByCode(code, 250).sortedBy { it.date }
    } catch (e: Exception) { Log.w(QP_TAG, "读取 $code 失败: ${e.message}"); null }
}

class QuantVolumeGateNode(
    private val sourceNode: String = "n_pool",
    private val dojiBody: Double = 1.5,
    private val upDnVol: Double = 1.4,
    private val minTurnover: Double = 1.5,
    private val minAmount: Double = 8.0e7,
    private val maxAmount: Double = 1.0e9,
    private val pullbackDd: Double = 0.04
) : BaseNode<Any, JSONObject>("quant_volume", "量能确认闸门(L1)", NodeType.FACTOR_COMPUTE) {

    override suspend fun execute(context: PipelineContext, input: Any): JSONObject {
        val rows = qpRows(context, input, sourceNode)
        val out = JSONArray()
        var pass = 0
        for (i in 0 until rows.length()) {
            val up = rows.optJSONObject(i) ?: continue
            val code = up.optString("secid", up.optString("code", ""))
            val nr = JSONObject()
            up.keys().forEach { nr.put(it, up.get(it)) }
            val snaps = qpSnaps(context, code)
            if (snaps == null || snaps.size < 120) {
                nr.put("volPass", false).put("volScore", 0.0).put("volReasons", JSONArray().put("数据不足(<120日)"))
            } else {
                val last20 = snaps.takeLast(20)
                val prevClose = snaps[snaps.lastIndex - 1].close
                val last = snaps.last()
                val bodyPct = Math.abs(last.close - last.open) / (prevClose.coerceAtLeast(1e-6)) * 100.0
                var upVol = 0.0; var dnVol = 0.0
                for (b in last20) { if (b.close >= b.open) upVol += b.volume else dnVol += b.volume }
                val ratio = upVol / (dnVol.coerceAtLeast(1.0))
                val avgTurn = last20.map { it.turnoverRate }.average()
                val slope = (last.close - snaps[snaps.lastIndex - 20].close) / snaps[snaps.lastIndex - 20].close
                val cap = (last.marketCap ?: 0.0) / 1e8
                val reasons = ArrayList<String>()
                var ok = true
                if (bodyPct < dojiBody) { ok = false; reasons.add("缩量十字星(实体%.1f%%<%.1f%%)".format(bodyPct, dojiBody)) }
                if (ratio < upDnVol) { ok = false; reasons.add("无量反弹(涨量/跌量=%.2f<%.2f)".format(ratio, upDnVol)) }
                if (avgTurn < minTurnover) { ok = false; reasons.add("流动性不足(换手%.2f%%<%.2f%%)".format(avgTurn, minTurnover)) }
                val amtYi = cap * avgTurn / 100.0
                if (amtYi < minAmount / 1e8) { ok = false; reasons.add("成交额不足(约%.2f亿<%.2f亿)".format(amtYi, minAmount / 1e8)) }
                if (cap > maxAmount / 1e8) { ok = false; reasons.add("盘子过大(%.0f亿>%.0f亿)不擅短线".format(cap, maxAmount / 1e8)) }
                if (Math.abs(slope) < pullbackDd) { ok = false; reasons.add("趋势走平(20日斜率%.2f%%)".format(slope * 100)) }
                val volScore = (0.4 + 0.3 * (ratio / upDnVol).coerceAtMost(1.0) + 0.3 * (Math.abs(slope) / 0.1).coerceAtMost(1.0)).coerceIn(0.0, 1.0)
                nr.put("volPass", ok).put("volScore", if (ok) volScore else 0.0).put("volReasons", JSONArray(reasons))
                if (ok) pass++
            }
            out.put(nr)
        }
        val o = JSONObject().put("rows", out).put("n", out.length()).put("volPass", pass)
        context.stageOutputs[nodeId] = o
        return o
    }
}

class QuantFlowGateNode(
    private val sourceNode: String = "n_qp_vol",
    private val underwaterDip: Boolean = true
) : BaseNode<Any, JSONObject>("quant_flow", "资金流入闸门(L2)", NodeType.FACTOR_COMPUTE) {

    override suspend fun execute(context: PipelineContext, input: Any): JSONObject {
        val rows = qpRows(context, input, sourceNode)
        val out = JSONArray()
        var pass = 0
        for (i in 0 until rows.length()) {
            val up = rows.optJSONObject(i) ?: continue
            val code = up.optString("secid", up.optString("code", ""))
            val nr = JSONObject()
            up.keys().forEach { nr.put(it, up.get(it)) }
            val snaps = qpSnaps(context, code)
            if (snaps == null || snaps.size < 60) {
                nr.put("flowPass", false).put("flowScore", 0.0).put("flowReasons", JSONArray().put("数据不足"))
            } else {
                val last = snaps.last()
                val recent = snaps.takeLast(5)
                val inflowAvg = recent.map { it.mainNetInflow ?: 0.0 }.average()
                val volAvg = recent.map { it.volume }.average().coerceAtLeast(1.0)
                val frac = inflowAvg / (volAvg * last.close)
                val ma20 = snaps.takeLast(20).map { it.close }.average()
                val underwater = last.close < ma20
                val reasons = ArrayList<String>()
                var ok: Boolean
                var score: Double
                if (inflowAvg > 0) {
                    ok = true; reasons.add("主力净流入(近5日均%.2e)".format(inflowAvg)); score = (0.5 + (frac * 20).coerceIn(0.0, 0.5)).coerceIn(0.0, 1.0)
                } else {
                    if (underwaterDip || underwater || (inflowAvg > -volAvg * last.close * 0.02)) {
                        ok = true; reasons.add("水下低吸例外(阴线多头水下,降权放行)"); score = 0.3
                    } else { ok = false; reasons.add("主力净流出(近5日均%.2e)".format(inflowAvg)); score = 0.0 }
                }
                nr.put("flowPass", ok).put("flowScore", score).put("flowReasons", JSONArray(reasons))
                if (ok) pass++
            }
            out.put(nr)
        }
        val o = JSONObject().put("rows", out).put("n", out.length()).put("flowPass", pass)
        context.stageOutputs[nodeId] = o
        return o
    }
}


class QuantHerdingNode(
    private val sourceNode: String = "n_qp_flow",
    private val speculativePenalty: Double = 0.5
) : BaseNode<Any, JSONObject>("quant_herding", "抱团判别(L4)", NodeType.FACTOR_COMPUTE) {

    override suspend fun execute(context: PipelineContext, input: Any): JSONObject {
        val rows = qpRows(context, input, sourceNode)
        val out = JSONArray()
        for (i in 0 until rows.length()) {
            val up = rows.optJSONObject(i) ?: continue
            val code = up.optString("secid", up.optString("code", ""))
            val nr = JSONObject()
            up.keys().forEach { nr.put(it, up.get(it)) }
            val snaps = qpSnaps(context, code)
            if (snaps == null) {
                nr.put("herdAdj", 1.0).put("herdScore", 0.5)
            } else {
                val last20 = snaps.takeLast(20)
                val avgTurn = last20.map { it.turnoverRate }.average()
                val hi = last20.maxOf { it.high }; val lo = last20.minOf { it.low }
                val amp = (hi - lo) / snaps.last().close * 100.0
                val cap = (snaps.last().marketCap ?: 0.0) / 1e8
                var adj = 1.0
                val reasons = ArrayList<String>()
                if (avgTurn > 5 || amp > 10) { adj = speculativePenalty; reasons.add("投机票(高换手/宽振幅)降权x%.1f".format(speculativePenalty)) }
                else if (cap > 1000) { adj = 1.3; reasons.add("机构票(多资金分散)偏抱团稳健") }
                else if (avgTurn < 2.5 || amp < 8) { adj = 1.15; reasons.add("低换手窄幅偏锁仓抱团") }
                nr.put("herdAdj", adj).put("herdScore", (adj / 1.3).coerceIn(0.0, 1.0)).put("herdReasons", JSONArray(reasons))
            }
            out.put(nr)
        }
        val o = JSONObject().put("rows", out).put("n", out.length())
        context.stageOutputs[nodeId] = o
        return o
    }
}

class QuantScoreNode(
    private val sourceNode: String = "n_qp_herd",
    private val wEnv: Double = 0.20,
    private val wFlow: Double = 0.30,
    private val wVol: Double = 0.20,
    private val wHerd: Double = 0.15,
    private val wEvt: Double = 0.10,
    private val wMom: Double = 0.05,
    private val maxPerRound: Int = 1
) : BaseNode<Any, JSONObject>("quant_score", "综合打分排名(L3/L5/L6)", NodeType.FACTOR_COMPUTE) {

    override suspend fun execute(context: PipelineContext, input: Any): JSONObject {
        val jo = (input as? JSONObject) ?: (if (sourceNode.isNotBlank()) context.stageOutputs[sourceNode] as? JSONObject else null)
        val rows = jo?.optJSONArray("rows") ?: JSONArray()
        val wsum = wEnv + wFlow + wVol + wHerd + wEvt + wMom
        val scored = ArrayList<JSONObject>()
        for (i in 0 until rows.length()) {
            val r = rows.optJSONObject(i) ?: continue
            val code = r.optString("secid", r.optString("code", ""))
            val snaps = qpSnaps(context, code)
            val mom = if (snaps != null && snaps.size >= 6) { (snaps.last().close / snaps[snaps.lastIndex - 6].close - 1) * 100.0 } else 0.0
            val momScore = (0.5 + mom / 20.0).coerceIn(0.0, 1.0)
            val volScore = r.optDouble("volScore", 0.0)
            val flowScore = r.optDouble("flowScore", 0.0)
            val herdScore = r.optDouble("herdScore", 0.5)
            val envScore = 0.5
            val evtScore = 0.0
            val composite = (wVol * volScore + wFlow * flowScore + wHerd * herdScore + wEnv * envScore + wEvt * evtScore + wMom * momScore) / wsum * 100.0
            val reasons = ArrayList<String>()
            reasons.add("量能%.0f%% 资金%.0f%% 抱团%.0f%% 动量%.0f%%".format(volScore * 100, flowScore * 100, herdScore * 100, momScore * 100))
            r.optJSONArray("volReasons")?.let { for (k in 0 until it.length()) reasons.add(it.optString(k)) }
            r.optJSONArray("flowReasons")?.let { for (k in 0 until it.length()) reasons.add(it.optString(k)) }
            scored.add(JSONObject().put("secid", code).put("name", r.optString("name", "")).put("score", composite).put("reason", reasons.joinToString("; ")))
        }
        scored.sortByDescending { it.optDouble("score", 0.0) }
        val qualified = scored.filter { it.optDouble("score", 0.0) >= 50.0 }
        val top = ArrayList(qualified.take(maxPerRound))
        val ff = JSONArray()
        for (s in top) ff.put(JSONObject().put("secid", s.optString("secid")).put("name", s.optString("name")).put("score", s.optDouble("score")))
        val o = JSONObject().put("scored", JSONArray(top)).put("ffDirectHits", ff).put("n_scored", scored.size).put("n_top", top.size)
        context.stageOutputs[nodeId] = o
        return o
    }
}
