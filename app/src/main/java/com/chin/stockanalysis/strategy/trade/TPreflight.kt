package com.chin.stockanalysis.strategy.trade

/**
 * 做T前预检（2026-12-26，PC `smalltools/t/t_preflight.py` 的 Kotlin 镜像，口径必须一致）。
 *
 * 只用 **T-1 已知日线**（该票 MA5/MA10、板块指数与上证 T-1 涨跌）与 **当日开盘缺口**：
 *   · 高开(>=+0.3%) 且 (T-1板块/上证|涨跌|>0.3% 或 昨收<MA5 或 MA5<MA10) → 允许反T；
 *   · 低开(<=-0.3%) → 禁止反T，改做正T；
 *   · 平开 或 高开但 T-1 横盘且 MA5 未走弱 → 观望（不做）；
 *   · 强次日（T-1 板块涨 > +0.3% / K涨S跌 / 齐涨）→ 反T 卖出后卖价上方 +0.5% 提前认错买回，
 *     超时/截止不再延后到次日，必须当天买回。
 *   · 低价 ETF(<1元) step 夹在 0.01~0.02。
 * 实证：588170 60s 243日（经验笔记第十四节 / 手册 §253）。
 */
object TPreflight {
    const val GAP_HIGH_PCT = TCommon.GAP_HIGH_PCT
    const val GAP_LOW_PCT = TCommon.GAP_LOW_PCT
    const val T1_MOVE_PCT = TCommon.T1_MOVE_PCT
    const val STOP_UP_PCT = TCommon.STOP_UP_PCT
    const val STRONG_NEXT_BENCH_PCT = TCommon.STRONG_NEXT_BENCH_PCT
    const val STEP_MIN = TCommon.STEP_MIN
    const val STEP_MAX = TCommon.STEP_MAX

    data class Result(
        val code: String,
        val mode: String,               // REVERSE_T / FORWARD_T / NO_T / WAIT
        val allowReverseT: Boolean,
        val strongNext: Boolean,
        val stopUpPct: Double,
        val gapPct: Double?,
        val gapKind: String,            // 高开 / 平开 / 低开 / 未知
        val bench: String,
        val benchChg: Double?,
        val shChg: Double?,
        val regime: String,
        val belowMa5: Boolean,
        val ma5LtMa10: Boolean
    )

    /** 关联板块指数：科创ETF/科创票 588/589/688/689→科创50；创业 300/301/159→创业板；其余上证。 */
    fun benchOf(code: String): Pair<String, String> {
        val c6 = code.takeLast(6)
        return when {
            c6.startsWith("588") || c6.startsWith("589") ||
                c6.startsWith("688") || c6.startsWith("689") -> "sh000688" to "科创50"
            c6.startsWith("300") || c6.startsWith("301") || c6.startsWith("159") ->
                "sz399006" to "创业板"
            else -> "sh000001" to "上证"
        }
    }

    private fun pct(a: Double, b: Double): Double? =
        if (a > 0.0 && b > 0.0) (a / b - 1.0) * 100.0 else null

    private fun lastTwoChg(closes: List<Double>): Double? {
        val xs = closes.filter { it > 0.0 }
        if (xs.size < 2) return null
        return pct(xs[xs.size - 1], xs[xs.size - 2])
    }

    fun regimeOf(benchChg: Double?, shChg: Double?): String {
        val kc = benchChg ?: 0.0
        val sh = shChg ?: 0.0
        return when {
            kc > T1_MOVE_PCT && sh < -T1_MOVE_PCT -> "K涨S跌"
            kc < -T1_MOVE_PCT && sh > T1_MOVE_PCT -> "K跌S涨"
            kc > T1_MOVE_PCT && sh > T1_MOVE_PCT -> "KS齐涨"
            kc < -T1_MOVE_PCT && sh < -T1_MOVE_PCT -> "KS齐跌"
            else -> "其它"
        }
    }

