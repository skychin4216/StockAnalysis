package com.chin.stockanalysis.strategy.trade

import android.content.Context
import com.chin.stockanalysis.news.NewsFactorEntity
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.backtest.SectorDailyRecordEntity
import com.chin.stockanalysis.strategy.topology.nodes.PhaseAlgo
import com.chin.stockanalysis.util.BoardIndex
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import kotlin.math.abs

/**
 * ## 📡 雷达 TOP10 —— **APK 纯本机实现**。
 *
 * 2026-11-08 用户口径：「雷达板块只使用 apk 的数据，PC 的抄底候选大概率是亏的」。
 * 五路输入全部改为本机，不再读任何 PC 下发文件：
 *
 * | 来源 | 本机数据 | 加分 |
 * |---|---|---|
 * | 抄底 | `daily_snapshot` 全池扫连跌/超跌 + **大盘/科创50 闸门** + 跌势衰竭 | 15×闸门系数 |
 * | ETF持仓 | **assets 内置** `data/etf_holdings.json` 只取清单与共持数，pos60 由本机日线现算 | 14~26 |
 * | 高息 | `filesDir/dividend_local.json`（本机 `DividendScanner`） | 10~30 |
 * | 本机低吸 | 本机日线算 60 日回撤 + RSI6 | 10~22 |
 * | 涨停震荡 | 近 2~5 日涨停 + 后续良性震荡 + MA5 不下行；叠加热点板块/概念/新闻 | 10~34 + 热点≤15 |
 *
 * ⑥ 趋势加分同样用本机日线现算（MA5/10/20/60，只加不扣）。
 * 打分：基础 50 + 各路加分 + 多路共振（每多一路 +8）+ 趋势，上限 99，取前 N。
 * ⚠ 纯展示层排序，不参与也不改动任何选股链路。
 *
 * ## 2026-11-08 抄底路优化（用户口径）
 * 「熊市突然从最高点下跌、反弹几次后可能连跌十几次都不反弹，纯连跌博反弹赌博太大，
 * 需要配合上证或者科创50（科技相关）」。因此：
 * 1. **指数分档**：主板票看上证 `sh000001`，科技票（300/301/688）看科创50 `sh000688`，
 *    各算 `PhaseAlgo.state3`（跌透/中线/强势）与 `trend3`（上/下/平）。
 * 2. **企稳判定**：站上 MA20 / 近 3 日不再创 20 日新低且收阳 / 放量长下影承接，三者之一。
 * 3. **硬关**：指数空头排列（`trend3=下`）且未企稳 → **整路抄底关闭**（连跌十几根也不进雷达）。
 *    依据 `docs/量化统计与算法手册.md §16/§17`：冰点当天抢 5 日胜率仅 57.2%、破低率
 *    81.7%；跌透（指数近 5 日≤-4%）后再吸 65.4%，跌透+指数>MA20 更优。
 * 4. **软系数**：跌透且企稳 ×1.0；跌透未企稳 ×0.5；中线站上 MA20 ×0.8；中线偏弱 ×0.4；
 *    强势 ×0.6（强势市场超跌反弹力度弱）。系数只作用于抄底路加分。
 * 5. **个股跌势衰竭**：闸门系数 <1 时，个股还须命中 ≥2 个衰竭信号
 *    （缩量止跌 / 近 3 日不新低 / RSI6 拐头 / 长下影收阳），否则跳过。
 *
 * 闸门摘要写进 [lastGateNote]，雷达页状态行展示，便于看出「为什么候选变少了」。
 */
object AmbushRank {

    /** 2026-12-05 用户口径：抄底必须叠加共振（≥3），候选从几十只砍到个位数。 */
    const val DIP_REQUIRE_RESO = true

    /** 2026-12-05 用户口径：**所有**埋伏来源（抄底/ETF低吸/高息/雷达）统一要求共振≥3。 */
    const val RESO_ALL_AMBUSH = true

    /** 最近一次聚合的指数闸门摘要（供雷达页状态行显示）。 */
    @Volatile
    var lastGateNote: String = ""
    /** 入池/展示计数（2026-12-04：解释「命中 N 只为什么只显示 M 只」） */
    var lastCountNote: String = ""

    data class Row(
        val code: String,
        val name: String,
        val score: Double,
        val price: Double,
        val zone: String,
        val reason: String,
        val sources: List<String>,
        /** 兼容旧字段（原 PC 连板提示），本机自算恒为空。纯展示，不参与打分。 */
        val limitHint: String = "",
        val trendBonus: Double = 0.0,
        val trendLabel: String = "",
        /** 2026-11-16：当日共振买信号数（>=3 才进 top10，见 rank 的 filter）。 */
        val resonanceBuy: Int = 0,
        /** 2026-12-01：回测定级（S共振 / A热点 / B震荡 / C观察），与「共振」列并列保留。 */
        val level: String = "C观察",
        val levelRank: Int = 0,
        /** 2026-12-09：逐票巡诊（D+1~D+5 最高价判定），纯展示不参与打分。 */
        val patrol: String = ""
    )

    private class Acc(val code: String) {
        var name: String = ""
        var price: Double = 0.0
        var trendBonus: Double = 0.0
        var trendLabel: String = ""
        val hits = mutableListOf<Triple<String, String, Double>>()
        val sources = mutableListOf<String>()

        fun add(src: String, why: String, bonus: Double) {
            if (src !in sources) sources.add(src)
            hits.add(Triple(src, why, bonus))
        }
    }

