package com.chin.stockanalysis.strategy.trade

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.stock.database.StockSectorTriple
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.util.BoardIndex
import com.chin.stockanalysis.util.StockNameFix
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlin.math.max
import kotlin.math.min

/**
 * ## 强势龙头（10 日 ≥5 板 / 连板）APK 本机扫描
 *
 * 用户 2026-12-01 口径：
 * - 先照 `refer_docs/10日5板强势股筛选.md` 找“10 个交易日内涨停 ≥5 次”或“连续 ≥5 板”；
 * - 再分两类：**龙头继续**（板数最高、板块热点、换手健康、非一字）与
 *   **补涨跟随**（同板块低位、首板/2~3 板、龙头未走弱）。
 *
 * 全部用 APK 本机数据（apk-pc-data-scope 白名单之外不读 PC/COS）：
 * daily_snapshot 全池日线 + sector_stocks 成分 + sector_daily_record 板块热度 + assets BoardIndex。
 *
 * ⚠ 这是情绪高位票，不是低吸埋伏：只做 T+1~3，单只 ≤1 成，破板/破 MA5 走。
 * 不追一字板与缩量加速板；停牌核查/澄清公告票需人工复核。
 */
object LimitLeaderRank {

    const val WINDOW_DAYS = 260
    const val BOARD_WINDOW = 10
    const val MIN_BOARD = 5
    private const val BAD_CHG = 21.0

    /**
     * 启动前特征权重（朴素贝叶斯 log 比值，样本 18804 首板 / 2008-2026，训练 2008-2019）。
     * 详见 docs/选股思路/03_技术形态与量价/强势票启动特征_2008-2026.md
     * 与 data/stats_archive/strong_pattern_20261202.json。
     */
    private val W_ONE = doubleArrayOf(0.66, 7.68) // 非一字 / 一字
    private val W_VR = doubleArrayOf(4.00, 0.77, 0.52, 0.32) // ≤1 / 1-1.5 / 1.5-2.5 / >2.5
    private val W_POS = doubleArrayOf(0.73, 1.04, 0.92, 0.84, 1.22) // ≤.2/.2-.4/.4-.6/.6-.8/>.8
    private val W_R60 = doubleArrayOf(1.10, 0.93, 0.81, 0.92, 1.07, 1.09) // ≤-30/-30~-15/-15~0/0~15/15~40/>40
    private val W_AMP = doubleArrayOf(0.88, 0.78, 0.93, 2.14) // ≤3/3-5/5-8/>8
    private val W_DN = doubleArrayOf(0.93, 0.93, 0.88, 2.97) // 0/1-2/3-4/≥5
    private val W_ABOVE = doubleArrayOf(1.77, 0.72, 0.86, 0.95) // ≤1/2/3/4 线之上
    private val W_MA20S = doubleArrayOf(1.17, 0.81, 0.69, 1.09) // ≤-2/-2~0/0~2/>2

    data class Row(
        val code: String,
        val name: String,
        val price: Double,
        val board10: Int,
        val streak: Int,
        val role: String,
        val sector: String,
        val ret5: Double,
        val turnover: Double,
        val pos60: Double,
        val pos120: Double,
        val score: Double,
        val oneWord10: Int,
        val broken10: Int,
        val volRatio: Double,
        val advice: String,
        val note: String,
        val signalDate: String = "",
        val signalPrice: Double = 0.0,
        /** D+1~D+5：相对最后一个涨停日收盘的 (最高%, 最低%)；未来未发生则为 null。 */
        val dnRange: List<Pair<Double, Double>?> = emptyList(),
        /** 2026-12-02：启动阶段（首板 / 回踩 / 连板X）；空=已达 5 板不做启动预测。 */
        val stage: String = "",
        /** 启动特征强分 0~100（首板用启动前特征，回踩含守MA5加分）。 */
        val prob: Int = 0,
        /** 回踩深度：现价最低 / 最后涨停日收盘 - 1（%）。 */
        val dd: Double = 0.0
    )

