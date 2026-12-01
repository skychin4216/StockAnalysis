package com.chin.stockanalysis.strategy.leader

import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min

/**
 * ## 龙头战法核心（日线可实现版）
 *
 * 网络资料归纳（腾讯云《量化占比过半之后，龙头战法选股策略已经变了》、新浪财经、
 * 华安证券首板回调研究、多家游资复盘口径）后，落成可量化、可回测的一组规则：
 *
 * ### 一、什么是龙头
 * 不是涨得最多的票，而是**资金共识最强、对板块有号召力**的票：
 * 板块内最先启动、连板高度领先、封板早且扎实、放量上涨缩量回调、退潮时最后倒下。
 *
 * ### 二、识别（本文件实现的量化条件）
 * 1. 题材/板块：同板块当日涨停 ≥ 3 只（形成梯队，不单兵作战）
 * 2. 强度：板块内连板高度第一 / 涨幅前列
 * 3. 量能：量比 ≥ 1.5（活跃但不过度爆量），上涨放量、回调缩量
 * 4. 封板质量：收盘价接近当日最高（收盘位置 ≥ 0.9）
 * 5. 风险：20 日涨幅 > 60% 或 6 板以上 → 只观察不追
 *
 * ### 三、买点（日线可执行）
 * - 打板确认：首板/二板 + 板块梯队 ≥3 + 量比 ≥1.5（次日竞价高开 3~5% 小仓试，二板加仓）
 * - 首阴低吸：连板股第一根阴线，缩量（量 < 昨日 0.8）+ 不破 5 日线
 * - 回踩低吸：趋势龙头缩量回踩 5 日线（MA5>MA10>MA20）
 *
 * ### 四、卖点（纪律）
 * - 断板（昨日涨停、今日未涨停）→ 次日开盘卖
 * - 收盘跌破 MA5 → 次日开盘卖
 * - 高位放量滞涨（20 日涨幅 >40%、量比 >2、当日涨幅 <2%）→ 减仓
 * - 板块退潮（板块涨停数由 ≥3 骤降到 ≤1）→ 清仓
 *
 * ### 五、情绪周期与仓位
 * 冰点 0~1 成 / 修复 3 成 / 发酵 5~7 成 / 高潮 3 成（兑现）/ 退潮 0~1 成。
 * 核心观察：昨日涨停股今日平均涨幅（赚钱效应），为负则退潮。
 */
object LeaderCore {

    /** 主板涨停判定阈值（10% 板留 0.5% 容差） */
    const val LIMIT_PCT = 9.5

    data class Bar(
        val date: String,
        val open: Double,
        val high: Double,
        val low: Double,
        val close: Double,
        val volume: Double
    )

    data class StockStat(
        val code: String,
        val date: String,
        val close: Double,
        val pct: Double,
        val boards: Int,
        val isLimitUp: Boolean,
        val isFirstBoard: Boolean,
        val isSecondBoard: Boolean,
        val brokeBoard: Boolean,
        val volRatio: Double,
        val ma5: Double,
        val ma10: Double,
        val ma20: Double,
        val closePos: Double,
        val ret5: Double,
        val ret20: Double,
        val limitCount20: Int
    ) {
        val aboveMa5: Boolean get() = close >= ma5
        val trendUp: Boolean get() = ma5 > ma10 && ma10 > ma20
    }

    data class SectorStat(
        val name: String,
        val limitUp: Int,
        val avgPct: Double,
        val maxBoards: Int,
        val leaderCode: String,
        val leaderName: String,
        val leaderBoards: Int
    )

    data class Candidate(
        val stat: StockStat,
        val name: String,
        val sector: SectorStat?,
        val score: Double,
        val buyType: String,
        val reasons: List<String>,
        val watchOnly: Boolean,
        val badges: List<String> = emptyList()
    )

    data class Emotion(
        val stage: String,
        val position: String,
        val limitUpCount: Int,
        val maxBoards: Int,
        val yesterdayAvg: Double,
        val note: String
    )

    data class Trade(
        val code: String,
        val buyDate: String,
        val sellDate: String,
        val retPct: Double,
        val reason: String
    )

    data class BacktestResult(
        val trades: List<Trade>,
        val winRate: Double,
        val avgRet: Double,
        val medianRet: Double,
        val best: Double,
        val worst: Double,
        val cumulative: Double,
        val years: Double
    )

