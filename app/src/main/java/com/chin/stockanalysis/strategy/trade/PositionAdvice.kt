package com.chin.stockanalysis.strategy.trade

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity

/**
 * 2026-11-14：做T「仓位建议」层 **APK 镜像**（与 PC `smalltools/_t_position.py` 同口径）。
 *
 * 三条判据全部来自实测校准（`smalltools/_slope_position_bt.py`，717 只 × 2018 起 × 每 3 日采样，
 * 结论见 `docs/量化统计与算法手册.md §64`）：
 *  ① MA20 斜率档：「上涨但斜率衰减(走平前兆)」5日 +0.31% / MAE -3.43% / 跌5% 概率 31.3%
 *     = 全样本最差档 → 卖 7 成；
 *  ② 破位（收<MA20 且 MA20 下行）5日 +0.55%、MAE -2.86% 与基准持平 → **不砍光**，卖 4 成；
 *     破 MA60 + 放量更是恐慌盘反弹（+1.46%）→ 卖 3 成当日回补；
 *  ③ 真正该只留 1 成 =「仍在 MA60 上方 + **所属板块**指数走弱 + 放量滞涨」；
 *     基准指数按板块选：688→科创50、300/301→创业板、其余→上证
 *     （实测：创业板下行时个股「上涨加速」也是 5日 -0.61%/胜41%，n=13258）。
 *
 * 只算建议，不下单；调用方（自动买入仓位系数 / 做T页展示）自行决定用法。
 */
object PositionAdvice {

    // ── §64 校准常量（与 PC 逐项一致，改一处必须改两处）──
    const val SLOPE_UP = 0.3             // 近 5 日 MA20 斜率(%) > +0.3 → 上行
    const val SLOPE_DOWN = -0.3
    const val SLOPE_DECAY_RATIO = 0.5    // 当前斜率 < 前 5 日斜率 × 0.5 → 走平前兆
    const val P_HOLD = 0.2               // 确定上涨：只卖 2 成
    const val P_T = 0.5                  // 常规做T
    const val P_SELL = 0.7               // 减仓
    const val P_SELL_MORE = 0.9
    const val P_SLOPE_DECAY = 0.7        // 走平前兆
    const val P_DANGER = 0.9             // MA60 上方 + 板块下行 + 放量滞涨 → 只留 1 成
    const val P_BREAK_LIGHT = 0.4        // 破位但未放量 → 卖 4 成（不砍光）
    const val P_BREAK_VOL = 0.3          // 破位 + 放量（恐慌盘）→ 卖 3 成
    const val HEAVY_VOL = 1.5
    const val HIGH_POS = 0.80
    const val LOW_POS = 0.30
    const val STRONG_CHG20 = 12.0
    const val HOT_CHG20 = 25.0
    const val BREAK_MA60 = 0.98

    /** 三态 + 建议仓位比例 */
    data class State(val label: String, val pct: Double, val idxName: String, val idxCode: String)

    data class Stage(val name: String, val slope: Double, val prev: Double)

    data class Adv(
        val ok: Boolean,
        val action: String,
        val sellPct: Double,
        val line: String,
        val reasons: List<String>,
        val stage: String,
        val idxName: String,
        val idxLabel: String,
        val volRatio: Double,
        val pos60: Double,
        val trend: String,
        val mode: String = "tt",
        val tPlan: TPlan? = null,
        val exitHigh: ExitHighPlan? = null
    )

    /** 当日冲高清仓计划（2026-12-19，镜像 PC `t_position.exit_high_plan`）。 */
    data class ExitHighTier(val pct: Int, val qty: Int, val price: Double)

    data class ExitHighPlan(
        val ok: Boolean,
        val highEst: Double,
        val bandLo: Double,
        val bandHi: Double,
        val tiers: List<ExitHighTier>,
        val trailingPct: Double,
        val timeStop: String,
        val line: String,
        val gapMode: String = "未开盘",
        val gapPct: Double = 0.0,
        val mktHighEst: Double = 0.0,
        val gapRule: String = ""
    )

