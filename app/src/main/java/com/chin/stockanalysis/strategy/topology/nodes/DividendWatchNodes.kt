package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import com.chin.stockanalysis.strategy.topology.core.PipelineNode
import org.json.JSONObject
import java.io.File

/**
 * 高股息周期股埋伏（dividend_watch，2026-10-27）
 *
 * 与 PC 端 `smalltools/_dividend_watch.py` 共用同一份 usecase XML
 * （`usecases/dividend_watch_pipeline.xml`）。
 *
 * 分工：分红 / 历史股息率 / 全池位置只在 PC 侧算（东财 datacenter + kline_store 208MB），
 * 结果落 `data/_dividend_watch.json`；APK 侧本节点**读 PC 同步到 filesDir 的缓存**，
 * 不再重复联网计算（设备端也没有分红数据源）。
 *
 * 缓存文件候选名（兼容 PC 直推 / COS 解包两种落法）：
 *   filesDir/dividend_watch.json
 *   filesDir/_dividend_watch.json
 *   filesDir/data/_dividend_watch.json
 */
class DividendScanNode : PipelineNode<Any?, Any?> {

    override val nodeId: String = "dividend_scan"
    override val nodeName: String = "高股息缓存载入"
    override val nodeType: NodeType = NodeType.DATA_SOURCE

    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val rows = readCache(context)
        context.stageOutputs["dw_rows"] = rows
        context.log("dividend_watch", "高股息候选 ${rows.size} 只（缓存来自 PC 扫描）")
        return rows.size
    }

    private fun readCache(context: PipelineContext): List<Map<String, Any?>> {
        val dir = context.androidContext.filesDir
        val candidates = listOf(
            "dividend_watch.json", "_dividend_watch.json", "data/_dividend_watch.json"
        )
        for (name in candidates) {
            val f = File(dir, name)
            if (!f.exists()) continue
            try {
                val obj = JSONObject(f.readText())
                val arr = obj.optJSONArray("rows") ?: continue
                val out = ArrayList<Map<String, Any?>>(arr.length())
                for (i in 0 until arr.length()) {
                    val o = arr.optJSONObject(i) ?: continue
                    out.add(
                        mapOf(
                            "code" to o.optString("code"),
                            "name" to o.optString("name"),
                            "sector" to o.optString("sector"),
                            "price" to o.optDouble("price", 0.0),
                            "div_yield" to o.optDouble("div_yield", 0.0),
                            "pos60" to o.optDouble("pos60", -1.0),
                            "dist52w" to o.optDouble("dist52w", 0.0),
                            "score" to o.optDouble("score", 0.0),
                            "grade" to o.optString("grade"),
                            "state" to o.optString("state"),
                            "suggest_amount" to o.optDouble("suggest_amount", 0.0),
                            "exp_ret_pct" to o.optDouble("exp_ret_pct", 0.0),
                            "exp_days" to o.optInt("exp_days", 0),
                            "tt_hint" to o.optString("tt_hint")
                        )
                    )
                }
                return out
            } catch (e: Exception) {
                context.log("dividend_watch", "缓存解析失败($name): ${e.message}")
            }
        }
        context.log("dividend_watch", "本机无高股息缓存：先在 PC「💰 高股息」跑一次扫描")
        return emptyList()
    }
}

class DividendOutputNode : PipelineNode<Any?, Any?> {

    override val nodeId: String = "dividend_output"
    override val nodeName: String = "高股息候选输出"
    override val nodeType: NodeType = NodeType.AGGREGATION

    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        @Suppress("UNCHECKED_CAST")
        val rows = (context.stageOutputs["dw_rows"] as? List<*>)?.filterIsInstance<Map<String, Any?>>()
            ?: emptyList()
        val lines = rows.take(20).map { r ->
            val pos = (r["pos60"] as? Double) ?: -1.0
            "%s %s %s 股息%.1f%% pos%s 建议%.0f元 预期+%.1f%%/%d日 %s".format(
                r["grade"] ?: "", r["name"] ?: "", r["code"] ?: "",
                (r["div_yield"] as? Double) ?: 0.0,
                if (pos < 0) "—" else String.format("%.2f", pos),
                (r["suggest_amount"] as? Double) ?: 0.0,
                (r["exp_ret_pct"] as? Double) ?: 0.0,
                (r["exp_days"] as? Int) ?: 0,
                r["state"] ?: ""
            )
        }
        context.stageOutputs["dw_lines"] = lines
        try {
            val f = File(context.androidContext.filesDir, "dividend_watch_view.json")
            val arr = org.json.JSONArray()
            rows.forEach { r -> arr.put(JSONObject(r as Map<*, *>)) }
            f.writeText(arr.toString())
        } catch (e: Exception) {
            context.log("dividend_watch", "视图落盘失败: ${e.message}")
        }
        return lines.size
    }
}
