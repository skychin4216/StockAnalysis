package com.chin.stockanalysis.strategy.topology.nodes

import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sqrt
import kotlin.math.tanh

/**
 * ## 四相选股链的算法镜像（APK 端，2026-11-01）
 *
 * PC 侧 `smalltools/` 是四相链的**单一事实源**，本文件是它在 Kotlin 端的一比一镜像，
 * 供 `PhaseNodes.kt` 的四个节点使用。改算法请**先改 Python 并跑回测**，再同步到这里
 * （否则两端选股结果会分叉，而 APK 没有回测能力，无从发现）。
 *
 * | 本文件 | PC 侧事实源 | 备注 |
 * |---|---|---|
 * | [tune] / [PERIOD_TUNE] | `_phase_core.PERIOD_TUNE` | 周期档位（XML 不写即生效） |
 * | [state3] | `_market_env.state3` | 大盘三态（跌透/中线/强势） |
 * | [evalStage] | `_main_force.detect` | 主力阶段 BUILD/PULL/WASH/DUMP |
 * | [controlFactor] | `_phase_factors.control_factor` | 控盘类型 |
 * | [chipProfit] | `_chip_dist.compute().profit_ratio` | ⚠ 近似：近 120 日 close 占比 |
 * | [ampFactor] / [expFactors] | `_phase_factors` | 经验因子合成 |
 * | [judgeLaunch] / [boardCoef] | `_sector_launch` | 板块龙头启动 + 排序系数 |
 * | [relScore] | `_gsp_diffusion._finalize` | 板块横向强度 |
 *
 * ⚠️ 一律由 **close 推导涨跌**，不用 `changePct`：PC 侧 kline_store 的 changePct
 * 只有最近几天有效，用它会算错涨停家数与 OBV 方向；APK 的 daily_snapshot 虽然
 * change_pct 更完整，但为了两端同口径，这里统一不用。
 */
object PhaseAlgo {

    // ════════════════════════════════════════════════════════
    //  数据结构
    // ════════════════════════════════════════════════════════

    /** 统一 K 线视图（从 [DailySnapshotEntity] 转换，字段口径与 PC snaps 一致） */
    data class Bar(
        val date: String,
        val open: Double,
        val high: Double,
        val low: Double,
        val close: Double,
        val volume: Double,
        val turnover: Double,
        /** 总市值（元）；0 = 无数据 */
        val marketCap: Double
    )

    /** 周期档位（对应 `_phase_core.PERIOD_TUNE`） */
    data class Tune(
        val minBars: Int,
        val maxDrop20: Double,
        val screenMaxOut: Int,
        val c1MaxOut: Int,
        val expScale: Double,
        val wLaunch: Double,
        val chasePos: Double,
        val chaseChg: Double,
        /** C2 入选分下限（2026-11-02 起默认 0，改走 scorePct 池内分位） */
        val minScore: Double,
        /** C2 入选线按池内分位保留前 K%（0.3=保留前 30%）；0=退回绝对分 minScore */
        val scorePct: Double
    )

    /** 大盘三态（对应 `_market_env.state3`） */
    data class State3(
        val label: String,
        val pos60: Double,
        val chg5: Double,
        val chg20: Double,
        val ma20: Double?,
        val ma60: Double?,
        val note: String
    )

    /** 板块龙头启动（对应 `_sector_launch.judge`） */
    data class Launch(
        val leaderMom: Double,
        val groupMom: Double,
        val benchMom: Double,
        val excess: Double,
        val launched: Boolean,
        val score: Double,
        val nMembers: Int,
        val leaderCodes: List<String>
    )

    /** 主力阶段判定（对应 `_main_force.detect` 的返回值子集） */
    data class Stage(
        val stage: String,
        val conf: Double,
        val reasons: List<String>,
        val chg5: Double,
        val chg20: Double,
        /** 5 日量 / 20 日量 */
        val volRatio: Double,
        val rsi: Double,
        val bollPos: Double
    )

    /** 控盘类型（对应 `_phase_factors.control_factor`） */
    data class Ctrl(val label: String, val delta: Double, val reason: String)

    /** 经验因子合成结果（对应 `_phase_factors.exp_factors`） */
    data class Exp(
        val delta: Double,
        val hard: Boolean,
        val tags: List<String>,
        val parts: Map<String, Double>
    )

    // ════════════════════════════════════════════════════════
    //  周期档位（`_phase_core.PERIOD_TUNE`）
    // ════════════════════════════════════════════════════════

    /** ⚠ 层 pipeline 的 XML 里不要写这些参数，写了就永远用 XML 的值、档位失效。 */
    val PERIOD_TUNE: Map<String, Tune> = mapOf(
        "short" to Tune(
            minBars = 120, maxDrop20 = 30.0, screenMaxOut = 220, c1MaxOut = 60,
            expScale = 0.5, wLaunch = 0.5, chasePos = 95.0, chaseChg = 7.0,
            // 2026-11-04 PC 网格寻优：短线 15 分是唯一稳的改进（20日胜率 +2.3pp / 均值 +0.49pp）
            minScore = 15.0, scorePct = 0.3
        ),
        "mid" to Tune(
            minBars = 160, maxDrop20 = 40.0, screenMaxOut = 240, c1MaxOut = 80,
            expScale = 1.0, wLaunch = 1.0, chasePos = 97.0, chaseChg = 8.0,
            minScore = 0.0, scorePct = 0.3
        ),
        "long" to Tune(
            minBars = 250, maxDrop20 = 50.0, screenMaxOut = 260, c1MaxOut = 100,
            expScale = 1.0, wLaunch = 1.0, chasePos = 99.0, chaseChg = 10.0,
            minScore = 0.0, scorePct = 0.3
        )
    )

