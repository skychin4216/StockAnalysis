package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import java.time.LocalDate

/**
 * 做T纪律闸（2026-12-22，PC `qmt_order_monitor` 同口径的 APK 镜像）。
 *
 * 公开做T铁律落地三条：
 *  1. 单票每日做T次数上限 = 2 次（开仓腿计数；TTradeEngine 查 t_trade_records，
 *     AutoTradeExecutor 查本地 pref 台账）；
 *  2. 预期差价 < 1.5% 不触发（覆盖双边手续费后没有边际）；
 *  3. 单日出现做T亏损后停手（当日不再新开/加仓摊平）。
 * 仅约束新开 T 仓；减仓/止损/解套不受此闸影响。
 */
object TTradeDiscipline {
    private const val TAG = "TTradeDiscipline"
    const val MAX_PER_STOCK_DAY = TCommon.REVERSE_T_MAX_ROUNDS
    const val MIN_SPREAD_PCT = TCommon.T_MIN_SPREAD_PCT
    const val DAILY_LOSS_STOP = TCommon.T_DAILY_LOSS_STOP
    private const val PREF = "t_discipline_pref"

    private fun today(): String = LocalDate.now().toString()

    private fun ensureDay(ctx: Context, sp: android.content.SharedPreferences, day: String) {
        if (sp.getString("day", "") != day) {
            sp.edit().clear().putString("day", day).apply()
        }
    }

    /**
     * 信号驱动开仓腿（T_BUY / RT_SELL）闸：查 DB 当日记录。
     * @return null=允许；非空=拦截原因
     */
    suspend fun checkOpen(
        ctx: Context, code: String, tradeType: String,
        suggestedPrice: Double, targetPrice: Double, date: String = today()
    ): String? {
        val dao = StockDatabase.getInstance(ctx).tTradeRecordDao()
        val todayRecs = runCatching { dao.getRecentAll(2000) }
            .getOrDefault(emptyList()).filter { it.tradeDate == date }
        if (DAILY_LOSS_STOP && todayRecs.any { it.status == "CLOSED" && it.profit < 0 }) {
            return "单日亏损后停手"
        }
        val opens = todayRecs.count {
            it.stockCode == code && (it.tradeType == "T_BUY" || it.tradeType == "RT_SELL")
        }
        if (opens >= MAX_PER_STOCK_DAY) return "单票每日做T已达${MAX_PER_STOCK_DAY}次"
        if (suggestedPrice > 0 && targetPrice > 0) {
            val sp = if (tradeType == "T_BUY") {
                (targetPrice - suggestedPrice) / suggestedPrice * 100.0
            } else {
                (suggestedPrice - targetPrice) / suggestedPrice * 100.0
            }
            if (sp < MIN_SPREAD_PCT) {
                return "预期差价${"%.2f".format(sp)}%<${MIN_SPREAD_PCT}%不触发"
            }
        }
        return null
    }

    // ── AutoTradeExecutor（做T计划区间）用本地台账 ────────────────────
    /** 计划执行前闸：次数/差价/亏损停手。 */
    fun checkPlan(ctx: Context, code: String, buyRef: Double, sellRef: Double): String? {
        val sp = ctx.getSharedPreferences(PREF, Context.MODE_PRIVATE)
        val day = today()
        ensureDay(ctx, sp, day)
        if (DAILY_LOSS_STOP && sp.getBoolean("loss", false)) return "单日亏损后停手"
        val cnt = sp.getInt("cnt_$code", 0)
        if (cnt >= MAX_PER_STOCK_DAY) return "单票每日做T已达${MAX_PER_STOCK_DAY}次"
        if (buyRef > 0 && sellRef > 0) {
            val spread = (sellRef - buyRef) / buyRef * 100.0
            if (spread < MIN_SPREAD_PCT) {
                return "预期差价${"%.2f".format(spread)}%<${MIN_SPREAD_PCT}%不触发"
            }
        }
        return null
    }

    /** 成交回报：按「先到腿→配对腿」记次数与当日盈亏，亏损则置停手。 */
    fun recordFill(ctx: Context, code: String, side: String, price: Double) {
        if (price <= 0) return
        val sp = ctx.getSharedPreferences(PREF, Context.MODE_PRIVATE)
        ensureDay(ctx, sp, today())
        val ed = sp.edit()
        val firstSide = sp.getString("open_side_$code", "") ?: ""
        val firstPx = sp.getFloat("open_px_$code", 0f).toDouble()
        if (firstSide.isEmpty()) {
            ed.putString("open_side_$code", side)
            ed.putFloat("open_px_$code", price.toFloat())
            ed.putInt("cnt_$code", sp.getInt("cnt_$code", 0) + 1)
        } else if (firstSide != side) {
            // 配对：先买后卖 → 正T盈亏 (卖-买)；先卖后买 → 反T盈亏 (卖-买)
            val sellPx = if (side == "sell") price else firstPx
            val buyPx = if (side == "buy") price else firstPx
            if (sellPx < buyPx) {
                ed.putBoolean("loss", true)
                Log.w(TAG, "做T亏损停手: $code sell=$sellPx buy=$buyPx")
            }
            ed.remove("open_side_$code").remove("open_px_$code")
        } else {
            // 同向加腿：更新均价，不计新次数
            ed.putFloat("open_px_$code", ((firstPx + price) / 2.0).toFloat())
        }
        ed.apply()
    }
}
