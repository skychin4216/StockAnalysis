package com.chin.stockanalysis.strategy.topology.nodes

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.analysis.TechTags
import com.chin.stockanalysis.strategy.topology.core.BaseNode
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import com.chin.stockanalysis.strategy.topology.pipelines.TrendClassGate
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * ## ETF 低位低吸三节点（usecase: etf_dip · pipeline: etf_dip_pipeline.xml）
 *
 * 与三周期同构的「XML DAG 单一事实源」双端方案：
 * 规则/参数放在 app/src/main/assets/usecases/etf_dip_pipeline.xml，
 * APK（本文件）与 app/src/main/assets/usecases/usecase_pipeline.py
 * （Python 引擎，XML DAG 主线：与 XML 同居 assets/usecases 单一事实源）
 * 各按 XML 执行，
 * 任何参数改动只改 XML，双端行为自动一致。
 *
 * 数据源 = 本地 etf_cache.json（13 只 ETF + sh000300 前复权日K，
 * PC 盘后推送/桥拉，与 smalltools/_etf_cache.json 同一份结构）。
 *
 * 规则出处：smalltools/_etf_buy.py v0.3 dip_buy（OOS 11/11 全胜, FULL 55 笔 85.5%）：
 *   距60日高回撤 -25%~-12% + RSI6<30 + 年线上方 close>MA250
 *   + 止跌确认（收阳 或 RSI6 拐头）+ 收盘非前5日新低
 *   + 沪深300 结构多头门控(close>MA20>MA60)；离场 tp+2%/sl-6%/30 日
 *
 * stageOutputs：
 *   - n_etf_gate    JSONObject {ok, date, note, available}
 *   - n_etf_signal  JSONObject {as_of, rows:[{code,name,close,dd60,rsi6,...dip,dip_ok,watch_ok}]}
 *   - n_etf_exit    JSONObject {generated_at, as_of, gate, signal_today, approach, strategy, exit}
 *
 * 2026-09-10 双端口径统一：技术假设摘要（SAR/MACD/OBV/跌后K）与趋势图列统一走公共
 * [TechTags]；趋势图列由「均线简版」升级为与 PC `_etf_trend_label→_trend_match_3way`
 * 完全同口径的完整打分版（形态库经 [TechTags.toCandles] 还原后复用）。
 */

/** 本地 ETF 行情缓存读取（external files 优先=最新推送，internal 兜底） */
object EtfCacheStore {
    private const val FILE_NAME = "etf_cache.json"
    @Volatile private var cachedKey: String? = null
    @Volatile private var cached: JSONObject? = null

    @Synchronized
    fun load(context: Context): JSONObject? {
        val files = listOfNotNull(context.getExternalFilesDir(null), context.filesDir)
            .map { File(it, FILE_NAME) }
            .filter { it.isFile }
        if (files.isEmpty()) return null
        val key = files.joinToString("|") { "${it.absolutePath}:${it.lastModified()}" }
        if (cachedKey == key) return cached
        for (f in files) {
            try {
                val text = f.readText()
                if (text.isNotBlank()) {
                    val j = JSONObject(text)
                    if (j.length() > 0) {
                        cachedKey = key
                        cached = j
                        return j
                    }
                }
            } catch (e: Exception) {
                Log.w("EtfCacheStore", "解析失败 ${f.absolutePath}: ${e.message}")
            }
        }
        cachedKey = key
        cached = null
        return null
    }

    /** 判断某 code 是否为指数（不可买，仅门控/基准） */
    fun isIndexCode(code: String): Boolean = code.startsWith("sh000") || code.startsWith("sz399")

    fun closesOf(ent: JSONObject): List<Double>? {
        val snaps = ent.optJSONArray("snaps") ?: return null
        if (snaps.length() == 0) return null
        return (0 until snaps.length()).mapNotNull { i ->
            snaps.optJSONObject(i)?.optDouble("close", Double.NaN)?.takeIf { !it.isNaN() }
        }
    }
}

