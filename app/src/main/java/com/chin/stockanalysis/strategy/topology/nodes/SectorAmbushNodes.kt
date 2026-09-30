package com.chin.stockanalysis.strategy.topology.nodes

import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.topology.core.BaseNode
import com.chin.stockanalysis.strategy.topology.core.NodeType
import com.chin.stockanalysis.strategy.topology.core.PipelineContext
import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.abs

/**
 * ## 热门板块「埋伏」节点（双端之一：APK 侧）
 *
 * 规则/参数在 assets/usecases/sector_ambush_pipeline.xml，与 AutoQuant Python 引擎共用同一 XML
 * （单一事实源）。设计参考公开的行业轮动 + 主力吸筹形态研究：
 *   ① 先选板块再选个股：行业/题材轮动是 A 股最稳定的规律之一（资金从弱板块流向强板块）；
 *   ② 启动形态：连续 2~3 根阳线（刚启动，不追已连涨多日的高位票）；
 *   ③ 趋势确认：close > MA5 > MA10 > MA20 且 MA20 抬升；
 *   ④ 主力埋伏三证据：梯量温和放量（既非无量也非天量出货）、OBV 上行、启动前缩量洗盘不破 MA20；
 *   ⑤ 位置不高：距 60 日高点回撤 -25% ~ -1%（既不破位也不追高）。
 *
 * - n_ambush_signal  JSONObject {as_of, hotSectors[], rows[], scanned}
 * - n_ambush_exit    JSONObject {as_of, hotSectors, signal_today, scanned, strategy, exit{tp,sl,hold}}
 */
private const val AMB_TAG = "SectorAmbush"

/** 热门板块统计（节点内部使用） */
private data class AmbSector(
    val code: String,
    val name: String,
    val hotDays: Int,
    val inflow: Double,
    val avgChg: Double,
    val score: Double
)

