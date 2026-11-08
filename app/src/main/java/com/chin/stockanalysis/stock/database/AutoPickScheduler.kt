package com.chin.stockanalysis.stock.database

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.cloud.CloudSyncManager
import com.chin.stockanalysis.daemon.AutoPickRhythm
import com.chin.stockanalysis.notification.TradeNotifier
import com.chin.stockanalysis.strategy.HoldingPeriod
import com.chin.stockanalysis.strategy.Strategy
import com.chin.stockanalysis.strategy.StrategyEngineHolder
import com.chin.stockanalysis.strategy.topology.nodes.PhaseAlgo
import com.chin.stockanalysis.strategy.topology.xml.DagTradeExecutor
import com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader
import com.chin.stockanalysis.ui.TradingDayPickerView
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate
import java.time.LocalTime
import java.time.format.DateTimeFormatter

/**
 * 盘中自动四周期全市场选股调度器（交易时段每 10 分钟一轮，与 PC _publish_candidates.py 守护间隔一致）。
 *
 * 机制（与工作台「一键建仓」useCommon 模式一致）：
 *   1. 先跑公共研判 usecase "common"，拿到 n_market_direction / n_pool / n_adaptive 等 stageOutputs；
 *   2. 依次对 3 个周期专属 usecase（short_term_period / mid_term_period / long_term_period）
 *      播种执行，saveAsAiOnly=true 只选股不建仓；
 *   3. DagTradeExecutor 落库：不写 user_watchlist（避免覆盖用户自选盯盘状态），AI 精选以 auto_ 前缀
 *      source 标记（监控/迁移自动跳过，调度器每轮开始清理上一轮残留）；
 *   4. 四周期登记到 AiSelectionQualityGate，最后一周期执行完成即自动过滤收敛；
 *   5. 读当天 auto_* 候选，与上一轮名单有变化才推送「仅系统通知栏」（不触发微信渠道）。
 *
 * 数据前提：当日 daily_snapshot 需足够（AppBackgroundRunner 启动同步 + 盘中 30 分钟优先池刷新保障），
 * 不足时本轮跳过等下一轮。
 */
object AutoPickScheduler {
    private const val TAG = "AutoPickScheduler"

    /** 调度周期（与 PC _publish_candidates.py 守护一致：每 10 分钟一轮） */
    private const val ROUND_INTERVAL_MS = 10 * 60 * 1000L
    private const val TICK_MS = 60 * 1000L

    /** 当日快照数量下限（不足说明当日数据未同步，放弃本轮） */
    private const val MIN_SNAPS = 120

    /** 通知标题固定 → 同 id 覆盖旧通知，避免通知栏堆积 */
    private const val NOTIFY_TITLE = "🤖 盘中自动选股·四周期"
    private const val AUTO_PREFIX = "auto_"

    /** 全部账户合计持仓上限（2026-10-31 用户口径：持仓总数 3~6 只；基金单账户最多 2 只） */
    private const val TOTAL_HOLD_CAP = 6

    /** 基金轮 usecase（与 FundQuantFragment 同一条链 etf_five_condition） */
    private const val FUND_USECASE = "etf_five_condition"

    private data class PeriodPlan(
        val usecaseId: String,
        val shortKey: String,
        val label: String,
        val holding: HoldingPeriod
    )

    /** 周期标签表（只用于通知文案；usecase id 随当日 regime 动态生成）。 */
    private val PLAN_LABELS = listOf(
        Plan("shortterm", "短线"),
        Plan("midterm", "中线"),
        Plan("longterm", "长线")
    )

    private data class Plan(val shortKey: String, val label: String)

    /**
     * 四相五层链的 usecase id（2026-11-01 切换，与 PC `usecase_screen.py` 同口径）：
     * 结构由 period 决定（5 层 XML 唯一），环境由 stake 决定（bullish/oscillation/bearish）。
     * stake 每天按实测大盘 regime 选，不写死 —— 避免「已经跌透还按 bullish 的 15% 仓位干」。
     *
     * 2026-11-04 用户口径（定稿）：**只有长线走四相**，短线/中线继续走三态链。
     *   长线：四相净值 1.06 vs 三态 0.61（三态长线 18 年负收益、胜率 47.1%）→ 四相
     *   短线：三态 20 日净值 4.27 vs 四相 2.85（5 日 7.70 vs 1.46）→ 三态
     *   中线：两者打平（1.35 vs 1.24），沿用三态
     * 原全局开关 prefs `strategy.phase_chain` 与选股页「四相/三态」胶囊已删除。
     */
    private fun periodPlans(stake: String): List<PeriodPlan> = listOf(
        PeriodPlan("short_term_period", "shortterm", "短线", HoldingPeriod.SHORT),
        PeriodPlan("mid_term_period", "midterm", "中线", HoldingPeriod.MID),
        PeriodPlan("phase_long_$stake", "longterm", "长线", HoldingPeriod.LONG)
    )