/** 阶段1：沪深300 结构多头门控（close>MA20>MA60）—— 大盘不弱才出手 */
class EtfGateNode(
    private val indexCode: String = "sh000300",
    private val maFast: Int = 20,
    private val maSlow: Int = 60,
    private val minSnapshots: Int = 60
) : BaseNode<Any, JSONObject>("etf_gate", "沪深300结构多头门控", NodeType.DATA_SOURCE) {

    override suspend fun execute(context: PipelineContext, input: Any): JSONObject {
        val db = try { StockDatabase.getInstance(context.androidContext) } catch (_: Exception) { null }
        // 主信号：合成大盘态（上证+深证成指+科创50+创业板 加权投票），系统性急杀/空头直接关门
        val composite = try {
            db?.let { com.chin.stockanalysis.strategy.trade.MarketComposite.compositeRegime(it) }
        } catch (_: Exception) { null }
        if (composite != null && composite != com.chin.stockanalysis.strategy.trade.MarketRegime.OSCILLATION) {
            val ok = composite == com.chin.stockanalysis.strategy.trade.MarketRegime.UPTREND
            val date = try { db?.dailySnapshotDao()?.getAvailableDates(1)?.firstOrNull() ?: "" } catch (_: Exception) { "" }
            val note = "合成大盘态=${composite.name}（上证+深证成指+科创50+创业板 加权）" + if (ok) "" else "，低吸暂停"
            context.log(nodeId, if (ok) "✅ $note" else "⛔ $note")
            return JSONObject().put("ok", ok).put("date", date)
                .put("state", if (ok) "bull" else if (composite == com.chin.stockanalysis.strategy.trade.MarketRegime.CRASH) "bear" else "mixed")
                .put("note", note).put("available", true)
        }
        // 震荡态或合成态不可得 → 退回沪深300 结构多头门控（保守兜底，保留原逻辑）
        val cache = EtfCacheStore.load(context.androidContext)
        val ent = cache?.optJSONObject(indexCode)
        val snaps = ent?.optJSONArray("snaps")
        if (ent == null || snaps == null || snaps.length() < minSnapshots) {
            val note = if (cache == null)
                "本地无 ETF 行情缓存(etf_cache.json)，请先推送/同步行情"
            else "$indexCode 数据不足（${snaps?.length() ?: 0} 根 < $minSnapshots）"
            context.log(nodeId, "⚠ $note")
            return JSONObject().put("ok", false).put("available", cache != null).put("date", "").put("note", note)
        }
        val closes = (0 until snaps.length()).map { TechTags.num(snaps.optJSONObject(it).optDouble("close")) }
        val maF = TechTags.sma(closes, maFast)
        val maS = TechTags.sma(closes, maSlow)
        // 2026-09-09 修复：门控只判【最新交易日】是否结构多头（close>MA20>MA60）。
        val j = snaps.length() - 1
        if (j >= maSlow && closes[j] > maF[j] && maF[j] > maS[j]) {
            val note = "沪深300 close(${fmt0(closes[j])})>MA$maFast(${fmt0(maF[j])})>MA$maSlow(${fmt0(maS[j])})"
            context.log(nodeId, "✅ $note @ ${snaps.optJSONObject(j).optString("date")}")
            return JSONObject().put("ok", true).put("date", snaps.optJSONObject(j).optString("date"))
                .put("state", "bull").put("note", note).put("available", true)
        }
        val lastDate = snaps.optJSONObject(snaps.length() - 1).optString("date")
        val bear = j >= maSlow && closes[j] < maF[j] && maF[j] < maS[j]
        val note = if (bear)
            "沪深300 空头排列 close(${fmt0(closes[j])})<MA$maFast(${fmt0(maF[j])})<MA$maSlow(${fmt0(maS[j])})"
        else if (j >= maSlow)
            "沪深300 均线纠缠（未呈多头排列）MA$maFast(${fmt0(maF[j])}) MA$maSlow(${fmt0(maS[j])})"
        else "沪深300 数据不足（< $maSlow 根），门控无法判定"
        context.log(nodeId, "⛔ $note（截至 $lastDate），低吸暂停")
        return JSONObject().put("ok", false).put("date", lastDate)
            .put("state", if (bear) "bear" else "mixed").put("note", note).put("available", true)
    }

    private fun fmt0(v: Double): String = String.format(Locale.US, "%.0f", v)
}

