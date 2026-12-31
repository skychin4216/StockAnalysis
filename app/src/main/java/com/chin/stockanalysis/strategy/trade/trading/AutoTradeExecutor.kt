package com.chin.stockanalysis.strategy.trade.trading

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.notification.TradeNotifier
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.ResonanceAlgo
import com.chin.stockanalysis.strategy.trade.TPreflight
import com.chin.stockanalysis.strategy.trade.HoldMode
import com.chin.stockanalysis.strategy.trade.MarketBreadth
import com.chin.stockanalysis.strategy.trade.PickPatrolEntity
import com.chin.stockanalysis.strategy.trade.PositionAdvice
import com.chin.stockanalysis.strategy.trade.StrategyTradeFittingParamEntity
import com.chin.stockanalysis.strategy.trade.TCommon
import com.chin.stockanalysis.strategy.trade.TDirectionGate
import com.chin.stockanalysis.strategy.trade.TPlanCache
import com.chin.stockanalysis.strategy.trade.TTradeDiscipline
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.time.LocalDate
import java.time.LocalTime

/**
 * ## 全自动做T执行器（2026-10-31，用户口径：不要按钮，全自动化）
 *
 * 链路：
 * ```
 * 收盘复盘（15:20 之后）
 *   → ReviewParamStore.save()  复盘入选参数落 Room(`strategy_trade_fitting_params`, strategy_id=review_auto)
 *   → buildNextDay()           按参数 + 做T计划区间 + 实仓，生成次日待执行计划（filesDir/auto_trade_plan.json）
 * 次日盘中（每 5 分钟）
 *   → runOnce()                实时价落进计划区间 → TradingApi(VIRTUAL) 下单
 *   → PositionSync.applyFills  **成交即回写 real_positions（无开关）**
 *   → TradeNotifier.send       逐笔结果通知
 * ```
 *
 * 硬约束（用户明确要求）：
 * 1. **只用实时行情**：取不到实时价就跳过该票，绝不回落昨收/缓存（[TradingApi.RealtimeQuoteProvider]）。
 * 2. **无 UI 开关**：开关不存在，进入交易时段即自动跑；停手只能改参数（tQtyRatio=0）或删除计划文件。
 * 3. 当日下单数上限 [MAX_ORDERS_PER_DAY]，避免同票反复触发。
 */
object AutoTradeExecutor {

    private const val TAG = "AutoTradeExecutor"
    /** 反T截止 14:45（镜像 PC smalltools/t/t_common.py::REVERSE_T_CUTOFF_HM，双端单一口径） */
    const val REVERSE_T_CUTOFF_MIN = TCommon.REVERSE_T_CUTOFF_MIN
    /** 2026-11-22 §66：Wave历史Top30（PC _wave_history_stats.json），APK排序加权与PC同口径。 */
    private val waveTop = setOf(
        "688825","301666","301275","688428","688722","688581","301696","688796","300747","300898",
        "300826","300708","301589","300975","688578","301531","301055","688778","688523","301081",
        "301608","300014","300622","300040","300311","688981","300138","301183","300881","301039"
    )

    /** 2026-11-22 §78：code->板块映射（仅主板），APK板块识别用。 */
    private var sectorMapCache: org.json.JSONObject? = null
    private fun sectorMap(ctx: android.content.Context): org.json.JSONObject {
        sectorMapCache?.let { return it }
        val o = try {
            val txt = ctx.assets.open("data/sector_map.json").bufferedReader().use { it.readText() }
            org.json.JSONObject(txt).also { sectorMapCache = it }
        } catch (e: Exception) { org.json.JSONObject() }
        return o
    }

    /** 该票的板块名（无则null）。 */
    private fun sectorOf(ctx: android.content.Context, code: String): String? {
        val m = sectorMap(ctx).optJSONObject("sector_of") ?: return null
        val bare = PositionSync.bare(code)
        return if (m.has(bare)) m.optString(bare) else null
    }

    /** 是否主板（600/601/603/605/000/001/002）。 */
    private fun isMainBoard(code: String): Boolean {
        // 2026-12-13：统一走 BoardUtils。
        // ⚠ 旧实现 `return b.startsWith("600"); b.startsWith("601"); ...` 是分号串联，
        //   实际 return 之后的语句全是死代码 → 只放行 600 开头，601/603/605/000/001/002 全被当非主板。
        return com.chin.stockanalysis.util.BoardUtils.isMainBoard(code)
    }

    /** 2026-11-22 §75：分组wave参数（板块/走势/全局），与PC _wave_group_profile 同口径。 */
    private var waveParamsCache: org.json.JSONObject? = null
    private fun waveParams(ctx: android.content.Context): org.json.JSONObject {
        waveParamsCache?.let { return it }
        val o = try {
            val txt = ctx.assets.open("data/wave_params.json").bufferedReader().use { it.readText() }
            org.json.JSONObject(txt).also { waveParamsCache = it }
        } catch (e: Exception) { org.json.JSONObject() }
        return o
    }

    private const val PLAN_FILE = "auto_trade_plan.json"
    private const val STATE_FILE = "auto_trade_state.json"
    const val STRATEGY_ID = "review_auto"
    /** 2026-12-19 分仓滚动：每票每日下单上限放宽（每票拆 2~4 批 × 买卖两侧）；仍防同票无限触发。 */
    private const val MAX_ORDERS_PER_DAY = 24
    private const val LOOP_MS = 5 * 60 * 1000L

    /** 2026-11-19 修 APK 双开：原子守卫，保证进程内只有一条执行循环（compareAndSet 而非 check-then-set）。 */
    private val loopStarted = java.util.concurrent.atomic.AtomicBoolean(false)

    // ══════════════ 参数（落 DB） ══════════════

    /** 复盘入选参数（落 Room `strategy_trade_fitting_params`，strategy_id=[STRATEGY_ID]）。 */
    data class Params(
        /** 做T仓位比例：单笔用底仓的多少（0=停手）。 */
        val tQtyRatio: Double = 0.3,
        /** 单笔最小股数（并向上取整到 100 的整数倍）。 */
        val minQty: Int = 100,
        /** 止损/止盈（% ，用于计划备注与卖出兜底，不改变做T区间）。 */
        val stopLossPct: Double = -3.0,
        val takeProfitPct: Double = 3.0,
        /** 低吸触发容差：实时价 ≤ low*(1+buyTol) 视为砸进区间。 */
        val buyTol: Double = 0.002,
        /** 高抛触发容差：实时价 ≥ high*(1-sellTol) 视为冲进区间上沿。 */
        val sellTol: Double = 0.002,
        /** 单票最多持有市值占比（0=不限），仅用于买入腿风控。 */
        val maxPositionPct: Double = 0.0
    ) {
        fun toJson(): String = JSONObject().apply {
            put("tQtyRatio", tQtyRatio); put("minQty", minQty)
            put("stopLossPct", stopLossPct); put("takeProfitPct", takeProfitPct)
            put("buyTol", buyTol); put("sellTol", sellTol)
            put("maxPositionPct", maxPositionPct)
        }.toString()

        companion object {
            fun fromJson(s: String?): Params {
                if (s.isNullOrBlank()) return Params()
                return try {
                    val o = JSONObject(s)
                    Params(
                        tQtyRatio = o.optDouble("tQtyRatio", 0.3),
                        minQty = o.optInt("minQty", 100),
                        stopLossPct = o.optDouble("stopLossPct", -3.0),
                        takeProfitPct = o.optDouble("takeProfitPct", 3.0),
                        buyTol = o.optDouble("buyTol", 0.002),
                        sellTol = o.optDouble("sellTol", 0.002),
                        maxPositionPct = o.optDouble("maxPositionPct", 0.0)
                    )
                } catch (_: Exception) {
                    Params()
                }
            }
        }
    }

    /** 复盘参数落库 / 读取。 */
    object ReviewParamStore {

        suspend fun save(ctx: Context, p: Params, date: String = LocalDate.now().toString(),
                         accuracy: Double = 0.0, avgReturn: Double = 0.0): Boolean =
            withContext(Dispatchers.IO) {
                try {
                    StockDatabase.getInstance(ctx).strategyTradeFittingParamDao().insert(
                        StrategyTradeFittingParamEntity(
                            strategyId = STRATEGY_ID, tradeDate = date, periodDays = 1,
                            paramJson = p.toJson(), fittingRound = 1,
                            accuracy = accuracy, avgReturn = avgReturn,
                            createdAt = System.currentTimeMillis()
                        )
                    )
                    Log.i(TAG, "复盘参数已落库 $date $p")
                    true
                } catch (e: Exception) {
                    Log.w(TAG, "复盘参数落库失败: ${e.message}")
                    false
                }
            }

        /** 当日是否已落过库（避免 15:20~15:45 每轮重复写同一天）。 */
        suspend fun hasForDate(ctx: Context, date: String): Boolean = withContext(Dispatchers.IO) {
            try {
                StockDatabase.getInstance(ctx).strategyTradeFittingParamDao()
                    .getByDate(date).any { it.strategyId == STRATEGY_ID }
            } catch (e: Exception) {
                false
            }
        }

        suspend fun load(ctx: Context): Params = withContext(Dispatchers.IO) {
            try {
                val rows = StockDatabase.getInstance(ctx).strategyTradeFittingParamDao()
                    .getRecentByStrategy(STRATEGY_ID, 1)
                Params.fromJson(rows.firstOrNull()?.paramJson)
            } catch (e: Exception) {
                Params()
            }
        }
    }

    // ══════════════ 计划 ══════════════

    private fun planFile(ctx: Context) = File(ctx.filesDir, PLAN_FILE)

    data class Item(
        val code: String,
        val name: String,
        val side: String,       // buy(低吸) / sell(高抛)
        var qty: Int,
        val low: Double,
        val high: Double,
        var status: String = "pending",   // pending / filled / rejected / skipped
        var filledPrice: Double = 0.0,
        var filledQty: Int = 0,
        var note: String = "",
        val tranche: Int = 0,        // 分仓滚动第几批（0-based，2026-12-19）
        val trancheN: Int = 1,       // 共几批
        val fullRoll: Boolean = false // 满仓滚动（2026-12-26）：有卖必买回，总股数不变
    ) {
        fun toJson(): JSONObject = JSONObject().apply {
            put("code", code); put("name", name); put("side", side); put("qty", qty)
            put("low", low); put("high", high); put("status", status)
            put("filledPrice", filledPrice); put("filledQty", filledQty); put("note", note)
            put("tranche", tranche); put("trancheN", trancheN)
            put("fullRoll", fullRoll)
        }

        companion object {
            fun fromJson(o: JSONObject) = Item(
                code = o.optString("code"), name = o.optString("name"),
                side = o.optString("side"), qty = o.optInt("qty"),
                low = o.optDouble("low", 0.0), high = o.optDouble("high", 0.0),
                status = o.optString("status", "pending"),
                filledPrice = o.optDouble("filledPrice", 0.0),
                filledQty = o.optInt("filledQty", 0),
                note = o.optString("note"),
                tranche = o.optInt("tranche", 0),
                trancheN = o.optInt("trancheN", 1),
                fullRoll = o.optBoolean("fullRoll", false)
            )
        }
    }

    private fun readPlan(ctx: Context): Pair<String, MutableList<Item>> {
        val f = planFile(ctx)
        if (!f.exists()) return "" to mutableListOf()
        return try {
            val o = JSONObject(f.readText())
            val arr = o.optJSONArray("items") ?: JSONArray()
            val items = ArrayList<Item>(arr.length())
            for (i in 0 until arr.length()) arr.optJSONObject(i)?.let { items.add(Item.fromJson(it)) }
            o.optString("date") to items
        } catch (e: Exception) {
            "" to mutableListOf()
        }
    }

    private fun writePlan(ctx: Context, date: String, params: Params, items: List<Item>) {
        try {
            val arr = JSONArray()
            items.forEach { arr.put(it.toJson()) }
            val o = JSONObject().apply {
                put("date", date)
                put("createdAt", System.currentTimeMillis())
                put("params", JSONObject(params.toJson()))
                put("items", arr)
            }
            atomicWrite(planFile(ctx), o.toString())
        } catch (e: Exception) {
            Log.w(TAG, "计划写盘失败: ${e.message}")
        }
    }

    /**
     * 满仓滚动对象（2026-12-26 用户口径）：ETF 与高息股票（与 PC `stock_t_profile.default_roll_mode` 同源）。
     * 高息池取 PC 下发 `filesDir/dividend_watch.json` 的 rows（本机扫描页同文件）。
     */
    private fun isFullRollCode(ctx: Context, code: String): Boolean {
        val bare = PositionSync.bare(code)
        if (com.chin.stockanalysis.util.BoardUtils.isEtf(bare)) return true
        return runCatching {
            val f = java.io.File(ctx.filesDir, "dividend_watch.json")
            if (!f.exists()) return@runCatching false
            val arr = JSONObject(f.readText()).optJSONArray("rows") ?: return@runCatching false
            for (i in 0 until arr.length()) {
                val c = arr.optJSONObject(i)?.optString("code") ?: continue
                if (PositionSync.bare(c) == bare) return@runCatching true
            }
            false
        }.getOrDefault(false)
    }

    /** 满仓滚动尾盘放弃买回配置（默认关，与 PC qmt_order_monitor.adaptive_abandon_threshold 同口径）。 */
    private data class AbandonCfg(
        val mode: String = "off", val abandonPct: Double = 0.0,
        val ticks: Double = 0.0, val capPct: Double = 0.2,
        val capTicks: Double = 0.0, val maxWait: Int = 5)

