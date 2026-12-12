package com.chin.stockanalysis.strategy.dragon

import java.time.LocalDate
import java.time.temporal.ChronoUnit

/**
 * 龙头识别 v2.5 增量 —— 题材周期年龄 AGE（APK 端镜像）
 *
 * 口径与 PC `smalltools/leader/leader_age.py` 完全一致（来源
 * `refer_docs/v2.5算法与回测/龙头识别算法_v2.5_新增章节.md` §1/§5）：
 *
 *   AGE = 题材存续交易日数 / LIFE_h
 *   LIFE_h：A 产业趋势 120 / B 借壳重组 45 / C 情绪龙头 60 / D 政策脉冲 25
 *   AGE 仓位系数：<0.5 → 1.0；0.5~0.8 → 0.7；0.8~1.0 → 0.4；>1.0 → 0.2
 *   H_eff = H × (1.2 − 0.4 × clip(AGE, 0, 1.2))（H 归零仍一票否决）
 *   升级（满足 2/3）：存续>40日且龙头未换 / ≥2只大二波 / H 由<0.5 回升>0.7
 *                     → LIFE_h ×2（AGE 自动减半）
 *
 * ⚠ 本仓实测（`leader_age_bt.py`，2010-2026 / 13226 严格龙头样本，fwd5）：
 *   青春期 +0.99% / 成熟期 −0.34% / 末期 −0.15% / 超期 +0.01%
 *   → 「青春期最好、成熟末期最差」成立；「超期必亏」不成立，故超期档只做提示不硬砍。
 *   默认 `mode = "report"`（只展示读数），要压仓位需显式传 `mode = "on"`。
 */
object LeaderAgeAlgo {

    private val LIFE_H = mapOf("A" to 120, "B" to 45, "C" to 60, "D" to 25)
    private val BAND = listOf(0.5 to 1.0, 0.8 to 0.7, 1.0 to 0.4)
    private const val AGE_FLOOR = 0.2
    private const val H_BASE = 1.2
    private const val H_K = 0.4
    private const val UPGRADE_DAYS = 40
    private const val UPGRADE_NEED = 2

    /** AGE 读数 */
    data class AgeInfo(
        val start: String = "",
        val daysAlive: Int = 0,
        val age: Double = 0.0,
        val state: String = "无题材",
        val coef: Double = 1.0,
        val lifeH: Int = 60,
        val h: Double = 0.5,
        val hEff: Double = 0.5,
        val upgraded: Boolean = false
    ) {
        /** 展开口径（供列表/详情页一行显示） */
        fun label(): String = if (start.isEmpty()) "AGE —"
        else "AGE ${"%.2f".format(age)} ${state} 仓位×${"%.1f".format(coef)}"
    }

    /** 满足 2/3 即升级为大周期 */
    fun upgradeCheck(daysAlive: Int, leaderChanged: Boolean, big2Count: Int,
                     hNow: Double, hWas: Double): Pair<Boolean, Int> {
        val ok = listOf(
            daysAlive > UPGRADE_DAYS && !leaderChanged,
            big2Count >= 2,
            hWas < 0.5 && hNow > 0.7
        )
        val hit = ok.count { it }
        return (hit >= UPGRADE_NEED) to hit
    }

    /** (d0, d1] 的真实交易日数；tradingDays 为交易日集合（来自 daily_snapshot），空则按 5/7 估算 */
    fun tradingDaysBetween(d0: String, d1: String, tradingDays: Set<String> = emptySet()): Int {
        if (d0.isEmpty() || d1.isEmpty() || d0 >= d1) return 0
        if (tradingDays.isNotEmpty()) return tradingDays.count { it > d0 && it <= d1 }
        return try {
            val a = LocalDate.parse(d0)
            val b = LocalDate.parse(d1)
            ((ChronoUnit.DAYS.between(a, b) * 5 / 7).toInt()).coerceAtLeast(0)
        } catch (e: Exception) {
            0
        }
    }

    fun ageOf(start: String, cur: String, type: String = "C", upgraded: Boolean = false,
              tradingDays: Set<String> = emptySet()): Double {
        var life = LIFE_H[type.uppercase()] ?: 60
        if (upgraded) life *= 2
        if (life == 0) return 0.0
        return tradingDaysBetween(start, cur, tradingDays).toDouble() / life
    }

    fun ageCoefficient(age: Double): Double {
        for ((hi, coef) in BAND) if (age <= hi) return coef
        return AGE_FLOOR
    }

    fun ageState(age: Double): String = when {
        age < 0.5 -> "青春期"
        age < 0.8 -> "成熟期"
        age <= 1.0 -> "末期"
        else -> "超期"
    }

    fun hEffective(h: Double, age: Double): Double =
        h * (H_BASE - H_K * age.coerceIn(0.0, 1.2))

    /**
     * 从日线序列算 AGE。
     * @param snaps 升序（旧→新），每项 (date, close)
     * @param isLimit 涨停判定（由调用方按板块阈值给出，与本引擎 A/B/C 口径一致）
     */
    fun evaluate(snaps: List<Pair<String, Double>>, isLimit: (index: Int) -> Boolean,
                 type: String = "C", upgraded: Boolean = false,
                 h: Double = 0.5, tradingDays: Set<String> = emptySet()): AgeInfo {
        if (snaps.isEmpty()) return AgeInfo()
        // START = 窗口内首根「前 20 日无涨停」的涨停日
        var start = ""
        for (i in 20 until snaps.size) {
            if (!isLimit(i)) continue
            var prior = false
            for (j in (i - 20) until i) {
                if (isLimit(j)) { prior = true; break }
            }
            if (!prior) start = snaps[i].first
        }
        if (start.isEmpty()) return AgeInfo()
        val cur = snaps.last().first
        val days = tradingDaysBetween(start, cur, tradingDays)
        val age = ageOf(start, cur, type, upgraded, tradingDays)
        val coef = ageCoefficient(age)
        return AgeInfo(
            start = start, daysAlive = days, age = age, state = ageState(age),
            coef = coef, lifeH = (LIFE_H[type.uppercase()] ?: 60) * if (upgraded) 2 else 1,
            h = h, hEff = hEffective(h, age), upgraded = upgraded
        )
    }

    /**
     * 仓位折扣：mode = "report" 恒返回 1.0（只展示读数，不动仓位）；
     * mode = "on" 才返回 AGE 系数。默认 report —— 本仓回测「超期必亏」不成立。
     */
    fun positionCoef(info: AgeInfo, mode: String = "report"): Double =
        if (mode == "on" && info.start.isNotEmpty()) info.coef else 1.0
}
