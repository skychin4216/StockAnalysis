package com.chin.stockanalysis.strategy.trade.trading

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

private fun todayStr(): String = SimpleDateFormat("yyyy-MM-dd", Locale.CHINA).format(Date())

private fun roundTo(v: Double, nd: Int): Double {
    var m = 1.0
    repeat(nd) { m *= 10 }
    return Math.round(v * m) / m
}

/**
 * 虚拟盘通道（本地撮合，2026-10-31）。
 *
 * 与 PC 侧 `securities/virtual_trading.py` **同口径**：
 * - 涨跌停拒单（主板 10% / 科创创业 20% / 北交所 30%）
 * - T+1：当日买入不增加可卖，隔日自动解禁（[positions] 时按买入日 rollover）
 * - 费用：佣金 max(金额×0.025%, 5) + 卖出印花税 0.05% + 过户费 0.001%
 * - 市价单按实时价 ± 滑点 0.2% 成交；限价单必须穿越
 * - 无有效行情 / 限价未穿越 → `pending`（不假成交）
 *
 * 状态落 `trade_state_virtual.json`（cash / positions / seq），**只在本地文件**；
 * 成交后由 [PositionSync] 自动回写 Room `real_positions`（2026-10-31 用户口径：无开关）。
 *
 * 测试见 `app/src/test/java/.../PaperTradingGatewayTest.kt`。
 */