    /** 本机全池日线算出的精简指标，避免把 700 只 × 90 根 Entity 常驻内存。 */
    private data class M(
        val code: String,
        val bare: String,
        val name: String,
        val price: Double,
        val streak: Int,
        val drop: Double,
        val rsi6: Double,
        val pos60: Double,
        val trend: Double,
        val trendLabel: String,
        /** 跌势衰竭信号个数 0~4：缩量止跌 / 近3日不新低 / RSI6拐头 / 长下影收阳。 */
        val exhaust: Int,
        /** 2026-11-16：当日同指标共振买信号数（与详情页红圈/埋伏同算法，>=3 才算共振）。 */
        val resonanceBuy: Int = 0,
        /** 2026-12-01：涨停后良性震荡判定（仅涨停震荡路使用）。 */
        val consolidation: Consolidation? = null,
        /** 2026-12-01：本机热点板块/概念/新闻加分。 */
        val heat: HeatInfo = HeatInfo()
        , /** 2026-12-04：首板质量分（plain +3 / 上行 -1.5 / 缓升 -2.5 / 良性震荡 +2）。 */
        val limitDelta: Double = 0.0
        , /** 2026-12-05：ATR 止盈价（3×ATR）。 */
        val atrTp: Double = 0.0
        , /** 2026-12-05：ATR 止损价（1.5×ATR）。 */
        val atrSl: Double = 0.0
        , /** 2026-12-05：A 方案事件仓（plain 首板 + 良性震荡 + 低位）加分。 */
        val eventBonus: Double = 0.0
        , /** 2026-12-04：REG 监管距离（0/1/2；2 禁止新开）。 */
        val regInfo: com.chin.stockanalysis.strategy.dragon.RegGateAlgo.Info =
            com.chin.stockanalysis.strategy.dragon.RegGateAlgo.Info(0, 0, null)
    )

    /** 指数闸门：主板看上证，科技票看科创50。scale=0 表示整路抄底关闭。 */
    private data class IdxGate(
        val name: String,
        val state: String,
        val trend: String,
        val scale: Double,
        val note: String
    )

    /** 涨停后良性震荡判定结果（2026-12-01 用户口径：涨停 → 数日震荡/5日线向上）。 */
    private data class Consolidation(val age: Int, val score: Double, val label: String)

    /** 本机热点索引（Room + assets，不含 PC 推送包）。 */
    private data class HeatData(
        val stockSectors: Map<String, List<Pair<String, String>>> = emptyMap(),
        val sectorHeatKey: Map<String, Double> = emptyMap(),
        val sectorHeatName: Map<String, Double> = emptyMap(),
        val newsByCode: Map<String, Int> = emptyMap(),
        val newsBySector: Map<String, Int> = emptyMap(),
        val newsByTag: Map<String, Int> = emptyMap()
    )

    private data class HeatInfo(val label: String = "", val bonus: Double = 0.0)

    /**
     * 2026-12-01 用户点名样本回放（手册 §149，7 只龙头候选 / fwd5 / 连续事件去重）：
     * S=共振+板块热点（n=26，胜率73.1%，PF2.05）；
     * A=涨停震荡+板块热点（n=19，胜率57.9%，PF2.02）；
     * B=共振单条件或涨停震荡单条件；C=其它。
     * 四项叠加（共振+震荡+热点+强于板块）仅 n=1，不能定级；新闻热点未做历史回放，不加级。
     */
    private fun levelOf(resonance: Int, consolidated: Boolean, hot: Boolean): Pair<String, Int> = when {
        resonance >= 3 && hot -> "S共振热点" to 4
        consolidated && hot -> "A震荡热点" to 3
        resonance >= 3 -> "B共振" to 2
        consolidated -> "B震荡" to 2
        else -> "C观察" to 0
    }

    private fun isIndexCode(code: String): Boolean = when (code) {
        "sh000001", "sh000688", "sh000300", "sh000016", "sz399001", "sz399006", "sz399300" -> true
        else -> false
    }

    /** 收盘价序列的 MA(n)，endExclusive 为右开区间端点。 */
    private fun maAt(c: List<Double>, endExclusive: Int, n: Int): Double {
        if (n <= 0 || endExclusive < n || endExclusive > c.size) return Double.NaN
        var s = 0.0
        for (i in endExclusive - n until endExclusive) s += c[i]
        return s / n
    }