    /** 当日大盘三态 → stake。口径 = `_market_env.state3`（Pro 版 PhaseAlgo.state3 一比一镜像）。 */
    private suspend fun resolveStake(db: StockDatabase): String {
        return try {
            val dao = db.dailySnapshotDao()
            var bars = PhaseAlgo.barsOf(dao.getByCode("sh000001", 120))
            if (bars.size < 60) bars = PhaseAlgo.barsOf(dao.getByCode("sh000300", 120))
            if (bars.size < 60) return "oscillation"
            when (PhaseAlgo.state3(bars).label) {
                "强势" -> "bullish"
                "跌透" -> "bearish"
                else -> "oscillation"
            }
        } catch (e: Exception) {
            Log.w(TAG, "大盘三态判定失败，按震荡(oscillation)处理: ${e.message}")
            "oscillation"
        }
    }

    @Volatile
    private var job: Job? = null

    @Volatile
    private var roundBusy = false

    private var lastRoundStartAt = 0L

    @Volatile
    private var lastNotifiedSig = emptySet<String>()

    /** 轮询循环已由 AutoPickDaemon 接管：应用级 scope + 墙钟补跑 + 失败也标记轮时刻。 */
    @Suppress("UNUSED_PARAMETER")
    fun start(context: Context, scope: CoroutineScope) {
        Log.i(TAG, "自动选股由 AutoPickDaemon 按墙钟节奏驱动")
    }

    /**
     * 供 AutoPickDaemon / 悬浮窗【更新】调用：执行一轮，返回本轮候选数。
     *
     * `allowStale=true` 仅用于**用户手动点更新**：跳过「当日 daily_snapshot 数量」检查
     * （非交易日 / 日线还没同步时守护会静默跳过本轮，手动点更新不应没反应）。
     * 选股本身仍用 [TradingDayPickerView.recentTradingDay] 最近交易日口径，不用未来数据。
     * 自动守护一律走默认 false，行为零变化。
     */
    suspend fun triggerRound(context: Context, allowStale: Boolean = false): Int {
        runRound(context.applicationContext, allowStale)
        return try {
            val today = LocalDate.now().format(DateTimeFormatter.ISO_LOCAL_DATE)
            StockDatabase.getInstance(context).aiSelectedStockDao().getByDate(today)
                .count { it.source.startsWith(AUTO_PREFIX) }
        } catch (_: Exception) { 0 }
    }