    /** 计算单票在最后一根 K 线上的龙头指标 */
    fun analyze(code: String, bars: List<Bar>): StockStat? {
        val n = bars.size
        if (n < 25) return null
        val i = n - 1
        val b = bars[i]
        if (b.close <= 0 || bars[i - 1].close <= 0) return null
        val pct = (b.close / bars[i - 1].close - 1.0) * 100.0

        fun pctAt(k: Int): Double =
            if (k >= 1 && bars[k - 1].close > 0) (bars[k].close / bars[k - 1].close - 1.0) * 100.0 else 0.0

        // 连板数：从今日往前数连续涨停
        var boards = 0
        var k = i
        while (k >= 1 && pctAt(k) >= LIMIT_PCT) { boards++; k-- }
        val isLimit = pct >= LIMIT_PCT
        val yesLimit = pctAt(i - 1) >= LIMIT_PCT
        val beforeYesLimit = i >= 2 && pctAt(i - 2) >= LIMIT_PCT
        val firstBoard = isLimit && !yesLimit
        val secondBoard = isLimit && yesLimit && !beforeYesLimit
        val brokeBoard = yesLimit && !isLimit

        // 量比：今日量 / 前 5 日均量
        val volBase = (max(1, i - 5) until i).map { bars[it].volume }.filter { it > 0 }
            .let { if (it.isEmpty()) 0.0 else it.average() }
        val volRatio = if (volBase > 0) b.volume / volBase else 1.0

        fun ma(period: Int): Double {
            val from = max(0, n - period)
            val seg = bars.subList(from, n).map { it.close }
            return seg.average()
        }

        val ma5 = ma(5); val ma10 = ma(10); val ma20 = ma(20)
        val closePos = if (b.high - b.low > 1e-9) (b.close - b.low) / (b.high - b.low) else 1.0
        val base5 = bars[max(0, n - 6)].close
        val base20 = bars[max(0, n - 21)].close
        val ret5 = if (base5 > 0) (b.close / base5 - 1.0) * 100.0 else 0.0
        val ret20 = if (base20 > 0) (b.close / base20 - 1.0) * 100.0 else 0.0
        var limitCount20 = 0
        for (j in max(1, n - 20) until n) if (pctAt(j) >= LIMIT_PCT) limitCount20++

        return StockStat(
            code, b.date, b.close, pct, boards, isLimit, firstBoard, secondBoard, brokeBoard,
            volRatio, ma5, ma10, ma20, closePos, ret5, ret20, limitCount20
        )
    }

    /** 当日板块梯队：只保留有涨停的板块，按涨停数降序 */
    fun sectorStats(
        stats: List<StockStat>,
        sectorOf: Map<String, String>,
        names: Map<String, String>
    ): List<SectorStat> {
        val bySector = stats.groupBy { sectorOf[it.code] ?: "其他" }
        return bySector.mapNotNull { (sector, list) ->
            if (sector.isBlank() || sector == "其他") return@mapNotNull null
            val limit = list.filter { it.isLimitUp }
            if (limit.isEmpty()) return@mapNotNull null
            val top = limit.maxWithOrNull(compareBy({ it.boards }, { it.pct }))!!
            SectorStat(
                name = sector,
                limitUp = limit.size,
                avgPct = list.map { it.pct }.average(),
                maxBoards = top.boards,
                leaderCode = top.code,
                leaderName = names[top.code] ?: top.code,
                leaderBoards = top.boards
            )
        }.sortedWith(compareByDescending<SectorStat> { it.limitUp }.thenByDescending { it.maxBoards })
    }

