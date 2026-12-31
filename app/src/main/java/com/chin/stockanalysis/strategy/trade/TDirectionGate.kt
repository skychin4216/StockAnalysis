package com.chin.stockanalysis.strategy.trade

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity

/**
 * 做T方向闸门（2026-11-27 用户定稿，PC `smalltools/_t_direction_gate.py` 一比一镜像）。
 *
 * 用户口径：
 *   做T先定位【股票走势】以及【大盘走势】
 *     大盘跌 + 个股趋势向上 → 先卖再买（反T）
 *     大盘向上 + 个股趋势向上 → 先买后卖（正T）
 *
 * 手册依据：
 *   - docs/持仓管理/做T作战手册.md：大盘20日跌幅<-8% 全账户停做、中轨向下+大盘跌停做
 *   - docs/持仓管理/日内做T策略_BB_OBV_WR_KDJ.md：BB定边界/OBV验资金/WR判极端(0~100口径
 *     >80超卖偏多、<20超买偏空)/KDJ确认转折；WR钝化屏蔽；10:00-14:45 才下单
 *
 * 日线入参按 date 升序或降序均可（内部统一成升序）。无指数快照时用个股近20日方向近似。
 */
object TDirectionGate {

    data class Result(
        val allow: Boolean,
        val prefer: String?,          // "RTS" 先卖后买 / "BUY" 先买后卖 / null
        val reason: String,
        val wr: Double = 50.0,
        val pb: Double = 50.0,
        val obvUp: Boolean = false,
        val obvDn: Boolean = false,
        val trend: String = "FLAT",
        val indexTrend: String = "FLAT",
        val sessionOk: Boolean = true
    )

    private const val WR_OVERSOLD = TCommon.WR_OVERSOLD       // WR>80 超卖(偏多)
    private const val WR_OVERBOUGHT = TCommon.WR_OVERBOUGHT   // WR<20 超买(偏空)

    private fun empty(reason: String, trend: String = "FLAT", indexTrend: String = "FLAT",
                      sessionOk: Boolean = true, wr: Double = 50.0, pb: Double = 50.0,
                      obvUp: Boolean = false, obvDn: Boolean = false) =
        Result(false, null, reason, wr, pb, obvUp, obvDn, trend, indexTrend, sessionOk)

    private fun wr10(h: List<Double>, l: List<Double>, c: List<Double>, t: Int): Double {
        if (t < 9) return 50.0
        val hh = h.subList(t - 9, t + 1).maxOrNull() ?: return 50.0
        val ll = l.subList(t - 9, t + 1).minOrNull() ?: return 50.0
        return if (hh > ll) (hh - c[t]) / (hh - ll) * 100.0 else 50.0
    }

    private fun pb20(c: List<Double>, t: Int): Double {
        if (t < 19) return 50.0
        val w = c.subList(t - 19, t + 1)
        val m = w.average()
        val sd = kotlin.math.sqrt(w.sumOf { (it - m) * (it - m) } / 20.0)
        return if (sd > 1e-9) (c[t] - (m - 2 * sd)) / (4 * sd) * 100.0 else 50.0
    }

    /** PC 日更的早盘承接豁免名单（etf_sector_trend.json / early_absorb_exempt）。 */
    fun earlyAbsorbExempt(context: android.content.Context, code: String): Boolean {
        return try {
            val root = org.json.JSONObject(context.assets.open("data/etf_sector_trend.json")
                .bufferedReader().use { it.readText() })
            val c6 = code.takeLast(6)
            val ex = root.optJSONArray("early_absorb_exempt") ?: return false
            (0 until ex.length()).any { ex.optString(it).takeLast(6) == c6 }
        } catch (_: Exception) { false }
    }

    /** 板块层（大盘 > 板块 > 个股）：读 assets/data/etf_sector_trend.json，与 PC t_sector_gate 同源。 */
    fun sectorTrendOf(context: android.content.Context, code: String): Pair<String, String> = try {
        val txt = context.assets.open("data/etf_sector_trend.json")
            .bufferedReader().use { it.readText() }
        val root = org.json.JSONObject(txt)
        if (root.optBoolean("stale")) Pair("flat", "")
        else {
            val c6 = code.takeLast(6)
            val ov = root.optJSONObject("stock_overrides")?.optJSONObject(c6)
            val etfSector = mapOf("588170" to "半导体", "588000" to "半导体", "512480" to "半导体",
                "588710" to "半导体", "159995" to "半导体", "512880" to "证券")
            val sname = ov?.optString("sector").orEmpty().ifBlank { etfSector[c6].orEmpty() }
            val trend = root.optJSONObject("sectors")?.optJSONObject(sname)?.optString("trend")
                ?.ifBlank { ov?.optString("trend").orEmpty() }.orEmpty()
                .ifBlank { "flat" }
            val eff = if (trend.lowercase() == "down" && earlyAbsorbExempt(context, c6)) "flat" else trend.lowercase()
            Pair(eff, sname)
        }
    } catch (_: Exception) { Pair("flat", "") }