/** 阶段2：ETF 低位低吸信号扫描（dip_buy v0.3，规则参数取自 XML config） */
class EtfDipSignalNode(
    private val ddLo: Double = -25.0,
    private val ddHi: Double = -12.0,
    private val rsiMax: Double = 30.0,
    private val requireAbove250: Boolean = true,
    private val upCloseOrRsiTurn: Boolean = true,
    private val notNew5: Boolean = true,
    private val ddWin: Int = 60,
    private val maYear: Int = 250,
    private val minSnapshots: Int = 900,
    private val watchDdMax: Double = -8.0,
    private val watchRsiMax: Double = 45.0
) : BaseNode<JSONObject, JSONObject>("etf_dip_signal", "ETF低位低吸信号扫描", NodeType.FACTOR_COMPUTE) {

    override suspend fun execute(context: PipelineContext, input: JSONObject): JSONObject {
        val gate = input ?: JSONObject()
        val gateOk = gate.optBoolean("ok", false)
        val cache = EtfCacheStore.load(context.androidContext)
        if (cache == null) {
            context.log(nodeId, "✗ 本地无 ETF 行情缓存，无法本地执行 etf_dip usecase")
            throw IllegalStateException(
                "本地无 ETF 行情缓存(etf_cache.json)。请先在 PC 盘后推送行情，或连接 PC 拉取后重试。"
            )
        }
        // 领涨指数偏好：顺势给"领涨指数对应 ETF"打标，供下游优先选入
        val leadEtfs = try {
            com.chin.stockanalysis.strategy.trade.MarketComposite.leadingEtfs(
                StockDatabase.getInstance(context.androidContext)
            ).toSet()
        } catch (_: Exception) { emptySet<String>() }
        val rows = JSONArray()
        var asOf: String? = null
        val it = cache.keys()
        while (it.hasNext()) {
            val code = it.next()
            if (EtfCacheStore.isIndexCode(code)) continue
            val ent = cache.optJSONObject(code) ?: continue
            val snaps = ent.optJSONArray("snaps") ?: continue
            if (snaps.length() < minSnapshots) continue
            val row = scanRow(context, snaps, code, ent.optString("name").ifBlank { code }, gateOk, leadEtfs) ?: continue
            val d = row.optString("date", "")
            if (d > (asOf ?: "")) asOf = d
            rows.put(row)
        }
        val leadN = (0 until rows.length()).count { rows.optJSONObject(it).optBoolean("lead") }
        val out = JSONObject()
        out.put("as_of", asOf ?: "")
        out.put("rows", rows)
        context.log(nodeId, "✓ 扫描完成：${rows.length()} 只 ETF（数据截至 $asOf，领涨指数偏好 $leadN 只）")
        return out
    }

    private fun scanRow(context: PipelineContext, snaps: JSONArray, code: String, name: String, gateOk: Boolean, leadSet: Set<String>): JSONObject? {
        val n = snaps.length()
        val closes = ArrayList<Double>(n)
        val opens = ArrayList<Double>(n)
        val highs = ArrayList<Double>(n)
        val lows = ArrayList<Double>(n)
        val vols = ArrayList<Double>(n)
        val dates = ArrayList<String>(n)
        for (i in 0 until n) {
            val s = snaps.optJSONObject(i)
            closes.add(TechTags.num(s.optDouble("close")))
            opens.add(TechTags.num(s.optDouble("open")))
            highs.add(TechTags.num(s.optDouble("high")))
            lows.add(TechTags.num(s.optDouble("low")))
            vols.add(TechTags.num(s.optDouble("volume")))
            dates.add(s.optString("date"))
        }
        val i = n - 1
        if (i < maxOf(maYear, ddWin)) return null
        val c = closes[i]
        val maY = TechTags.sma(closes, maYear)[i]
        val r6 = TechTags.rsi(closes, 6)
        val r6v = r6[i]
        val r6p = if (i >= 1) r6[i - 1] else r6v
        val start = maxOf(0, i - ddWin + 1)
        val run = closes.subList(start, i + 1)
        val dd60 = (c / (run.maxOrNull() ?: c) - 1.0) * 100.0
        val above250 = c > maY
        val upClose = c > opens[i]
        val rsiTurn = r6v > r6p
        val notNew5 = c > (if (i >= 5) closes.subList(i - 5, i).minOrNull() ?: c else c)
        val dipOk = dd60 >= ddLo && dd60 <= ddHi && r6v < rsiMax &&
            (!requireAbove250 || above250) &&
            (!upCloseOrRsiTurn || upClose || rsiTurn) &&
            (!notNew5 || notNew5)
        val watchOk = !dipOk && dd60 <= watchDdMax && r6v < watchRsiMax && above250
        // 2026-09-09：技术假设摘要列（口径对齐 PC _technicals.rich_tag）
        val sarT = TechTags.sarText(closes, highs, lows)
        val macdT = TechTags.macdText(closes)
        val obvT = TechTags.obvText(closes, vols) ?: "OBV走平"
        val kT = TechTags.klineDesc(closes, i)
        val row = JSONObject()
        row.put("code", code)
        row.put("name", name)
        row.put("date", dates[i])
        row.put("close", round(c, 3))
        row.put("dd60", round(dd60, 2))
        row.put("rsi6", round(r6v, 1))
        row.put("sar", sarT)
        row.put("macd", macdT)
        row.put("obv", obvT)
        row.put("kline", kT)
        row.put("above250", above250)
        row.put("up_close", upClose)
        row.put("rsi_turn", rsiTurn)
        row.put("not_new5", notNew5)
        row.put("gate", gateOk)
        row.put("dip", (dipOk || watchOk) && gateOk)   // 仅门控开时才视为可买信号（UI 绿标）；2026-10-11 watch 票一并并入低吸候选
        row.put("dip_ok", dipOk)
        row.put("watch_ok", watchOk)
        // 领涨指数偏好标记：该 ETF 跟踪的指数当前领涨 → 顺势优先选入
        row.put("lead", leadSet.contains(code))
        // 2026-09-10 新增：趋势图列（方向 + 经典K线形态），与 PC 引擎 usecase_pipeline 同列名
        row.put("trend", trendLabel(closes, opens, highs, lows))
        return row
    }

    /** 趋势图（2026-09-10 · 口径统一）：『↑上涨·早晨之星 / →中性 / ↓下跌·三乌鸦』。
     *
     * 与 PC 引擎 `usecase_pipeline._etf_trend_label → _trend_match_3way` 完全同口径：
     * 复用 [TrendClassGate] 的完整三类打分（均线结构/MA20斜率/5日动量/形态库/企稳破位），
     * 经 [TechTags.toCandles] 把 JSON 数值序列还原成 K 线实体后走同一形态库，
     * 不再使用旧「均线排列简版」（会与 PC 出现方向/形态名不一致）。 */
    private fun trendLabel(closes: List<Double>, opens: List<Double>,
                           highs: List<Double>, lows: List<Double>): String {
        if (closes.size < 30) return "—"
        val m = TrendClassGate.classify(TechTags.toCandles("etf", closes, opens, highs, lows))
        val arrow = when (m.label) {
            "上涨" -> "↑"; "下跌" -> "↓"; else -> "→"
        }
        val nm = m.bull ?: m.bear ?: ""
        return if (nm.isEmpty()) "$arrow${m.label}" else "$arrow${m.label}·$nm"
    }

    private fun round(v: Double, digits: Int): Double {
        val m = Math.pow(10.0, digits.toDouble())
        return Math.round(v * m) / m
    }
}

