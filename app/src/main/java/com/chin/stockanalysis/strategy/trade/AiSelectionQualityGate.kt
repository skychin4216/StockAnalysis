package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.util.Log
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.analysis.TrendPatternEngine
import java.util.concurrent.ConcurrentHashMap

/**
 * ## AI 精选质量闸门
 *
 * 一键建仓（非交易时间，仅选股）时四个周期各自独立跑 DagTradeExecutor，
 * 每只股票会被一个或多个周期选中（多周期共振）。为避免把各周期的兜底 TopN
 * 弱票全部塞进 AI 精选，这里在四周期都跑完后统一做一次质量过滤：
 *
 * - 一只股票被 **≥3 个周期** 同时选中（多周期共振）→ 通过
 * - 或 该股在本轮中的 **最高 DAG 评分 ≥ [GATE_SCORE]**（单周期高分）→ 通过
 * - 其余（弱周期只出现 1~2 次且分不高的兜底票）→ 从当天 AI 精选剔除
 *
 * 由 DagTradeExecutor.execute 在 saveAsAiOnly 模式下按周期登记，最后一个周期
 * 到齐后自动触发过滤；若部分周期 12 分钟仍未到齐（如单个周期手动运行），
 * 到 12 分钟也会按已有数据执行，避免闸门永远不生效。
 */
object AiSelectionQualityGate {

    private const val TAG = "AiSelectionQualityGate"

    /**
     * 三周期 useCaseId。
     * 2026-11-01 四相链切换：id = `phase_{period}_{stake}`，stake（bullish/oscillation/bearish）
     * 每天按大盘 regime 变，所以按**周期前缀**判是否到齐；旧 `*_period` 仍兼容（回退用）。
     */
    private val PERIOD_PREFIXES = listOf("phase_short_", "phase_mid_", "phase_long_")
    private val LEGACY_PERIODS = setOf(
        "short_term_period", "mid_term_period", "long_term_period"
    )

    // 2026-11-12 B4：按**周期语义**归一，兼容混合链
    // （short_term_period + mid_term_period + phase_long_{stake} 是 11-04 后的生产口径）
    private fun periodOf(id: String): String? = when {
        id.startsWith("phase_short_") || id == "short_term_period" -> "short"
        id.startsWith("phase_mid_") || id == "mid_term_period" -> "mid"
        id.startsWith("phase_long_") || id == "long_term_period" -> "long"
        else -> null
    }

    /** 该 useCaseId 是否属于「该到齐」的三周期之一 */
    private fun isPeriodUseCase(id: String): Boolean = periodOf(id) != null

    /** 单周期高分即入库的最低分（DAG 综合分达标） */
    private const val GATE_SCORE = 85

    /** 多周期共振即入库的最少周期数 */
    private const val RESONANCE = 3

    /** 部分周期缺失时的兜底等待时长（毫秒） */
    private const val STALE_MS = 12 * 60 * 1000L

    /** 闸门完成后的一小时内不再对同一天重复执行（防止迟到周期二次误过滤） */
    private const val DONE_SKIP_MS = 60 * 60 * 1000L

    // date -> useCaseId/source -> 该周期选中的代码集合
    private val sourceCodes = ConcurrentHashMap<String, ConcurrentHashMap<String, MutableSet<String>>>()

    // date -> code -> 最高分（跨周期取 max）
    private val bestScores = ConcurrentHashMap<String, ConcurrentHashMap<String, Int>>()

    // date -> 首笔登记时间
    private val startMs = ConcurrentHashMap<String, Long>()

    // date -> 闸门已执行完成时间（完成后 1 小时内跳过）
    private val doneAtMs = ConcurrentHashMap<String, Long>()

    private val mainHandler = Handler(Looper.getMainLooper())

    private val lock = Any()

