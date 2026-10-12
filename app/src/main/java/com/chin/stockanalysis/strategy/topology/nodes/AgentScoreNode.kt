package com.chin.stockanalysis.strategy.topology.nodes

import android.util.Log
import com.chin.stockanalysis.strategy.topology.core.BaseNode
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import com.chin.stockanalysis.agent.pipeline.AgentScoreLayer
import org.json.JSONArray
import org.json.JSONObject

/**
 * ## Agent 打分节点（题材维度 5 维 = 深度/专家/智能体 multi-agent，2026-10-13）
 *
 * 与 Python `usecase_pipeline._agent_score` 同构、双端同读 `usecases/agent_score_*.xml`（单一事实源）：
 *   - PC / smalltool：usecase_pipeline.py::_agent_score（底层 _agent_score_layer.enrich_candidates）
 *   - APK / exe：本节点（底层 AgentScoreLayer.scoreBatch，模拟端卖水人打分）
 *
 * mode（节点 config 或 AGENT_ORDER_MODE）：
 *   - expert（默认）：6 维度专家 agent 打分，加权 total 0-10；
 *   - deep：同 6 维度但要求深度推理（更强证据链）；
 *   - agent：单次整体 LLM 打分 0-100 归一化（便宜，1 次调用/票）。
 *
 * 输入：候选 list[Pair<code, name>]；输出：{scored:[{code,total}], mode}（total 已归一化 0-10，与 PC 同口径）。
 * APK 为模拟端，mode 透传至 AgentScoreLayer（卖水人打分），与 PC 5 维在结果口径对齐；日后可整体替换为同 deep/expert agent。
 */
class AgentScoreNode(
    private val mode: String = "expert",
    private val topK: Int = 20,
    private val useLlm: String = "auto"
) : BaseNode<Any, JSONObject>("agent_score", "Agent打分", NodeType.FACTOR_COMPUTE) {

    override suspend fun execute(context: PipelineContext, input: Any): JSONObject {
        @Suppress("UNCHECKED_CAST")
        val candidates = (input as? List<*>)?.filterIsInstance<Pair<String, String>>() ?: emptyList()
        val scores = runCatching {
            AgentScoreLayer.scoreBatch(context.androidContext, candidates, mode)
        }.getOrElse { emptyMap() }
        val arr = JSONArray()
        scores.forEach { (code, s) ->
            arr.put(JSONObject().put("code", code).put("total", s / 10.0))
        }
        return JSONObject().put("scored", arr).put("mode", mode)
    }
}
