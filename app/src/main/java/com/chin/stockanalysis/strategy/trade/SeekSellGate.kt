package com.chin.stockanalysis.strategy.trade

import android.content.Context
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import org.json.JSONObject

/**
 * 持仓「寻找机会卖出」纯算法镜像（PC `smalltools/t/seek_sell.py`，手册 §331/§332）。
 *
 * 2026-12-31 用户口径：
 *  · 盈利 ≥ minGainPct（默认 2%）且出现拐点 → 寻高卖出；
 *  · 未达 2% 但出现明确走弱信号（MACD 刚变绿/红柱收窄+量能转弱、KDJ K下穿D、
 *    OBV/BB 自上向下穿均线、1m 放量阳线尖峰后 OBV/BB/斜率拐头）→ 走弱离场；
 *  · ≥2% 但未现走弱拐点 → 持有观察，继续寻高。
 *
 * 只给建议、不下单；APK 无 1m 数据源时 bars 传空，日级判据仍生效。
 */
object SeekSellGate {
    const val DEFAULT_MIN_GAIN = 2.0

    data class Result(val ok: Boolean, val action: String, val mode: String,
                      val gainPct: Double, val minGainPct: Double,
                      val price: Double, val sellPrice: Double,
                      val reasons: List<String>, val why: String)

    /** PC 单票意图（filesDir/seek_sell_intents.json，由 push_latest.items.seek_sell_intents 下发）。 */
    private fun loadIntent(ctx: Context, code: String): JSONObject? {
        val c6 = code.takeLast(6)
        val f = java.io.File(ctx.filesDir, "seek_sell_intents.json")
        if (!f.isFile) return null
        return runCatching {
            val root = JSONObject(f.readText())
            val intents = root.optJSONObject("intents") ?: root
            val v = intents.optJSONObject(c6)
            if (v != null && v.optBoolean("enabled", false)) v else null
        }.getOrNull()
    }

    fun enabled(ctx: Context, code: String): Boolean = loadIntent(ctx, code) != null

    /** 按持仓股票读取最低浮盈阈值（未设置则用 DEFAULT_MIN_GAIN=2.0）。 */
    fun minGainFor(ctx: Context, code: String): Double =
        loadIntent(ctx, code)?.optDouble("min_gain_pct", DEFAULT_MIN_GAIN) ?: DEFAULT_MIN_GAIN

    fun evaluate(cost: Double, price: Double, minGainPct: Double = DEFAULT_MIN_GAIN,
                 snaps: List<DailySnapshotEntity>, bars: List<TTimingSplit.Bar> = emptyList()): Result {
        if (price <= 0 || cost <= 0) {
            return Result(false, "HOLD", "无有效现价/成本", 0.0, minGainPct, price, price,
                emptyList(), "无有效现价/成本")
        }
        val gain = (price / cost - 1.0) * 100.0
        val sorted = snaps.sortedBy { it.date }
        val ig = if (sorted.size >= 35) runCatching { IndicatorGate.evaluate(sorted) }.getOrNull() else null
        val vc = if (bars.size >= 13) runCatching { TTimingSplit.volumeConfirm(bars) }.getOrNull() else null
        val volOk = vc?.first ?: true
        val intraday = runCatching { PositionTrailAlert.intradaySignal(bars, cost) }.getOrNull()
        val reasons = ArrayList<String>()
        if (ig?.macdJustGreen == true || (ig?.macdHistShrink == true && ig.macdLabel.contains("红柱收窄")))
            reasons.add("MACD ${ig.macdLabel}（动能转弱）")
        if (ig?.kdjDead == true) reasons.add("KDJ ${ig.kdjLabel}")
        if (ig?.obvBbCrossDown == true) reasons.add("OBV/BB 自上向下穿均线（${ig.obvBbLabel}）")
        if (intraday != null) reasons.add("1m 放量阳线尖峰后 OBV/BB/斜率拐头（回撤${kotlin.math.abs(intraday.pullbackPct)}%）")
        if (vc != null && !volOk) reasons.add("量能确认转弱（阳/阴量比%.2f）".format(vc.second))
        // 与 PC 一致：明确走弱即可卖，不设 +2% 前置硬闸
        val weak = intraday != null || ig?.macdJustGreen == true || ig?.kdjDead == true ||
            ig?.obvBbCrossDown == true || (ig?.macdHistShrink == true && !volOk)
        val mode = if (weak && gain >= minGainPct) "寻高卖出(≥%+.1f%%)".format(minGainPct)
            else if (weak) "走弱离场(未达%+.1f%%)".format(minGainPct) else "持有观察"
        val sellPx = if (intraday != null) maxOf(price, intraday.peak * 0.998) else price
        val why = if (weak) "%s｜%s".format(mode, reasons.joinToString("；"))
            else if (gain >= minGainPct) "浮盈%+.2f%%≥%+.1f%%但未现走弱拐点→继续寻高".format(gain, minGainPct)
            else "浮盈%+.2f%%<%+.1f%%且无走弱信号→继续持有".format(gain, minGainPct)
        return Result(weak, if (weak) "SEEK_SELL" else "HOLD", mode, gain, minGainPct,
            price, sellPx, reasons, why)
    }
}