    /**
     * 早盘 09:30~10:00「快速拉起+低位放量承接 / 低开近BOLL下沿」确认（镜像 PC `t/early_absorb.py`）。
     * 依据 bt/t_sector_gate_early_bt.py：板块down但确认成立时正T胜率 69.8%/PF 2.31。
     */
    fun earlyAbsorbConfirmed(
        minute: com.chin.stockanalysis.strategy.data.MinuteTrendFetcher.MinuteResult,
        bollLower: Double, bollWidth: Double, nowHhmm: Int
    ): Boolean {
        if (nowHhmm !in 930..1000) return false
        val early = minute.points.filter { it.time.replace(":", "") in "0930".."1000" }
        if (early.size < 15) return false
        val li = early.indices.minByOrNull { early[it].price } ?: return false
        if (li + 1 >= early.size) return false
        val low = early[li].price
        val pre = early.subList(maxOf(0, li - 20), li).map { it.volumeMin.toDouble() }
        val med = if (pre.isEmpty()) 1.0 else (pre.sorted()[pre.size / 2].takeIf { it > 0 } ?: 1.0)
        val post = early.subList(li + 1, minOf(early.size, li + 4))
        val vr = if (post.isEmpty()) 0.0 else post.map { it.volumeMin.toDouble() }.average() / med
        val hiAfter = early.subList(li + 1, minOf(early.size, li + 11)).maxOfOrNull { it.price } ?: low
        val rally = if (low > 0) (hiAfter / low - 1.0) else 0.0
        val condA = rally >= 0.004 && vr >= 1.5
        val gap = if (minute.prevClose > 0 && early.first().price > 0)
            (early.first().price / minute.prevClose - 1.0) else 0.0
        val condB = bollLower > 0 && bollWidth > 0 && gap <= -0.003 && low <= bollLower + 0.2 * bollWidth
        return condA || condB
    }