    fun tune(period: String?): Tune =
        PERIOD_TUNE[(period ?: "short").lowercase()] ?: PERIOD_TUNE.getValue("short")

    /**
     * C 相两个乘性层的周期默认值（对应 `_phase_core.PERIOD_DEF`）。
     *
     * 三元组 = expScale / launchSign / wLaunch。
     * ⚠️ `launchSign` **三周期统一 +1**（2026-11-01 81 全锚点复测：+1 在 k=1~3 上均优于 −1，
     * 且无任何周期支持 −1）。觉得板块层太强就调 `wLaunch`，**不要翻 sign 方向**
     * —— 历史上「sign 要取 −1」的结论产自行业映射覆盖率仅 30.8% 的时期，已翻案。
     */
    val PERIOD_DEF: Map<String, Triple<Double, Double, Double>> = mapOf(
        "short" to Triple(0.5, 1.0, 0.5),
        "mid" to Triple(1.0, 1.0, 1.0),
        "long" to Triple(1.0, 1.0, 1.0)
    )

    // ════════════════════════════════════════════════════════
    //  基础指标
    // ════════════════════════════════════════════════════════

    fun barsOf(list: List<DailySnapshotEntity>): List<Bar> =
        list.sortedBy { it.date }.map {
            Bar(
                date = it.date,
                open = it.open.toDouble(),
                high = it.high.toDouble(),
                low = it.low.toDouble(),
                close = it.close.toDouble(),
                volume = it.volume.toDouble(),
                turnover = it.turnoverRate,
                marketCap = it.marketCap
            )
        }

    fun closes(bars: List<Bar>): List<Double> = bars.map { it.close }

    /** 均线；不足 n 根返回 null（PC 用 None 表达，不要拿 0 冒充） */
    fun ma(cl: List<Double>, n: Int): Double? {
        if (n <= 0 || cl.size < n) return null
        var s = 0.0
        for (i in cl.size - n until cl.size) s += cl[i]
        return s / n
    }

    /** 60 日位置 0~100（100 = 最高），对应 `_phase_core._pos60` */
    fun pos60(cl: List<Double>): Double {
        if (cl.isEmpty()) return 50.0
        val seg = if (cl.size >= 60) cl.subList(cl.size - 60, cl.size) else cl
        val lo = seg.minOrNull() ?: return 50.0
        val hi = seg.maxOrNull() ?: return 50.0
        if (hi - lo < 1e-9) return 50.0
        return (cl.last() - lo) / (hi - lo) * 100.0
    }

    /** 近 20 日单日振幅（%）中位数，对应 `_phase_core._amp20` */
    fun amp20(bars: List<Bar>): Double {
        if (bars.size < 5) return 0.0
        val seg = if (bars.size >= 21) bars.subList(bars.size - 21, bars.size) else bars
        val amps = ArrayList<Double>(seg.size)
        for (i in 1 until seg.size) {
            val pc = seg[i - 1].close
            val h = seg[i].high
            val l = seg[i].low
            if (pc > 0 && h > 0) amps.add((h - l) / pc * 100.0)
        }
        if (amps.isEmpty()) return 0.0
        amps.sort()
        return amps[amps.size / 2]
    }

    /** 当日量 / 前 5 日均量，对应 `_phase_core._volr`（与主力阶段的 5日/20日量不同！） */
    fun volr(bars: List<Bar>): Double {
        if (bars.size < 6) return 1.0
        var base = 0.0
        for (i in bars.size - 6 until bars.size - 1) base += bars[i].volume
        base /= 5.0
        return if (base > 1e-9) bars.last().volume / base else 1.0
    }

    /** 5 日均量 / 20 日均量（主力阶段口径，<0.85 缩量、>1.3 放量） */
    fun volRatio5To20(bars: List<Bar>): Double {
        if (bars.size < 20) return 1.0
        var v5 = 0.0
        for (i in bars.size - 5 until bars.size) v5 += bars[i].volume
        v5 /= 5.0
        var v20 = 0.0
        for (i in bars.size - 20 until bars.size) v20 += bars[i].volume
        v20 /= 20.0
        return if (v20 > 1e-9) v5 / v20 else 1.0
    }

    /** 近 n 日涨幅（%），close 比值口径 */
    fun chg(cl: List<Double>, n: Int): Double {
        if (n <= 0 || cl.size <= n) return 0.0
        val a = cl[cl.size - 1 - n]
        if (a <= 0) return 0.0
        return (cl.last() / a - 1.0) * 100.0
    }

    /** 布林带内位置 0~1（<0.4 偏下轨），对应 `_main_force._boll_pos` */
    fun bollPos(cl: List<Double>, n: Int = 20): Double {
        if (cl.size < n) return 0.5
        val seg = cl.subList(cl.size - n, cl.size)
        val mid = seg.average()
        var acc = 0.0
        for (x in seg) acc += (x - mid) * (x - mid)
        val sd = sqrt(acc / n)
        if (sd <= 0.0) return 0.5
        return ((cl.last() - (mid - 2 * sd)) / (4 * sd)).coerceIn(0.0, 1.0)
    }

    /** RSI(6)，对应 `_main_force.detect` 内的简易算法 */
    fun rsi6(cl: List<Double>): Double {
        if (cl.size < 8) return 50.0
        var gains = 0.0
        var losses = 0.0
        for (i in cl.size - 6 until cl.size) {
            val d = cl[i] - cl[i - 1]
            if (d > 0) gains += d else losses += -d
        }
        return if (losses <= 1e-12) 100.0 else 100.0 - 100.0 / (1.0 + gains / losses)
    }

    // ════════════════════════════════════════════════════════
    //  大盘三态（`_market_env.state3`）
    // ════════════════════════════════════════════════════════

