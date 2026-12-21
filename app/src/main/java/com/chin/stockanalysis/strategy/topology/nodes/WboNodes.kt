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
 * 与 PC `smalltools/wbo/wbo_short.py` 的 _n_wbo_load/_n_wbo_scan/_n_wbo_output 镜像。
 *
 * 2026-12-08：PC 短线改为走 `UseCaseRunner("wbo_short")`，两端由「PC 直调 + APK 走 DAG」
 * 收敛为「两端同一份 wbo_short_pipeline.xml」。因此节点必须真的读 XML 参数
 * （lookbackDays / maxItems / mainBoardOnly）并把上下文交易日当 asof 传给 scan，
 * 否则 XML 改参数只有 PC 生效、APK 仍用硬编码，等于又回到两端不同步。
 */
class WboLoadNode(
    private val lookbackDays: Int = 3,
    private val maxItems: Int = 5,
    private val mainBoardOnly: Boolean = true
) : PipelineNode<Any?, Any?> {
    override val nodeId = "wbo_load"
    override val nodeName = "股池+K线载入"
    override val nodeType = NodeType.DATA_SOURCE
    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val codes = withContext(Dispatchers.IO) {
            try {
                val room = StockDatabase.getInstance(context.androidContext)
                    .dailySnapshotDao().getAllCodes()
                // 2026-12-21：宇宙向 PC 股池收敛（wbo_pool.json ∩ Room 日线），不再全量扫 Room
                com.chin.stockanalysis.strategy.techsignal.WboUniverse
                    .load(context.androidContext, room)
            } catch (e: Exception) {
                context.log("wbo", "载入代码失败: ${e.message}")
                emptyList<String>()
            }
        }
        context.stageOutputs["wbo_codes"] = codes
        // 参数随 stage 传给 wbo_scan（APK 节点间只有 stageOutputs，没有 PC 那种按 nodeId 的 inputs）
        context.stageOutputs["wbo_params"] = mapOf(
            "lookback" to lookbackDays,
            "maxItems" to maxItems,
            "mainBoardOnly" to mainBoardOnly,
            "asof" to context.tradeDate
        )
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
        @Suppress("UNCHECKED_CAST")
        val p = (context.stageOutputs["wbo_params"] as? Map<String, Any>) ?: emptyMap()
        val lookback = (p["lookback"] as? Int) ?: 3
        val maxItems = (p["maxItems"] as? Int) ?: 5
        val mainBoard = (p["mainBoardOnly"] as? Boolean) ?: true
        val asof = (p["asof"] as? String)?.takeIf { it.isNotBlank() }
        val picks = WboShort.scan(context.androidContext, codes, asof = asof,
            lookback = lookback, maxItems = maxItems, mainBoard = mainBoard)
        context.stageOutputs["wbo_picks"] = picks
        context.log("wbo", "主战场候选 ${picks.size} 只（asof=${asof ?: "-"}）")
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
