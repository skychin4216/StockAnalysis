package com.chin.stockanalysis.strategy.trade

/**
 * 交易日均价(VWAP代理)预测 + 均价上下做T + 量化V/倒V 收割。
 *
 * 与 PC 端 smalltools/_t_avg_pred.py 同口径（算法单一事实源在 PC，APK 端镜像实现）。
 *
 * 核心：
 *  1) 日均价预测：用历史(T-1)数据估计当日均价 = (H+L+2C)/4 的代理。
 *     - bias = typAvg/open - 1 的近 N 日均值±std（无未来函数）
 *     - beta = 个股日收益 对 上证日收益的回归斜率
 *     - 开盘前：predAvg = 昨收*(1+bias)；开盘后：predAvg = open*(1+bias) + beta*大盘实时涨跌(阻尼)
 *     - 盘中实时 tick：用 部分典型价 与 基准预测 按时间进度加权混合
 *  2) 均价上下做T：current < predAvg - buffer → 买；> predAvg + buffer → 卖
 *  3) 量化V/倒V 收割：量比放大 + 价位处当日区间上下沿 →
 *     大V(放量冲高)=顺势高抛收割量化；倒V(放量杀跌)=顺势低吸承接量化
 *  4) 散户情绪：涨跌家数比 + 量能温度 → 反向微调
 *
 * 数据来源：调用方传入 List<Bar>（个股历史K线）与 上证日收益序列（算 beta）。
 * 实时 tick（current/high/low/volume/time）由 UI 从行情源取得后传入。
 */
object DayAvgPredictor {
    const val COST_PCT = 0.30
    const val BUFFER_EXTRA = 0.15
    const val LOOKBACK = 60

    data class Bar(
        val open: Double, val high: Double, val low: Double,
        val close: Double, val volume: Double, val date: String = ""
    )

    data class Params(
        val biasMean: Double, val biasStd: Double, val beta: Double,
        val avgVol: Double, val base: Double, val n: Int
    )

    data class LiveTick(
        val open: Double, val high: Double, val low: Double,
        val current: Double, val volume: Double, val time: String,
        val breadth: Double? = null   // 涨跌家数比（可选）
    )

    data class PredResult(
        val predAvg: Double, val mode: String, val biasMeanPct: Double,
        val beta: Double, val marketPullPct: Double, val conf: Double
    )

    data class TZoneResult(
        val action: String, val diffPct: Double, val predAvg: Double,
        val buffer: Double, val conf: Double, val note: String,
        val lo: Double = 0.0, val hi: Double = 0.0, val lowVol: Boolean = false
    )

    /** V2 稳定锚 + 数据驱动回归带 + 趋势 + 低波标记。 */
    data class V2Anchor(
        val anchor: Double, val lo: Double, val hi: Double,
        val regime: String, val lowVol: Boolean
    )

    const val MIN_RANGE = 0.015  // 振幅门控：预期日内波动<1.5% 纪律性不T

    /** 日内均价代理 (H+L+2C)/4 */
    fun typAvg(b: Bar): Double {
        if (b.high <= 0 || b.low <= 0 || b.close <= 0) return 0.0
        return (b.high + b.low + 2.0 * b.close) / 4.0
    }