    /**
     * 当日「冲高清仓/最高点卖出」计划（纯函数，纯历史日线无未来函数；镜像 PC `t_position.exit_high_plan`）：
     *  ① 预估个股日高 = 昨收 × (1 + 近20日振幅中位 × 上影占比/100)（无振幅时用 ATR14×0.6）；
     *  ② 三档分批限价挂卖 4:3:3，挂在预估日高 ±0.5%（第一档前压 0.5% 防差一分钱不成交）；
     *  ③ 冲高回落兜底：自日内最高回撤清余仓；
     *  ④ 时间兜底：14:45 仍未触发按现价清；
     *  ⑤ 2026-12-19：对所属板块指数也做同模型日高预估 + 开盘缺口动态调整：
     *     高开>+0.3%：日高上移 0.45×gap（计半防高开低走）、3.5:3.5:3、回落放宽×1.15，10:00前回补缺口破昨收→转平/低开；
     *     低开<-0.3%：日高下移 0.7×gap（≤-1.8%）、5:3:2 首档加卖、回落收紧×0.75，开盘30分钟未收回昨收/破昨低→先卖5成；
     *     平开/未开盘：4:3:3。
     */
    fun exitHighPlan(
        barsIn: List<DailySnapshotEntity>,
        price: Double = 0.0,
        qty: Int = 0,
        prevClose: Double = 0.0,
        mktBars: List<DailySnapshotEntity> = emptyList(),
        mktGapPct: Double = 0.0,
        mktName: String = "大盘",
        hasGap: Boolean = false,
        code: String = "",
        marketOk: Boolean = true,
        useCount: Int = 0
    ): ExitHighPlan {
        val bars = barsIn.sortedBy { it.date }
        val cl = bars.map { it.close }.filter { it > 0 }
        if (cl.size < 10) {
            return ExitHighPlan(false, 0.0, 0.0, 0.0, emptyList(), 0.8, "14:45", "冲高清仓：K线不足")
        }
        val base = if (prevClose > 0) prevClose else cl.last()
        var atrSum = 0.0; var atrN = 0; var prev = 0.0
        val amps = ArrayList<Double>(); val ups = ArrayList<Double>()
        for (i in bars.indices) {
            val b = bars[i]
            val hi = b.high; val lo = b.low; val cl0 = b.close; val op = b.open
            if (prev > 0 && hi > 0 && lo > 0) {
                val tr = maxOf(hi - lo, Math.abs(hi - prev), Math.abs(lo - prev))
                if (i >= bars.size - 14) { atrSum += tr / prev * 100.0; atrN++ }
                if (hi > lo) {
                    amps.add((hi - lo) / prev * 100.0)
                    ups.add(((hi - op) / (hi - lo)).coerceIn(0.0, 1.0))
                }
            }
            prev = cl0
        }
        val atr = if (atrN > 0) atrSum / atrN else 0.0
        val aWin = amps.takeLast(20)
        val a20 = if (aWin.isNotEmpty()) aWin.sorted()[aWin.size / 2] else 0.0
        val uWin = ups.takeLast(20)
        val up = if (uWin.isNotEmpty()) uWin.average().coerceIn(0.15, 0.85) else 0.5
        var highEst = if (a20 > 0.0) base * (1.0 + a20 * up / 100.0)
        else base * (1.0 + maxOf(1.5, atr * 0.6) / 100.0)
        // 大盘（板块指数）同模型预估日高
        var mktHigh = 0.0; var mktAmp = 0.0
        val mb = mktBars.sortedBy { it.date }
        if (mb.size >= 12) {
            val mAmps = ArrayList<Double>(); val mUps = ArrayList<Double>(); var pv = 0.0
            for (b in mb) {
                val hi = b.high; val lo = b.low; val op = b.open
                if (pv > 0 && hi > lo) {
                    mAmps.add((hi - lo) / pv * 100.0)
                    mUps.add(((hi - op) / (hi - lo)).coerceIn(0.0, 1.0))
                }
                pv = b.close
            }
            val w = mAmps.takeLast(20)
            if (w.isNotEmpty()) {
                mktAmp = w.sorted()[w.size / 2]
                val mu = if (mUps.isNotEmpty()) mUps.takeLast(20).average().coerceIn(0.15, 0.85) else 0.5
                mktHigh = mb.last().close * (1.0 + mktAmp * mu / 100.0)
            }
        }
        // 开盘缺口动态调整（高开/低开/平开/未开盘）
        val gap = if (hasGap) mktGapPct else 0.0
        val gapMode: String
        val shift: Double
        val trailMult: Double
        val tierPcts: List<Double>
        val rule: String
        when {
            hasGap && gap > 0.3 -> {
                gapMode = "高开"; shift = minOf(1.2, gap * 0.45); trailMult = 1.15
                tierPcts = listOf(0.35, 0.35, 0.30)
                rule = "大盘高开%+.2f%%→日高上移%.2f%%(计半)、回落放宽×1.15、分档3.5:3.5:3；10:00前回补缺口破昨收则转平/低开规则".format(gap, shift)
            }
            hasGap && gap < -0.3 -> {
                gapMode = "低开"; shift = maxOf(-1.8, gap * 0.7); trailMult = 0.75
                tierPcts = listOf(0.50, 0.30, 0.20)
                rule = "大盘低开%+.2f%%→日高下移%.2f%%、首档加卖5:3:2、回落收紧×0.75；开盘30分钟未收回昨收/破昨低→先按现价卖5成".format(gap, shift)
            }
            hasGap -> {
                gapMode = "平开"; shift = 0.0; trailMult = 1.0
                tierPcts = listOf(0.40, 0.30, 0.30)
                rule = "大盘平开→按模型4:3:3执行"
            }
            else -> {
                gapMode = "未开盘"; shift = 0.0; trailMult = 1.0
                tierPcts = listOf(0.40, 0.30, 0.30)
                rule = "未开盘（按平开4:3:3预案，开盘按大盘缺口切换高/低开规则）"
            }
        }
        highEst = highEst * (1.0 + shift / 100.0)
        var above = false
        if (price > highEst) { above = true; highEst = price }
        val nd = if (highEst >= 1.0) 2 else 3
        fun rnd(x: Double): Double = if (nd == 2) Math.round(x * 100.0) / 100.0 else Math.round(x * 1000.0) / 1000.0
        val anchors = listOf(highEst * 0.995, highEst, highEst * 1.005)
        val prices = ArrayList<Double>()
        for (i in anchors.indices) {
            var sp = rnd(anchors[i])
            if (i > 0 && sp <= prices[i - 1]) sp = rnd(prices[i - 1] + if (nd == 2) 0.01 else 0.001)
            prices.add(sp)
        }
        val lots = qty / 100
        val ls = LimitStrong.check(bars, price, code, useCount, marketOk)
        var qtys = when {
            lots >= 3 -> {
                val a = (lots * tierPcts[0]).toInt() * 100
                val b = (lots * tierPcts[1]).toInt() * 100
                listOf(a, b, maxOf(0, qty - a - b))
            }
            lots == 2 -> listOf(100, 100, 0)
            lots == 1 -> listOf(100, 0, 0)
            else -> listOf(0, 0, 0)
        }
        if (ls.hit && lots > 0) {
            val capLots = (lots * ls.capSellPct).toInt()
            qtys = if (capLots > 0) listOf(capLots * 100, 0, 0) else listOf(0, 0, 0)
        }
        val tiers = prices.indices.map { i ->
            ExitHighTier((tierPcts[i] * 100.0).toInt(), if (qty > 0) qtys[i] else 0, prices[i])
        }
        val trail0 = maxOf(0.8, minOf(3.0, if (atr > 0) 0.6 * atr else 0.8))
        val trailing = Math.round(maxOf(0.6, minOf(3.5, trail0 * trailMult)) * 100.0) / 100.0
        val fmt = "%.${nd}f"
        val parts = tiers.joinToString(" / ") { t ->
            if (qty > 0 && t.qty > 0) "%d%%(%d股)@%s".format(t.pct, t.qty, String.format(java.util.Locale.US, fmt, t.price))
            else "%d%%@%s".format(t.pct, String.format(java.util.Locale.US, fmt, t.price))
        }
        val note = (if (above) "现价已超预估日高，按现价上移挂｜" else "") +
            (if (ls.hit) "涨停强趋势(%s)：高抛只减%.0f%%留%.0f%%，回踩MA5 %.2f/MA10 %.2f接回｜"
                .format(ls.level, ls.capSellPct * 100, (1 - ls.capSellPct) * 100, ls.ma5, ls.ma10) else "")
        val mktAdj = if (mktHigh > 0) mktHigh * (1.0 + shift / 100.0) else 0.0
        val mktTxt = if (mktHigh > 0) "｜%s预估日高%s（%s%+.2f%%）".format(
            mktName, String.format(java.util.Locale.US, fmt, mktAdj), gapMode, gap) else ""
        val line = "冲高清仓：%s预估日高%s（区间%s~%s）%s｜%s｜%s｜冲高回落%.1f%%清余仓｜14:45未触发按现价清".format(
            note,
            String.format(java.util.Locale.US, fmt, highEst),
            String.format(java.util.Locale.US, fmt, prices[0]),
            String.format(java.util.Locale.US, fmt, prices[2]),
            mktTxt, parts, rule, trailing)
        return ExitHighPlan(true, Math.round(highEst * 100.0) / 100.0, prices[0], prices[2],
            tiers, trailing, "14:45", line, gapMode, Math.round(gap * 100.0) / 100.0,
            Math.round(mktAdj * 100.0) / 100.0, rule)
    }