    fun clampStep(px: Double, step: Double): Double =
        if (px in 0.0..1.0 && step > 0.0)
            maxOf(STEP_MIN, minOf(STEP_MAX, Math.round(step * 1000.0) / 1000.0))
        else step

    /**
     * @param stockCloses T-1 及之前该票收盘（升序，不含当日）
     * @param benchCloses T-1 及之前板块指数收盘
     * @param shCloses    T-1 及之前上证收盘
     * @param openPx      当日开盘价（>0 才能判缺口；缺失返回 WAIT）
     * @param prevClose   昨收（缺失用 stockCloses.last）
     * @param today       yyyy-MM-dd（仅用于记录；closes 调用方已按 <today 过滤）
     */
    fun evaluate(
        code: String,
        stockCloses: List<Double>,
        benchCloses: List<Double>,
        shCloses: List<Double>,
        openPx: Double,
        prevClose: Double = 0.0,
        today: String = ""
    ): Result {
        val full = if (code.startsWith("sh") || code.startsWith("sz") || code.startsWith("bj")) code
        else if (code.length == 6 && code.all { it.isDigit() })
            (if (code[0] in "569") "sh" else if (code[0] in "48") "bj" else "sz") + code
        else code
        val c6 = full.takeLast(6)
        val (bench, _) = benchOf(c6)
        val xs = stockCloses.filter { it > 0.0 }
        val ma5 = if (xs.size >= 5) xs.takeLast(5).average() else null
        val ma10 = if (xs.size >= 10) xs.takeLast(10).average() else null
        val belowMa5 = ma5 != null && xs.last() < ma5
        val ma5LtMa10 = ma5 != null && ma10 != null && ma5 < ma10
        val pc = if (prevClose > 0.0) prevClose else (xs.lastOrNull() ?: 0.0)
        val gapPct = if (openPx > 0.0 && pc > 0.0) pct(openPx, pc) else null
        val gapKind = when {
            gapPct == null -> "未知"
            gapPct >= GAP_HIGH_PCT -> "高开"
            gapPct <= GAP_LOW_PCT -> "低开"
            else -> "平开"
        }
        val benchChg = lastTwoChg(benchCloses)
        val shChg = lastTwoChg(shCloses)
        val regime = regimeOf(benchChg, shChg)
        val strongNext = (benchChg != null && benchChg > STRONG_NEXT_BENCH_PCT) ||
            regime == "K涨S跌" || regime == "KS齐涨"
        var allow = false
        val mode = when (gapKind) {
            "高开" -> {
                allow = regime != "其它" || belowMa5 || ma5LtMa10
                if (allow) "REVERSE_T" else "NO_T"
            }
            "低开" -> "FORWARD_T"
            "平开" -> "NO_T"
            else -> "WAIT"
        }
        return Result(
            code = c6, mode = mode, allowReverseT = allow, strongNext = strongNext,
            stopUpPct = if (strongNext) STOP_UP_PCT else 0.0,
            gapPct = gapPct, gapKind = gapKind, bench = bench,
            benchChg = benchChg, shChg = shChg, regime = regime,
            belowMa5 = belowMa5, ma5LtMa10 = ma5LtMa10
        )
    }

    fun text(r: Result?): String {
        if (r == null) return "无预检"
        return "做T预检 ${r.code}：${r.mode}｜缺口${r.gapKind}(" +
            (r.gapPct?.let { String.format("%+.2f%%", it) } ?: "?") + ")｜T-1板块" +
            (r.benchChg?.let { String.format("%+.2f%%", it) } ?: "?") + "/上证" +
            (r.shChg?.let { String.format("%+.2f%%", it) } ?: "?") + "(${r.regime})" +
            "｜MA5" + (if (r.belowMa5) "✓" else "✗") + " MA10" + (if (r.ma5LtMa10) "✓" else "✗") +
            (if (r.strongNext) "｜强次日买回" else "")
    }
}