    private suspend fun runRound(context: Context, allowStale: Boolean) {
        if (roundBusy) return
        roundBusy = true
        lastRoundStartAt = System.currentTimeMillis()
        val startedAt = LocalTime.now().format(DateTimeFormatter.ofPattern("HH:mm"))
        try {
            val db = StockDatabase.getInstance(context)
            val today = LocalDate.now().format(DateTimeFormatter.ISO_LOCAL_DATE)

            // 1) 数据就绪检查：当日快照不足则本轮跳过（等后台同步完成后下一轮再跑）
            val snapCount = try { db.dailySnapshotDao().getByDate(today).size } catch (_: Exception) { 0 }
            if (snapCount < MIN_SNAPS && !allowStale) {
                Log.i(TAG, "⏭️ $startedAt 本轮跳过：当日快照仅 $snapCount 条（< $MIN_SNAPS），等待数据同步")
                return
            }
            if (allowStale && snapCount < MIN_SNAPS)
                Log.i(TAG, "▶ $startedAt 手动更新：当日快照仅 $snapCount 条，按最近交易日口径强制跑一轮")

            // 2) 刷新当日实时行情（全量 universe，严格绑定每次选股执行；
            //    复用 refreshPriorityPool：实仓+AI精选+自选+板块龙头+ETF成分股，保障技术面/打分用当日数据）
            try {
                AppBackgroundRunner.refreshRealtimeForUniverse(context)
            } catch (e: Exception) { Log.w(TAG, "实时行情刷新失败(非致命): ${e.message}") }

            // ── P2：PC 主算优先（跟随者模式）──
            // PC = 唯一主算（714 只全历史 K 线 + 拟合 + 宏观情报）；APK 只在断网/PC 未跑时本地兜底，
            // 避免两端各自全量选股产生两套 auto_* 结果污染胜率台账。
            if (com.chin.stockanalysis.daemon.AutoPickDaemon.isFollowPcEnabled(context)) {
                // 2026-11-07：每轮先拉一次 PC 主算候选，避免 APK 拿隔日缓存还误判为「今日主算」。
                try {
                    val cloud = CloudSyncManager(context)
                    val cfg = cloud.loadConfig()
                    if (cloud.isConfigured(cfg)) cloud.downloadCandidates(cfg)
                } catch (e: Exception) {
                    Log.w(TAG, "PC 主算候选下载失败(用本地缓存判断): ${e.message}")
                }
                val pc = com.chin.stockanalysis.daemon.PcCandidateBridge.readToday(context)
                if (pc != null) {
                    try {
                        db.aiSelectedStockDao().deleteByDateAndSourcePrefix(today, "$AUTO_PREFIX%")
                        db.aiSelectedStockDao().insertAll(pc.map { q ->
                            com.chin.stockanalysis.stock.database.AiSelectedStockEntity(
                                stockCode = q.code, stockName = q.name,
                                source = (if (q.auction) "auto_auction_" else "auto_pc_") + q.period,
                                selectedDate = today, score = q.score,
                                reason = "PC主算 candidates.json", buyPrice = q.price
                            )
                        })
                        Log.i(TAG, "☁ PC 主算候选 " + pc.size + " 只已落库（跳过本地 DAG）")
                        // 用户口径：跟随 PC 主算也必须写 APK 精选，并即时上行给 PC 台账。
                        pushToApkPicks(context, db, today)
                        uploadApkPicksToCos(context, db, today)
                        notifyIfChanged(context, db, today)
                        return
                    } catch (e: Exception) {
                        Log.w(TAG, "PC 候选落库失败，回退本地 DAG: " + (e.message ?: ""))
                    }
                } else {
                    Log.i(TAG, "PC 候选缺失/非当日 → 本地 DAG 兜底")
                }
            }

            // 3) 清理上一轮 auto_* AI 精选残留（本轮结果 = 全新一轮，避免堆积）
            try {
                db.aiSelectedStockDao().deleteByDateAndSourcePrefix(today, "$AUTO_PREFIX%")
            } catch (_: Exception) {}

            // 4) 市场公共研判（大盘→风格→板块 + 选股公共数据准备），产出播种 stageOutputs
            StrategyEngineHolder.init(context)
            val engine = StrategyEngineHolder.get()
            val commonStrategies = engine.getEnabledStrategiesByPeriod(HoldingPeriod.SHORT)
            UseCaseLoader.init(context, commonStrategies)
            val tradeDate = TradingDayPickerView.recentTradingDay().format(DateTimeFormatter.ISO_LOCAL_DATE)
            val seed: Map<String, Any?>
            try {
                val common = UseCaseLoader.run("common", tradeDate)
                seed = if (common.success) common.stageOutputs else emptyMap()
                if (seed.isEmpty()) Log.w(TAG, "⚠️ 公共研判未产出 stageOutputs，周期 pipeline 将按缺失处理")
            } catch (e: Exception) {
                Log.w(TAG, "⚠️ 公共研判异常，本轮放弃: ${e.message}", e)
                return
            }

            // 5) 三周期顺序执行（saveAsAiOnly + autoPick：不写自选，AI 精选用 auto_ 源标记）
            //    2026-11-04：长线走 phase_long_{stake}，短/中线继续 *_period（三态）
            val stake = resolveStake(db)
            Log.i(TAG, "长线→四相 stake=$stake；短/中线→三态（$startedAt）")
            for (plan in periodPlans(stake)) {
                try {
                    val strategies = engine.getEnabledStrategiesByPeriod(plan.holding)
                    if (strategies.isEmpty()) {
                        Log.i(TAG, "[${plan.label}] 无启用策略，跳过")
                        continue
                    }
                    DagTradeExecutor.execute(
                        context = context,
                        useCaseId = plan.usecaseId,
                        tradeDate = tradeDate,
                        today = today,
                        strategies = strategies,
                        orderType = plan.shortKey,
                        importDays = 0,
                        saveAsAiOnly = true,
                        autoPick = true,
                        seedStageOutputs = seed
                    )
                } catch (e: Exception) {
                    Log.w(TAG, "[自动选股-${plan.label}] 执行失败: ${e.message}", e)
                }
            }

            // 5.5) 基金轮（2026-10-31 用户口径：要 → 把 etf_five_condition 挂进自动调度，
            //      让 FundQuant 账户自动建仓；单账户最多 2 只）
            try {
                DagTradeExecutor.execute(
                    context = context,
                    useCaseId = FUND_USECASE,
                    tradeDate = tradeDate,
                    today = today,
                    strategies = commonStrategies,
                    orderType = "fund",
                    importDays = 0,
                    saveAsAiOnly = true,
                    autoPick = true,
                    seedStageOutputs = seed
                )
                val fundRows = db.aiSelectedStockDao().getByDate(today)
                    .filter { it.source.startsWith("$AUTO_PREFIX$FUND_USECASE") }
                    .sortedByDescending { it.score }
                    .distinctBy { it.stockCode }
                if (fundRows.isNotEmpty()) {
                    com.chin.stockanalysis.strategy.trade.SimulatedPickEngine.refine(
                        context,
                        com.chin.stockanalysis.strategy.trade.SimulatedPickEngine.FUND_ACCOUNT,
                        "auto_fund",
                        fundRows.map {
                            com.chin.stockanalysis.strategy.trade.SimulatedPickEngine.SimCandidate(
                                it.stockCode, it.stockName, it.score, it.buyPrice
                            )
                        }
                    )
                    Log.i(TAG, "📥 基金轮：${fundRows.size} 只候选 → FundQuant（最多 " +
                        "${com.chin.stockanalysis.strategy.trade.SimulatedPickEngine.FUND_MAX_HOLD} 只）")
                }
            } catch (e: Exception) {
                Log.w(TAG, "基金自动轮失败(非致命): ${e.message}")
            }

            // 6) 自动建仓到「APK 精选」账户 + 即时上行 COS（2026-11-07 用户口径）。
            //    PC 主算分支也会走同一套 helper，保证两端写库/回传逻辑完全一致。
            pushToApkPicks(context, db, today)
            uploadApkPicksToCos(context, db, today)

            // 7) 读本轮候选并推送（仅系统通知栏；名单与上轮无变化不重复打扰）
            val total = try {
                db.aiSelectedStockDao().getByDate(today).count { it.source.startsWith(AUTO_PREFIX) }
            } catch (_: Exception) { 0 }
            notifyIfChanged(context, db, today)
            Log.i(TAG, "✅ $startedAt 自动选股本轮完成，候选 $total 只")
        } catch (e: Exception) {
            Log.w(TAG, "⚠️ 自动选股本轮异常: ${e.message}", e)
        } finally {
            roundBusy = false
        }
    }