    // ───────────────────── 动态 T 仓位 + 分仓滚动（2026-12-19，镜像 PC t_position.dynamic_t_plan）─────────────────────
    // 做T：总仓位按大盘三态×个股走势动态给（强势+确定上涨可满仓滚动），拆成多批限价执行（分仓滚动）；
    // 三种逐票模式（2026-12-19 用户口径，镜像 PC t_position.py）：
    // tt 做T：保持仓位动态分仓滚动，大盘转弱减底仓（可留一手）；
    // un 解套：滚动T降成本封顶半仓 + 跌稳才正金字塔小加（≤20%，10/6/4 递减）→ 回本价清仓离场；
    // swing 波段：趋势未走完一直持有；走平前兆/滞涨/大盘弱→先减半，跌破MA20/下行→清仓。
    const val UN_T_RATIO_CAP = 0.50
    const val UN_ADD_CAP_PCT = 0.20
    const val SWING_T_RATIO_CAP = 0.25
    val UN_ADD_PLAN = listOf(0.10 to 0.0, 0.06 to -5.0, 0.04 to -10.0)

    data class TPlan(
        val mode: String,
        val ratio: Double,
        val trancheN: Int,
        val trancheRatio: Double,
        val addCapPct: Double,
        val why: String,
        val line: String,
        val addPlan: List<Pair<Double, Double>> = emptyList(),
        val exitOnCost: Boolean = false
    )

    fun fmtPct(x: Double): String {
        val v = Math.round(x * 1000.0) / 10.0
        return if (v == Math.floor(v)) v.toInt().toString() else v.toString()
    }

    /** 纯函数：动态 T 仓位（与 PC `t_position.dynamic_t_plan` 同阈值，改一处必须改两处）。 */
    fun dynamicTPlan(
        mode: String = "tt", trend: String = "震荡", stage: String = "走平",
        pos: Double = 0.5, fromHigh: Double? = null, idxLabel: String = "中线",
        bottoming: Boolean = false, px: Double = 0.0
    ): TPlan {
        val rawMode = mode.trim().lowercase()
        val md = if (rawMode == "manual" || rawMode == "un" || rawMode == "swing" || rawMode == "tt") rawMode else "manual"
        if (md == "manual") {
            return TPlan("manual", 0.0, 0, 0.0, 0.0, "手动·不自动交易", "手动·不自动交易")
        }
        // 波段：怕 T 飞 → 只在「强势+上升加速/走平」给轻仓 T（≤25%，2批），其余不给 T
        if (md == "swing") {
            val tOk = trend == "上升" && idxLabel == "强势" && (stage == "上涨加速" || stage == "走平")
            val ratio = if (tOk) SWING_T_RATIO_CAP else 0.0
            val n = if (tOk) 2 else 0
            val tr = if (n > 0) ratio / n else 0.0
            val why = if (tOk) "波段·强势上升（轻仓T防T飞）" else "波段·不做T（趋势未确认/走弱）"
            val line = if (tOk) "$why 总${fmtPct(ratio)}% 分${n}批滚动（每批${fmtPct(tr)}%）" else why
            return TPlan("swing", Math.round(ratio * 1000.0) / 1000.0, n,
                Math.round(tr * 1000.0) / 1000.0, 0.0, why, line)
        }
        var base: Double
        var why: String
        when {
            trend == "上升" -> when {
                stage == "走平前兆" || stage == "下行" || stage == "破位" -> {
                    base = 0.50; why = "上升但动能衰减（半仓滚动）"
                }
                idxLabel == "强势" -> {
                    base = 1.00; why = "强势+确定上涨（满仓滚动）"
                }
                idxLabel == "跌透" -> {
                    base = 0.50; why = "个股上升但板块指数跌透（半仓滚动）"
                }
                else -> {
                    base = 0.75; why = "上升趋势（3/4仓滚动）"
                }
            }
            trend == "下跌" -> {
                base = 0.25; why = "下跌趋势（1/4轻仓滚动/反T为主）"
            }
            trend == "未知" -> {
                base = 0.30; why = "K线不足（轻仓滚动）"
            }
            stage == "走平前兆" || stage == "下行" || stage == "破位" -> {
                base = 0.33; why = "震荡走弱（1/3轻仓滚动）"
            }
            pos >= HIGH_POS || (fromHigh != null && fromHigh > -3.0) -> {
                base = 0.75; why = "震荡高位（高抛为主，3/4仓滚动）"
            }
            pos <= LOW_POS -> {
                base = 0.40; why = "震荡低位（低吸为主，4成滚动）"
            }
            idxLabel == "强势" -> {
                base = 0.67; why = "板块指数强势（2/3仓滚动）"
            }
            else -> {
                base = 0.50; why = "震荡常态（半仓滚动）"
            }
        }
        var ratio: Double
        var n: Int
        when {
            base >= 0.9 -> { ratio = 1.0; n = 4 }
            base >= 0.65 -> { ratio = 0.67; n = 3 }
            base >= 0.45 -> { ratio = 0.5; n = 3 }
            base >= 0.35 -> { ratio = 0.33; n = 2 }
            else -> { ratio = 0.25; n = 2 }
        }
        var addCap = 0.0
        val addPlan = ArrayList<Pair<Double, Double>>()
        var exitOnCost = false
        if (md == "un") {
            ratio = minOf(ratio, UN_T_RATIO_CAP)
            n = if (ratio >= 0.40) 3 else 2
            why = "解套·滚动T降成本"
            exitOnCost = true
            val canAdd = bottoming && trend != "下跌" &&
                stage != "下行" && stage != "破位" && stage != "未知"
            if (canAdd) {
                addCap = UN_ADD_CAP_PCT
                if (px > 0) {
                    for ((frac, off) in UN_ADD_PLAN) {
                        val lvl = Math.round(px * (1 + off / 100.0) * 1000.0) / 1000.0
                        addPlan.add(frac to lvl)
                    }
                }
            }
        }
        val tr = ratio / n
        val r3 = Math.round(ratio * 1000.0) / 1000.0
        val tr3 = Math.round(tr * 1000.0) / 1000.0
        var line = "${why} 总${fmtPct(ratio)}% 分${n}批滚动（每批${fmtPct(tr)}%）"
        if (md == "un") {
            line += if (addPlan.isNotEmpty()) "｜正金字塔加仓≤20%（10%/6%/4% 跌稳才加）"
                    else "｜趋势未稳不加仓"
            line += "｜回本清仓"
        }
        return TPlan(md, r3, n, tr3, addCap, why, line, addPlan, exitOnCost)
    }

