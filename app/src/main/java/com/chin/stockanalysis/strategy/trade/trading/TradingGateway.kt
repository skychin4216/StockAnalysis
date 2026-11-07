package com.chin.stockanalysis.strategy.trade.trading

/**
 * 通用交易接口（2026-10-31 用户需求）。
 *
 * 目的：让「持仓页继续做T」「选股页自由买卖」这类调用方**只依赖本接口**，
 * 底层是虚拟盘还是券商实盘，靠 [TradeMode] 切换，调用代码不变。
 *
 * ```kotlin
 * val gw = TradingApi.get(ctx, TradeMode.VIRTUAL)
 * val fills = gw.submit(listOf(TradeOrder("600141", "buy", 1000, 30.0)))
 * gw.positions(); gw.account()
 * ```
 *
 * 与 PC 侧 `smalltools/trading_api.py` 的 `TradeChannel` 契约对齐：
 * submit / cancel / positions / account + describe()。
 */
interface TradingGateway {

    /** 通道名（virtual / paper / live）。 */
    val name: String

    val mode: TradeMode

    /** 提交订单，返回**与入参一一对应**的回执（拒单也要占位）。 */
    suspend fun submit(orders: List<TradeOrder>, reason: String = ""): List<TradeFill>

    /** 撤单（虚拟盘用 orderRef；实盘需券商支持）。 */
    suspend fun cancel(orderRef: String): TradeFill =
        throw UnsupportedOperationException("$name 不支持撤单")

    suspend fun positions(): List<TradePosition>

    suspend fun account(): TradeAccount

    /** 能力与就绪状态（设置页 / 自检用）。 */
    fun describe(): Map<String, Any> = mapOf(
        "name" to name,
        "mode" to mode.name,
        "label" to mode.label
    )
}
