package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.content.SharedPreferences
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * 涨停强趋势识别 + 防卖飞豁免（2026-12-21，镜像 PC `live/limit_guard.py` /
 * `t_position.limit_strong_snaps` / `short_t_exit.limit_strong_info`）。
 *
 * 条件：近 5~10 交易日出现涨停 + MA5>MA10>MA20 且 MA20 不下行 + 未破 MA10；
 * 2026-12-21 升级：加四大指数闸门（至少 2 个 UP 才豁免）+ 同票豁免次数递减
 * （第1次卖1/3、第2次卖1/2、第3次起关闭；换新涨停/超10天重新计数）。
 * 用途：做T高抛只减对应比例留底仓（回踩 MA5/MA10 接回）；短T出场不触发灾难止损/二档全清，
 *      改为跌破 MA10 / 涨停日低点移动止盈。
 */
object LimitStrong {
    const val PREFS_NAME = "stock_limit_guard"
    const val MAX_EXEMPT = 2
    const val RESET_DAYS = 10

    data class Info(
        val hit: Boolean,
        val ma5: Double = 0.0, val ma10: Double = 0.0, val ma20: Double = 0.0,
        val luLow: Double = 0.0, val why: String = "",
        val baseHit: Boolean = false,
        val luDate: String = "",
        val useCount: Int = 0,
        val level: String = "",
        val capSellPct: Double = 1.0,
        val marketOk: Boolean = true,
        val marketNote: String = ""
    )

    private fun limitThr(code: String): Double {
        val c = code.takeLast(6)
        return when {
            c.startsWith("30") || c.startsWith("68") -> 19.0
            c.startsWith("8") || c.startsWith("4") -> 29.0
            else -> 9.5
        }
    }

    private fun prefs(context: Context): SharedPreferences =
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    private fun daysBetween(d1: String, d2: String): Long {
        return try {
            val f = SimpleDateFormat("yyyy-MM-dd", Locale.US)
            val a = f.parse(d1.take(10))!!.time
            val b = f.parse(d2.take(10))!!.time
            Math.abs(b - a) / 86400000L
        } catch (e: Exception) {
            return 999L
        }
    }

    fun capFor(count: Int): Pair<Double, String> = when {
        count <= 0 -> 0.33 to "首次豁免"
        count == 1 -> 0.50 to "第2次递减"
        else -> 1.0 to "豁免已用尽"
    }

    /** 该票当前涨停波段已豁免次数（换涨停日/超 10 天归零）。 */
    fun useCount(ctx: Context?, code: String, luDate: String, today: String = ""): Int {
        if (ctx == null || luDate.isEmpty()) return 0
        val td = if (today.isNotEmpty()) today else SimpleDateFormat("yyyy-MM-dd", Locale.US).format(Date())
        val p = prefs(ctx)
        val key = code.takeLast(6)
        val savedLu = p.getString("lu_$key", "") ?: ""
        val lastDate = p.getString("last_$key", "") ?: ""
        if (savedLu != luDate) return 0
        if (lastDate.isNotEmpty() && daysBetween(lastDate, td) > RESET_DAYS) return 0
        return p.getInt("count_$key", 0)
    }

    /** 记录一次豁免（同一天幂等）。 */
    fun recordUse(ctx: Context?, code: String, luDate: String, action: String = "", today: String = ""): Int {
        if (ctx == null || luDate.isEmpty()) return 0
        val td = if (today.isNotEmpty()) today else SimpleDateFormat("yyyy-MM-dd", Locale.US).format(Date())
        val p = prefs(ctx)
        val key = code.takeLast(6)
        val savedLu = p.getString("lu_$key", "") ?: ""
        val lastDate = p.getString("last_$key", "") ?: ""
        var cnt = p.getInt("count_$key", 0)
        if (savedLu != luDate || (lastDate.isNotEmpty() && daysBetween(lastDate, td) > RESET_DAYS)) {
            cnt = 0
        }
        if (lastDate != td) {
            cnt += 1
            p.edit()
                .putString("lu_$key", luDate)
                .putString("last_$key", td)
                .putString("action_$key", action)
                .putInt("count_$key", cnt)
                .apply()
        }
        return cnt
    }

