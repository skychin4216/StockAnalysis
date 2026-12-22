package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.strategy.gate.BoardPosGate
import com.chin.stockanalysis.strategy.predict.AIPredictionEngine
import com.chin.stockanalysis.strategy.topology.core.BaseNode
import com.chin.stockanalysis.strategy.topology.core.MergedSignalPool
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext

/**
 * ## 板块位置闸 `board_pos_gate`（APK 镜像，2026-11-08）
 *
 * 与 PC `smalltools/_board_pos_gate.py` + `usecase_pipeline._node_board_pos_gate` **同一口径**：
 * 数据 = `filesDir/board_pos_map.json`（PC `_sector_flow_strength.py --export --upload`），
 * 独立因子加减分 = 低位(≤0.20) +8 / 中位(≤0.50) −4 / 高位(>0.50) −12。
 *
 * ⚠ 用户 2026-11-08 定稿：**不做硬剔**（硬剔砍掉半轮候选，且 d5_gate/趋势拦截历史上多次误杀好票），
 *   也**不再乘窄幅系数**（「乘一个窄幅系数本身不是有效手段」）→ 改为加减分。
 *   默认 `report`：只把命中量写日志，输出原样透传。
 *   切 `bonus`：命中票分数 **+** 独立因子分并**按新分重排**，一票不删（`coef` 旧口径保留对照）。
 *   `veto` 仅为与 PC 对照实验保留，默认永不启用。
 *
 * 上游类型：`MergedSignalPool`（改 signalStrength）/ `AIPrediction`（改 compositeScore）；
 * 其它类型（StockPool / 裸 list）没有分数语义 → 透传并留日志。
 */
class BoardPosGateNode(
    private val mode: String = "report",
    private val sourceNode: String = "n_pool"
) : BaseNode<Any, Any>("board_pos_gate", "板块位置闸", NodeType.ENRICHMENT) {

    override suspend fun execute(context: PipelineContext, input: Any): Any {
        val m = mode.lowercase()
        if (m == "off") return input
        val ctx = context.androidContext
        if (!BoardPosGate.ready(ctx)) {
            context.log(nodeId, "🧭 无 board_pos_map.json（远程→下载→板块位置映射），本节点透传")
            return input
        }
        val src: Any = context.stageOutputs[sourceNode] ?: input
        return when (src) {
            is MergedSignalPool -> {
                var mid = 0
                var high = 0
                val boosted = src.boostedSignals.map { sig ->
                    val b = BoardPosGate.bonusOf(ctx, sig.stockCode)
                    when {
                        b == BoardPosGate.BONUS_HIGH -> high++
                        b == BoardPosGate.BONUS_MID -> mid++
                    }
                    sig.copy(signalStrength = (sig.signalStrength + b).toInt().coerceIn(1, 100))
                }
                context.log(
                    nodeId,
                    "🧭 板块位置($m) 池 ${src.boostedSignals.size} 只 · 中位${BoardPosGate.BONUS_MID} $mid / " +
                        "高位${BoardPosGate.BONUS_HIGH} $high（加减分，不删票）"
                )
                if (m == "bonus" || m == "coef") {
                    src.copy(boostedSignals = boosted.sortedByDescending { it.signalStrength })
                } else {
                    src
                }
            }

            is AIPredictionEngine.AIPrediction -> {
                var mid = 0
                var high = 0
                val picks = src.topPicks.map { p ->
                    val b = BoardPosGate.bonusOf(ctx, p.stockCode)
                    when {
                        b == BoardPosGate.BONUS_HIGH -> high++
                        b == BoardPosGate.BONUS_MID -> mid++
                    }
                    p.copy(compositeScore = (p.compositeScore + b).toInt().coerceIn(1, 100))
                }
                context.log(
                    nodeId,
                    "🧭 板块位置($m) AI精选 ${src.topPicks.size} 只 · 中位 $mid / 高位 $high（加减分，不删票）"
                )
                if (m == "bonus" || m == "coef") {
                    src.copy(topPicks = picks.sortedByDescending { it.compositeScore })
                } else {
                    src
                }
            }

            else -> {
                context.log(
                    nodeId,
                    "🧭 板块位置($m)：上游 ${src.javaClass.simpleName} 无分数字段，透传（只支持 " +
                        "MergedSignalPool / AIPrediction）"
                )
                src
            }
        }
    }
}
