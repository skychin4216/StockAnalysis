package com.chin.stockanalysis.strategy.techsignal

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.ResonanceAlgo
import com.chin.stockanalysis.strategy.trade.ui.TechChartKit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * WBO 短线选股（Wave + BB + OBV 波谷共振，2026-11-26）。
 * APK 本机算法 = PC _wave_main_battle.py 的 Kotlin 镜像（WboCore.kt），
 * 不再消费 PC 推送候选（用户定稿：APK 端实现一样算法，双端口径一致）。
 *
 * WaveDirection 仅供详情页显示，不参与选股。
 */
object WboShort {

    /** 中军：MA5>MA10>MA20（镜像 _wbo_short._mid_ma_bull）。 */
    private fun midMaBull(closes: List<Double>, i: Int): Boolean {
        if (i < 20) return false
        val ma5 = closes.subList(i - 4, i + 1).average()
        val ma10 = closes.subList(i - 9, i + 1).average()
        val ma20 = closes.subList(i - 19, i + 1).average()
        return ma5 > ma10 && ma10 > ma20
    }

    /** OBV 近5日不拐头向下（镜像 _wbo_short._obv_not_down）。 */
    private fun obvNotDown(bars: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>, i: Int, n: Int = 5): Boolean {
        if (i < n) return false
        var obv = 0.0
        val seq = mutableListOf<Double>()
        for (k in i - n + 1..i) {
            if (k <= 0) break
            val pc = bars[k - 1].close.toDouble()
            val cc = bars[k].close.toDouble()
            val v = bars[k].volume.toDouble()
            if (cc > pc) obv += v else if (cc < pc) obv -= v
            seq.add(obv)
        }
        return seq.size >= n && seq.last() >= seq.first()
    }

    /** 振幅>=3%（镜像 _wbo_short._amp_ge3）。 */
    private fun ampGe3(bars: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>, i: Int, thr: Double = 3.0): Boolean {
        if (i < 20) return false
        val amps = mutableListOf<Double>()
        for (k in i - 19..i) {
            if (k <= 0) continue
            val pc = bars[k - 1].close.toDouble()
            if (pc > 0) amps.add((bars[k].high.toDouble() - bars[k].low.toDouble()) / pc * 100)
        }
        if (amps.isEmpty()) return false
        val sorted = amps.sorted()
        val med = if (sorted.size % 2 == 1) sorted[sorted.size / 2]
                  else (sorted[sorted.size / 2 - 1] + sorted[sorted.size / 2]) / 2
        return med >= thr
    }

    /** KDJ J 值(9,3,3)，镜像 _market_regime_boost.kdj_j。 */
    private fun kdjJ(bars: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>, i: Int): Double {
        var k = 50.0; var d = 50.0
        for (t in maxOf(8, i - 8)..i) {
            val hh = bars.subList(maxOf(0, t - 8), t + 1).maxOfOrNull { it.high.toDouble() } ?: continue
            val ll = bars.subList(maxOf(0, t - 8), t + 1).minOfOrNull { it.low.toDouble() } ?: continue
            val rsv = if (hh > ll) (bars[t].close.toDouble() - ll) / (hh - ll) * 100 else 50.0
            k = (2 * k + rsv) / 3; d = (2 * d + k) / 3
        }
        return 3 * k - 2 * d
    }

    /** 市场分档补充：熊市(上证跌透)KDJ超卖/已涨缩量；震荡已涨缩量；牛市不加。 */
    private fun regimeBonus(bars: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>,
                            i: Int, marketBars: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>): Pair<Int, String> {
        if (marketBars.size < 25) return 0 to ""
        val mc = marketBars.map { it.close.toDouble() }
        val lab = when {
            mc.last() / mc[mc.size - 21] - 1 <= -0.10 -> "跌透"
            mc.last() / mc[mc.size - 21] - 1 >= 0.10 -> "强势"
            else -> "中线"
        }
        val chg20 = if (i >= 20) bars[i].close.toDouble() / bars[i - 20].close.toDouble() - 1 else 0.0
        val up = chg20 > 0.10
        val vr = if (i >= 5) {
            val base = bars.subList(i - 5, i).map { it.volume.toDouble() }.average()
            if (base > 0) bars[i].volume.toDouble() / base else 1.0
        } else 1.0
        var bonus = 0; val notes = StringBuilder()
        if (lab == "跌透") {
            val j = kdjJ(bars, i)
            if (j < 20) { bonus += 5; notes.append(" 熊市KDJ超卖(${j.toInt()})") }
            if (up && vr < 0.8) { bonus += 6; notes.append(" 已涨缩量惜售") }
        } else if (lab == "中线" && up && vr < 0.8) {
            bonus += 2; notes.append(" 已涨缩量")
        }
        return bonus to notes.toString()
    }