/** 阶段1：热门板块埋伏信号扫描（universe=hot_sector|etf，2026-09-17） */
class SectorAmbushSignalNode(
    private val topSectors: Int = 10,
    /** 2026-09-18 用户需求：叠加「资金净流入远超流出」板块数（净流入>0 按净额降序）。 */
    private val inflowSectors: Int = 10,
    private val bullMin: Int = 2,
    private val bullMax: Int = 3,
    private val maShort: Int = 5,
    private val maMid: Int = 10,
    private val maLong: Int = 20,
    private val volExpand: Double = 1.2,
    private val volExpandMax: Double = 3.0,
    private val requireObvUp: Boolean = true,
    private val requireWash: Boolean = true,
    private val ddWin: Int = 60,
    private val dd60Lo: Double = -25.0,
    private val dd60Hi: Double = -1.0,
    private val minSnapshots: Int = 60,
    private val scanCap: Int = 400,
    private val topN: Int = 10,
    private val lookbackDays: Int = 20,
    /** 候选池：hot_sector=板块热度Top5（默认）；etf=全部行业/主题ETF前五重仓 */
    private val universe: String = "hot_sector",
    private val industryOnly: Boolean = true,
    private val baseThemes: String = "宽基",
    private val excludeStar: Boolean = true,
    private val minETF: Int = 1,
    // 个股趋势闸（2026-09-30 用户需求）：现价 ≥ MA(trendGateMA) 且 20 日动量 ≥ trendGateMinMom20%
    private val trendGateMA: Int = 60,
    private val trendGateMinMom20: Double = -6.0
) : BaseNode<Any, JSONObject>("sector_ambush_signal", "热门板块埋伏信号扫描", NodeType.FACTOR_COMPUTE) {

    private val CYCLICAL_KEYWORDS = listOf("煤炭", "银行", "有色", "钢铁", "化工", "化肥", "航运", "港口", "水泥", "建材",
        "房地产", "地产", "证券", "券商", "工程机械", "专用设备", "石油", "石化", "电力", "燃气",
        "机场", "船舶", "锂", "矿", "稀土", "铜", "铝", "钴", "镍", "黄金", "资源", "能源", "运输", "基建", "采掘")

    override suspend fun execute(context: PipelineContext, input: Any): JSONObject {
        if (universe.equals("etf", ignoreCase = true)) {
            return executeEtf(context)
        }
        if (universe.equals("cyclical", ignoreCase = true)) {
            return executeCyclical(context)
        }
        val db = StockDatabase.getInstance(context.androidContext)
        val out = JSONObject().put("as_of", "").put("rows", JSONArray())
            .put("scanned", 0).put("hotSectors", JSONArray())

        // ── ① 热门板块：读 sector_daily_record 近 lookbackDays 日 ──
        val records = try {
            db.sectorDailyRecordDao().getRecentDays(lookbackDays)
        } catch (e: Exception) {
            Log.w(AMB_TAG, "读取板块记录失败: ${e.message}")
            emptyList()
        }
        if (records.isEmpty()) {
            context.log(nodeId, "⚠️ 无板块历史数据（sector_daily_record 为空），无法定位热门板块，跳过埋伏扫描")
            return out
        }
        val ranked = records.groupBy { it.sectorCode }.map { (code, recs) ->
            val name = recs.firstOrNull()?.sectorName ?: code
            val hotDays = recs.count { it.isHot == "S" || it.isHot == "A" }
            val inflow = recs.sumOf { it.mainNetInflow }
            val avgChg = recs.map { it.changePct }.average()
            val comp = recs.map { it.compositeScore }.maxOrNull() ?: 0.0
            AmbSector(code, name, hotDays, inflow, avgChg,
                hotDays * 3.0 + comp + inflow / 1e8 + avgChg)
        }.sortedByDescending { it.score }
        // 2026-09-18 用户需求：10 个热门（动量榜）+ 10 个资金净流入（净流入>0 降序）并集去重
        val uniq = LinkedHashMap<String, AmbSector>()
        ranked.take(topSectors).forEach { uniq[it.code] = it }
        if (inflowSectors > 0) {
            ranked.filter { it.inflow > 0 }.sortedByDescending { it.inflow }
                .take(inflowSectors).forEach { uniq.putIfAbsent(it.code, it) }
        }
        val sectors = uniq.values.toList()

        // ── ② 板块 → 成分股（sector_stocks；key 不匹配时按板块名回退） ──
        val pairs = try {
            db.sectorStockDao().getAllStockSectorPairs()
        } catch (e: Exception) {
            Log.w(AMB_TAG, "读取板块成分失败: ${e.message}")
            emptyList()
        }
        val byName = pairs.groupBy { it.sector_name }
        val stockSector = HashMap<String, String>()   // 代码(原样/裸码) -> 首个所属热门板块名
        val mergeOrder = LinkedHashSet<String>()
        val sectorRank = HashMap<String, Int>()
        sectors.forEachIndexed { idx, s ->
            sectorRank[s.name] = idx + 1
            val exact = try {
                db.sectorStockDao().getStockCodesBySector(s.code)
            } catch (_: Exception) {
                emptyList()
            }
            val list = if (exact.isNotEmpty()) exact
            else byName[s.name]?.map { it.stock_code } ?: emptyList()
            for (c in list) {
                if (c.isBlank()) continue
                mergeOrder.add(c)
                stockSector.putIfAbsent(c, s.name)
                stockSector.putIfAbsent(c.replace(Regex("^(sh|sz|bj)"), ""), s.name)
            }
        }
        if (mergeOrder.isEmpty()) {
            context.log(nodeId, "⚠️ 热门板块(${sectors.joinToString("、") { it.name }}) 无成分股数据（sector_stocks 为空），跳过")
            return out
        }

        // ── ③ 逐只评估 ──
        val rows = ArrayList<JSONObject>()
        var scanned = 0
        var asOf = ""
        for (raw in mergeOrder) {
            if (scanned >= scanCap) break
            val bare = raw.replace(Regex("^(sh|sz|bj)"), "")
            if (raw.startsWith("sh000") || raw.startsWith("sz399") ||
                raw.startsWith("sh880") || raw.startsWith("bj")
            ) continue
            scanned++
            val hist = loadHist(db, raw, bare)
            if (hist.size < minSnapshots + maLong) continue
            val name = hist.last().name.ifBlank { bare }
            if (name.contains("ST") || name.contains("退")) continue
            val secName = stockSector[raw] ?: stockSector[bare] ?: ""
            val row = evalStock(bare, name, secName, hist) ?: continue
            // 板块热度加分：越靠前的热门板块，其成分股加分越多
            val bonus = (sectors.size - (sectorRank[secName] ?: sectors.size) + 1).toDouble()
            row.put("score", round2(row.optDouble("score", 0.0) + bonus))
            val d = row.optString("date")
            if (d > asOf) asOf = d
            rows.add(row)
        }

        val top = rows.sortedByDescending { it.optDouble("score", 0.0) }.take(topN)
        val arr = JSONArray()
        top.forEach { arr.put(it) }
        out.put("as_of", asOf).put("rows", arr).put("scanned", scanned)
        out.put("hotSectors", JSONArray(sectors.map { it.name }))

        val sb = StringBuilder()
        sb.append("🎯 热门板块埋伏（近${lookbackDays}日）：")
        sb.append(sectors.joinToString("、") { "${it.name}(热度${it.hotDays}天/资金${"%.1f".format(it.inflow / 1e8)}亿)" })
        sb.append("\n   扫描 ${scanned} 只 → 命中 ${top.size} 只")
        top.take(6).forEach { r ->
            sb.append("\n   · ${r.optString("name")}(${r.optString("code")}) [${r.optString("sector")}] " +
                "连阳${r.optInt("bull")} 量比${r.optDouble("vr")} 距60高${"%.1f".format(r.optDouble("dd60"))}% " +
                "OBV${if (r.optBoolean("obvUp")) "↑" else "→"} 洗盘${if (r.optBoolean("wash")) "✓" else "-"} " +
                "分${"%.1f".format(r.optDouble("score"))}")
        }
        context.log(nodeId, sb.toString())
        context.recordStockFlow(
            nodeId = nodeId, nodeName = nodeName,
            inputCount = mergeOrder.size, outputCount = top.size,
            filterCount = mergeOrder.size - top.size,
            filterReason = "热门板块Top$topSectors → 2~${bullMax}连阳+多头+主力埋伏(梯量/OBV/洗盘)",
            inputCodes = mergeOrder.take(5).toList(),
            outputCodes = top.take(5).map { it.optString("code") }
        )
        return out
    }

    // ══════════ ETF 全景埋伏（universe=etf，2026-09-17）══════════

    /** 全部行业/主题 ETF 前五重仓股 → 埋伏信号扫描（候选与 etf_industry_scan 同源）。 */
    private suspend fun executeEtf(context: PipelineContext): JSONObject {
        val db = StockDatabase.getInstance(context.androidContext)
        val out = JSONObject().put("as_of", "").put("rows", JSONArray())
            .put("scanned", 0).put("hotSectors", JSONArray())

        val d = EtfHoldingsStore.load(context.androidContext)
        if (d == null) {
            context.log(nodeId, "⚠️ 缺 _etf_holdings.json（ETF 全景埋伏数据资产），跳过")
            return out
        }
        val base = baseThemes.split(",").map { it.trim() }.filter { it.isNotBlank() }.toSet()

        // ① 行业/主题 ETF → 前五重仓候选 + 归属主题/ETF 列表
        data class Meta(
            val name: String,
            val themes: LinkedHashSet<String>,
            val etfs: LinkedHashSet<String>
        )
        val cand = LinkedHashMap<String, Meta>()
        val themeCodes = HashMap<String, MutableList<String>>()
        val fundArr = d.optJSONArray("funds") ?: JSONArray()
        for (i in 0 until fundArr.length()) {
            val f = fundArr.optJSONObject(i) ?: continue
            val theme = f.optString("theme")
            if (industryOnly && theme in base) continue
            val top = f.optJSONArray("top") ?: continue
            for (k in 0 until top.length()) {
                val s = top.optJSONObject(k) ?: continue
                val c6 = EtfScreenMath.code6(s.optString("code"))
                if (c6.isEmpty()) continue
                if (excludeStar && (c6.startsWith("68") || c6.startsWith("69"))) continue
                val e = cand.getOrPut(c6) {
                    Meta(s.optString("name"), LinkedHashSet(), LinkedHashSet())
                }
                if (theme.isNotBlank()) {
                    e.themes.add(theme)
                    themeCodes.getOrPut(theme) { mutableListOf() }.add(c6)
                }
                e.etfs.add(f.optString("name").ifBlank { f.optString("code") })
            }
        }
        val universeMap = cand.filterValues { it.etfs.size >= minETF }
        if (universeMap.isEmpty()) {
            context.log(nodeId, "⚠️ ETF 持仓矩阵无候选（industryOnly=$industryOnly），跳过")
            return out
        }

        // ② 逐只取日K（StockDatabase → EtfCacheStore 兜底），并算近10日收益给主题动量
        val histOf = HashMap<String, List<DailySnapshotEntity>>()
        for (c6 in universeMap.keys) {
            val h = loadHist(db, c6, c6)
            histOf[c6] = if (h.size >= minSnapshots + maLong) h else etfCacheHist(context, c6)
        }
        fun ret10(c6: String): Double? {
            val h = histOf[c6] ?: return null
            if (h.size < 11) return null
            val c0 = h[h.size - 11].close
            return if (c0 > 0) (h.last().close / c0 - 1) * 100 else null
        }
        val ranked = ArrayList<Pair<String, Double>>()
        for ((theme, codes) in themeCodes) {
            val rs = codes.distinct().mapNotNull { ret10(it) }
            if (rs.isNotEmpty()) ranked.add(theme to rs.average())
        }
        ranked.sortByDescending { it.second }
        val hot = ranked.take(topSectors)
        val rankOf = HashMap<String, Int>()
        hot.forEachIndexed { idx, p -> rankOf[p.first] = idx + 1 }

        // ③ 逐只评估（全部候选；热门主题排名加分，扫描不限热门主题）
        val rows = ArrayList<JSONObject>()
        var scanned = 0
        var asOf = ""
        for ((c6, meta) in universeMap) {
            if (scanned >= scanCap) break
            val hist = histOf[c6] ?: continue
            if (hist.size < minSnapshots + maLong) continue
            scanned++
            // 个股趋势闸（2026-09-30 用户需求）：剔除无动量的笨重 ETF 重仓（如格力）
            if (trendGateMA > 0 && hist.size >= trendGateMA) {
                val closesG = hist.map { it.close }
                val maG = closesG.takeLast(trendGateMA).sum() / trendGateMA
                val baseG = closesG[closesG.size - trendGateMA]
                val momG = if (baseG > 0) (closesG.last() / baseG - 1.0) * 100.0 else 0.0
                if (closesG.last() < maG || momG < trendGateMinMom20) continue
            }
            if (meta.name.contains("ST") || meta.name.contains("退")) continue
            val bestRank = meta.themes.minOfOrNull { rankOf[it] ?: (topSectors + 1) }
                ?: (topSectors + 1)
            val secName = meta.themes.take(2).joinToString("/").ifBlank { "ETF重仓" }
            val row = evalStock(c6, meta.name, secName, hist) ?: continue
            if (bestRank <= topSectors) {
                row.put("score", round2(row.optDouble("score", 0.0) + (topSectors - bestRank + 1)))
            }
            row.put("etfs", meta.etfs.size)
            val dd = row.optString("date")
            if (dd > asOf) asOf = dd
            rows.add(row)
        }
        val top = rows.sortedByDescending { it.optDouble("score", 0.0) }.take(topN)
        val arr = JSONArray()
        top.forEach { arr.put(it) }
        out.put("as_of", asOf).put("rows", arr).put("scanned", scanned)
            .put("hotSectors", JSONArray(hot.map { it.first }))
            .put("universe", universeMap.size)

        context.log(nodeId, "🔭 ETF全景埋伏：候选 ${universeMap.size} 只(主题 ${themeCodes.size} 个) | " +
                "热门主题：${hot.joinToString("、") { "${it.first}(近10日${"%.1f".format(it.second)}%)" }} | " +
                "扫描 $scanned 只 → 命中 ${top.size} 只")
        return out
    }

    /** EtfCacheStore 日K(JSON) → DailySnapshotEntity 兜底（ETF 重仓股不在 StockDatabase 时）。 */
    private fun etfCacheHist(context: PipelineContext, c6: String): List<DailySnapshotEntity> {
        val snaps = EtfCacheStore.load(context.androidContext)
            ?.optJSONObject(EtfScreenMath.prefixed(c6))?.optJSONArray("snaps") ?: return emptyList()
        val out = ArrayList<DailySnapshotEntity>(snaps.length())
        for (i in 0 until snaps.length()) {
            val s = snaps.optJSONObject(i) ?: continue
            out.add(
                DailySnapshotEntity(
                    code = EtfScreenMath.prefixed(c6), name = s.optString("name"),
                    date = s.optString("date"),
                    open = s.optDouble("open"), close = s.optDouble("close"),
                    high = s.optDouble("high"), low = s.optDouble("low"),
                    volume = s.optDouble("volume").toLong(), amount = s.optDouble("amount"),
                    changePct = s.optDouble("changePct")
                )
            )
        }
        return out
    }

    /** 读日K：依次尝试「原样 / 裸码 / 加前缀」，兼容不同代码格式 */
    private suspend fun loadHist(
        db: StockDatabase, raw: String, bare: String
    ): List<DailySnapshotEntity> {
        val limit = minSnapshots + maLong + 40
        val prefix = if (bare.startsWith("6")) "sh$bare" else "sz$bare"
        for (c in listOf(raw, bare, prefix)) {
            val h = try {
                db.dailySnapshotDao().getByCode(c, limit).sortedBy { it.date }
            } catch (_: Exception) {
                emptyList()
            }
            if (h.size >= minSnapshots + maLong) return h
        }
        return emptyList()
    }

    // ═══════════ 周期股低位 + 主力悄咪咪建仓 埋伏（universe=cyclical，2026-09-27）══════════
    private suspend fun executeCyclical(context: PipelineContext): JSONObject {
        val db = StockDatabase.getInstance(context.androidContext)
        val out = JSONObject().put("as_of", "").put("rows", JSONArray())
            .put("scanned", 0).put("hotSectors", JSONArray())
        val records = try {
            db.sectorDailyRecordDao().getRecentDays(lookbackDays)
        } catch (e: Exception) {
            Log.w(AMB_TAG, "读取板块记录失败: ${e.message}"); emptyList()
        }
        if (records.isEmpty()) {
            context.log(nodeId, "⚠️ 无板块历史数据（sector_daily_record 为空），周期埋伏跳过")
            return out
        }
        // 周期性板块 ∩ 有主力净流入（资金流入）；无净流入则退取低位周期板块
        val ranked = records.groupBy { it.sectorCode }.map { (code, recs) ->
            val name = recs.firstOrNull()?.sectorName ?: code
            val inflow = recs.sumOf { it.mainNetInflow }
            val comp = recs.map { it.compositeScore }.maxOrNull() ?: 0.0
            AmbSector(code, name, 0, inflow, 0.0, comp + inflow / 1e8)
        }.filter { it.name.containsCycle() }
        val uniq = LinkedHashMap<String, AmbSector>()
        ranked.filter { it.inflow > 0 }.sortedByDescending { it.inflow }
            .take(inflowSectors).forEach { uniq.putIfAbsent(it.code, it) }
        if (uniq.isEmpty()) {
            ranked.sortedBy { it.score }.take(topSectors).forEach { uniq.putIfAbsent(it.code, it) }
        }
        val sectors = uniq.values.toList()
        if (sectors.isEmpty()) {
            context.log(nodeId, "⚠️ 无周期性板块数据（煤炭/银行/有色/钢铁/化工/航运/建材/地产/证券/工程机械…），周期埋伏跳过")
            return out
        }
        val pairs = try { db.sectorStockDao().getAllStockSectorPairs() } catch (_: Exception) { emptyList() }
        val byName = pairs.groupBy { it.sector_name }
        val mergeOrder = LinkedHashSet<String>()
        val stockSector = HashMap<String, String>()
        sectors.forEach { s ->
            val exact = try { db.sectorStockDao().getStockCodesBySector(s.code) } catch (_: Exception) { emptyList() }
            val list = if (exact.isNotEmpty()) exact else byName[s.name]?.map { it.stock_code } ?: emptyList()
            for (c in list) {
                if (c.isBlank()) continue
                mergeOrder.add(c); stockSector.putIfAbsent(c, s.name)
                stockSector.putIfAbsent(c.replace(Regex("^(sh|sz|bj)"), ""), s.name)
            }
        }
        if (mergeOrder.isEmpty()) {
            context.log(nodeId, "⚠️ 周期性板块(${sectors.joinToString("、") { it.name }}) 无成分股数据，周期埋伏跳过")
            return out
        }
        val rows = ArrayList<JSONObject>(); var scanned = 0; var asOf = ""
        for (raw in mergeOrder) {
            if (scanned >= scanCap) break
            val bare = raw.replace(Regex("^(sh|sz|bj)"), "")
            if (raw.startsWith("sh000") || raw.startsWith("sz399") || raw.startsWith("sh880") || raw.startsWith("bj")) continue
            scanned++
            val hist = loadHist(db, raw, bare)
            if (hist.size < minSnapshots + maLong) continue
            val name = hist.last().name.ifBlank { bare }
            if (name.contains("ST") || name.contains("退")) continue
            val secName = stockSector[raw] ?: stockSector[bare] ?: ""
            val row = evalCyclical(bare, name, secName, hist) ?: continue
            val d = row.optString("date"); if (d > asOf) asOf = d
            rows.add(row)
        }
        val top = rows.sortedByDescending { it.optDouble("score", 0.0) }.take(topN)
        val arr = JSONArray(); top.forEach { arr.put(it) }
        out.put("as_of", asOf).put("rows", arr).put("scanned", scanned)
            .put("hotSectors", JSONArray(sectors.map { it.name }))
        val sb = StringBuilder()
        sb.append("🔄 周期股低位+吸筹埋伏（近${lookbackDays}日）：")
        sb.append(sectors.joinToString("、") { "${it.name}(资金${"%.1f".format(it.inflow / 1e8)}亿)" })
        sb.append("\n   扫描 $scanned 只 → 命中 ${top.size} 只")
        top.take(6).forEach { r ->
            sb.append("\n   · ${r.optString("name")}(${r.optString("code")}) [${r.optString("sector")}] " +
                "距60高${"%.1f".format(r.optDouble("dd60"))}% 放量${"%.0f".format(r.optDouble("volUp"))}% 价${"%.1f".format(r.optDouble("chg5"))}% " +
                "${r.optString("reasons")} 分${"%.1f".format(r.optDouble("score"))}")
        }
        context.log(nodeId, sb.toString())
        context.recordStockFlow(nodeId, nodeName, mergeOrder.size, top.size, mergeOrder.size - top.size,
            "周期板块(资金流入) → 低位+放量不涨/吸筹/底背离", mergeOrder.take(5).toList(), top.take(5).map { it.optString("code") })
        return out
    }

    private fun String.containsCycle(): Boolean = CYCLICAL_KEYWORDS.any { k -> this.contains(k) }

    /**
     * 周期股低位 + 主力悄咪咪建仓（多信号共振，依据 Wyckoff/VPA/Chaikin CMF/O'Neil 吸筹日）：
     * 位置低位(硬闸) + 还没拉(硬闸) + 真实资金流入方向(CMF/VPA量价偏多/OBV) + ≥3 项共振。
     * 不满足返回 null。
     */
    private fun evalCyclical(code: String, name: String, sectorName: String, hist: List<DailySnapshotEntity>): JSONObject? {
        val n = hist.size
        if (n < minSnapshots + maLong) return null
        val closes = DoubleArray(n) { hist[it].close }
        val highs = DoubleArray(n) { hist[it].high }
        val lows = DoubleArray(n) { hist[it].low }
        val vols = LongArray(n) { hist[it].volume ?: 0L }
        val last = n - 1
        val hi = (maxOf(0, last - ddWin + 1)..last).maxOf { closes[it] }
        if (hi <= 0.0) return null
        val dd = (closes[last] / hi - 1.0) * 100.0
        if (dd > -18.0) return null  // 硬闸①：位置低位（高位放量=派发）
        val v20 = avgVol(vols, maxOf(0, last - 19), last + 1)
        val v5 = avgVol(vols, last - 4, last + 1)
        val rvol = if (v20 > 0.0) v5 / v20 else 0.0
        val window = vols.copyOfRange(maxOf(0, last - 19), last + 1)
        val maxRvol = window.maxOrNull()?.toDouble()?.div(if (v20 > 0.0) v20 else 1.0) ?: 0.0
        val gentle = rvol in 1.3..3.0 && maxRvol <= 4.0  // 温和放量(1.3~3倍)且剔除单日爆量
        val chg5 = if (last >= 6) (closes[last] / closes[last - 5] - 1.0) * 100.0 else 0.0
        val chg10 = if (last >= 11) (closes[last] / closes[last - 10] - 1.0) * 100.0 else 0.0
        val chg20 = if (last >= 21) (closes[last] / closes[last - 20] - 1.0) * 100.0 else 0.0
        // 「还没拉」硬闸：主力悄咪咪建仓(边买边卖)只会造成小幅震荡，绝不会突然暴涨；已拉完=派发末端，剔除
        if (chg5 > 6.0 || chg10 > 12.0 || chg20 > 18.0) return null
        // CMF(20) 蔡金货币流量：>0 表示资金在上涨交易日净流入（吸筹标准指标）
        var cmf = 0.0
        if (n >= 21) {
            var num = 0.0; var den = 0.0
            for (k in n - 20 until n) {
                val h = highs[k]; val l = lows[k]; val c = closes[k]; val v = vols[k].toDouble()
                val clv = if (h > l) ((c - l) - (h - c)) / (h - l) else 0.0
                num += clv * v; den += v
            }
            cmf = if (den > 0.0) num / den else 0.0
        }
        // VPA 量价偏多（Effort vs Result）：近20日上涨日量能占比，跌时无量/涨时带量=吸筹
        var upV = 0.0; var dnV = 0.0
        for (k in maxOf(1, n - 20) until n) {
            if (closes[k] >= closes[k - 1]) upV += vols[k] else dnV += vols[k]
        }
        val volSkew = if (upV + dnV > 0.0) upV / (upV + dnV) else 0.5
        // O'Neil 吸筹日净额：近20日 (涨且放量) - (跌且放量)
        var netAcc = 0
        for (k in maxOf(1, n - 20) until n) {
            val vup = vols[k] > vols[k - 1]
            if (closes[k] > closes[k - 1] && vup) netAcc += 1
            else if (closes[k] < closes[k - 1] && vup) netAcc -= 1
        }
        // OBV 上行（近20日）
        var obv = 0.0
        for (k in maxOf(1, n - 20) until n) obv += (if (closes[k] > closes[k - 1]) 1.0 else if (closes[k] < closes[k - 1]) -1.0 else 0.0) * vols[k]
        val obvUp = obv > 0.0
        // 结构：波幅收窄磨底 + 重心抬高(更高低点) + 弹簧震仓(Wyckoff spring)
        val atr20 = if (n >= 20) (0..19).sumOf { highs[last - it] - lows[last - it] } / 20.0 / closes[last] else 0.0
        val atr60 = if (n >= 60) (0..59).sumOf { highs[last - it] - lows[last - it] } / 60.0 / closes[last] else 0.0
        val contract = atr20 > 0.0 && atr60 > 0.0 && atr20 < atr60 * 0.85
        val recentLow = if (n >= 10) (n - 10 until n).minOf { lows[it] } else 0.0
        val priorLow = if (n >= 30) (n - 30 until n - 10).minOf { lows[it] } else 0.0
        val higherLow = priorLow > 0.0 && recentLow > priorLow * 0.995
        var spring = false
        if (n >= 25) {
            val low20 = (n - 25 until n - 5).minOf { lows[it] }
            var bday = -1
            for (k in maxOf(0, n - 20) until n - 5) if (lows[k] < low20) bday = k
            if (bday >= 0) {
                val hr = if (highs[bday] > lows[bday]) (closes[bday] - lows[bday]) / (highs[bday] - lows[bday]) else 0.0
                spring = hr > 0.5 && closes[last] > low20 * 1.01
            }
        }
        // 多信号共振评分（单一信号不可靠，需共振；纯 churn 骗线需有真实资金流入方向）
        val factors = ArrayList<Pair<String, Double>>()
        if (cmf > 0.05) factors.add("CMF吸筹" to 12.0)
        if (volSkew > 0.55) factors.add("量价偏多" to 10.0)
        if (gentle) factors.add("温和放量" to 12.0)
        if (obvUp) factors.add("OBV↑" to 10.0)
        if (higherLow) factors.add("重心抬高" to 8.0)
        if (contract) factors.add("波幅收窄磨底" to 6.0)
        if (spring) factors.add("弹簧震仓" to 10.0)
        if (netAcc > 0) factors.add("吸筹日+$netAcc" to 8.0)
        // 必须有真实资金流入方向之一（否则只是放量震荡/对倒吸引注意力，非真吸筹）
        val hasFlow = cmf > 0.05 || volSkew > 0.55 || obvUp
        if (!hasFlow) return null
        if (factors.size < 3) return null
        val score = 50.0 + minOf(20.0, -dd) + factors.sumOf { it.second }
        val reasons = factors.map { it.first }
        return JSONObject().put("code", code).put("name", name).put("sector", sectorName)
            .put("date", hist[last].date).put("close", round2(closes[last]))
            .put("dd60", round2(dd)).put("volUp", round2((rvol - 1.0) * 100.0)).put("rvol", round2(rvol))
            .put("cmf", round2(cmf)).put("volSkew", round2(volSkew)).put("netAcc", netAcc)
            .put("chg5", round2(chg5)).put("chg10", round2(chg10)).put("chg20", round2(chg20))
            .put("spring", spring).put("contract", contract).put("higherLow", higherLow)
            .put("obvUp", obvUp).put("reasons", reasons.joinToString("、"))
            .put("score", round2(score))
    }

    /** 单只个股埋伏信号评估；不满足任一条返回 null */
    private fun evalStock(
        code: String, name: String, sectorName: String, hist: List<DailySnapshotEntity>
    ): JSONObject? {
        val n = hist.size
        if (n < minSnapshots + maLong) return null
        val closes = DoubleArray(n) { hist[it].close }
        val vols = LongArray(n) { hist[it].volume ?: 0L }
        val chgs = DoubleArray(n) { hist[it].changePct ?: 0.0 }
        val last = n - 1

        // ① 连续阳线根数（自末根往前，changePct > 0）
        var bull = 0
        var j = last
        while (j >= 0 && chgs[j] > 0) { bull++; j-- }
        if (bull < bullMin || bull > bullMax) return null

        fun ma(idx: Int, win: Int): Double {
            if (idx < win - 1) return Double.NaN
            var s = 0.0
            for (k in idx - win + 1..idx) s += closes[k]
            return s / win
        }

        // ② 均线多头排列 + MA20 抬升
        if (last < maLong + 5) return null
        val ma5 = ma(last, maShort)
        val ma10 = ma(last, maMid)
        val ma20 = ma(last, maLong)
        val ma20Prev = ma(last - 5, maLong)
        if (ma5.isNaN() || ma10.isNaN() || ma20.isNaN() || ma20Prev.isNaN()) return null
        if (!(closes[last] > ma5 && ma5 > ma10 && ma10 > ma20)) return null
        if (ma20 <= ma20Prev) return null

        // ③ 位置：距 ddWin 日高点回撤
        val hi = (maxOf(0, last - ddWin + 1)..last).maxOf { closes[it] }
        if (hi <= 0.0) return null
        val dd = (closes[last] / hi - 1.0) * 100.0
        if (dd < dd60Lo || dd > dd60Hi) return null

        // ④ 主力埋伏①：梯量/温和放量（阳线段均量 / 前 10 日均量）
        if (vols[last] <= 0L) return null
        val bullLo = last - bull + 1
        val baseLo = maxOf(0, bullLo - 10)
        val vBull = avgVol(vols, bullLo, last + 1)
        val vBase = avgVol(vols, baseLo, bullLo)
        if (vBull <= 0.0 || vBase <= 0.0) return null
        val vr = vBull / vBase
        if (vr < volExpand || vr > volExpandMax) return null
        // 阶梯式放大：阳线段内量能基本不递减（允许 5% 容差）
        var ladder = true
        for (k in bullLo + 1..last) {
            if (vols[k] < vols[k - 1] * 0.95) { ladder = false; break }
        }
        if (!ladder) return null

        // ⑤ 主力埋伏②：OBV 上行（量价累积资金流）
        val obvArr = DoubleArray(n)
        var obv = 0.0
        for (k in 1 until n) {
            obv += (if (chgs[k] > 0) 1.0 else if (chgs[k] < 0) -1.0 else 0.0) * vols[k]
            obvArr[k] = obv
        }
        if (last < 5) return null
        val obvUp = obvArr[last] > obvArr[last - 5]
        if (requireObvUp && !obvUp) return null

        // ⑥ 主力埋伏③：启动前缩量洗盘且不破 MA20
        var wash = false
        if (requireWash) {
            val wHi = bullLo - 1
            val wLo = maxOf(maLong, wHi - 10)
            if (wHi - wLo >= 3) {
                var shrink = false
                var hold = true
                for (k in wLo..wHi) {
                    val v20 = avgVol(vols, maxOf(0, k - 20), k)
                    if (v20 > 0.0 && vols[k] < v20 * 0.9) shrink = true
                    val mk = ma(k, maLong)
                    if (!mk.isNaN() && closes[k] < mk * 0.97) hold = false
                }
                wash = shrink && hold
            }
            if (!wash) return null
        }

        // 评分：连阳根数 + 量能放大 + OBV + 洗盘 + 位置合适度（越接近 -8% 回撤越好）
        val posScore = maxOf(0.0, 1.0 - abs(dd + 8.0) / 17.0) * 2.0
        val score = bull * 2.0 + vr * 1.5 +
            (if (obvUp) 1.5 else 0.0) + (if (wash) 1.0 else 0.0) + posScore

        return JSONObject()
            .put("code", code).put("name", name).put("sector", sectorName)
            .put("date", hist[last].date).put("close", round2(closes[last]))
            .put("bull", bull).put("vr", round2(vr)).put("dd60", round2(dd))
            .put("obvUp", obvUp).put("wash", wash)
            .put("score", round2(score))
    }

    private fun avgVol(vols: LongArray, lo: Int, hi: Int): Double {
        var sum = 0.0
        var cnt = 0
        for (k in maxOf(0, lo) until minOf(hi, vols.size)) {
            if (vols[k] > 0L) { sum += vols[k].toDouble(); cnt++ }
        }
        return if (cnt > 0) sum / cnt else 0.0
    }

    private fun round2(v: Double): Double = Math.round(v * 100.0) / 100.0
}