    private fun fullRollAbandonCfg(ctx: Context, code: String = ""): AbandonCfg {
        val def = AbandonCfg()
        val f = java.io.File(ctx.filesDir, "full_roll_abandon.json")
        if (!f.exists()) return def
        return runCatching {
            val o = JSONObject(f.readText())
            val ov = if (code.isNotBlank())
                o.optJSONObject("byCode")?.optJSONObject(PositionSync.bare(code)) else null
            fun str(k: String, fb: String) = ov?.optString(k, fb) ?: o.optString(k, fb)
            fun dbl(k: String, fb: Double) = ov?.optDouble(k, fb) ?: o.optDouble(k, fb)
            fun intv(k: String, fb: Int) = ov?.optInt(k, fb) ?: o.optInt(k, fb)
            AbandonCfg(str("mode", "off").lowercase(), dbl("abandonPct", 0.0),
                dbl("ticks", 0.0), dbl("capPct", 0.2), dbl("capTicks", 0.0),
                intv("maxWait", 5))
        }.getOrDefault(def)
    }

    /** 按 tick / 近20日振幅自适应算放弃差价与补回上限；返回 Triple(放弃差价元, 补回上限价, 超期日数)。 */
    private fun resolveAbandon(
        cfg: AbandonCfg, code: String, sellPx: Double,
        snaps: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>
    ): Triple<Double, Double, Int>? {
        if (cfg.mode == "off" || sellPx <= 0) return null
        val bare = PositionSync.bare(code)
        val tick = if (bare.take(2) in listOf("51", "52", "56", "58", "15", "16")) 0.001 else 0.01
        val nd = if (tick < 0.01) 3 else 2
        val amps = snaps.takeLast(20).mapNotNull { s ->
            val h = s.high.toDouble(); val l = s.low.toDouble()
            if (h > l && l > 0) h - l else null
        }.sorted()
        val amp20 = if (amps.isNotEmpty()) amps[amps.size / 2] else sellPx * 0.02
        val t = when {
            cfg.mode == "ticks" || cfg.ticks > 0 -> maxOf(1.0, cfg.ticks)
            cfg.mode == "pct" || cfg.abandonPct > 0 ->
                maxOf(1.0, Math.round(sellPx * cfg.abandonPct / 100.0 / tick).toDouble())
            else -> maxOf(1.0, Math.round(
                maxOf(2 * tick, minOf(amp20 * 0.12, sellPx * 0.01)) / tick).toDouble())
        }
        val yuan = java.math.BigDecimal.valueOf(t * tick).setScale(4, java.math.RoundingMode.HALF_UP).toDouble()
        val capT = (if (cfg.capTicks > 0) cfg.capTicks else maxOf(1.0, Math.round(t * 0.25).toDouble()))
        val cap = java.math.BigDecimal.valueOf(sellPx + capT * tick)
            .setScale(nd, java.math.RoundingMode.HALF_UP).toDouble()
        return Triple(yuan, cap, cfg.maxWait)
    }

    private fun readFullRollDefers(ctx: Context): MutableList<JSONObject> {
        val f = java.io.File(ctx.filesDir, "full_roll_defers.json")
        if (!f.exists()) return mutableListOf()
        return runCatching {
            val arr = JSONObject(f.readText()).optJSONArray("defers")
                ?: return@runCatching mutableListOf<JSONObject>()
            (0 until arr.length()).mapNotNull { arr.optJSONObject(it) }.toMutableList()
        }.getOrDefault(mutableListOf())
    }

    private fun writeFullRollDefers(ctx: Context, rows: List<JSONObject>) {
        runCatching {
            val arr = org.json.JSONArray()
            rows.forEach { arr.put(it) }
            atomicWrite(java.io.File(ctx.filesDir, "full_roll_defers.json"),
                JSONObject().put("defers", arr).toString())
        }
    }

    /**
     * 分仓滚动（2026-12-19 用户口径）：把总做T股数拆成 k 批（每批整百股），
     * 避免一次性全卖/全买；总股数不超 cap（持仓）。批数不足时自动降为实际可拆批数。
     */
    private fun splitTranches(totalQty: Int, n: Int, cap: Int): List<Int> {
        val total = minOf((totalQty / 100) * 100, (cap / 100) * 100)
        if (total < 100) return emptyList()
        val lots = total / 100
        val k = minOf(n.coerceIn(1, 4), lots)
        if (k <= 1) return listOf(total)
        val base = lots / k
        val rem = lots % k
        val out = ArrayList<Int>(k)
        for (i in 0 until k) {
            val q = (base + if (i < rem) 1 else 0) * 100
            if (q >= 100) out.add(q)
        }
        return out.ifEmpty { listOf(total) }
    }

    /**
     * 生成**次日**计划（收盘复盘后跑）。
     * 数据源：本机做T计划区间 [TPlanCache]（PC 15:20 推来的「低吸/高抛」）+ 实仓。
     * 2026-12-19：逐票 做T/解套 模式 + 动态分仓滚动（[PositionAdvice.tPlanFor] 同 PC t_position）；
     * 解套总 T 仓位封顶 5 成（涨停/回本价由 autoRiskExit 触发清理）；波段仅强势上升轻仓T。
     * @return 计划条目数
     */
    suspend fun buildNextDay(ctx: Context, date: String = nextTradingDay()): Int =
        withContext(Dispatchers.IO) {
            val p = ReviewParamStore.load(ctx)
            if (p.tQtyRatio <= 0.0) {
                Log.i(TAG, "tQtyRatio=0（停手），不生成计划")
                return@withContext 0
            }
            TPlanCache.load(ctx)
            val db = StockDatabase.getInstance(ctx)
            val positions = db.realPositionDao().getAllActive()
            val items = mutableListOf<Item>()
            val pendingDefers = readFullRollDefers(ctx)
            for (pos in positions) {
                if (pos.quantity <= 0) continue
                val pair = TPlanCache.pairFor(pos.stockCode) ?: continue
                val ov = TPersonalOverride.of(ctx, pos.stockCode)
                var low = pair.first
                var high = pair.second
                // 2026-12-27 个股价位手设覆盖（与 PC rolling_t.plan_t 同口径）
                if (ov.minSellPrice > 0 && high < ov.minSellPrice) {
                    high = ov.minSellPrice
                    low = if (ov.rebuyStep > 0) high - ov.rebuyStep else low
                }
                if (ov.buybackTargetPrice > 0 && ov.buybackTargetPrice < high) {
                    low = ov.buybackTargetPrice
                }
                if (low <= 0 || high <= low) continue
                val mode = HoldMode.modeOf(ctx, pos.stockCode)
                if (mode == HoldMode.MANUAL) continue
                val full = PositionSync.full(pos.stockCode)
                val bars = runCatching {
                    db.dailySnapshotDao().getByCode(full, 120).sortedBy { it.date }
                }.getOrNull().orEmpty()
                val plan: PositionAdvice.TPlan = if (bars.size >= 25) {
                    val st = runCatching { PositionAdvice.boardState3(ctx, pos.stockCode) }.getOrNull()
                    PositionAdvice.tPlanFor(bars, 0.0, st?.label ?: "中线", mode)
                } else {
                    // 无日线上下文：退回全局比例（旧行为），单批执行不拆档
                    PositionAdvice.TPlan(mode, p.tQtyRatio.coerceIn(0.05, 1.0), 1,
                        p.tQtyRatio, 0.0, "无日线", "")
                }
                val fullRoll = isFullRollCode(ctx, pos.stockCode)
                if (fullRoll && pendingDefers.any {
                        it.optString("status") == "pending" &&
                            PositionSync.bare(it.optString("code")) == PositionSync.bare(pos.stockCode)
                    }) continue   // 已有 FULL_ROLL_DEFER 待补回 → 暂停新开卖单
                val keepOneLot = if (com.chin.stockanalysis.util.BoardUtils.isEtf(pos.stockCode)) 100 else 0
                val sellableQty = maxOf(0, pos.quantity - keepOneLot)
                // 满仓滚动：单次高抛/低吸 = 全部可卖持仓，有卖必买回，总股数不变；不拆批、不受动态分仓上限约束
                val rawQty = if (fullRoll) (sellableQty / 100) * 100 else
                    minOf(((pos.quantity * plan.ratio).toInt() / 100) * 100, (sellableQty / 100) * 100)
                val tierQty = ov.tierQty(high)
                val totalQty = ov.capQty(if (tierQty > 0) tierQty else rawQty)
                if (totalQty < 100) continue
                val tranches = if (fullRoll) listOf(totalQty) else splitTranches(totalQty, plan.trancheN, pos.quantity)
                if (tranches.isEmpty()) continue
                for ((ti, q) in tranches.withIndex()) {
                    items.add(Item(pos.stockCode, pos.stockName, "buy", q, low, high,
                        tranche = ti, trancheN = tranches.size, fullRoll = fullRoll))
                    // 高抛腿与低吸腿等量（滚动；解套模式=净仓位不增，不重仓加）
                    val sq = minOf(q, pos.quantity)
                    if (sq > 0) items.add(Item(pos.stockCode, pos.stockName, "sell", sq, low, high,
                        tranche = ti, trancheN = tranches.size, fullRoll = fullRoll))
                }
                Log.i(TAG, "做T计划 ${pos.stockCode}[$mode${if (fullRoll) "·满仓滚动" else ""}] 总${totalQty}股 分${tranches.size}批(${tranches.joinToString("/")})｜${plan.line}")
            }
            if (items.isEmpty()) {
                Log.i(TAG, "无做T计划区间（TPlanCache 为空），不生成计划")
                return@withContext 0
            }
            writePlan(ctx, date, p, items)
            Log.i(TAG, "✅ 次日做T自动计划 ${items.size} 条 → $date")
            items.size
        }

    private fun nextTradingDay(from: LocalDate = LocalDate.now()): String {
        var d = from.plusDays(1)
        while (d.dayOfWeek.value >= 6) d = d.plusDays(1)
        return d.toString()
    }

    private fun inTradingWindow(): Boolean {
        val now = LocalTime.now()
        if (LocalDate.now().dayOfWeek.value >= 6) return false
        val hm = now.hour * 60 + now.minute
        return (hm in (9 * 60 + 35)..(11 * 60 + 25)) || (hm in (13 * 60 + 5)..(14 * 60 + 55))
    }

    // ══════════════ 执行 ══════════════

