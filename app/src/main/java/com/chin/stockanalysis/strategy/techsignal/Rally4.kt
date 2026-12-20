package com.chin.stockanalysis.strategy.techsignal

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity

/**
 * 大涨前四特征（2026-12-20 用户口径）—— APK 镜像 PC `smalltools/screen/rally4.py`。
 *
 * a 涨停：近 60 日至少一次涨停（主板 9.6% / 双创 19.5% / 北交 29.5% / ST 4.8%）
 * b 连阳：近 10 日内出现 2 根连续阳线（close > open）
 * c 放量：近 20 日至少一天成交量 ≥ 2.0 × 20 日均量
 * d 向上跳空缺口：近 20 日至少一天 low > 前一日 high
 *
 * 实证：硬门槛会大幅减少样本（WBO+中线 122 笔仅 16 笔全中；中线三态 35 笔仅 2 笔），
 * 因此默认 **加分优先**（+5/特征，全中再 +10）；`rally4_mode=on` 才硬筛。
 */
object Rally4 {
    const val LU_WIN = 60
    const val YANG_WIN = 10
    const val YANG_N = 2
    const val VOL_WIN = 20
    const val VOL_MULT = 2.0
    const val GAP_WIN = 20
    const val BONUS_PER = 5.0
    const val BONUS_ALL = 10.0

    data class Result(
        val a: Boolean, val b: Boolean, val c: Boolean, val d: Boolean,
        val passed: Boolean, val count: Int, val score: Double
    )

    fun limitUpThr(code: String, name: String = ""): Double {
        val c = code.trim().lowercase()
        val bare = (if (c.startsWith("sh") || c.startsWith("sz") || c.startsWith("bj")) c.substring(2) else c)
            .takeLast(6)
        val nm = name.uppercase().replace("*", "")
        return when {
            nm.startsWith("ST") || name.contains("退") -> 4.8
            bare.startsWith("30") || bare.startsWith("68") -> 19.5
            bare.startsWith("8") || bare.startsWith("4") -> 29.5
            else -> 9.6
        }
    }

    fun evaluate(bars: List<DailySnapshotEntity>, i: Int = bars.size - 1,
                 code: String = "", name: String = ""): Result {
        val n = bars.size
        if (n == 0 || i < 25 || i >= n) {
            return Result(false, false, false, false, false, 0, 0.0)
        }
        val thr = limitUpThr(code, name)
        var a = false
        for (j in maxOf(1, i - LU_WIN + 1)..i) {
            val pc = bars[j - 1].close
            val c = bars[j].close
            if (pc > 0 && (c / pc - 1.0) * 100.0 >= thr) { a = true; break }
        }
        var b = false
        for (end in maxOf(1, i - YANG_WIN + 1)..i) {
            var ok = true
            for (j in end - YANG_N + 1..end) {
                val c = bars[j].close
                val o = if (bars[j].open > 0) bars[j].open else c
                if (!(c > o)) { ok = false; break }
            }
            if (ok) { b = true; break }
        }
        val vols = (maxOf(0, i - 20)..i).map { bars[it].volume.toDouble() }
        val avg = if (vols.isNotEmpty()) vols.average() else 0.0
        var c = false
        if (avg > 0) {
            for (j in maxOf(0, i - VOL_WIN + 1)..i) {
                if (bars[j].volume.toDouble() >= VOL_MULT * avg) { c = true; break }
            }
        }
        var d = false
        for (j in maxOf(1, i - GAP_WIN + 1)..i) {
            val lo = bars[j].low
            val ph = bars[j - 1].high
            if (lo > 0 && ph > 0 && lo > ph * 1.001) { d = true; break }
        }
        val cnt = (if (a) 1 else 0) + (if (b) 1 else 0) + (if (c) 1 else 0) + (if (d) 1 else 0)
        val passed = cnt == 4
        val score = cnt * BONUS_PER + (if (passed) BONUS_ALL else 0.0)
        return Result(a, b, c, d, passed, cnt, score)
    }

    fun tag(r: Result): String {
        val sb = StringBuilder()
        if (r.a) sb.append('a')
        if (r.b) sb.append('b')
        if (r.c) sb.append('c')
        if (r.d) sb.append('d')
        return if (sb.isEmpty()) "" else " ｜大涨前4特征(${sb}${if (r.passed) "·全中" else ""})"
    }
}
