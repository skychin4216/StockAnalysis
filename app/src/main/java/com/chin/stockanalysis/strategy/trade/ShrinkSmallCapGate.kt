package com.chin.stockanalysis.strategy.trade

import android.content.Context
import com.chin.stockanalysis.stock.database.AiSelectedStockEntity
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotDao
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import kotlin.math.abs

/**
 * ## 「资金缩量 → 低市值优先 + 超跌反包涨停」—— PC `smalltools/_shrink_smallcap.py` 的 Kotlin 镜像
 *
 * 口径来源 `docs/量化统计与算法手册.md` §60 / `docs/经验笔记.md` 第九节（2026-11-12 用户口径）：
 * 大盘缩量（增量资金不足）时拉大市值票更费力 → 按总市值升序优先候选；正常量能整组不启用。
 *
 * **架构口径（AGENTS.md §3.2）**：PC = 主算（优先），APK = 同算法独立实现。
 * `push_latest` 缺失 / 非当日 / 解析失败 → 本地 DAG 兜底时，本类用 `daily_snapshot`
 * 本机数据独立算同一套判据并落 `ai_selected_stock`（source=`auto_local_shrink_smallcap`，
 * 与 PC 的 `auto_pc_*` / `auto_local_first_limit` 分开，不污染胜率台账）。
 * 绝不读任何 PC / COS 云端 JSON（见 .codebuddy/skills/apk-pc-data-scope 白名单）。
 *
 * **与 PC 完全同式**（改任一端必须同步另一端）：
 * - 缩量 = 上证 `sh000001` 当日 volume / 前 5 日均 volume < 0.95；不足 6 根不切档。
 * - 选股 = asof 当日涨停（`FirstLimitGate.limitThr - 0.3`）且近 10 根内出现过 ≤ -8% 大跌。
 * - 涨跌一律由相邻两根 close 计算，`|chg| > 32%` 视为复权毛刺丢弃（北交所 29.5% 放行）。
 * - 市值取 `DailySnapshotEntity.marketCap`（元）/ 1e8 → 亿，按升序；未知市值排最后。
 * - 打分 = 70 + 20 × (1 - rank / (n-1))，即低市值分更高；`MAX_PICKS=10` 是候选上限，
 *   **不是建仓上限**（建仓仍由 n_orders maxHoldings=5 控制）。
 *
 * ⚠ 方向性候选补齐，**未做样本外回测、不承诺胜率**；全部命中票当日涨停，
 * 按 §58「首板是关注信号不是买入信号」，应等回踩、不追次日高开。
 */
object ShrinkSmallCapGate {

    const val SHRINK_VOL_RATIO = 0.95
    const val CRASH_PCT = -8.0
    const val CRASH_WINDOW = 10
    // 2026-12-19：高位暴涨票排除（东方海洋 20日+79%/pos60=98% 反例，与 PC 同口径）
    const val MAX_RET20 = 30.0
    const val MAX_POS60 = 0.70
    const val BASE_SCORE = 70.0
    const val CAP_SCORE_SPAN = 20.0
    const val MAX_PICKS = 10
    const val SOURCE = "auto_local_shrink_smallcap"
    const val INDEX_CODE = "sh000001"

    data class Hit(
        val code: String,
        val name: String,
        val date: String,
        val close: Double,
        val chg: Double,
        val deepDrop: Double,
        val mcapYi: Double?,
        val score: Double = 0.0,
        val reason: String = ""
    )

    data class Meta(
        val asof: String,
        val volRatio: Double?,
        val shrink: Boolean,
        val hits: Int,
        val finalHits: Int,
        val stocks: Int,
        val inserted: Int,
        val skipped: String = ""
    )

    data class ScanResult(val hits: List<Hit>, val meta: Meta)

    /** 第 i 根相对前一根涨跌%（只看 i-1/i，无未来函数）；复权毛刺返回 null。 */
    private fun chgAt(sn: List<DailySnapshotEntity>, i: Int): Double? {
        if (i < 1 || i >= sn.size) return null
        val a = sn[i - 1].close
        val b = sn[i].close
        if (a <= 0.0 || b <= 0.0) return null
        val c = (b / a - 1.0) * 100.0
        return if (abs(c) <= 32.0) c else null
    }

    /** → (量比, 是否缩量)，与 PC `_fund_guard.volume_shrink` / `score_pool.market_vol_ratio` 同口径。 */
    private suspend fun volumeShrink(dao: DailySnapshotDao): Pair<Double?, Boolean> {
        // getByCode 返回日期倒序；sortedBy 后再取「前 5 根 + 最新 1 根」= PC 的 snaps[-6:-1] / [-1]
        val sn = dao.getByCode(INDEX_CODE, 6).sortedBy { it.date }
        if (sn.size < 6) return null to false
        val v5 = sn.subList(0, 5).map { it.volume.toDouble() }.average()
        val cur = sn.last().volume.toDouble()
        if (v5 <= 0.0) return null to false
        val r = cur / v5
        return r to (r < SHRINK_VOL_RATIO)
    }

