package com.chin.stockanalysis.strategy.trade.trading

import com.chin.stockanalysis.strategy.backtest.DailySnapshotDao
import java.time.LocalDate
import java.time.temporal.ChronoUnit

/**
 * 持仓纪律判定（2026-11-01，来源《交易体系整合文档.md》→ 四、开仓/试仓/加仓规则）。
 *
 * A 表前 4 条口径（原文）：
 *  ① **试仓 3 日**：第一次开仓为小仓位试仓；入场后 3 个交易日没有产生浮盈 → 无条件离场；
 *  ② **保本止损**：盈利单不能最后变成亏损单，一旦持仓由盈转亏 → 直接离场；
 *  ③ **浮亏禁加仓**：只有浮盈的单子才允许加仓，亏损的单子严禁加仓摊薄成本；
 *  ④ **MA60 标记**：当前价在 60 日均线上方还是下方（多空环境的硬参照）。
 *
 * 只读 daily_snapshot 本地日线，不联网；数据缺失时一律走保守分支（不误杀）。
 *
 * ⚠️ 爆炸半径控制：①② 的**自动清仓**只在「建仓不久」的窗口内生效
 * （试仓=第 3~8 个交易日、保本=建仓 30 个交易日内）。更老的仓位往往是长期底仓
 * （煤炭/化工这类靠做T降成本的），只在表格里打标记提示，不自动砍。
 */
object HoldDiscipline {

    /** 试仓观察期（交易日） */
    const val TRIAL_DAYS = 3

    /** 试仓自动离场的宽限窗口（第 TRIAL_DAYS ~ TRIAL_DAYS+5 个交易日） */
    private const val TRIAL_GRACE = 5

    /** 「曾浮盈」门槛：+1% 才算真正赚过（覆盖手续费/滑点），用于保本止损 */
    const val PEAK_PCT = 1.0

    /** 保本止损自动执行的建仓时间上限（交易日），更老的只标记不砍 */
    private const val BREAKEVEN_MAX_DAYS = 30

    private suspend fun bars(dao: DailySnapshotDao, code: String, limit: Int) = runCatching {
        dao.getByCode(PositionSync.full(code), limit)
    }.getOrDefault(emptyList()).ifEmpty {
        runCatching { dao.getByCode(code, limit) }.getOrDefault(emptyList())
    }

    /** 买入日之后已过的**交易日**数（用该票日线根数近似，免手工排节假日）。 */
    suspend fun tradingDaysSince(dao: DailySnapshotDao, code: String, buyDate: String): Int {
        if (buyDate.isBlank()) return 0
        val n = bars(dao, code, 60).count { it.date > buyDate }
        if (n > 0) return n
        // 无日线时用自然日折算（一年约 250 交易日 ≈ 365 × 5/7）
        val d = runCatching {
            ChronoUnit.DAYS.between(LocalDate.parse(buyDate), LocalDate.now())
        }.getOrDefault(0L)
        return (d * 5 / 7).toInt().coerceAtLeast(0)
    }

    /** 持仓期间最高价（日线 high 与当前实时价取大；buyDate 为空视为全区间）。 */
    suspend fun peakPrice(dao: DailySnapshotDao, code: String, buyDate: String, cur: Double): Double {
        val seg = bars(dao, code, 120).filter { buyDate.isBlank() || it.date >= buyDate }
        return maxOf(seg.maxOfOrNull { it.high } ?: 0.0, cur)
    }

    /** 60 日均线：返回 (ma60, 现价是否在其上方)。不足 20 根视为数据不足（0.0 → 不标记）。 */
    suspend fun ma60(dao: DailySnapshotDao, code: String, cur: Double): Pair<Double, Boolean> {
        val seg = bars(dao, code, 60)
        if (seg.size < 20) return 0.0 to false
        val ma = seg.map { it.close }.average()
        return ma to (cur >= ma)
    }

    /** 试仓期是否已到期（已过 [TRIAL_DAYS] 个交易日）。 */
    suspend fun trialExpired(dao: DailySnapshotDao, code: String, buyDate: String): Boolean =
        tradingDaysSince(dao, code, buyDate) >= TRIAL_DAYS

    /**
     * ① 试仓 3 日自动离场：建仓后第 3~8 个交易日仍未浮盈 → 清仓。
     * 超过宽限窗口（>8 日）视为已进入做T/解套流程，不再自动砍。
     */
    suspend fun exitByTrial(
        dao: DailySnapshotDao, code: String, buyDate: String, pnlPct: Double
    ): String? {
        if (pnlPct > 0) return null                       // 已浮盈 → 试仓成功
        val d = tradingDaysSince(dao, code, buyDate)
        if (d < TRIAL_DAYS || d > TRIAL_DAYS + TRIAL_GRACE) return null
        return "试仓${d}日未浮盈离场"
    }

    /**
     * ② 保本止损：持仓期间曾浮盈 ≥[PEAK_PCT]，当前转为浮亏 → 清仓。
     * 仅对建仓 [BREAKEVEN_MAX_DAYS] 个交易日内的仓位自动执行。
     */
    suspend fun exitByBreakeven(
        dao: DailySnapshotDao, code: String, buyDate: String, avgCost: Double, cur: Double, pnlPct: Double
    ): String? {
        if (pnlPct >= 0 || avgCost <= 0) return null
        val peakPct = (peakPrice(dao, code, buyDate, cur) / avgCost - 1) * 100
        if (peakPct < PEAK_PCT) return null
        if (tradingDaysSince(dao, code, buyDate) > BREAKEVEN_MAX_DAYS) return null
        return "保本止损（曾浮盈%.1f%%转亏）".format(peakPct)
    }

    /** ③ 浮亏禁加仓：当前浮亏 → 禁止加仓摊薄（做T 低吸/高抛配对腿不在此列，另由做T逻辑管）。 */
    fun addOnBlocked(pnlPct: Double) = pnlPct < 0

    /** ④ + ①② 的表格标记：试仓D2 / 转亏离场 / 浮亏禁加 / 浮盈可加 / MA60↑↓。 */
    suspend fun flags(
        dao: DailySnapshotDao, code: String, buyDate: String, avgCost: Double, cur: Double
    ): List<String> {
        val out = ArrayList<String>(4)
        if (avgCost <= 0) return out
        val pnl = (cur / avgCost - 1) * 100
        val days = tradingDaysSince(dao, code, buyDate)
        if (pnl <= 0 && days <= TRIAL_DAYS) out.add("试仓D$days")
        val peakPct = (peakPrice(dao, code, buyDate, cur) / avgCost - 1) * 100
        if (pnl < 0 && peakPct >= PEAK_PCT) out.add("转亏离场")
        if (addOnBlocked(pnl)) out.add("浮亏禁加") else out.add("浮盈可加")
        val (ma, above) = ma60(dao, code, cur)
        if (ma > 0) out.add(if (above) "MA60↑" else "MA60↓")
        return out
    }
}