    data class Result(
        val asof: String,
        val rows: List<Row>,
        val scanned: Int,
        val boardHits: Int,
        val leaders: Int,
        val followers: Int,
        val market: String,
        val note: String
    )

    private data class Sec(
        val key: String,
        val name: String,
        val ret5: Double,
        val rank: Int,
        val hot: Boolean,
        val hotScore: Double
    )

    private data class S(
        val code: String,
        val name: String,
        val price: Double,
        val board10: Int,
        val streak: Int,
        val ret5: Double,
        val ret10: Double,
        val turnover: Double,
        val volRatio: Double,
        val pos60: Double,
        val pos120: Double,
        val ma5: Double,
        val ma5Up: Boolean,
        val closeAboveMa5: Boolean,
        val oneWord10: Int,
        val broken10: Int,
        val sector: Sec?,
        val sectorKey: String?,
        val leaderCandidate: Boolean,
        val score: Double,
        val signalDate: String,
        val signalPrice: Double,
        val dnRange: List<Pair<Double, Double>?>,
        val stage: String,
        val prob: Int,
        val dd: Double
    )

    suspend fun scan(
        ctx: Context,
        onlyMain: Boolean = false,
        lowOnly: Boolean = false,
        leaderOnly: Boolean = false
    ): Result = withContext(Dispatchers.IO) {
        val db = StockDatabase.getInstance(ctx)
        val dao = db.dailySnapshotDao()
        val raw = dao.getRecentDays(WINDOW_DAYS)
        if (raw.isEmpty()) {
            return@withContext Result("", emptyList(), 0, 0, 0, 0, "", "本机无日线")
        }
        val dates = raw.map { it.date }.distinct().sorted()
        val asof = dates.lastOrNull().orEmpty()
        BoardIndex.ensure(ctx.applicationContext)

        val sectorTriples = runCatching { db.sectorStockDao().getAllStockSectorTriples() }
            .getOrDefault(emptyList())
        val sectorRecords = runCatching { db.sectorDailyRecordDao().getRecentDays(6) }
            .getOrDefault(emptyList())
        val secStats = sectorStats(sectorRecords)
        // daily_snapshot 个别票 name 为空（如 sh600340），用 stock_basics 兜底并据此剔 ST。
        val nameByCode = HashMap<String, String>()
        runCatching { db.stockBasicDao().getAll() }.getOrDefault(emptyList()).forEach { b ->
            nameByCode[b.code] = b.name
            nameByCode[bare(b.code)] = b.name
        }
        val triplesByCode = HashMap<String, MutableList<StockSectorTriple>>()
        for (t in sectorTriples) {
            val full = normalizeCode(t.stock_code)
            triplesByCode.getOrPut(full) { mutableListOf() }.add(t)
            triplesByCode.getOrPut(bare(full)) { mutableListOf() }.add(t)
        }

        val byCode = raw.groupBy { it.code }
            .mapValues { e -> e.value.sortedBy { it.date } }
        val index = byCode["sh000001"] ?: byCode["sh000688"]
        val market = marketOf(index)
        val all = ArrayList<S>(byCode.size)
        val boardHits = intArrayOf(0)

        for ((code, bars) in byCode) {
            if (code.startsWith("sh000") || code.startsWith("sz399")) continue
            if (bars.size < 30 || bars.last().date != asof) continue
            val rawName = nameByCode[code] ?: nameByCode[bare(code)]
                ?: bars.last().name.ifBlank { code }
            val name = StockNameFix.nameOf(code, rawName)
            if (name.contains("ST", ignoreCase = true) || name.contains("退")) continue
            if (onlyMain && !isMainBoard(code)) continue

            val lu = FirstLimitGate.luFlags(bars, code)
            val start = max(0, bars.size - BOARD_WINDOW)
            val board10 = (start until bars.size).count { lu[it] }
            if (board10 >= MIN_BOARD) boardHits[0]++

            var streak = 0
            for (i in bars.size - 1 downTo max(0, bars.size - 20)) {
                if (lu[i]) streak++ else break
            }
            val thr = FirstLimitGate.limitThr(code)
            var oneWord10 = 0
            var broken10 = 0
            for (i in start until bars.size) {
                val b = bars[i]
                if (lu[i]) {
                    val rangePct = if (b.close > 0) (b.high - b.low) / b.close * 100.0 else 0.0
                    if (rangePct <= 0.2) oneWord10++
                } else if (i > 0 && bars[i - 1].close > 0) {
                    val limitPx = bars[i - 1].close * (1.0 + (thr - 0.3) / 100.0)
                    if (b.high >= limitPx * 0.999 && b.close < limitPx * 0.995) broken10++
                }
            }

            var lastLu = -1
            for (i in bars.size - 1 downTo max(0, bars.size - 20)) {
                if (lu[i]) { lastLu = i; break }
            }
            val signalDate = if (lastLu >= 0) bars[lastLu].date else asof
            val signalPrice = if (lastLu >= 0) bars[lastLu].close else 0.0
            val dnRange: List<Pair<Double, Double>?> = if (lastLu >= 0 && signalPrice > 0) {
                (1..5).map { k ->
                    val j = lastLu + k
                    if (j < bars.size) {
                        Pair(
                            (bars[j].high / signalPrice - 1.0) * 100.0,
                            (bars[j].low / signalPrice - 1.0) * 100.0
                        )
                    } else null
                }
            } else emptyList()

            val close = bars.last().close
            val prev5 = if (bars.size > 5) bars[bars.size - 6].close else 0.0
            val prev10 = if (bars.size > 10) bars[bars.size - 11].close else 0.0
            val ret5 = if (prev5 > 0) (close / prev5 - 1) * 100 else 0.0
            val ret10 = if (prev10 > 0) (close / prev10 - 1) * 100 else 0.0
            val ma5 = ma(bars, 5)
            val ma5Prev = ma(bars.dropLast(1), 5)
            val ma5Up = ma5 > 0 && ma5Prev > 0 && ma5 >= ma5Prev * 0.999
            val closeAboveMa5 = ma5 > 0 && close >= ma5 * 0.998
            val turnover = turnoverOf(bars)
            val volRatio = volRatioOf(bars)
            val pos60 = positionOf(bars, 60)
            val pos120 = positionOf(bars, 120)
            val sec = bestSector(code, triplesByCode, secStats)
            val hot = sec?.hot == true
            val leaderCandidate = (board10 >= MIN_BOARD || streak >= MIN_BOARD) &&
                closeAboveMa5 && ma5Up && oneWord10 <= 2 && broken10 <= 2
            var score = board10 * 10.0 + streak * 8.0 +
                (if (hot) 12.0 else 0.0) +
                (if (closeAboveMa5) 5.0 else 0.0) +
                (if (ma5Up) 5.0 else 0.0) +
                (if (pos60 < 0.85) 4.0 else 0.0) +
                min(turnover, 20.0) * 0.4 +
                min(max(ret5, 0.0), 30.0) * 0.15 -
                broken10 * 2.0 - oneWord10 * 3.0
            if (leaderCandidate) score += 8.0

            // ── 2026-12-02 启动前特征（首板 / 断板回踩）──────────────────────
            // 研究结论：强票(10日≥5板)基率 2.1%；一字首板 13.2%、缩量首板 7.0%、
            // 连跌≥5后首板 4.9%；断板 1~3 日且守住 MA5、回撤 ≥-15% 的样本强票率
            // 7.3%~23.9%，破 MA5 只剩 0.3%。
            var stage = ""
            var prob = 0
            var dd = 0.0
            if (board10 < MIN_BOARD && streak < MIN_BOARD && lastLu >= 0) {
                val since = bars.size - 1 - lastLu
                when {
                    since == 0 -> {
                        stage = if (board10 <= 1) "首板" else "${streak}连板"
                        prob = patternScore(bars, lastLu)
                        // 2020-2026 校验：强分≥40 的样本强票率 4.6%（基率 2.1%）、20日 +6.5%；
                        // ≥55 时 7.7%/+9.7%。低于 40 的只当普通首板，不占强势列。
                        if (stage == "首板" && prob < 40) stage = ""
                    }
                    since in 1..3 -> {
                        val lp = bars[lastLu].close
                        if (lp > 0) dd = (bars.last().low / lp - 1.0) * 100.0
                        val hold5 = ma5 > 0 && close >= ma5 * 0.998
                        if (hold5 && dd >= -15.0) {
                            stage = "回踩"
                            prob = min(99, patternScore(bars, lastLu) + 35)
                            // 回踩加分后仍低于 55（≈首板分<20）的，形态普通，不列。
                            if (prob < 55) stage = ""
                        }
                    }
                }
            }

            all.add(
                S(
                    code = code, name = name, price = close, board10 = board10, streak = streak,
                    ret5 = ret5, ret10 = ret10, turnover = turnover, volRatio = volRatio,
                    pos60 = pos60, pos120 = pos120, ma5 = ma5, ma5Up = ma5Up,
                    closeAboveMa5 = closeAboveMa5, oneWord10 = oneWord10, broken10 = broken10,
                    sector = sec, sectorKey = sec?.key, leaderCandidate = leaderCandidate,
                    score = score, signalDate = signalDate, signalPrice = signalPrice,
                    dnRange = dnRange, stage = stage, prob = prob, dd = dd
                )
            )
        }

        val leaderBySector = all.filter {
            it.leaderCandidate && it.sectorKey != null &&
                (it.sector?.hot == true || it.board10 >= 7)
        }.groupBy { it.sectorKey!! }
            .mapValues { e -> e.value.maxByOrNull { it.score } }

        val rows = ArrayList<Row>(all.size)
        var leaders = 0
        var followers = 0
        for (s in all) {
            val leader = s.sectorKey?.let { leaderBySector[it] }
            val strongLeader = s.leaderCandidate && (s.sector?.hot == true || s.board10 >= 7)
            val isFollower = !s.leaderCandidate && s.board10 in 1..3 &&
                s.sector?.hot == true && leader != null && leader.code != s.code &&
                s.ret5 < leader.ret5 && s.pos60 <= 0.80 && s.ma5Up && s.closeAboveMa5 &&
                s.volRatio >= 1.0
            if (strongLeader) {
                leaders++
                rows.add(toRow(s, "龙头继续", leaderOf = null))
            } else if (s.leaderCandidate) {
                rows.add(toRow(s, "观察", leaderOf = null))
            } else if (s.board10 >= MIN_BOARD || s.streak >= MIN_BOARD) {
                // 达到 10日5板/5连板但趋势或换手不合格：仍列出，标“观察”，不静默丢弃。
                rows.add(toRow(s, "观察", leaderOf = null))
            } else if (s.stage.isNotEmpty()) {
                // 2026-12-02：首板 / 断板回踩 的启动候选（还没成强票，提前找相似形态）
                rows.add(toRow(s, "启动候选", leaderOf = leader))
            } else if (isFollower) {
                followers++
                rows.add(toRow(s, "补涨跟随", leaderOf = leader))
            } else if (s.board10 >= 3 && s.sector?.hot == true) {
                rows.add(toRow(s, "观察", leaderOf = leader))
            }
        }

        val filtered = rows.filter { r ->
            (!leaderOnly || r.role == "龙头继续") && (!lowOnly || r.pos120 < 0.5)
        }.sortedWith(
            compareByDescending<Row> {
                when (it.role) {
                    "龙头继续" -> 3
                    "补涨跟随", "启动候选" -> 2
                    else -> 1
                }
            }.thenByDescending { it.score }.thenByDescending { it.board10 }
        ).take(80)

        val secHint = if (sectorRecords.isEmpty()) "板块热度表为空，补涨路关闭" else "板块热度 ${secStats.size} 个"
        val note = "全池 ${all.size} · 10日≥5板 ${boardHits[0]} · 龙头 $leaders · 补涨 $followers · " +
            "大盘 $market · $secHint"
        Result(asof, filtered, all.size, boardHits[0], leaders, followers, market, note)
    }