    /** 从 snaps 末端历史估计参数（仅用历史，无未来函数）。idxRets=对齐的上证日收益。 */
    fun paramsFrom(snaps: List<Bar>, idxRets: List<Double>? = null): Params? {
        if (snaps.size < 30) return null
        val biases = ArrayList<Double>()
        val vols = ArrayList<Double>()
        val start = maxOf(1, snaps.size - LOOKBACK)
        for (i in start until snaps.size) {
            val o = snaps[i].open
            val ta = typAvg(snaps[i])
            if (o > 0 && ta > 0) biases.add(ta / o - 1.0)
            if (snaps[i].volume > 0) vols.add(snaps[i].volume)
        }
        if (biases.size < 20) return null
        val n = biases.size
        val mean = biases.sum() / n
        val variance = biases.sumOf { (it - mean) * (it - mean) } / n
        val std = Math.sqrt(variance)
        val avgVol = if (vols.isNotEmpty()) vols.sum() / vols.size else 0.0

        var beta = 0.0
        if (!idxRets.isNullOrEmpty()) {
            val sr = ArrayList<Double>()
            val ir = ArrayList<Double>()
            for (i in 1 until snaps.size) {
                val a = snaps[i - 1].close
                val b = snaps[i].close
                if (a > 0) {
                    sr.add(b / a - 1.0)
                    ir.add(idxRets.getOrNull(i - 1) ?: 0.0)
                }
            }
            val m2 = minOf(sr.size, ir.size)
            if (m2 >= 20) {
                val s = sr.takeLast(m2); val ii = ir.takeLast(m2)
                val ms = s.average(); val mi = ii.average()
                var cov = 0.0; var vv = 0.0
                for (k in s.indices) {
                    cov += (s[k] - ms) * (ii[k] - mi)
                    vv += (ii[k] - mi) * (ii[k] - mi)
                }
                beta = if (vv > 1e-9) (cov / vv).coerceIn(-2.0, 3.0) else 0.0
            }
        }
        val base = snaps.last().close
        return Params(mean, std, beta, avgVol, base, n)
    }

    /** 交易日进度 0~1（9:30-11:30 + 13:00-15:00）。 */
    fun dayFrac(timeStr: String): Double {
        if (timeStr.isEmpty() || !timeStr.contains(":")) return 0.5
        val parts = timeStr.split(":")
        val h = parts[0].toIntOrNull() ?: return 0.5
        val m = parts.getOrNull(1)?.toIntOrNull() ?: 0
        if (h < 9 || (h == 9 && m < 30) || h > 15) return 0.0
        val elapsed = if (h < 11 || (h == 11 && m <= 30)) {
            ((h - 9) * 60 + (m - 30)).toDouble()
        } else if (h < 13) {
            120.0
        } else {
            120.0 + (h - 13) * 60 + m
        }
        return elapsed / 240.0
    }

    /** 预测当日均价。openPrice=null→开盘前(用 base 锚定)。 */
    fun predictDayAvg(
        params: Params, openPrice: Double? = null, marketChg: Double = 0.0,
        live: LiveTick? = null
    ): PredResult? {
        val anchor = if (openPrice != null && openPrice > 0) openPrice else params.base
        if (anchor <= 0) return null
        var pred = anchor * (1.0 + params.biasMean)
        val pull = params.beta * (marketChg / 100.0) * 0.5
        pred *= (1.0 + pull)
        var mode = if (openPrice == null) "开盘前" else "开盘后"
        var conf = (1.0 - params.biasStd * 4.0).coerceIn(0.1, 0.95)
        if (live != null && live.current > 0) {
            val frac = dayFrac(live.time)
            val h = live.high; val l = live.low; val c = live.current
            if (h > 0 && l > 0 && c > 0) {
                val obs = (h + l + 2.0 * c) / 4.0
                val w = minOf(0.75, frac * 1.2)
                pred = pred * (1.0 - w) + obs * w
                mode = String.format("盘中(实时混合 w=%.2f)", w)
                conf = maxOf(conf, minOf(0.95, 0.4 + frac * 0.6))
            }
        }
        return PredResult(
            predAvg = pred, mode = mode,
            biasMeanPct = params.biasMean * 100, beta = params.beta,
            marketPullPct = pull * 100, conf = conf
        )
    }

    /** 量比：当日累计量 / (历史日均量 × 时段进度)。 */
    fun volRatio(volCum: Double, avgVol: Double, timeStr: String): Double {
        if (volCum <= 0 || avgVol <= 0) return 1.0
        val frac = dayFrac(timeStr)
        if (frac <= 0.02) return 1.0
        return volCum / (avgVol * frac)
    }