    suspend fun scan(dao: DailySnapshotDao, asof: String): ScanResult {
        val (ratio, shrink) = volumeShrink(dao)
        val base = Meta(asof, ratio, shrink, 0, 0, 0, 0)
        if (!shrink) {
            return ScanResult(emptyList(), base.copy(skipped = "大盘未缩量（正常量能走原闸门）"))
        }
        val rows = dao.getRecentDays(CRASH_WINDOW + 3)
        if (rows.isEmpty()) {
            return ScanResult(emptyList(), base.copy(skipped = "本机无日线"))
        }
        val byCode: Map<String, List<DailySnapshotEntity>> = rows
            .groupBy { r: DailySnapshotEntity -> r.code }
            .mapValues { e: Map.Entry<String, List<DailySnapshotEntity>> ->
                e.value.sortedBy { r: DailySnapshotEntity -> r.date }
            }

        val hits = mutableListOf<Hit>()
        for ((code, sn) in byCode) {
            if (code.startsWith("sh000") || code.startsWith("sz399")) continue
            val name = sn.last().name.ifBlank { code }
            if (name.contains("ST", ignoreCase = true) || name.contains("退")) continue
            // 数据没到 asof 直接跳过，不用旧 K 线冒充当日
            if (sn.size <= CRASH_WINDOW || sn.last().date != asof) continue
            val i = sn.size - 1
            val c = chgAt(sn, i) ?: continue
            if (c < FirstLimitGate.limitThr(code) - 0.3) continue
            var deep = 0.0
            var hasCrash = false
            for (j in i - CRASH_WINDOW until i) {
                val x = chgAt(sn, j) ?: continue
                if (x <= CRASH_PCT) hasCrash = true
                if (x < deep) deep = x
            }
            if (!hasCrash) continue
            // 2026-12-19：高位暴涨票排除——20日累计涨幅 ≤30% 且距60日高位置 ≤70%。
            val cNow = sn[i].close
            val base20 = if (i >= 20) sn[i - 20].close else 0.0
            val ret20 = if (base20 > 0) (cNow / base20 - 1.0) * 100.0 else 0.0
            if (ret20 > MAX_RET20) continue
            val win60 = sn.subList(maxOf(0, i - 59), i + 1)
            val hi60 = win60.maxOfOrNull { if (it.high > 0) it.high else it.close } ?: 0.0
            val loVals = win60.map { if (it.low > 0) it.low else it.close }.filter { it > 0 }
            val lo60 = loVals.minOrNull() ?: cNow
            val pos60 = if (hi60 > lo60) (cNow - lo60) / (hi60 - lo60) else 0.0
            if (pos60 > MAX_POS60) continue
            val cap = sn.last().marketCap
            val capYi = if (cap > 0.0) cap / 1e8 else null
            hits.add(Hit(code, name, asof, sn.last().close, c, deep, capYi))
        }
        hits.sortWith(
            compareBy<Hit> { if (it.mcapYi == null) 1 else 0 }
                .thenBy { it.mcapYi ?: Double.MAX_VALUE }
                .thenBy { it.code }
        )
        val n = hits.size
        val scored = hits.take(MAX_PICKS).mapIndexed { k, h ->
            val s = BASE_SCORE + CAP_SCORE_SPAN * (1.0 - k.toDouble() / maxOf(1, n - 1))
            val capTxt = h.mcapYi?.let { "%.0f亿".format(it) } ?: "市值未知"
            h.copy(score = s, reason = "缩量低市值#${k + 1}·超跌反包涨停·$capTxt")
        }
        return ScanResult(scored, base.copy(hits = n, finalHits = scored.size, stocks = byCode.size))
    }

    /** APK 本地兜底入口：`AutoPickScheduler.runRound()` 在 PC 分支 return 之后调用。 */
    @Suppress("UNUSED_PARAMETER")
    suspend fun applyLocal(context: Context, db: StockDatabase, today: String): Meta {
        val dao = db.dailySnapshotDao()
        val asof = dao.getRecentTradeDates(1).firstOrNull() ?: today
        val (hits, m) = scan(dao, asof)
        if (hits.isEmpty()) return m
        val entities = hits.map { h ->
            AiSelectedStockEntity(
                stockCode = h.code,
                stockName = h.name,
                source = SOURCE,
                selectedDate = today,
                score = h.score.toInt(),
                reason = h.reason + " (APK本机独立算)",
                buyPrice = h.close
            )
        }
        db.aiSelectedStockDao().insertAll(entities)
        return m.copy(inserted = entities.size)
    }
}
