package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.topology.core.BaseNode
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext

/**
 * ## 涨停/跌停密度 + 变盘信号（2026-09-28 新增）
 *
 * 与 Python 端 `usecase_pipeline._limit_stats_node` / `smalltools/_limit_stats.py` 同构：
 * 用 Room `daily_snapshot` 对 `tradeDate` 当日算涨停/跌停占比，产出 regime / bias / adjust。
 *
 * 变盘 bias 由 `smalltools/_limit_stats.py --sweep` 分档回测（4555 交易日）得出：
 *   · panic(跌停密集)    → 未来大盘反弹概率高（fwd5 中位最高 +1.70%）→ buy_dip（低吸/超跌反弹、放松）
 *   · euphoria(涨停密集) → 回测显示动量延续（fwd5 中位仍为正、极端档 +2.47%）→ 中性，不逆向减仓
 *   → 故为**非对称主动**：只在恐慌侧参与，过热侧仅标注不干预（已证伪「过热减仓」）。
 *
 * 写入 `PipelineContext.stageOutputs["limit_stats"]`（Map），所有下游节点 / usecase 可读。
 * 同时由 `UseCaseLoader.run()` 在每条 usecase 启动时 eager 注入，保证「每一个 *.xml 都吃到」。
 */
class LimitStatsNode : BaseNode<Any, Map<String, Any?>>(
    "limit_stats", "涨停/跌停密度变盘信号", NodeType.FACTOR_COMPUTE
) {

    override suspend fun execute(context: PipelineContext, input: Any): Map<String, Any?> {
        val signal = try {
            compute(context)
        } catch (e: Exception) {
            context.log(nodeId, "变盘信号计算失败: ${e.message}")
            null
        }
        if (signal != null && signal.isNotEmpty()) {
            context.setStageOutput("limit_stats", signal)
        }
        @Suppress("UNCHECKED_CAST")
        return signal ?: emptyMap<String, Any?>()
    }

    private suspend fun compute(context: PipelineContext): Map<String, Any?> {
        val db = StockDatabase.getInstance(context.androidContext)
        val snaps = db.dailySnapshotDao().getByDate(context.tradeDate)
        var up = 0
        var dn = 0
        var n = 0
        for (s in snaps) {
            val code = s.code
            // 指数不计入个股涨跌停（与 Python limit_of 跳过 sh000/sz399 一致）
            if (code.startsWith("sh000") || code.startsWith("sz399")) continue
            val chg = s.changePct
            n++
            // 板块涨跌停限价：主板 ±10%，创业板(sz30)/科创板(688) ±20%
            val lim = if (code.startsWith("sz30") || code.contains("688")) 0.20 else 0.10
            if (chg >= lim * 98.0) up++
            else if (chg <= -lim * 98.0) dn++
        }
        if (n == 0) return emptyMap()
        val upPct = up * 100.0 / n
        val dnPct = dn * 100.0 / n
        val (regime, bias, adjust) = when {
            dnPct >= 4.0 -> Triple(
                "panic", "buy_dip",
                mapOf(
                    "bounce_boost" to 1.08, "momentum_penalty" to 1.0,
                    "stop_relax" to true, "max_hold_mult" to 1.0, "score_bias" to 0.03,
                    "note" to "恐慌跌停密集→未来反弹概率高，偏向低吸/超跌反弹，放松止损"
                )
            )
            upPct >= 4.0 -> Triple(
                "euphoria", "euphoria",
                mapOf(
                    "note" to "涨停亢奋→动量延续，不逆向减仓，保持中性"
                )
            )
            else -> Triple("normal", "neutral", emptyMap<String, Any?>())
        }
        return mapOf(
            "date" to context.tradeDate,
            "up" to up, "dn" to dn, "n" to n,
            "up_pct" to round2(upPct), "dn_pct" to round2(dnPct),
            "regime" to regime, "bias" to bias, "adjust" to adjust
        )
    }

    private fun round2(v: Double): Double = kotlin.math.round(v * 100) / 100
}