    /** 跌不动信号（解套允许小批净加仓的前提）：MA20 不下行 + 站回 MA5 + 距 20 日低≤12%。 */
    fun bottomingOk(cl: List<Double>, px: Double): Boolean {
        if (cl.size < 25) return false
        val ma5 = cl.takeLast(5).average()
        val ma20 = cl.takeLast(20).average()
        val ma20p = cl.dropLast(5).takeLast(20).average()
        val low20 = cl.takeLast(20).min()
        return ma20 >= ma20p && px > ma5 && low20 > 0 && px <= low20 * 1.12
    }

    /** 由个股日K（DAO 返回 desc/任意顺序均可）+ 板块指数三态 + 操作模式 → 动态分仓计划。 */
    fun tPlanFor(
        bars: List<DailySnapshotEntity>, price: Double = 0.0, idxLabel: String = "中线",
        mode: String = "tt"
    ): TPlan {
        val cl = bars.sortedBy { it.date }.map { it.close }.filter { it > 0 }
        if (cl.size < 25) return dynamicTPlan(mode, "未知", "未知", 0.5, null, idxLabel, false, 0.0)
        val px = if (price > 0) price else cl.last()
        val ma20 = cl.takeLast(20).average()
        val ma20p = cl.dropLast(5).takeLast(20).average()
        val ma60 = if (cl.size >= 60) cl.takeLast(60).average() else 0.0
        val win = cl.takeLast(minOf(60, cl.size))
        val hi = win.max(); val lo = win.min()
        val pos = if (hi > lo) ((px - lo) / (hi - lo)).coerceIn(0.0, 1.0) else 0.5
        val fromHigh = if (hi > 0) (px / hi - 1) * 100 else 0.0
        val st = slopeStage(bars, px)
        val up = px > ma20 && ma20 > ma20p
        val down = px < ma20 && ma20 < ma20p
        val trend = when {
            ma60 > 0 && up && px > ma60 -> "上升"
            down && (ma60 <= 0 || px < ma60) -> "下跌"
            else -> "震荡"
        }
        return dynamicTPlan(mode, trend, st.name, pos, fromHigh, idxLabel, bottomingOk(cl, px), px)
    }

    // ───────────────────── ① 板块基准指数 ─────────────────────

    fun bare(code: String): String = code.filter { it.isDigit() }.takeLast(6)

    fun boardIndex(code: String): Pair<String, String> {
        val c = bare(code)
        return when {
            c.startsWith("688") || c.startsWith("689") -> "sh000688" to "科创50"
            c.startsWith("300") || c.startsWith("301") -> "sz399006" to "创业板"
            else -> "sh000001" to "上证"
        }
    }

    /** 按个股所属板块算指数三态（阈值与 AutoTradeExecutor.marketState3 完全一致）。 */
    suspend fun boardState3(ctx: Context, code: String): State {
        val (idx, name) = boardIndex(code)
        return try {
            val dao = StockDatabase.getInstance(ctx).dailySnapshotDao()
            var bars = dao.getByCode(idx, 70).sortedBy { it.date }
            if (bars.size < 25) bars = dao.getByCode("sh000001", 70).sortedBy { it.date }
            if (bars.size < 25) return State("中线", P_T, name, idx)
            val cl = bars.map { it.close }
            val c = cl.last()
            if (c <= 0) return State("中线", P_T, name, idx)
            fun chg(n: Int): Double =
                if (cl.size <= n || cl[cl.size - 1 - n] <= 0) 0.0
                else (c / cl[cl.size - 1 - n] - 1) * 100
            val chg5 = chg(5)
            val chg20 = chg(20)
            val ma20 = if (cl.size >= 20) cl.takeLast(20).average() else 0.0
            val ma60 = if (cl.size >= 60) cl.takeLast(60).average() else 0.0
            val win = cl.takeLast(if (cl.size >= 60) 60 else cl.size)
            val lo = win.min(); val hi = win.max()
            val pos = if (hi > lo) (c - lo) / (hi - lo) * 100 else 50.0
            when {
                chg5 <= -4.0 || (ma60 > 0 && c < ma60 && pos <= 20 && chg20 <= -5.0) ->
                    State("跌透", 0.05, name, idx)   // 跌透：单票仓位 5%
                (ma20 > 0 && ma60 > 0 && c > ma20 && ma20 > ma60 && chg20 >= 3.0) ->
                    State("强势", 0.15, name, idx)   // 强势：15%
                else -> State("中线", 0.10, name, idx)
            }
        } catch (e: Exception) {
            State("中线", P_T, name, idx)
        }
    }

    // ───────────────────── ② 斜率档 / 量比 ─────────────────────

    fun slopeStage(bars: List<DailySnapshotEntity>, price: Double): Stage {
        // DAO getByCode 返回 date DESC，必须按升序使用
        val bars = bars.sortedBy { it.date }
        val cl = bars.map { it.close }.filter { it > 0 }
        if (cl.size < 35) return Stage("未知", 0.0, 0.0)
        fun ma(list: List<Double>, n: Int): Double =
            if (list.size < n) 0.0 else list.takeLast(n).average()
        val ma20 = ma(cl, 20)
        val ma20p = ma(cl.dropLast(5), 20)
        val ma20pp = ma(cl.dropLast(10), 20)
        if (ma20 <= 0 || ma20p <= 0 || ma20pp <= 0) return Stage("未知", 0.0, 0.0)
        val sl = (ma20 / ma20p - 1.0) * 100.0
        val prev = (ma20p / ma20pp - 1.0) * 100.0
        val px = if (price > 0) price else cl.last()
        val stage = when {
            px < ma20 && sl < SLOPE_DOWN -> "破位"
            sl > SLOPE_UP -> if (prev <= 0 || sl >= prev * SLOPE_DECAY_RATIO) "上涨加速" else "走平前兆"
            sl < SLOPE_DOWN -> "下行"
            else -> "走平"
        }
        return Stage(stage, sl, prev)
    }

    fun volRatio(bars: List<DailySnapshotEntity>): Double {
        val vs = bars.map { (it.volume ?: 0L).toDouble() }.filter { it > 0 }
        if (vs.size < 6) return 0.0
        val base = vs.dropLast(1).takeLast(5).average()
        return if (base > 0) vs.last() / base else 0.0
    }

    // ───────────────────── ③ 主函数 ─────────────────────

