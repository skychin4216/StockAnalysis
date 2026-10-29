package com.chin.stockanalysis.strategy.topology.nodes

import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine
import com.chin.stockanalysis.strategy.topology.core.BaseNode
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import com.chin.stockanalysis.strategy.topology.core.StockPool
import org.json.JSONArray
import org.json.JSONObject

/**
 * ## 技术指标多信号打分（2026-10-30 移植 maosheng 分支 TechSignalEngine）
 *
 * 6 信号 x 20 分：MACD(6,13,9) / WR1+WR2 / RSI6 / OBV+MAOBV30 / SKDJ(9,3) / BIAS-QL
 *
 * ⚠ 只做扫描/展示，**不产生订单、不进选股主链、不参与做T**：
 * 回测（docs/大盘环境与节日统计手册.md §17，10.5 万样本）证明该评分无正向 alpha
 * —— 满分 120 的 fwd20 +1.78% 低于基线 2.28%，T+1~T+3 近随机。
 * alpha 来自价格位置（pos60 低位）而非评分，故本节点只输出分数 + 位置供「技指」页参考。
 */
class TechSignalScoreNode(
    private val sourceNode: String = "n_pool",
    private val topN: Int = 50,
    private val minScore: Int = 0
) : BaseNode<Any, JSONObject>("tech_signal_score", "技术指标多信号打分(6x20)", NodeType.FACTOR_COMPUTE) {

    companion object {
        private const val TAG = "TechSignalScoreNode"
        private const val WINDOW = 120          // 打分窗口（与回测 window 一致）
        private const val MIN_BARS = 40
        private const val MAX_SCAN = 600        // 单轮最多扫多少只（控制耗时）
    }

    override suspend fun execute(context: PipelineContext, input: Any): JSONObject {
        val (codes, names) = extractCodes(context, input)
        val scan = codes.take(MAX_SCAN)
        val rows = ArrayList<JSONObject>(scan.size)
        var nFail = 0

        for (code in scan) {
            val bars = readBars(context, code)
            if (bars.size < MIN_BARS) { nFail++; continue }
            val ev = TechSignalEngine.evaluate(bars, TechSignalEngine.Sig.values().toSet()) ?: run {
                nFail++; null
            } ?: continue
            if (ev.total < minScore) continue

            val tail = bars.takeLast(60)
            val hi = tail.maxOfOrNull { it.high } ?: 0.0
            val lo = tail.minOfOrNull { it.low } ?: 0.0
            val pos60 = if (hi > lo) ((tail.last().close - lo) / (hi - lo)) else 0.5

            val sigs = JSONArray()
            ev.evals.forEach { if (it.enabled && it.bullish) sigs.put(it.sig.key) }

            rows.add(
                JSONObject()
                    .put("code", code)
                    .put("name", names[code] ?: code)
                    .put("total", ev.total)
                    .put("hit", ev.hitCount)
                    .put("enabled", ev.enabledCount)
                    .put("pos60", Math.round(pos60 * 1000.0) / 1000.0)
                    .put("sigs", sigs)
            )
        }

        rows.sortWith(compareByDescending<JSONObject> { it.optInt("total") }
            .thenBy { it.optDouble("pos60", 0.5) })
        val picked = if (topN > 0) rows.take(topN) else rows
        val arr = JSONArray()
        picked.forEach { arr.put(it) }

        val out = JSONObject()
            .put("as_of", context.tradeDate ?: "")
            .put("n", arr.length())
            .put("n_scanned", scan.size)
            .put("n_fail", nFail)
            .put("rows", arr)
            .put("note", "仅展示，不产生订单（统计手册 §17）")
        context.stageOutputs[nodeId] = out
        return out
    }

    private suspend fun readBars(context: PipelineContext, code: String): List<TechSignalEngine.TechBar> {
        if (code.length != 6 || !code.all { it.isDigit() }) return emptyList()
        val snaps: List<DailySnapshotEntity> = try {
            StockDatabase.getInstance(context.androidContext)
                .dailySnapshotDao().getByCode(code, WINDOW).sortedBy { it.date }
        } catch (e: Exception) {
            Log.w(TAG, "读取行情失败 $code: ${e.message}")
            return emptyList()
        }
        return snaps.map {
            TechSignalEngine.TechBar(
                date = it.date,
                open = it.open.toDouble(),
                high = it.high.toDouble(),
                low = it.low.toDouble(),
                close = it.close.toDouble(),
                volume = it.volume.toDouble()
            )
        }
    }

    private fun extractCodes(context: PipelineContext, input: Any): Pair<List<String>, Map<String, String>> {
        val names = HashMap<String, String>()
        val pool = (input as? StockPool)
            ?: (if (sourceNode.isNotBlank()) context.stageOutputs[sourceNode] as? StockPool else null)
        if (pool != null) {
            pool.stocks.forEach { s -> s.code?.let { c -> names[c] = s.name ?: c } }
            return pool.stocks.mapNotNull { it.code }.distinct() to names
        }
        val jo = (input as? JSONObject)
            ?: (if (sourceNode.isNotBlank()) context.stageOutputs[sourceNode] as? JSONObject else null)
        if (jo != null) {
            val rows = jo.optJSONArray("rows")
            if (rows != null) {
                val list = ArrayList<String>()
                for (i in 0 until rows.length()) {
                    val o = rows.optJSONObject(i) ?: continue
                    val c = o.optString("code", "")
                    if (c.isNotBlank()) {
                        list.add(c)
                        names[c] = o.optString("name", c)
                    }
                }
                return list.distinct() to names
            }
            val cs = jo.optJSONArray("codes")
            if (cs != null) {
                val list = ArrayList<String>()
                for (i in 0 until cs.length()) list.add(cs.optString(i))
                return list.distinct() to names
            }
        }
        return emptyList<String>() to names
    }
}