    /**
     * 登记一个周期的选股结果。
     *
     * @param context   Android Context（最终过滤需读库）
     * @param tradeDate 交易日（yyyy-MM-dd，与 ai_selected_stock.selected_date 一致）
     * @param source    周期标识（一键建仓并行模式 = 周期 useCaseId）
     * @param codeScores 该周期选中的股票 code -> scoreAtBuy（可为空，表示该周期 0 命中）
     */
    suspend fun registerPeriod(
        context: Context,
        tradeDate: String,
        source: String,
        codeScores: Map<String, Int>
    ) {
        // 2026-11-10 回归修复：本闸门只服务「三/四周期一键建仓」的聚合过滤。
        // 单周期选股（如切页自动选股传的 short_term/mid_term/long_term/etf_five_condition）
        // 若也登记，recordedSources 里永远凑不齐 LEGACY_PERIODS → shouldFinalize 的
        // allReady 恒 false，12 分钟后 stale 分支触发 finalizeGate，共振<3 且分<85 时
        // 会 dao.deleteByDate(tradeDate) 清空当天**全部** AI 精选（含 PC 主算/手动建仓）。
        if (!isPeriodUseCase(source)) {
            Log.i(TAG, "[$tradeDate] 非周期来源($source)不登记质量闸门，避免误清空当天 AI 精选")
            return
        }
        var ready: Boolean
        synchronized(lock) {
            startMs.putIfAbsent(tradeDate, System.currentTimeMillis())
            val day = sourceCodes.getOrPut(tradeDate) { ConcurrentHashMap() }
            val codes = day.getOrPut(source) { java.util.concurrent.ConcurrentHashMap.newKeySet() }
            codes.addAll(codeScores.keys)
            val scores = bestScores.getOrPut(tradeDate) { ConcurrentHashMap() }
            for ((code, score) in codeScores) {
                val old = scores[code]
                if (old == null || score > old) scores[code] = score
            }
            ready = shouldFinalize(tradeDate)
        }
        if (ready) finalizeGate(context, tradeDate)
    }

    /** 由调用方主动触发最终过滤（若四周期登记已完成） */
    suspend fun flushIfReady(context: Context, tradeDate: String) {
        val ready = synchronized(lock) { shouldFinalize(tradeDate) }
        if (ready) finalizeGate(context, tradeDate)
    }

    private fun shouldFinalize(date: String): Boolean {
        val doneAt = doneAtMs[date]
        if (doneAt != null && System.currentTimeMillis() - doneAt < DONE_SKIP_MS) return false
        val day = sourceCodes[date] ?: return false
        val recordedSources = day.keys
        val start = startMs[date] ?: System.currentTimeMillis()
        val stale = System.currentTimeMillis() - start > STALE_MS
        // B4：旧写法要求「全 phase_* 前缀」或「全 *_period 三件套」，混合链两条件永假
        // → 只能等 12 分钟 stale，随后可能 deleteByDate 清空当天 AI 精选。
        val seen = recordedSources.mapNotNull { periodOf(it) }.toSet()
        val allReady = setOf("short", "mid", "long").all { it in seen }
        return allReady || (stale && recordedSources.isNotEmpty())
    }