    /** 情绪周期：涨停数 + 最高连板 + 昨日涨停股今日平均表现 */
    fun emotion(stats: List<StockStat>, barsByCode: Map<String, List<Bar>>): Emotion {
        val limitUpCount = stats.count { it.isLimitUp }
        val maxBoards = stats.maxOfOrNull { it.boards } ?: 0
        // 昨日涨停股（用各自 K 线倒数第二根判定）→ 今日平均涨幅
        val yd = ArrayList<Double>()
        for ((code, bars) in barsByCode) {
            val n = bars.size
            if (n < 3) continue
            val s = stats.firstOrNull { it.code == code } ?: continue
            if (s.date != bars[n - 1].date) continue
            val yPct = (bars[n - 2].close / bars[n - 3].close - 1.0) * 100.0
            if (yPct >= LIMIT_PCT) yd.add(s.pct)
        }
        val yesterdayAvg = if (yd.isNotEmpty()) yd.average() else 0.0
        val stage: String
        val position: String
        val note: String
        when {
            yd.size >= 3 && yesterdayAvg <= -2.0 -> {
                stage = "退潮期"; position = "0~1 成，空仓等冰点"
                note = "昨日涨停股今日平均 ${"%.1f".format(yesterdayAvg)}%，亏钱效应扩散，不接高位板"
            }
            limitUpCount < 4 -> {
                stage = "冰点期"; position = "0~1 成，只做首板试错"
                note = "涨停 ${limitUpCount} 家，情绪冰点，等待新题材第一根放量板"
            }
            limitUpCount < 10 -> {
                stage = "修复期"; position = "3 成，做板块龙头首板/二板"
                note = "涨停 ${limitUpCount} 家，赚钱效应回暖，优先板块梯队 ≥3 的方向"
            }
            limitUpCount < 20 -> {
                stage = "发酵期"; position = "5~7 成，抱紧龙头"
                note = "涨停 ${limitUpCount} 家，主升阶段，龙头断板前不轻易下车"
            }
            else -> {
                stage = "高潮期"; position = "3 成，边拉边出"
                note = "涨停 ${limitUpCount} 家，一致性过强，次日高开是兑现窗口"
            }
        }
        return Emotion(stage, position, limitUpCount, maxBoards, yesterdayAvg, note)
    }

    /** 龙头候选打分：强度 + 板块梯队 + 量能 + 位置 + 风险扣分 */
    fun score(s: StockStat, sec: SectorStat?, e: Emotion): Double {
        var sc = 0.0
        // 连板高度（0~6 板，逐级递减，6 板以上不追）
        sc += when {
            s.boards <= 0 -> 0.0
            s.boards <= 4 -> s.boards * 10.0
            s.boards == 5 -> 42.0
            s.boards == 6 -> 46.0
            else -> 30.0
        }
        // 板块梯队
        if (sec != null) {
            sc += min(sec.limitUp, 6) * 4.0
            if (sec.leaderCode == s.code) sc += 8.0
            sc += (sec.avgPct.coerceIn(-5.0, 8.0)) * 1.5
        } else {
            sc -= 10.0   // 单兵作战
        }
        // 量能
        sc += when {
            s.volRatio in 1.5..3.0 -> 8.0
            s.volRatio in 1.0..1.5 -> 3.0
            s.volRatio > 5.0 -> -6.0     // 爆量
            s.volRatio < 0.8 -> -4.0     // 缩量
            else -> 0.0
        }
        // 封板质量
        if (s.isLimitUp) {
            if (s.closePos >= 0.95) sc += 6.0
            else if (s.closePos < 0.8) sc -= 5.0
        }
        // 首板空间
        sc += when {
            s.isFirstBoard -> 6.0
            s.isSecondBoard -> 4.0
            else -> 0.0
        }
        // 右侧确认
        if (s.aboveMa5) sc += 3.0 else sc -= 8.0
        if (s.trendUp) sc += 2.0
        // 高位风险
        if (s.ret20 > 60.0) sc -= 8.0
        if (s.boards >= 7) sc -= 10.0
        if (s.pct < 0 && s.volRatio > 1.5) sc -= 6.0
        // 情绪周期
        sc += when (e.stage) {
            "冰点期" -> -4.0
            "退潮期" -> -10.0
            "高潮期" -> -3.0
            else -> 2.0
        }
        return sc
    }