    /** 本轮 auto_* 候选 →「持仓 → APK 精选」账户；PC 主算 / 本地 DAG 共用。 */
    private suspend fun pushToApkPicks(context: Context, db: StockDatabase, today: String) {
        try {
            val picks = db.aiSelectedStockDao().getByDate(today)
                .filter { it.source.startsWith(AUTO_PREFIX) }
                .sortedByDescending { it.score }
                .distinctBy { it.stockCode }
            val totalActive = db.realPositionDao().getAllActive().count { it.isActive }
            if (totalActive >= TOTAL_HOLD_CAP) {
                Log.i(TAG, "💡 全账户合计已持 $totalActive 只 ≥ 上限 $TOTAL_HOLD_CAP，本轮不新增建仓")
            } else if (picks.isNotEmpty()) {
                val cands = picks.map {
                    com.chin.stockanalysis.strategy.trade.SimulatedPickEngine.SimCandidate(
                        it.stockCode, it.stockName, it.score, it.buyPrice
                    )
                }
                com.chin.stockanalysis.strategy.trade.SimulatedPickEngine.refine(
                    context,
                    com.chin.stockanalysis.strategy.trade.HoldingsAccountStore.ID_MAIN,
                    "auto", cands
                )
                Log.i(TAG, "📥 本轮候选已写入 APK 精选账户：${cands.size} 只")
            }
        } catch (e: Exception) {
            Log.w(TAG, "自动建仓到 APK 精选失败(非致命): ${e.message}")
        }
    }