    fun state3(bars: List<Bar>): State3 {
        if (bars.size < 25) {
            return State3("中线", 50.0, 0.0, 0.0, null, null, "指数数据不足，按中线处理")
        }
        val cl = closes(bars)
        val c = cl.last()
        if (c <= 0) return State3("中线", 50.0, 0.0, 0.0, null, null, "收盘价缺失，按中线处理")

        val c5 = chg(cl, 5)
        val c20 = chg(cl, 20)
        val m20 = ma(cl, 20)
        val m60 = ma(cl, 60)
        val pos = pos60(cl)

        val label: String
        val note: String
        if (c5 <= -4.0 || (m60 != null && c < m60 && pos <= 20.0 && c20 <= -5.0)) {
            label = "跌透"
            note = "跌透：左侧分批、只做T不追高；等放量承接再加大仓位"
        } else if (m20 != null && m60 != null && c > m20 && m20 > m60 && c20 >= 3.0) {
            label = "强势"
            note = "强势：可持股/加仓，但忌追高，回踩 MA20 再接"
        } else {
            label = "中线"
            note = "中线：正常做，涨了减、跌了低吸，不重仓单边"
        }
        return State3(label, round(pos, 1), round(c5, 2), round(c20, 2), m20, m60, note)
    }

    /** 指数趋势三档（对应 `_market_env.trend3`，用于科创50：均线排列比涨跌阈值稳） */
    data class Trend(
        val label: String,
        val chg20: Double,
        val pos60: Double,
        val ma20: Double?,
        val ma60: Double?,
        val note: String
    )

    fun trend3(bars: List<Bar>, fast: Int = 20, slow: Int = 60): Trend {
        if (bars.size < slow) {
            return Trend("平", 0.0, 50.0, null, null, "指数数据不足，按平处理")
        }
        val cl = closes(bars)
        val c = cl.last()
        if (c <= 0) return Trend("平", 0.0, 50.0, null, null, "收盘缺失，按平处理")
        val m20 = ma(cl, fast) ?: c
        val m60 = ma(cl, slow) ?: c
        val c20 = chg(cl, 20)
        val pos = pos60(cl)
        val label: String
        val note: String
        if (c > m20 && m20 > m60) {
            label = "上"; note = "趋势↑：可进攻，回踩不破 MA20 有效"
        } else if (c < m20 && m20 < m60) {
            label = "下"; note = "趋势↓：不新开仓（题材追高最容易在这里亏）"
        } else {
            label = "平"; note = "趋势纠缠：只做强势板块内的低吸，不追高"
        }
        return Trend(label, round(c20, 2), round(pos, 1), m20, m60, note)
    }

    /** 顶层轮次闸门结果（对应 `_phase_core.gate_of`） */
    data class Gate(
        val allow: Boolean,
        val mode: String,
        val level: String,
        val capScale: Double,
        val reason: String
    )

    /**
     * 三指数(上证/深成/创业) 位置共振（对应 `_market_env.index_resonance`，proxy 参考文档「三底/三顶共振」）。
     * 返回 "三底共振"(三指数全跌透) / "三顶共振"(三指数全强势且60日位置均≥75) / "非共振" / "UNKNOWN"。
     */
    fun indexResonance(sh: List<Bar>, sz: List<Bar>, cy: List<Bar>): String {
        val labels = ArrayList<String>()
        val pos = ArrayList<Double>()
        for (b in listOf(sh, sz, cy)) {
            if (b.isEmpty()) continue
            val s = state3(b)
            labels.add(s.label)
            pos.add(s.pos60)
        }
        if (labels.isEmpty()) return "UNKNOWN"
        if (labels.all { it == "跌透" }) return "三底共振"
        if (labels.all { it == "强势" } && pos.size == 3 && pos.all { it >= 75.0 }) return "三顶共振"
        return "非共振"
    }

