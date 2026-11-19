package com.chin.stockanalysis.strategy.gate

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.techsignal.TechSignalEngine
import com.chin.stockanalysis.strategy.trade.PositionAdvice
import com.chin.stockanalysis.strategy.trade.ui.TechChartKit
import java.time.LocalDate

/**
 * 大盘闸（2026-11-16 用户口径）—— **APK 端镜像**，PC 侧单一事实源：
 * `smalltools/_bench_gate.py`。改阈值/规则必须两端同步改。
 *
 * 口径：
 *  1. 基准选择：688/689→科创50(sh000688)、300/301→创业板(sz399006)、
 *     其余（传统/高息/能源）→上证(sh000001)；本机缺该指数日线 → 回落上证。
 *  2. 放行条件：**基准买点共振 ≥ [MIN_STRONG] 档** 或 **基准收盘站上 MA20**；
 *     两者都不满足 → 不建仓。
 *  3. 共振口径与详情页共振卡完全一致（7 信号 ±2 日聚类、≥2 个不同信号算共振），
 *     窗口统一取最近 [LOOKBACK] 根（与 PC 一致，否则 EMA 起点不同会让两端档位对不上）。
 *
 * 为什么要有：用户 2026-11-16「个股共振买入亏本，多半是没看大盘」——
 * 股价下跌时做 T 的价差补不回持仓亏损，所以大盘不走强就不建仓。
 * 回测旁证（`smalltools/_resonance_hold_vs_t.py`，8.3 万事件）：基准跌破 MA20 时
 * 20 日持有 +2.32%、做T后 +2.09%（做T净贡献 −0.23pp）；站上 MA20 时 +3.10% → +6.54%（+3.44pp）。
 */
object BenchGate {

    private const val TAG = "BenchGate"
    const val MIN_STRONG = 2
    const val LOOKBACK = 120
    private const val MIN_BARS = 40

    data class Res(
        val allow: Boolean,
        val text: String,
        val bench: String,
        val idxName: String,
        val strength: Int,
        val above: Boolean,
        val close: Double,
        val ma20: Double
    )

    /** benchCode|date → 指数状态（同一轮选股/同一批买入只算一次） */
    private val stateCache = HashMap<String, Res>()

    fun invalidate() = stateCache.clear()

    /** 指数状态摘要（不含个股），拆开便于详情页/测试复用。 */
    suspend fun stateOf(ctx: Context, benchCode: String, dateKey: String): Res? {
        val key = "$benchCode|$dateKey"
        stateCache[key]?.let { return it }
        val dao = StockDatabase.getInstance(ctx).dailySnapshotDao()
        val snaps = runCatching { dao.getByCode(benchCode, LOOKBACK).sortedBy { it.date } }
            .getOrDefault(emptyList())
        if (snaps.size < MIN_BARS) return null
        val bars = snaps.map {
            TechSignalEngine.TechBar(
                it.date,
                if (it.open == 0.0) it.close else it.open,
                it.high, it.low, it.close, it.volume.toDouble()
            )
        }
        val outcome = runCatching {
            TechSignalEngine.evaluate(bars, TechSignalEngine.Sig.values().toSet(), null)
        }.getOrNull() ?: return null
        // 裸口径（不压缩）——与 PC _bench_gate 同语义；压缩版会把「最后一根」并进前一天的簇而读成 0 档
        val (rb, _) = TechChartKit.lastResonanceRaw(outcome, bars.size)
        val ma20 = snaps.takeLast(20).map { it.close }.average()
        val last = snaps.last().close
        val above = last >= ma20
        val name = NAME_OF[benchCode] ?: benchCode
        val allow = rb >= MIN_STRONG || above
        val r = Res(
            allow = allow,
            text = "%s %.2f · 买点共振%d档 · %sMA20(%.2f) → %s".format(
                name, last, rb, if (above) "站上" else "跌破", ma20,
                if (allow) "可建仓" else "建议不建仓"
            ),
            bench = benchCode, idxName = name, strength = rb, above = above,
            close = last, ma20 = ma20
        )
        stateCache[key] = r
        return r
    }

    private val NAME_OF = mapOf(
        "sh000001" to "上证", "sz399006" to "创业板", "sh000688" to "科创50"
    )

    /**
     * 个股是否允许建仓。
     * @param dateKey 数据日（默认今天，用于当日缓存；回测/指定日可传历史日）
     */
    suspend fun evaluate(ctx: Context, code: String, name: String = "", dateKey: String? = null): Res {
        val dk = dateKey ?: LocalDate.now().toString()
        var (bench, idxName) = PositionAdvice.boardIndex(code)
        var st = runCatching { stateOf(ctx, bench, dk) }.getOrNull()
        if (st == null && bench != "sh000001") {
            // 本机缺科创50/创业板日线 → 回落上证（用户口径）
            val alt = runCatching { stateOf(ctx, "sh000001", dk) }.getOrNull()
            if (alt != null) {
                bench = "sh000001"; idxName = "上证(回落)"
                st = alt
            }
        }
        if (st == null) {
            Log.i(TAG, "大盘闸：$idxName 无本地日线，放行 $code($name)")
            return Res(true, "$idxName 无本地日线，无法判断大盘", bench, idxName, 0, false, 0.0, 0.0)
        }
        return if (st.idxName == idxName) st else st.copy(idxName = idxName)
    }
}