    /** 量化V/倒V 检测。返回 (sig, strength)，sig∈{BIG_V, INVERTED_V, NONE}。 */
    fun quantSignal(
        open: Double, high: Double, low: Double, current: Double, volRatio: Double
    ): Pair<String, Double> {
        if (volRatio < 1.3 || open <= 0 || high <= 0 || low <= 0 || current <= 0) return "NONE" to 0.0
        val up = (current - open) / open
        val rng = (high - low).coerceAtLeast(1e-9)
        val pos = (current - low) / rng
        val strength = ((volRatio - 1.3) / 1.5).coerceIn(0.0, 1.0)
        if (up > 0.0005 && pos > 0.6) return "BIG_V" to strength
        if (up < -0.0005 && pos < 0.4) return "INVERTED_V" to strength
        return "NONE" to 0.0
    }

    /** 散户情绪分(-1恐慌~+1狂热)；散户典型反向，狂热降买信心/升卖信心。 */
    fun retailSentiment(marketChg: Double = 0.0, volRatio: Double = 1.0, breadth: Double? = null): Double {
        var s = 0.0
        s += when {
            marketChg >= 1.5 -> 0.5
            marketChg >= 0.5 -> 0.25
            marketChg <= -1.5 -> -0.5
            marketChg <= -0.5 -> -0.25
            else -> 0.0
        }
        s += when {
            volRatio >= 2.0 -> 0.3
            volRatio <= 0.6 -> -0.2
            else -> 0.0
        }
        if (breadth != null) {
            s += when {
                breadth >= 2.0 -> 0.3
                breadth <= 0.5 -> -0.3
                else -> 0.0
            }
        }
        return s.coerceIn(-1.0, 1.0)
    }

    /** 做T 决策：均价上下 + 量化调制 + 散户情绪。action∈{BUY, SELL, HOLD}。 */
    fun tZone(
        predAvg: Double, current: Double, quant: String = "NONE", quantStr: Double = 0.0,
        senti: Double = 0.0, cost: Double = COST_PCT
    ): TZoneResult {
        val buf = cost + BUFFER_EXTRA
        val diff = if (predAvg > 0) (current - predAvg) / predAvg * 100 else 0.0
        val base = when {
            diff > buf -> "SELL"
            diff < -buf -> "BUY"
            else -> "HOLD"
        }
        var conf = 0.5
        val notes = ArrayList<String>()
        when (base) {
            "SELL" -> {
                notes.add("现价高于预测均价%+0.2f%%→高抛".format(diff))
                conf = 0.55
                if (quant == "BIG_V") { conf += 0.25 * quantStr; notes.add("量化拉升(大V)→顺势收割量化") }
                else if (quant == "INVERTED_V") { conf -= 0.15; notes.add("量化砸盘中→高抛需谨慎") }
            }
            "BUY" -> {
                notes.add("现价低于预测均价%+0.2f%%→低吸".format(diff))
                conf = 0.55
                if (quant == "INVERTED_V") { conf += 0.25 * quantStr; notes.add("量化砸盘(倒V)→顺势承接量化") }
                else if (quant == "BIG_V") { conf -= 0.15; notes.add("量化拉升中→低吸需谨慎") }
            }
            else -> { notes.add("价在均价±缓冲内→观望"); conf = 0.3 }
        }
        if (senti >= 0.5 && base == "BUY") { conf -= 0.12; notes.add("散户狂热→降低吸信心(反向)") }
        if (senti >= 0.5 && base == "SELL") { conf += 0.10; notes.add("散户狂热→升高抛信心(顺势出)") }
        if (senti <= -0.5 && base == "SELL") { conf -= 0.12; notes.add("散户恐慌→降高抛信心(反向)") }
        if (senti <= -0.5 && base == "BUY") { conf += 0.10; notes.add("散户恐慌→升低吸信心(逆向吸)") }
        conf = conf.coerceIn(0.1, 0.97)
        return TZoneResult(base, diff, predAvg, buf, conf, notes.joinToString("；"))
    }