    /**
     * 顶层轮次闸门：大盘 × 科创50（对应 `_phase_core.gate_of`，规则必须逐条一致）。
     *
     * `_phase_gate_bt.py` 实测（69 锚点 / 2021-01 起 / 短线）：
     *   大盘中线 + 科创不下 → 个股分≥65 取 2~3 只：+6.34%/20日、胜率 60.3%、盈亏比 1.75
     *   大盘强势 + 科创上   → 个股分≥70 取 3 只：+11.5%/10日、胜率 65.2%、盈亏比 2.48
     *   科创50 空头时无论大盘：k1 20日 −7.63%、胜率 16.7% → 个股一律不开仓
     */
    fun gateOf(regime: String, kcLabel: String, mode: String = "stock",
               idxChg5: Double = 0.0, resonance: String? = null): Gate {
        val m = mode.trim().lowercase().ifBlank { "stock" }
        val kc = kcLabel.ifBlank { "平" }
        // 参考文档「三顶共振」：三指数(上证/深成/创业)全高位 → 个股只卖不买（严控仓，不追高）
        if (m == "stock" && resonance == "三顶共振") {
            return Gate(false, m, "只卖不买", 0.0,
                "三指数高估共振(上证/深成/创业全高位)：只卖不买，控仓等沉淀")
        }
        if (m == "dip") {
            if (regime == "跌透" || idxChg5 <= -4.0) {
                return Gate(true, m, "恐慌低吸", 1.0, "大盘跌透或近5日≤-4%：分批低吸")
            }
            if (kc == "下") return Gate(true, m, "阴跌试仓", 0.6, "科创空头但未极端：只小仓试")
            return Gate(false, m, "不抄底", 0.0, "没有恐慌：抄底策略空仓等机会")
        }
        if (m == "dividend") {
            if (kc == "下" || regime == "跌透") {
                return Gate(true, m, "避险", 1.0, "科创空头/大盘跌透：高息是避风港")
            }
            if (regime == "强势") {
                return Gate(true, m, "降权", 0.6, "大盘强势：资金偏成长，高息只留底仓")
            }
            return Gate(true, m, "常规", 0.8, "中线：高息按常规配")
        }
        if (m == "etf") {
            if (kc == "下" && regime == "跌透") {
                return Gate(false, m, "空仓", 0.0, "科创空头+大盘跌透：等企稳再买")
            }
            if (regime == "跌透") return Gate(true, m, "低吸", 0.4, "大盘跌透：ETF 可开始分批（小仓）")
            if (kc == "下") return Gate(true, m, "防守", 0.5, "科创空头：只买红利/低波类，不买科技类")
            if (regime == "强势" && kc == "上") {
                return Gate(true, m, "进攻", 1.0, "大盘强势+科创上行：可满仓 ETF")
            }
            return Gate(true, m, "常规", 0.8, "中线：ETF 常规配")
        }
        // stock（个股，默认）
        // 2026-11-03 用户口径翻案：熊市不能完全空仓，改「超跌博 β 反弹、弹了就跑」（与 PC `_phase_core.gate_of` 一致）。
        // 依据 `_bear_rebound_bt`：深跌超跌(5日跌≥8%且pos60≤20) 峰值口径正确率94.2%/收盘5日+3.44%/胜58.5%，
        // 远优于熊市追动量(20日−7.6%/胜16.7%)。小仓(capScale 0.30)+只买超跌票+弹了就跑。
        if (kc == "下") {
            return Gate(true, m, "超跌反弹", 0.30,
                "科创50空头：不追趋势，只博超跌β反弹（弹了就跑）")
        }
        if (regime == "跌透") return Gate(true, m, "超跌反弹", 0.30, "大盘跌透：超跌博反弹，小仓弹了就跑")
        if (regime == "强势" && kc == "上") {
            return Gate(true, m, "进攻", 1.0, "大盘强势+科创上行：可满仓位，k=2~3 分散")
        }
        if (regime == "中线") return Gate(true, m, "保守", 0.6, "中线+科创不下：六成仓位，只做强势板块内低吸")
        return Gate(true, m, "试探", 0.5, "大盘强势但科创纠缠：半仓，不追高")
    }

    // ════════════════════════════════════════════════════════
    //  主力阶段（`_main_force.detect`）
    // ════════════════════════════════════════════════════════

    const val STAGE_BUILD = "BUILD"
    const val STAGE_PULL = "PULL"
    const val STAGE_WASH = "WASH"
    const val STAGE_DUMP = "DUMP"
    const val STAGE_NONE = "NONE"

    fun evalStage(bars: List<Bar>): Stage {
        if (bars.size < 25) {
            return Stage(STAGE_NONE, 0.0, listOf("K线不足25根"), 0.0, 0.0, 1.0, 50.0, 0.5)
        }
        val cl = closes(bars)
        val c0 = cl.last()
        val c5 = chg(cl, 5)
        val c20 = chg(cl, 20)
        val ma5 = ma(cl, 5) ?: c0
        val ma10 = ma(cl, 10) ?: c0
        val ma20 = ma(cl, 20) ?: c0
        val maBull = ma5 > ma10 && ma10 > ma20 && ma20 > 0 && c0 > ma20
        val vr = volRatio5To20(bars)
        val shrink = vr < 0.85
        val expand = vr > 1.3
        val rsi = rsi6(cl)
        val boll = bollPos(cl)

        val n = bars.size
        var nYang = 0
        for (i in n - 5 until n) if (i >= 0 && bars[i].close >= bars[i].open) nYang++
        val nYin = 5 - nYang
        var upShadow = 0
        var dnShadow = 0
        for (i in n - 3 until n) {
            if (i < 0) continue
            val b = bars[i]
            val body = abs(b.close - b.open)
            if (b.high - max(b.open, b.close) > body + 1e-9) upShadow++
            if (min(b.open, b.close) - b.low > body + 1e-9) dnShadow++
        }
        val v20 = if (n >= 20) {
            var s = 0.0
            for (i in n - 20 until n) s += bars[i].volume
            s / 20.0
        } else 0.0
        val chg1 = if (n >= 2 && bars[n - 2].close > 0) {
            (c0 / bars[n - 2].close - 1.0) * 100.0
        } else 0.0
        val climax = v20 > 0 && bars.last().volume > 1.8 * v20 && abs(chg1) < 1.0
        val slowDump = nYin >= 4 && vr > 1.5 && c5 < -2.0
        val holdMa20 = c0 >= ma20 * 0.97

        var stage = STAGE_NONE
        var conf = 0.0
        val reasons = ArrayList<String>()

        if (climax && upShadow >= 2) {
            stage = STAGE_DUMP; conf = 0.80
            reasons.add("放量滞涨(Volume Climax)")
            reasons.add("连续上影线(冲高回落)")
            if (rsi > 65) reasons.add("RSI超买(${rsi.toInt()})")
        } else if (slowDump) {
            stage = STAGE_DUMP; conf = 0.72
            reasons.add("缓跌放量立马撤(祖训11)")
            reasons.add("5日${fmt1(c5)}%")
        } else if (expand && nYin >= 3 && c5 < -3.0) {
            stage = STAGE_DUMP; conf = 0.70
            reasons.add("放量下跌+阴线≥3")
            reasons.add("5日${fmt1(c5)}%")
        } else if (maBull && nYang >= 3 && !shrink && c5 > 3.0) {
            stage = STAGE_PULL; conf = 0.70
            reasons.add("均线多头排列")
            reasons.add("5日阳线≥3")
            if (c5 > 15) {
                reasons.add("短期涨幅过大(追高风险)")
                conf -= 0.15
            }
        } else if (shrink && dnShadow >= 2 && rsi >= 30 && rsi <= 52 && boll < 0.45 && holdMa20) {
            stage = STAGE_WASH; conf = 0.75
            reasons.add("缩量(5日量/20日量=${fmt2(vr)})")
            reasons.add("连续下影线(承接)")
            reasons.add("未破MA20")
        } else if (shrink && rsi >= 28 && rsi <= 55 && boll < 0.5 && c20 < 8.0) {
            stage = STAGE_BUILD; conf = 0.60
            reasons.add("量缩价稳")
            reasons.add("布林下轨区(${fmt2(boll)})")
        }

        return Stage(
            stage = stage,
            conf = round(min(1.0, max(0.0, conf)), 2),
            reasons = reasons,
            chg5 = round(c5, 2),
            chg20 = round(c20, 2),
            volRatio = round(vr, 2),
            rsi = round(rsi, 1),
            bollPos = round(boll, 2)
        )
    }