    /**
     * 执行一次（盘中每 5 分钟调用）。返回成交笔数。
     *
     * 计划日期不等于今天 → 尝试用今天推来的做T区间即时重建（防止手机重启/离线漏生成）。
     */
    suspend fun runOnce(ctx: Context): Int = withContext(Dispatchers.IO) {
        if (!inTradingWindow()) return@withContext 0
        val today = LocalDate.now().toString()
        var (date, items) = readPlan(ctx)
        if (date != today || items.isEmpty()) {
            val built = buildPlanForToday(ctx, today)
            if (built == 0) return@withContext 0
            val r = readPlan(ctx)
            date = r.first
            items = r.second
        }
        val params = ReviewParamStore.load(ctx)
        val gw = TradingApi.get(ctx, TradeMode.VIRTUAL)
        if (gw is PaperTradingGateway) {
            // 用真实持仓播种虚拟账户，否则卖出腿会因「无持仓」被拒
            val pos = StockDatabase.getInstance(ctx).realPositionDao().getAllActive().map {
                TradePosition(code = it.stockCode, name = it.stockName, qty = it.quantity,
                    available = it.quantity, avgCost = it.avgBuyPrice, last = it.currentPrice)
            }
            try { gw.seedFromReal(pos) } catch (e: Exception) {
                Log.w(TAG, "播种虚拟账户失败: ${e.message}")
            }
        }
        var done = ordersToday(ctx)
        val nowMin = java.time.LocalTime.now().let { t -> t.hour * 60 + t.minute }
        val abandonCfg = fullRollAbandonCfg(ctx)
        // 满仓滚动 FULL_ROLL_DEFER 标记补回（默认关；与 PC qmt_order_monitor 同口径）
        val defers = readFullRollDefers(ctx)
        var deferChanged = false
        for (df in defers) {
            if (df.optString("status") != "pending") continue
            val dc = PositionSync.bare(df.optString("code"))
            val cap = df.optDouble("capPrice", 0.0)
            val qd = TradingApi.RealtimeQuoteProvider.quote(dc) ?: continue
            val mw = df.optInt("maxWait", abandonCfg.maxWait)
            val age = runCatching {
                java.time.temporal.ChronoUnit.DAYS.between(
                    LocalDate.parse(df.optString("date")), LocalDate.now()).toInt()
            }.getOrDefault(0)
            val forced = age >= mw
            if (!forced && (qd.price > cap || nowMin < 9 * 60 + 30 || nowMin > REVERSE_T_CUTOFF_MIN)) continue
            val nd = if (cap < 1) 3 else 2
            val bp = java.math.BigDecimal.valueOf(if (forced) qd.price * 1.003 else cap)
                .setScale(nd, java.math.RoundingMode.HALF_UP).toDouble()
            val order = TradeOrder(PositionSync.full(dc), "buy", df.optInt("qty", 0), bp,
                orderType = if (forced) "market" else "limit",
                reason = if (forced) "满仓滚动超期强制补回·FULL_ROLL_DEFER"
                         else "满仓滚动标记补回·FULL_ROLL_DEFER")
            val fl = runCatching { gw.submit(listOf(order), "full_roll_defer") }.getOrNull().orEmpty()
            val f0 = fl.firstOrNull()
            if (f0?.status == "filled" || f0?.status == "pending") {
                df.put("status", if (f0.status == "filled") "placed" else "pending")
                    .put("placedPrice", bp).put("placedAt", LocalDate.now().toString())
                deferChanged = true
                if (f0.status == "filled") {
                    PositionSync.applyFills(ctx, listOf(f0), mapOf(dc to df.optString("name", dc)))
                    addTodayBuy(ctx, dc, f0.qty)
                    done++
                }
            } else if (forced) {
                df.put("status", "forced_failed").put("placedPrice", bp)
                deferChanged = true
            }
        }
        if (deferChanged) writeFullRollDefers(ctx, defers)
        // 2026-12-23：做T下单前也看账户额度（持仓市值/总权益分层上限 + 可用现金）
        val tQuota = runCatching {
            val a = gw.account()
            val br = MarketBreadth.current(ctx)
            com.chin.stockanalysis.strategy.trade.PositionQuota.compute(a.total, a.marketValue, a.cash, br)
        }.getOrNull()
        val st2 = marketState3(ctx)     // 当日三态：决定低吸/高抛档位偏置
        val fillsAll = mutableListOf<TradeFill>()
        val lockedT = lockedBare(ctx)
        for (it in items) {
            if (it.status != "pending") continue
            // 满仓滚动截止强制买回（2026-12-26）：已成交高抛腿而对应低吸腿未成交，14:45 起豁免各准入闸
            // 按市价买回同等股数，保证总股数不变（与 PC qmt_order_monitor.decide_reverse_t full_roll 同口径）
            val forceBuyback = it.fullRoll && it.side == "buy" && nowMin >= REVERSE_T_CUTOFF_MIN &&
                items.any { o -> o.code == it.code && o.side == "sell" && o.status == "filled" }
            if (forceBuyback) {
                it.note = "满仓滚动·截止强制买回保总股数"
            }
            if (PositionSync.bare(it.code) in lockedT) {
                it.note = "🔒 已锁定（核心仓），程序不做T"
                continue
            }
            if (HoldMode.modeOf(ctx, it.code) == HoldMode.MANUAL) {
                it.status = "skipped"; it.note = "手动·不自动交易"
                continue
            }
            if (done >= MAX_ORDERS_PER_DAY) break
            val q = TradingApi.RealtimeQuoteProvider.quote(it.code)
            if (q == null) {
                it.note = "无实时行情，跳过（不回落缓存）"
                continue
            }
            // 2026-11-15 个股趋势闸 + 强共振闸（与 PC decide() 同口径）：
            // ① 低吸腿 require 个股 MA20 不下行（避免接飞刀）；② 做T 方向须与 买/卖共振 一致才触发。
            // 风控止损（autoRiskExit）不在此闸范围内，照常执行。
            val full = PositionSync.full(it.code)
            val snaps = runCatching {
                // 2026-11-20：统一消毒+排序——脏 high 会让共振假信号直接触发真实下单
                com.chin.stockanalysis.util.DailySnapshotSanitizer.sanitize(
                    StockDatabase.getInstance(ctx).dailySnapshotDao().getByCode(full, 120)
                        .sortedBy { it.date })
            }.getOrNull() ?: emptyList()
            // 2026-12-27 满仓滚动尾盘放弃买回：按 tick/近20日振幅自适应，支持 byCode 单票覆盖
            if (forceBuyback) {
                val abCfg = fullRollAbandonCfg(ctx, it.code)
                val sellPx = items.firstOrNull { o ->
                    o.code == it.code && o.side == "sell" && o.status == "filled"
                }?.filledPrice ?: 0.0
                val ab = resolveAbandon(abCfg, it.code, sellPx, snaps)
                if (ab != null && (q.price - sellPx) >= ab.first - 1e-9) {
                    val chg = (q.price / sellPx - 1.0) * 100.0
                    val cap = ab.second
                    defers.add(JSONObject()
                        .put("code", PositionSync.bare(it.code))
                        .put("name", it.name)
                        .put("qty", it.qty)
                        .put("sellPrice", sellPx)
                        .put("capPrice", cap)
                        .put("maxWait", ab.third)
                        .put("date", today)
                        .put("status", "pending")
                        .put("mark", "FULL_ROLL_DEFER"))
                    writeFullRollDefers(ctx, defers)
                    it.status = "deferred"
                    it.note = "满仓滚动·尾盘高于卖价%.3f元(%+.1f%%)→放弃当天买回 FULL_ROLL_DEFER(≤%.3f低点补回)".format(q.price - sellPx, chg, cap)
                    Log.i(TAG, it.note)
                    continue
                }
            }
            if (!forceBuyback && it.side == "buy" && snaps.size >= 25 && !ma20NotDown(snaps)) {
                it.status = "skipped"
                it.note = "个股MA20下行(趋势向下)，低吸腿暂缓"
                Log.d(TAG, "MA20闸跳过 ${it.code}: ${it.note}")
                continue
            }
            // 2026-11-16 大盘闸（PC _t_decision 同口径）：基准跌破 MA20 且无买点共振 → 弱势不做T。
            // 依据 docs/量化统计与算法手册.md §65（8.3 万事件）：基准站上 MA20 时 20 日做T 净 +3.44pp，
            // 跌破 MA20 时 −0.23pp（共振≥3 时 −0.71pp）—— 高抛后常回不来，做T 是负期望。
            val bgT = runCatching {
                com.chin.stockanalysis.strategy.gate.BenchGate.evaluate(ctx, it.code, "")
            }.getOrNull()
            if (!forceBuyback && bgT != null && !bgT.above && bgT.strength < 2) {
                it.status = "skipped"
                it.note = "大盘闸：${bgT.text}（弱势不做T）"
                Log.d(TAG, "大盘闸跳过做T ${it.code}: ${it.note}")
                continue
            }
            // 2026-11-27 PC _t_direction_gate.py 镜像：先定大盘/个股方向，再决定正T/反T。
            // 大盘跌+个股UP → 反T(先卖后买)只放行高抛腿；大盘涨+个股UP → 正T(先买后卖)只放行低吸腿。
            // 与 PC 同口径：日线不足/大盘20日<-8%/中轨向下+大盘跌/非10:00-14:45/四维未共振 → 停做。
            val idxSnaps = runCatching {
                com.chin.stockanalysis.util.DailySnapshotSanitizer.sanitize(
                    StockDatabase.getInstance(ctx).dailySnapshotDao().getByCode("sh000001", 70)
                        .sortedBy { it.date })
            }.getOrNull() ?: emptyList()
            val (sectorTrend, sectorName) = TDirectionGate.sectorTrendOf(ctx, full)
            val earlyOk = TDirectionGate.earlyAbsorbExempt(ctx, full)
            val dg = TDirectionGate.direction(snaps, idxSnaps,
                sectorTrend = sectorTrend, sectorName = sectorName, earlyAbsorbOk = earlyOk)
            if (!forceBuyback && !dg.allow) {
                it.status = "skipped"
                it.note = "方向闸：${dg.reason}"
                Log.d(TAG, "方向闸跳过做T ${it.code}: ${it.note}")
                continue
            }
            if (!forceBuyback && dg.prefer == "RTS" && it.side == "buy") {
                it.status = "skipped"
                it.note = "反T(先卖后买)：高抛后才低吸，低吸腿暂缓"
                continue
            }
            if (dg.prefer == "BUY" && it.side == "sell") {
                it.status = "skipped"
                it.note = "正T(先买后卖)：低吸后才高抛，高抛腿暂缓"
                continue
            }
            // 2026-12-26 做T前预检（PC t_preflight 同口径）：高开+T-1异动/MA5走弱才做反T；
            // 低开禁止反T（改正T）；平开/高开横盘观望（588170 243日实证，手册 §253 / 笔记第十四节）。
            val pf = runCatching {
                val today = LocalDate.now().toString()
                val stockT1 = snaps.filter { it.date < today }.map { it.close }
                if (stockT1.size < 6) return@runCatching null
                val todayBar = snaps.lastOrNull { it.date == today }
                if (todayBar == null || todayBar.open <= 0.0) return@runCatching null
                val (benchCode, _) = TPreflight.benchOf(full)
                val dao = StockDatabase.getInstance(ctx).dailySnapshotDao()
                val benchT1 = dao.getByCode(benchCode, 40).sortedBy { it.date }
                    .filter { it.date < today }.map { it.close }
                val shT1 = dao.getByCode("sh000001", 40).sortedBy { it.date }
                    .filter { it.date < today }.map { it.close }
                TPreflight.evaluate(full, stockT1, benchT1, shT1, todayBar.open, stockT1.last())
            }.getOrNull()
            if (!forceBuyback && pf != null) {
                val block = when {
                    it.side == "sell" && !pf.allowReverseT ->
                        "反T预检未过(${pf.mode}/${pf.gapKind}/${pf.regime})"
                    it.side == "buy" && pf.mode == "REVERSE_T" -> "高开反T日：高抛后再低吸，低吸腿暂缓"
                    it.side == "buy" && pf.mode == "NO_T" -> "预检观望(${pf.gapKind}/${pf.regime})"
                    else -> null
                }
                if (block != null) {
                    it.status = "skipped"
                    it.note = "做T预检：$block"
                    Log.d(TAG, "做T预检跳过 ${it.code}${it.side}: ${it.note}")
                    continue
                }
            }
            val res = if (snaps.size >= 35) runCatching {
                ResonanceAlgo.resonance(ResonanceAlgo.toBars(snaps))
            }.getOrNull() else null
            if (!forceBuyback && res != null) {
                val need = if (it.side == "buy") res.strongBuy else res.strongSell
                if (!need) {
                    it.status = "skipped"
                    it.note = "无强共振(" +
                            (if (it.side == "buy") "买${res.buyCount}/卖${res.sellCount}" else "卖${res.sellCount}/买${res.buyCount}") +
                            ")，强共振才触发做T"
                    Log.d(TAG, "强共振闸跳过 ${it.code}: ${it.note}")
                    continue
                }
            }
            // 2026-10-31 用户需求：「到真正操作时也要结合当时盘面，不能完全照搬前一天的想法」。
            // 因此触发档位不直接用 T-1 的 low/high，而是用**昨收 + 当日缺口 + 三态偏置**动态重算
            // （与 PC `_t_range.live_levels` 同口径），昨日区间只作 ±3% 护栏。
            val ampPct = if (it.low > 0 && it.high > it.low)
                (it.high - it.low) / it.low * 100 else 3.0
            val refPx = if (q.prevClose > 0) q.prevClose else q.price
            val gPct = ((q.price / refPx - 1) * 100).coerceIn(-3.0, 3.0)
            // 2026-11-14：档位算法统一到 TTiers（与解套页/信号页同一份），
            // 触发线用**区间内沿**（低吸上沿 / 高抛下沿），中间留空档，避免「买在高抛起点」。
            val lv = com.chin.stockanalysis.strategy.trade.ui.TTiers
                .levels(refPx, ampPct, st2.label, gPct)
            var buyLv = lv.buyHi
            var sellLv = lv.sellLo
            if (it.low > 0 && it.low * 0.97 < q.price) buyLv = maxOf(buyLv, it.low * 0.97)
            if (it.high > 0 && it.high * 1.03 > q.price) sellLv = minOf(sellLv, it.high * 1.03)
            // 2026-12-19 分仓滚动：第 i 批要价格比基准档再苛刻 0.3%/批 才触发（买更低/卖更高），
            // 首批基准触发 → 不一次性全卖/全买；同时受昨日区间 ±3% 护栏约束。
            val ti = it.tranche.coerceIn(0, 3)
            if (it.trancheN > 1 && ti > 0) {
                if (it.side == "buy") buyLv *= Math.pow(0.997, ti.toDouble())
                else sellLv *= Math.pow(1.003, ti.toDouble())
                if (it.low > 0) buyLv = maxOf(buyLv, it.low * 0.97)
                if (it.high > 0) sellLv = minOf(sellLv, it.high * 1.03)
            }
            if (buyLv >= q.price) buyLv = q.price * (1 - 0.3 / 100)
            if (sellLv <= q.price) sellLv = q.price * (1 + 0.3 / 100)
            val trigger = when (it.side) {
                "buy" -> q.price <= buyLv * (1 + params.buyTol)
                else -> q.price >= sellLv * (1 - params.sellTol)
            }
            if (!forceBuyback && !trigger) continue
            // 2026-12-19：条件概率做T择时（首次通过/风险率，资产 intraday_timing.json）：
            // 高抛腿触发时若「尚未拉升且剩余时段达 +1% 概率仍高」→ 暂缓卖出，等后续高概率时段再挂；
            // 其余情况（概率已衰减）照常按规则执行。买入腿不受影响（低吸提前成交无碍）。
            if (it.side == "sell") {
                val nowHH = java.time.LocalTime.now().format(
                    java.time.format.DateTimeFormatter.ofPattern("HH:mm"))
                val curGain = if (q.prevClose > 0) (q.price / q.prevClose - 1.0) * 100.0 else 0.0
                val ta = runCatching {
                    com.chin.stockanalysis.strategy.trade.IntradayTiming
                        .shouldWait(ctx, nowHH, curGain, st2.label)
                }.getOrNull()
                if (ta != null && ta.ok && ta.wait) {
                    it.note = ta.line
                    Log.d(TAG, "择时等待高抛 ${it.code}: ${ta.line}")
                    continue
                }
            }
            // 2026-12-22 T纪律闸（镜像 PC）：单票每日2次 / 差价<1.5%不触发 / 单日亏损后停手
            val tBlock = if (!forceBuyback) TTradeDiscipline.checkPlan(ctx, it.code, buyLv, sellLv) else null
            if (tBlock != null) {
                it.status = "skipped"
                it.note = "T纪律：$tBlock"
                Log.d(TAG, "T纪律闸跳过 ${it.code}${it.side}: $tBlock")
                continue
            }
            val qty = if (it.side == "buy") it.qty else capSellQty(ctx, it.code, it.qty)
            if (qty <= 0) {
                it.status = "skipped"; it.note = "无可卖数量"
                continue
            }
            if (!forceBuyback && it.side == "buy" && tQuota != null) {
                val (okBuy, whyBuy) = com.chin.stockanalysis.strategy.trade.PositionQuota
                    .checkBuy(tQuota, qty * q.price)
                if (!okBuy) {
                    it.status = "skipped"; it.note = "仓位额度：$whyBuy"
                    Log.d(TAG, "额度闸跳过 ${it.code} 买腿: $whyBuy")
                    continue
                }
            }
            val order = TradeOrder(
                code = PositionSync.full(it.code), side = it.side, qty = qty,
                price = if (forceBuyback) q.price * 1.003 else q.price,
                orderType = if (forceBuyback) "market" else "limit",
                reason = if (forceBuyback) "满仓滚动截止强制买回·保总股数"
                         else "auto_t_plan ${it.side}区间[%.2f~%.2f]".format(it.low, it.high)
            )
            val fills = try { gw.submit(listOf(order), "auto_t_plan") } catch (e: Exception) {
                Log.w(TAG, "下单异常 ${it.code}: ${e.message}")
                it.status = "rejected"; it.note = e.message ?: "exception"
                continue
            }
            val f = fills.firstOrNull()
            when (f?.status) {
                "filled" -> {
                    it.status = "filled"; it.filledPrice = f.price
                    it.filledQty = f.qty; it.note = "成交"
                    runCatching { TTradeDiscipline.recordFill(ctx, it.code, it.side, f.price) }
                    fillsAll.add(f); done++
                }
                // 2026-11-18 审查修 P0：旧版只改 note、status 仍 "pending" →
                // 下一轮(5分钟后)同一条目再次 submit，累积多笔同向在途委托。
                // 改为 "submitted" 状态：已挂单未成交不再重复提交（超时撤单重挂留给专门流程）。
                "pending" -> {
                    it.status = "submitted"
                    it.note = "限价已挂单，等待成交（不重复提交）"
                }
                else -> {
                    it.status = "rejected"; it.note = f?.error ?: "未知原因"
                }
            }
        }
        if (fillsAll.isNotEmpty()) {
            PositionSync.applyFills(ctx, fillsAll, items.associate { it.code to it.name })
            // §112① 买入成交累加今仓（T+1 当日不可卖）；卖出成交累加当日已卖（dailyMaxSellQty）
            fillsAll.filter { it.status == "filled" && it.side == "buy" }.forEach {
                addTodayBuy(ctx, it.code, it.qty)
            }
            fillsAll.filter { it.status == "filled" && it.side == "sell" }.forEach {
                addTodaySell(ctx, it.code, it.qty)
            }
            saveOrdersToday(ctx, done)
            writePlan(ctx, date, params, items)
            runCatching {
                val txt = fillsAll.joinToString("\n") {
                    "%s %s %d股 @%.2f（%s）".format(it.code, if (it.side == "buy") "买入" else "卖出",
                        it.qty, it.price, it.reason)
                }
                TradeNotifier.send(ctx, "✅ 自动做T成交 ${fillsAll.size} 笔", txt,
                    tag = "auto_t_${today}", kind = TradeNotifier.KIND_T_TRADE)
            }
        } else {
            writePlan(ctx, date, params, items)
        }
        fillsAll.size
    }

