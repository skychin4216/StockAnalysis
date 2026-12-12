package com.chin.stockanalysis.strategy.trade.trading

/**
 * 统一交易模型（2026-10-31）。
 *
 * 口径与 PC 侧 `smalltools/securities/models.py` **一一对应**（跨端契约）：
 * - 价格 = 元；金额 = 元；数量 = 股；比例 = 百分数；时间 = 毫秒/秒时间戳按字段注明
 * - `Order.validate()` 的报错文案与 Python 版一致，便于两端日志对读
 */

/** 交易模式：虚拟盘 / 纯记账 / 实盘。 */
enum class TradeMode(val label: String) {
    VIRTUAL("虚拟盘"),
    PAPER("记账盘"),
    LIVE("实盘")
}

/** 下单请求。 */
data class TradeOrder(
    val code: String,
    val side: String,                 // buy / sell
    val qty: Int,
    val price: Double = 0.0,          // 限价；0 或 orderType=market 时按市价
    val orderType: String = "limit",  // limit / market
    val reason: String = ""
) {
    /** 返回错误信息；null = 合法。 */
    fun validate(): String? = when {
        side != "buy" && side != "sell" -> "side 必须是 buy/sell"
        qty <= 0 -> "qty 必须 > 0"
        orderType == "limit" && price <= 0 -> "限价单必须给 price"
        code.isBlank() -> "code 不能为空"
        else -> null
    }
}

/** 成交 / 拒单回执（与入参一一对应）。 */
data class TradeFill(
    val code: String,
    val side: String,
    val qty: Int,
    val price: Double = 0.0,
    val amount: Double = 0.0,
    val fee: Double = 0.0,
    val status: String = "filled",    // filled / pending / rejected / cancelled
    val error: String = "",
    val orderRef: String = "",
    val reason: String = "",
    val ts: Long = 0L
) {
    val rejected: Boolean get() = status == "rejected"
}

/** 持仓。 */
data class TradePosition(
    val code: String,
    val name: String = "",
    val qty: Int = 0,
    val available: Int = 0,           // 可卖（T+1：当日买入不增加）
    val avgCost: Double = 0.0,
    val last: Double = 0.0
) {
    val marketValue: Double get() = last * qty
    val pnl: Double get() = marketValue - avgCost * qty
    val pnlPct: Double get() = if (avgCost > 0 && qty > 0) {
        (last / avgCost - 1) * 100
    } else 0.0
}

/** 账户资金。 */
data class TradeAccount(
    val cash: Double = 0.0,
    val frozen: Double = 0.0,
    val marketValue: Double = 0.0,
    val total: Double = 0.0,
    val pnl: Double = 0.0,
    val gateway: String = ""
)

/** 撮合用的行情快照。 */
data class TradeQuote(
    val code: String,
    val name: String = "",
    val price: Double = 0.0,
    val prevClose: Double = 0.0
) {
    val valid: Boolean get() = price > 0 && prevClose > 0

    fun limitUp(ratio: Double = 0.10): Double = round2(prevClose * (1 + ratio))
    fun limitDown(ratio: Double = 0.10): Double = round2(prevClose * (1 - ratio))

    private fun round2(v: Double): Double = Math.round(v * 100) / 100.0
}

/** 行情提供者（虚拟盘撮合用；实盘不用它）。 */
interface TradeQuoteProvider {
    suspend fun quote(code: String): TradeQuote?
}

/** 涨跌停比例：科创 688/689、创业 300/301 = 20%；北交所 8xx/4xx = 30%；其余 10%。 */
fun boardLimitRatio(code: String): Double {
    val c = code.filter { it.isDigit() }
    return when {
        c.startsWith("688") || c.startsWith("689") -> 0.20
        c.startsWith("300") || c.startsWith("301") -> 0.20
        c.length == 6 && (c.startsWith("8") || c.startsWith("4")) -> 0.30
        else -> 0.10
    }
}