    private suspend fun finalizeGate(context: Context, tradeDate: String) {
        val day: ConcurrentHashMap<String, MutableSet<String>>
        val scores: ConcurrentHashMap<String, Int>
        synchronized(lock) {
            day = sourceCodes.remove(tradeDate) ?: return
            scores = bestScores.remove(tradeDate) ?: ConcurrentHashMap()
            startMs.remove(tradeDate)
        }
        try {
            val db = StockDatabase.getInstance(context)
            val dao = db.aiSelectedStockDao()
            val rows = dao.getByDate(tradeDate)
            if (rows.isEmpty()) {
                Log.i(TAG, "[$tradeDate] 当天无 AI 精选行，闸门跳过")
                return
            }

            // 趋势加权（SAR 状态机，对应“中长线趋势权重更高；低权重因素不硬拦截，看多则放行”）：
            // - 趋势偏多 → +1 权重；若该股同时被中线/长线周期选中 → +2
            // - 通过条件 = 共振数 + 趋势权重 >= RESONANCE（或单周期高分），弱票不再被一刀切拦截
            // B4：四相链 key 是 phase_long_{stake}，旧硬编码 mid_term_period/long_term_period
            // 永远取不到 → 趋势加权 +2 分支失效。
            val midLong = day.filterKeys { periodOf(it) == "mid" || periodOf(it) == "long" }
                .values.flatten().toSet()
            // 先找出未达基础通过条件、需要趋势加权的候选
            val needTrend = mutableListOf<String>()
            for (row in rows) {
                val resonance = day.count { (_, codes) -> row.stockCode in codes }
                val best = scores[row.stockCode] ?: row.score
                if (resonance < RESONANCE && best < GATE_SCORE) needTrend.add(row.stockCode)
            }
            // 预取 K 线判断 SAR 是否偏多（在挂起上下文中以普通循环执行）
            val bullMap = HashMap<String, Boolean>()
            for (code in needTrend) {
                bullMap[code] = try {
                    val snaps = db.dailySnapshotDao().getByCode(code, 60).sortedBy { it.date }
                    TrendPatternEngine.isBullish(snaps)
                } catch (_: Exception) { false }
            }

            val passed = mutableListOf<com.chin.stockanalysis.stock.database.AiSelectedStockEntity>()
            // B4：本轮没登记的来源（PC 主算 auto_pc_* / 手动 / 首板 / 竞价）不参与裁决，
            // 且必须在 deleteByDate 后原样插回，否则一次质量闸门就清空当天全部精选。
            val untouched = mutableListOf<com.chin.stockanalysis.stock.database.AiSelectedStockEntity>()
            // code -> (共振周期数, 最高分, 趋势权重)
            val dropped = mutableListOf<Triple<String, Int, Int>>()
            var trendPassed = 0
            for (row in rows) {
                if (day.keys.none { row.source.contains(it) }) {
                    untouched.add(row)
                    continue
                }
                val resonance = day.count { (_, codes) -> row.stockCode in codes }
                val best = scores[row.stockCode] ?: row.score
                val basePass = resonance >= RESONANCE || best >= GATE_SCORE
                val trendBonus = if (basePass || bullMap[row.stockCode] != true) 0
                else if (row.stockCode in midLong) 2 else 1
                val pass = basePass || resonance + trendBonus >= RESONANCE
                if (pass) {
                    if (!basePass) trendPassed++
                    passed.add(row)
                } else {
                    dropped.add(Triple(row.stockCode, resonance, best))
                }
            }
            // 重新写回：先删当天再插入通过的（REPLACE 语义下保持唯一索引不冲突）
            if (dropped.isNotEmpty()) {
                dao.deleteByDate(tradeDate)
                val keep = passed + untouched
                if (keep.isNotEmpty()) dao.insertAll(keep)
            }
            val summary = "AI精选质量闸门：保留 ${passed.size} 只（共振≥$RESONANCE/分≥$GATE_SCORE，趋势加权放行 $trendPassed 只），剔除 ${dropped.size} 只弱票"
            Log.i(TAG, "[$tradeDate] $summary")
            if (dropped.isNotEmpty()) {
                Log.i(TAG, "[$tradeDate] 剔除明细: " + dropped.take(20).joinToString(", ") {
                    val reso = it.second
                    "$it.first(共振$reso, 分${it.third})"
                })
            }
            mainHandler.post {
                android.widget.Toast.makeText(context, summary, android.widget.Toast.LENGTH_LONG).show()
            }
        } catch (e: Exception) {
            Log.w(TAG, "[$tradeDate] AI 精选质量闸门执行失败: ${e.message}", e)
        } finally {
            doneAtMs[tradeDate] = System.currentTimeMillis()
        }
    }
}