class PaperTradingGateway(
    private val stateFile: File,
    // 2026-10-31 用户口径：每个账户初始资金 20 万（原 10 万）
    private val initialCash: Double = 200_000.0,
    private val quoteProvider: TradeQuoteProvider? = null,
    private val feeRate: Double = 0.00025,
    private val minFee: Double = 5.0,
    private val stampTax: Double = 0.0005,
    private val transferFee: Double = 0.00001,
    private val slippage: Double = 0.002,
    private val clock: () -> String = { todayStr() }
) : TradingGateway {

    override val name: String = "virtual"
    override val mode: TradeMode = TradeMode.VIRTUAL

    private data class Pos(
        val code: String,
        var name: String,
        var qty: Int,
        var available: Int,
        var avgCost: Double,
        var last: Double,
        var buyDate: String
    )

    private var cash: Double = initialCash
    private var seq: Int = 0
    private val book = LinkedHashMap<String, Pos>()
    private val lastQuotes = HashMap<String, TradeQuote>()
    private var loaded = false

    // ══════════════ 查询 ══════════════

    override suspend fun positions(): List<TradePosition> = withContext(Dispatchers.IO) {
        ensureLoaded()
        rollover()
        book.values.map {
            TradePosition(
                code = it.code, name = it.name, qty = it.qty, available = it.available,
                avgCost = roundTo(it.avgCost, 3), last = roundTo(it.last, 3)
            )
        }.sortedByDescending { it.marketValue }
    }

    /**
     * 用真实持仓播种虚拟账户（2026-10-31）。
     *
     * 卖出腿撮合要求虚拟账户里有该票且有可卖数量（T+1），否则「真实持仓做T的卖出腿」
     * 会被「无持仓」直接拒单 → 成交回写永远走不到。此方法只补**缺失**的票，
     * 不动现金、不覆盖已有持仓，buyDate 置 "seed"（≠今天）以便 rollover 后立即全部可卖。
     */
    suspend fun seedFromReal(positions: List<TradePosition>): Int = withContext(Dispatchers.IO) {
        ensureLoaded()
        rollover()
        var n = 0
        for (p in positions) {
            if (p.qty <= 0) continue
            val code = PositionSync.full(p.code)
            if (book.containsKey(code)) continue
            val px = if (p.last > 0) p.last else p.avgCost
            book[code] = Pos(
                code = code, name = p.name, qty = p.qty, available = p.qty,
                avgCost = p.avgCost, last = px, buyDate = "seed"
            )
            n++
        }
        if (n > 0) save()
        n
    }

    override suspend fun account(): TradeAccount = withContext(Dispatchers.IO) {
        ensureLoaded()
        rollover()
        val mv = roundTo(book.values.sumOf { it.last * it.qty }, 2)
        TradeAccount(
            cash = roundTo(cash, 2), frozen = 0.0, marketValue = mv,
            total = roundTo(cash + mv, 2), pnl = roundTo(cash + mv - initialCash, 2),
            gateway = name
        )
    }

    override fun describe(): Map<String, Any> = mapOf(
        "name" to name, "mode" to mode.name, "label" to mode.label,
        "state" to stateFile.absolutePath, "fee_rate" to feeRate,
        "t_plus_1" to true, "limit_ratio_aware" to true
    )

    // ══════════════ 下单（撮合） ══════════════

    override suspend fun submit(orders: List<TradeOrder>, reason: String): List<TradeFill> =
        withContext(Dispatchers.IO) {
            ensureLoaded()
            rollover()
            val out = ArrayList<TradeFill>(orders.size)
            for (o in orders) {
                val err = o.validate()
                if (err != null) {
                    out.add(fill(o, "rejected", err, reason))
                    continue
                }
                // 2026-10-31：**行情源优先**。原先 lastQuotes 缓存优先会让同一进程内
                // 第二次下单永远用到第一次的旧价（涨停/跌停判定失效）——只有没有行情源时
                // 才回落到缓存（记账盘无行情源，限价单自然挂 pending）。
                val q = quoteProvider?.quote(o.code) ?: lastQuotes[o.code]
                if (q == null || !q.valid) {
                    out.add(fill(o, "pending", "无有效行情", reason))
                    continue
                }
                lastQuotes[o.code] = q
                out.add(match(o, q, reason))
            }
            save()
            out
        }

    private fun match(o: TradeOrder, q: TradeQuote, reason: String): TradeFill {
        val ratio = boardLimitRatio(o.code)
        val up = q.limitUp(ratio)
        val dn = q.limitDown(ratio)

        val px: Double = if (o.orderType == "market" || o.price <= 0) {
            if (o.side == "buy") q.price * (1 + slippage) else q.price * (1 - slippage)
        } else if (o.side == "buy") {
            if (q.price > o.price + 1e-9) {
                return fill(o, "pending", "现价 %.3f > 限价 %.3f".format(q.price, o.price), reason)
            }
            q.price
        } else {
            if (q.price < o.price - 1e-9) {
                return fill(o, "pending", "现价 %.3f < 限价 %.3f".format(q.price, o.price), reason)
            }
            q.price
        }

        if (o.side == "buy" && q.price >= up - 1e-6) {
            return fill(o, "rejected", "涨停（%.2f）不成交".format(up), reason)
        }
        if (o.side == "sell" && q.price <= dn + 1e-6) {
            return fill(o, "rejected", "跌停（%.2f）不成交".format(dn), reason)
        }

        val p = roundTo(px, 3)
        val amount = roundTo(p * o.qty, 2)
        seq++
        val ref = "V%06d".format(seq)

        if (o.side == "buy") {
            val fee = calcFee(amount, "buy")
            val need = amount + fee
            if (need > cash + 1e-6) {
                return fill(o, "rejected", "资金不足：需 %.2f，可用 %.2f".format(need, cash), reason)
            }
            cash = roundTo(cash - need, 2)
            val cur = book[o.code]
            if (cur == null) {
                book[o.code] = Pos(
                    code = o.code, name = q.name, qty = o.qty, available = 0,
                    avgCost = roundTo((amount + fee) / o.qty, 4), last = q.price,
                    buyDate = clock()
                )
            } else {
                val total = cur.avgCost * cur.qty + amount + fee
                cur.qty += o.qty
                cur.avgCost = roundTo(total / cur.qty, 4)
                cur.last = q.price
                if (cur.name.isBlank()) cur.name = q.name
            }
            return fill(o, "filled", "", reason, p, amount, fee, ref)
        }

        val cur = book[o.code] ?: return fill(o, "rejected", "无持仓", reason)
        if (o.qty > cur.available) {
            return fill(o, "rejected",
                "可卖不足（T+1）：可卖 %d，委托 %d".format(cur.available, o.qty), reason)
        }
        val fee = calcFee(amount, "sell")
        cash = roundTo(cash + amount - fee, 2)
        cur.qty -= o.qty
        cur.available -= o.qty
        cur.last = q.price
        if (cur.qty <= 0) book.remove(o.code)
        return fill(o, "filled", "", reason, p, amount, fee, ref)
    }

    /** 佣金 + 印花税（仅卖出）+ 过户费。 */
    private fun calcFee(amount: Double, side: String): Double {
        val comm = maxOf(amount * feeRate, minFee)
        val tax = if (side == "sell") amount * stampTax else 0.0
        return roundTo(comm + tax + amount * transferFee, 2)
    }

    /** T+1 解禁：非当日买入的持仓全部可卖。 */
    private fun rollover() {
        val today = clock()
        for (p in book.values) {
            if (p.buyDate != today) p.available = p.qty
        }
    }

    // ══════════════ 落盘 ══════════════

    private fun ensureLoaded() {
        if (loaded) return
        loaded = true
        if (!stateFile.exists() || stateFile.length() < 4) return
        try {
            val o = JSONObject(stateFile.readText())
            cash = o.optDouble("cash", initialCash)
            seq = o.optInt("seq", 0)
            val arr = o.optJSONArray("positions")
            if (arr != null) {
                for (i in 0 until arr.length()) {
                    val p = arr.optJSONObject(i) ?: continue
                    val code = p.optString("code")
                    if (code.isBlank()) continue
                    book[code] = Pos(
                        code = code, name = p.optString("name"), qty = p.optInt("qty"),
                        available = p.optInt("available"),
                        avgCost = p.optDouble("avgCost"), last = p.optDouble("last"),
                        buyDate = p.optString("buyDate")
                    )
                }
            }
        } catch (e: Exception) {
            book.clear()
            cash = initialCash
        }
    }

    private fun save() {
        try {
            stateFile.parentFile?.mkdirs()
            val arr = JSONArray()
            for (p in book.values) {
                arr.put(JSONObject().apply {
                    put("code", p.code); put("name", p.name); put("qty", p.qty)
                    put("available", p.available); put("avgCost", p.avgCost)
                    put("last", p.last); put("buyDate", p.buyDate)
                })
            }
            stateFile.writeText(JSONObject().apply {
                put("cash", roundTo(cash, 2)); put("initial", initialCash)
                put("seq", seq); put("positions", arr)
                put("updated_at", SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA)
                    .format(Date()))
            }.toString())
        } catch (e: Exception) {
            // 落盘失败不影响内存成交，下次 save 再试
        }
    }

    private fun fill(
        o: TradeOrder, status: String, error: String = "", reason: String = "",
        price: Double = 0.0, amount: Double = 0.0, fee: Double = 0.0, ref: String = ""
    ) = TradeFill(
        code = o.code, side = o.side, qty = o.qty, price = price, amount = amount,
        fee = fee, status = status, error = error, orderRef = ref,
        reason = reason.ifBlank { o.reason }, ts = System.currentTimeMillis()
    )
}