    private suspend fun buildPlanForToday(ctx: Context, today: String): Int {
        val n = buildNextDay(ctx)   // 复用同一套区间构建逻辑（写入的 date 由调用方覆盖）
        if (n <= 0) return 0
        // 把计划日期改成今天，便于 runOnce 直接消费
        val (_, items) = readPlan(ctx)
        writePlan(ctx, today, ReviewParamStore.load(ctx), items)
        return items.size
    }

    private suspend fun capSellQty(ctx: Context, code: String, want: Int): Int {
        val b = PositionSync.bare(code)
        val pos = StockDatabase.getInstance(ctx).realPositionDao().getAllActive()
            .firstOrNull { PositionSync.bare(it.stockCode) == b }
        val held = pos?.quantity ?: 0
        // §112① T+1：今日买入的股份当日不可卖，可卖量 = 持仓 - 今仓买入量
        val todayBought = todayBuys(ctx)[b] ?: 0
        val sellable = maxOf(0, held - todayBought)
        // 2026-11-29 §139：长线/吃息未到期不清仓，至少保留一手（100股）。
        // 单点覆盖 autoDynamicRisk / autoWavePeakSell / autoTrimOverflow。
        val per = pos?.periodType.orEmpty()
        val longHold = per.contains("Long") || per.contains("Mid") ||
                per.contains("长线") || per.contains("中长") ||
                per.contains("Div") || per.contains("息")
        // 2026-12-27 个股「当日最多卖出」硬上限（与 PC rolling_t._sold_today 同口径）
        val ov = TPersonalOverride.of(ctx, code)
        val wantCapped = if (ov.dailyMaxSellQty > 0) {
            minOf(want, maxOf(0, ov.dailyMaxSellQty - (todaySells(ctx)[b] ?: 0)))
        } else want
        // 2026-12-19 用户口径：ETF 无论如何保留一手（100股）以便持续监听、有机会做波段。
        if (longHold || com.chin.stockanalysis.util.BoardUtils.isEtf(code)) {
            if (sellable <= 100) return 0
            return minOf(wantCapped, sellable - 100)
        }
        return minOf(wantCapped, sellable)
    }

    /** 当日各票已成交卖出股数（跨日自动清零，与 todayBuys 共用状态文件）。 */
    private fun todaySells(ctx: Context): Map<String, Int> = try {
        val f = stateFile(ctx)
        if (!f.exists()) emptyMap() else {
            val o = JSONObject(f.readText())
            if (o.optString("date") != LocalDate.now().toString()) emptyMap()
            else {
                val m = o.optJSONObject("todaySells")
                if (m == null) emptyMap() else m.keys().asSequence().associate { k -> k to m.optInt(k, 0) }
            }
        }
    } catch (_: Exception) { emptyMap() }

    /** 卖出成交后累加当日已卖（用于 dailyMaxSellQty）。 */
    private fun addTodaySell(ctx: Context, code: String, qty: Int) {
        if (qty <= 0) return
        updateTodayState(ctx, sellCode = code, sellQty = qty)
    }

    /** §112① 今日各票买入股数（跨日自动清零，与 ordersToday 同一状态文件）。 */
    private fun todayBuys(ctx: Context): Map<String, Int> = try {
        val f = stateFile(ctx)
        if (!f.exists()) emptyMap() else {
            val o = JSONObject(f.readText())
            if (o.optString("date") != LocalDate.now().toString()) emptyMap()
            else {
                val m = o.optJSONObject("todayBuys")
                if (m == null) emptyMap() else m.keys().asSequence().associate { k -> k to m.optInt(k, 0) }
            }
        }
    } catch (_: Exception) { emptyMap() }

    /** 买入成交后累加今仓（卖出不变）。 */
    private fun addTodayBuy(ctx: Context, code: String, qty: Int) {
        if (qty <= 0) return
        updateTodayState(ctx, buyCode = code, buyQty = qty)
    }

    /** 单文件原子合并：保留 orders / newBuys / todayBuys / todaySells，避免互相覆盖。 */
    private fun updateTodayState(
        ctx: Context, buyCode: String? = null, buyQty: Int = 0,
        sellCode: String? = null, sellQty: Int = 0,
    ) {
        try {
            val f = stateFile(ctx)
            val old = if (f.exists()) runCatching { JSONObject(f.readText()) }.getOrNull() else null
            val sameDay = old?.optString("date") == LocalDate.now().toString()
            val merged = JSONObject().apply {
                put("date", LocalDate.now().toString())
                put("orders", if (sameDay) old!!.optInt("orders", 0) else 0)
                put("newBuys", if (sameDay) old!!.optInt("newBuys", 0) else 0)
                val tb = JSONObject()
                val ts = JSONObject()
                if (sameDay) {
                    old!!.optJSONObject("todayBuys")?.let { src ->
                        src.keys().forEach { tb.put(it, src.optInt(it, 0)) }
                    }
                    old!!.optJSONObject("todaySells")?.let { src ->
                        src.keys().forEach { ts.put(it, src.optInt(it, 0)) }
                    }
                }
                if (buyCode != null && buyQty > 0) {
                    val b = PositionSync.bare(buyCode)
                    tb.put(b, tb.optInt(b, 0) + buyQty)
                }
                if (sellCode != null && sellQty > 0) {
                    val b = PositionSync.bare(sellCode)
                    ts.put(b, ts.optInt(b, 0) + sellQty)
                }
                put("todayBuys", tb)
                put("todaySells", ts)
            }
            atomicWrite(f, merged.toString())
        } catch (_: Exception) { }
    }

    // 当日已下单计数（简单落盘，防重启后重复）
    private fun stateFile(ctx: Context) = File(ctx.filesDir, STATE_FILE)

    /**
     * 2026-11-19：状态文件原子写（temp + rename）。
     * 直接 writeText 若中途崩溃/被系统杀死会留下半截 JSON，读侧 catch 后返回 0
     * → 当日计数丢失 → 重复下单。temp 写完整再 rename 保证文件要么旧值要么新值。
     */
    private fun atomicWrite(f: File, text: String) {
        val tmp = File(f.parentFile, f.name + ".tmp")
        try {
            tmp.writeText(text)
            if (f.exists() && !f.delete()) {
                // 删除失败（Windows 文件占用）时退回直接写，至少不丢本次状态
                f.writeText(text); return
            }
            if (!tmp.renameTo(f)) f.writeText(text)
        } catch (_: Exception) {
            try { f.writeText(text) } catch (_: Exception) {}
        } finally {
            try { if (tmp.exists()) tmp.delete() } catch (_: Exception) {}
        }
    }

    private fun ordersToday(ctx: Context): Int = try {
        val f = stateFile(ctx)
        if (!f.exists()) 0 else {
            val o = JSONObject(f.readText())
            if (o.optString("date") == LocalDate.now().toString()) o.optInt("orders", 0) else 0
        }
    } catch (_: Exception) { 0 }

    private fun saveOrdersToday(ctx: Context, n: Int) {
        try {
            // 2026-11-18 审查修 P0：旧版只写 date/orders，覆盖掉 newBuys 字段 →
            // runOnce 成交后 newBuys 清零 → autoBuyNew 每轮可再买 3 只，一天 20+ 只远超上限。
            // 必须先读旧 JSON 合并，保留 newBuys。
            val f = stateFile(ctx)
            val old = if (f.exists()) runCatching { JSONObject(f.readText()) }.getOrNull() else null
            val sameDay = old?.optString("date") == LocalDate.now().toString()
            val merged = JSONObject().apply {
                put("date", LocalDate.now().toString())
                put("orders", n)
                put("newBuys", if (sameDay) old!!.optInt("newBuys", 0) else 0)
                put("todayBuys", if (sameDay) old!!.optJSONObject("todayBuys") else null)
                put("todaySells", if (sameDay) old!!.optJSONObject("todaySells") else null)
            }
            atomicWrite(f, merged.toString())
        } catch (_: Exception) { }
    }

    // ══════════════ 自动买入新票（2026-10-31 用户口径） ══════════════

    /** 每日最多新增买入只数（用户口径：最多 3 只）。 */
    private const val MAX_NEW_BUYS_PER_DAY = 3

    /** 2026-11-27 用户定稿（与 PC auto_trader 对齐）：资金5万、6层仓=3万、最多3只、单票≤20%。 */
    private const val MAX_TOTAL_POSITIONS = 3
    private const val MAX_POSITION_RATIO = 0.60     // 6/10 层 → 5万×0.6=3万
    private const val MAX_SINGLE_RATIO = 0.20       // 单票≤1万

    /**
     * 2026-12-19：持仓超标（已持 ≥3 只 或 市值 ≥6 层仓）/熔断等导致 autoBuyNew 不建仓时，
     * 把当日选股候选落 filesDir/pick_patrol.json（按 date+code 去重）→ TPatrolFragment 显示
     * 「选股仅巡诊」统计（未买入也按 D+1~D+5 最高价回看，口径同 PickSignalLedger 成功=≥+0.1%）。
     */
    private suspend fun recordPickPatrol(
        ctx: Context, reason: String,
        cands: List<com.chin.stockanalysis.stock.database.AiSelectedStockEntity>, heldCount: Int
    ) {
        runCatching {
            // 2026-12-19 用户口径：改用 Room 数据库 pick_patrol 表（按日期存，便于搜索/回看），不再写 json 文件
            val dao = StockDatabase.getInstance(ctx).pickPatrolDao()
            val today = LocalDate.now().toString()
            val existing = dao.codesOn(today).toHashSet()
            val picks = cands.filter { isMainBoard(it.stockCode) }
                .distinctBy { PositionSync.bare(it.stockCode) }
                .sortedByDescending { it.score }.take(10)
            val rows = ArrayList<PickPatrolEntity>()
            for (c in picks) {
                val b = PositionSync.bare(c.stockCode)
                if (b.isBlank() || !existing.add(b)) continue
                rows.add(PickPatrolEntity(date = today, code = b, name = c.stockName,
                    score = c.score, price = c.buyPrice, reason = reason, held = heldCount))
            }
            if (rows.isNotEmpty()) dao.insertAll(rows)
            dao.pruneBefore(LocalDate.now().minusDays(90).toString())
        }
    }