    // ════════════════════════════════════════════════════════
    //  经验因子（`_phase_factors`）
    // ════════════════════════════════════════════════════════

    private val STAGE_DELTA = mapOf(
        STAGE_BUILD to 5.0, STAGE_PULL to 0.0, STAGE_WASH to 9.0, STAGE_DUMP to -8.0
    )
    private const val HARD_DUMP_CHG20 = 20.0
    private const val HARD_DUMP_CONF = 0.8

    private val CONTROL_DELTA = mapOf(
        "游资主导" to 6.0,
        "高控盘" to 4.0,
        "多主力博弈" to -5.0,
        "机构票" to -2.0
    )

    /**
     * 筹码获利盘比例（近似 `_chip_dist.compute(snaps[-120:]).profit_ratio`）。
     *
     * PC 用真实成本分布；APK 无逐笔/成本分布表，沿用 `ControlIdentifyNode` 的
     * 近似法：近 120 日「收盘低于现价」的占比。两者中位数接近，但极值会偏，
     * 故只在 ±3 分区间内使用（见 `chip_factor` 的阈值）。
     */
    fun chipProfit(bars: List<Bar>): Double {
        if (bars.isEmpty()) return 0.5
        val cur = bars.last().close
        if (cur <= 0) return 0.5
        val win = if (bars.size >= 120) bars.subList(bars.size - 120, bars.size) else bars
        var cnt = 0
        for (b in win) if (b.close < cur) cnt++
        return cnt.toDouble() / win.size
    }

    /** 控盘类型（对应 `_phase_factors.control_factor`） */
    fun controlFactor(bars: List<Bar>, marketCapYi: Double?): Ctrl {
        if (bars.size < 60) return Ctrl("中性", 0.0, "ctl:短")
        val seg = bars.subList(bars.size - 60, bars.size)
        val cl = closes(seg)
        val cur = cl.last()
        if (cur <= 0) return Ctrl("中性", 0.0, "ctl:价")

        val turns = seg.map { it.turnover }.filter { it > 0 }
        val avgTurn = if (turns.isEmpty()) 0.0 else turns.average()

        val tail20 = bars.subList(bars.size - 20, bars.size)
        val lo = tail20.minOf { it.low }
        val hi = tail20.maxOf { it.high }
        val amp = if (cur > 0) (hi - lo) / cur * 100.0 else 0.0

        var upLim = 0
        for (i in 1 until cl.size) {
            if (cl[i - 1] > 0 && (cl[i] / cl[i - 1] - 1.0) * 100.0 >= 9.5) upLim++
        }
        var obv = 0.0
        var obvFirst = 0.0
        var obvLast = 0.0
        for (i in seg.indices) {
            val up = if (i == 0) true else cl[i] >= cl[i - 1]
            obv += if (up) seg[i].volume else -seg[i].volume
            if (i == 0) obvFirst = obv
            if (i == seg.size - 1) obvLast = obv
        }
        val obvSlope = (obvLast - obvFirst) / (abs(obvFirst) + 1e-9)

        val mv = marketCapYi
        if (mv != null && mv >= 1000.0) {
            return Ctrl("机构票", CONTROL_DELTA.getValue("机构票"),
                "ctl:机构票(${mv.toInt()}亿)")
        }
        if (upLim >= 2 || (amp >= 12.0 && avgTurn >= 5.0)) {
            return Ctrl("游资主导", CONTROL_DELTA.getValue("游资主导"),
                "ctl:游资(涨停$upLim/振幅${amp.toInt()}%)")
        }
        if (amp >= 15.0 && avgTurn >= 8.0) {
            return Ctrl("多主力博弈", CONTROL_DELTA.getValue("多主力博弈"),
                "ctl:博弈(换手${fmt1(avgTurn)})")
        }
        var ctrl = 0
        if (avgTurn > 0 && avgTurn < 2.5) ctrl++
        if (amp > 0 && amp < 10.0) ctrl++
        if (obvSlope > 0) ctrl++
        if (ctrl >= 3) {
            val small = mv != null && mv < 150.0
            return Ctrl("高控盘", CONTROL_DELTA.getValue("高控盘"),
                "ctl:高控盘($ctrl${if (small) ",小盘" else ""})")
        }
        return Ctrl("中性", 0.0, "ctl:中性")
    }

    /** 振幅体制（对应 `_phase_factors.amp_factor`） */
    fun ampFactor(bars: List<Bar>): Pair<Double, String> {
        if (bars.size < 6) return 0.0 to "amp:短"
        val a = amp20(bars)
        return when {
            a >= 2.0 && a <= 6.0 -> 2.0 to "amp:${fmt2(a)}%"
            a < 2.0 -> -2.0 to "amp:死股${fmt2(a)}%"
            a > 9.0 -> -1.0 to "amp:过宽${fmt2(a)}%"
            else -> 0.0 to "amp:${fmt2(a)}%"
        }
    }

