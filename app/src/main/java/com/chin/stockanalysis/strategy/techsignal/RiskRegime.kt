package com.chin.stockanalysis.strategy.techsignal

import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.topology.nodes.PhaseAlgo

/**
 * 大盘风险闸（2026-12-20 用户口径：指数 > 板块 > 个股）。
 * APK 镜像 PC `smalltools/market/risk_regime.py`：
 *  · state3(sh000001)=跌透 → 风险
 *  · state3=中线 且 chg5 <= -0.5% → 震荡转弱
 *  · 科创50 trend3=下 且大盘非强势 → 风险
 *  · 四大指数 UP 数 <=1 且大盘非强势 → 风险
 * 风险态：中线/长线/ETF 直接卖出清仓，只保留短线选股。
 */
object RiskRegime {
    data class Result(val riskOff: Boolean, val reason: String)

    private const val CHG5_THR = -0.5

    suspend fun evaluate(db: StockDatabase): Result {
        return try {
            val dao = db.dailySnapshotDao()
            val sh = PhaseAlgo.barsOf(dao.getByCode("sh000001", 120).sortedBy { it.date })
            if (sh.size < 60) return Result(false, "")
            val st = PhaseAlgo.state3(sh)
            val kc = PhaseAlgo.barsOf(dao.getByCode("sh000688", 120).sortedBy { it.date })
            val kcTrend = PhaseAlgo.trend3(kc)
            val codes = listOf("sh000001", "sh000688", "sz399006", "sz399001")
            var up = 0; var got = 0
            for (c in codes) {
                val bars = PhaseAlgo.barsOf(dao.getByCode(c, 120).sortedBy { it.date })
                if (bars.size < 25) continue
                val cl = bars.map { it.close }
                val i = cl.size - 1
                val ma20 = cl.subList(i - 19, i + 1).average()
                val ma20p = cl.subList(i - 24, i - 4).average()
                got++
                if (cl[i] > ma20 && ma20 > ma20p) up++
            }
            val upOk = if (got >= 2) up else null
            val reason = when {
                st.label == "跌透" -> "大盘跌透（5日%.2f%%）".format(st.chg5)
                st.label == "中线" && st.chg5 <= CHG5_THR -> "大盘震荡且5日转弱（%.2f%%）".format(st.chg5)
                kcTrend.label == "下" && st.label != "强势" -> "科创50趋势向下+大盘${st.label}"
                upOk != null && upOk <= 1 && st.label != "强势" -> "四大指数仅${upOk}/4向上+大盘${st.label}"
                else -> ""
            }
            Result(reason.isNotEmpty(), reason)
        } catch (_: Exception) {
            Result(false, "")
        }
    }

    fun holdingRiskClear(period: String, isEtf: Boolean): Boolean {
        if (isEtf) return true
        val p = period.trim()
        return p == "中线" || p == "长线"
    }
}
