package com.chin.stockanalysis.strategy.trade

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase

/**
 * 2026-12-23：市场宽度（冰点/沸点）做T偏置 — APK 镜像（与 PC smalltools/market/breadth_regime.py 同口径）。
 *
 * 宽度 = 最新交易日 daily_snapshot 池内上涨家数 / (上涨+下跌)：
 *   <=20% 冰点 / 20~35% 偏冷 / 35~65% 中性 / 65~80% 偏热 / >=80% 沸点。
 * A/B（PC 2010-2026 841 只日线）：冰点/偏冷日正T胜率 83.0%/78.5% 且超额为正、反T 为负
 * → 冰点/偏冷：做T方向偏正T(先买后卖)，且不恐慌低位多卖（卖仓封顶40%）；沸点只提示不追高。
 */
object MarketBreadth {
    data class Info(
        val ok: Boolean = false,
        val date: String = "",
        val regime: String = "",
        val upRatio: Double = 0.0,
        val prefer: String = "",       // "T_BUY" = 正T优先
        val label: String = "",
        val sellCap: Double = 1.0,
        val note: String = "",
        val ev: String = ""
    )

    fun classify(upRatio: Double): String = when {
        upRatio <= 0.20 -> "冰点"
        upRatio < 0.35 -> "偏冷"
        upRatio <= 0.65 -> "中性"
        upRatio < 0.80 -> "偏热"
        else -> "沸点"
    }

    fun bias(regime: String, upRatio: Double = 0.0, date: String = ""): Info = when (regime) {
        "冰点" -> Info(true, date, regime, upRatio, "T_BUY", "正T优先", 0.40,
            "宽度冰点(<=20%)：正T胜率83.0%/均+0.67pp，反T76.3%/+0.40pp → 先买后卖(正T)为主，不恐慌低位多卖",
            "冰点历史：正T胜率83.0%/均+0.67%、反T胜率76.3%/均+0.40%（2010-2026 A/B）")
        "偏冷" -> Info(true, date, regime, upRatio, "T_BUY", "正T优先", 0.40,
            "宽度偏冷(20~35%)：正T胜率78.5%/均+0.58pp，反T75.9%/+0.45pp → 正T略优，少追跌卖出",
            "偏冷历史：正T胜率78.5%/均+0.58%、反T胜率75.9%/均+0.45%（2010-2026 A/B）")
        "中性" -> Info(true, date, regime, upRatio, "", "无偏置", 1.0,
            "宽度中性(35~65%)：正反T历史超额均≈0，方向按原缺口/趋势规则",
            "中性历史：正T胜率74.2%/均+0.47%、反T76.6%/均+0.46%（无明显方向优势）")
        "偏热" -> Info(true, date, regime, upRatio, "", "不追高", 1.0,
            "宽度偏热(65~80%)：不追高，冲高可先减(反T谨慎)，但不强制方向",
            "偏热历史：正T胜率74.0%/均+0.50%、反T76.4%/均+0.45%（差≈0）")
        "沸点" -> Info(true, date, regime, upRatio, "", "不追高", 1.0,
            "宽度沸点(>=80%)：过热不追高、冲高先卖(反T谨慎)，统计不足以强制反T",
            "沸点历史：正T胜率76.1%/均+0.54%、反T76.4%/均+0.45%（差≈0）")
        else -> Info(false)
    }

    /** 从本机 daily_snapshot 最新交易日计算市场宽度。读取失败返回 ok=false（不阻塞）。 */
    suspend fun current(ctx: Context): Info {
        return try {
            val db = StockDatabase.getInstance(ctx)
            val dao = db.dailySnapshotDao()
            val dates = dao.getAvailableDates(3)
            val target = dates.firstOrNull() ?: return Info(false)
            val snaps = dao.getByDate(target)
            var up = 0
            var down = 0
            for (s in snaps) {
                if (s.changePct > 0.0) up++ else if (s.changePct < 0.0) down++
            }
            val tot = up + down
            if (tot < 300) return Info(false)
            val ur = up.toDouble() / tot
            bias(classify(ur), ur, target)
        } catch (e: Exception) {
            Info(false)
        }
    }
}
