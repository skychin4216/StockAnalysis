package com.chin.stockanalysis.strategy.trade.trading

/**
 * 实盘通道（占位，2026-10-31）。
 *
 * 真实交易**只在 PC 侧 `core/trading/`** 实现（券商 API 需要本机客户端 + 账户授权，
 * 手机端拿不到券商会话）。APK 端保留本类只为：
 * 1. 让 [TradeMode.LIVE] 有确定行为（**明确拒单**，而不是假装成交）；
 * 2. 未来若走「手机 → 云端 → PC 券商」的转发链路，只需替换本类实现。
 *
 * 拒单文案会带 `NOT_READY`，调用方可据此提示用户「去 PC 端执行」。
 */
class LiveTradingGateway(
    private val note: String = "实盘通道未接入：真实报单请在 PC 端执行（core/trading，需券商授权）"
) : TradingGateway {

    override val name: String = "live"
    override val mode: TradeMode = TradeMode.LIVE

    override suspend fun submit(orders: List<TradeOrder>, reason: String): List<TradeFill> =
        orders.map {
            TradeFill(
                code = it.code, side = it.side, qty = it.qty,
                status = "rejected", error = "NOT_READY: $note",
                reason = reason.ifBlank { it.reason }, ts = System.currentTimeMillis()
            )
        }

    override suspend fun cancel(orderRef: String): TradeFill = TradeFill(
        code = "", side = "cancel", qty = 0, status = "rejected",
        error = "NOT_READY: $note", orderRef = orderRef, ts = System.currentTimeMillis()
    )

    override suspend fun positions(): List<TradePosition> = emptyList()

    override suspend fun account(): TradeAccount = TradeAccount(gateway = name)

    override fun describe(): Map<String, Any> = mapOf(
        "name" to name, "mode" to mode.name, "label" to mode.label,
        "ready" to false, "note" to note
    )
}
