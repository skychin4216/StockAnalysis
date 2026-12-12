package com.chin.stockanalysis.strategy.trade.trading

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.strategy.trade.RealPositionEntity
import com.chin.stockanalysis.stock.database.StockDatabase
import java.time.LocalDate

/**
 * 成交 → `real_positions` 自动回写（2026-10-31）。
 *
 * 用户口径：**不要开关，全自动化更新**。凡是撮合/执行出一条成交（[TradeFill]）或
 * 引擎落库一条成交（AutoSellEngine 卖出 / TTradeEngine 做T腿），都必须同步真实持仓，
 * 否则「手机持仓」与「实际持仓」会越用越偏，做T建议也就全错。
 *
 * 规则：
 * - 买入：已持有 → 加权平均成本；未持有 → 新建一条（account=main、isActive=1）。
 * - 卖出：减仓；减到 0 → markInactive（保留历史便于复盘）。
 * - 代码匹配按**裸码**（去掉 sh/sz/bj），因为录入时前缀可能不统一。
 * - 成本价只按成交价与数量加权，不含手续费（与 PC `_paper_account` 口径一致：
 *   手续费单列，不进成本）。
 */
object PositionSync {

    private const val TAG = "PositionSync"

    /** 去掉 sh/sz/bj 前缀，只留 6 位数字。 */
    fun bare(code: String): String = code.trim()
        .removePrefix("sh").removePrefix("SH")
        .removePrefix("sz").removePrefix("SZ")
        .removePrefix("bj").removePrefix("BJ")
        .filter { it.isDigit() }

    /** 补全交易所前缀（写库统一用带前缀的写法，与 RealHoldingQuantFragment 一致）。 */
    fun full(code: String): String {
        val c = code.trim().lowercase()
        if (c.startsWith("sh") || c.startsWith("sz") || c.startsWith("bj")) return c
        val d = c.filter { it.isDigit() }
        if (d.length != 6) return c
        return when (d[0]) {
            '6', '9' -> "sh$d"
            '0', '3' -> "sz$d"
            '4', '8' -> "bj$d"
            else -> "sh$d"
        }
    }

    private suspend fun find(ctx: Context, code: String): RealPositionEntity? {
        val b = bare(code)
        if (b.isEmpty()) return null
        val dao = StockDatabase.getInstance(ctx).realPositionDao()
        val actives = dao.getAllActive()
        return actives.firstOrNull { bare(it.stockCode) == b && it.accountId == "main" }
            ?: actives.firstOrNull { bare(it.stockCode) == b }
    }

    /**
     * 买入回写：[price] 成交价、[qty] 股数。
     * @return true=已更新/新建持仓
     */
    suspend fun applyBuy(
        ctx: Context, code: String, name: String, qty: Int, price: Double,
        date: String = LocalDate.now().toString()
    ): Boolean {
        if (qty <= 0 || price <= 0) return false
        return try {
            val dao = StockDatabase.getInstance(ctx).realPositionDao()
            val cur = find(ctx, code)
            if (cur == null) {
                dao.insert(
                    RealPositionEntity(
                        stockCode = full(code),
                        stockName = name,
                        quantity = qty,
                        avgBuyPrice = price,
                        buyDate = date,
                        currentPrice = price,
                        accountId = "main"
                    )
                )
            } else {
                val nq = cur.quantity + qty
                val navg = (cur.avgBuyPrice * cur.quantity + price * qty) / nq
                dao.updateQuantity(cur.id, nq, navg)
                dao.updateMarketData(cur.id, price, 0.0, 0.0, 0.0)
            }
            Log.i(TAG, "买入回写 $code x$qty @$price")
            true
        } catch (e: Exception) {
            Log.w(TAG, "买入回写失败 $code: ${e.message}")
            false
        }
    }

    /**
     * 卖出回写：减仓，减到 0 置 isActive=0。
     * @return true=已更新持仓
     */
    suspend fun applySell(
        ctx: Context, code: String, qty: Int, price: Double
    ): Boolean {
        if (qty <= 0) return false
        return try {
            val dao = StockDatabase.getInstance(ctx).realPositionDao()
            val cur = find(ctx, code) ?: run {
                Log.w(TAG, "卖出回写跳过（无该持仓）$code x$qty")
                return false
            }
            val nq = cur.quantity - qty
            if (nq <= 0) {
                dao.markInactive(cur.id)
            } else {
                dao.updateQuantity(cur.id, nq, cur.avgBuyPrice)
                if (price > 0) dao.updateMarketData(cur.id, price, 0.0, 0.0, 0.0)
            }
            Log.i(TAG, "卖出回写 $code x$qty @$price → 余 ${nq.coerceAtLeast(0)}")
            true
        } catch (e: Exception) {
            Log.w(TAG, "卖出回写失败 $code: ${e.message}")
            false
        }
    }

    /** 一批 [TradeFill] 全部回写（只处理 status=filled）。 */
    suspend fun applyFills(ctx: Context, fills: List<TradeFill>, names: Map<String, String> = emptyMap()) {
        for (f in fills) {
            if (f.status != "filled" || f.qty <= 0) continue
            val nm = names[f.code] ?: ""
            if (f.side == "buy") applyBuy(ctx, f.code, nm, f.qty, f.price)
            else applySell(ctx, f.code, f.qty, f.price)
        }
    }
}
