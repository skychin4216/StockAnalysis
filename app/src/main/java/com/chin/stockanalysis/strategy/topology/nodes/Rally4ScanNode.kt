package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.techsignal.Rally4
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import com.chin.stockanalysis.strategy.topology.core.PipelineNode
import org.json.JSONArray
import org.json.JSONObject

/**
 * 大涨前四特征通用 Pipeline 节点（2026-12-20 用户口径）。
 * 与 PC `usecase_pipeline.py::_rally4_scan_node` / `smalltools/screen/rally4.py` 同口径；
 * 独立 usecase `rally4`（rally4_usecase.xml → rally4_pipeline.xml），也可被其它选股链复用。
 */
class Rally4ScanNode : PipelineNode<Any?, Any?> {
    override val nodeId = "rally4_scan"
    override val nodeName = "大涨前四特征扫描"
    override val nodeType = NodeType.STRATEGY

    override suspend fun execute(context: PipelineContext, input: Any?): Any? {
        val db = StockDatabase.getInstance(context.androidContext)
        val dao = db.dailySnapshotDao()
        val pool = (context.stageOutputs["n_pool"] as? List<*>)
            ?.mapNotNull { it?.toString() }
        val codes = pool?.takeIf { it.isNotEmpty() }
            ?: runCatching { dao.getAllCodes() }.getOrDefault(emptyList())
        val rows = ArrayList<JSONObject>()
        for (raw in codes) {
            if (raw.startsWith("sh000") || raw.startsWith("sz399")) continue
            val full = com.chin.stockanalysis.util.StockSearchResolver.fullCodeOf(raw)
            val bars = runCatching {
                dao.getByCode(full, 120).sortedBy { it.date }
            }.getOrDefault(emptyList())
            if (bars.size < 60) continue
            val name = bars.firstOrNull { it.name.isNotBlank() }?.name ?: full
            val f = Rally4.evaluate(bars, bars.size - 1, full, name)
            if (f.count <= 0) continue
            val tags = buildString {
                if (f.a) append('a'); if (f.b) append('b'); if (f.c) append('c'); if (f.d) append('d')
            }
            rows.add(JSONObject()
                .put("code", full).put("name", name)
                .put("score", f.score).put("count", f.count).put("passed", f.passed)
                .put("a", f.a).put("b", f.b).put("c", f.c).put("d", f.d)
                .put("features", tags)
                .put("reason", "大涨前4特征(${tags}${if (f.passed) "·全中" else ""})"))
        }
        rows.sortWith(Comparator { a, b ->
            val c = b.optDouble("score").compareTo(a.optDouble("score"))
            if (c != 0) c else a.optString("code").compareTo(b.optString("code"))
        })
        val arr = JSONArray(); rows.forEach { arr.put(it) }
        val passed = rows.count { it.optBoolean("passed") }
        val out = JSONObject()
            .put("rows", arr).put("count", rows.size).put("passed", passed)
            .put("note", "rally4_scan: 四特征全中 $passed 只 / 命中特征 ${rows.size} 只")
        context.stageOutputs[nodeId] = out
        return out
    }
}
