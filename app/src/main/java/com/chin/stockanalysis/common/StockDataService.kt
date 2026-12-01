package com.chin.stockanalysis.common

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.stock.data.sources.EastMoneyStockSource
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.data.LeaderStockPool
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * ## 股票数据填充服务
 *
 * 为备选池/自选/AI精选等页面批量填充 StockDisplayItem 的 8 列数据。
 * 数据来源优先级：daily_snapshot > stock_basics > sector_stocks > LeaderStockPool
 */
object StockDataService {

    /** 代码归一：600519 → sh600519（与 daily_snapshot / 实时行情键一致，避免价格查不到） */
    private fun normalizeCode(raw: String): String {
        val c = raw.trim()
        if (c.length > 6 && (c.startsWith("sh") || c.startsWith("sz") || c.startsWith("bj"))) return c
        if (c.length == 6 && c.all { it.isDigit() }) {
            return when (c[0]) {
                '6', '9' -> "sh$c"
                '0', '3' -> "sz$c"
                '4', '8' -> "bj$c"
                else -> "sh$c"
            }
        }
        return c
    }

    /**
     * 批量填充股票显示数据
     * @param context Context
     * @param codes 股票代码列表
     * @return 已填充所有字段的 StockDisplayItem 列表
     */
    suspend fun enrich(
        context: Context,
        codes: List<String>
    ): List<StockTableHelper.StockDisplayItem> = withContext(Dispatchers.IO) {
        if (codes.isEmpty()) return@withContext emptyList()

        val db = StockDatabase.getInstance(context)
        val today = java.time.LocalDate.now().toString()

        // ── 1. 从 daily_snapshot 获取行情数据（本地快照，可能有名称但缺少 PE/市值） ──
        val availableDates = try { db.dailySnapshotDao().getAvailableDates(5) } catch (_: Exception) { emptyList() }
        val targetDate = availableDates.filter { it <= today }.maxOrNull() ?: today
        val snaps = try { db.dailySnapshotDao().getByDate(targetDate) } catch (_: Exception) { emptyList() }
        val snapMap = snaps.associateBy { normalizeCode(it.code) }.toMutableMap()

        // ── 1b. ATR14%（2026-11-08，取代原「最高/最低」两列，做T 的振幅尺度）──
        // 一次取最近 20 个交易日的全市场快照，本地算 TR 均值 / 现价，比逐只查询省上百次 IO。
        val atrMap = try {
            buildAtrMap(db.dailySnapshotDao().getRecentDays(20))
        } catch (_: Exception) { emptyMap() }

        // ── 2. 从 stock_basics 获取名称 ──
        val basicsMap = try {
            db.stockBasicDao().getAll().associateBy { it.code }
        } catch (_: Exception) { emptyMap() }

        // ── 3. 从东方财富 API 获取完整实时数据（名称+价格+PE+市值+换手率）──
        val rtMap = try {
            EastMoneyStockSource().fetchRealtime(codes)
        } catch (e: Exception) {
            Log.w("StockDataService", "API 获取实时数据失败: ${e.message}")
            emptyMap()
        }
        // 对于本地快照缺失的股票，用 API 数据补充
        rtMap.forEach { (code, rt) ->
            val nk = normalizeCode(code)
            if (snapMap[nk] == null) {
                snapMap[nk] = com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity(
                    code = nk, name = rt.name, date = today,
                    open = rt.open, close = rt.price,
                    high = rt.high, low = rt.low,
                    volume = rt.volume, amount = rt.amount,
                    changePct = rt.changePercent,
                    turnoverRate = rt.turnoverRate
                )
            }
        }

        // ── 4. 从 sector_stocks 批量查板块（单只失败降级为"其他"，不拖垮整批） ──
        val sectorCache = mutableMapOf<String, Pair<String, String>>()
        for (code in codes) {
            val pair = try {
                findSector(context, db, code)
            } catch (e: Exception) {
                Log.w("StockDataService", "板块查询失败 ${code}: ${e.message}")
                "其他" to ""
            }
            sectorCache[code] = pair
        }

        // ── 5. 构建结果（API 数据优先用于填充 PE/市值/换手率） ──
        codes.map { code ->
            val key = normalizeCode(code)
            // 离线兜底：目标日无快照时，取该股票任意最近一日快照（避免长假/非交易日整列空白）
            val snap = snapMap[key] ?: try { db.dailySnapshotDao().getByCode(key, 1).firstOrNull() } catch (_: Exception) { null }
            val basic = basicsMap[key]
            val rt = rtMap[key]
            val (sector, subSector) = sectorCache[key] ?: ("其他" to "")

            // 名称优先级：snap.name > basic.name > rt.name > code
            // 2026-12-02：统一过 StockNameFix，否则快照/DB 的旧名会盖掉纠错
            // （sz000831 实为「中国稀土」，旧数据写「北方稀土」→ 与 sh600111 重名）
            val rawName = snap?.name?.takeIf { it.isNotBlank() && it != code }
                ?: basic?.name?.takeIf { it.isNotBlank() }
                ?: rt?.name?.takeIf { it.isNotBlank() }
                ?: code
            val name = com.chin.stockanalysis.util.StockNameFix.nameOf(code, rawName)

            StockTableHelper.StockDisplayItem(
                code = key,
                name = name,
                sector = sector,
                subSector = subSector,
                changePct = rt?.changePercent ?: snap?.changePct ?: 0.0,
                price = rt?.price ?: snap?.close ?: 0.0,
                peRatio = rt?.pe ?: 0.0,
                turnoverRate = rt?.turnoverRate ?: snap?.turnoverRate ?: 0.0,
                marketCap = { val cap = rt?.marketCap ?: 0.0; if (cap > 0) cap / 1_0000_0000.0 else 0.0 }(),
                changeAmount = rt?.changeAmount ?: if (snap != null) (snap.close - snap.open) else 0.0,
                high = rt?.high ?: snap?.high ?: 0.0,
                low = rt?.low ?: snap?.low ?: 0.0,
                volume = rt?.volume ?: snap?.volume ?: 0,
                amount = rt?.amount ?: snap?.amount ?: 0.0,
                pb = rt?.pb ?: 0.0,
                atrPct = atrMap[key] ?: 0.0,
                hasSnapshot = snap != null || rt != null,
                source = "",
                score = 0
            )
        }
    }

