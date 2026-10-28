package com.chin.stockanalysis.agent.pipeline

import android.content.Context
import android.util.Log

/**
 * 统一的 Agent 打分层（2026-10-12 对齐 PC 端 smalltools/_agent_score_layer.py 的 score_batch）。
 *
 * 两端同名同签名，避免「PC 叫 hook_enrich / APK 叫 scoreBatch」的分裂：
 *   - APK：AgentScoreLayer.scoreBatch(context, candidates) -> Map<code, score>
 *   - PC ：_agent_score_layer.score_batch(theme, candidates)   -> Dict[code, score]
 *
 * 当前底层实现仍是「产业链卖水人打分」（Agent2ScoreBridge），便于日后与 PC 的「题材维度 5 维打分」
 * 在结果口径上对齐。调用方（QuantTradingPipeline / usecase_pipeline）只依赖本统一接口。
 */
object AgentScoreLayer {
    private const val TAG = "AgentScoreLayer"

    /** 三档融合权重（2026-10-13，依据 _agent_score_backtest.py 多臂回测 n=52/臂）：
     *  expert 胜率 65.4%(+5.8pp) 最优 → 0.6；deep 63.5%(+3.9pp) 但 5 日未保本率升到 100% → 0.2；
     *  agent 57.7%(−1.9pp) 实测无增益 → 0.1；quick 为离线档（本地 DAG、不烧 token）→ 0.1 保底。
     *  与 PC _agent_score_layer.FUSED_WEIGHTS 同权重。 */
    private val FUSED_WEIGHTS = linkedMapOf("quick" to 0.1, "expert" to 0.6, "deep" to 0.2, "agent" to 0.1)

    /** 批量打分到 Map<code, score>（0-100）；失败项不计入。
     *  mode：expert(默认) / deep / agent / fused（三档加权 0.7/0.2/0.1，2026-10-13 起为下单排序默认）。
     *  APK 为模拟端，底层仍走卖水人打分（Agent2ScoreBridge）。 */
    suspend fun scoreBatch(context: Context, candidates: List<Pair<String, String>>, mode: String = "expert"): Map<String, Int> {
        val t0 = System.currentTimeMillis()
        val res: Map<String, Int> = if (!mode.equals("fused", ignoreCase = true)) {
            Agent2ScoreBridge.scoreBatch(context, candidates)
        } else {
            // 三档加权融合。注：底层 Agent2ScoreBridge 目前未按 mode 区分（模拟端卖水人打分），
            // 故三档当前返回同值、融合分等于该值；待底层支持分档后自动产生真实差异。
            val acc = LinkedHashMap<String, Double>()
            val wAcc = LinkedHashMap<String, Double>()
            for ((_, w) in FUSED_WEIGHTS) {
                val part = runCatching { Agent2ScoreBridge.scoreBatch(context, candidates) }
                    .getOrElse { emptyMap() }
                for ((code, s) in part) {
                    acc[code] = (acc[code] ?: 0.0) + s * w
                    wAcc[code] = (wAcc[code] ?: 0.0) + w
                }
            }
            acc.mapNotNull { (code, v) ->
                val w = wAcc[code] ?: return@mapNotNull null
                if (w <= 0.0) null else code to (v / w).toInt().coerceIn(0, 100)
            }.toMap()
        }
        // 2026-10-25 用户需求：打分系统必须在日志可见（模式/候选数/出分数/耗时/分数明细）
        val top = res.entries.sortedByDescending { it.value }.take(10)
            .joinToString(" ") { "${it.key}=${it.value}" }
        Log.i(TAG, "🤖 AgentScoreLayer mode=$mode 候选=${candidates.size} 出分=${res.size} " +
                "${System.currentTimeMillis() - t0}ms")
        Log.i(TAG, "   分数明细: ${top.ifBlank { "（无出分）" }}")
        return res
    }
}