    /**
     * V2：稳定锚 = 昨日VWAP(典型均价) 平移半个跳空 + 大盘实时拉动；
     * band = 近期日均振幅35%×anchor（日内相对均价偏移的典型幅度，非点预测）。
     * 返回 Triple(anchor, band, regime)。精确点预测日均价在数学上不可达(±0.5%命中率仅~25%)，
     * 故改用稳定锚+带+趋势门控，做T 成败取决于"锚是否在区间内"与"趋势门控"，而非点精度。
     */
    /** 近 LOOKBACK 日 价格相对当日 typAvg 的最大上下偏离分布 → (muU,sdU,muD,sdD)。 */
    fun excursionStats(snaps: List<Bar>, t: Int): Quad {
        val ups = ArrayList<Double>(); val downs = ArrayList<Double>()
        for (i in maxOf(1, t - LOOKBACK) until t) {
            val ta = typAvg(snaps[i])
            if (ta <= 0) continue
            val hh = snaps[i].high; val ll = snaps[i].low
            if (hh <= 0 || ll <= 0) continue
            ups.add((hh - ta) / ta); downs.add((ta - ll) / ta)
        }
        if (ups.size < 10) return Quad(0.02, 0.01, 0.02, 0.01)
        val muU = ups.sum() / ups.size
        val sdU = kotlin.math.sqrt(ups.sumOf { (it - muU) * (it - muU) } / ups.size)
        val muD = downs.sum() / downs.size
        val sdD = kotlin.math.sqrt(downs.sumOf { (it - muD) * (it - muD) } / downs.size)
        return Quad(muU, sdU, muD, sdD)
    }

    data class Quad(val muU: Double, val sdU: Double, val muD: Double, val sdD: Double)

    /**
     * V2：稳定锚(昨日VWAP+半跳空+大盘阻尼) + 数据驱动回归带(lo,hi) + 趋势 + 低波标记。
     * 回归带 = 锚 × (历史 price−VWAP 偏离的 均值+k·std)；k 越大触发越少但越极端(回归概率越高)。
     * OU 式均值回归：偏离越极端、回归概率越高。
     */
    fun avgAnchorV2(
        snaps: List<Bar>, t: Int, marketChg: Double = 0.0, idxRets: List<Double>? = null, k: Double = 0.6,
        live: Double = 0.0
    ): V2Anchor {
        if (t < 1 || t >= snaps.size) return V2Anchor(0.0, 0.0, 0.0, "RANGING", true)
        val pv = typAvg(snaps[t - 1])
        if (pv <= 0) return V2Anchor(0.0, 0.0, 0.0, "RANGING", true)
        val o = snaps[t].open
        val pc = snaps[t - 1].close
        val gap = if (pc > 0) o / pc - 1.0 else 0.0
        var anchor = pv * (1.0 + 0.5 * gap)
        val params = paramsFrom(snaps.subList(0, t), idxRets)
        val beta = params?.beta ?: 0.0
        anchor *= (1.0 + beta * (marketChg / 100.0) * 0.5)
        // 2026-10-15：有实时价时以实时价为锚（低吸在均价下方/高抛在上方），避免末收脱节导致带悬浮
        if (live > 0) anchor = live
        val (muU, sdU, muD, sdD) = excursionStats(snaps, t)
        val upExc = maxOf(0.005, minOf(0.08, muU + k * sdU))
        val dnExc = maxOf(0.005, minOf(0.08, muD + k * sdD))
        val lo = anchor * (1.0 - dnExc)
        val hi = anchor * (1.0 + upExc)
        val lowVol = (muU + muD) < MIN_RANGE
        return V2Anchor(anchor, lo, hi, regimeOf(snaps, t), lowVol)
    }

    /** 趋势/区间判定：近 window 日收益极端 + 今日跳空方向。 */
    fun regimeOf(snaps: List<Bar>, t: Int, window: Int = 20): String {
        if (t < window + 1) return "RANGING"
        val closes = (t - window until t).map { snaps[it].close }
        if (closes.any { it <= 0 }) return "RANGING"
        val ret = closes.last() / closes.first() - 1.0
        val gap = if (snaps[t - 1].close > 0) snaps[t].open / snaps[t - 1].close - 1.0 else 0.0
        if (ret > 0.15 && gap > -0.03) return "TREND_UP"
        if (ret < -0.15 && gap < 0.03) return "TREND_DOWN"
        return "RANGING"
    }

