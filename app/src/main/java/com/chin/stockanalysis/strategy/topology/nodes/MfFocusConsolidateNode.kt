package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.strategy.topology.core.BaseNode
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import org.json.JSONArray
import org.json.JSONObject

/**
 * ## 主力建仓 + 机构资金 加权节点（mf_focus_consolidate，2026-09-27 重构：由「捷径 gate」改为「权重叠加」）
 *
 * 与 Python `usecase_pipeline.py:mf_focus_consolidate` 双端同源。
 *
 * 设计（用户需求）：不单独掐 top3 保送，而是把主力建仓/机构资金信号折算成
 * `mfFocusScore`(0~100)，**叠加**到上游 composite scored 上，流进所有下游 node
 * （趋势/形态/VPA/祖训/smart…）与最终 generate_orders，让既有排序自然吸收。
 * 命中率是否更好见 smalltools/_mf_weight_backtest.py 对照（加权后 fwd5 胜率 44.7%→47~48%）。
 *
 * 聚合：n_inst_buy→instBuyHits、n_super→superDirectHits、
 *       n_ff_level→ffDirectHits、n_etf_flow→efDirectHits；并扫描所有 stageOutputs 兜底。
 * 输出：scored[(secid, score)]（boosted，供下游）、mfFocusScore{secid:0~100}、
 *       hits/mfFocusHits（按 mfFocusScore 排序的 topN，仅供 UI「主力建仓精选」展示）。
 */
class MfFocusConsolidateNode(
    private val maxHoldings: Int = 3,
    private val lambda: Double = 20.0,
    private val sourceNode: String = "n_merge"
) : BaseNode<Any, JSONObject>("mf_focus_consolidate", "主力建仓+机构资金加权", NodeType.FACTOR_COMPUTE) {

    companion object {
        private val SRC_WEIGHT = mapOf(
            "super" to 1000.0,
            "instBuy" to 900.0,
            "ffDirect" to 800.0,
            "efDirect" to 500.0
        )
        private val FIELD_SRC = listOf(
            "instBuyHits" to "instBuy",
            "superDirectHits" to "super",
            "ffDirectHits" to "ffDirect",
            "efDirectHits" to "efDirect"
        )
    }

    private fun rawOf(src: String, score: Double, daysAgo: Double?): Double {
        val w = SRC_WEIGHT[src] ?: 300.0
        val rec = if (daysAgo == null || daysAgo.isNaN()) 0.0 else {
            val r = 30.0 - daysAgo
            if (r < 0.0) 0.0 else r / 30.0
        }
        val extra = if (src == "instBuy") 0.0 else score
        return w + rec * 50.0 + extra
    }

    override suspend fun execute(context: PipelineContext, input: Any): JSONObject {
        val rawBy = LinkedHashMap<String, Double>()
        val hits = ArrayList<JSONObject>()
        for ((field, src) in FIELD_SRC) {
            for ((_, value) in context.stageOutputs) {
                val stage = value as? JSONObject ?: continue
                val arr = stage.optJSONArray(field) ?: continue
                for (i in 0 until arr.length()) {
                    val h = arr.optJSONObject(i) ?: continue
                    val nh = JSONObject(h.toString())
                    nh.put("source", src)
                    hits.add(nh)
                    val code = h.optString("code", "")
                    val sid = h.optString("secid", "").ifBlank {
                        if (code.length == 6) (if (code[0] in "569") "sh" else "sz") + code else ""
                    }
                    if (sid.isBlank()) continue
                    val raw = rawOf(src, h.optDouble("score", 0.0),
                        if (h.has("days_ago")) h.optDouble("days_ago", Double.NaN) else Double.NaN)
                    rawBy[sid] = maxOf(rawBy[sid] ?: 0.0, raw)
                }
            }
        }

        // 归一化到 0~100（raw 约 500~1100，避免压过其他信号）
        val mfScore = JSONObject()
        for ((sid, raw) in rawBy) {
            val norm = ((raw - 500.0) / 6.0).coerceIn(0.0, 100.0)
            mfScore.put(sid, norm)
        }

        // 上游 composite；存在则加权叠加，否则以 mfScore 自构 scored
        val up = context.stageOutputs[sourceNode]
        val scored = JSONArray()
        val upArr = up as? JSONArray
        if (upArr != null && upArr.length() > 0) {
            for (i in 0 until upArr.length()) {
                val item = upArr.opt(i)
                val cid: String
                val sc: Double
                when {
                    item is JSONArray && item.length() >= 2 -> {
                        cid = item.optString(0); sc = item.optDouble(1, 0.0)
                    }
                    item is JSONObject && item.has("secid") -> {
                        cid = item.optString("secid"); sc = item.optDouble("score", 0.0)
                    }
                    else -> continue
                }
                val bo = JSONObject()
                    .put("secid", cid)
                    .put("score", sc + lambda * mfScore.optDouble(cid, 0.0))
                scored.put(bo)
            }
        } else {
            val keys = mfScore.keys()
            while (keys.hasNext()) {
                val sid = keys.next()
                scored.put(JSONObject().put("secid", sid).put("score", 100.0 + mfScore.getDouble(sid)))
            }
        }

        // 展示段 topN（按 mfFocusScore 降序）
        val top = if (maxHoldings <= 0) hits else hits.sortedByDescending {
            mfScore.optDouble(it.optString("secid").ifBlank {
                val c = it.optString("code", "")
                if (c.length == 6) (if (c[0] in "569") "sh" else "sz") + c else ""
            }, 0.0)
        }.take(maxHoldings)
        val topArr = JSONArray()
        for (h in top) topArr.put(h)

        context.log(nodeId, if (top.isNotEmpty())
            "🎯 主力建仓+机构资金加权命中 ${hits.size} 只(展示top${top.size}): " +
                (0 until topArr.length()).joinToString("、") { i ->
                    val h = topArr.optJSONObject(i)
                    "${h.optString("name", "")}(${h.optString("source", "")})"
                }
        else "主力建仓+机构资金: 0 命中（无直达信号）")

        val out = JSONObject()
            .put("n", hits.size)
            .put("n_ranked", hits.size)
            .put("scored", scored)
            .put("mfFocusScore", mfScore)
            .put("hits", topArr)
            .put("mfFocusHits", topArr)
            .put("lambda", lambda)
            .put("sourceNode", sourceNode)
            .put("source", "主力建仓+机构资金 加权叠加(λ=$lambda)→流进所有下游 node")
        context.setStageOutput(nodeId, out)
        return out
    }
}
