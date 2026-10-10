package com.chin.stockanalysis.strategy.topology.nodes

import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.models.StrategySignal
import com.chin.stockanalysis.strategy.topology.core.*

/**
 * ## 反转形态加分节点 (ReversalPickNode)
 *
 * 接在「跌后反弹加分」(n_bounce) 之后，检测个股近期是否出现三类短线反转形态，
 * 命中即对候选信号加分，使「短线」也能选出这类反转票：
 *   1. 急跌拉高：快速杀跌（近 12 日内较 3 日前低点回撤 ≥8%）后迅速拉回（较低点反弹 ≥5%）的 V 形反转
 *   2. 连8跌+缩量：连续 ≥8 日下跌，且末日缩量（量比 < 0.85）
 *   3. 连9跌：连续 ≥9 日下跌
 *
 * ### 位置
 * 所有 short_term 三态 pipeline：n_bounce → **n_reversal** → n_strict
 *
 * 2026-10-10 新增（ usecase 删除后，反转选股策略并入短线）
 */
class ReversalPickNode : BaseNode<Any, MergedSignalPool>("reversal_pick", "反转形态加分", NodeType.ENRICHMENT) {

    companion object {
        private const val TAG = "ReversalPickNode"
        private const val BONUS = 15
        private const val NEED = 20
    }

    override suspend fun execute(context: PipelineContext, input: Any): MergedSignalPool {
        val pool: MergedSignalPool = when (input) {
            is MergedSignalPool -> input
            else -> {
                context.log(nodeId, "$nodeName: 输入非 MergedSignalPool，跳过")
                return MergedSignalPool(emptyMap(), emptyMap(), emptyList())
            }
        }

        if (pool.boostedSignals.isEmpty()) return pool

        return try {
            val db = StockDatabase.getInstance(context.androidContext)
            val dao = db.dailySnapshotDao()

            val boosted = pool.boostedSignals.map { signal ->
                val snaps = dao.getByCode(signal.stockCode, NEED).reversed() // 升序（最旧在前）
                val (hit, tag) = detect(snaps)
                if (hit) {
                    signal.copy(
                        signalStrength = (signal.signalStrength + BONUS).coerceAtMost(100),
                        details = signal.details + ("reversal_pick" to tag)
                    )
                } else {
                    signal
                }
            }.sortedByDescending { it.signalStrength }

            val hitCount = boosted.count { it.details.containsKey("reversal_pick") }
            context.log(nodeId, "✅ $nodeName: $hitCount/${pool.boostedSignals.size} 只命中反转形态，加分 +$BONUS")
            context.recordStockFlow(nodeId, nodeName, pool.boostedSignals.size, boosted.size, 0)

            MergedSignalPool(pool.stockHits, pool.stockNames, boosted)
        } catch (e: Exception) {
            Log.e(TAG, "反转加分异常: ${e.message}", e)
            context.log(nodeId, "⚠ $nodeName: 异常(${e.message})，原样通过")
            pool
        }
    }

    /**
     * 检测三类反转形态。snaps 按日期升序（最旧在前），至少需要 10 条。
     * 返回 (是否命中, 命中形态标签)。
     */
    private fun detect(snaps: List<DailySnapshotEntity>): Pair<Boolean, String> {
        if (snaps.size < 10) return false to ""
        val closes = snaps.map { it.close }
        val vols = snaps.map { it.volume.toDouble() }

        // 末段连续下跌计数
        var down = 0
        for (i in closes.lastIndex downTo 1) {
            if (closes[i] < closes[i - 1]) down++ else break
        }

        // 连8跌 + 末日缩量
        if (down >= 8) {
            val prev5 = vols.takeLast(6).dropLast(1)
            val ma5 = if (prev5.isNotEmpty()) prev5.average() else 1.0
            val vr = if (ma5 > 0) vols.last() / ma5 else 1.0
            if (vr < 0.85) return true to "连${down}跌+缩量"
        }

        // 连9跌
        if (down >= 9) return true to "连${down}跌"

        // 急跌拉高：近 12 日窗口内，较 3 日前低点回撤 ≥8% 且较该低点反弹 ≥5%
        val w = closes.takeLast(12)
        val lowVal = w.minOrNull() ?: return false to ""
        val lowIdx = w.indexOf(lowVal)
        if (lowIdx >= 3) {
            val dropPct = (w[lowIdx] / w[lowIdx - 3] - 1.0) * 100.0
            val rebPct = (w.last() / w[lowIdx] - 1.0) * 100.0
            if (dropPct <= -8.0 && rebPct >= 5.0) return true to "急跌拉高"
        }

        return false to ""
    }
}