    /**
     * 近 2~5 个交易日内有过涨停，且涨停后没有破位、中枢不下的「良性震荡」。
     * 用 `FirstLimitGate.luFlags` 同口径判涨停（主板 9.7 / 双创 19.5 / 北交 29.5），
     * 只做雷达展示打分，不进任何选股 DAG。
     */
    private fun consolidationOf(bars: List<DailySnapshotEntity>, code: String): Consolidation? {
        if (bars.size < 30) return null
        val c = bars.map { it.close }
        if (c.any { it <= 0.0 }) return null
        val lu = FirstLimitGate.luFlags(bars, code)
        val last = c.lastIndex
        val from = maxOf(5, last - 5)
        var li = -1
        for (i in from until last - 1) if (lu[i]) li = i   // 取窗口内最后一次涨停；之后不再有板
        if (li < 0) return null
        val age = last - li
        if (age !in 2..5) return null

        val limitLow = bars[li].low
        val limitClose = c[li]
        if (limitLow <= 0.0 || limitClose <= 0.0) return null
        val after = bars.subList(li + 1, last + 1)
        // 硬过滤：破涨停日低点、深跌破涨停收盘、连续新低都不算良性
        if (after.any { it.low <= 0.0 || it.low < limitLow * 0.98 }) return null
        val closes = after.map { it.close }
        if ((closes.minOrNull() ?: 0.0) < limitClose * 0.94) return null
        val center = closes.average()
        if (center < limitClose * 0.96) return null

        val ma5Now = maAt(c, last + 1, 5)
        val ma5Prev = maAt(c, last, 5)
        val ma5Limit = maAt(c, li + 1, 5)
        if (ma5Now.isNaN() || ma5Prev.isNaN() || ma5Limit.isNaN()) return null
        // 「五日线震荡向上」：MA5 当日不下行、且中枢不低于涨停日 MA5；收盘不深跌破 MA5
        if (ma5Now < ma5Prev * 0.998 || ma5Now < ma5Limit * 0.995) return null
        if (c[last] < ma5Now * 0.96) return null
        val firstHigh = after.first().high
        if (firstHigh > 0.0 && after.last().high < firstHigh * 0.94) return null

        var score = 10.0 + age * 2.0
        val ma5Up = ma5Now > ma5Limit
        if (ma5Up) score += 4.0
        if (c[last] >= ma5Now) score += 3.0
        if (closes.all { it >= limitClose * 0.98 }) score += 3.0
        val hi = after.maxOf { it.high }
        val lo = after.minOf { it.low }
        val range = if (lo > 0.0) (hi / lo - 1.0) * 100.0 else 99.0
        // 振幅越大越不像「良性震荡」：窄幅加分、宽幅扣分，但不硬剔除整体向上的强势票
        if (range <= 10.0) score += 4.0
        else if (range <= 15.0) score += 2.0
        else if (range > 20.0) score -= 6.0
        else score -= 3.0
        val avgVol = after.map { it.volume.toDouble() }.average()
        if (bars[li].volume > 0 && avgVol <= bars[li].volume * 0.85) score += 2.0
        if (c[last] >= closes.first()) score += 2.0

        val label = "涨停后${age}日良性震荡 · ${if (ma5Up) "5日线向上" else "5日线走平"}" +
            " · 中枢%.1f%% · 振幅%.1f%%".format((center / limitClose - 1.0) * 100.0, range)
        return Consolidation(age, maxOf(0.0, minOf(score, 34.0)), label)
    }

    private fun heatOfSectorRecord(r: SectorDailyRecordEntity): Double {
        val base = when (r.isHot.trim().uppercase()) {
            "S" -> 10.0
            "A" -> 8.0
            "B" -> 5.0
            else -> r.hotScore.coerceIn(0.0, 4.0)
        }
        return base + minOf(4, r.consecutiveHotDays.coerceAtLeast(0)).toDouble() +
            (if (r.changePct > 0) 1.0 else 0.0)
    }

    /** 一次性读入本机热度索引：板块日记录 + 成分映射 + BoardIndex 概念 + 活跃利好新闻。 */
    private suspend fun loadHeat(ctx: Context, db: StockDatabase?): HeatData {
        if (db == null) return HeatData()
        BoardIndex.ensure(ctx.applicationContext)

        val stockSectors = HashMap<String, MutableList<Pair<String, String>>>()
        val triples = runCatching { db.sectorStockDao().getAllStockSectorTriples() }
            .getOrDefault(emptyList())
        for (t in triples) {
            val bare = t.stock_code.takeLast(6)
            if (bare.length != 6) continue
            val pair = t.sector_key to t.sector_name
            val list = stockSectors.getOrPut(bare) { mutableListOf() }
            if (pair !in list) list.add(pair)
        }

        val records = runCatching { db.sectorDailyRecordDao().getRecentDays(3) }
            .getOrDefault(emptyList())
        val dates = records.map { it.date }.distinct().sorted().takeLast(3)
        val weights = HashMap<String, Double>()
        for ((i, d) in dates.withIndex()) weights[d] = 0.5 + 0.25 * i   // 越近权重越高
        val heatKey = HashMap<String, Double>()
        val heatName = HashMap<String, Double>()
        for (r in records) {
            val v = heatOfSectorRecord(r) * (weights[r.date] ?: 0.5)
            if (v <= 0.0) continue
            heatKey[r.sectorCode] = maxOf(heatKey[r.sectorCode] ?: 0.0, v)
            heatName[r.sectorName] = maxOf(heatName[r.sectorName] ?: 0.0, v)
        }

        val newsByCode = HashMap<String, Int>()
        val newsBySector = HashMap<String, Int>()
        val newsByTag = HashMap<String, Int>()
        val news: List<NewsFactorEntity> = runCatching { db.newsFactorDao().getActiveBullish(120) }
            .getOrDefault(emptyList())
        for (n in news) {
            val v = n.impactStrength.coerceIn(0, 100)
            if (v < 50) continue
            if (n.stockCode.isNotBlank()) {
                val bare = n.stockCode.takeLast(6)
                newsByCode[bare] = maxOf(newsByCode[bare] ?: 0, v)
            }
            if (n.sector.isNotBlank()) {
                newsBySector[n.sector] = maxOf(newsBySector[n.sector] ?: 0, v)
            }
            for (tag in n.tags.split(',', '，').map { it.trim() }.filter { it.length >= 2 }) {
                newsByTag[tag] = maxOf(newsByTag[tag] ?: 0, v)
            }
        }
        return HeatData(stockSectors, heatKey, heatName, newsByCode, newsBySector, newsByTag)
    }

