package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.strategy.models.StrategySignal
import com.chin.stockanalysis.strategy.topology.core.BaseNode
import com.chin.stockanalysis.strategy.topology.core.MergedSignalPool
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * 长线价值闸（2026-11-29）：高股息 × 周期性 × 分红融资比>1 × 不ST。
 *
 * PC 镜像：`smalltools/_long_value_gate.py`（判定）+ `_long_value_table.py`（数据表）。
 *
 * 数据源（PC 单一事实源，push_latest 顶层 `long_value_table` 段 → filesDir 落盘）：
 *   - filesDir/long_value_table.json：全市场（2026-11-30 修 TTM 窗口后 3738 只）的
 *     n=名称 s=行业 d=TTM每股派息 dy=TTM股息率%(真实价算) r=分红融资比 c=周期 b=建材黑名单 t=ST
 *   股息率**优先用表内 dy**（PC 用不复权真实价算，与 PC 闸门同口径）；
 *   dy 缺失才回退到「本机 daily_snapshot 收盘价 ÷ d」自算。
 *   ⚠ 本机 daily_snapshot 是按需增量（DynamicKline 按需拉），不是全池预同步 →
 *     只靠本机价会把本机无日线的高息票误剔，导致 APK 与 PC 选出不同的票。
 *
 * ⚠️ v2 口径升级（2026-11-29）：v1 用 `_dividend_watch.json` 的 94 只手工高息池，
 *    在 B 相 268 只候选里只能筛出 1 只，无法上生产 → 改为全市场表。
 *
 * 任一数据缺失 → fail-closed（不通过），与 PC 口径一致。
 *
 * 输出标准 `{"rows":[{code,score}], "codes":[...]}`，供 phase_veto / generate_orders 读取；
 * 同时兼容上游 JSONObject / MergedSignalPool 两种形态。
 */
