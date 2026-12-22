package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.strategy.topology.core.BaseNode
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import org.json.JSONArray
import org.json.JSONObject

/**
 * 主力连续性二次过滤节点（main_force_continuity，2026-10-12 用户需求）。
 *
 * 真实过滤逻辑在 PC 引擎 `smalltools/_main_force.py` + `app/src/main/assets/usecases/
 * usecase_pipeline.py::_main_force_continuity_node`（滑窗调 `detect()` 判阶段连续稳定，
 * 默认软降权不硬删）。APK 端本节点为安全透传：上游 rows 直接下发，避免在无 K 线历史时误删；
 * 生产选股由 PC 守护走 PC 引擎完成连续性二次过滤。
 */
class MainForceContinuityNode(
    private val sourceNode: String = "n_smart"
) : BaseNode<Any, JSONObject>("main_force_continuity", "主力连续性二次过滤", NodeType.FACTOR_COMPUTE) {

    override suspend fun execute(context: PipelineContext, input: Any): JSONObject {
        val src = (if (sourceNode.isNotBlank()) context.stageOutputs[sourceNode] as? JSONObject else null)
            ?: (input as? JSONObject)
        val srcRows = src?.optJSONArray("rows") ?: JSONArray()
        val out = JSONObject()
            .put("as_of", context.tradeDate)
            .put("n", srcRows.length())
            .put("kept", srcRows.length())
            .put("removed", 0)
            .put("rows", srcRows)
            .put("source", "主力连续性二次过滤(APK透传·PC引擎执行)")
        context.stageOutputs[nodeId] = out
        return out
    }
}