    /** 热点加分：板块热度/连热 + 概念 tag + 本机利好新闻，总加分封顶 15。 */
    private fun heatInfoOf(code: String, bare: String, name: String, heat: HeatData): HeatInfo {
        if (isIndexCode(code)) return HeatInfo()
        val boardTags = (BoardIndex.tagsOf(code) + BoardIndex.tagsOf(bare)).distinct()
        val pairs = heat.stockSectors[bare].orEmpty().toMutableList()
        for (tag in boardTags) {
            if (pairs.none { it.second == tag }) pairs.add("" to tag)
        }

        var best = 0.0
        val labels = LinkedHashSet<String>()
        for ((key, sname) in pairs) {
            var v = 0.0
            if (key.isNotBlank()) v = maxOf(v, heat.sectorHeatKey[key] ?: 0.0)
            if (sname.isNotBlank()) {
                v = maxOf(v, heat.sectorHeatName[sname] ?: 0.0)
                if (v <= 0.0) {
                    for ((hk, hv) in heat.sectorHeatName) {
                        if (hk.isBlank()) continue
                        if (sname.contains(hk) || hk.contains(sname)) v = maxOf(v, hv)
                    }
                }
            }
            if (v <= 0.0) continue
            val label = sname.ifBlank { key }
            if (v > best + 0.05) {
                best = v
                labels.clear()
                labels.add(label)
            } else if (labels.size < 2) {
                labels.add(label)
            }
        }

        var newsBest = heat.newsByCode[bare] ?: 0
        var newsLabel = if (newsBest > 0) "利好新闻" else ""
        val names = (pairs.map { it.second } + boardTags + name).filter { it.isNotBlank() }
        for ((sec, v) in heat.newsBySector) {
            if (v > newsBest && names.any { it.contains(sec) || sec.contains(it) }) {
                newsBest = v
                newsLabel = "新闻:$sec"
            }
        }
        for ((tag, v) in heat.newsByTag) {
            if (v > newsBest && names.any { it.contains(tag) || tag.contains(it) }) {
                newsBest = v
                newsLabel = "新闻:$tag"
            }
        }

        val bonus = minOf(15.0, best * 0.8 + (if (newsBest >= 50) minOf(5.0, newsBest / 20.0) else 0.0))
        if (bonus < 2.0) return HeatInfo()
        val parts = mutableListOf<String>()
        if (labels.isNotEmpty()) parts.add("热点:" + labels.joinToString("/"))
        if (newsLabel.isNotBlank()) parts.add(newsLabel)
        return HeatInfo(parts.joinToString(" · "), bonus)
    }

    private fun isTech(bare: String): Boolean =
        bare.startsWith("300") || bare.startsWith("301") || bare.startsWith("688")

    /**
     * 趋势加分（原 PC `_ambush_rank._trend_of` 同口径）：MA5>MA10>MA20>MA60 且 MA20 上行 → 12；
     * MA5>MA20 且 MA20 上行 → 8；站上 MA20 且 MA20 上行 → 5。均线没走顺 = 0，**不扣分**。
     */
    fun trendOf(bars: List<DailySnapshotEntity>): Pair<Double, String> {
        if (bars.size < 65) return 0.0 to ""
        val c = bars.map { it.close }
        fun ma(off: Int, n: Int): Double {
            val end = c.size - off
            if (end - n < 0) return Double.NaN
            var s = 0.0
            for (i in end - n until end) s += c[i]
            return s / n
        }
        val ma5 = ma(0, 5)
        val ma10 = ma(0, 10)
        val ma20 = ma(0, 20)
        val ma60 = ma(0, 60)
        val prev20 = ma(5, 20)
        if (ma5.isNaN() || ma10.isNaN() || ma20.isNaN() || ma60.isNaN() || prev20.isNaN()) return 0.0 to ""
        val up20 = ma20 > prev20
        val price = c.last()
        return when {
            ma5 > ma10 && ma10 > ma20 && ma20 > ma60 && up20 -> 12.0 to "趋势多头"
            ma5 > ma20 && up20 -> 8.0 to "均线向上"
            price > ma20 && up20 -> 5.0 to "站上MA20"
            else -> 0.0 to ""
        }
    }

    /** 近 6 日涨跌额口径的 RSI；skip=1 取前一日，用于判 RSI6 拐头。 */
    private fun rsi6(c: List<Double>, skip: Int = 0): Double {
        val end = c.size - skip
        if (end < 7) return 50.0
        var up = 0.0
        var dn = 0.0
        for (i in end - 6 until end) {
            val d = c[i] - c[i - 1]
            if (d > 0) up += d else dn -= d
        }
        val s = up + dn
        return if (s <= 0) 50.0 else up / s * 100
    }

    /** 个股跌势衰竭信号数（0~4），弱市里用来过滤「还在阴跌的接飞刀」。 */
    private fun exhaustOf(bars: List<DailySnapshotEntity>, streak: Int, c: List<Double>): Int {
        if (bars.size < 25) return 0
        val last = bars.last()
        var n = 0
        // ① 缩量止跌：连跌段均量 / 更早 20 日均量 <= 0.9
        if (streak >= 3) {
            val seg = bars.takeLast(streak).map { it.volume }.average()
            val prior = bars.dropLast(streak).takeLast(20).map { it.volume }.average()
            if (prior > 0 && seg / prior <= 0.9) n++
        }
        // ② 近 3 日不再创前 20 日新低
        val recent3 = bars.takeLast(3)
        val priorLows = bars.dropLast(3).takeLast(20).map { it.low }
        val minPrior = priorLows.minOrNull() ?: Double.MAX_VALUE
        if (recent3.all { it.low > minPrior }) n++
        // ③ RSI6 拐头
        if (rsi6(c, 0) > rsi6(c, 1)) n++
        // ④ 长下影 + 收阳（下方有买盘承接）
        val body = abs(last.close - last.open)
        val lower = minOf(last.open, last.close) - last.low
        if (last.close >= last.open && lower >= body * 1.5) n++
        return n
    }