    fun advice(
        bars: List<DailySnapshotEntity>,
        price: Double = 0.0,
        label: String = "中线",
        code: String = "",
        mode: String = "tt",
        cost: Double = 0.0,
        marketOk: Boolean = true,
        useCount: Int = 0,
        breadth: MarketBreadth.Info? = null
    ): Adv {
        val r0 = _adviceImpl(bars, price, label, code, mode, cost, marketOk, useCount)
        if (!r0.ok || r0.mode != "tt") return r0
        val r = try {
            val px = if (price > 0) price else bars.map { it.close }.filter { it > 0 }.lastOrNull() ?: 0.0
            val ls = LimitStrong.check(bars, px, code, useCount, marketOk)
            if (ls.hit && r0.sellPct > ls.capSellPct + 0.001) {
                val cap = ls.capSellPct
                val lvl = ls.level.ifEmpty { "首次豁免" }
                val ln = "⚖ 仓位建议：涨停强趋势·${lvl} 高抛只减%.0f%%/留%.0f%% ← 原建议封顶；回踩MA5 %.2f/MA10 %.2f接回"
                    .format(cap * 100, (1 - cap) * 100, ls.ma5, ls.ma10)
                r0.copy(
                    sellPct = cap,
                    line = ln,
                    reasons = r0.reasons + "涨停强趋势豁免(${lvl},${ls.marketNote})：卖%.0f%%封顶".format(cap * 100)
                )
            } else r0
        } catch (e: Exception) {
            r0
        }
        // 2026-12-23：市场宽度（冰点/沸点）做T偏置（镜像 PC t_position.advice）
        return try {
            if (breadth != null && breadth.ok && breadth.prefer == "T_BUY"
                && r.action == "T"
                && r.sellPct > breadth.sellCap + 0.001
            ) {
                val cap = breadth.sellCap
                r.copy(
                    sellPct = cap,
                    line = r.line + "｜📊 宽度${breadth.regime}(上涨占比%.1f%%)→正T优先：卖%.0f%%封顶（不恐慌低位多卖）"
                        .format(breadth.upRatio * 100.0, cap * 100.0),
                    reasons = r.reasons + "宽度${breadth.regime}→正T优先(A/B)：${breadth.ev}"
                )
            } else r
        } catch (e: Exception) {
            r
        }
    }

