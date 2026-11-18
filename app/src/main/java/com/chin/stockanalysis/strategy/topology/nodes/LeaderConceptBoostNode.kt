package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.strategy.topology.core.BaseNode
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext

/**
 * ## 龙头/行业/概念加分节点（APK 镜像占位，2026-11-18 审查修）
 *
 * PC 端 `usecase_pipeline.py::_leader_concept_boost` 会读风口标签 + 当日封板龙头，
 * 对候选做「优先命中者、不足再回落备选池」的重排。
 *
 * ⚠ APK 当前为**透传占位**：只保证 DAG 拓扑不断链、链路可跑（此前 APK 未注册该 module，
 * 解析时跳过节点但保留 Link → 幽灵入度 → 拓扑排序失败 → 整链 0 订单，P0 bug）。
 * 透传意味着 APK 不做加分重排，候选顺序与上游 n_resgate 一致；PC 端仍完整加分。
 * 后续如要在 APK 实现真实加分，可按 PC 逻辑读 data 层的风口标签文件后重排。
 */
class LeaderConceptBoostNode(
    private val sourceNode: String = "n_d5gate",
    private val enabled: Boolean = true,
    private val mode: String = "priority"
) : BaseNode<Any, Any>("leader_concept_boost", "龙头/行业/概念加分", NodeType.ENRICHMENT) {

    override suspend fun execute(context: PipelineContext, input: Any): Any {
        // 优先取 config 指定的上游 stage 输出，缺失则回退到 Link 传入的 input（与 PC 契约一致）
        val src = if (sourceNode.isNotBlank()) context.stageOutputs[sourceNode] ?: input else input
        // 透传：APK 暂不做加分重排（见类注释）；DagPipeline 框架自动把返回值存入 stageOutputs[nodeId]
        return src
    }
}