    /**
     * 指数闸门。bars 必须**日期升序**且 ≥25 根；`getByCode` 返回倒序，调用方需 sortedBy。
     * 熊市空头排列且未企稳 → scale=0，整路抄底关闭，避免「连跌十几次也不反弹」。
     */
    private fun indexGate(name: String, bars: List<DailySnapshotEntity>): IdxGate {
        if (bars.size < 25) {
            return IdxGate(name, "中线", "平", 0.4, "$name 指数数据不足，抄底路降档")
        }
        val b = PhaseAlgo.barsOf(bars)
        val st = PhaseAlgo.state3(b)
        val kc = PhaseAlgo.trend3(b)
        val last = bars.last()
        val c = last.close
        val m20 = st.ma20 ?: c
        val sunYang = last.close > last.open

        // 企稳三选一：站上 MA20 / 近3日不新低且收阳 / 放量长下影承接
        val recent3 = bars.takeLast(3)
        val minPrior = bars.dropLast(3).takeLast(20).minOfOrNull { it.low } ?: Double.MAX_VALUE
        val noNewLow = recent3.all { it.low > minPrior }
        val v5 = bars.dropLast(1).takeLast(5).map { it.volume }.average()
        val body = abs(last.close - last.open)
        val lower = minOf(last.open, last.close) - last.low
        val volSupport = v5 > 0 && last.volume >= v5 * 1.3 && lower >= body * 1.5 && sunYang
        val stabilized = c > m20 || (noNewLow && sunYang) || volSupport

        val (scale, why) = when {
            kc.label == "下" && !stabilized ->
                0.0 to "空头排列且未企稳，连跌反弹博弈风险大 → 抄底路关闭"
            st.label == "跌透" && stabilized ->
                1.0 to "跌透后企稳，弱势期低吸胜率最高"
            st.label == "跌透" ->
                0.5 to "跌透但未企稳，只给半档"
            st.label == "强势" ->
                0.6 to "强势市场超跌反弹力度弱，降档"
            c > m20 ->
                0.8 to "中线且站上MA20"
            else ->
                0.4 to "中线偏弱，谨慎"
        }
        val note = "$name ${st.label}/${kc.label} 近5日%.1f%% → 抄底×%.1f（%s）".format(st.chg5, scale, why)
        return IdxGate(name, st.label, kc.label, scale, note)
    }

    private fun readJson(f: File): JSONObject? = try {
        if (f.exists() && f.length() > 2L) JSONObject(f.readText()) else null
    } catch (_: Exception) {
        null
    }

    /** 只读 APK 内置 ETF 持仓清单（**不看 filesDir 里 PC 推的覆盖副本**）。 */
    private fun builtInEtfHoldings(ctx: Context): JSONObject? = try {
        ctx.assets.open("data/etf_holdings.json").bufferedReader().use { JSONObject(it.readText()) }
    } catch (_: Exception) {
        null
    }

    /**
     * @param mainBoardOnly 2026-11-16：仅主板模式下由 Fragment 传入 —— 最终 take 前剔除
     *   创业板/科创板/北交所，保证凑满 top 只全是主板票（否则 UI 过滤后 TOP 会不满 10）。
     */
    /** 2026-12-05：ATR 归一化止盈/止损（3×ATR / 1.5×ATR，与 PC atr_exit 同式）。 */
    private fun atrExit(bars: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>,
                        tpMult: Double = 3.0, slMult: Double = 1.5): Pair<Double, Double>? {
        val n = 14
        if (bars.size < n + 2) return null
        var sum = 0.0
        for (k in bars.size - n until bars.size) {
            val h = bars[k].high
            val l = bars[k].low
            val pc = bars[k - 1].close
            if (h <= 0.0 || l <= 0.0 || pc <= 0.0) return null
            sum += maxOf(h - l, Math.abs(h - pc), Math.abs(l - pc))
        }
        val atr = sum / n
        val c = bars.last().close
        if (c <= 0.0) return null
        return (c + tpMult * atr) to maxOf(0.01, c - slMult * atr)
    }