    private fun _adviceImpl(
        bars: List<DailySnapshotEntity>,
        price: Double = 0.0,
        label: String = "中线",
        code: String = "",
        mode: String = "tt",
        cost: Double = 0.0,
        marketOk: Boolean = true,
        useCount: Int = 0
    ): Adv {
        // DAO getByCode 返回 date DESC，必须按升序使用（同 boardState3 / UnwindWorkbenchFragment）
        val bars = bars.sortedBy { it.date }
        val (_, idxName) = boardIndex(code)
        val cl = bars.map { it.close }.filter { it > 0 }
        if (cl.size < 25) {
            return Adv(false, "T", P_T, "⚖ 仓位建议：数据不足，按常规 5 成做T",
                listOf("K线不足"), "未知", idxName, label, 0.0, 0.5, "未知", mode, null)
        }
        val px = if (price > 0) price else cl.last()
        val exitHigh = exitHighPlan(bars, price = 0.0, qty = 0, code = code, marketOk = marketOk, useCount = useCount)
        val ma5 = cl.takeLast(5).average()
        val ma20 = cl.takeLast(20).average()
        val ma20p = cl.dropLast(5).takeLast(20).average()
        val ma60 = if (cl.size >= 60) cl.takeLast(60).average() else 0.0
        val win = cl.takeLast(if (cl.size >= 60) 60 else cl.size)
        val hi = win.max(); val lo = win.min()
        val pos = if (hi > lo) ((px - lo) / (hi - lo)).coerceIn(0.0, 1.0) else 0.5
        val chg20 = if (cl.size > 21) (px / cl[cl.size - 21] - 1) * 100 else 0.0
        val chg5 = if (cl.size > 6) (px / cl[cl.size - 6] - 1) * 100 else 0.0
        val fromHigh = if (hi > 0) (px / hi - 1) * 100 else 0.0

        val st = slopeStage(bars, px)
        val vr = volRatio(bars)
        val idxWeak = label == "跌透"
        val above60 = ma60 > 0 && px >= ma60 * BREAK_MA60
        val high = pos >= HIGH_POS || fromHigh > -3.0
        val low = pos <= LOW_POS
        val up = px > ma20 && ma20 > ma20p
        val down = px < ma20 && ma20 < ma20p
        val trend = when {
            ma60 > 0 && up && px > ma60 -> "上升"
            down && (ma60 <= 0 || px < ma60) -> "下跌"
            else -> "震荡"
        }
        val broken = ma60 > 0 && px < ma60 * BREAK_MA60
        val deep = pos <= 0.25 && chg20 <= -20.0

        val rawMode = mode.trim().lowercase()
        val md = if (rawMode == "manual" || rawMode == "un" || rawMode == "swing" || rawMode == "tt") rawMode else "manual"
        val bottom = bottomingOk(cl, px)
        val plan = dynamicTPlan(md, trend, st.name, pos, fromHigh, label, bottom, px)

        // ── 手动（manual）：不自动交易，不输出自动买卖建议 ──
        if (md == "manual") {
            val ln = "⚖ 手动：不自动交易（程序不自动做T/解套/波段，仍可人工操作）"
            return Adv(true, "MANUAL", 0.0, ln, listOf("手动·不自动交易"),
                st.name, idxName, label, vr, pos, trend, "manual", plan, exitHigh)
        }

        // ── 波段（swing）：趋势没走完一直拿；走平前兆/高位滞涨/大盘弱→先减半；跌破MA20/下行→清仓 ──
        if (md == "swing") {
            val rs = ArrayList<String>()
            val broke20 = px < ma20 && st.slope < 0
            // 2026-12-19 吊灯移动止盈（公开规则回测优于固定止盈）：距20日高回撤 max(6%, 2.5×ATR20%) → 清仓
            val hiWin = bars.takeLast(20).map { it.high }.filter { it > 0 }
            val hi20 = hiWin.maxOrNull() ?: 0.0
            var aSum = 0.0; var aN = 0
            for (ii in maxOf(1, bars.size - 20) until bars.size) {
                val b2 = bars[ii]; val p2 = bars[ii - 1].close
                if (p2 > 0 && b2.high > 0 && b2.low > 0) {
                    aSum += maxOf(b2.high - b2.low, Math.abs(b2.high - p2), Math.abs(b2.low - p2)) / p2 * 100.0
                    aN++
                }
            }
            val atr20 = if (aN > 0) aSum / aN else 0.0
            val trailPct = maxOf(6.0, minOf(15.0, if (atr20 > 0) 2.5 * atr20 else 6.0))
            val dd20 = if (hi20 > 0 && px > 0) (hi20 / px - 1.0) * 100.0 else 0.0
            val chandelier = px > 0 && hi20 > 0 && dd20 >= trailPct && (chg20 > 0 || trend == "上升")
            val act: String
            val p: Double
            val cn: String
            when {
                trend == "下跌" || st.name == "下行" || st.name == "破位" || broke20 -> {
                    act = "SELL_ALL"; p = 1.0; cn = "波段清仓"
                    rs.add("波段走完（跌破MA20/MA20下行）→ 一次性清仓落袋")
                }
                chandelier -> {
                    act = "SELL_ALL"; p = 1.0; cn = "吊灯止盈"
                    rs.add("吊灯移动止盈：距20日高%.2f回撤%.1f%%≥%.1f%%（2.5×ATR20）→ 清仓落袋".format(hi20, dd20, trailPct))
                }
                idxWeak && trend != "上升" -> {
                    act = "SELL_MORE"; p = 0.7; cn = "大盘转弱减仓"
                    rs.add("大盘有下跌预期＋波段转弱：先减7成，余仓破MA20清")
                }
                st.name == "走平前兆" || idxWeak || (high && chg5 <= 0) -> {
                    act = "SELL_HALF"; p = 0.5; cn = "见顶先减半"
                    rs.add("趋势走平前兆/高位滞涨/大盘弱 → 先减半，余仓跌破MA20清")
                }
                trend == "上升" -> {
                    act = "HOLD_SWING"; p = 0.0; cn = "波段持有"
                    rs.add("波段未走完（上升趋势/MA20上方）→ 继续持有，不轻易T飞")
                }
                else -> {
                    act = "HOLD_SWING"; p = 0.0; cn = "波段持有"
                    rs.add("震荡未破位：持有观察，走平/滞涨再减半")
                }
            }
            val leg = when {
                p >= 0.999 -> "清仓"
                p > 0 -> "卖${Math.round(p * 10)}成/留${Math.round((1.0 - p) * 10)}成"
                else -> "持有不动"
            }
            val ln = "⚖ 波段：%s %s ← %s".format(cn, leg, rs.joinToString("；"))
            return Adv(true, act, p, ln, rs, st.name, idxName, label, vr, pos, trend, "swing", plan, exitHigh)
        }
        // ── 解套（un）：回本价→清理清仓；未回本→滚动T降成本 + 跌稳正金字塔小加（≤20%） ──
        if (md == "un") {
            val rs = ArrayList<String>()
            if (cost > 0 && px >= cost) {
                rs.add("现价%.2f≥成本%.2f 已回本 → 清仓清理（把本收回来）".format(px, cost))
                val ln = "⚖ 解套：回本清理 清仓 ← %s".format(rs.joinToString("；"))
                return Adv(true, "CLEAR", 1.0, ln, rs, st.name, idxName, label, vr, pos, trend, "un", plan, exitHigh)
            }
            val p = plan.ratio
            val back = if (cost > 0) "；距回本 +%.1f%%（成本%.2f）".format((cost / px - 1) * 100, cost) else ""
            rs.add("大盘${label}" + (if (idxWeak) "（转弱预期：只滚动T不加仓）" else ""))
            val ln = "⚖ 解套：解套滚动T 卖%s/留%s ← %s%s；%s".format(
                trCn(p), trCn(1.0 - p), plan.line, back, rs.joinToString("；"))
            return Adv(true, "T", p, ln, rs, st.name, idxName, label, vr, pos, trend, "un", plan, exitHigh)
        }

        var action = "T"
        var pct = P_T
        val reasons = ArrayList<String>()

        when {
            // §64 最危险格：仍在 MA60 上方 + 板块指数走弱 + 放量滞涨
            above60 && idxWeak && vr >= HEAVY_VOL && pos >= 0.6 -> {
                action = "SELL_MORE"; pct = P_DANGER
                reasons.add("仍在MA60上方+${idxName}指数走弱+放量滞涨(量比%.1f)：最危险格，只留1成".format(vr))
            }
            st.name == "走平前兆" && pos >= 0.5 -> {
                action = "SELL_MORE"; pct = P_SLOPE_DECAY
                reasons.add("MA20 斜率由%+.2f%%衰减到%+.2f%%（走平前兆=最差档）：卖7成留3成".format(st.prev, st.slope))
            }
            st.name == "走平" && idxWeak -> {
                action = "SELL"; pct = P_SELL
                reasons.add("MA20 走平+${idxName}指数走弱：卖7成")
            }
            trend == "下跌" && idxWeak && broken && !deep -> {
                action = "SELL"
                pct = if (vr >= HEAVY_VOL) P_BREAK_VOL else P_BREAK_LIGHT
                reasons.add(
                    if (vr >= HEAVY_VOL) "放量破位(量比%.1f)：恐慌盘后反弹概率大，卖3成当日低吸回补".format(vr)
                    else "破位但未放量：卖4成，不砍最低点，收回MA20再回补")
            }
            trend == "下跌" && idxWeak && broken -> {
                action = "SELL"; pct = P_BREAK_LIGHT
                reasons.add("破位且已跌透(%+.0f%%)：卖4成，反弹到MA20再减".format(chg20))
            }
            trend == "下跌" && idxWeak -> {
                if (pos >= 0.6) {
                    action = "SELL_MORE"; pct = P_SELL_MORE
                    reasons.add("下跌趋势+${idxName}指数走弱+仍在中高位：不长期持有，卖9成")
                } else {
                    action = "SELL"; pct = P_SELL
                    reasons.add("下跌趋势+${idxName}指数弱但已在低位(%.0f%%)：卖7成".format(pos * 100))
                }
            }
            high && chg20 >= HOT_CHG20 && chg5 <= 0 -> {
                action = "SELL"; pct = P_SELL_MORE
                reasons.add("涨过头(%+.0f%%)且已转弱，先多卖再等低吸".format(chg20))
            }
            trend == "下跌" -> {
                action = "SELL"; pct = P_BREAK_LIGHT
                reasons.add("跌破MA20且MA20下行（破位档：卖4成，收回MA20再回补）")
            }
            high && chg20 >= STRONG_CHG20 -> {
                if (idxWeak || chg5 <= 0) {
                    action = "SELL_MORE"; pct = P_SELL_MORE
                    reasons.add("高位滞涨/指数弱，涨过一波先多卖")
                } else {
                    action = "SELL"; pct = P_SELL
                    reasons.add("高位仍在冲，大胆卖但留底仓防踏空")
                }
            }
            high -> {
                action = "SELL"; pct = P_SELL
                reasons.add("接近60日高位")
            }
            trend == "上升" && !idxWeak -> {
                action = "HOLD"; pct = P_HOLD
                reasons.add("确定上涨，持有为主防踏空（只在高抛档卖2成）")
            }
            low && idxWeak -> {
                action = "BUY_BACK"; pct = P_T
                reasons.add("低位+${idxName}指数跌透：只做日内低吸回补，不加底仓")
            }
            low -> {
                action = "BUY_BACK"; pct = 0.4
                reasons.add("60日低位，等低吸档买回")
            }
            else -> reasons.add("震荡区，常规做T")
        }

        var actCn = when (action) {
            "HOLD" -> "拿住（卖2成）"; "T" -> "常规做T"; "SELL" -> "减仓"
            "SELL_MORE" -> "大胆多卖"; "SELL_ALL" -> "清仓"; "BUY_BACK" -> "低吸回补"
            else -> action
        }
        val line: String
        when {
            action == "T" || action == "BUY_BACK" -> {
                if (idxWeak) reasons.add("大盘有下跌预期：适当减仓，最多只留一手（底仓可降到1手）")
                pct = plan.ratio
                line = "⚖ 仓位建议：%s 卖%s/留%s ← %s；%s".format(
                    actCn, trCn(pct), trCn(1.0 - pct), plan.line, reasons.joinToString("；"))
            }
            else -> {
                if (idxWeak && action == "HOLD") reasons.add("大盘有下跌预期：适当减仓，最多只留一手")
                val keep0 = (1.0 - pct).coerceIn(0.0, 1.0)
                val posS = if (pct >= 0.999) "卖满10成（清仓）"
                else "卖%d成/留%d成".format(Math.round(pct * 10), Math.round(keep0 * 10))
                line = "⚖ 仓位建议：%s  %s ← %s".format(actCn, posS, reasons.joinToString("；"))
            }
        }
        return Adv(true, action, pct, line, reasons, st.name, idxName, label, vr, pos, trend, md, plan, exitHigh)
    }