/** 阶段2：离场参数 + 发布口径打包（埋伏型 → 中线持有） */
class AmbushExitPolicyNode(
    private val tp: Double = 8.0,
    private val sl: Double = -5.0,
    private val hold: Int = 10,
    private val strategyText: String = ""
) : BaseNode<JSONObject, JSONObject>("ambush_exit_policy", "埋伏离场打包", NodeType.TRADE_ACTION) {

    override suspend fun execute(context: PipelineContext, input: JSONObject): JSONObject {
        val sig = input ?: JSONObject()
        val rows = sig.optJSONArray("rows") ?: JSONArray()
        val strategy = strategyText.ifBlank {
            "热门板块埋伏: 板块热度Top5 → 2~3连阳 + close>MA5>MA10>MA20且MA20抬升 + " +
                "梯量温和放量(1.2~3倍) + OBV上行 + 启动前缩量洗盘不破MA20 + 距60日高回撤-25%~-1%；持≤${hold}日"
        }
        val out = JSONObject()
            .put("as_of", sig.optString("as_of", ""))
            .put("hotSectors", sig.optJSONArray("hotSectors") ?: JSONArray())
            .put("signal_today", rows)
            .put("scanned", sig.optInt("scanned", 0))
            .put("strategy", strategy)
            .put("exit", JSONObject().put("tp", tp).put("sl", sl).put("hold", hold))
        context.log(nodeId, "📦 sector_ambush 打包完成: ${rows.length()} 只候选 (tp+$tp%/sl$sl%/持${hold}日)")
        return out
    }
}
