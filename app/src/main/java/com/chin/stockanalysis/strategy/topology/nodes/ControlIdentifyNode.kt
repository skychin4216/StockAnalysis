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

class ControlIdentifyNode(
    private val sourceNode: String = "n_pool",
    private val topN: Int = 0
) : BaseNode<Any, JSONObject>("control_identify", "控盘识别(游资/主力/机构/基金)", NodeType.FACTOR_COMPUTE) {

    companion object {
        private const val TAG = "ControlIdentifyNode"
        private const val SMALL_CAP = 150.0
        private const val BIG_CAP = 1000.0
    }

    override suspend fun execute(context: PipelineContext, input: Any): JSONObject {
        val codes = extractCodes(context, input)
        val outRows = JSONArray()
        val counts = HashMap<String, Int>()
        var nTagged = 0
        val limit = if (topN <= 0) codes.size else topN
        for (code in codes.take(limit)) {
            val r = classify(context, code)
            val o = JSONObject().put("code", code)
            if (r != null) {
                o.put("ctrlLabel", r.label).put("ctrlScore", r.delta)
                    .put("ctrlReasons", JSONArray(r.reasons))
                counts[r.label] = (counts[r.label] ?: 0) + 1
                nTagged++
            } else {
                o.put("ctrlLabel", "无控盘(分散)").put("ctrlScore", 0)
                    .put("ctrlReasons", JSONArray().put("数据不足(<60日)"))
            }
            outRows.put(o)
        }
        val out = JSONObject()
            .put("as_of", context.tradeDate ?: "")
            .put("n", outRows.length())
            .put("n_tagged", nTagged)
            .put("counts", JSONObject(counts as Map<*, *>))
            .put("rows", outRows)
            .put("source", "控盘识别(游资/主力/机构/基金)")
        context.stageOutputs[nodeId] = out
        return out
    }

    private fun extractCodes(context: PipelineContext, input: Any): List<String> {
        val pool = (input as? StockPool)
            ?: (if (sourceNode.isNotBlank()) context.stageOutputs[sourceNode] as? StockPool else null)
        if (pool != null) return pool.stocks.mapNotNull { it.code }.distinct()
        val jo = (input as? JSONObject)
            ?: (if (sourceNode.isNotBlank()) context.stageOutputs[sourceNode] as? JSONObject else null)
        if (jo != null) {
            val rows = jo.optJSONArray("rows")
            if (rows != null) {
                val list = ArrayList<String>()
                for (i in 0 until rows.length()) {
                    val c = rows.optJSONObject(i)?.optString("code", "") ?: ""
                    if (c.isNotBlank()) list.add(c)
                }
                return list.distinct()
            }
            val cs = jo.optJSONArray("codes")
            if (cs != null) {
                val list = ArrayList<String>()
                for (i in 0 until cs.length()) list.add(cs.optString(i))
                return list.distinct()
            }
        }
        return emptyList()
    }

    private data class CtrlResult(val label: String, val delta: Int, val reasons: List<String>)

    private suspend fun classify(context: PipelineContext, code: String): CtrlResult? {
        if (code.length != 6 || !code.all { it.isDigit() }) return null
        val snaps: List<DailySnapshotEntity> = try {
            StockDatabase.getInstance(context.androidContext)
                .dailySnapshotDao().getByCode(code, 200).sortedBy { it.date }
        } catch (e: Exception) {
            Log.w(TAG, "读取行情失败 $code: ${e.message}"); return null
        }
        if (snaps.size < 60) return null
        val closes = snaps.map { it.close }
        val last = closes.last()
        if (last <= 0) return null
        val turns = snaps.takeLast(20).map { it.turnoverRate }
        val avgTurn = if (turns.isNotEmpty()) turns.average() else 0.0
        val last20 = snaps.takeLast(20)
        val lo20 = last20.minOf { it.low }
        val hi20 = last20.maxOf { it.high }
        val amp20 = (hi20 - lo20) / last * 100.0
        var upLim = 0
        val n = closes.size
        for (i in 1 until minOf(60, n)) {
            val cp = (closes[i] / closes[i - 1] - 1) * 100.0
            if (cp >= 9.5) upLim++
        }
        var obv = 0.0
        var obvFirst = 0.0
        var obvLast = 0.0
        for (i in closes.indices) {
            val chg = if (i > 0) (closes[i] / closes[i - 1] - 1) else 0.0
            obv += if (chg >= 0) snaps[i].volume else -snaps[i].volume
            if (i == 0) obvFirst = obv
            if (i == closes.lastIndex) obvLast = obv
        }
        val obvSlope = (obvLast - obvFirst) / (Math.abs(obvFirst) + 1e-9)
        val win120 = snaps.takeLast(120)
        val profit = win120.count { it.close < last }.toDouble() / win120.size
        val trapped = 1.0 - profit
        val mc = (snaps.lastOrNull()?.marketCap ?: 0.0) / 1e8
        val chg5 = if (n >= 6) (closes.last() / closes[n - 6] - 1) * 100.0 else 0.0

        val reasons = ArrayList<String>()
        var ctrl = 0
        if (avgTurn < 2.5) { ctrl++; reasons.add("低换手(筹码锁定)") }
        if (amp20 < 10) { ctrl++; reasons.add("窄幅整理") }
        if (obvSlope > 0) { ctrl++; reasons.add("OBV上扬(吸筹)") }
        if (profit > 0.6) { ctrl++; reasons.add("获利盘>60%(近似)") }
        if (trapped < 0.3) { ctrl++; reasons.add("套牢<30%(近似)") }
        if (profit > 0.5) { ctrl++; reasons.add("主力成本在现价下方(获利持仓,近似)") }

        val isRetail = (mc > 0 && mc < SMALL_CAP) && (avgTurn > 5 || upLim >= 2 || amp20 > 12)
        val twoFight = (avgTurn > 4) && (Math.abs(chg5) < 3) && (trapped > 0.4)

        val (label, delta) = when {
            mc >= BIG_CAP -> {
                reasons.add("大盘股=机构票(多资金分散)，非单一主力控盘")
                "机构票(多资金分散)" to 1
            }
            isRetail -> {
                reasons.add("小市值+高波动→游资快进快出(非控盘)")
                "游资主导" to -2
            }
            twoFight -> {
                reasons.add("高换手对峙+套牢重→两主力互掐(非控盘)")
                "多主力博弈(非控盘)" to 0
            }
            (mc > 0 && mc < SMALL_CAP) && ctrl >= 4 -> {
                reasons.add("小盘/微盘+筹码集中(控盘度%d/6)→单一主力能左右股价".format(ctrl))
                "高控盘(单主力)" to 3
            }
            ctrl >= 5 && (mc <= 0 || mc < 600) -> {
                reasons.add("筹码高度集中(控盘度%d/6)→单一主力控盘".format(ctrl))
                "高控盘(单主力)" to 3
            }
            (mc > 0 && mc < SMALL_CAP) -> {
                reasons.add("小盘但控盘度%d/6→游资/散户博弈(非控盘)".format(ctrl))
                "无控盘(分散)" to 0
            }
            else -> {
                reasons.add("控盘度%d/6，无机构背书".format(ctrl))
                "无控盘(分散)" to 0
            }
        }
        return CtrlResult(label, delta, reasons)
    }
}
