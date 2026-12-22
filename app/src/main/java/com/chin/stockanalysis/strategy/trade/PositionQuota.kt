package com.chin.stockanalysis.strategy.trade

/**
 * 2026-12-23：账户级仓位额度（APK 镜像，与 PC smalltools/live/position_quota.py 同口径）。
 *
 * 分层总仓位上限 = 持仓市值 / 总权益：
 *   冰点<=20% 80% ｜ 偏冷20~35% 65% ｜ 中性35~65% 50% ｜ 偏热65~80% 40% ｜ 沸点>=80% 30%
 * 下单前检查：剩余额度（上限×总资产 - 当前市值）与可用现金（留 0.5% 手续费缓冲）。
 * 只做计算与拦截，不改任何既有下单撮合逻辑。
 */
object PositionQuota {
    const val DEFAULT_CAP = 0.50
    const val CASH_BUFFER = 0.005

    fun tierCap(regime: String): Double = when (regime) {
        "冰点" -> 0.80
        "偏冷" -> 0.65
        "中性" -> 0.50
        "偏热" -> 0.40
        "沸点" -> 0.30
        else -> DEFAULT_CAP
    }

    data class State(
        val ok: Boolean = false,
        val regime: String = "",
        val capRatio: Double = DEFAULT_CAP,
        val grossRatio: Double = 0.0,
        val total: Double = 0.0,
        val marketValue: Double = 0.0,
        val cash: Double = 0.0,
        val headroom: Double = 0.0,
        val cashBudget: Double = 0.0,
        val budget: Double = 0.0,
        val trimAmount: Double = 0.0,
        val label: String = ""
    )

    fun compute(total: Double, marketValue: Double, cash: Double,
                breadth: MarketBreadth.Info?): State {
        val regime = if (breadth != null && breadth.ok) breadth.regime else ""
        val cap = tierCap(regime)
        if (total <= 0.0) {
            return State(ok = false, regime = regime.ifEmpty { "未知" }, capRatio = cap,
                label = "账户权益口径缺失，无法计算仓位额度")
        }
        val mv = maxOf(0.0, marketValue)
        val gross = mv / total
        val headroom = maxOf(0.0, total * cap - mv)
        val cashBudget = maxOf(0.0, cash * (1.0 - CASH_BUFFER))
        val budget = minOf(headroom, cashBudget)
        val trim = if (gross > cap + 0.005) mv - total * cap else 0.0
        val label = "仓位%.0f%%/上限%.0f%%（%s）剩余额度%.0f元｜可用现金%.0f元".format(
            gross * 100, cap * 100, if (regime.isEmpty()) "宽度未知" else "宽度$regime",
            headroom, cash)
        return State(true, regime, cap, gross, total, mv, cash, headroom, cashBudget, budget, trim, label)
    }

    /** 单笔买入（金额 amount）是否在额度/现金内。 */
    fun checkBuy(st: State?, amount: Double): Pair<Boolean, String> {
        if (st == null || !st.ok) return false to "仓位额度不可用（账户权益为 0 或未加载）"
        if (amount <= 0.0) return false to "金额非法"
        if (amount > st.headroom + 1e-6) {
            return false to "超过剩余仓位额度%.0f元（仓位%.0f%%/上限%.0f%%）".format(
                st.headroom, st.grossRatio * 100, st.capRatio * 100)
        }
        if (amount > st.cashBudget + 1e-6) {
            return false to "可用现金不足（可用%.0f 需%.0f）".format(st.cashBudget, amount)
        }
        return true to ""
    }
}
