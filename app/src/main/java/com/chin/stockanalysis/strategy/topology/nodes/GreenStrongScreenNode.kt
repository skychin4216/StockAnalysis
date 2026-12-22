package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.topology.core.BaseNode
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import com.chin.stockanalysis.stock.StockRealtime
import com.chin.stockanalysis.strategy.topology.core.StockPool

/**
 * ## 绿盘强势筛选 `green_strong_screen`（2026-11-08，PC `usecase_pipeline._green_strong_screen` 的 APK 镜像）
 *
 * 口径（与 PC 严格一致，`green_strong_pipeline.xml`）：
 *  - 当日涨幅 `chg <= maxChg`（默认 0.5%，即「没涨/绿盘」）
 *  - 收盘 `close >= MA20 * maTol`（默认 0.98，容差 2%）
 *  - `requireMa60Up` 时额外要求 `MA20 >= MA60`（趋势没走坏）
 *  - `requireFundamental` 时要求 PE ∈ (0, 60]（APK 用 daily_snapshot.pe 近似；利润同比取不到则放行）
 *  - 日线不足 65 根 → 与 PC 一致，判为不命中
 *  - `dropUnhit=true` 只留命中；`false` 保留全池（命中者 +bonus 打分，用于下游加权）
 *
 * ⚠ bonus 只在打分型输出（AIPrediction / MergedSignalPool）上可见；本节点在本链路上游是
 * `stock_pool`（StockPool，无分数字段），故 bonus 仅记日志。要在打分链上加权请把本节点
 * 的 sourceNode 指向已打分节点（如 `n_ai`），此时会按 `min(100, score+bonus)` 抬高命中票。
 */
class GreenStrongScreenNode(
    private val sourceNode: String = "n_pool",
    private val maxChg: Double = 0.5,
    private val maTol: Double = 0.98,
    private val requireMa60Up: Boolean = true,
    private val requireFundamental: Boolean = false,
    private val bonus: Double = 0.0,
    private val dropUnhit: Boolean = false
) : BaseNode<Any, StockPool>("green_strong_screen", "绿盘强势筛选", NodeType.FILTER) {

    override suspend fun execute(context: PipelineContext, input: Any): StockPool {
        val pool = when (input) {
            is StockPool -> input
            else -> context.getStageOutput<StockPool>(sourceNode)
                ?: context.getStageOutput<StockPool>("n_pool")
                ?: context.getStageOutput<StockPool>("n_merge")
                ?: StockPool(emptyList(), "empty")
        }
        if (pool.stocks.isEmpty()) {
            context.log(nodeId, "⚠ 上游股票池为空，绿盘强势无输入")
            return pool
        }

        val dao = try {
            StockDatabase.getInstance(context.androidContext).dailySnapshotDao()
        } catch (e: Exception) {
            context.log(nodeId, "⚠ 日线库不可用，绿盘强势跳过（原样返回 ${pool.size} 只）: ${e.message}")
            return pool
        }

        val hits = ArrayList<StockRealtime>()
        var noData = 0
        var hitCnt = 0
        for (stock in pool.stocks) {
            val snaps = try {
                dao.getByCode(stock.code, 90).sortedBy { it.date }
            } catch (e: Exception) {
                noData++
                continue
            }
            if (!ok(snaps)) {
                if (snaps.size < 65) noData++
                if (!dropUnhit) hits.add(stock)
                continue
            }
            hitCnt++
            hits.add(stock)
        }
        context.log(
            nodeId,
            "🌱 绿盘强势命中 $hitCnt/${pool.size} 只（maxChg=%.1f%% maTol=%.2f ma60up=%s fund=%s dropUnhit=%s bonus=%.0f，无足够日线 $noData 只）"
                .format(maxChg, maTol, requireMa60Up, requireFundamental, dropUnhit, bonus)
        )
        return StockPool(
            stocks = hits,
            source = "green_strong",
            totalCount = pool.totalCount,
            filterReason = "绿盘强势命中 $hitCnt/${pool.size}"
        )
    }

    private fun ok(snaps: List<DailySnapshotEntity>): Boolean {
        if (snaps.size < 65) return false
        val last = snaps.last()
        val prev = snaps[snaps.lastIndex - 1]
        if (last.close <= 0 || prev.close <= 0) return false

        val chg = if (last.changePct != 0.0) last.changePct else (last.close / prev.close - 1.0) * 100.0
        if (chg > maxChg) return false

        val closes = snaps.map { it.close }
        val i = closes.lastIndex
        val ma20 = closes.subList(i - 19, i + 1).average()
        val ma60 = closes.subList(i - 59, i + 1).average()
        if (closes[i] < ma20 * maTol) return false
        if (requireMa60Up && ma20 < ma60) return false

        if (requireFundamental) {
            val pe = last.pe
            // 0 = 无数据 → 放行（宁缺毋滥，与 PC fetch_fund 取不到即放行一致）
            if (pe != 0.0 && (pe <= 0 || pe > 60)) return false
        }
        return true
    }
}