    /** V2 做T：数据驱动回归带 + 趋势门控 + 振幅门控。
     * lowvol(预期振幅<1.5%)=纪律性HOLD不T；RANGING=下轨买/上轨卖均值回归；
     * TREND_UP=顺趋势回踩买；TREND_DOWN=顺趋势反抽卖。 */
    fun tZoneV2(
        anchor: Double, lo: Double, hi: Double, current: Double, regime: String = "RANGING",
        quant: String = "NONE", quantStr: Double = 0.0, senti: Double = 0.0,
        cost: Double = COST_PCT, lowVol: Boolean = false
    ): TZoneResult {
        val diff = if (anchor > 0) (current - anchor) / anchor * 100 else 0.0
        var base: String
        val notes = ArrayList<String>()
        var conf: Double
        if (lowVol) {
            base = "HOLD"; notes.add("预期振幅<1.5%→纪律性不做T"); conf = 0.3
        } else if (regime == "TREND_UP") {
            base = if (current <= anchor) "BUY" else "HOLD"
            notes.add("趋势向上→顺趋势，回踩均价低吸"); conf = if (current <= anchor) 0.6 else 0.4
        } else if (regime == "TREND_DOWN") {
            base = if (current >= anchor) "SELL" else "HOLD"
            notes.add("趋势向下→顺趋势，反抽均价高抛"); conf = if (current >= anchor) 0.6 else 0.4
        } else {
            base = when {
                current < lo - cost -> "BUY"
                current > hi + cost -> "SELL"
                else -> "HOLD"
            }
            notes.add("区间震荡→均值回归：下轨买/上轨卖"); conf = 0.55
        }
        if (regime == "RANGING" && !lowVol) {
            if (base == "SELL" && quant == "BIG_V") { conf += 0.25 * quantStr; notes.add("量化拉升(大V)→顺势收割") }
            else if (base == "BUY" && quant == "INVERTED_V") { conf += 0.25 * quantStr; notes.add("量化砸盘(倒V)→顺势承接") }
            else if (base == "SELL" && quant == "INVERTED_V") { conf -= 0.15; notes.add("量化砸盘中→高抛谨慎") }
            else if (base == "BUY" && quant == "BIG_V") { conf -= 0.15; notes.add("量化拉升中→低吸谨慎") }
        }
        if (senti >= 0.5 && base == "BUY") { conf -= 0.12; notes.add("散户狂热→降吸信心") }
        if (senti >= 0.5 && base == "SELL") { conf += 0.10; notes.add("散户狂热→升高抛信心") }
        if (senti <= -0.5 && base == "SELL") { conf -= 0.12; notes.add("散户恐慌→降高抛信心") }
        if (senti <= -0.5 && base == "BUY") { conf += 0.10; notes.add("散户恐慌→升低吸信心") }
        conf = conf.coerceIn(0.1, 0.97)
        return TZoneResult(base, diff, anchor, (hi - lo) / 2.0, conf, notes.joinToString("；"), lo, hi, lowVol)
    }

    /**
     * 日内分钟序列上的回归带信号（与 PC smalltools/_t_intraday_bt.py 同口径）。
     * 假设已持有底仓可高抛低吸：
     *   FLAT 且价<lo → BUY(低吸)；LONG 且价>=anchor → SELL(回均价兑现)
     *   FLAT 且价>hi → SELL(高抛)；SHORT 且价<=anchor → BUY(回均价接回)
     * ticks：升序分钟价列表。返回 (分钟下标, 动作) 序列，供 UI 实时提示做T 点。
     */
    fun intradaySignals(
        anchor: Double, lo: Double, hi: Double, ticks: List<Double>, costPct: Double = COST_PCT
    ): List<Pair<Int, String>> {
        val out = ArrayList<Pair<Int, String>>()
        var state = 0  // 0 FLAT, 1 LONG, -1 SHORT
        for (i in ticks.indices) {
            val px = ticks[i]
            when (state) {
                0 -> when {
                    px < lo -> { state = 1; out.add(i to "BUY") }
                    px > hi -> { state = -1; out.add(i to "SELL") }
                }
                1 -> if (px >= anchor) { state = 0; out.add(i to "SELL") }
                -1 -> if (px <= anchor) { state = 0; out.add(i to "BUY") }
            }
        }
        return out
    }
}