    /** 四大指数（上证/科创50/创业板/深成指）UP 数闸门：至少 2 个 UP 才允许豁免。 */
    suspend fun marketState(ctx: Context): Pair<Boolean, String> {
        val db = StockDatabase.getInstance(ctx)
        var up = 0
        var total = 0
        for (ic in MarketTrendGuard.ALL_INDICES) {
            val bars = try {
                db.dailySnapshotDao().getByCode(ic, 30).sortedBy { it.date }
            } catch (e: Exception) {
                emptyList()
            }
            if (bars.size < 25) continue
            val cl = bars.map { it.close }.filter { it > 0 }
            if (cl.size < 25) continue
            val ma20 = cl.takeLast(20).average()
            val ma20p = cl.dropLast(5).takeLast(20).average()
            if (cl.last() > ma20 && ma20 > ma20p) up += 1
            total += 1
        }
        if (total < 2) return true to "指数数据不足(放行)"
        return (up >= 2) to "四大指数UP $up/$total"
    }

    /** 纯函数判定：传入当前豁免次数与大盘闸门结果（PC limit_guard.evaluate 镜像）。 */
    fun check(
        barsIn: List<DailySnapshotEntity>,
        price: Double = 0.0,
        code: String = "",
        useCount: Int = 0,
        marketOk: Boolean = true,
        marketNote: String = ""
    ): Info {
        val bars = barsIn.filter { it.close > 0 }.sortedBy { it.date }
        if (bars.size < 25) return Info(false, why = "K线不足")
        val n = bars.size
        val cl = bars.map { it.close }
        val thr = limitThr(code)
        var lu = -1
        for (j in maxOf(1, n - 10) until n) {
            if (cl[j - 1] > 0 && (cl[j] / cl[j - 1] - 1.0) * 100.0 >= thr) lu = j
        }
        val ma5 = cl.takeLast(5).average()
        val ma10 = cl.takeLast(10).average()
        val ma20 = cl.takeLast(20).average()
        val ma20p = cl.dropLast(5).takeLast(20).average()
        val px = if (price > 0) price else cl.last()
        if (lu < 0) return Info(false, ma5, ma10, ma20, why = "近10日无涨停")
        val lows = bars.map { if (it.low > 0) it.low else it.close }
        val loRange = maxOf(0, lu - 1)..minOf(n - 1, lu + 1)
        val luLow = loRange.minOf { lows[it] }
        val luDate = bars[lu].date
        val trend = ma5 > ma10 && ma10 > ma20 && ma20 >= ma20p
        val baseHit = trend && px >= ma10 * 0.99
        if (!baseHit) {
            return Info(false, ma5, ma10, ma20, luLow, "涨停但趋势/MA10未满足",
                baseHit = false, luDate = luDate, useCount = useCount,
                level = "", capSellPct = 1.0, marketOk = marketOk, marketNote = marketNote)
        }
        if (!marketOk) {
            return Info(false, ma5, ma10, ma20, luLow,
                "涨停强趋势但大盘弱势不豁免($marketNote)",
                baseHit = true, luDate = luDate, useCount = useCount,
                level = "", capSellPct = 1.0, marketOk = false, marketNote = marketNote)
        }
        if (useCount >= MAX_EXEMPT) {
            return Info(false, ma5, ma10, ma20, luLow,
                "涨停强趋势但同票已豁免${useCount}次→第${useCount + 1}次不再豁免($marketNote)",
                baseHit = true, luDate = luDate, useCount = useCount,
                level = "豁免已用尽", capSellPct = 1.0, marketOk = marketOk, marketNote = marketNote)
        }
        val (cap, level) = capFor(useCount)
        val why = "${level}(${luDate}涨停,MA5>MA10>MA20,守MA10 %.2f,卖%.0f%%留%.0f%%,%s)".format(
            ma10, cap * 100, (1 - cap) * 100, marketNote)
        return Info(true, ma5, ma10, ma20, luLow, why,
            baseHit = true, luDate = luDate, useCount = useCount,
            level = level, capSellPct = cap, marketOk = marketOk, marketNote = marketNote)
    }

    /** 带大盘闸门 + 持久化次数的完整判定（AutoTradeExecutor 等 suspend 场景用）。 */
    suspend fun checkWithGate(
        ctx: Context,
        barsIn: List<DailySnapshotEntity>,
        price: Double = 0.0,
        code: String = "",
        today: String = ""
    ): Info {
        val base = check(barsIn, price, code, 0, true, "")
        if (!base.baseHit) return base
        val (mok, mnote) = marketState(ctx)
        val td = if (today.isNotEmpty()) today else SimpleDateFormat("yyyy-MM-dd", Locale.US).format(Date())
        val cnt = useCount(ctx, code, base.luDate, td)
        return check(barsIn, price, code, cnt, mok, mnote)
    }
}
