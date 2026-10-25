package com.chin.stockanalysis.agent.router

import android.content.Context
import com.chin.stockanalysis.agent.stock.StockPickingAgent
import com.chin.stockanalysis.agent.stock.StockPickingResult
import com.chin.stockanalysis.agent.stock.StockRecommendation
import com.chin.stockanalysis.config.FeatureFlagManager
import com.chin.stockanalysis.strategy.StrategyEngineHolder
import com.chin.stockanalysis.strategy.HoldingPeriod
import com.chin.stockanalysis.strategy.topology.xml.DagTradeExecutor
import com.chin.stockanalysis.stock.database.StockDatabase

/**
 * ## 选股路由层
 *
 * Legacy: DagTradeExecutor (mid_term pipeline) → 从 DB 读取订单转为推荐
 * Agent: StockPickingAgent.pickStocks()
 */
interface StockPickingService {
    suspend fun pickStocks(
        context: Context,
        date: String? = null,
        onlyMainBoard: Boolean = true,
        maxResults: Int = 10,
        onProgress: ((String) -> Unit)? = null
    ): StockPickingResult
}

/** Agent 实现 */
class AgentStockPickingService : StockPickingService {
    override suspend fun pickStocks(
        context: Context,
        date: String?,
        onlyMainBoard: Boolean,
        maxResults: Int,
        onProgress: ((String) -> Unit)?
    ): StockPickingResult {
        val agent = StockPickingAgent(context)
        return agent.pickStocks(date, onlyMainBoard, maxResults, onProgress)
    }
}

/** 路由工厂（统一 Agent） */
object StockPickingRouter {
    fun getService(): StockPickingService = AgentStockPickingService()
}