    /** 生成今日候选：涨停梯队 + 首阴低吸 + 回踩低吸 */
    fun candidates(
        stats: List<StockStat>,
        sectorStats: List<SectorStat>,
        sectorOf: Map<String, String>,
        names: Map<String, String>,
        emotion: Emotion,
        limit: Int = 10
    ): List<Candidate> {
        val secByCode = HashMap<String, SectorStat>()
        sectorStats.forEach { sec -> secByCode[sec.leaderCode] = sec }
        val secByName = sectorStats.associateBy { it.name }

        val out = ArrayList<Candidate>()
        for (s in stats) {
            val sec = secByName[sectorOf[s.code] ?: ""]
            var buyType = ""
            val reasons = ArrayList<String>()
            when {
                s.isLimitUp && (sec?.limitUp ?: 0) >= 3 -> {
                    buyType = if (s.isFirstBoard) "打板确认（首板）" else if (s.isSecondBoard) "打板确认（二板）" else "接力（${s.boards}板）"
                    reasons += "涨停 ${"%.1f".format(s.pct)}%"
                    reasons += "板块 ${sec!!.name} 涨停 ${sec.limitUp} 家"
                    if (s.boards > 0) reasons += "连板 ${s.boards} 板"
                }
                s.boards == 0 && s.brokeBoard && s.close >= s.ma5 * 0.98 && s.volRatio < 0.9 -> {
                    buyType = "首阴低吸"
                    reasons += "昨日涨停今日回落 ${"%.1f".format(s.pct)}%（缩量）"
                    reasons += "未破 5 日线"
                }
                s.trendUp && s.ret20 > 25.0 && abs(s.close / s.ma5 - 1.0) < 0.03 && s.volRatio < 1.0 -> {
                    buyType = "回踩 5 日线低吸"
                    reasons += "20 日涨幅 ${"%.0f".format(s.ret20)}%"
                    reasons += "趋势多头，缩量回踩 MA5"
                }
                s.isLimitUp && s.boards >= 2 -> {
                    buyType = "观察（板块梯队不足）"
                    reasons += "连板 ${s.boards}，但板块涨停仅 ${sec?.limitUp ?: 0} 家"
                }
            }
            if (buyType.isEmpty()) continue
            val sc = score(s, sec, emotion)
            val watchOnly = s.boards >= 7 || s.ret20 > 80.0 || emotion.stage == "退潮期"
            if (s.boards > 0) reasons += "量比 ${"%.1f".format(s.volRatio)}"
            out += Candidate(s, names[s.code] ?: s.code, sec, sc, buyType, reasons, watchOnly)
        }
        return out.sortedByDescending { it.score }.take(limit)
    }

    /**
     * 筹码分布（120 日成交量按 0.97/日 衰减，均匀铺在当日 low~high 上）：
     * @return Triple(90%成本宽度% = (P90-P10)/P50, 单峰占比, 获利盘%)
     * 研究结论：低位(获利盘<50%)+集中(宽度<20%) 的启动，5日 +1.27%/规则 +2.11%/胜率57%；
     * 高位获利盘>80% 追板胜率仅 30%。
     */
    fun chipStats(bars: List<Bar>): Triple<Double, Double, Double> {
        val t = bars.size - 1
        if (t < 130) return Triple(100.0, 0.0, 50.0)
        val from = max(0, t - 119)
        var lo = Double.MAX_VALUE
        var hi = -Double.MAX_VALUE
        for (i in from..t) { lo = min(lo, bars[i].low); hi = max(hi, bars[i].high) }
        if (hi - lo < 1e-9) return Triple(0.0, 1.0, 50.0)
        val bins = 60
        val width = (hi - lo) / bins
        val hist = DoubleArray(bins)
        var decay = 1.0
        for (i in t downTo from) {
            val w = bars[i].volume * decay
            decay *= 0.97
            if (w <= 0) continue
            var a = ((bars[i].low - lo) / width).toInt().coerceIn(0, bins - 1)
            var b = ((bars[i].high - lo) / width).toInt().coerceIn(0, bins - 1)
            if (b < a) { val tmp = a; a = b; b = tmp }
            val per = w / (b - a + 1)
            for (k in a..b) hist[k] += per
        }
        val total = hist.sum()
        if (total <= 0) return Triple(100.0, 0.0, 50.0)
        var acc = 0.0
        var p10 = 0.0; var p50 = 0.0; var p90 = 0.0
        var p10Set = false; var p50Set = false; var p90Set = false
        var earned = 0.0
        val cur = bars[t].close
        for (k in 0 until bins) {
            val price = lo + (k + 0.5) * width
            acc += hist[k] / total
            if (!p10Set && acc >= 0.10) { p10 = price; p10Set = true }
            if (!p50Set && acc >= 0.50) { p50 = price; p50Set = true }
            if (!p90Set && acc >= 0.90) { p90 = price; p90Set = true }
            if (price <= cur) earned += hist[k] / total
        }
        val widthPct = if (p50 > 0) (p90 - p10) / p50 * 100.0 else 100.0
        val peakShare = hist.max() / total
        return Triple(widthPct, peakShare, earned * 100.0)
    }

