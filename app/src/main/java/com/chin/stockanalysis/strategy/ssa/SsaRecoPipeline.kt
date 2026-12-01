package com.chin.stockanalysis.strategy.ssa

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.data.HistoricalDataFetcher
import com.chin.stockanalysis.strategy.ssa.SsaHybridEngine.Bar
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.joinAll
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import java.io.File
import java.time.LocalDate
import java.time.temporal.ChronoUnit
import java.util.concurrent.atomic.AtomicInteger

/**
 * ## 每日荐股管线（全量构建 + 每日增量更新）
 *
 * 数据链路：688 核心池（[HistoricalDataFetcher.getCoreStockPool]）→
 * Room 日线快照库（dailySnapshotDao，[HistoricalDataFetcher.fetchStockLatest] 联网补拉）→
 * [Bar] → [SsaRecoStore]（seedMissing 幂等构建 / dailyUpdate 增量步进）→ 推荐卡片。
 *
 * 调用约定（全部挂起，UI 层用 lifecycleScope/viewModelScope 后台触发）：
 *  - [buildAll]：首次全量构建，幂等可续跑可取消（中断后再调自动跳过已完成票）；
 *    688 票预计 20~40 分钟（网络拉取为主），进度回调逐票上报。
 *  - [refreshAll]：每日更新，按每票本地最新日自动补拉缺口日线（覆盖节假日），
 *    4 路并行拉取 → 串行增量步进；688 票约 2~5 分钟。
 *  - 触发时机由 UI/调用方决定（如推荐页打开时检查当日是否已更新）。
 */
class SsaRecoPipeline(context: Context) {

    /** 荐股快照存储（filesDir/ssa_reco） */
    val store: SsaRecoStore = SsaRecoStore(File(context.filesDir, "ssa_reco"))

    private val appContext = context.applicationContext

    companion object {
        /** 初次构建联网拉取的历史天数（约 900 自然日 ≈ 600 交易日） */
        private const val SEED_FETCH_DAYS = 900
        /** 初次构建本地最少根数（低于则联网补拉） */
        private const val SEED_MIN_LOCAL = 500
        /** 有效日线最少根数（低于视为无数据） */
        private const val MIN_BARS = 150
        /** 每日增量并行拉取路数 */
        private const val PARALLEL = 4
    }

    /**
     * 单票日线：Room 库优先；[incremental]=false（构建）本地不足 [SEED_MIN_LOCAL] 根时联网补拉；
     * [incremental]=true（每日更新）按本地最新日距今天数补拉缺口（+10 缓冲覆盖节假日，久未打开自动补长段）。
     * @return 过滤无效值后的日期升序 Bar 列表；不足 [MIN_BARS] 根返回 null
     */
    suspend fun loadDailyBars(code: String, incremental: Boolean): List<Bar>? =
        withContext(Dispatchers.IO) {
            val db = StockDatabase.getInstance(appContext)
            suspend fun read() =
                runCatching { db.dailySnapshotDao().getByCode(code, 2000) }.getOrDefault(emptyList())
            val fetcher = HistoricalDataFetcher(appContext)
            var local = read()
            if (incremental) {
                val gapDays = try {
                    val last = local.maxOfOrNull { it.date }
                    if (last == null) SEED_FETCH_DAYS
                    else (ChronoUnit.DAYS.between(LocalDate.parse(last), LocalDate.now()) + 10L)
                        .coerceIn(10L, SEED_FETCH_DAYS.toLong()).toInt()
                } catch (e: Exception) { SEED_FETCH_DAYS }
                runCatching { fetcher.fetchStockLatest(code, gapDays) }
                local = read()
            } else if (local.size < SEED_MIN_LOCAL) {
                runCatching { fetcher.fetchStockLatest(code, SEED_FETCH_DAYS) }
                local = read()
            }
            val bars = local.asSequence()
                .filter { it.close > 0 && it.high > 0 && it.low > 0 }
                .sortedBy { it.date }
                .map { Bar(it.date, it.open.ifZero(it.close), it.high, it.low, it.close) }
                .toList()
            if (bars.size < MIN_BARS) null else bars
        }

    private fun Double.ifZero(f: Double) = if (this == 0.0) f else this

    /**
     * 全量构建（幂等可续跑）：对核心池中缺状态的票逐票 classifyOnly→recommendedParams→seed→落盘。
     * 单票数据拉取失败自动留待下次；[isCancelled] 随时中断。
     * @return 本次完成（成功 seed）票数
     */
    suspend fun buildAll(
        codes: List<String>,
        isCancelled: () -> Boolean = { false },
        onProgress: (done: Int, total: Int, code: String) -> Unit = { _, _, _ -> }
    ): Int = withContext(Dispatchers.IO) {
        store.seedMissing(
            codes,
            barsProvider = { code -> runBlocking { loadDailyBars(code, incremental = false) } },
            isCancelled = isCancelled,
            onProgress = onProgress
        )
    }

