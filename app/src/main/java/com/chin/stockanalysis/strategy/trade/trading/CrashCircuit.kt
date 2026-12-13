package com.chin.stockanalysis.strategy.trade.trading

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.techsignal.HuabaoBB

/**
 * 暴跌熔断清仓（2026-11-20，2026-11-21 加BB闸）—— APK 镜像 smalltools/_crash_circuit.py。
 * 统计：data/stats_archive/crash_circuit_bt.json（现状回撤-20.8% → 熔断清仓-2.3%）。
 * 规则 R2：科创50/创业板 单日<=-3% 或 3日累计<=-6% → 清仓/停买；
 *          恢复=科创50站上MA5 且 有买共振信号 → 半仓。
 * BB闸（BB乖离率(BIAS6)=BIAS6）：BB SELL→常态清仓；BB BUY→买点放行（crash暴跌优先，不被覆盖）。
 */
object CrashCircuit {
    data class Result(val clear: Boolean, val resume: Boolean, val halted: Boolean,
                      val reason: String, val weight: Double)

    @JvmStatic
    fun state(kc: List<DailySnapshotEntity>, cy: List<DailySnapshotEntity>,
              hasSignal: Boolean, prevHalted: Boolean,
              bbAction: HuabaoBB.Signal? = null): Result {
        val ks = kc.filter { it.close > 0 }.sortedBy { it.date }
        val cs = cy.filter { it.close > 0 }.sortedBy { it.date }
        if (ks.size < 6 || cs.size < 6) {
            return Result(false, false, prevHalted,
                if (prevHalted) "熔断中·数据不足" else "数据不足", if (prevHalted) 0.0 else 0.5)
        }
        fun chg(seq: List<DailySnapshotEntity>, n: Int): Double {
            if (seq.size <= n) return 0.0
            val base = seq[seq.size - 1 - n].close
            return if (base > 0) (seq.last().close / base - 1) * 100 else 0.0
        }
        val reasons = mutableListOf<String>()
        var crash = false
        for ((name, seq) in listOf("科创50" to ks, "创业板" to cs)) {
            val d1 = chg(seq, 1)
            val d3 = chg(seq, 3)
            if (d1 <= -3.0) {
                crash = true
                reasons.add("$name 单日${d1.toInt()}%<= -3%")
            }
            if (d3 <= -6.0) {
                crash = true
                reasons.add("$name 3日${d3.toInt()}%<= -6%")
            }
        }
        // ① 暴跌熔断最高优先级（不被 BB BUY 覆盖）
        if (crash) {
            return Result(true, false, true, "暴跌熔断清仓:" + reasons.joinToString(","), 0.0)
        }
        // ② BB SELL → 常态清仓
        if (bbAction != null && bbAction.action == "SELL") {
            return Result(true, false, true, "BB拐头清仓:" + bbAction.reason, 0.0)
        }
        // ③ BB BUY → 买点放行（允许开仓）
        if (bbAction != null && bbAction.action == "BUY") {
            return Result(false, true, false, "BB买点放行:" + bbAction.reason,
                if (bbAction.strength < 2) 0.5 else 1.0)
        }
        // ④ 常规恢复/持有
        val closes = ks.map { it.close }
        val ma5 = closes.takeLast(5).sum() / minOf(5, closes.size)
        val recover = ks.last().close > ma5 && hasSignal
        if (prevHalted && recover)
            return Result(false, true, false, "恢复买入:站上MA5且有共振", 0.5)
        if (prevHalted)
            return Result(false, false, true, "熔断中·未站上MA5或无共振", 0.0)
        return Result(false, false, false, "正常", 0.5)
    }
}