    /** 当日 BB 上穿 MA6（与布林极限页同一口径） */
    fun bbCrossUp(bars: List<Bar>): Boolean {
        val n = bars.size
        if (n < 25) return false
        val px = DoubleArray(n) { (bars[it].open + bars[it].close) / 2.0 }
        val mid = DoubleArray(n)
        mid[0] = px[0]
        val a = 2.0 / 13.0
        for (i in 1 until n) mid[i] = a * px[i] + (1 - a) * mid[i - 1]
        val sd = DoubleArray(n)
        for (t in 11 until n) {
            val seg = px.copyOfRange(t - 11, t + 1)
            val m = seg.average()
            var v = 0.0
            for (x in seg) v += (x - m) * (x - m)
            sd[t] = kotlin.math.sqrt(v / 11.0)   // 样本标准差（分母 n-1）
        }
        val raw = DoubleArray(n) { Double.NaN }
        for (t in 12 until n) {
            val span = 4.0 * sd[t - 1]
            if (sd[t - 1] > 1e-12) raw[t] = (px[t] - (mid[t - 1] - 2.0 * sd[t - 1])) / span * 100.0
        }
        val ma6 = DoubleArray(n) { Double.NaN }
        for (t in 5 until n) {
            var ok = true
            var sum = 0.0
            for (j in t - 5..t) {
                if (raw[j].isNaN()) { ok = false; break }
                sum += raw[j]
            }
            if (ok) ma6[t] = sum / 6.0
        }
        val t = n - 1
        if (raw[t].isNaN() || raw[t - 1].isNaN() || ma6[t].isNaN() || ma6[t - 1].isNaN()) return false
        return raw[t - 1] <= ma6[t - 1] && raw[t] > ma6[t]
    }

    /** OBV 特征：first=站上 20 日均线；second=创 20 日新高（含今日） */
    fun obvFlags(bars: List<Bar>): Pair<Boolean, Boolean> {
        val n = bars.size
        if (n < 25) return false to false
        val obv = DoubleArray(n)
        for (i in 1 until n) {
            val d = bars[i].close - bars[i - 1].close
            obv[i] = obv[i - 1] + when {
                d > 0 -> bars[i].volume
                d < 0 -> -bars[i].volume
                else -> 0.0
            }
        }
        var sum = 0.0
        var hi = -Double.MAX_VALUE
        for (i in n - 20 until n) {
            sum += obv[i]
            if (obv[i] > hi) hi = obv[i]
        }
        val above = obv[n - 1] > sum / 20.0
        val newHigh = obv[n - 1] >= hi * 0.9995
        return above to newHigh
    }