    suspend fun rank(ctx: Context, top: Int = 10, mainBoardOnly: Boolean = false): List<Row> = withContext(Dispatchers.IO) {
        val db = runCatching { StockDatabase.getInstance(ctx) }.getOrNull()
        val dao = db?.dailySnapshotDao()

        // ── ⓪a 指数闸门（主板=上证 / 科技=科创50）──
        val shGate = indexGate(
            "上证",
            runCatching { dao?.getByCode("sh000001", 70) ?: emptyList() }
                .getOrDefault(emptyList()).sortedBy { it.date }
        )
        val kcGate = indexGate(
            "科创50",
            runCatching { dao?.getByCode("sh000688", 70) ?: emptyList() }
                .getOrDefault(emptyList()).sortedBy { it.date }
        )
        lastGateNote = "${shGate.note} ｜ ${kcGate.note}"
        fun gateFor(bare: String): IdxGate = if (isTech(bare)) kcGate else shGate

        // ── ⓪c 本机热点索引（板块日记录 + 成分 + 概念 assets + 利好新闻），只读一次 ──
        val heatData = loadHeat(ctx, db)

        // ── ⓪b 一次全池扫描，本机算出所有后续要用的指标 ──
        val metrics = LinkedHashMap<String, M>()   // bare 6 位 -> 指标
        if (dao != null) {
            val codes = runCatching { dao.getAllCodes() }.getOrDefault(emptyList())
            for (code in codes) {
                val desc = runCatching { dao.getByCode(code, 90) }.getOrDefault(emptyList())
                if (desc.size < 25) continue
                val bars = desc.sortedBy { it.date }
                val c = bars.map { it.close }
                val last = c.last()
                if (last <= 0) continue
                val chg = bars.map { it.changePct }
                // 连跌天数：从最新往前数收阴，平盘不打断、收阳即停，上限 15
                var streak = 0
                for (i in chg.size - 1 downTo 0) {
                    if (chg[i] < 0) streak++ else if (chg[i] > 0) break
                    if (streak >= 15) break
                }
                val baseIdx = (c.size - 1 - streak).coerceAtLeast(0)
                val drop = if (streak > 0 && c[baseIdx] > 0) (last / c[baseIdx] - 1) * 100 else 0.0
                val max60 = c.takeLast(60).maxOrNull() ?: last
                val pos60 = if (max60 > 0) (last / max60 - 1) * 100 else 0.0
                val (tb, tl) = trendOf(bars)
                val bare = code.takeLast(6)
                // 2026-11-16：当日共振买信号数（与详情页红圈/共振埋伏完全同算法：
                // 2026-11-18：买卖共振统一走 TechChartKit.barsOf + resonanceOf（唯一入口，
                // 与详情页/埋伏/回测同口径，不再用 ResonanceAlgo.toBars + raw 分裂）。
                var resonanceBuy = 0
                try {
                    val tbars = com.chin.stockanalysis.strategy.trade.ui.TechChartKit.barsOf(bars)
                    val outcome = com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.evaluate(
                        tbars, com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Sig.values().toSet())
                    if (outcome != null) {
                        val (bm, sm) = com.chin.stockanalysis.strategy.trade.ui.TechChartKit
                            .rawResonanceCounts(outcome, tbars.size)
                        val lastIdx = tbars.size - 1
                        // 2026-12-26 信号日细化：当日买共振>=3 且当天无卖点（同日卖点→买点失效）
                        val b = bm[lastIdx] ?: 0
                        val s = sm[lastIdx] ?: 0
                        val ok = (s == 0 && b >= 3)
                        if (ok) resonanceBuy = b
                    }
                } catch (_: Exception) { }
                val consolidation = consolidationOf(bars, code)
                // 热点现在也参与级别判定（A热点），不能再只在涨停震荡命中时才算
                val heat = heatInfoOf(code, bare, bars.last().name, heatData)
                metrics[bare] = M(
                    code = code, bare = bare, name = bars.last().name, price = last,
                    streak = streak, drop = drop, rsi6 = rsi6(c), pos60 = pos60,
                    trend = tb, trendLabel = tl, exhaust = exhaustOf(bars, streak, c),
                    limitDelta = com.chin.stockanalysis.strategy.dragon.LimitQualityAlgo.delta(bars, code),
                    atrTp = atrExit(bars)?.first ?: 0.0,
                    atrSl = atrExit(bars)?.second ?: 0.0,
                    eventBonus = if (com.chin.stockanalysis.strategy.dragon.LimitQualityAlgo
                            .delta(bars, code) >= 5.0 && pos60 <= -20.0) 10.0 else 0.0,
                    regInfo = com.chin.stockanalysis.strategy.dragon.RegGateAlgo.of(bars, code),
                    resonanceBuy = resonanceBuy,
                    consolidation = consolidation, heat = heat
                )
            }
        }

        val pool = LinkedHashMap<String, Acc>()
        fun put(bare: String, name: String, price: Double, src: String, why: String, bonus: Double) {
            // 共振是埋伏的必要条件：抄底/ETF低吸/高息 三路统一闸（共振路本身已 >=3，不受影响）
            if (RESO_ALL_AMBUSH && src != "共振埋伏") {
                val mm = metrics[bare]
                if (mm == null || mm.resonanceBuy < 3) return
            }
            val a = pool.getOrPut(bare) { Acc(bare) }
            if (a.name.isBlank() && name.isNotBlank()) a.name = name
            if (a.price <= 0 && price > 0) a.price = price
            a.add(src, why, bonus)
        }

        // ── ① 本机抄底（连跌 / 超跌）+ 指数闸门 + 跌势衰竭 ──
        val dip = metrics.values.filter { m ->
            m.streak >= 5 ||
                (m.streak >= 4 && m.drop >= 10 && m.rsi6 <= 30) ||
                (m.streak >= 4 && m.drop >= 8)
        }.sortedBy { it.drop }.take(40)
        for (m in dip) {
            if (DIP_REQUIRE_RESO && m.resonanceBuy < 3) continue   // 抄底叠加共振
            val g = gateFor(m.bare)
            if (g.scale <= 0.0) continue                       // 熊市阴跌未企稳：整路关闭
            if (g.scale < 1.0 && m.exhaust < 2) continue       // 弱市必须有跌势衰竭
            val cat = when {
                m.streak >= 4 && m.drop >= 10 && m.rsi6 <= 30 -> "超跌"
                m.streak >= 5 -> "连跌"
                else -> "短线连跌"
            }
            val bonus = 15.0 * g.scale * (if (m.exhaust >= 2) 1.0 else 0.9)
            put(
                m.bare, m.name, m.price, "抄底",
                "$cat ${m.streak}连跌 段跌%.1f%% RSI6=%.1f ｜ ${g.name}${g.state}/${g.trend} ×%.1f 衰竭%d/4"
                    .format(m.drop, m.rsi6, g.scale, m.exhaust),
                bonus
            )
        }

        // ── ② ETF 持仓低位：清单来自 APK 内置 assets，pos60 由本机日线现算 ──
        builtInEtfHoldings(ctx)?.optJSONObject("stocks")?.let { stocks ->
            val keys = stocks.keys()
            while (keys.hasNext()) {
                val key = keys.next()
                val bare = key.takeLast(6)
                val m = metrics[bare] ?: continue
                if (m.pos60 > -25) continue
                val v = stocks.optJSONObject(key) ?: continue
                val n = v.optInt("n", 0)
                var bonus = if (m.pos60 <= -35) 20.0 else 14.0
                var why = "距60高%.1f%%(本机)".format(m.pos60)
                if (n >= 2) {
                    bonus += 6
                    why += " ${n}只ETF共持"
                }
                put(bare, v.optString("name").ifBlank { m.name }, m.price, "ETF持仓", why, bonus)
            }
        }

        // ── ③ 高息（本机 DividendScanner 结果，不回落 PC 包；PB/现金流/周期分级以 PC 为准，可降级）──
        val sLowCodes = CyclicalLowPosition.sCodes(ctx)
        val pcGrades = CyclicalLowPosition.gradeMap(ctx)
        readJson(File(ctx.filesDir, "dividend_local.json"))
            ?.optJSONArray("rows")?.let { rows ->
                for (i in 0 until rows.length()) {
                    val r = rows.optJSONObject(i) ?: continue
                    val c6 = r.optString("code").takeLast(6)
                    val isSLow = c6 in sLowCodes
                    val g = pcGrades[c6] ?: r.optString("grade")
                    val st = r.optString("state")
                    if (g != "S" && g != "A" && !st.contains("入场")) continue
                    val dy = r.optDouble("div_yield", 0.0)
                    var bonus = when (g) {
                        "S" -> 25.0
                        "A" -> 18.0
                        else -> 10.0
                    }
                    if (isSLow) bonus += 8.0
                    if (dy >= 5) bonus += 5
                    put(
                        r.optString("code").takeLast(6), r.optString("name"),
                        r.optDouble("price", 0.0), "高息",
                        "股息%.2f%% %s%s".format(dy, st.ifBlank { g },
                            if (isSLow) " " + CyclicalLowPosition.S_MARK else ""), bonus
                    )
                }
            }

        // ── ④ 本机低吸（60 日回撤 + RSI6），替代 PC 下发的 etf_live_picks.json ──
        val signal = metrics.values.filter { m -> m.pos60 in -25.0..-12.0 && m.rsi6 < 30 }
            .sortedBy { it.rsi6 }.take(40)
        val signalSet = HashSet<String>()
        for (m in signal) {
            signalSet.add(m.bare)
            put(
                m.bare, m.name, m.price, "本机低吸",
                "回撤60日%.1f%% RSI6=%.1f".format(m.pos60, m.rsi6), 22.0
            )
        }
        metrics.values.filter { m ->
            m.bare !in signalSet && m.pos60 in -12.0..-8.0 && m.rsi6 < 40
        }.sortedBy { it.rsi6 }.take(15).forEach { m ->
            put(
                m.bare, m.name, m.price, "本机低吸",
                "接近低吸区 回撤%.1f%%".format(m.pos60), 10.0
            )
        }

        // ── ⑤ 涨停后良性震荡（2026-12-01 用户口径）：近 2~5 日涨停 + 后续震荡/5日线向上 + 热点共振 ──
        val luOsc = metrics.values.filter { it.consolidation != null }
            .sortedWith(compareByDescending<M> { it.heat.bonus }
                .thenByDescending { it.consolidation!!.score }
                .thenBy { it.consolidation!!.age })
            .take(40)
        for (m in luOsc) {
            val c = m.consolidation ?: continue
            val g = gateFor(m.bare)
            val hotText = if (m.heat.label.isNotBlank()) " · ${m.heat.label}" else ""
            put(
                m.bare, m.name, m.price, "涨停震荡",
                c.label + hotText + " · ${g.name}${g.state}/${g.trend}",
                c.score + m.heat.bonus
            )
        }

        // ── ⑥ 趋势加分 + 名称/现价兜底（复用 ⓪ 的结果，不再查库）──
        for ((bare, a) in pool) {
            val m = metrics[bare] ?: continue
            a.trendBonus = m.trend
            a.trendLabel = m.trendLabel
            if (a.price <= 0) a.price = m.price
            if (a.name.isBlank() || a.name == bare) {
                // 2026-12-04：本机无该票日线时，用 PC 备选池 names 映射兜底（修「只有代码没有名称」）
                a.name = m.name.ifBlank {
                    com.chin.stockanalysis.strategy.data.CandidatePool.nameOf(ctx, a.code) ?: bare
                }
            }
        }

        // 2026-11-16 用户口径：共振信号(>=3)优先；若共振票不足 top 数，
        // 用「现有评分方案最高且未入选」的票补足（不强行留空）。
        // 实现：把"是否共振"作为第一排序键（共振在前），其余按原评分 —— 取 top 即自动补足。
        pool.values.map { a ->
            val m = metrics[a.code.takeLast(6)]
            val rb = m?.resonanceBuy ?: 0
            val lv = levelOf(rb, m?.consolidation != null, (m?.heat?.bonus ?: 0.0) >= 2.0)
            var score = 50.0 + a.hits.sumOf { it.third } + a.trendBonus + (m?.limitDelta ?: 0.0) + (m?.eventBonus ?: 0.0)
            val _reg = m?.regInfo ?: com.chin.stockanalysis.strategy.dragon.RegGateAlgo.Info(0, 0, null)
            if (_reg.reg == 1) score -= 8.0
            if (_reg.reg >= 2) score -= 25.0
            val extra = a.sources.size - 1
            if (extra > 0) score += 8.0 * extra
            if (rb >= 3) score += 6.0   // 共振强加分（已 filter，这里拉开档内顺序）
            Row(
                code = a.code,
                name = a.name.ifBlank { com.chin.stockanalysis.strategy.data.CandidatePool.nameOf(ctx, a.code) ?: a.code },
                score = minOf(score, 99.0),
                price = a.price,
                zone = if (a.price > 0) "%.2f~%.2f".format(a.price * 0.98, a.price * 1.02) else "—",
                reason = buildString {
                    append(a.hits.joinToString(" · ") { "${it.first}(${it.second})" })
                    if (a.trendLabel.isNotBlank()) {
                        append(" · 趋势+%d(%s)".format(a.trendBonus.toInt(), a.trendLabel))
                    }
                    if (rb >= 3) append(" · 🔥共振%d".format(rb))
                    if ((m?.limitDelta ?: 0.0) != 0.0) append(" · 首板质量%+.1f".format(m!!.limitDelta))
                    if ((m?.atrTp ?: 0.0) > 0.0) append(" ｜ATR止盈 %.2f / 止损 %.2f".format(m!!.atrTp, m!!.atrSl))
                    if ((m?.eventBonus ?: 0.0) > 0.0) append(" · 🎯事件仓(A)")
                    val _rl = _reg.label()
                    if (_rl.isNotBlank()) append(" · ").append(_rl)
                },
                sources = a.sources,
                trendBonus = a.trendBonus,
                trendLabel = a.trendLabel,
                resonanceBuy = rb,
                level = lv.first, levelRank = lv.second
            )
        }.let { all ->
            // 2026-11-16：仅主板模式在排序前剔除非主板（保证 TOP 满额全是主板票）
            if (mainBoardOnly) all.filter { r ->
                when (r.code.takeLast(6).take(3)) {
                    "600", "601", "603", "605", "000", "001", "002", "003" -> true
                    else -> false
                }
            } else all
        }.sortedWith(
            // 2026-12-01：级别优先（S共振 > A热点 > B震荡 > C观察），
            // 同级内仍按共振数、评分、多路共振数排——原「共振最高级」口径未变，只是细化为四级。
            compareByDescending<Row> { it.levelRank }
                .thenByDescending { it.resonanceBuy }
                .thenByDescending { it.score }
                .thenByDescending { it.sources.size }
                .thenBy { it.code }
        ).take(top.coerceAtLeast(1)).let { picked ->
            lastCountNote = "入池 %d 只（全池 %d）→ 展示 %d 只".format(pool.size, metrics.size, minOf(picked.size, top))
            // 2026-11-16：若仍不足 top，从全池 metrics 补足（共振优先→主板优先→低位优先）
            if (picked.size >= top) return@let picked
            val have = picked.map { it.code.takeLast(6) }.toSet()
            val fill = metrics.values
                .filter { it.bare !in have }
                .sortedWith(compareByDescending<M> {
                    levelOf(it.resonanceBuy, it.consolidation != null, it.heat.bonus >= 2.0).second
                }
                    .thenByDescending { it.resonanceBuy }
                    // 主板票优先：与 mainBoardOnly 同口径，防 UI 过滤后 TOP 不满
                    .thenByDescending { (it.bare[0] == '6' && it.bare[1] == '0') || it.bare[0] == '0' }
                    .thenBy { it.pos60 }   // 低位优先（pos60 越小越接近低点，埋伏口径）
                    .thenBy { it.bare })
                .take(top - picked.size)
                .map { m ->
                    val lv = levelOf(m.resonanceBuy, m.consolidation != null, m.heat.bonus >= 2.0)
                    Row(
                        code = m.code,
                        name = m.name.ifBlank {
                            com.chin.stockanalysis.strategy.data.CandidatePool.nameOf(ctx, m.code) ?: m.code
                        },
                        price = m.price,
                        score = 50.0 + m.trend + if (m.resonanceBuy >= 3) 6.0 else 0.0,
                        zone = if (m.price > 0) "%.2f~%.2f".format(m.price * 0.98, m.price * 1.02) else "—",
                        reason = "全池补充" + if (m.resonanceBuy >= 3) " · 🔥共振%d".format(m.resonanceBuy) else "",
                        sources = listOf("全池"),
                        trendBonus = m.trend, trendLabel = m.trendLabel,
                        resonanceBuy = m.resonanceBuy,
                        level = lv.first, levelRank = lv.second
                    )
                }
            // 2026-12-05：出榜即记快照，供本地统计（D+1~D+5）
            val all = picked + fill
            runCatching { RadarLocalStats.record(ctx, all.map { it.code }) }
            // 2026-12-09：修「有的票价格停在旧交易日」——先按需补数，再用每日快照末根覆盖旧源价。
            runCatching { SnapshotRefresher.refresh(ctx, all.map { it.code }) }
            val fresh = all.map { r ->
                val px = runCatching { dao?.getByCode(r.code, 1)?.firstOrNull()?.close }.getOrDefault(0.0) ?: 0.0
                if (px > 0.0) r.copy(price = px) else r
            }
            val tracks = runCatching { RadarLocalStats.track(ctx, fresh.map { it.code }) }
                .getOrDefault(emptyMap())
            fresh.map { r -> r.copy(patrol = RadarLocalStats.patrolText(tracks[r.code.takeLast(6)])) }
        }
    }
}