    // ── 辅助 ──

    /**
     * ATR14%：按 code 分组，TR = max(H-L, |H-前收|, |L-前收|)，取最近 14 根均值 / 最新收盘 ×100。
     * 历史不足 2 根的票直接缺席（保持 0，表格显示 "-"）。
     */
    private fun buildAtrMap(
        rows: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>
    ): Map<String, Double> {
        if (rows.isEmpty()) return emptyMap()
        val out = HashMap<String, Double>()
        rows.groupBy { normalizeCode(it.code) }.forEach { (code, list) ->
            val bars = list.filter { it.close > 0 && it.high > 0 && it.low > 0 }.sortedBy { it.date }
            if (bars.size < 2) return@forEach
            val trs = ArrayList<Double>(bars.size - 1)
            for (i in 1 until bars.size) {
                val b = bars[i]
                val pc = bars[i - 1].close
                trs.add(maxOf(b.high - b.low, kotlin.math.abs(b.high - pc), kotlin.math.abs(b.low - pc)))
            }
            val use = if (trs.size >= 14) trs.takeLast(14) else trs
            val atr = use.average()
            val last = bars.last().close
            if (atr > 0 && last > 0) out[code] = atr / last * 100.0
        }
        return out
    }

    /**
     * 查找股票所属板块（三级 fallback）
     * 1. LeaderStockPool 静态配置
     * 2. sector_stocks DB 查询
     * 3. 返回 "其他"
     */
    private suspend fun findSector(
        context: Context,
        db: StockDatabase,
        code: String
    ): Pair<String, String> {
        // 1. LeaderStockPool 持久化配置
        for (cfg in LeaderStockPool.getAllConfigs(context)) {
            for (ss in cfg.subSectors) {
                if (code in ss.stocks) {
                    return cfg.name to ss.name
                }
            }
        }
        // 2. DB sector_stocks 查询
        try {
            val sectorNames = db.sectorStockDao().getSectorNamesByStockCode(code)
            if (sectorNames.isNotEmpty()) {
                val mainSector = sectorNames.firstOrNull { it.isNotBlank() && it != "其他" }
                    ?: sectorNames.first()
                val subSector = if (sectorNames.size > 1) {
                    sectorNames[1].takeIf { it.isNotBlank() && it != "其他" } ?: ""
                } else ""
                return mainSector to subSector
            }
        } catch (_: Exception) {}
        return "其他" to ""
    }
}