    /** 右侧动量/趋势（对应 `_phase_factors.trend_factor`，2026-11-02 补入） */
    fun trendFactor(bars: List<Bar>): Pair<Double, String> {
        val cl = closes(bars)
        if (cl.size < 60) return 0.0 to "trd:短"
        val c = cl.last()
        if (c <= 0) return 0.0 to "trd:价"
        val m5 = ma(cl, 5) ?: c
        val m10 = ma(cl, 10) ?: c
        val m20 = ma(cl, 20) ?: c
        var d = 0.0
        val bull = c > m5 && m5 > m10 && m10 > m20
        if (bull) d += 4.0
        else if (c > m20) d += 2.0
        val seg = if (cl.size >= 60) cl.subList(cl.size - 60, cl.size) else cl
        val hi = seg.maxOrNull() ?: c
        val dist = if (hi > 0) (c / hi - 1.0) * 100.0 else -50.0
        if (dist >= -3.0) d += 2.0
        val c20 = chg(cl, 20)
        if (c20 >= 8.0) d += 2.0
        val vr = volRatio5To20(bars)
        if (vr >= 1.3 && chg(cl, 5) > 0) d += 2.0
        return d to "trd:多头${if (bull) 1 else 0}/新高${fmt1(dist)}%/20日${fmt1(c20)}%"
    }

    /** 超跌反弹（对应 `_phase_factors.bounce_factor`，2026-11-02 补入） */
    fun bounceFactor(bars: List<Bar>): Pair<Double, String> {
        val cl = closes(bars)
        if (cl.size < 25) return 0.0 to "bnc:短"
        val c = cl.last()
        if (c <= 0) return 0.0 to "bnc:价"
        val win = if (cl.size >= 60) cl.subList(cl.size - 60, cl.size) else cl
        val lo = win.minOrNull() ?: c
        val hi = win.maxOrNull() ?: c
        val pos60 = if (hi > lo) (c - lo) / (hi - lo) * 100.0 else 50.0
        if (pos60 > 25.0) return 0.0 to "bnc:高位${pos60.toInt()}%"
        var d = if (pos60 <= 20.0) 2.0 else 0.0
        if (pos60 <= 10.0) d += 1.0
        val n = cl.size
        val lows = bars.map { it.low }
        var down3 = false
        var j = n - 4
        val jMin = maxOf(n - 12, 2)
        while (j >= jMin && !down3) {
            if (cl[j] < cl[j - 1] && cl[j - 1] < cl[j - 2]) down3 = true
            j--
        }
        val rising = lows[n - 1] > lows[n - 2] && lows[n - 2] > lows[n - 3]
        val seg3 = lows.subList(n - 3, n)
        val segPrev = lows.subList(maxOf(n - 13, 0), n - 3)
        val noNew = (seg3.minOrNull() ?: Double.MAX_VALUE) >
                (segPrev.minOrNull() ?: Double.MAX_VALUE)
        if (down3 && rising && noNew) d += 4.0
        if (chg(cl, 5) <= -5.0 && chg(cl, 1) > 0) d += 2.0
        return d to "bnc:位置${pos60.toInt()}%/${if (d > 0) "+" else ""}${d.toInt()}"
    }

    /** 死猫跳（下跌中继）：连跌 8~9 天后弱反弹（≤1.5%），对应 `_dead_cat.current_state`。 */
    fun deadCat(bars: List<Bar>): Boolean {
        if (bars.size < 30) return false
        val n = bars.size
        val start = maxOf(9, n - 16)
        for (i in n - 1 downTo start) {
            var down9 = true
            for (j in i - 8..i) if (bars[j].close >= bars[j - 1].close) { down9 = false; break }
            if (!down9) {
                var down8 = true
                for (j in i - 8 until i) if (bars[j].close >= bars[j - 1].close) { down8 = false; break }
                if (!down8) continue
                var avg20 = 0.0
                for (k in i - 20 until i) avg20 += bars[k].volume
                avg20 /= 20.0
                if (avg20 <= 0 || bars[i].volume >= 0.7 * avg20) continue
            }
            var rebI = -1
            for (j in i + 1 until minOf(i + 11, n)) {
                if (bars[j].close > bars[j - 1].close) { rebI = j; break }
            }
            if (rebI < 0) continue
            val gain = (bars[rebI].close - bars[rebI - 1].close) / bars[rebI - 1].close
            if (!(gain > 0 && gain <= 0.015)) continue
            if (n - 1 - rebI > 5) continue
            return true
        }
        return false
    }

    /** 量价加权（对应 `_phase_factors.vp_factor`，2026-11-02 补入）：无量/缩量 + 死猫跳。 */
    fun vpFactor(bars: List<Bar>): Pair<Double, String> {
        if (bars.size < 30) return 0.0 to "vp:短"
        if (bars.last().close <= 0) return 0.0 to "vp:价"
        var d = 0.0
        val tags = ArrayList<String>()
        var prev5 = 0.0
        for (k in bars.size - 6 until bars.size - 1) prev5 += bars[k].volume
        if (prev5 > 0) {
            val vr = bars.last().volume / (prev5 / 5.0)
            if (vr < 0.5) { d -= 4.0; tags.add("无量${fmt2(vr)}") }
            else if (vr < 0.8) { d -= 2.0; tags.add("缩量${fmt2(vr)}") }
        }
        if (deadCat(bars)) { d -= 8.0; tags.add("死猫跳") }
        return d to "vp:" + (if (tags.isEmpty()) "正常" else tags.joinToString("|"))
    }