    /**
     * 补齐池内未建档的票（幂等：已有状态的跳过）。用于「每日更新」「寻优」前自动补建，
     * 避免只处理已建档的一小部分（如 64/361）。
     * @return 本次新建档票数
     */
    suspend fun ensureSeeded(
        codes: Collection<String>,
        isCancelled: () -> Boolean = { false },
        onProgress: (done: Int, total: Int, code: String) -> Unit = { _, _, _ -> }
    ): Int = withContext(Dispatchers.IO) {
        val idx = store.loadIndex().keys
        val missing = codes.filter { it !in idx }.distinct().sorted()
        if (missing.isEmpty()) return@withContext 0
        store.seedMissing(
            missing,
            barsProvider = { code -> runBlocking { loadDailyBars(code, incremental = false) } },
            isCancelled = isCancelled,
            onProgress = onProgress
        )
    }

    /**
     * 每日更新：[PARALLEL] 路并行按票补拉缺口日线 → [SsaRecoStore.dailyUpdate] 增量步进
     * （重复日期自动去重；label 迁移自动全史重 seed）。传入 [only] 时先补建池内未建档的票。
     * @return 更新后的全部推荐卡片（含未变动票的缓存卡片）
     */
    suspend fun refreshAll(
        only: Set<String>? = null,
        isCancelled: () -> Boolean = { false },
        onSeed: (done: Int, total: Int, code: String) -> Unit = { _, _, _ -> },
        onFetch: (done: Int, total: Int) -> Unit = { _, _ -> },
        onUpdate: (done: Int, total: Int, code: String) -> Unit = { _, _, _ -> }
    ): List<SsaRecoStore.RecoCard> = withContext(Dispatchers.IO) {
        if (only != null) ensureSeeded(only, isCancelled, onSeed)
        val codes = store.loadIndex().keys.filter { only == null || it in only }.toList()
        val barsByCode = HashMap<String, List<Bar>>(codes.size)
        val sem = Semaphore(PARALLEL)
        val done = AtomicInteger(0)
        if (codes.isNotEmpty()) {
            coroutineScopeWide {
                codes.map { code ->
                    launch {
                        sem.withPermit {
                            if (!isCancelled()) {
                                runCatching { loadDailyBars(code, incremental = true) }
                                    .getOrNull()?.let { synchronized(barsByCode) { barsByCode[code] = it } }
                            }
                        }
                        onFetch(done.incrementAndGet(), codes.size)
                    }
                }.joinAll()
            }
        }
        val cards = if (isCancelled()) store.loadLatestCards()
            else store.dailyUpdate(barsByCode, onProgress = onUpdate)
        runCatching { archiveDailyTop10(cards) }
        cards
    }

    /**
     * 推荐打分（UI 排序与日历归档共用此口径，避免不一致）：
     *  历史买入质量(avgRet5×2 + win3×0.15) + 建议类型(买+6/持+2)
     *  + cy 低位回升加分(谷底+10/半低位+4/高位回落-6) + 近30日买入实测 r3 均值×0.8
     */
    fun recoScore(c: SsaRecoStore.RecoCard): Double {
        val s = c.snap
        var sc = s.buyStat.avgRet5Pct * 2.0 + s.buyStat.win3Pct * 0.15
        sc += if (s.advice == SsaHybridEngine.BUY) 6.0 else 2.0
        val cy = s.cy30Tail
        if (cy.size >= 6) {
            val sp = cy.max() - cy.min()
            if (sp > 1e-12) {
                val pos = (cy.last() - cy.min()) / sp
                val slope = cy.last() - cy[cy.size - 4]
                when {
                    pos < 0.35 && slope > 0 -> sc += 10.0
                    pos < 0.50 && slope > 0 -> sc += 4.0
                    pos > 0.80 && slope < 0 -> sc -= 6.0
                }
            }
        }
        val hits = s.recentAdvices.filter { it.advice == SsaHybridEngine.BUY && it.r3 != null }
        if (hits.isNotEmpty()) sc += hits.map { it.r3!! }.average() * 0.8
        return sc
    }

    /** 归档当日 Top10 推荐快照（日历表用），并回填历史次日收益 */
    private fun archiveDailyTop10(cards: List<SsaRecoStore.RecoCard>) {
        if (cards.isEmpty()) return
        val date = cards.maxOfOrNull { it.snap.date } ?: return
        val scored = cards.filter {
            it.snap.advice == SsaHybridEngine.BUY || it.snap.advice == SsaHybridEngine.HOLD_POS
        }.map { it to recoScore(it) }.sortedByDescending { it.second }
        val picks = scored.take(10).map { (c, sc) ->
            SsaRecoStore.PickRecord(code = c.code, close = c.snap.close, advice = c.snap.advice, score = sc)
        }
        if (picks.isNotEmpty()) store.saveDailySnapshot(date, picks)
        // 回填历史收益：带 K 线日期，只有日期晚于推荐日才结算
        val latest = cards.associate { it.code to (it.snap.date to it.snap.close) }
        store.backfillReturns(latest)
    }

    /** 小工具：跨平台协程作用域（避免在 API 26 以下用 coroutineScope 嵌套问题） */
    private suspend fun <T> coroutineScopeWide(block: suspend kotlinx.coroutines.CoroutineScope.() -> T): T =
        kotlinx.coroutines.coroutineScope(block)
}