class LongValueGateNode(
    private val sourceNode: String = "n_screen",
    private val minDivYield: Double = 4.0,
    private val minDivFinRatio: Double = 1.0,
    // 2026-12-01 起生产不再限定「只买周期行业」（手册 §148.9：宇宙 4→24 只，净值 2.241→8.467）；
    // 默认值同步为 false，避免 XML 缺参时回落到旧行为、与 PC 口径不一致。
    private val cyclicalOnly: Boolean = false,
    private val sectorBlacklist: Set<String> = emptySet()
) : BaseNode<Any, JSONObject>("long_value_gate", "长线价值闸", NodeType.FILTER) {

    companion object {
        private val TABLE_NAMES = listOf(
            "long_value_table.json", "_long_value_table.json", "data/_long_value_table.json"
        )
        /** 与 PC `_long_value_gate.CYCLICAL_KEYWORDS` 一致（行业字段缺失时兜底）。 */
        private val CYC_KW = listOf(
            "煤炭", "有色", "化工", "石油", "石化", "钢铁", "航运",
            "水泥", "造纸", "橡胶", "稀有金属", "工业金属", "贵金属", "化学制品"
        )
        /** 与 PC `_long_value_gate.SECTOR_BLACKLIST` 一致。 */
        private val BLACK_KW = listOf("装修建材", "非金属材料", "玻璃玻纤", "水泥")
    }

    override suspend fun execute(context: PipelineContext, input: Any): JSONObject {
        val src = if (sourceNode.isNotBlank()) context.stageOutputs[sourceNode] ?: input else input
        val cand = extractPairs(src)
        if (cand.isEmpty()) {
            context.log(nodeId, "上游 $sourceNode 无候选")
            return emptyResult()
        }

        val table = readTable(context.androidContext.filesDir)
        if (table == null || table.length() == 0) {
            context.log(nodeId, "长线价值表缺失 → fail-closed，长线本轮空仓")
            return emptyResult()
        }
        val prices = latestPrices(context, cand.map { it.first })

        val kept = ArrayList<Pair<String, Double>>()
        var dropYield = 0
        var dropRatio = 0
        var dropCycle = 0
        var dropSt = 0
        var dropData = 0
        var useTableDy = 0
        for ((code, score) in cand) {
            val bare = code.takeLast(6)
            val it = table.optJSONObject(bare)
            if (it == null) {
                dropData++
                continue
            }
            val name = it.optString("n")
            val sector = it.optString("s")
            if (it.optInt("t") == 1 || name.contains("ST", true) || name.contains("退")) {
                dropSt++
                continue
            }
            val dps = it.optDouble("d", 0.0)
            // 2026-11-30：优先用 PC 下发的 dy（TTM 股息率，PC 按**真实价**算）。
            // 理由：本机 daily_snapshot 是**按需增量**（DynamicKline 按需拉），
            // 不是全池预同步 → 本机没有某只高息票的日线时取不到价，
            // 若只靠本机价会把这类票误剔（fail-closed），造成与 PC 选出不同。
            val dyTable = it.optDouble("dy", 0.0)
            val dy = if (dyTable > 0.0) {
                useTableDy++
                dyTable
            } else {
                val px = prices[bare] ?: 0.0
                if (dps <= 0.0 || px <= 0.0) {
                    dropData++
                    continue
                }
                dps / px * 100.0
            }
            if (dy < minDivYield) {
                dropYield++
                continue
            }
            val ratio = it.optDouble("r", 0.0)
            if (ratio <= minDivFinRatio) {
                dropRatio++
                continue
            }
            val black = it.optInt("b") == 1 ||
                (sectorBlacklist.isNotEmpty() && sectorBlacklist.any { sector.contains(it) })
            if (black) {
                dropCycle++
                continue
            }
            if (cyclicalOnly && !isCyclical(it, sector)) {
                dropCycle++
                continue
            }
            kept.add(code to score)
        }
        kept.sortByDescending { it.second }

        val out = JSONObject()
        val rows = JSONArray()
        val codes = JSONArray()
        for ((code, score) in kept) {
            rows.put(JSONObject().put("code", code).put("score", score))
            codes.put(code)
        }
        out.put("rows", rows).put("codes", codes)
        context.stageOutputs[nodeId] = out
        context.stageOutputs["long_value_gate"] = out
        context.log(nodeId, "$sourceNode 入=${cand.size} 出=${kept.size}（股息不足-$dropYield 融资比不过-$dropRatio 非周期/黑名单-$dropCycle 无数据-$dropData ST-$dropSt；用表内dy $useTableDy/${cand.size}）")
        return out
    }

    private fun emptyResult(): JSONObject {
        return JSONObject().put("rows", JSONArray()).put("codes", JSONArray())
    }

    private fun isCyclical(it: JSONObject, sector: String): Boolean {
        if (it.optInt("c") == 1) return true
        return CYC_KW.any { sector.contains(it) }
    }

    private fun readTable(dir: File): JSONObject? {
        for (name in TABLE_NAMES) {
            val f = File(dir, name)
            if (!f.exists()) continue
            val obj = runCatching { JSONObject(f.readText()) }.getOrNull() ?: continue
            val items = obj.optJSONObject("items")
            if (items != null && items.length() > 0) return items
        }
        return null
    }

    /** 当日收盘价（APK 用本机 daily_snapshot；取不到则该票按无数据剔除）。 */
    private suspend fun latestPrices(context: PipelineContext, codes: List<String>): Map<String, Double> {
        val out = HashMap<String, Double>()
        val dao = com.chin.stockanalysis.stock.database.StockDatabase
            .getInstance(context.androidContext).dailySnapshotDao()
        for (code in codes) {
            val bare = code.takeLast(6)
            val snaps = runCatching { dao.getByCode(bare, 5) }.getOrDefault(emptyList())
            val px = snaps.firstOrNull { it.close > 0.0 }?.close
            if (px != null && px > 0) out[bare] = px
        }
        return out
    }

    /** 兼容 JSONObject(rows/codes) 与 MergedSignalPool（APK 加权层输出）。 */
    private fun extractPairs(src: Any?): List<Pair<String, Double>> {
        if (src is MergedSignalPool) {
            val out = ArrayList<Pair<String, Double>>()
            for (sig in src.boostedSignals) {
                val c = sig.stockCode.takeLast(6)
                out.add((if (c.length == 6) c else sig.stockCode) to sig.signalStrength / 100.0)
            }
            if (out.isNotEmpty()) return out
            return src.stockHits.keys.map { it.takeLast(6) to 0.0 }
        }
        val obj = src as? JSONObject ?: return emptyList()
        obj.optJSONArray("rows")?.let { arr ->
            val out = ArrayList<Pair<String, Double>>()
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val c = o.optString("code")
                if (c.isNotBlank()) out.add(c to o.optDouble("score", 0.0))
            }
            if (out.isNotEmpty()) return out
        }
        obj.optJSONArray("codes")?.let { arr ->
            val out = ArrayList<Pair<String, Double>>()
            for (i in 0 until arr.length()) {
                val c = arr.optString(i)
                if (c.isNotBlank()) out.add(c to 0.0)
            }
            return out
        }
        return emptyList()
    }
}