    private fun toRow(s: S, role: String, leaderOf: S?): Row {
        val advice = when {
            role == "龙头继续" && s.oneWord10 >= 2 -> "一字多，等开板不追"
            role == "龙头继续" && s.pos60 >= 0.90 -> "高位，只做分歧低吸"
            role == "龙头继续" -> "龙头，回踩MA5低吸"
            role == "补涨跟随" -> "补涨，龙头不走弱才做"
            s.stage == "回踩" -> "断板回踩守MA5（回撤${"%.1f".format(s.dd)}%），等二板确认"
            s.stage == "首板" -> "首板启动，次日不破板价可跟（≤1成）"
            s.stage.startsWith("连板") -> "连板中继，回踩不破MA5可低吸"
            s.board10 >= MIN_BOARD && s.oneWord10 >= 2 -> "一字多，等开板"
            s.board10 >= MIN_BOARD && (!s.closeAboveMa5 || !s.ma5Up) -> "破MA5，等企稳"
            s.board10 >= MIN_BOARD && s.broken10 >= 3 -> "炸板多，等分歧转一致"
            s.board10 >= MIN_BOARD -> "5板但板块未确认，等分歧转一致"
            else -> "未到5板，观察晋级"
        }
        val note = buildString {
            if (s.stage.isNotEmpty()) append("启动·").append(s.stage)
                .append(" 强分").append(s.prob)
            else append("10日").append(s.board10).append("板")
            if (s.stage.isEmpty() && s.streak > 0) append(" · 连板${s.streak}")
            if (s.sector != null) append(" · ").append(s.sector.name)
            if (leaderOf != null) append(" · 龙头").append(leaderOf.name)
            if (s.oneWord10 > 0) append(" · 一字").append(s.oneWord10)
            if (s.broken10 > 0) append(" · 炸板").append(s.broken10)
        }
        return Row(
            code = s.code, name = s.name, price = s.price, board10 = s.board10,
            streak = s.streak, role = role, sector = s.sector?.name ?: "未分类",
            ret5 = s.ret5, turnover = s.turnover, pos60 = s.pos60, pos120 = s.pos120,
            score = if (s.stage.isNotEmpty()) max(s.score, s.prob.toDouble()) else s.score,
            oneWord10 = s.oneWord10, broken10 = s.broken10,
            volRatio = s.volRatio, advice = advice, note = note,
            signalDate = s.signalDate, signalPrice = s.signalPrice, dnRange = s.dnRange,
            stage = s.stage, prob = s.prob, dd = s.dd
        )
    }