    /** 与 PC `t_position._tratio_cn` 同口径：0.25→1/4、0.5→半仓、0.67→2/3、1.0→全仓、其余→N成。 */
    fun trCn(x: Double): String {
        val v = Math.round(x * 100.0) / 100.0
        return when (v) {
            0.25 -> "1/4"; 0.33 -> "1/3"; 0.5 -> "半仓"; 0.67 -> "2/3"; 0.75 -> "3/4"; 1.0 -> "全仓"
            else -> "${Math.round(v * 10)}成"
        }
    }

    // ═════════════ ④ 走势 → 算法路由 + 仓位算法（2026-11-14 §65） ═════════════

    data class Route(
        val algo: String,
        val algoCn: String,
        val keepPct: Double,
        val capPct: Double,
        val addPlan: String,
        val line: String,
        val stage: String,
        val idxName: String,
        val idxLabel: String,
        val expect: Map<String, Double>? = null
    )

    /**
     * §66 算法级 A/B 实测（`smalltools/_algo_ab_bt.py`，`data/stats_archive/algo_ab_bt.json`）——
     * 717 只 × 2018 起 × 每 3 日采样，5 日前向，扣 0.16% 双边成本。
     * 值为**本金收益率 mean%**，与 PC `_strategy_router.EXPECT` 逐格一致，改一处必须改两处。
     */
    private val EXPECT: Map<Pair<String, String>, Map<String, Double>> = mapOf(
        ("上涨加速" to "强势") to mapOf("HOLD5" to 0.68, "TREND" to 0.99, "SCALE_OUT" to 0.20),
        ("上涨加速" to "中线") to mapOf("HOLD5" to 0.09, "TREND" to 0.06, "SCALE_OUT" to 0.03),
        ("上涨加速" to "跌透") to mapOf("HOLD5" to 0.52, "TREND" to 0.13, "SCALE_OUT" to 0.15),
        ("下行" to "强势") to mapOf("HOLD5" to 0.68, "TREND" to 1.03, "SCALE_OUT" to 0.20),
        ("下行" to "中线") to mapOf("HOLD5" to 0.53, "TREND" to 0.76, "SCALE_OUT" to 0.16),
        ("下行" to "跌透") to mapOf("HOLD5" to 0.03, "TREND" to -0.29, "SCALE_OUT" to 0.01),
        ("破位" to "强势") to mapOf("HOLD5" to -0.17, "TREND" to 0.05, "SCALE_OUT" to -0.05),
        ("破位" to "中线") to mapOf("HOLD5" to 0.26, "TREND" to 0.04, "SCALE_OUT" to 0.08),
        ("破位" to "跌透") to mapOf("HOLD5" to 1.03, "TREND" to 0.10, "SCALE_OUT" to 0.31),
        ("走平" to "强势") to mapOf("HOLD5" to 0.38, "TREND" to 0.63, "SCALE_OUT" to 0.12),
        ("走平" to "中线") to mapOf("HOLD5" to -0.09, "TREND" to 0.09, "SCALE_OUT" to -0.03),
        ("走平" to "跌透") to mapOf("HOLD5" to 0.10, "TREND" to -0.29, "SCALE_OUT" to 0.03),
        ("走平前兆" to "强势") to mapOf("HOLD5" to -0.15, "TREND" to -0.11, "SCALE_OUT" to -0.04),
        ("走平前兆" to "中线") to mapOf("HOLD5" to 0.06, "TREND" to -0.18, "SCALE_OUT" to 0.02),
        ("走平前兆" to "跌透") to mapOf("HOLD5" to 0.79, "TREND" to 0.05, "SCALE_OUT" to 0.24)
    )

    /** 该格实测期望（%）；无样本返回 null。 */
    fun expectOf(stage: String, idxLabel: String): Map<String, Double>? =
        EXPECT[stage to idxLabel]

    /** 1/4 凯利（占总资金），来自 §64 实测胜率/盈亏比 */
    private val KELLY_Q = mapOf(
        "上涨加速" to 0.016, "走平前兆" to 0.011, "走平" to 0.011,
        "破位" to 0.022, "下行" to 0.014, "下跌·破MA60" to 0.038
    )

    /** 固定风险法：单笔风险 1% ÷ |实测 5 日 MAE| */
    private val FIXED_RISK = mapOf(
        "上涨加速" to 0.295, "走平前兆" to 0.292, "走平" to 0.383,
        "破位" to 0.350, "下行" to 0.333, "下跌·破MA60" to 0.389
    )

    private val ALGO_CN = mapOf(
        "TREND_FOLLOW" to "趋势跟随（海龟：站上MA20持有，破MA20全出）",
        "SCALE_OUT" to "倒金字塔减仓（顶部一次减大部分）",
        "INTRA_T" to "只做日内T（底仓不动，高抛低吸）",
        "PANIC_REBOUND" to "恐慌反弹博弈（破位放量，卖3成当日回补、收回MA20再转趋势）",
        "LEFT_DIP_WAIT" to "左侧等右侧（破位未放量，卖4成等收回MA20）",
        "STAND_ASIDE" to "不参与（空仓/只留1成，等指数转强）"
    )

