package com.chin.stockanalysis.strategy.trade

import android.content.Context
import com.chin.stockanalysis.stock.database.AiSelectedStockEntity
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotDao
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import kotlin.math.abs

/**
 * ## 首板三闸「二次启动」—— PC `smalltools/_first_limit_gate.py` 的一比一 Kotlin 镜像
 *
 * 口径来源 `docs/大盘环境与节日统计手册.md` §58.4 / §58.5：
 *   三闸 = ①W5 首板且距上一次涨停 gap∈[6,20] 交易日 ②滚动 60 日连板温度计 <10%（冷期）
 *          ③次日开盘溢价 ≤1%
 *   → 全历史 n=759 胜53.5% / 均D5 +3.80% / pf1.72；近5年 n=223 / +3.53% / pf1.98。
 *
 * **架构口径（AGENTS.md §3.2，2026-11-10 用户澄清）**：PC = 主算（优先），
 * APK = 同算法独立实现。push_latest 缺失 / 非当日 / 解析失败 → 本地 DAG 兜底时，
 * 本类用 `daily_snapshot` 本机数据**独立**算三闸并落 `ai_selected_stock`
 * （source=`auto_local_first_limit`，与 PC 的 `auto_pc_*` 分开，不污染胜率台账）。
 * 绝不读任何 PC / COS 云端 JSON（见 .codebuddy/skills/apk-pc-data-scope 白名单）。
 *
 * **与 PC 完全同式**（改任一端必须同步另一端）：
 * - 涨停阈值 `limitThr` = 主板 9.7 / 双创 19.5 / 北交 29.5（`_dragon_head.limit_thr`），
 *   LU = `CHG >= thr - 0.3`；剔除 close<=0 与 |CHG|>21% 的复权毛刺。
 *   ⚠ 与 `StreakGateNode.thOf`（19.5/29.0/9.8，连板高度闸）不是同一套判据，勿混用。
 * - W5 首板 = 当日涨停且该票**自身**前 5 根无涨停；gap = 距上一次涨停的下标差；
 *   无前板 = 首秀，按 §58.4 近5年 pf0.67 排除。
 * - 温度计 = 滚动 60 交易日「事件日 < asof 的 W5 首板，其 D+1 是否涨停」比例，样本 <20 不判冷热。
 * - 打分 = `70 + max(0, 10 - |gap-9|)`，只影响本地排序。
 *
 * 窗口取 `WINDOW_DAYS=72` 个交易日（60 温度计 + 20 gap 上限足够），一次 `getRecentDays()` 拿全池，
 * 不做 714 次逐票查询。
 */
object FirstLimitGate {

    const val GAP_MIN = 6
    const val GAP_MAX = 20
    const val COLD = 0.10
    const val PREM_MAX = 1.0
    const val THERMO_WIN = 60
    const val THERMO_MIN_N = 20
    const val WINDOW_DAYS = THERMO_WIN + 12
    const val BASE_SCORE = 70.0
    const val SOURCE = "auto_local_first_limit"

    data class Hit(
        val code: String,
        val name: String,
        val gap: Int,
        val date: String,
        val close: Double,
        val prevClose: Double,
        val score: Double
    )

    data class Meta(
        val asof: String,
        val rate: Double?,
        val thermoN: Int,
        val cold: Boolean,
        val hits: Int,
        val finalHits: Int,
        val stocks: Int,
        val premiumBlocked: Int,
        val inserted: Int,
        val skipped: String = ""
    )

    data class ScanResult(val hits: List<Hit>, val meta: Meta)

    private data class GapInfo(
        val isFirst: Boolean, val gap: Int?, val date: String,
        val close: Double, val prevClose: Double
    )

    /** 涨停阈值（%），与 `_dragon_head.limit_thr` 逐字一致。 */
    fun limitThr(code: String): Double {
        val c = code.lowercase()
        return when {
            c.startsWith("sz300") || c.startsWith("sz301") ||
                c.startsWith("sh688") || c.startsWith("sh689") -> 19.5
            c.startsWith("bj") -> 29.5
            else -> 9.7
        }
    }

    /** 涨停布尔数组，与 `_first_limit_gate.lu_flags` / `Panel.LU` 同源。 */
    fun luFlags(sn: List<DailySnapshotEntity>, code: String): BooleanArray {
        val th = limitThr(code)
        val lu = BooleanArray(sn.size)
        for (i in 1 until sn.size) {
            val a = sn[i - 1].close
            val b = sn[i].close
            if (a <= 0.0 || b <= 0.0) continue
            val chg = (b / a - 1.0) * 100.0
            if (chg > 21.0 || chg < -21.0) continue
            lu[i] = chg >= th - 0.3
        }
        return lu
    }

    private fun gapOf(sn: List<DailySnapshotEntity>, code: String, asof: String): GapInfo {
        if (sn.isEmpty()) return GapInfo(false, null, "", 0.0, 0.0)
        var i = sn.size - 1
        while (i > 0 && sn[i].date > asof) i--
        if (i < 1) return GapInfo(false, null, sn[i].date, sn[i].close, 0.0)
        val lu = luFlags(sn, code)
        val base = GapInfo(false, null, sn[i].date, sn[i].close, sn[i - 1].close)
        if (!lu[i]) return base
        for (j in maxOf(0, i - 5) until i) if (lu[j]) return base
        var last: Int? = null
        for (j in i - 6 downTo 0) {
            if (lu[j]) { last = j; break }
        }
        return GapInfo(true, last?.let { i - it }, sn[i].date, sn[i].close, sn[i - 1].close)
    }

