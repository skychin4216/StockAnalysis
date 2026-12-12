package com.chin.stockanalysis.strategy.topology.nodes

import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.topology.core.*

/**
 * ## 四指数起点归一化偏离检测（2026-09-29 新增）
 *
 * 与 Python 端 `usecase_pipeline._index_deviation` 同构（参数全部在 pipeline XML，双端同源）。
 *
 * 计算 上证 / 深证 / 创业板 / 科创50 各自从起点归一化到 100，比较科技指数（科创50/创业板）
 * 相对上证 的累计偏离：
 *   · 科创50 累计跑赢上证过多（> thrHot）  → 科技过热 → REDUCE 降/清仓科技
 *   · 科创50 累计跑输上证过多（< thrCold） → 科技超跌 → ADD 加仓科技
 *   · 中间                                → NEUTRAL
 * 同时给近 slopeDays 日 divergence 斜率，判断是否正在加速偏离（变盘前兆）。
 *
 * 输出 [IndexDeviationResult]，存入 stageOutputs[nodeId]，并额外写 "n_idx_dev" 兼容下游。
 *
 * ⚠️ APK 本地若缺指数日K（指数未入库）→ 优雅降级返回 NEUTRAL，**不阻塞主链**。
 */
class IndexDeviationNode(
    private val base: String = "sh000001",
    private val tech: String = "sh000688,sz399006",
    private val thrHot: Double = 10.0,
    private val thrCold: Double = -8.0,
    private val slopeDays: Int = 20
) : BaseNode<Any, IndexDeviationNode.IndexDeviationResult>(
    "index_deviation", "指数偏离检测", NodeType.FACTOR_COMPUTE
) {

    companion object {
        private const val TAG = "IndexDeviation"
        private const val MAX_BARS = 5000
    }

    /** 单个科技指数相对基准的偏离 */
    data class PairDev(
        val name: String = "",
        val dev: Double = 0.0,        // 累计偏离（百分点，起点均为100）
        val rel: Double = 0.0,        // 相对偏离%
        val slope20: Double = 0.0,    // 近 slopeDays 日偏离变化（正=扩大/负=收敛）
        val signal: String = "NEUTRAL" // REDUCE / ADD / NEUTRAL
    )

    data class IndexDeviationResult(
        val base: String = "",
        val baseName: String = "",
        val asof: String = "",
        val techSignal: String = "NEUTRAL",   // 主信号（科创50 优先，其次创业板）
        val pairs: Map<String, PairDev> = emptyMap(),
        val text: String = ""
    )

    override suspend fun execute(context: PipelineContext, input: Any): IndexDeviationResult {
        return try {
            val dao = StockDatabase.getInstance(context.androidContext).dailySnapshotDao()
            val techCodes = tech.split(",").map { it.trim() }.filter { it.isNotEmpty() }
            val series = mutableMapOf<String, Map<String, Double>>()
            for (code in listOf(base) + techCodes) {
                val snaps = dao.getByCode(code, MAX_BARS).sortedBy { it.date }
                if (snaps.isEmpty()) continue
                series[code] = snaps.associate { it.date to it.close }
            }
            val baseMap = series[base]
            if (baseMap == null || baseMap.size < 20) {
                val r = IndexDeviationResult(text = "指数数据不足，跳过（本地缺 $base 日K）")
                context.log(nodeId, "📐 $nodeName: ${r.text}")
                return r
            }

            // 对齐日期（取全部指数的交集）
            var common: Set<String> = baseMap.keys
            for (code in techCodes) {
                val m = series[code] ?: continue
                common = common.intersect(m.keys)
            }
            val dates = common.sorted()
            if (dates.size < 20) {
                val r = IndexDeviationResult(text = "指数对齐日期不足(${dates.size})，跳过")
                context.log(nodeId, "📐 $nodeName: ${r.text}")
                return r
            }

            fun norm(code: String): List<Double>? {
                val m = series[code] ?: return null
                val c0 = m[dates.first()] ?: return null
                if (c0 <= 0.0) return null
                return dates.map { (m[it] ?: 0.0) / c0 * 100.0 }
            }
            val bn = norm(base) ?: return IndexDeviationResult(text = "基准归一化失败，跳过")

            val pairs = mutableMapOf<String, PairDev>()
            for (code in techCodes) {
                val tn = norm(code) ?: continue
                val dev = tn.last() - bn.last()
                val rel = if (bn.last() > 0) (tn.last() / bn.last() - 1.0) * 100.0 else 0.0
                val slope = if (dates.size > slopeDays) {
                    val i0 = dates.size - 1 - slopeDays
                    (tn.last() - bn.last()) - (tn[i0] - bn[i0])
                } else 0.0
                val signal = when {
                    dev > thrHot -> "REDUCE"
                    dev < thrCold -> "ADD"
                    else -> "NEUTRAL"
                }
                pairs[code] = PairDev(name = code, dev = dev, rel = rel, slope20 = slope, signal = signal)
            }
            val primary = pairs["sh000688"] ?: pairs["sz399006"]
            val techSignal = primary?.signal ?: "NEUTRAL"
            val text = "四指数归一化偏离：" + pairs.values.joinToString("；") { p ->
                "%s %+.1f%%(斜率%+.1f)→%s".format(
                    p.name, p.dev, p.slope20,
                    when (p.signal) {
                        "REDUCE" -> "降仓科技"
                        "ADD" -> "加仓科技"
                        else -> "中性"
                    }
                )
            }
            val r = IndexDeviationResult(
                base = base, baseName = base, asof = dates.last(),
                techSignal = techSignal, pairs = pairs, text = text
            )
            context.log(nodeId, "📐 指数偏离 $techSignal：$text")
            context.setStageOutput("n_idx_dev", r)   // 兼容下游按固定 key 读取
            r
        } catch (e: Exception) {
            Log.e(TAG, "指数偏离异常: ${e.message}", e)
            context.log(nodeId, "⚠ $nodeName: 异常(${e.message})")
            IndexDeviationResult(text = "异常: ${e.message}")
        }
    }
}