    /** 单票仓位占**可动用资金**的比例，按大盘三态自适应（用户：仓位我自己按行情定）。 */
    private const val PCT_STRONG = 0.15
    private const val PCT_MID = 0.10
    private const val PCT_BOTTOM = 0.05

    data class MarketState(val label: String, val pct: Double, val note: String)

    /**
     * 大盘三态（与 PC `_market_env.state3` **同阈值**，跨端口径一致）：
     * · 跌透：近5日 ≤ -4%，或 收盘<MA60 且 60日位置≤20% 且 近20日 ≤ -5%
     * · 强势：收盘 > MA20 > MA60 且 近20日 ≥ +3%
     * · 其余：中线
     */
    suspend fun marketState3(ctx: Context): MarketState = withContext(Dispatchers.IO) {
        try {
            val dao = StockDatabase.getInstance(ctx).dailySnapshotDao()
            var bars = com.chin.stockanalysis.util.DailySnapshotSanitizer.sanitize(
                dao.getByCode("sh000001", 70).sortedBy { it.date })
            if (bars.size < 25) bars = com.chin.stockanalysis.util.DailySnapshotSanitizer.sanitize(
                dao.getByCode("sh000300", 70).sortedBy { it.date })
            if (bars.size < 25) return@withContext MarketState("中线", PCT_MID, "指数数据不足")
            val cl = bars.map { it.close }
            val c = cl.last()
            if (c <= 0) return@withContext MarketState("中线", PCT_MID, "指数收盘缺失")
            fun chg(n: Int): Double {
                if (cl.size <= n || cl[cl.size - 1 - n] <= 0) return 0.0
                return (c / cl[cl.size - 1 - n] - 1) * 100
            }
            val chg5 = chg(5)
            val chg20 = chg(20)
            val ma20 = if (cl.size >= 20) cl.takeLast(20).average() else 0.0
            val ma60 = if (cl.size >= 60) cl.takeLast(60).average() else 0.0
            val win = cl.takeLast(if (cl.size >= 60) 60 else cl.size)
            val lo = win.min(); val hi = win.max()
            val pos = if (hi > lo) (c - lo) / (hi - lo) * 100 else 50.0
            return@withContext when {
                chg5 <= -4.0 || (ma60 > 0 && c < ma60 && pos <= 20 && chg20 <= -5.0) ->
                    MarketState("跌透", PCT_BOTTOM, "跌透：左侧小仓分批，只做T不追")
                (ma20 > 0 && ma60 > 0 && c > ma20 && ma20 > ma60 && chg20 >= 3.0) ->
                    MarketState("强势", PCT_STRONG, "强势：可加仓但忌追高")
                else -> MarketState("中线", PCT_MID, "中线：正常仓位，涨减跌吸")
            }
        } catch (e: Exception) {
            MarketState("中线", PCT_MID, "判定异常，按中线处理")
        }
    }

    /** 个股 MA20 不下行（APK 镜像 PC decide 的 _ma20_not_down）：当前 MA20 >= 5 日前 MA20。
     *  snaps 为降序（最新在前），函数内反转成升序再算 MA。数据不足 → 返回 true（保守放行）。 */
    private fun ma20NotDown(snaps: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>): Boolean {
        if (snaps.size < 25) return true
        val closes = snaps.asReversed().map { it.close }   // 降序 → 升序
        if (closes.size < 25) return true
        val maNow = closes.takeLast(20).average()
        val maPrev = closes.dropLast(5).takeLast(20).average()
        return maNow >= maPrev
    }

    /**
     * 2026-11-29：已持有票的「右侧突破加仓」准入（用户口径：浮盈右侧加，暴跌期越跌越买禁止）。
     * 条件：浮盈≥3% + 现价>MA20>MA60 + MA20上行 + 浮盈未超6%（超过则不在加仓窗口，避免追顶）。
     */
    private suspend fun canAddOnRightSide(ctx: Context, fullCode: String, avgCost: Double): Boolean {
        if (avgCost <= 0) return false
        val q = TradingApi.RealtimeQuoteProvider.quote(fullCode) ?: return false
        val gain = (q.price / avgCost - 1) * 100
        if (gain < 3 || gain > 6) return false
        val closes = runCatching {
            StockDatabase.getInstance(ctx).dailySnapshotDao().getByCode(fullCode, 60)
                .sortedBy { it.date }.map { it.close.toDouble() }
        }.getOrNull().orEmpty()
        if (closes.size < 60) return false
        val ma20 = closes.takeLast(20).average()
        val ma60 = closes.takeLast(60).average()
        val ma20Prev = closes.dropLast(5).takeLast(20).average()
        return q.price > ma20 && ma20 > ma60 && ma20 >= ma20Prev
    }

    /**
     * 自动买入：从 AI 精选（复盘入选）挑票，按三态仓位比例买入。
     * 新票照买；已持有票仅【浮盈≥3%+右侧突破】才加仓（2026-11-29 改，原一律禁买误杀浮盈票）。
     *
     * 硬约束：① 每日最多 [MAX_NEW_BUYS_PER_DAY] 只；② 已持有票须过右侧加仓闸；
     * ③ 只认实时行情；④ 买入后即时回写 real_positions + T+1 台账；⑤ 单票≤20%/总仓≤60%/持仓≤3只。
     * @return 实际成交笔数
     */
    suspend fun autoBuyNew(ctx: Context): Int = withContext(Dispatchers.IO) {
        if (!inTradingWindow()) return@withContext 0
        val today = LocalDate.now().toString()
        var bought = newBuysToday(ctx)
        if (bought >= MAX_NEW_BUYS_PER_DAY) return@withContext 0
        val db = StockDatabase.getInstance(ctx)
        // 2026-11-29：held 保留完整持仓对象，供「右侧突破加仓」判浮盈用（原仅 code set 导致一律禁买）
        val heldPos = db.realPositionDao().getAllActive()
            .associateBy { PositionSync.bare(it.stockCode) }
        val held = heldPos.keys
        // 候选：今日 AI 精选 → 近 3 日精选（按分数降序）
        var cands = db.aiSelectedStockDao().getByDate(today)
        if (cands.isEmpty()) {
            val minDate = LocalDate.now().minusDays(3).toString()
            cands = db.aiSelectedStockDao().getRecentDays(minDate)
        }
        if (cands.isEmpty()) {
            Log.i(TAG, "自动买入：无 AI 精选候选，跳过")
            return@withContext 0
        }
        val st = marketState3(ctx)
        val gw = TradingApi.get(ctx, TradeMode.VIRTUAL)
        if (gw is PaperTradingGateway) {
            runCatching {
                gw.seedFromReal(db.realPositionDao().getAllActive().map {
                    TradePosition(code = it.stockCode, name = it.stockName, qty = it.quantity,
                        available = it.quantity, avgCost = it.avgBuyPrice, last = it.currentPrice)
                })
            }
        }
        val cash = runCatching { gw.account().cash }.getOrDefault(0.0)
        if (cash <= 0) {
            Log.i(TAG, "自动买入：虚拟盘可用资金 0，跳过")
            return@withContext 0
        }
        // 2026-12-23：仓位上限按市场宽度分层（冰点80/偏冷65/中性50/偏热40/沸点30），与 PC position_quota 同口径
        val brCap = runCatching { MarketBreadth.current(ctx) }.getOrNull()
        val tierCap = com.chin.stockanalysis.strategy.trade.PositionQuota.tierCap(brCap?.regime ?: "")
        val capLabel = if (brCap != null && brCap.ok) "宽度${brCap.regime}" else "宽度未知"
        // 2026-11-27 与 PC auto_trader 对齐的仓位纪律：最多3只 + 分层仓位上限 + 单票≤20%(1万)
        if (held.size >= MAX_TOTAL_POSITIONS) {
            Log.i(TAG, "自动买入：已持 ${held.size} 只 ≥ 上限 $MAX_TOTAL_POSITIONS，跳过（选股信号仅巡诊不建仓）")
            recordPickPatrol(ctx, "持仓超标 ${held.size}/${MAX_TOTAL_POSITIONS}·仅巡诊", cands, held.size)
            return@withContext 0
        }
        val capital = TradingApi.INITIAL_CASH
        val maxTotalValue = capital * tierCap
        val maxSingleValue = capital * MAX_SINGLE_RATIO
        val curValue = runCatching {
            db.realPositionDao().getAllActive().sumOf { it.quantity * it.currentPrice }
        }.getOrDefault(0.0)
        if (curValue >= maxTotalValue) {
            Log.i(TAG, "自动买入：当前持仓市值 %.0f ≥ 6层仓上限 %.0f，跳过（选股信号仅巡诊不建仓）".format(curValue, maxTotalValue))
            recordPickPatrol(ctx, "仓位超标 %.0f/%.0f（${capLabel}上限%.0f%%）·仅巡诊".format(curValue, maxTotalValue, tierCap * 100), cands, held.size)
            return@withContext 0
        }
        // 2026-11-20 暴跌熔断：熔断中停止一切新买入（清仓由 autoRiskExit 执行）
        val csBuy = crashState(ctx, hasSignal = cands.isNotEmpty())
        if (csBuy.halted || csBuy.clear) {
            Log.i(TAG, "[CrashCircuit] 熔断中，停止自动买入: ${csBuy.reason}")
            return@withContext 0
        }
        // 2026-11-21 BB家族变盘闸：向下变盘暂停买入（向上变盘放行）
        // 2026-11-27 修：原代码缺此右花括号，BB闸被包在熔断 if 内、return 后恒不可达（死代码）。
        try {
            val bbVar = com.chin.stockanalysis.strategy.techsignal.BBFamily.variantRisk(
                StockDatabase.getInstance(ctx).dailySnapshotDao().getByCode("sh000001", 120)
            )
            if (bbVar.risk == "down" || bbVar.risk == "squeeze") {
                Log.i(TAG, "[BBFamily] ${bbVar.reason}，暂停自动买入")
                return@withContext 0
            }
        } catch (e: Exception) { /* BB闸失败不阻塞 */ }
        // 2026-11-14 §64 ③：单票预算改为**按该票所属板块指数**三态（688→科创50 / 300,301→创业板 /
        //   其余→上证），在下面循环里逐票算；`st` 仅作全市场兜底与通知文案。
        // 2026-11-29 用户定口径：A表③原意是「浮亏禁加仓」，旧实现 .filter{!in held} 把所有已持有票
        //   一律禁买（连浮盈右侧突破也误杀）。改为：新票照买；已持有票仅当【浮盈≥3% + 现价>MA20>MA60
        //   + MA20上行 + 有新共振信号(在 cands 里)】才允许右侧加仓。暴跌期越跌越买被明令禁止。
        // 2026-11-22 §66 范式：PC=BB+Wave排序；APK无BB分，按 score + wave历史加权近似同口径
        // 2026-11-22 §78：只买主板
        val picks = cands.sortedByDescending { it.score + (if (PositionSync.bare(it.stockCode) in waveTop) 5 else 0) }
            .filter { isMainBoard(it.stockCode) }
            .distinctBy { PositionSync.bare(it.stockCode) }
            .take(MAX_NEW_BUYS_PER_DAY - bought)  // 已持有票的右侧加仓闸在下方循环内做（suspend判定）
        val fillsAll = mutableListOf<TradeFill>()
        val names = HashMap<String, String>()
        for (c in picks) {
            // 2026-11-29：已持有票须过「浮盈≥3%+右侧突破」闸才加仓；新票直接放行
            val heldForThis = heldPos[PositionSync.bare(c.stockCode)]
            if (heldForThis != null && !canAddOnRightSide(ctx, c.stockCode, heldForThis.avgBuyPrice)) {
                Log.i(TAG, "自动买入：${c.stockName}(${c.stockCode}) 已持有但未过右侧加仓闸（浮亏或趋势未确认）→ 跳过")
                continue
            }
            // 2026-11-16 大盘闸（PC smalltools/_bench_gate.py 镜像）：基准不走强就不建仓
            val bg = com.chin.stockanalysis.strategy.gate.BenchGate
                .evaluate(ctx, c.stockCode, c.stockName)
            if (!bg.allow) {
                Log.i(TAG, "自动买入：${c.stockName}(${c.stockCode}) 大盘闸拦截 → ${bg.text}")
                continue
            }
            val q = TradingApi.RealtimeQuoteProvider.quote(c.stockCode) ?: continue
            // §64 ③：仓位系数按该票所属板块指数三态（创业板下行的票不该按上证"强势"给 15%）
            val bst = com.chin.stockanalysis.strategy.trade.PositionAdvice.boardState3(ctx, c.stockCode)
            // 单票限额 = min(三态比例预算, 总仓剩余额度, 单票20%上限, 可用现金)
            val budget = minOf(cash * bst.pct, maxSingleValue, maxTotalValue - curValue, cash)
            val qty = ((budget / q.price) / 100).toInt() * 100
            if (qty < 100) continue
            val order = TradeOrder(
                code = PositionSync.full(c.stockCode), side = "buy", qty = qty,
                price = q.price, orderType = "limit",
                reason = "auto_new ${bst.idxName}${bst.label} 仓位${(bst.pct * 100).toInt()}% 精选分${c.score}"
            )
            val f = runCatching { gw.submit(listOf(order), "auto_new") }.getOrNull()
                ?.firstOrNull() ?: continue
            if (f.status == "filled") {
                fillsAll.add(f)
                names[PositionSync.full(c.stockCode)] = c.stockName
                bought++
            } else {
                Log.i(TAG, "自动买入未成交 ${c.stockCode}: ${f.status} ${f.error}")
            }
            if (bought >= MAX_NEW_BUYS_PER_DAY) break
        }
        if (fillsAll.isNotEmpty()) {
            PositionSync.applyFills(ctx, fillsAll, names)
            // 2026-11-28 P0修：autoBuyNew 的买入也要进 T+1 台账（否则当日买入当日可被卖出）
            fillsAll.filter { it.status == "filled" && it.side == "buy" }.forEach {
                addTodayBuy(ctx, it.code, it.qty)
            }
            saveNewBuysToday(ctx, bought)
            runCatching {
                val txt = fillsAll.joinToString("\n") {
                    "%s %d股 @%.2f（%s 仓位%.0f%%）".format(
                        names[it.code] ?: it.code, it.qty, it.price, st.label, st.pct * 100)
                }
                TradeNotifier.send(ctx, "✅ 自动买入新票 ${fillsAll.size} 只（${st.label}）", txt,
                    tag = "auto_new_$today", kind = TradeNotifier.KIND_AUTOQUANT)
            }
        }
        fillsAll.size
    }

