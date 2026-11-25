package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.strategy.techsignal.WboShort
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import com.chin.stockanalysis.strategy.topology.core.PipelineNode
import com.chin.stockanalysis.stock.database.StockDatabase
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * WBO 短线主战场 DAG 节点（2026-11-26）。
 * 与 PC `smalltools/_wbo_short.py` 的 _n_wbo_load/_n_wbo_scan/_n_wbo_output 镜像。
 */
class WboLoadNode : PipelineNode<Any?, Any?> {
    override val nodeId = "wbo_load"
    override val nodeName = "股池+K线载入"
    override val nodeType = NodeType.DATA_SOURCE
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val codes = withContext(Dispatchers.IO) {
            try {
                StockDatabase.getInstance(context.androidContext)
                    .dailySnapshotDao().getAllCodes()
                    .map { com.chin.stockanalysis.util.StockSearchResolver.fullCodeOf(it) }
                    .distinct()
            } catch (e: Exception) {
                context.log("wbo", "载入代码失败: ${e.message}")
                emptyList<String>()
            }
        }
        context.stageOutputs["wbo_codes"] = codes
        return mapOf("pool" to codes.size)
    }
}

class WboScanNode : PipelineNode<Any?, Any?> {
    override val nodeId = "wbo_scan"
    override val nodeName = "WBO波谷共振判定"
    override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val codes = (context.stageOutputs["wbo_codes"] as? List<*>)?.filterIsInstance<String>()
            ?: emptyList()
        val picks = WboShort.scan(context.androidContext, codes, lookback = 3, maxItems = 5)
        context.stageOutputs["wbo_picks"] = picks
        context.log("wbo", "主战场候选 ${picks.size} 只")
        return mapOf("candidates" to picks.size)
    }
}

class WboOutputNode : PipelineNode<Any?, Any?> {
    override val nodeId = "wbo_output"
    override val nodeName = "WBO候选输出"
    override val nodeType = NodeType.STRATEGY
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val picks = (context.stageOutputs["wbo_picks"] as? List<*>)?.filterIsInstance<WboShort.Pick>()
            ?: emptyList()
        context.stageOutputs["wbo_lines"] = picks.map {
            "${it.code}(${it.scheme}) ${it.reason}"
        }
        return mapOf("orders" to picks.map { p ->
            mapOf("secid" to p.code, "score" to p.score, "reason" to p.reason)
        })
    }
}
