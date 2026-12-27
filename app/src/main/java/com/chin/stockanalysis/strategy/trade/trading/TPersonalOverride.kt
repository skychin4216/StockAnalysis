package com.chin.stockanalysis.strategy.trade.trading

import android.content.Context
import org.json.JSONObject

/**
 * 个股价位/股数手设覆盖（2026-12-27），镜像 PC `data/t_stock_profiles.json` / `smalltools/t/rolling_t.py`。
 * 数据源 assets/data/t_stock_profiles.json；缺失或解析失败时全字段为 0，走原模型区间。
 */
data class TPersonalOverride(
    val minSellPrice: Double = 0.0,
    val sellPriceHi: Double = 0.0,
    val qtyMin: Int = 0,
    val qtyMax: Int = 0,
    val dailyMaxSellQty: Int = 0,
    val buybackTargetPrice: Double = 0.0,
    val rebuyStep: Double = 0.0,
    val fwdBuyBelow: Double = 0.0,
    val fwdQty: Int = 0,
    val fwdSellPrice: Double = 0.0,
) {
    /** 按卖价在 [minSellPrice, sellPriceHi] 间线性插值 [qtyMin, qtyMax]；qtyMin 不是强制最低卖量。 */
    fun tierQty(sellPx: Double): Int {
        if (qtyMax <= 0) return 0
        val f = if (minSellPrice > 0 && sellPriceHi > minSellPrice) {
            ((sellPx - minSellPrice) / (sellPriceHi - minSellPrice)).coerceIn(0.0, 1.0)
        } else 1.0
        return ((qtyMin + (qtyMax - qtyMin) * f).toInt() / 100) * 100
    }

    fun capQty(q: Int, soldToday: Int = 0): Int {
        var out = q
        if (qtyMax > 0) out = out.coerceAtMost(qtyMax)
        if (dailyMaxSellQty > 0) out = out.coerceAtMost((dailyMaxSellQty - soldToday).coerceAtLeast(0))
        return (out / 100) * 100
    }

    companion object {
        private var cache: Map<String, TPersonalOverride>? = null

        @Synchronized
        fun all(ctx: Context): Map<String, TPersonalOverride> {
            cache?.let { return it }
            val out = mutableMapOf<String, TPersonalOverride>()
            runCatching {
                val txt = ctx.assets.open("data/t_stock_profiles.json").bufferedReader().use { it.readText() }
                val doc = JSONObject(txt)
                doc.keys().forEach { key ->
                    val o = doc.optJSONObject(key) ?: return@forEach
                    val qr = o.optJSONArray("sell_qty_range")
                    out[key.takeLast(6)] = TPersonalOverride(
                        minSellPrice = o.optDouble("min_sell_price", 0.0),
                        sellPriceHi = o.optDouble("sell_price_hi", 0.0),
                        qtyMin = if (qr != null && qr.length() > 0) qr.optInt(0, 0) else 0,
                        qtyMax = if (qr != null && qr.length() > 1) qr.optInt(1, 0) else 0,
                        dailyMaxSellQty = o.optInt("daily_max_sell_qty", 0),
                        buybackTargetPrice = o.optDouble("buyback_target_price", 0.0),
                        rebuyStep = o.optDouble("rebuy_step", 0.0),
                        fwdBuyBelow = o.optDouble("fwd_buy_below", 0.0),
                        fwdQty = o.optInt("fwd_qty", 0),
                        fwdSellPrice = o.optDouble("fwd_sell_price", 0.0),
                    )
                }
            }
            cache = out
            return out
        }

        fun of(ctx: Context, code: String): TPersonalOverride =
            all(ctx)[code.takeLast(6)] ?: TPersonalOverride()
    }
}
