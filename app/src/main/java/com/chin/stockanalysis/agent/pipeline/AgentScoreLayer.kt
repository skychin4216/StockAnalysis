package com.chin.stockanalysis.agent.pipeline

import android.content.Context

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
    /** 批量打分到 Map<code, score>（0-100）；失败项不计入。
     *  mode：expert(默认) / deep / agent —— 与 PC _agent_score_layer 同义（深度/专家/智能体三档）。
     *  APK 为模拟端，底层仍走卖水人打分（Agent2ScoreBridge），mode 透传供日后与 PC 5 维同口径替换。 */
    suspend fun scoreBatch(context: Context, candidates: List<Pair<String, String>>, mode: String = "expert"): Map<String, Int> {
        return Agent2ScoreBridge.scoreBatch(context, candidates)
    }
}
