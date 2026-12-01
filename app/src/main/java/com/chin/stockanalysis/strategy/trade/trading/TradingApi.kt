package com.chin.stockanalysis.strategy.trade.trading

import android.content.Context
import com.chin.stockanalysis.stock.database.GlobalMarketCollector
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File

/**
 * 交易接口门面（APK 侧，2026-10-31）。
 *
 * 与 PC 的 `smalltools/trading_api.py` 对称：
 *
 * | mode | APK 实现 | 撮合 |
 * |---|---|---|
 * | [TradeMode.VIRTUAL] | [PaperTradingGateway] + 腾讯实时行情 | 涨跌停/T+1/费用/滑点 |
 * | [TradeMode.PAPER] | [PaperTradingGateway]（独立账本，无行情源 → 限价单挂 pending） | 只记账 |
 * | [TradeMode.LIVE] | [LiveTradingGateway] | 明确拒单（真实交易在 PC/core） |
 *
 * 用法（持仓页做T / 选股页自由买卖都走这里）：
 * ```kotlin
 * val gw = TradingApi.get(ctx, TradeMode.VIRTUAL)
 * val fills = gw.submit(listOf(TradeOrder("600141", "buy", 1000, price = 30.0)))
 * ```
 *
 * 账户隔离：虚拟盘与记账盘各自一个 state 文件，互不影响。
 * 成交后由 [PositionSync] **自动**回写 Room `real_positions`（用户 2026-10-31 口径：
 * 不设开关，全自动更新），不再需要页面显式调用。
 */
object TradingApi {

    const val FILE_VIRTUAL = "trade_state_virtual.json"
    const val FILE_PAPER = "trade_state_paper.json"

    /**
     * 每个账户初始资金（2026-11-27 用户定稿）。
     * 原 20 万 → 5 万：与 PC `auto_trader.VIRTUAL_CAPITAL=50000` 口径对齐，
     * 配合 AutoTradeExecutor 的 6 层仓上限(3 万) + 最多 3 只 + 单票 20% 上限。
     * 只影响新建账户（已有 state 文件保留其 cash，不会凭空增减真金白银）。
     */
    const val INITIAL_CASH = 50_000.0

    fun get(ctx: Context, mode: TradeMode = TradeMode.VIRTUAL): TradingGateway = when (mode) {
        TradeMode.VIRTUAL -> PaperTradingGateway(
            stateFile = File(ctx.filesDir, FILE_VIRTUAL),
            initialCash = INITIAL_CASH,
            quoteProvider = RealtimeQuoteProvider
        )
        TradeMode.PAPER -> PaperTradingGateway(
            stateFile = File(ctx.filesDir, FILE_PAPER),
            initialCash = INITIAL_CASH
        )
        TradeMode.LIVE -> LiveTradingGateway()
    }

    /** 全部模式的就绪状态（设置/自检页用）。 */
    fun describe(ctx: Context): Map<String, Map<String, Any>> =
        TradeMode.values().associate { it.name to get(ctx, it).describe() }

    /**
     * 行情提供者：**只用实时源**（腾讯 qt.gtimg）。
     *
     * 2026-10-31 用户明确口径：「无源也不能落缓存，一定要用实时数据」。
     * 因此这里**故意不写任何"取不到就回落到 daily_snapshot 昨收"的分支** ——
     * 拿不到实时价 [quote] 返回 null，虚拟盘按"无行情 → 拒单"处理，
     * 而不是用一个陈旧的收盘价假装成交（宁可不成交，也不产生假成交与假持仓）。
     *
     * 昨收由实时涨跌幅反推：prevClose = price / (1 + pct/100)，
     * 避免再读一次日线表（那同样是缓存）。
     */
    object RealtimeQuoteProvider : TradeQuoteProvider {
        override suspend fun quote(code: String): TradeQuote? = withContext(Dispatchers.IO) {
            try {
                val full = PositionSync.full(code)
                val map = GlobalMarketCollector.fetchAQuotes(listOf(full))
                val q = map[full] ?: map[PositionSync.bare(code)] ?: return@withContext null
                val price = q.price ?: return@withContext null
                if (price <= 0) return@withContext null
                val pct = q.pct ?: 0.0
                val ratio = 1.0 + pct / 100.0
                val prev = if (ratio > 0.5) price / ratio else price
                TradeQuote(code = full, name = q.name, price = price, prevClose = prev)
            } catch (e: Exception) {
                null
            }
        }
    }
}