    /** 摆动低点索引（对应 `_phase_core._swing_lows`） */
    fun swingLows(lows: List<Double>, left: Int = 5, right: Int = 2): List<Int> {
        val out = ArrayList<Int>()
        val n = lows.size
        for (i in left until n - right) {
            var isMin = true
            for (j in i - left..i + right) if (lows[j] < lows[i]) { isMin = false; break }
            if (isMin) out.add(i)
        }
        return out
    }

    /** 上升通道破位（对应 `_phase_core._channel_state`）：返回 (inUpChannel, broken) */
    fun channelState(bars: List<Bar>, idx: Int, win: Int = 120): Pair<Boolean?, Boolean?> {
        if (idx < win || idx >= bars.size) return null to null
        val lows = ArrayList<Double>(win + 1)
        for (i in idx - win..idx) lows.add(bars[i].low)
        val cl = bars[idx].close
        if (cl <= 0) return null to null
        val sl = swingLows(lows)
        if (sl.size < 2) return null to null
        val i1 = sl[sl.size - 2]
        val i2 = sl[sl.size - 1]
        if (i2 - i1 < 5) return null to null
        val y1 = lows[i1]
        val y2 = lows[i2]
        val slope = (y2 - y1) / (i2 - i1).toDouble()
        if (slope <= 0) return false to false
        val lowerNow = y2 + slope * ((win - 1) - i2)
        return true to (cl < lowerNow)
    }

    /** 日线织布机（对应 `_phase_core._weave`）：近 win 日振幅小 + 方向频繁反转 */
    fun weave(bars: List<Bar>, idx: Int, win: Int = 10, ampMax: Double = 0.025,
              revRatio: Double = 0.5): Boolean? {
        if (idx < win || idx >= bars.size) return null
        var ampSum = 0.0
        var rev = 0
        var prev: Int? = null
        var cnt = 0
        for (i in idx - win + 1..idx) {
            val b = bars[i]
            if (b.low <= 0) return null
            ampSum += (b.high - b.low) / b.low
            val d = if (b.close >= b.open) 1 else -1
            if (prev != null && d != prev) rev++
            prev = d
            cnt++
        }
        if (cnt == 0) return null
        return (ampSum / cnt < ampMax) && (rev >= win * revRatio)
    }

    /**
     * 经验因子合成（对应 `_phase_factors.exp_factors`）。
     *
     * @param off 关掉的因子集合（mf / ctl / chip / amp / trd / bnc），用于对照回测
     * @param marketCapYi 总市值（亿），决定「机构票 / 小盘高控盘」
     */
    fun expFactors(
        bars: List<Bar>,
        off: Set<String> = emptySet(),
        marketCapYi: Double? = null,
        stageHint: Stage? = null,
        profitHint: Double? = null,
        /** 周期门控（对应 `_phase_factors.exp_factors` 2026-11-02）：trd 全周期关、bnc 仅短线 */
        period: String? = null
    ): Exp {
        // 周期门控：trd(右侧/个股动量) 短中长 20/60日全负 → 默认关；bnc(超跌反弹) 仅短线。
        val offSet = off.toMutableSet()
        if (period == "short" || period == "mid" || period == "long") {
            offSet.add("trd")
            if (period != "short") offSet.add("bnc")
        }
        val parts = LinkedHashMap<String, Double>()
        val tags = ArrayList<String>()
        var total = 0.0
        var hard = false

        if ("mf" !in offSet) {
            val st = stageHint ?: evalStage(bars)
            var d = STAGE_DELTA[st.stage] ?: 0.0
            if (st.stage == STAGE_PULL && st.conf >= 0.8 && st.volRatio >= 1.5) d -= 3.0
            hard = hard || (st.stage == STAGE_DUMP && st.chg20 >= HARD_DUMP_CHG20 &&
                st.conf >= HARD_DUMP_CONF && st.volRatio >= 1.2)
            parts["mf"] = d
            tags.add("mf:${st.stage}/${fmt2(st.conf)}")
            total += d
        }
        if ("ctl" !in offSet) {
            val c = controlFactor(bars, marketCapYi)
            parts["ctl"] = c.delta
            tags.add(c.reason)
            total += c.delta
        }
        if ("chip" !in offSet) {
            val p = profitHint ?: chipProfit(bars)
            val d = when {
                p >= 0.80 -> 3.0
                p <= 0.20 -> -2.0
                else -> 0.0
            }
            parts["chip"] = d
            tags.add(if (p >= 0.80) "chip:获利${(p * 100).toInt()}%"
                     else if (p <= 0.20) "chip:套牢${((1 - p) * 100).toInt()}%"
                     else "chip:${(p * 100).toInt()}%")
            total += d
        }
        if ("amp" !in offSet) {
            val (d, tag) = ampFactor(bars)
            parts["amp"] = d
            tags.add(tag)
            total += d
        }
        if ("trd" !in offSet) {
            val (d, tag) = trendFactor(bars)
            parts["trd"] = d
            tags.add(tag)
            total += d
        }
        if ("bnc" !in offSet) {
            val (d, tag) = bounceFactor(bars)
            parts["bnc"] = d
            tags.add(tag)
            total += d
        }
        if ("vp" !in offSet) {
            val (d, tag) = vpFactor(bars)
            parts["vp"] = d
            tags.add(tag)
            total += d
        }
        return Exp(round(total, 3), hard, tags, parts)
    }

    // ════════════════════════════════════════════════════════
    //  板块层（`_sector_launch`）
    // ════════════════════════════════════════════════════════