/** 阶段3：离场策略 + 发布口径打包（tp/sl/hold 发布参数取自 XML） */
class EtfExitPolicyNode(
    // 2026-10-27：默认出场改 +6%/-3%（原 +2%/-6% 胜率68%但期望 -0.53%，
    // 依据 smalltools/_etf_fund_stat.py 出场扫描；XML 里同值）
    private val tp: Double = 6.0,
    private val sl: Double = -3.0,
    private val hold: Int = 30,
    /** 2026-10-27：用户「每天可低吸的太多」→ 由 8/12 收到 3/5，并加质量分门槛 */
    private val topApproach: Int = 3,
    private val topWatch: Int = 5,
    private val minScore: Double = 55.0,
    private val strategyText: String = ""
) : BaseNode<JSONObject, JSONObject>("etf_exit_policy", "ETF低吸离场策略与发布打包", NodeType.ENRICHMENT) {

    override suspend fun execute(context: PipelineContext, input: JSONObject): JSONObject {
        val gate = context.stageOutputs["n_etf_gate"] as? JSONObject ?: JSONObject()
        // 2026-10-11：消费埋伏三信号（n_sector_ambush / n_etf_ambush / n_cyclical_ambush 的 rows），
        // 与 ETF 低吸候选做「持仓代码重叠 / 板块名」匹配，命中则标记 ambush_match 并优先排序。
        val ambushCodes = LinkedHashSet<String>()
        val ambushSectors = LinkedHashSet<String>()
        for (stage in listOf("n_sector_ambush", "n_etf_ambush", "n_cyclical_ambush")) {
            val jo = context.getStageOutput<JSONObject>(stage)
            val rows = jo?.optJSONArray("rows") ?: continue
            for (i in 0 until rows.length()) {
                val r = rows.optJSONObject(i) ?: continue
                val c = r.optString("code", "").replace(Regex("^(sh|sz|bj)"), "")
                if (c.isNotBlank()) ambushCodes.add(c)
                val sec = r.optString("sector", "")
                if (sec.isNotBlank()) ambushSectors.add(sec)
            }
        }
        val etfHolds = buildEtfHoldMap(context)
        // 显式从 n_etf_signal 读信号（不依赖 DAG 多前驱时的主 input 解析，避免误把 ambush 扫描输出当信号）
        val signal = context.stageOutputs["n_etf_signal"] as? JSONObject ?: input ?: JSONObject()
        val asOf = signal.optString("as_of", "")
        val rows = signal.optJSONArray("rows") ?: JSONArray()
        val approach = ArrayList<JSONObject>()
        val watch = ArrayList<JSONObject>()
        val matched = StringBuilder()
        for (i in 0 until rows.length()) {
            val r = rows.optJSONObject(i) ?: continue
            if (ambushCodes.isNotEmpty() || ambushSectors.isNotEmpty()) {
                val (hit, n) = ambushHit(r, etfHolds, ambushCodes, ambushSectors)
                if (hit) {
                    r.put("ambush_match", true)
                    r.put("ambush_hits", n)
                    matched.append("${r.optString("name")}(${r.optString("code")})×$n ")
                }
            }
            when {
                r.optBoolean("dip") -> approach.add(r)
                r.optBoolean("watch_ok") -> watch.add(r)
            }
        }
        // 埋伏命中优先（同档再按 dd60 升序）
        approach.sortWith(compareByDescending<JSONObject> { it.optBoolean("ambush_match", false) }.thenBy { it.optDouble("dd60", 0.0) })
        watch.sortWith(compareByDescending<JSONObject> { it.optBoolean("ambush_match", false) }.thenBy { it.optDouble("dd60", 0.0) })
        if (matched.isNotEmpty()) {
            context.log(nodeId, "🎯 埋伏共振加权 ETF：${matched.toString().trim()}")
        } else if (ambushCodes.isNotEmpty()) {
            context.log(nodeId, "ℹ️ 埋伏三信号 ${ambushCodes.size} 只，无与 ETF 持仓重叠")
        }
        // 2026-10-27：低吸「质量分」+ 分档输出（用户：每天可低吸的太多了）
        //   分 = 回撤深度30 + RSI 25 + 非5日新低15 + 收阳10 + RSI拐头10 + 领涨10 + 埋伏共振15
        //   dip 且 ≥minScore → signal_today（只取 topApproach 只）；其余（含 watch 档）→ approach
        val signalToday = JSONArray()
        val watchArr = JSONArray()
        for (r in approach) {
            r.put("tier", "buy")
            r.put("dip_score", r1(dipScore(r)))
        }
        for (r in watch) {
            r.put("tier", "watch")
            r.put("dip_score", r1(dipScore(r)))
        }
        val strong = approach.filter { dipScore(it) >= minScore }
            .sortedWith(compareByDescending { dipScore(it) })
        val weak = approach.filter { dipScore(it) < minScore } + watch
        strong.take(topApproach).forEach { signalToday.put(it) }
        weak.sortedWith(compareByDescending { dipScore(it) })
            .take(topWatch).forEach { watchArr.put(it) }
        context.log(nodeId, "低吸分档：强信号 ${strong.size} 只→取 ${signalToday.length()}；" +
            "观察 ${weak.size} 只→取 ${watchArr.length()}（minScore=${minScore.toInt()}）")

        val now = SimpleDateFormat("yyyy-MM-dd", Locale.US).format(Date())
        val payload = JSONObject()
        payload.put("generated_at", now)
        payload.put("as_of", asOf)
        payload.put("gate", gate)
        payload.put("signal_today", signalToday)
        payload.put("approach", watchArr)
        payload.put("strategy", strategyText.ifBlank {
            "v0.3 dip_buy: 距60日高回撤-25%~-12% + RSI6小于30 + 年线上方" +
                " + 收阳/RSI拐头 + 非5日新低 + 沪深300结构多头门控(参数见 etf_dip_pipeline.xml)"
        })
        payload.put("exit", JSONObject().put("tp", tp).put("sl", sl).put("hold", hold))
        return payload
    }

    /**
     * 低吸质量分（0~100，2026-10-27 新增）——用来把「一屏几十只」压成真正值得做的几只。
     *
     * 口径（与 PC `usecase_pipeline._etf_dip_score` 完全一致）：
     *   回撤深度 30（越深越好，超过 -25% 说明是真崩，不再加分）
     * + RSI6 25（越低越好）
     * + 非 5 日新低 15（已止跌，不接飞刀）
     * + 当日收阳 10 / RSI 拐头 10（企稳确认）
     * + 领涨指数偏好 10 / 埋伏共振 15
     */
    private fun dipScore(r: JSONObject): Double {
        var s = 0.0
        val dd = r.optDouble("dd60", 0.0)
        s += when {
            dd <= -20 -> 30.0
            dd <= -16 -> 24.0
            dd <= -12 -> 18.0
            dd <= -8 -> 8.0
            else -> 0.0
        }
        val r6 = r.optDouble("rsi6", 50.0)
        s += when {
            r6 < 20 -> 25.0
            r6 < 25 -> 20.0
            r6 < 30 -> 14.0
            r6 < 40 -> 6.0
            else -> 0.0
        }
        if (r.optBoolean("not_new5", false)) s += 15.0
        if (r.optBoolean("up_close", false)) s += 10.0
        if (r.optBoolean("rsi_turn", false)) s += 10.0
        if (r.optBoolean("lead", false)) s += 10.0
        if (r.optBoolean("ambush_match", false)) s += 15.0
        return minOf(100.0, s)
    }

    private fun r1(v: Double): Double = Math.round(v * 10) / 10.0

    /** ETF code → 前 N 重仓代码（来自 EtfHoldingsStore / _etf_holdings.json）。 */
    private fun buildEtfHoldMap(context: PipelineContext): Map<String, List<String>> {
        val d = EtfHoldingsStore.load(context.androidContext) ?: return emptyMap()
        val fundArr = d.optJSONArray("funds") ?: return emptyMap()
        val map = HashMap<String, List<String>>()
        for (i in 0 until fundArr.length()) {
            val f = fundArr.optJSONObject(i) ?: continue
            val code = f.optString("code", "").replace(Regex("^(sh|sz|bj)"), "")
            val top = f.optJSONArray("top") ?: continue
            val holds = ArrayList<String>()
            for (k in 0 until top.length()) {
                val c = top.optJSONObject(k)?.optString("code", "")?.replace(Regex("^(sh|sz|bj)"), "") ?: continue
                if (c.isNotBlank()) holds.add(c)
            }
            if (code.isNotBlank()) map[code] = holds
        }
        return map
    }

    /** ETF 候选是否命中埋伏：①任一重仓股在 ambush 命中代码集；②ETF 名含 ambush 板块名。 */
    private fun ambushHit(
        r: JSONObject, etfHolds: Map<String, List<String>>,
        ambushCodes: Set<String>, ambushSectors: Set<String>
    ): Pair<Boolean, Int> {
        val code = r.optString("code", "").replace(Regex("^(sh|sz|bj)"), "")
        val holds = etfHolds[code] ?: emptyList()
        val n = holds.count { it in ambushCodes }
        if (n > 0) return true to n
        val name = r.optString("name", "")
        if (ambushSectors.any { it.isNotBlank() && name.contains(it) }) return true to 1
        return false to 0
    }
}