    /** 本轮 APK 精选即时上行 COS；PC `sync_apk_picks_latest()` 每轮守护读取后归档。 */
    private suspend fun uploadApkPicksToCos(context: Context, db: StockDatabase, today: String) {
        try {
            val rows = db.aiSelectedStockDao().getByDate(today)
                .filter { it.source.startsWith(AUTO_PREFIX) }
                .sortedByDescending { it.score }
                .distinctBy { it.stockCode }
            if (rows.isEmpty()) return
            val nowMs = System.currentTimeMillis()
            val sig = rows.map { "${it.stockCode}_${it.score.toInt()}_${it.source}" }
                .sorted().joinToString("|")
            if (!AutoPickRhythm.shouldUploadPicks(context, sig, nowMs)) return
            val arr = JSONArray()
            rows.forEach { r ->
                val period = r.source.removePrefix(AUTO_PREFIX).ifBlank { "auto" }
                arr.put(JSONObject()
                    .put("stock_code", r.stockCode)
                    .put("stock_name", r.stockName)
                    .put("trade_date", r.selectedDate.ifBlank { today })
                    .put("selected_date", r.selectedDate.ifBlank { today })
                    .put("strategy_id", "apk_$period")
                    .put("order_type", period)
                    .put("account_id", "main")
                    .put("source", r.source)
                    .put("buy_price", r.buyPrice)
                    .put("quantity", 100)
                    .put("score_at_buy", r.score)
                    .put("reason", r.reason)
                    .put("_from", "apk_picks_latest"))
            }
            val doc = JSONObject()
                .put("generated_at", nowMs)
                .put("asof", today)
                .put("device", android.os.Build.MODEL)
                .put("source", "apk_auto_pick")
                .put("item_count", rows.size)
                .put("items", arr)
            val cloud = CloudSyncManager(context)
            val cfg = cloud.loadConfig()
            if (!cloud.isConfigured(cfg)) return
            val r = cloud.uploadApkPicksLatest(cfg, doc.toString())
            if (r.isSuccess) Log.i(TAG, "☁ APK 精选即时上行 ${rows.size} 只 → ${cfg.apkPicksKey}")
            else Log.w(TAG, "APK 精选上行失败: ${r.exceptionOrNull()?.message}")
        } catch (e: Exception) {
            Log.w(TAG, "APK 精选即时上行异常(非致命): ${e.message}")
        }
    }

    private suspend fun notifyIfChanged(context: Context, db: StockDatabase, today: String) {
        val rows = try {
            db.aiSelectedStockDao().getByDate(today).filter { it.source.startsWith(AUTO_PREFIX) }
        } catch (_: Exception) {
            return
        }
        if (rows.isEmpty()) return

        // 本轮信号指纹（stock + 分数）：仅用于正文标注是否与上轮一致
        val sig = rows.map { "${it.stockCode}_${it.score.toInt()}" }.toSet()
        val unchanged = sig.isNotEmpty() && sig == lastNotifiedSig
        lastNotifiedSig = sig

        // 每日节奏前导（08:00/09:00 情报：板块 + 候选 + 快讯），满足「09:30 综合 1 和 2 的信息」
        val preamble = try {
            DailyRhythmScheduler.roundPreamble(context)
        } catch (_: Exception) {
            ""
        }

        val bySource = rows.groupBy { it.source }
        val body = buildString {
            if (preamble.isNotBlank()) {
                append(preamble).append('\n')
            }
            append("🕙 ${LocalTime.now().format(DateTimeFormatter.ofPattern("HH:mm"))} 盘中轮")
            if (unchanged) append("（名单较上轮无变化）")
            append("\n")
            for ((source, list) in bySource) {
                val label = PLAN_LABELS.firstOrNull { "$AUTO_PREFIX${it.shortKey}" == source }?.label
                    ?: source.removePrefix(AUTO_PREFIX)
                val top = list.sortedByDescending { it.score }.take(5)
                append('「').append(label).append("」")
                append(' ')
                append(top.joinToString("  ") { st ->
                    "${st.stockName.take(4)} ${"%.0f".format(st.score)}分"
                })
                append('\n')
            }
            append("打开 App 查看「AI 精选」详情")
        }.trim()

        try {
            // 用户要求：09:30 起每 15 分钟推送一次 → 不再因名单未变而静默
            val sigStr = sig.sorted().joinToString("|")
            val seg = com.chin.stockanalysis.daemon.AutoPickRhythm.sessionAt(java.time.LocalDateTime.now()) ?: "am"
            if (com.chin.stockanalysis.daemon.AutoPickRhythm.shouldPush(context, sigStr, seg, System.currentTimeMillis(), rows.isEmpty())) {
        TradeNotifier.sendSystemOnly(context, NOTIFY_TITLE, body, tag = "AUTO_PICK_$today")
        Log.i(TAG, "🔔 自动选股通知已推送（${rows.size} 只候选${if (unchanged) "，名单未变" else ""}）")
            } else {
                Log.i(TAG, "名单未变且未到 2h 心跳，跳过推送（仍计算与落库）")
            }

        } catch (e: Exception) {
            Log.w(TAG, "自动选股通知失败: ${e.message}")
        }
        // 推送账本留痕（新闻 + 推送的股票，满足「存储到数据库」）
        try {
            DailyRhythmScheduler.logRound(
                context, NOTIFY_TITLE, body, rows.map { it.stockCode }
            )
        } catch (_: Exception) {
        }
    }
}
