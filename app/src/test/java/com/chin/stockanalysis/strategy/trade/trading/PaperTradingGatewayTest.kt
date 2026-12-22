package com.chin.stockanalysis.strategy.trade.trading

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * 虚拟盘通道单测（2026-10-31）。
 *
 * 覆盖与 PC `_trading_selftest.py` 同一批用例：成交 / T+1 / 涨跌停 / 限价 / 资金 / 持久化。
 * 运行：`gradlew :app:testDebugUnitTest --tests "*PaperTradingGatewayTest*"`
 */
class PaperTradingGatewayTest {

    private val code = "600141"

    /** 可控行情源。 */
    private class FixedQuote(var q: TradeQuote) : TradeQuoteProvider {
        override suspend fun quote(code: String): TradeQuote? = q
    }

    private fun newGw(
        file: File,
        qp: TradeQuoteProvider,
        day: () -> String,
        cash: Double = 100_000.0
    ) = PaperTradingGateway(
        stateFile = file, initialCash = cash, quoteProvider = qp, clock = day
    )

    private fun tmp(): File = File.createTempFile("trade_state_", ".json").also {
        it.delete()   // 让 gateway 走「空状态」分支
    }

    @Test
    fun buy_then_t_plus_1_blocks_sell() = runBlocking {
        val f = tmp()
        var day = "2026-10-31"
        val qp = FixedQuote(TradeQuote(code, "兴发集团", price = 30.0, prevClose = 29.5))
        val gw = newGw(f, qp, { day })

        val buy = gw.submit(listOf(TradeOrder(code, "buy", 1000, 30.0)))[0]
        assertEquals("filled (${buy.error})", "filled", buy.status)
        assertEquals(30.0, buy.price, 1e-6)
        assertTrue("买入应有费用", buy.fee > 0)

        val pos = gw.positions().first { it.code == code }
        assertEquals(1000, pos.qty)
        assertEquals("T+1：当日买入不可卖", 0, pos.available)

        val sellSameDay = gw.submit(listOf(TradeOrder(code, "sell", 1000, 30.0)))[0]
        assertEquals("rejected", sellSameDay.status)
        assertTrue("应提示 T+1", sellSameDay.error.contains("T+1"))

        // 隔日：可卖解禁（卖出限价必须 ≤ 现价才成交 → 行情同步涨到 31.0）
        day = "2026-11-03"
        qp.q = TradeQuote(code, "兴发集团", price = 31.0, prevClose = 29.5)
        val before = gw.account().cash
        val sell = gw.submit(listOf(TradeOrder(code, "sell", 1000, 31.0)))[0]
        assertEquals("filled", sell.status)
        assertTrue("卖出应计费", sell.fee > 0)
        assertTrue("卖出后现金增加", gw.account().cash > before)
        assertTrue("清仓后无持仓", gw.positions().isEmpty())
    }

    @Test
    fun limit_up_blocks_buy_and_limit_down_blocks_sell() = runBlocking {
        val f = tmp()
        var day = "2026-10-31"
        val qp = FixedQuote(TradeQuote(code, "兴发集团", price = 30.0, prevClose = 29.5))
        val gw = newGw(f, qp, { day })
        gw.submit(listOf(TradeOrder(code, "buy", 1000, 30.0)))

        // 涨停买入
        qp.q = TradeQuote(code, "兴发集团", price = 32.45, prevClose = 29.5)
        val up = gw.submit(listOf(TradeOrder(code, "buy", 100, 32.45)))[0]
        assertEquals("rejected", up.status)
        assertTrue(up.error.contains("涨停"))

        // 隔日可卖后，跌停卖出
        day = "2026-11-03"
        qp.q = TradeQuote(code, "兴发集团", price = 26.55, prevClose = 29.5)
        val dn = gw.submit(listOf(TradeOrder(code, "sell", 100, 26.55)))[0]
        assertEquals("rejected", dn.status)
        assertTrue(dn.error.contains("跌停"))
    }

    @Test
    fun limit_not_crossed_stays_pending() = runBlocking {
        val f = tmp()
        val qp = FixedQuote(TradeQuote(code, "兴发集团", price = 30.5, prevClose = 29.5))
        val gw = newGw(f, qp, { "2026-10-31" })
        val p = gw.submit(listOf(TradeOrder(code, "buy", 100, 30.0)))[0]
        assertEquals("pending", p.status)
        assertTrue(p.error.contains("限价"))
        assertTrue("挂单不影响持仓", gw.positions().isEmpty())
    }

    @Test
    fun insufficient_cash_rejected() = runBlocking {
        val f = tmp()
        val qp = FixedQuote(TradeQuote(code, "兴发集团", price = 30.0, prevClose = 29.5))
        val gw = newGw(f, qp, { "2026-10-31" }, cash = 1000.0)
        val r = gw.submit(listOf(TradeOrder(code, "buy", 1000, 30.0)))[0]
        assertEquals("rejected", r.status)
        assertTrue(r.error.contains("资金不足"))
    }

    @Test
    fun invalid_order_rejected() = runBlocking {
        val f = tmp()
        val qp = FixedQuote(TradeQuote(code, "兴发集团", price = 30.0, prevClose = 29.5))
        val gw = newGw(f, qp, { "2026-10-31" })
        val r = gw.submit(listOf(TradeOrder(code, "buy", 0, 30.0)))[0]
        assertEquals("rejected", r.status)
        assertTrue(r.error.contains("qty"))
    }

    @Test
    fun state_persists_across_gateway_instances() = runBlocking {
        val f = tmp()
        val qp = FixedQuote(TradeQuote(code, "兴发集团", price = 30.0, prevClose = 29.5))
        val gw1 = newGw(f, qp, { "2026-10-31" })
        gw1.submit(listOf(TradeOrder(code, "buy", 500, 30.0)))
        val cash1 = gw1.account().cash

        val gw2 = newGw(f, qp, { "2026-10-31" })
        val pos = gw2.positions().first { it.code == code }
        assertEquals(500, pos.qty)
        assertEquals(cash1, gw2.account().cash, 0.01)
    }

    @Test
    fun live_gateway_always_rejects_with_not_ready() = runBlocking {
        val live = LiveTradingGateway()
        val r = live.submit(listOf(TradeOrder(code, "buy", 100, 30.0)))[0]
        assertEquals("rejected", r.status)
        assertTrue(r.error.contains("NOT_READY"))
        assertTrue(live.positions().isEmpty())
        assertEquals(false, live.describe()["ready"])
    }

    @Test
    fun board_limit_ratio_matches_exchange_rules() {
        assertEquals(0.10, boardLimitRatio("600141"), 1e-9)
        assertEquals(0.20, boardLimitRatio("688981"), 1e-9)
        assertEquals(0.20, boardLimitRatio("300750"), 1e-9)
        assertEquals(0.30, boardLimitRatio("830799"), 1e-9)
    }
}