    // ══════════════ 自动减仓：止损 / 止盈（2026-10-31 用户「自由加仓减仓」的减仓侧） ══════════════

    private const val RISK_STATE = "auto_risk_state.json"
    /** §112⑥ 日内止损≥3次熔断（账户级，与/大盘 CrashCircuit 独立）。 */
    private const val MAX_DAILY_STOPS = 3

    /**
     * 逐票检查持仓盈亏，按复盘参数自动减仓（**每票每日只动作一次**）：
     * · 浮亏 ≤ stopLossPct（默认 -3%）→ 清仓（与 `_sl_tune` 结论一致：短线紧止损把期望从 +0.72% 拉到 +3.3%）
     * · 浮盈 ≥ takeProfitPct（默认 +3%）→ 减半仓（留半仓让利润奔跑）
     * 只用实时价；取不到就跳过（不回落缓存）。成交自动回写 real_positions。
     */
    /** 2026-11-20：读科创50/创业板日K判断熔断；状态存 SharedPreferences（跨轮次）。 */
    private suspend fun crashState(ctx: Context, hasSignal: Boolean = false): CrashCircuit.Result {
        val dao = StockDatabase.getInstance(ctx).dailySnapshotDao()
        suspend fun idx(codes: List<String>): List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity> {
            for (c in codes) {
                val full = com.chin.stockanalysis.strategy.trade.trading.PositionSync.full(c)
                val snaps = dao.getByCode(full, 80)
                if (snaps.size >= 6) return snaps.sortedBy { it.date }
            }
            return emptyList()
        }
        val kc = idx(listOf("sh000688", "000688"))
        val cy = idx(listOf("sz399006", "399006"))
        val sp = ctx.getSharedPreferences("auto_trade_state", Context.MODE_PRIVATE)
        val halted = sp.getBoolean("crash_halted", false)
        // 2026-11-21 BB乖离率(BIAS6)(BIAS6)闸：BB SELL清仓/BUY放行，与PC同口径
        val bbSig = try {
            com.chin.stockanalysis.strategy.techsignal.HuabaoBB.signal(kc, n = 6)
        } catch (e: Exception) { null }
        return CrashCircuit.state(kc, cy, hasSignal = hasSignal, prevHalted = halted, bbAction = bbSig)
    }

    suspend fun autoRiskExit(ctx: Context): Int = withContext(Dispatchers.IO) {
        if (!inTradingWindow()) return@withContext 0
        val p = ReviewParamStore.load(ctx)
        val db = StockDatabase.getInstance(ctx)
        val held = db.realPositionDao().getAllActive().filter { it.quantity > 0 && it.avgBuyPrice > 0 }
        if (held.isEmpty()) return@withContext 0
        val locked = lockedBare(ctx)
        // 2026-11-20 暴跌熔断：立刻清仓（非减仓），覆盖止损/止盈
        val cs = crashState(ctx)
        val spCrash = ctx.getSharedPreferences("auto_trade_state", Context.MODE_PRIVATE)
        spCrash.edit().putBoolean("crash_halted", cs.halted).apply()
        if (cs.clear && cs.halted) {
            val gwCrash = TradingApi.get(ctx, TradeMode.VIRTUAL)
            if (gwCrash is PaperTradingGateway) {
                gwCrash.seedFromReal(held.map {
                    TradePosition(code = it.stockCode, name = it.stockName, qty = it.quantity,
                        available = it.quantity, avgCost = it.avgBuyPrice, last = it.currentPrice)
                })
            }
            var n = 0
            val fillsCrash = mutableListOf<TradeFill>()
            val namesCrash = HashMap<String, String>()
            for (pos in held) {
                if (PositionSync.bare(pos.stockCode) in locked) continue
                if (HoldMode.modeOf(ctx, pos.stockCode) == HoldMode.MANUAL) continue
                val q = TradingApi.RealtimeQuoteProvider.quote(pos.stockCode) ?: continue
                // 2026-12-19：ETF 熔断清仓也保留一手（100股）
                val isEtfCrash = com.chin.stockanalysis.util.BoardUtils.isEtf(pos.stockCode)
                val qtyCrash = if (isEtfCrash) pos.quantity - 100 else pos.quantity
                if (qtyCrash < 100) continue
                val ord = TradeOrder(code = PositionSync.full(pos.stockCode), side = "sell", qty = qtyCrash,
                    price = q.price, orderType = "limit", reason = "熔断清仓:${cs.reason}")
                val f = runCatching { gwCrash.submit(listOf(ord), "crash_circuit") }.getOrNull()?.firstOrNull()
                if (f != null && f.status == "filled") { fillsCrash.add(f); namesCrash[PositionSync.full(pos.stockCode)] = pos.stockName; n++ }
            }
            if (fillsCrash.isNotEmpty()) PositionSync.applyFills(ctx, fillsCrash, namesCrash)
            Log.w(TAG, "[CrashCircuit] 熔断清仓 $n 只: ${cs.reason}")
            return@withContext n
        }
        val acted = riskState(ctx)
        // §112⑥ 账户级日内熔断：当日止损≥3次，本日不再自动卖/买
        val dailyStops = (acted["_stopCount"] ?: "0").toIntOrNull() ?: 0
        if (dailyStops >= MAX_DAILY_STOPS) {
            Log.w(TAG, "[DailyCircuit] 日内止损 $dailyStops 次≥$MAX_DAILY_STOPS，今日停止自动交易")
            return@withContext 0
        }
        val gw = TradingApi.get(ctx, TradeMode.VIRTUAL)
        if (gw is PaperTradingGateway) {
            runCatching {
                gw.seedFromReal(held.map {
                    TradePosition(code = it.stockCode, name = it.stockName, qty = it.quantity,
                        available = it.quantity, avgCost = it.avgBuyPrice, last = it.currentPrice)
                })
            }
        }
        val fills = mutableListOf<TradeFill>()
        val names = HashMap<String, String>()
        val today = LocalDate.now().toString()
        for (pos in held) {
            // 2026-11-28 P2修：单轮内也要检查日内熔断，避免一轮连开多笔突破上限
            if ((acted["_stopCount"] ?: "0").toIntOrNull() ?: 0 >= MAX_DAILY_STOPS) {
                Log.w(TAG, "[DailyCircuit] 单轮内已达 $MAX_DAILY_STOPS 次止损，停止本轮")
                break
            }
            val bare = PositionSync.bare(pos.stockCode)
            if (bare in locked) continue                // 🔒 锁定仓：程序不碰
            if (HoldMode.modeOf(ctx, pos.stockCode) == HoldMode.MANUAL) continue  // 手动·不自动交易
            val q = TradingApi.RealtimeQuoteProvider.quote(pos.stockCode) ?: continue
            if (acted[bare]?.startsWith(today) == true) continue  // 今日已动作过（含 :trim 待加回标记，防同日重复减半）
            val pnl = (q.price / pos.avgBuyPrice - 1) * 100
            // ★ A 表 ①②（2026-11-01）：先判交易纪律（试仓3日未浮盈 / 曾浮盈转亏），再判硬止损止盈。
            //   两条纪律的自动清仓都只在「建仓不久」的窗口内生效（见 HoldDiscipline 注释），
            //   长期底仓（煤炭/化工做T降成本那类）不会被它砍掉。
            val dao = db.dailySnapshotDao()
            // 2026-12-19 用户口径：三种逐票模式走不同退出规则
            //  tt 做T：原行为（纪律/止损/止盈）；大盘走弱在 T 计划+advice 里提示减底仓
            //  un 解套：不砍亏损；现价≥成本（回本）→ 清理清仓（把本收回来）
            //  swing 波段：不看 +3% 止盈/试仓纪律；按波段见顶信号先减半/清仓（-8% 硬止损兜底）
            val mode = HoldMode.modeOf(ctx, pos.stockCode)
            val disc = if (mode == "tt") HoldDiscipline.exitByBreakeven(
                dao, pos.stockCode, pos.buyDate, pos.avgBuyPrice, q.price, pnl
            ) ?: HoldDiscipline.exitByTrial(dao, pos.stockCode, pos.buyDate, pnl) else null
            // 2026-11-29 §128：中长线/吃息票不再 -3% 一次清仓（与实测最优 -12% 冲突），
            // 改成减半并标记待修复加回；短线仍按原档清仓。
            val period = pos.periodType.orEmpty()
            val isLongHold = period.contains("Mid") || period.contains("Long") ||
                    period.contains("中长") || period.contains("长线")
            val isDividend = period.contains("Div") || period.contains("息")
            val stopThr = if (mode == "swing") minOf(p.stopLossPct, -8.0) else p.stopLossPct
            var stopHit = mode != "un" && pnl <= stopThr
            // 2026-12-21 涨停强趋势豁免：不触发灾难止损/移动止盈清仓，破 MA10/涨停日低点才走
            var limitStrongHit = false
            var limitStrongBreak = false
            var limitStrongHalf = false
            var limitStrongMa10 = 0.0
            var limitStrongLuLow = 0.0
            var limitStrongLevel = ""
            var limitStrongLuDate = ""
            if (mode == "tt") {
                val ab = runCatching {
                    dao.getByCode(PositionSync.full(pos.stockCode), 30).sortedBy { it.date }
                }.getOrDefault(emptyList())
                val lsi = com.chin.stockanalysis.strategy.trade.LimitStrong.checkWithGate(
                    ctx, ab, q.price, pos.stockCode)
                if (lsi.hit) {
                    limitStrongHit = true
                    limitStrongMa10 = lsi.ma10
                    limitStrongLuLow = lsi.luLow
                    limitStrongLevel = lsi.level
                    limitStrongLuDate = lsi.luDate
                    // 第2次豁免递减：原本触发止损/移动止盈的，只豁免一半（减半）
                    limitStrongHalf = lsi.useCount >= 1 && (stopHit || pnl <= stopThr)
                    stopHit = false
                    limitStrongBreak = (lsi.ma10 > 0 && q.price < lsi.ma10 * 0.99) ||
                        (lsi.luLow > 0 && q.price < lsi.luLow * 0.99)
                }
            }
            // 2026-12-19 公开规则回测：固定 +3% 止盈卖飞（PF 0.38），改「移动止盈」（吊灯式）：
            // 峰值浮盈曾 ≥ takeProfitPct（默认+3%）后，自峰值回落 ≥ max(2%, 0.8×ATR14%) 才减半，让利润奔跑。
            var ttTrailHit = false
            var ttPeak = q.price
            var ttDd = 0.0
            var ttTrailPct = 2.0
            // 2026-12-24 用户口径：趋势走坏 + 浮盈 → 按 MACD/KDJ/OBV/BOLL/BBI 确认提前卖大部分
            var trendBreakHit = false
            var trendBreakRatio = 0.0
            var trendBreakWhy = ""
            if (mode == "tt") {
                val tbars = runCatching {
                    dao.getByCode(PositionSync.full(pos.stockCode), 80).sortedBy { it.date }
                }.getOrDefault(emptyList())
                val pks = tbars.takeLast(15).map { it.high }.filter { it > 0 }
                ttPeak = maxOf(q.price, pks.maxOrNull() ?: 0.0)
                var aS = 0.0; var aN = 0
                for (ii in maxOf(1, tbars.size - 14) until tbars.size) {
                    val b2 = tbars[ii]; val p2 = tbars[ii - 1].close
                    if (p2 > 0 && b2.high > 0 && b2.low > 0) {
                        aS += maxOf(b2.high - b2.low, Math.abs(b2.high - p2), Math.abs(b2.low - p2)) / p2 * 100.0
                        aN++
                    }
                }
                val atrPct = if (aN > 0) aS / aN else 0.0
                ttTrailPct = maxOf(2.0, minOf(6.0, if (atrPct > 0) atrPct * 0.8 else 2.0))
                val peakGain = if (pos.avgBuyPrice > 0) (ttPeak / pos.avgBuyPrice - 1.0) * 100.0 else 0.0
                ttDd = if (ttPeak > 0) (ttPeak - q.price) / ttPeak * 100.0 else 0.0
                ttTrailHit = peakGain >= p.takeProfitPct && ttDd >= ttTrailPct
                if (limitStrongHit) ttTrailHit = false
                val tbDone = ctx.getSharedPreferences("auto_trade_state", Context.MODE_PRIVATE)
                    .getStringSet("trend_break_done", emptySet()) ?: emptySet()
                val tbKey = "$bare|${pos.buyDate}"
                if (!limitStrongHit && tbKey !in tbDone && !com.chin.stockanalysis.util.BoardUtils.isEtf(pos.stockCode)) {
                    val tb = runCatching {
                        com.chin.stockanalysis.strategy.trade.trading.TrendBreakExit.evaluate(
                            tbars, q.price, pos.avgBuyPrice, ttPeak)
                    }.getOrDefault(com.chin.stockanalysis.strategy.trade.trading.TrendBreakExit.Result())
                    if (tb.hit) {
                        trendBreakHit = true
                        trendBreakRatio = tb.ratio
                        trendBreakWhy = tb.why
                    }
                }
            }
            var qty = 0
            var reason = ""
            if (mode == "un") {
                if (pos.avgBuyPrice > 0 && q.price >= pos.avgBuyPrice) {
                    qty = pos.quantity
                    reason = "解套回本清理 现价%.2f≥成本%.2f".format(q.price, pos.avgBuyPrice)
                    val tb = todayBuys(ctx)[bare] ?: 0
                    qty = minOf(qty, maxOf(0, pos.quantity - tb))
                }
            } else if (mode == "swing") {
                if (stopHit) {
                    qty = ((pos.quantity / 2) / 100) * 100
                    reason = "波段硬止损 盈亏%.2f%%".format(pnl)
                } else {
                    val snaps = runCatching {
                        dao.getByCode(PositionSync.full(pos.stockCode), 120).sortedBy { it.date }
                    }.getOrDefault(emptyList())
                    val st = runCatching { PositionAdvice.boardState3(ctx, pos.stockCode) }.getOrNull()
                    val adv = runCatching {
                        PositionAdvice.advice(snaps, q.price, st?.label ?: "中线",
                            pos.stockCode, HoldMode.SWING, pos.avgBuyPrice,
                            breadth = runCatching { MarketBreadth.current(ctx) }.getOrNull())
                    }.getOrNull()
                    if (adv != null && adv.ok && adv.sellPct > 0) {
                        qty = if (adv.sellPct >= 0.999) pos.quantity
                        else ((pos.quantity * adv.sellPct / 100.0).toInt() / 100) * 100
                        reason = "波段${adv.action} ${adv.line.take(40)}"
                    }
                }
            } else {
                qty = when {
                    limitStrongHit && limitStrongBreak -> pos.quantity   // 破MA10/涨停低点移动止盈
                    limitStrongHit && limitStrongHalf -> ((pos.quantity / 2) / 100) * 100  // 第2次递减：减半
                    limitStrongHit -> 0                                   // 涨停强趋势豁免：持有
                    disc != null -> pos.quantity                     // 纪律退出 → 清仓
                    stopHit && isDividend -> 0                       // 吃息票：豁免短线止损
                    stopHit && isLongHold -> ((pos.quantity / 2) / 100) * 100  // 中长线：减半（待修复加回）
                    stopHit -> pos.quantity                          // 短线：清仓
                    trendBreakHit -> (((pos.quantity * trendBreakRatio) / 100).toInt() / 100) * 100  // 趋势走坏提前卖大部分
                    ttTrailHit -> ((pos.quantity / 2) / 100) * 100   // 移动止盈减半（吊灯）
                    else -> 0
                }
                reason = when {
                    limitStrongHit && limitStrongBreak ->
                        "涨停强趋势·破MA10 %.2f/涨停低 %.2f 移动止盈".format(limitStrongMa10, limitStrongLuLow)
                    limitStrongHit && limitStrongHalf ->
                        "涨停强趋势·${limitStrongLevel} 减半(守MA10 %.2f)".format(limitStrongMa10)
                    limitStrongHit -> "涨停强趋势·${limitStrongLevel} 豁免持有(守MA10 %.2f)".format(limitStrongMa10)
                    disc != null -> disc
                    stopHit && isLongHold -> "auto_risk 盈亏%.2f%% 触发中长线减半(待修复加回)".format(pnl)
                    stopHit -> "auto_risk 盈亏%.2f%% 触发止损".format(pnl)
                    trendBreakHit -> trendBreakWhy
                    ttTrailHit -> "移动止盈减半 峰值%.2f 回撤%.1f%%≥%.1f%% 现盈亏%.2f%%".format(
                        ttPeak, ttDd, ttTrailPct, pnl)
                    else -> "auto_risk 盈亏%.2f%% 止盈减半".format(pnl)
                }
            }
            // 2026-12-21 防卖飞豁免计数（同一天幂等）：命中且未破位才记一次
            if (limitStrongHit && !limitStrongBreak) {
                runCatching {
                    com.chin.stockanalysis.strategy.trade.LimitStrong.recordUse(
                        ctx, pos.stockCode, limitStrongLuDate, if (qty > 0) "HALF" else "HOLD")
                }
            }
            // 2026-11-29 §139：autoRiskExit 绕过 capSellQty，长线/吃息单独加留一手闸。
            // 未到期只减不清：任何路径都不允许把长线持仓一次卖到 0（解套回本清理例外）。
            if (mode != "un" && (isLongHold || isDividend) && qty > 0) {
                if (pos.quantity <= 100) continue
                qty = minOf(qty, pos.quantity - 100)
            }
            // 2026-12-19 用户口径：ETF 无论如何保留一手（含解套回本清仓/波段清仓/做T止损）
            if (qty > 0 && com.chin.stockanalysis.util.BoardUtils.isEtf(pos.stockCode)) {
                val tbEtf = todayBuys(ctx)[bare] ?: 0
                val sellableEtf = maxOf(0, pos.quantity - tbEtf)
                if (sellableEtf <= 100) continue
                qty = minOf(qty, sellableEtf - 100)
            }
            if (qty < 100) continue
            val trimmed = mode == "tt" && stopHit && isLongHold
            val order = TradeOrder(
                code = PositionSync.full(pos.stockCode), side = "sell", qty = qty,
                price = q.price, orderType = "limit",
                reason = reason.ifBlank { "auto_risk" }
            )
            val f = runCatching { gw.submit(listOf(order), "auto_risk") }.getOrNull()
                ?.firstOrNull() ?: continue
            if (f.status == "filled") {
                fills.add(f)
                names[PositionSync.full(pos.stockCode)] = pos.stockName
                // §112⑥ 真止损才计数；中长线减半不算止损（待修复加回）
                if (mode == "tt" && stopHit && !trimmed) {
                    val curCnt = (acted["_stopCount"] ?: "0").toIntOrNull() ?: 0
                    acted["_stopCount"] = (curCnt + 1).toString()
                }
                acted[bare] = if (trimmed) "$today:trim" else today
                if (trendBreakHit) {
                    val sp = ctx.getSharedPreferences("auto_trade_state", Context.MODE_PRIVATE)
                    val oldSet = sp.getStringSet("trend_break_done", emptySet()) ?: emptySet()
                    sp.edit().putStringSet("trend_break_done", oldSet + "$bare|${pos.buyDate}").apply()
                }
            } else {
                Log.i(TAG, "自动减仓未成交 ${pos.stockCode}: ${f.status} ${f.error}")
            }
        }
        if (fills.isNotEmpty()) {
            PositionSync.applyFills(ctx, fills, names)
            saveRiskState(ctx, acted)
            runCatching {
                val txt = fills.joinToString("\n") {
                    "%s %d股 @%.2f（%s）".format(names[it.code] ?: it.code, it.qty, it.price, it.reason)
                }
                TradeNotifier.send(ctx, "⚠️ 自动减仓 ${fills.size} 笔", txt,
                    tag = "auto_risk_$today", kind = TradeNotifier.KIND_T_TRADE)
            }
        }
        fills.size
    }

