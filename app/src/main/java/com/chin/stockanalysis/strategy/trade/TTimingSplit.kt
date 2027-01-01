package com.chin.stockanalysis.strategy.trade

/** 1m 量价方向分流与低吸量能确认（镜像 PC `smalltools/t/t_timing_split.py`，手册 §322/§323）。
 *
 * 纯计算、无未来函数：输入旧→新升序的 1m bar(close/open/high/low/volume) 与当前价。
 *  · 3根1m斜率≥RALLY_SLOPE_MIN_PCT 且 VWAP上方≥RALLY_VWAP_MIN_PCT → RTS(反T高抛)
 *  · 3根1m斜率≤FALL_SLOPE_MAX_PCT → HOLD(不接飞刀)
 *  · VWAP下方企稳且通过 volumeConfirm → BUY(正T低吸)；无量 → HOLD(不低吸也不追高抛)
 */
object TTimingSplit {
    data class Bar(val c: Double, val o: Double = c, val h: Double = c, val l: Double = c, val v: Double = 0.0)
    data class Result(val action: String, val slope3Pct: Double, val vwap: Double,
                      val vwapDevPct: Double, val vr3: Double,
                      val upDownVr: Double, val r3P10: Double, val why: String)

    fun vwap(bars: List<Bar>): Double {
        if (bars.isEmpty()) return 0.0
        var num = 0.0; var den = 0.0
        for (b in bars) {
            if (b.v > 0) {
                num += (b.h + b.l + b.c) / 3.0 * b.v
                den += b.v
            }
        }
        return if (den > 0) num / den else bars.map { it.c }.average()
    }

    fun volumeRatio(bars: List<Bar>, n: Int = 3, base: Int = 10): Double {
        if (bars.size < n + 3) return 1.0
        val recent = bars.takeLast(n).map { it.v }.average()
        val prior = bars.takeLast(n + base).dropLast(n).map { it.v }.sorted()
        val med = prior[prior.size / 2]
        return if (med > 0) recent / med else 1.0
    }

    fun volumeConfirm(bars: List<Bar>): Triple<Boolean, Double, Double> {
        if (bars.size < 13) return Triple(false, 1.0, 1.0)
        val w10 = bars.takeLast(10)
        val up = w10.filter { it.c >= it.o }.map { it.v }
        val dn = w10.filter { it.c < it.o }.map { it.v }
        val u = if (up.isNotEmpty()) up.average() else 0.0
        val d = if (dn.isNotEmpty()) dn.average() else 0.0
        val upDown = if (d > 0) u / d else if (u > 0) 2.0 else 1.0
        val r3 = bars.takeLast(3).map { it.v }.average()
        val p10 = bars.takeLast(13).dropLast(3).map { it.v }.average()
        val r3P10 = if (p10 > 0) r3 / p10 else 1.0
        val cl = bars.map { it.c }
        val slope3 = (cl.last() / cl[cl.size - 3] - 1.0) * 100.0
        val vw = vwap(bars)
        val dev = if (vw > 0) (cl.last() / vw - 1.0) * 100.0 else 0.0
        val vr3 = volumeRatio(bars)
        val activeBuy = upDown >= TCommon.FWD_UP_DOWN_VR_MIN ||
                (r3P10 >= TCommon.FWD_R3_P10_MIN && slope3 >= 0.15)
        val ok = activeBuy && vr3 >= TCommon.FWD_VR_MIN && dev <= TCommon.FWD_VWAP_DEV_MAX_PCT
        return Triple(ok, upDown, r3P10)
    }

    fun judge(bars: List<Bar>, price: Double = 0.0): Result {
        val empty = Result("HOLD", 0.0, 0.0, 0.0, 0.0, 1.0, 1.0, "1m窗口不足")
        if (bars.size < 13) return empty
        val px = if (price > 0) price else bars.last().c
        val cl = bars.map { it.c }
        if (cl.takeLast(3).minOrNull() ?: 0.0 <= 0.0) return empty
        val slope3 = (cl.last() / cl[cl.size - 3] - 1.0) * 100.0
        val vw = vwap(bars)
        val dev = if (vw > 0) (px / vw - 1.0) * 100.0 else 0.0
        val vr3 = volumeRatio(bars)
        val (volOk, upDown, r3P10) = volumeConfirm(bars)
        val volWhy = "阳/阴量比%.2f、近3/前10量比%.2f、3m量比%.2f、VWAP偏离%+.2f%% → %s".format(
            upDown, r3P10, vr3, dev, if (volOk) "支持低吸" else "不支持低吸")
        val action: String
        val why: String
        when {
            slope3 >= TCommon.RALLY_SLOPE_MIN_PCT && dev >= TCommon.RALLY_VWAP_MIN_PCT -> {
                action = "RTS"
                why = "1m快速上冲(3m斜率%+.2f%%，VWAP上方%+.2f%%)→反T高抛".format(slope3, dev)
            }
            slope3 <= TCommon.FALL_SLOPE_MAX_PCT -> {
                action = "HOLD"
                why = "1m持续下行(3m斜率%+.2f%%)→不接飞刀".format(slope3)
            }
            dev <= TCommon.DIP_VWAP_MAX_PCT && slope3 >= TCommon.FALL_SLOPE_MAX_PCT && volOk -> {
                action = "BUY"
                why = "VWAP下方%+.2f%%企稳且%s→正T低吸".format(dev, volWhy)
            }
            else -> {
                action = "HOLD"
                why = "方向或量能未确认(3m%+.2f%%/VWAP%+.2f%%)→观望；%s".format(slope3, dev, volWhy)
            }
        }
        return Result(action, slope3, vw, dev, vr3, upDown, r3P10, why)
    }
}