    /**
     * 简化日线回测：首板 + 板块涨停 ≥3 + 量比 ≥1.5 → 次日开盘买入（高开 ≥9.5% 视为买不到）；
     * 断板 / 收盘跌破 MA5 / 持有超 10 日 → 次日开盘卖出。单边 0.08%。
     */
    fun backtest(
        barsByCode: Map<String, List<Bar>>,
        sectorOf: Map<String, String>,
        fee: Double = 0.0008
    ): BacktestResult {
        // 每个交易日各板块涨停数
        val limitByDaySector = HashMap<String, HashMap<String, Int>>()
        for ((code, bars) in barsByCode) {
            val sector = sectorOf[code] ?: continue
            for (i in 1 until bars.size) {
                if (bars[i - 1].close <= 0) continue
                val pct = (bars[i].close / bars[i - 1].close - 1.0) * 100.0
                if (pct >= LIMIT_PCT) {
                    limitByDaySector.getOrPut(bars[i].date) { HashMap() }
                        .merge(sector, 1, Int::plus)
                }
            }
        }

        val trades = ArrayList<Trade>()
        var firstDate: String? = null
        var lastDate: String? = null

        for ((code, bars) in barsByCode) {
            val sector = sectorOf[code] ?: continue
            val n = bars.size
            if (n < 40) continue
            if (firstDate == null || bars[0].date < firstDate!!) firstDate = bars[0].date
            if (lastDate == null || bars[n - 1].date > lastDate!!) lastDate = bars[n - 1].date

            var i = 25
            while (i < n - 2) {
                val b = bars[i]
                val prev = bars[i - 1]
                if (prev.close <= 0) { i++; continue }
                val pct = (b.close / prev.close - 1.0) * 100.0
                val yesPct = if (i >= 2 && bars[i - 2].close > 0)
                    (prev.close / bars[i - 2].close - 1.0) * 100.0 else 0.0
                val isLimit = pct >= LIMIT_PCT
                val firstBoard = isLimit && yesPct < LIMIT_PCT
                // 20 日内无涨停（真首板）
                var hadLimit = false
                for (j in max(1, i - 20) until i) {
                    if (bars[j - 1].close > 0 &&
                        (bars[j].close / bars[j - 1].close - 1.0) * 100.0 >= LIMIT_PCT) {
                        hadLimit = true; break
                    }
                }
                val volBase = (max(1, i - 5) until i).map { bars[it].volume }.filter { it > 0 }
                    .let { if (it.isEmpty()) 0.0 else it.average() }
                val volRatio = if (volBase > 0) b.volume / volBase else 1.0
                val sectorLimit = limitByDaySector[b.date]?.get(sector) ?: 0

                if (!(firstBoard && !hadLimit && sectorLimit >= 3 && volRatio >= 1.5)) { i++; continue }

                // 次日开盘买入（高开太多视为买不到）
                val entry = bars[i + 1]
                if (entry.open <= 0 || entry.open >= b.close * (1 + LIMIT_PCT / 100.0)) { i++; continue }
                val buyPrice = entry.open * (1 + fee)

                var sellIdx = -1
                var sellReason = ""
                var hold = 0
                var j = i + 1
                while (j < n - 1 && hold < 10) {
                    val cur = bars[j]
                    val curPct = if (bars[j - 1].close > 0) (cur.close / bars[j - 1].close - 1.0) * 100.0 else 0.0
                    val prevPct = if (j >= 2 && bars[j - 2].close > 0)
                        (bars[j - 1].close / bars[j - 2].close - 1.0) * 100.0 else 0.0
                    val ma5 = bars.subList(max(0, j - 4), j + 1).map { it.close }.average()
                    // 断板
                    if (prevPct >= LIMIT_PCT && curPct < LIMIT_PCT) {
                        sellIdx = j + 1; sellReason = "断板"; break
                    }
                    // 跌破 5 日线
                    if (cur.close < ma5) {
                        sellIdx = j + 1; sellReason = "跌破MA5"; break
                    }
                    hold++; j++
                }
                if (sellIdx < 0) { sellIdx = min(n - 1, j); sellReason = "持有满10日" }

                val sell = bars[sellIdx]
                val ret = (sell.open * (1 - fee) / buyPrice - 1.0) * 100.0
                trades += Trade(code, entry.date, sell.date, ret, sellReason)
                i = sellIdx + 1
            }
        }

        val rs = trades.map { it.retPct }
        val win = if (rs.isEmpty()) 0.0 else rs.count { it > 0 } * 100.0 / rs.size
        val avg = if (rs.isEmpty()) 0.0 else rs.average()
        val med = if (rs.isEmpty()) 0.0 else rs.sorted()[rs.size / 2]
        var cum = 1.0
        trades.sortedBy { it.buyDate }.forEach { cum *= (1 + it.retPct / 100.0) }
        val years = try {
            if (firstDate != null && lastDate != null) {
                val d0 = java.time.LocalDate.parse(firstDate)
                val d1 = java.time.LocalDate.parse(lastDate)
                max(0.1, java.time.temporal.ChronoUnit.DAYS.between(d0, d1) / 365.0)
            } else 0.0
        } catch (e: Exception) { 0.0 }

        return BacktestResult(
            trades.sortedBy { it.buyDate }, win, avg, med,
            rs.maxOrNull() ?: 0.0, rs.minOrNull() ?: 0.0,
            (cum - 1.0) * 100.0, years
        )
    }
}