    /**
     * 2026-11-29 §128：wave 峰拐卖接实仓（PC _resonance_executor 已有，APK 补齐）。
     * 判据 WboCore.isSell（波峰形态 + BB/OBV 峰拐下）→ 清仓不留T，与 PC 单一事实源一致。
     * 每票每日一次，锁定仓/core 不动。
     */
    suspend fun autoWavePeakSell(ctx: Context): Int = withContext(Dispatchers.IO) {
        if (!inTradingWindow()) return@withContext 0
        val db = StockDatabase.getInstance(ctx)
        val gw = TradingApi.get(ctx, TradeMode.VIRTUAL)
        val held = db.realPositionDao().getAllActive().filter { it.quantity > 0 }
        val locked = lockedBare(ctx)
        val acted = riskState(ctx)
        val today = LocalDate.now().toString()
        var n = 0
        for (pos in held) {
            val bare = PositionSync.bare(pos.stockCode)
            if (bare in locked || acted[bare]?.startsWith(today) == true) continue
            if (HoldMode.modeOf(ctx, pos.stockCode) == HoldMode.MANUAL) continue
            val bars = runCatching {
                db.dailySnapshotDao().getByCode(pos.stockCode, 120).sortedBy { it.date }
            }.getOrNull().orEmpty()
            if (bars.size < 30) continue
            if (!com.chin.stockanalysis.strategy.techsignal.WboCore.isSell(bars)) continue
            val q = TradingApi.RealtimeQuoteProvider.quote(pos.stockCode) ?: continue
            val qty = capSellQty(ctx, bare, pos.quantity)
            if (qty < 100) continue
            val order = TradeOrder(
                code = PositionSync.full(pos.stockCode), side = "sell", qty = qty,
                price = q.price, orderType = "limit",
                reason = "wave峰拐卖：波峰+BB/OBV峰拐下→清仓不留T"
            )
            val f = runCatching { gw.submit(listOf(order), "wave_peak") }.getOrNull()
                ?.firstOrNull() ?: continue
            if (f.status == "filled") {
                acted[bare] = today; saveRiskState(ctx, acted); n++
                Log.i(TAG, "wave峰拐卖 $bare $qty 股")
            }
        }
        n
    }

    /**
     * 2026-11-29 §135：动态风控 —— 不等 -12% 才止损，持续盯 BB/OBV/WR/KDJ/量能。
     * 用 PositionRisk.riskAction（PC _position_risk.py 镜像）判 R1 波峰共振 / R2 趋势破坏，
     * 提前按 ratio 减仓（R0 -12% 由 autoRiskExit 兜底）。每票每日一次，锁定仓不动。
     */
    suspend fun autoDynamicRisk(ctx: Context): Int = withContext(Dispatchers.IO) {
        if (!inTradingWindow()) return@withContext 0
        val db = StockDatabase.getInstance(ctx)
        val gw = TradingApi.get(ctx, TradeMode.VIRTUAL)
        val held = db.realPositionDao().getAllActive().filter { it.quantity > 0 && it.avgBuyPrice > 0 }
        if (held.isEmpty()) return@withContext 0
        val locked = lockedBare(ctx)
        val acted = riskState(ctx)
        val today = LocalDate.now().toString()
        var n = 0
        for (pos in held) {
            val bare = PositionSync.bare(pos.stockCode)
            if (bare in locked || acted[bare]?.startsWith(today) == true) continue
            if (HoldMode.modeOf(ctx, pos.stockCode) == HoldMode.MANUAL) continue
            val bars = runCatching {
                db.dailySnapshotDao().getByCode(pos.stockCode, 120).sortedBy { it.date }
            }.getOrNull().orEmpty()
            if (bars.size < 60) continue
            val a = com.chin.stockanalysis.strategy.techsignal.PositionRisk
                .riskAction(bars, pos.avgBuyPrice)
            // 只处理 R1/R2 减仓；R0 交 autoRiskExit，R3/R4 不动
            val ratio = a.ratio ?: continue
            if (a.level != "R1" && a.level != "R2") continue
            if (ratio >= 1.0) continue
            val q = TradingApi.RealtimeQuoteProvider.quote(pos.stockCode) ?: continue
            val want = ((pos.quantity * ratio) / 100).toInt() * 100
            val qty = capSellQty(ctx, bare, want)
            if (qty < 100) continue
            val order = TradeOrder(
                code = PositionSync.full(pos.stockCode), side = "sell", qty = qty,
                price = q.price, orderType = "limit",
                reason = "动态风控${a.level} ${a.action}：${a.why.joinToString("；")}"
            )
            val f = runCatching { gw.submit(listOf(order), "dyn_risk") }.getOrNull()
                ?.firstOrNull() ?: continue
            if (f.status == "filled") {
                acted[bare] = today; saveRiskState(ctx, acted); n++
                Log.i(TAG, "动态风控 ${a.level} $bare 减 $qty 股（${a.action}）")
            }
        }
        n
    }

