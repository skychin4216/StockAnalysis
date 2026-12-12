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

    // 2026-10-14：**7 个智能体联合打分**（不再只看卖水人）。
    // 卖水人 1 个 + 非卖水人 6 个：隐形冠军BOM / 产能壁垒 / 业绩兑现 / 控盘时机 /
    // 题材生命周期 / 入场时机。权重与 PC `smalltools/_agent_score_layer.py` DIMENSIONS 对齐
    // （卖水人0.225 / 隐形冠军0.27 / 产能壁垒0.135 / 业绩兑现0.135 / 控盘时机0.135 / 题材周期0.10）。
    // 一次调用同时输出 7 个分项，避免 7 倍 LLM 配额消耗。
    private val AGENT_WEIGHTS = linkedMapOf(
        "shovel" to 0.225,        // 卖水人
        "hiddenChampion" to 0.27, // 非卖水人：隐形冠军 BOM 节点
        "moat" to 0.135,          // 非卖水人：产能壁垒
        "earnings" to 0.135,      // 非卖水人：业绩兑现度
        "mainforce" to 0.135,     // 非卖水人：控盘时机（主力阶段）
        "themeCycle" to 0.10      // 非卖水人：题材生命周期
    )

    // 与 skills_config.json · pipeline_agent_2.systemPrompt 同义（精简版，需同步维护）
    private val SYSTEM_PROMPT = """
你是产业链选股多智能体打分器，由 7 个智能体联合给出分项（每个 0-100）：

【卖水人】(shovel)：BOM 逆向拆解、上游卡位壁垒量化。
  产业链层级优先级：核心材料 ＞ 封装耗材 ＞ 自研晶片 ＞ 终端模组；企业归类基于实时产业情报动态判断。
  认证周期(0-25) + 产能壁垒(0-25) + 下游覆盖(0-25) + 不可替代性(0-25)；
  代工微利扣分、自有产线高定价权加分；供需紧缺赛道加分；多环节壁垒共振 +5；
  海外大厂批量供货 +15 / 仅样品验证 +5；近6月大行 Buy 评级且目标价溢价≥20% +12。

【非卖水人 · 隐形冠军BOM节点】(hiddenChampion)：细分环节绝对龙头、BOM 中不可替代的小节点。
【非卖水人 · 产能壁垒】(moat)：产能扩张难度、认证/设备/资金门槛。
【非卖水人 · 业绩兑现】(earnings)：题材涨价/景气是否真实转化为财报利润（0-15 量级换算到 0-100）。
【非卖水人 · 控盘时机】(mainforce)：主力阶段（洗盘/拉升/出货）、量价配合的入场时机。
【非卖水人 · 题材生命周期】(themeCycle)：题材叙事所处阶段（0=酝酿 … 10=高潮/退潮）；越高越接近题材顶。
【非卖水人 · 入场时机闸】(entryTiming)：是否宜入场，取 "ok"/"warn"/"block"。

只输出 JSON（7 个分项都要有）：
{"shovel":0-100,"hiddenChampion":0-100,"moat":0-100,"earnings":0-100,
 "mainforce":0-100,"themeCycle":0-100,"entryTiming":"ok|warn|block",
 "barrierLevel":"高/中/低"}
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

    /** 批量打分到 Map<code, score>（用于 DAG finalCandidates 标注，失败项不计入）。
     *  2026-10-25：逐票打印分数（用户需求「打分系统必须能在日志里看到」）。 */
    suspend fun scoreBatch(context: Context, codes: List<Pair<String, String>>): Map<String, Int> {
        val out = mutableMapOf<String, Int>()
        val t0 = System.currentTimeMillis()
        Log.i(TAG, "Agent打分开始: 候选 ${codes.size} 只")
        for ((code, name) in codes) {
            val s = scoreChain(context, code, name)
            if (s != null) {
                out[code] = s
                Log.i(TAG, "  ↳ $name($code) = $s")
            } else {
                Log.w(TAG, "  ↳ $name($code) = 未出分（LLM 不可用/解析失败）")
            }
        }
        val top = out.entries.sortedByDescending { it.value }.take(8)
            .joinToString(" ") { "${it.key}=${it.value}" }
        Log.i(TAG, "Agent打分完成: 出分 ${out.size}/${codes.size} · ${System.currentTimeMillis() - t0}ms · Top: ${top.ifBlank { "—" }}")
        return out
    }

    /**
     * 7 个智能体加权融合：卖水人 + 6 个非卖水人（权重见 AGENT_WEIGHTS）。
     * 兼容旧格式（只有 totalScore 时直接采用）。
     * 入场时机闸 entryTiming=block 时扣 15 分、warn 扣 5 分（与 PC 硬闸语义一致）。
     */
    private fun parseTotal(text: String): Int? {
        val json = extractJson(text) ?: return null
        return try {
            if (json.has("totalScore")) {
                val v = json.optInt("totalScore", -1)
                if (v in 0..100) return v
            }
            var sum = 0.0
            var wsum = 0.0
            for ((k, w) in AGENT_WEIGHTS) {
                if (!json.has(k)) continue
                val v = json.optDouble(k, -1.0)
                if (v < 0) continue
                sum += v * w
                wsum += w
            }
            if (wsum <= 0) return null
            var total = sum / wsum
            // 入场时机闸（非卖水人第 6 个）：block 重扣、warn 轻扣
            when (json.optString("entryTiming", "")) {
                "block" -> total -= 15.0
                "warn" -> total -= 5.0
            }
            total.coerceIn(0.0, 100.0).toInt()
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
