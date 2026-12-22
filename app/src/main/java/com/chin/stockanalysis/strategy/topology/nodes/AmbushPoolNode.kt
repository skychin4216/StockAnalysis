package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.strategy.techsignal.ResonanceGate
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import com.chin.stockanalysis.strategy.topology.core.PipelineNode
import com.chin.stockanalysis.strategy.trade.AmbushRank
import com.chin.stockanalysis.util.StockSearchResolver
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * 短线链「埋伏池前置」节点（2026-12-06 补齐 APK 镜像）。
 *
 * PC 单一事实源 = `smalltools/screen/ambush_pool.py::_n_ambush_pool`：
 *  ① 把 wbo_load 的全池收窄到「埋伏候选」；PC 读 data/picks 候选文件，
 *     APK 读**本机** AmbushRank 榜（AGENTS.md：雷达/埋伏只能引用本机数据）；
 *  ② requireResonance 默认 true：只留共振 >=3 的票，近 3 日涨停的龙头豁免
 *     （ResonanceGate.pass 与 PC reso_score/_is_leader 同式）；
 *  ③ 保留数 < minPool 时**回落全池**，不因候选缺失把选股链卡死；
 *  ④ 只做个股，ETF/基金代码不进短线池。
 *
 * ⚠ 2026-12-06 之前 APK 的 NodeRegistry 没有注册 ambush_pool，
 *   而三条 short_term_*_pipeline.xml 都把它接在 wbo_load → wbo_scan 之间，
 *   createNode 返回 null 会让整条短线链断在这里。此节点即修该 P0。
 */
class AmbushPoolNode(
    private val minPool: Int = 3,
    private val requireResonance: Boolean = true,
    private val enabled: Boolean = true
) : PipelineNode<Any?, Any?> {

    override val nodeId = "n_ambush_pool"
    override val nodeName = "埋伏池前置（共振/抄底/ETF/高息）"
    override val nodeType = NodeType.FILTER

    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val all = (context.stageOutputs["wbo_codes"] as? List<*>)?.filterIsInstance<String>()
            ?: emptyList()
        if (!enabled || all.isEmpty()) {
            context.log("ambush", "埋伏池关闭/空池 → 全池 ${all.size}")
            context.stageOutputs["wbo_codes"] = all
            return mapOf("pool" to all.size, "pool_note" to "埋伏池关闭或空池")
        }

        val ambush = withContext(Dispatchers.IO) {
            try {
                AmbushRank.rank(context.androidContext, top = 60)
                    .map { it.code }
                    .filter { it.length == 6 && it.all { c -> c.isDigit() } }
                    .map { StockSearchResolver.fullCodeOf(it) }
                    .filterNot { isEtf(it) }
                    .toSet()
            } catch (e: Exception) {
                context.log("ambush", "本机埋伏榜不可用: ${e.message}")
                emptySet()
            }
        }
        val sub = all.filter { it in ambush }
        val kept = if (!requireResonance) sub else withContext(Dispatchers.IO) {
            sub.filter { ResonanceGate.pass(context.androidContext, it) }
        }
        // PC 同口径：踩空就回落全池，绝不因为「今天没有埋伏候选」而整轮空仓
        val finalPool = if (kept.size < minPool) all else kept
        context.stageOutputs["wbo_codes"] = finalPool
        val note = if (kept.size < minPool) {
            "埋伏池仅 ${kept.size} 只 → 回落全池 ${all.size}"
        } else {
            "埋伏池前置 ${kept.size} 只"
        }
        context.log("ambush", note)
        return mapOf(
            "pool" to finalPool.size,
            "pool_note" to note,
            "ambush_candidates" to ambush.size,
            "resonance_dropped" to (sub.size - kept.size)
        )
    }

    /** 与 PC collect_codes 同一黑名单：51/15/16/56/58 开头是 ETF / 基金。 */
    private fun isEtf(full: String): Boolean =
        full.length >= 4 && full.substring(2, 4) in setOf("51", "15", "16", "56", "58")
}
