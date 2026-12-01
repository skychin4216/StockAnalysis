package com.chin.stockanalysis.strategy.bb

import android.content.Context
import com.chin.stockanalysis.strategy.ssa.SsaRecoPipeline
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.joinAll
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext
import java.io.File
import java.util.concurrent.atomic.AtomicInteger

/**
 * ## BB（布林极限）每日荐股管线
 *
 * 数据链路复用 [SsaRecoPipeline.loadDailyBars]（Room 快照库 + 联网补拉），
 * 落到 [BbRecoStore]（filesDir/bb_reco）：seed 幂等构建 / dailyUpdate 全史重放。
 *
 *  - [buildAll]：首次全量构建，幂等可续跑可取消；
 *  - [refreshAll]：每日更新，先 [ensureSeeded] 补齐池内未建档票，
 *    再 4 路并行补拉缺口日线 → 串行全史重放评估。
 */
class BbRecoPipeline(context: Context) {

    /** 荐股快照存储（filesDir/bb_reco） */
    val store: BbRecoStore = BbRecoStore(File(context.filesDir, "bb_reco"))

    private val dataPipe = SsaRecoPipeline(context)

    companion object {
        private const val PARALLEL = 4
    }

    private suspend fun loadDailyBars(code: String, incremental: Boolean): List<BbRecoCore.Bar>? =
        dataPipe.loadDailyBars(code, incremental)?.map {
            BbRecoCore.Bar(it.date, it.open, it.high, it.low, it.close)
        }

    /** 全量构建（幂等可续跑）：对缺状态的票逐票取数→评估→落盘 */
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

    /** 补齐池内未建档的票（幂等：已有状态的跳过） */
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
     * 每日更新：先补建未建档票 → [PARALLEL] 路并行补拉缺口日线 → 串行全史重放。
     * 更新完成后自动保存当日 Top10 快照到历史，并回填历史推荐收益。
     * @return 更新后的全部推荐卡片（含未变动票的缓存卡片）
     */
    suspend fun refreshAll(
        only: Set<String>? = null,
        isCancelled: () -> Boolean = { false },
        onSeed: (done: Int, total: Int, code: String) -> Unit = { _, _, _ -> },
        onFetch: (done: Int, total: Int) -> Unit = { _, _ -> },
        onUpdate: (done: Int, total: Int, code: String) -> Unit = { _, _, _ -> }
    ): List<BbRecoStore.RecoCard> = withContext(Dispatchers.IO) {
        if (only != null) ensureSeeded(only, isCancelled, onSeed)
        val codes = store.loadIndex().keys.filter { only == null || it in only }.toList()
        val barsByCode = HashMap<String, List<BbRecoCore.Bar>>(codes.size)
        val sem = Semaphore(PARALLEL)
        val done = AtomicInteger(0)
        if (codes.isNotEmpty()) {
            kotlinx.coroutines.coroutineScope {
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
        // 保存当日 Top10 快照 + 回填历史收益
        runCatching { archiveDailyTop10(cards) }
        cards
    }

    /**
     * 从推荐卡片中选出 Top10（买入/持有按打分），保存为当日历史快照，
     * 并用最新收盘价回填历史推荐的次日收益。
     */
    private fun archiveDailyTop10(cards: List<BbRecoStore.RecoCard>) {
        if (cards.isEmpty()) return
        val date = cards.maxOfOrNull { it.snap.date } ?: return
        val scored = cards
            .filter { BbRecoCore.trendOk(it.snap) }   // 与 UI 一致：剔除下降段反弹票
            .map { it to score(it) }
            .sortedByDescending { it.second }
        val picks = scored.take(10).map { (c, sc) ->
            BbRecoStore.PickRecord(
                code = c.code,
                close = c.snap.close,
                advice = c.snap.advice,
                score = sc
            )
        }
        if (picks.isNotEmpty()) store.saveDailySnapshot(date, picks)
        // 回填历史收益：带上 K 线日期，只有日期晚于推荐日才结算
        val latest = cards.associate { it.code to (it.snap.date to it.snap.close) }
        store.backfillReturns(latest)
    }

    /** 推荐打分：统一走 BbRecoCore.recoScore（含趋势闸门） */
    private fun score(c: BbRecoStore.RecoCard): Double = BbRecoCore.recoScore(c.snap)
}