    /**
     * 2026-11-29 §128：中长线减半后，若 BB/OBV/趋势修复则加回原仓位。
     * 判据（与 WBO/Wave 单一事实源一致）：WboCore.turnMaps 出现买拐(谷拐上) 且 收盘>MA20。
     * 修复加回每日一次、仅对带 :trim 标记的票，避免反复买回。
     */
    suspend fun autoRebuildOnRecovery(ctx: Context): Int = withContext(Dispatchers.IO) {
        if (!inTradingWindow()) return@withContext 0
        val acted = riskState(ctx)
        val db = StockDatabase.getInstance(ctx)
        val gw = TradingApi.get(ctx, TradeMode.VIRTUAL)
        var n = 0
        for ((k, v) in acted.toList()) {
            if (!v.endsWith(":trim") || k == "_stopCount" || k == "_stopDate") continue
            val bare = k.removeSuffix(":trim")
            val full = PositionSync.full(bare)
            val q = TradingApi.RealtimeQuoteProvider.quote(full) ?: continue
            val bars = runCatching {
                StockDatabase.getInstance(ctx).dailySnapshotDao().getByCode(full, 80)
                    .sortedBy { it.date }
            }.getOrNull().orEmpty()
            if (bars.size < 30) continue
            val repaired = try {
                val (buyTurn, _) = com.chin.stockanalysis.strategy.techsignal.WboCore.turnMaps(bars)
                val last = bars.lastIndex
                val buyHit = (maxOf(0, last - 2)..last).any { buyTurn.contains(it) }
                val ma20 = bars.takeLast(20).map { it.close.toDouble() }.average()
                buyHit && bars[last].close.toDouble() > ma20
            } catch (_: Exception) { false }
            if (!repaired) continue
            val held = runCatching { db.realPositionDao().getAllActive() }.getOrNull()
                ?.firstOrNull { PositionSync.bare(it.stockCode) == bare } ?: continue
            if (HoldMode.modeOf(ctx, held.stockCode) == HoldMode.MANUAL) continue
            val qty = ((held.quantity / 2) / 100) * 100
            if (qty < 100) continue
            val order = TradeOrder(
                code = full, side = "buy", qty = qty, price = q.price, orderType = "limit",
                reason = "中长线修复加回 BB/OBV谷拐上+站回MA20"
            )
            val f = runCatching { gw.submit(listOf(order), "auto_rebuild") }.getOrNull()
                ?.firstOrNull() ?: continue
            if (f.status == "filled") {
                acted.remove(k); saveRiskState(ctx, acted); n++
                Log.i(TAG, "修复加回 $bare $qty 股")
            }
        }
        n
    }

    private fun riskState(ctx: Context): MutableMap<String, String> = try {
        val f = File(ctx.filesDir, RISK_STATE)
        if (!f.exists()) mutableMapOf() else {
            val o = JSONObject(f.readText())
            val m = mutableMapOf<String, String>()
            o.keys().forEach { k -> m[k] = o.optString(k) }
            // §112⑥ 跨日清零日内止损计数
            if (m["_stopDate"] != LocalDate.now().toString()) {
                m["_stopDate"] = LocalDate.now().toString()
                m["_stopCount"] = "0"
            }
            m
        }
    } catch (_: Exception) { mutableMapOf() }

    private fun saveRiskState(ctx: Context, m: Map<String, String>) {
        try {
            atomicWrite(File(ctx.filesDir, RISK_STATE), JSONObject().apply {
                m.forEach { (k, v) -> put(k, v) }
            }.toString())
        } catch (_: Exception) { }
    }

    private fun newBuysToday(ctx: Context): Int = try {
        val f = stateFile(ctx)
        if (!f.exists()) 0 else {
            val o = JSONObject(f.readText())
            if (o.optString("date") == LocalDate.now().toString()) o.optInt("newBuys", 0) else 0
        }
    } catch (_: Exception) { 0 }

    private fun saveNewBuysToday(ctx: Context, n: Int) {
        try {
            val f = stateFile(ctx)
            val old = if (f.exists()) runCatching { JSONObject(f.readText()) }.getOrNull() else null
            val sameDay = old?.optString("date") == LocalDate.now().toString()
            // 2026-11-28 P0修：必须保留 todayBuys，否则 autoBuyNew 成交会抹掉 T+1 台账
            val o = JSONObject().apply {
                put("date", LocalDate.now().toString())
                put("orders", if (sameDay) old!!.optInt("orders", 0) else 0)
                put("newBuys", n)
                put("todayBuys", if (sameDay) old!!.optJSONObject("todayBuys") else null)
                put("todaySells", if (sameDay) old!!.optJSONObject("todaySells") else null)
            }
            atomicWrite(f, o.toString())
        } catch (_: Exception) { }
    }

    // ══════════════ 锁定名单（与 exe「🔒 锁定」= 同一语义） ══════════════

    /**
     * 锁定名单 = `real_positions.is_core`（APK 持仓编辑里的「★ 核心仓」勾选）。
     * 2026-11-14 统一口径：**锁定的票程序完全不碰** —— 不做T、不止损止盈、不参与超限削仓。
     * PC 侧对应 `data/_holdings.json` 的 `core` / `locked`（`_t_range.batch` 同样跳过）。
     */
    private suspend fun lockedBare(ctx: Context): Set<String> = try {
        StockDatabase.getInstance(ctx).realPositionDao().getAllActive()
            .filter { it.isCore }.map { PositionSync.bare(it.stockCode) }.toSet()
    } catch (_: Exception) {
        emptySet()
    }

    // ══════════════ ④ 超限削仓（2026-11-14 用户口径） ══════════════

    private const val TRIM_STATE = "auto_trim_state.json"

    private fun trimStateFile(ctx: Context) = File(ctx.filesDir, TRIM_STATE)

    private fun trimmedToday(ctx: Context): Boolean = try {
        val f = trimStateFile(ctx)
        if (!f.exists()) false else JSONObject(f.readText()).optString("date") == LocalDate.now().toString()
    } catch (_: Exception) { false }

    private fun saveTrimToday(ctx: Context, sold: Int) {
        try {
            atomicWrite(trimStateFile(ctx), JSONObject().apply {
                put("date", LocalDate.now().toString()); put("sold", sold)
            }.toString())
        } catch (_: Exception) { }
    }

    /**
     * 持仓超上限 → **自动削仓**（不再只提示「程序不碰实盘委托」）。
     *
     * 用户原话（2026-11-14）：「目前有大于 6 只持仓股票，你提示程序不碰委托实盘……你操作吧，
     * 后续都是自动化操作」。
     *
     * 规则：
     *  · 触发：实仓 active 总数 > [SimulatedPickEngine.TOTAL_MAX_HOLD]（默认 6，股票+基金合计）；
     *  · 卖谁：浮亏最大优先 → 同幅度取市值大的（与持仓页「建议减仓名单」同一排序），整只清掉；
     *  · 行情：只取实时 [TradingApi.RealtimeQuoteProvider]，取不到就跳过（绝不回落昨收）；
     *  · 成交：走 VIRTUAL 虚拟盘 → [PositionSync.applyFills] 自动回写 real_positions；
     *  · 频率：每交易日最多一次（[TRIM_STATE] 落盘），避免把刚买的票连着砍。
     *
     * @return 本日削仓成交笔数
     */
    suspend fun autoTrimOverflow(ctx: Context): Int = withContext(Dispatchers.IO) {
        try {
            val pos = StockDatabase.getInstance(ctx).realPositionDao().getAllActive()
            val cap = com.chin.stockanalysis.strategy.trade.SimulatedPickEngine.TOTAL_MAX_HOLD
            if (pos.size <= cap) return@withContext 0
            if (trimmedToday(ctx)) {
                Log.i(TAG, "今日已自动削仓，跳过（持仓 ${pos.size} > 上限 $cap）")
                return@withContext 0
            }
            data class Cand(val code: String, val name: String, val qty: Int,
                            val pnl: Double, val mv: Double)
            val cand = pos.filter { !it.isCore && HoldMode.modeOf(ctx, it.stockCode) != HoldMode.MANUAL }.map { p ->
                val px = if (p.currentPrice > 0) p.currentPrice else p.avgBuyPrice
                val pnl = if (p.avgBuyPrice > 0) (px / p.avgBuyPrice - 1) * 100 else 0.0
                Cand(p.stockCode, p.stockName ?: "", p.quantity, pnl, px * p.quantity)
            }.sortedWith(compareBy<Cand> { it.pnl }.thenByDescending { it.mv })
            val over = pos.size - cap
            val gw = TradingApi.get(ctx, TradeMode.VIRTUAL)
            if (gw is PaperTradingGateway) {
                runCatching {
                    gw.seedFromReal(pos.map {
                        TradePosition(code = it.stockCode, name = it.stockName, qty = it.quantity,
                            available = it.quantity, avgCost = it.avgBuyPrice, last = it.currentPrice)
                    })
                }
            }
            val fills = mutableListOf<TradeFill>()
            val names = HashMap<String, String>()
            for (c in cand.take(over)) {
                if (c.qty <= 0) continue
                // 2026-12-19：ETF 无论如何保留一手（100股）
                val qtyTrim = if (com.chin.stockanalysis.util.BoardUtils.isEtf(c.code)) c.qty - 100 else c.qty
                if (qtyTrim < 100) continue
                val q = TradingApi.RealtimeQuoteProvider.quote(c.code) ?: continue
                val order = TradeOrder(code = PositionSync.full(c.code), side = "sell", qty = qtyTrim,
                    price = q.price, orderType = "limit",
                    reason = "autotrim 超限削仓(浮亏%.2f%%)".format(c.pnl))
                val r = try { gw.submit(listOf(order), "auto_trim") } catch (e: Exception) {
                    Log.w(TAG, "削仓下单异常 ${c.code}: ${e.message}"); continue
                }
                r.filter { it.status == "filled" }.forEach { fills.add(it); names[c.code] = c.name }
            }
            if (fills.isEmpty()) return@withContext 0
            PositionSync.applyFills(ctx, fills, names)
            saveTrimToday(ctx, fills.size)
            runCatching {
                val txt = fills.joinToString("\n") {
                    "%s %s %d股 @%.2f".format(it.code, names[it.code] ?: "", it.qty, it.price)
                }
                TradeNotifier.send(ctx,
                    "✂️ 持仓超上限已自动削仓 ${fills.size} 只（上限 $cap 只）",
                    txt + "\n（虚拟盘成交已回写持仓；如需真降实盘请手动确认）",
                    tag = "auto_trim_${LocalDate.now()}", kind = TradeNotifier.KIND_T_TRADE)
            }
            Log.i(TAG, "自动削仓完成 ${fills.size} 只（原 ${pos.size} 只，上限 $cap）")
            fills.size
        } catch (e: Exception) {
            Log.w(TAG, "自动削仓异常: ${e.message}")
            0
        }
    }

    // ══════════════ 调度 ══════════════

    /** 进程内常驻调度：盘中每 5 分钟执行；15:20 之后生成次日计划（每日一次）。 */
    fun start(ctx: Context, scope: CoroutineScope) {
        if (!com.chin.stockanalysis.daemon.AutoPickDaemon.isAutoTradeEnabled(ctx)) {
            Log.i(TAG, "全自动做T已在设置页关闭，跳过启动")
            return
        }
        // 原子抢占：并发调用/多入口只保留一条常驻循环，杜绝双开导致重复下单。
        if (!loopStarted.compareAndSet(false, true)) {
            Log.i(TAG, "全自动做T循环已启动，忽略重复调用")
            return
        }
        val app = ctx.applicationContext
        scope.launch(Dispatchers.IO) {
            Log.i(TAG, "全自动做T执行器启动")
            while (isActive) {
                if (!com.chin.stockanalysis.daemon.AutoPickDaemon.isAutoTradeEnabled(app)) break
                try {
                    if (inTradingWindow()) {
                        autoRiskExit(app)   // ① 硬止损/止盈兜底（-12%/-3%、中长线减半；每票每日一次）
                        autoDynamicRisk(app) // ①a 动态风控：BB/OBV/WR/KDJ/量能提前减仓（不等-12%）
                        autoWavePeakSell(app) // ①b wave峰拐卖（波峰+BB/OBV峰拐下→清仓不留T）
                        autoRebuildOnRecovery(app) // ①b 中长线减半后 BB/OBV/趋势修复 → 加回
                        autoTrimOverflow(app) // ①b 持仓 > 上限(6) → 自动削到上限（每日一次，虚拟盘）
                        runOnce(app)        // ② 做T计划（按当日盘面修正后的档位低吸/高抛）
                        autoBuyNew(app)     // ③ 新增买入（≤3 只/日，仓位按三态自适应）
                    }
                    val now = LocalTime.now()
                    val hm = now.hour * 60 + now.minute
                    if (hm in (15 * 60 + 20)..(15 * 60 + 45)) {
                        val today = LocalDate.now().toString()
                        // ① 复盘入选参数落库（DB = 唯一事实源，次日执行只读 DB，不读文件/不读内存）
                        if (!ReviewParamStore.hasForDate(app, today)) {
                            ReviewParamStore.save(app, ReviewParamStore.load(app), today)
                        }
                        // ② 生成次日待执行计划
                        val (d, _) = readPlan(app)
                        if (d != nextTradingDay()) buildNextDay(app)
                    }
                } catch (e: Exception) {
                    Log.w(TAG, "执行异常: ${e.message}")
                }
                delay(LOOP_MS)
            }
        }
    }
}