    const val LEADER_MOM = 8.0
    const val EXCESS = 3.0
    const val MIN_MEMBERS = 5
    const val LEADER_FRAC = 0.15
    const val MIN_LEADER = 2
    const val W_MOM = 20
    const val COEF_LO = 0.90
    const val COEF_HI = 1.12

    /** 板块成员（close 按日期升序、尾部对齐） */
    data class Member(val code: String, val name: String, val close: List<Double>)

    /**
     * 板块启动判定（对应 `_sector_launch.judge`，口径必须一致）。
     *
     * 领涨龙头组 = 板块内 20 日涨幅 Top 15%（最少 2 只）；
     * 启动 = 龙头组 20 日均涨幅 ≥ +8% 且 板块等权 20 日涨幅 − 基准 ≥ +3pp。
     */
    fun judgeLaunch(members: List<Member>, benchCloses: List<Double>): Launch? {
        if (members.isEmpty() || benchCloses.size <= W_MOM) return null
        val moms = ArrayList<Double>()
        val valid = ArrayList<Member>()
        for (m in members) {
            if (m.close.size < W_MOM + 2) continue
            val c = m.close.lastOrNull() ?: 0.0
            if (c <= 0) continue
            moms.add(chgOf(m.close))
            valid.add(m)
        }
        val n = moms.size
        if (n < MIN_MEMBERS) return null

        val order = moms.indices.sortedByDescending { moms[it] }
        val nl = max(MIN_LEADER, Math.round(n * LEADER_FRAC.toFloat()).toInt())
        var leadSum = 0.0
        for (i in 0 until nl) leadSum += moms[order[i]]
        val leadMom = leadSum / nl
        val grpMom = moms.average()
        val benchMom = chgOf(benchCloses)
        val excess = grpMom - benchMom
        val launched = leadMom >= LEADER_MOM && excess >= EXCESS
        val s1 = tanh((leadMom - LEADER_MOM * 0.5) / (LEADER_MOM * 1.5))
        val s2 = tanh((excess - EXCESS * 0.5) / (EXCESS * 1.5))
        val score = (0.5 + 0.25 * s1 + 0.25 * s2).coerceIn(0.0, 1.0)
        return Launch(
            leaderMom = round(leadMom, 2),
            groupMom = round(grpMom, 2),
            benchMom = round(benchMom, 2),
            excess = round(excess, 2),
            launched = launched,
            score = round(score, 4),
            nMembers = n,
            leaderCodes = (0 until nl).map { valid[order[it]].code }
        )
    }

    /** 近 20 日涨幅（%），close 比值口径（对应 `_sector_launch._chg`） */
    private fun chgOf(cl: List<Double>): Double {
        if (cl.size <= W_MOM) return 0.0
        val a = cl[cl.size - 1 - W_MOM]
        val b = cl.last()
        if (a <= 0 || b <= 0) return 0.0
        return (b / a - 1.0) * 100.0
    }

    /**
     * 板块排序系数（对应 `_sector_launch.board_coef`，0.90~1.12）。
     *
     * @param sign +1 = 启动加分（**默认、也是 PC 主链唯一方向**）；−1 仅用于回测对照
     */
    fun boardCoef(
        launch: Launch?,
        relRank: Double? = null,
        gspState: String? = null,
        wLaunch: Double = 1.0,
        wRank: Double = 1.0,
        sign: Double = 1.0
    ): Double {
        var c = 1.0
        if (launch != null && wLaunch != 0.0) {
            val dev = (launch.score - 0.5) * sign
            c *= 1.0 + wLaunch * dev * 0.16
            if (launch.launched) c *= 1.0 + 0.02 * wLaunch * sign
        }
        if (relRank != null && wRank != 0.0) {
            c *= 1.0 + wRank * (relRank - 0.5) * 0.10
        }
        if (!gspState.isNullOrBlank()) {
            c *= when (gspState) {
                "共振" -> 1.04
                "萌芽" -> 1.02
                "分化" -> 0.98
                "衰竭" -> 0.96
                else -> 1.0
            }
        }
        return c.coerceIn(COEF_LO, COEF_HI)
    }

    /**
     * 板块横向强度（对应 `_gsp_diffusion._finalize` 的 relScore）。
     *
     * PC: relScore = breadth × min(tau/3, 1) × (1 − 0.5·leadShare) × (trendUp ? 1 : 0.7)
     *
     * ⚠️ 近似点：Kotlin 的 `GspEngine.classifyDiffusion` 只回扩散类型、不回 leadShare，
     * 这里按「恶性扩散 → leadShare 取 0.5，其余取 0.2」回代，落在 PC 的 0.75~1.0 折价区间内。
     */
    fun relScore(breadth: Double, tau: Double, diffusion: String?, anchorTrendUp: Boolean): Double {
        // Kotlin 侧 diffusion 是枚举名（MALIGNANT/BENIGN/CHAOTIC），PC 侧是中文（恶性孤龙/良性扩散/混沌）
        val malignant = diffusion != null &&
            (diffusion.contains("MALIGNANT", true) || diffusion.contains("恶性"))
        val leadShare = if (malignant) 0.5 else 0.2
        val rel = breadth * min(tau / 3.0, 1.0) * (1.0 - 0.5 * leadShare)
        return round(if (anchorTrendUp) rel else rel * 0.7, 4)
    }

    // ════════════════════════════════════════════════════════
    //  小工具
    // ════════════════════════════════════════════════════════

    fun round(x: Double, n: Int): Double {
        if (x.isNaN() || x.isInfinite()) return 0.0
        val f = Math.pow(10.0, n.toDouble())
        return Math.round(x * f) / f
    }

    fun fmt1(x: Double): String = String.format(java.util.Locale.US, "%.1f", x)
    fun fmt2(x: Double): String = String.format(java.util.Locale.US, "%.2f", x)
}