    /**
     * 走势 → 该用哪套算法 + 新增仓位上限（总资金占比）。
     * 与 PC `smalltools/_strategy_router.py` 同分支同常量，改一处必须改两处。
     */
    fun route(
        bars: List<DailySnapshotEntity>,
        price: Double = 0.0,
        label: String = "中线",
        code: String = ""
    ): Route {
        // DAO getByCode 返回 date DESC，必须按升序使用（同 boardState3 / UnwindWorkbenchFragment）
        val bars = bars.sortedBy { it.date }
        val (_, idxName) = boardIndex(code)
        val cl = bars.map { it.close }.filter { it > 0 }
        if (cl.size < 25) {
            return Route("INTRA_T", ALGO_CN.getValue("INTRA_T"), 0.5, 0.0,
                "不加仓", "🧭 算法：数据不足，先按常规做T（不加仓）", "未知", idxName, label)
        }
        val px = if (price > 0) price else cl.last()
        val ma20 = cl.takeLast(20).average()
        val ma20p = cl.dropLast(5).takeLast(20).average()
        val ma60 = if (cl.size >= 60) cl.takeLast(60).average() else 0.0
        val win = cl.takeLast(if (cl.size >= 60) 60 else cl.size)
        val hi = win.max(); val lo = win.min()
        val pos = if (hi > lo) ((px - lo) / (hi - lo)).coerceIn(0.0, 1.0) else 0.5
        val st = slopeStage(bars, px)
        val stage = st.name
        val vr = volRatio(bars)
        val idxWeak = label == "跌透"
        val idxStrong = label == "强势"
        val above60 = ma60 > 0 && px >= ma60 * BREAK_MA60
        val downTrend = px < ma20 && ma20 < ma20p && (ma60 <= 0 || px < ma60)

        val capKey = if (stage == "破位" && ma60 > 0 && px < ma60) "下跌·破MA60" else stage
        val kellyQ = KELLY_Q[capKey] ?: KELLY_Q.getValue("走平")
        val fixed = FIXED_RISK[capKey] ?: FIXED_RISK.getValue("走平")
        val cap = minOf(kellyQ, fixed)

        var algo: String
        var keep: Double
        var addPlan: String
        val why: String
        when {
            above60 && idxWeak && vr >= HEAVY_VOL && pos >= 0.6 -> {
                algo = "STAND_ASIDE"; keep = 0.1
                addPlan = "禁止加仓（等所属板块指数转强）"
                why = "仍在MA60上方+${idxName}指数走弱+放量滞涨(量比%.1f)=最危险格".format(vr)
            }
            stage == "走平前兆" -> {
                algo = "SCALE_OUT"
                // §66：该格三个 5 日动作实测全负（HOLD5 -0.15 / TREND -0.11 / 减仓 -0.04）→ 越低仓越好
                keep = if (idxStrong) 0.2 else if (idxWeak) 0.5 else 0.3
                addPlan = if (idxStrong) "禁止加仓（该格实测全为负，能减就再减）"
                else "禁止加仓（走平前兆不加，等重新加速或回踩MA20站稳）"
                why = "MA20 斜率由%+.2f%%衰减到%+.2f%%（二阶动量拐点/派发初期）".format(st.prev, st.slope)
            }
            stage == "走平" && idxWeak -> {
                algo = "SCALE_OUT"; keep = 0.3
                addPlan = "禁止加仓"
                why = "MA20 走平+${idxName}指数走弱"
            }
            stage == "走平" && idxStrong -> {
                // §66：走平+指数强势 = 上升中继，TREND +0.63% 远优于只做T +0.38%
                algo = "TREND_FOLLOW"; keep = 0.7
                addPlan = "不再减仓；破 MA20 才出（正金字塔小仓加）"
                why = "MA20走平但${idxName}指数强势：实测 TREND +0.63% / 只做T +0.38%，按趋势跟随"
            }
            stage == "破位" -> {
                if (vr >= HEAVY_VOL) {
                    // §66 表4：隔日卖 +0.10%，拿到 5 日 +0.95%，站回MA20继续持有 +0.44%/1.5日（日均最高）
                    algo = "PANIC_REBOUND"; keep = 0.7
                    addPlan = "当日回补做T，站回 MA20 前别死拿、站回后按趋势持有（不要机械 T+1 出）"
                    why = "放量破位(量比%.1f)=恐慌盘：实测隔日卖仅 +0.10%%，拿 5 日 +0.95%%".format(vr)
                } else if (idxStrong) {
                    // §66：破位+指数强势，左侧等待最差（减仓 -0.05%）vs TREND +0.05%
                    algo = "TREND_FOLLOW"; keep = 0.6
                    addPlan = "按趋势跟随，收回 MA20 即持有，再破再出"
                    why = "破位但${idxName}指数强势：实测 TREND +0.05% vs 减仓 -0.05%，不该在此左侧等待"
                } else {
                    algo = "LEFT_DIP_WAIT"; keep = 0.6
                    addPlan = "等收回MA20再谈加仓"
                    why = "跌破MA20且MA20下行但未放量（实测 5日 +0.55%，不砍最低点）"
                }
            }
            stage == "上涨加速" && idxStrong -> {
                algo = "TREND_FOLLOW"; keep = 0.8
                addPlan = "正金字塔：首笔40%上限，浮盈+3%加30%，+6%加30%（单票新增≤%.1f%%总资金）"
                    .format(cap * 100)
                why = "上涨加速+${idxName}指数强势：趋势跟随，破MA20全出"
            }
            stage == "上涨加速" && !idxWeak -> {
                algo = "INTRA_T"; keep = 0.7
                addPlan = "不加仓（指数未强势，只做日内T）"
                why = "上涨加速但${idxName}指数仅${label}：持有+高抛低吸"
            }
            stage == "上涨加速" -> {
                // §66：该格 HOLD5 +0.52% 最肥（减到 0.3 只剩 +0.15%）→ 只降一档防补跌
                algo = "SCALE_OUT"; keep = 0.7
                addPlan = "禁止加仓（板块走弱，但不建议砍到半仓以下）"
                why = "个股上涨加速但${idxName}指数${label}：实测该格 HOLD5 +0.52% 最肥，只降一档"
            }
            pos <= LOW_POS && idxWeak -> {
                algo = "INTRA_T"; keep = 0.6
                addPlan = "只做日内回补，不加底仓"
                why = "低位+${idxName}指数跌透：低吸高抛降成本"
            }
            else -> {
                algo = "INTRA_T"; keep = 0.6
                addPlan = "%s（新增≤%.1f%%总资金）".format(if (!idxWeak) "可小仓试" else "只做T", cap * 100)
                why = if (downTrend) "震荡→下跌过渡：底仓做T为主" else "震荡区：底仓做T为主"
            }
        }
        val line = "🧭 算法：%s ｜留%d成｜%s ← %s".format(
            ALGO_CN[algo] ?: algo, Math.round(keep * 10), addPlan, why)
        return Route(algo, ALGO_CN[algo] ?: algo, keep, cap, addPlan, line,
            stage, idxName, label, expectOf(stage, label))
    }
}