    /**
     * 启动前特征强分 0~100（朴素贝叶斯 log 比值，映射到"普通首板≈12、缩量首板≈34、
     * 连跌≥5缩量≈46、一字≈69"）。
     *
     * 全部只用 [i] 当日及之前的数据，无未来函数。
     * 权重来自 2008-2026 共 18804 个首板样本（训练 2008-2019），详见研究文档。
     */
    private fun patternScore(bars: List<DailySnapshotEntity>, i: Int): Int {
        if (i < 60 || i >= bars.size) return 0
        val c = bars[i].close
        if (c <= 0) return 0
        val lo = bars.subList(max(0, i - 249), i + 1).minOf { it.low }
        val hi = bars.subList(max(0, i - 249), i + 1).maxOf { it.high }
        val pos = if (hi > lo) (c - lo) / (hi - lo) else 0.5
        val r60 = bars[i - 60].close.let { if (it > 0) c / it - 1.0 else 0.0 }

        var ampSum = 0.0
        for (k in i - 20 until i) {
            val b = bars[k]
            if (b.close > 0) ampSum += (b.high - b.low) / b.close
        }
        val amp = ampSum / 20.0

        val volAvg = bars.subList(i - 5, i).map { it.volume.toDouble() }.average()
        val vr = if (volAvg > 0) bars[i].volume / volAvg else 0.0

        val one = (bars[i].high - bars[i].low) <= c * 0.002

        var dn = 0
        for (k in i - 1 downTo max(1, i - 15)) {
            val prev = bars[k - 1].close
            val ch = if (prev > 0) bars[k].close / prev - 1.0 else 0.0
            if (ch < 0) dn++ else break
        }

        fun maAt(end: Int, n: Int): Double {
            if (end - n + 1 < 0) return 0.0
            var s = 0.0
            for (k in end - n + 1..end) s += bars[k].close
            return s / n
        }

        val ma5 = maAt(i, 5)
        val ma10 = maAt(i, 10)
        val ma20 = maAt(i, 20)
        val ma60 = maAt(i, 60)
        val above = (if (c > ma5) 1 else 0) + (if (c > ma10) 1 else 0) +
            (if (c > ma20) 1 else 0) + (if (c > ma60) 1 else 0)
        val ma20Prev = maAt(i - 5, 20)
        val ma20s = if (ma20Prev > 0) ma20 / ma20Prev - 1.0 else 0.0

        var s = 0.0
        s += ln(if (one) W_ONE[1] else W_ONE[0])
        s += ln(
            when {
                vr <= 1.0 -> W_VR[0]; vr <= 1.5 -> W_VR[1]; vr <= 2.5 -> W_VR[2]; else -> W_VR[3]
            }
        )
        s += ln(
            when {
                pos <= 0.2 -> W_POS[0]; pos <= 0.4 -> W_POS[1]; pos <= 0.6 -> W_POS[2]
                pos <= 0.8 -> W_POS[3]; else -> W_POS[4]
            }
        )
        s += ln(
            when {
                r60 <= -0.30 -> W_R60[0]; r60 <= -0.15 -> W_R60[1]; r60 <= 0.0 -> W_R60[2]
                r60 <= 0.15 -> W_R60[3]; r60 <= 0.40 -> W_R60[4]; else -> W_R60[5]
            }
        )
        s += ln(
            when {
                amp <= 0.03 -> W_AMP[0]; amp <= 0.05 -> W_AMP[1]; amp <= 0.08 -> W_AMP[2]; else -> W_AMP[3]
            }
        )
        s += ln(
            when {
                dn == 0 -> W_DN[0]; dn <= 2 -> W_DN[1]; dn <= 4 -> W_DN[2]; else -> W_DN[3]
            }
        )
        s += ln(
            when {
                above <= 1 -> W_ABOVE[0]; above == 2 -> W_ABOVE[1]
                above == 3 -> W_ABOVE[2]; else -> W_ABOVE[3]
            }
        )
        s += ln(
            when {
                ma20s <= -0.02 -> W_MA20S[0]; ma20s <= 0.0 -> W_MA20S[1]
                ma20s <= 0.02 -> W_MA20S[2]; else -> W_MA20S[3]
            }
        )
        // 归一：log 合计范围约 -3.2~6.3 → 0~100
        return ((s + 3.2) / 9.5 * 100.0).toInt().coerceIn(0, 100)
    }