    fun direction(
        snaps: List<DailySnapshotEntity>,
        indexSnaps: List<DailySnapshotEntity> = emptyList(),
        nowHhmm: Int = -1,
        sectorTrend: String = "flat",
        sectorName: String = "",
        earlyAbsorbOk: Boolean = false
    ): Result {
        val bars = if (snaps.size >= 2 && snaps[0].date > snaps[snaps.size - 1].date)
            snaps.asReversed() else snaps
        if (bars.size < 60) return empty("日线不足")

        val c = bars.map { kotlin.math.max(0.0, it.close) }
        val h = bars.mapIndexed { i, b -> if (b.high > 0) b.high else c[i] }
        val l = bars.mapIndexed { i, b -> if (b.low > 0) b.low else c[i] }
        val v = bars.map { kotlin.math.max(0.0, it.volume.toDouble()) }
        val t = c.size - 1

        // ── 手册第一层：大盘硬门槛 ──
        var idxTrend = "FLAT"
        var idxDev = 0.0
        if (indexSnaps.size >= 21) {
            val ib = if (indexSnaps[0].date > indexSnaps[indexSnaps.size - 1].date)
                indexSnaps.asReversed() else indexSnaps
            val ic = ib.map { it.close }
            idxDev = (ic[ic.size - 1] / ic[ic.size - 21] - 1) * 100.0
            idxTrend = if (idxDev < -1) "DOWN" else if (idxDev > 1) "UP" else "FLAT"
            if (idxDev < -8) return empty("大盘20日跌幅${"%.1f".format(idxDev)}%<-8% → 全账户停做T",
                indexTrend = idxTrend)
        } else {
            idxDev = (c[t] / c[t - 20] - 1) * 100.0
            idxTrend = if (idxDev < -1) "DOWN" else if (idxDev > 1) "UP" else "FLAT"
        }

        // ── 个股趋势结构：MA20 vs MA60 ──
        val ma20 = c.subList(t - 19, t + 1).average()
        val ma60 = c.subList(t - 59, t + 1).average()
        val stockUp = c[t] > ma20 && ma20 > ma60
        val stockDown = c[t] < ma20 && ma20 < ma60
        val trend = if (stockUp) "UP" else if (stockDown) "DOWN" else "FLAT"

        // 中轨向下 + 大盘跌 → 单边市停做；早盘分时承接确认豁免（与 PC t_direction_gate 同口径）
        val ma20Prev = c.subList(t - 24, t - 4).average()
        val hhmmNow = if (nowHhmm >= 0) nowHhmm else run {
            val n = java.time.LocalTime.now(); n.hour * 100 + n.minute
        }
        val earlyOk = earlyAbsorbOk && hhmmNow in 930..999
        if (ma20 < ma20Prev && c[t] < ma20 && idxTrend == "DOWN" && !earlyOk)
            return empty("中轨向下+大盘跌 → 单边市停做T", trend, idxTrend)

        // ── 四维指标（BB %B / OBV / WR / KDJ J）──
        val wr = wr10(h, l, c, t)
        val pb = pb20(c, t)
        val obv = DoubleArray(c.size)
        for (k in 1 until c.size)
            obv[k] = obv[k - 1] + (if (c[k] > c[k - 1]) v[k] else if (c[k] < c[k - 1]) -v[k] else 0.0)
        val obvUp = obv[t] > obv[t - 1] && obv[t - 1] <= obv.copyOfRange(t - 6, t).minOrNull()!!
        val obvDn = obv[t] < obv[t - 1] && obv[t - 1] >= obv.copyOfRange(t - 6, t).maxOrNull()!!
        val hh9 = h.subList(t - 8, t + 1).maxOrNull() ?: c[t]
        val ll9 = l.subList(t - 8, t + 1).minOrNull() ?: c[t]
        val j = if (hh9 > ll9) (c[t] - ll9) / (hh9 - ll9) * 100.0 else 50.0
        val wrDull = (t - 2..t).all { val w = wr10(h, l, c, it); w >= 98.0 || w <= 2.0 }

        // ── 时间窗：10:00-14:45 才下单；早盘承接确认豁免 ──
        val hhmm = hhmmNow
        val sessionOk = (hhmm in 1000..1445) || earlyOk
        if (!sessionOk) return empty("非做T时段($hhmm)：10:00-14:45才下单", trend, idxTrend, false,
            wr, pb, obvUp, obvDn)

        // ── 方向判定（用户定稿）──
        var prefer: String? = null
        val reasons = mutableListOf<String>()
        when {
            idxTrend == "DOWN" && (stockUp || trend == "FLAT") -> {
                prefer = "RTS"
                reasons.add("大盘跌${"%.1f".format(idxDev)}%+个股$trend → 反T(先卖后买)")
            }
            idxTrend == "UP" && stockUp -> {
                prefer = "BUY"
                reasons.add("大盘涨${"%.1f".format(idxDev)}%+个股向上 → 正T(先买后卖)")
            }
            idxTrend == "DOWN" && stockDown && !earlyOk ->
                return empty("大盘跌+个股也弱 → 停做(不接飞刀)", trend, idxTrend, true, wr, pb)
            else -> {
                prefer = if (wr > WR_OVERSOLD && pb < 35 && obvUp) "BUY"
                         else if (wr < WR_OVERBOUGHT && pb > 65 && obvDn) "RTS"
                         else null
                reasons.add("震荡市按四维共振定方向(WR${"%.0f".format(wr)}/%B${"%.0f".format(pb)})")
            }
        }

        if (earlyOk && prefer == null) prefer = "BUY"

        // ── 板块层闸（大盘 > 板块 > 个股）：板块下行默认禁正T低吸；早盘承接确认豁免 ──
        if (sectorTrend.lowercase() == "down" && prefer == "BUY" && !earlyOk) {
            reasons.add("板块${sectorName.ifBlank { "未知" }}trend=down → 禁正T低吸/买回（早盘无放量承接确认，只许反T高抛减仓）")
            return empty(reasons.joinToString("; "), trend, idxTrend, true, wr, pb, obvUp, obvDn)
        }

        // ── 四维共振确认 ──
        var ok: Boolean
        if (prefer == "BUY") {
            ok = (pb < 50 || obvUp) && wr >= WR_OVERBOUGHT
            if (wrDull) ok = ok && obvUp
            if (j > 90) { ok = false; reasons.add("J>90超买不宜低吸") }
        } else {
            ok = (pb > 50 || obvDn) && wr <= WR_OVERSOLD
            if (wrDull) ok = ok && obvDn
            if (j < 10) { ok = false; reasons.add("J<10超卖不宜高抛") }
        }
        if (!ok) return empty("四维未共振: ${reasons.joinToString("; ")}", trend, idxTrend, true,
            wr, pb, obvUp, obvDn)

        return Result(true, prefer, reasons.joinToString("; "), wr, pb, obvUp, obvDn,
            trend, idxTrend, true)
    }
}