    data class Pick(
        val code: String,
        val name: String,
        val score: Int,
        val reason: String,
        val scheme: String,
        val flag: String,
        val signalDate: String
    )

    /** 从本机日线扫描近 lookback 日的主战场买点（同PC算法）。 */
    suspend fun scan(ctx: Context, codes: List<String>, asof: String? = null,
                     lookback: Int = 3, maxItems: Int = 5): List<Pick> = withContext(Dispatchers.IO) {
        val dao = StockDatabase.getInstance(ctx.applicationContext).dailySnapshotDao()
        val marketBars = try {
            dao.getByCode("sh000001", 60).sortedBy { it.date }
        } catch (_: Exception) { emptyList() }
        val out = mutableListOf<Pick>()
        for (code in codes) {
            if (code.startsWith("sh000") || code.startsWith("sz399")) continue
            val bars = try {
                dao.getByCode(code, 120).sortedBy { it.date }
                    .filter { asof == null || it.date <= asof }
            } catch (_: Exception) { emptyList() }
            if (bars.size < 90) continue
            // 主板过滤（与PC main_board_only默认开一致）
            val bare = code.replace("sh", "").replace("sz", "")
            if (!(bare.startsWith("600") || bare.startsWith("601") || bare.startsWith("603") ||
                  bare.startsWith("605") || bare.startsWith("000") || bare.startsWith("001") ||
                  bare.startsWith("002") || bare.startsWith("003"))) continue
            var hit: Int? = null
            var flag = ""
            for (k in 1..lookback) {
                val i = bars.size - k
                if (i < 30) break
                val mk = WboCore.mark(bars, i)
                if (mk.isNotBlank() && !mk.contains("卖")) {
                    hit = i; flag = mk; break
                }
            }
            if (hit == null) continue
            // 2026-11-28 §120 方法论修正：WBO买点已含OBV谷拐上；MA多头/OBV近5日不下降
            // 与谷拐互斥（重叠3.6%/17.6%），移除；只保留正向补充振幅>=3%（+0.394pp/+0.81pp）
            if (!ampGe3(bars, hit)) continue
            val scheme = when { flag.contains("C") -> "C"; flag.contains("B") -> "B"; else -> "A" }
            // 2026-11-28 §122 深跌加分（pos60<=-30% +12；-30~-15% 半吊子 -5）
            val hi60 = bars.subList(maxOf(0, hit - 59), hit + 1).maxOfOrNull { it.high.toDouble() } ?: 0.0
            val pos = if (hi60 > 0) bars[hit].close.toDouble() / hi60 - 1 else 0.0
            val deepBonus = if (pos <= -0.30) 12 else if (pos <= -0.15) -5 else 0
            val posNote = if (pos <= -0.30) " +深跌优先(${(pos*100).toInt()}%)"
                          else if (pos <= -0.15) " ⚠半吊子下跌(${(pos*100).toInt()}%)" else ""
            // 2026-11-29 §126：详情页信号共振≥3 加分（四档正向 +0.22pp/+1.7pp，不删票只提排序）
            var resBonus = 0
            var resNote = ""
            try {
                val r = ResonanceAlgo.resonance(TechChartKit.barsOf(bars.subList(0, hit + 1)), 3, 3)
                if (r.strongBuy) { resBonus = 8; resNote = " +共振${r.buyCount}" }
            } catch (_: Exception) { }
            val (rgBonus, rgNote) = regimeBonus(bars, hit, marketBars)
            out.add(Pick(
                code = code, name = code,
                score = (if (scheme == "C") 80 else if (scheme == "B") 70 else 60) + deepBonus + resBonus + rgBonus,
                reason = "WBO主战场买($scheme) ${bars[hit].date} $flag$posNote$resNote$rgNote",
                scheme = scheme, flag = flag, signalDate = bars[hit].date
            ))
        }
        out.sortByDescending { it.score }
        out.take(maxItems)
    }

    /** 卖出检查：波峰 + BB/OBV 峰拐下（同PC清仓口径）。 */
    suspend fun sellCheck(ctx: Context, code: String): Pair<Boolean, String> = withContext(Dispatchers.IO) {
        val bars = try {
            StockDatabase.getInstance(ctx.applicationContext).dailySnapshotDao()
                .getByCode(code, 120).sortedBy { it.date }
        } catch (_: Exception) { emptyList() }
        if (bars.size < 30) return@withContext false to "数据不足"
        if (WboCore.isSell(bars)) true to "主战场卖：波峰+BB/OBV峰拐下→清仓"
        else false to "无卖点"
    }
}