    private fun ln(x: Double): Double = kotlin.math.ln(if (x <= 0.0) 0.0001 else x)

    private fun sectorStats(records: List<com.chin.stockanalysis.strategy.backtest.SectorDailyRecordEntity>): Map<String, Sec> {
        if (records.isEmpty()) return emptyMap()
        val byKey = records.groupBy { it.sectorCode }
        val out = HashMap<String, Sec>()
        for ((key, rows) in byKey) {
            val sorted = rows.sortedBy { it.date }
            val last = sorted.lastOrNull() ?: continue
            val tail = sorted.takeLast(6)
            var v = 1.0
            for (i in max(1, tail.size - 5) until tail.size) {
                v *= 1.0 + tail[i].changePct / 100.0
            }
            val ret5 = (v - 1.0) * 100.0
            val hot = last.isHot == "S" || last.isHot == "A" ||
                last.rank in 1..10 || last.consecutiveHotDays >= 2
            val sec = Sec(
                key = key, name = last.sectorName.ifBlank { key }, ret5 = ret5,
                rank = last.rank, hot = hot, hotScore = last.hotScore
            )
            out[key] = sec
            if (last.sectorName.isNotBlank()) out[last.sectorName] = sec
        }
        return out
    }

    private fun bestSector(
        code: String,
        triplesByCode: Map<String, List<StockSectorTriple>>,
        stats: Map<String, Sec>
    ): Sec? {
        val list = triplesByCode[code].orEmpty()
        val candidates = list.mapNotNull { stats[it.sector_key] ?: stats[it.sector_name] }
        if (candidates.isNotEmpty()) {
            return candidates.maxWithOrNull(
                compareBy<Sec> { it.hot }.thenBy { it.ret5 }.thenByDescending { -it.rank }
            )
        }
        val tags = BoardIndex.tagsOf(code)
        if (tags.isNotEmpty()) {
            val name = tags.first()
            return Sec(name, name, 0.0, 999, false, 0.0)
        }
        return null
    }

