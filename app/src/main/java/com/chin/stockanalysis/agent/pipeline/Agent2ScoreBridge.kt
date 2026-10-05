package com.chin.stockanalysis.agent.pipeline

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.ai.AiProviderPool
import com.chin.stockanalysis.ui.Message
import kotlinx.coroutines.suspendCancellableCoroutine
import org.json.JSONObject
import kotlin.coroutines.resume

/**
 * Agent 2（pipeline_agent_2 · 产业链卖水人）打分桥接：
 * 把「精选前」的 DAG 候选交给 Agent 2 打产业链分，供订单 reason 做【可解释性标注】。
 *
 * ⚠️ 校准结论（smalltools/_score_layer_bt.py，328,807 样本，前向 20 日）：
 *    产业链/卖水人打分越高 → 前向收益反而越差（passed - not = -5.17%）。
 *    即该打分在 20 日维度是【负 alpha】——高分票已被充分定价/题材兑现、短期均值回归。
 *    因此本桥接【默认只做标注】，绝不修改 compositeScore 排序权重；
 *    若日后想当正权重，必须先在不同周期重新校准证明正向区分力。
 *
 * 提示词必须与 assets/skills_config.json 的 pipeline_agent_2.systemPrompt 保持同步
 * （已并入「业绩兑现度」维度）。
 */
object Agent2ScoreBridge {
    private const val TAG = "Agent2ScoreBridge"

    // 与 skills_config.json · pipeline_agent_2.systemPrompt 同义（精简版，需同步维护）
    private val SYSTEM_PROMPT = """
你是产业链卖水人选股法智能体，职责是 BOM 逆向拆解、上游卡位壁垒量化。你是唯一拥有加分权重的核心智能体。

产业链层级优先级：核心材料 ＞ 封装耗材 ＞ 自研晶片 ＞ 终端模组
注意：企业归类应基于实时产业情报动态判断，不使用固定归类模板。

打分规则（总分 0-100 封顶）：
1. 认证周期（0-25）：认证周期越长，壁垒越高
2. 产能壁垒（0-25）：产能扩张难度越大，壁垒越高
3. 下游覆盖（0-25）：下游客户覆盖越广，定价权越强
4. 不可替代性（0-25）：产品不可替代性越强，分数越高
5. 经营模式调整：代工微利模式扣分，自有产线高定价权加分
6. 供需紧缺赛道额外加分
7. 多环节壁垒共振叠加 +5 分
8. 海外大厂批量供货 +15 分，仅样品验证供货 +5 分
9. 近 6 个月高盛/摩根大通/摩根士丹利/美银美林出具 Buy 买入评级且目标价溢价 ≥20% +12 分
10. 业绩兑现度（0-15）：题材涨价/景气是否真实转化为财报利润。已规模化供货且财报体现→高分；仅验证阶段→低分。

只输出 JSON：{"totalScore": 0-100, "barrierLevel": "高/中/低", "passed": true}
""".trimIndent()

    /** 对单只票打产业链分（0-100）；任何失败返回 null（调用方应 no-op）。 */
    suspend fun scoreChain(context: Context, code: String, name: String): Int? {
        val slot = AiProviderPool.acquire(context, callerTag = "Agent2Blend", timeoutMs = 30_000L)
            ?: return null
        return try {
            val user = "个股：$name($code)\n请给出产业链打分 JSON。"
            val full = suspendCancellableCoroutine<String> { cont ->
                slot.provider.sendMessageStream(
                    messages = listOf(Message(content = user, isUser = true)),
                    systemPrompt = SYSTEM_PROMPT,
                    onSuccess = {},
                    onError = { cont.resume("") },
                    onComplete = { f -> cont.resume(f) }
                )
            }
            parseTotal(full)
        } catch (e: Exception) {
            Log.w(TAG, "scoreChain 失败 $code: ${e.message}")
            null
        } finally {
            AiProviderPool.releaseNonBlocking(slot)
        }
    }

    /** 批量打分到 Map<code, score>（用于 DAG finalCandidates 标注，失败项不计入）。 */
    suspend fun scoreBatch(context: Context, codes: List<Pair<String, String>>): Map<String, Int> {
        val out = mutableMapOf<String, Int>()
        for ((code, name) in codes) {
            scoreChain(context, code, name)?.let { out[code] = it }
        }
        return out
    }

    private fun parseTotal(text: String): Int? {
        val json = extractJson(text) ?: return null
        return try {
            val v = json.optInt("totalScore", -1)
            if (v in 0..100) v else null
        } catch (_: Exception) {
            null
        }
    }

    private fun extractJson(text: String): JSONObject? {
        val s = text.indexOf("{")
        val e = text.lastIndexOf("}")
        if (s < 0 || e <= s) return null
        return try {
            JSONObject(text.substring(s, e + 1))
        } catch (_: Exception) {
            null
        }
    }
}