    fun checkPremium(prevClose: Double, openPx: Double): Pair<Double?, Boolean> {
        if (prevClose <= 0.0 || openPx <= 0.0) return null to true
        val prem = (openPx / prevClose - 1.0) * 100.0
        return prem to (prem <= PREM_MAX)
    }

    /**
     * 本机扫描：`daily_snapshot` 全池近 72 个交易日 → (命中, 温度计)。
     * 严格无未来函数：温度计只统计事件日 < asof（其 D+1 结果已发生）。
     */
    suspend fun scan(dao: DailySnapshotDao, asof: String, requireCold: Boolean = true): ScanResult {
        val rows = dao.getRecentDays(WINDOW_DAYS)
        if (rows.isEmpty()) {
            return ScanResult(emptyList(), Meta(asof, null, 0, false, 0, 0, 0, 0, 0, "本机无日线"))
        }
        val dates = rows.map { it.date }.distinct().sorted()
        val dateIdx = HashMap<String, Int>()
        for (idx in dates.indices) dateIdx[dates[idx]] = idx
        val ai = dateIdx[asof] ?: (dates.size - 1)
        val lo = maxOf(0, ai - THERMO_WIN)
        val byCode: Map<String, List<DailySnapshotEntity>> =
            rows.groupBy { r: DailySnapshotEntity -> r.code }
                .mapValues { e: Map.Entry<String, List<DailySnapshotEntity>> ->
                    e.value.sortedBy { r: DailySnapshotEntity -> r.date }
                }

        var tn = 0
        var tHit = 0
        for ((code, sn) in byCode) {
            if (sn.size < 8) continue
            val lu = luFlags(sn, code)
            for (k in sn.indices) {
                val t = dateIdx[sn[k].date] ?: continue
                if (t < lo || t >= ai || !lu[k]) continue
                var prevLu = false
                for (j in maxOf(0, k - 5) until k) {
                    if (lu[j]) { prevLu = true; break }
                }
                if (prevLu) continue
                tn++
                if (k + 1 < lu.size && lu[k + 1]) tHit++
            }
        }
        val rate = if (tn >= THERMO_MIN_N) tHit.toDouble() / tn else null
        val cold = rate != null && rate < COLD
        val skipped = if (requireCold && !cold) "温度计样本不足或非冷期（§58.4 热期追板 pf1.06）" else ""

        val hits = mutableListOf<Hit>()
        if (skipped.isEmpty()) {
            for ((code, sn) in byCode) {
                if (sn.size < 30) continue
                val g = gapOf(sn, code, asof)
                val gap = g.gap ?: continue
                if (!g.isFirst || gap < GAP_MIN || gap > GAP_MAX) continue
                hits.add(
                    Hit(
                        code = code,
                        name = sn.last().name.ifBlank { code },
                        gap = gap,
                        date = g.date,
                        close = g.close,
                        prevClose = g.prevClose,
                        score = BASE_SCORE + maxOf(0.0, 10.0 - abs(gap.toDouble() - 9.0))
                    )
                )
            }
            hits.sortByDescending { it.score }
        }
        val meta = Meta(asof, rate, tn, cold, hits.size, hits.size, byCode.size, 0, 0, skipped)
        return ScanResult(hits, meta)
    }

    /**
     * APK 本地兜底入口（由 `AutoPickScheduler.runRound()` 在 PC 分支 return 之后调用）：
     * 独立算三闸 → 溢价闸 → 落 `ai_selected_stock`（source=auto_local_first_limit）。
     *
     * 溢价用**本机** `daily_snapshot` 当日根的 open / 首板日 close；
     * 当日根不存在（盘前/未同步）时 premium=null → 不误杀，与 PC `check_premium` 一致。
     */
    @Suppress("UNUSED_PARAMETER")
    suspend fun applyLocal(context: Context, db: StockDatabase, today: String): Meta {
        val dao = db.dailySnapshotDao()
        val asof = dao.getRecentTradeDates(1).firstOrNull() ?: today
        val (hits, m) = scan(dao, asof)
        if (hits.isEmpty()) {
            return m.copy(finalHits = 0)
        }
        val kept = mutableListOf<Hit>()
        var blocked = 0
        for (h in hits) {
            val row = dao.getByDateAndCode(today, h.code)
            val prem = if (row != null) checkPremium(h.prevClose, row.open).first else null
            if (prem != null && prem > PREM_MAX) { blocked++; continue }
            kept.add(h)
        }
        var inserted = 0
        if (kept.isNotEmpty()) {
            val entities = kept.map { h ->
                AiSelectedStockEntity(
                    stockCode = h.code,
                    stockName = h.name,
                    source = SOURCE,
                    selectedDate = today,
                    score = h.score.toInt(),
                    reason = "二次启动首板 gap=${h.gap} 冷期=${((m.rate ?: 0.0) * 100).toInt()}% (APK本机独立算)",
                    buyPrice = h.close
                )
            }
            db.aiSelectedStockDao().insertAll(entities)
            inserted = entities.size
        }
        return m.copy(finalHits = kept.size, premiumBlocked = blocked, inserted = inserted)
    }
}