    private fun marketOf(index: List<DailySnapshotEntity>?): String {
        if (index == null || index.size < 25) return "未知"
        val c = index.last().close
        val m20 = ma(index, 20)
        val m60 = ma(index, 60)
        return when {
            c > m20 && m20 > m60 -> "强势"
            c < m20 && m20 > 0 && m20 < m60 -> "弱势"
            else -> "震荡"
        }
    }

    private fun ma(bars: List<DailySnapshotEntity>, n: Int): Double {
        if (bars.size < n || n <= 0) return 0.0
        return bars.takeLast(n).sumOf { it.close } / n
    }

    private fun turnoverOf(bars: List<DailySnapshotEntity>): Double {
        val last = bars.lastOrNull()?.turnoverRate ?: 0.0
        if (last > 0) return last
        val tail = bars.takeLast(3).filter { it.turnoverRate > 0 }
        return if (tail.isEmpty()) 0.0 else tail.sumOf { it.turnoverRate } / tail.size
    }

    private fun volRatioOf(bars: List<DailySnapshotEntity>): Double {
        if (bars.size < 7) return 0.0
        val cur = bars.last().volume.toDouble()
        val avg = bars.subList(bars.size - 6, bars.size - 1).map { it.volume.toDouble() }.average()
        return if (avg > 0) cur / avg else 0.0
    }

    private fun positionOf(bars: List<DailySnapshotEntity>, n: Int): Double {
        if (bars.size < 2) return 0.0
        val w = bars.takeLast(min(n, bars.size))
        val hi = w.maxOf { it.high }
        val lo = w.minOf { it.low }
        if (hi <= lo) return 0.5
        return ((w.last().close - lo) / (hi - lo)).coerceIn(0.0, 1.0)
    }

    private fun normalizeCode(code: String): String {
        val s = code.trim().lowercase()
        if (s.length > 6) return s
        if (s.length != 6 || !s.all { it.isDigit() }) return s
        return when (s[0]) {
            in "56" -> "sh$s"
            in "013" -> "sz$s"
            '4', '8', '9' -> "bj$s"
            else -> "sz$s"
        }
    }

    private fun bare(code: String): String =
        code.removePrefix("sh").removePrefix("sz").removePrefix("bj")

    private fun isMainBoard(code: String): Boolean {
        val c = code.lowercase()
        return !(c.startsWith("sz300") || c.startsWith("sz301") ||
            c.startsWith("sh688") || c.startsWith("sh689") || c.startsWith("bj"))
    }
}
