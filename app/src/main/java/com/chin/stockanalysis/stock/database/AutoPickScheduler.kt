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
    /** WBO 候选落库（AI 精选）：2026-12-08 抽出，供 DAG / 本机直扫两条路径共用。 */
    private suspend fun insertPicks(
        db: StockDatabase,
        picks: List<com.chin.stockanalysis.strategy.techsignal.WboShort.Pick>,
        today: String
    ) {
        if (picks.isEmpty()) return
        db.aiSelectedStockDao().insertAll(picks.map { p ->
            AiSelectedStockEntity(
                stockCode = p.code, stockName = p.name,
                source = "${AUTO_PREFIX}wbo_short",
                selectedDate = today, score = p.score,
                reason = p.reason, buyPrice = p.price,   // 2026-12-08：带上入选价，修「成本缺失」
                waveLevel = p.waveLevel, resonance = p.resonance,
                resonanceStrength = p.resonanceStrength
            )
        })
    }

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
            // 2026-11-12 B1：与落库口径统一为「最近交易日」，不再用自然日
            val day = TradingDayPickerView.recentTradingDay()
                .format(DateTimeFormatter.ISO_LOCAL_DATE)
            StockDatabase.getInstance(context).aiSelectedStockDao().getByDate(day)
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
            // 2026-11-12 B1：整轮只用**一个**交易日口径。旧代码 today=LocalDate.now()（自然日）
            // 与 tradeDate=recentTradingDay()（数据日）并存：清理/统计/上行/通知/落库各用一套，
            // 周末、节假日、9:30 盘前会出现「候选写进上一交易日、今天查不到、不上行 COS」。
            val today = TradingDayPickerView.recentTradingDay()
                .format(DateTimeFormatter.ISO_LOCAL_DATE)

            // 1) 数据就绪检查：以「最近交易日」为准
            val snapCount = try { db.dailySnapshotDao().getByDate(today).size } catch (_: Exception) { 0 }
            if (snapCount < MIN_SNAPS && !allowStale) {
                Log.i(TAG, "⏭️ $startedAt 本轮跳过：$today 快照仅 $snapCount 条（< $MIN_SNAPS），等待数据同步")
                return
            }
            if (allowStale && snapCount < MIN_SNAPS)
                Log.i(TAG, "▶ $startedAt 手动更新：$today 快照仅 $snapCount 条，按最近交易日口径强制跑一轮")

            // 2) 刷新当日实时行情（全量 universe，严格绑定每次选股执行；
            //    复用 refreshPriorityPool：实仓+AI精选+自选+板块龙头+ETF成分股，保障技术面/打分用当日数据）
            try {
                AppBackgroundRunner.refreshRealtimeForUniverse(context)
            } catch (e: Exception) { Log.w(TAG, "实时行情刷新失败(非致命): ${e.message}") }

            // ── P2：PC 主算优先（AGENTS.md §3.2，2026-11-10 用户口径澄清）──
            // PC = 主算（优先，714 只全历史 K 线 + 拟合 + 宏观情报 + COS，最主要算者）；
            // APK = 同算法独立实现：push_latest 缺失 / 非当日 / 解析失败时用本机 daily_snapshot
            // 跑完整同口径本地 DAG 兜底（含 5.6 首板三闸 Kotlin 镜像），具备独立运行能力。
            // 两端结果用 source 前缀 auto_pc_* / auto_local_* 分开记账，避免污染胜率台账。
            if (com.chin.stockanalysis.daemon.AutoPickDaemon.isFollowPcEnabled(context)) {
                // 2026-11-09 用户需求⑥：独立 candidates.json 通道已删，PC 主算候选统一由
                // push_latest.json（AutoPickDaemon 15s 轮询 PushBundleIngest 落盘）承载。
                val pc = com.chin.stockanalysis.daemon.PcCandidateBridge.readToday(context)
                if (pc != null) {
                    try {
                        db.aiSelectedStockDao().deleteByDateAndSourcePrefix(today, "$AUTO_PREFIX%")
                        // 2026-12-23 用户硬门槛：每只票本机日线必须到当日 + 买共振≥3
                        val fresh = pc.filter { q ->
                            val hasToday = try {
                                db.dailySnapshotDao().getByDateAndCode(today, q.code) != null
                            } catch (_: Exception) { false }
                            // 2026-12-26 信号日细化：买共振≥3 且 当日卖点=0（同日卖点→买点失效）
                            val resOk = q.sellResonance <= 0 && (q.buyResonance <= 0 || q.buyResonance >= 3)
                            if (!hasToday || !resOk)
                                Log.i(TAG, "⛔ 剔除 ${q.code}：当日K线=$hasToday 买共振=${q.buyResonance} 卖共振=${q.sellResonance}")
                            hasToday && resOk
                        }
                        if (fresh.isEmpty()) {
                            Log.i(TAG, "☁ PC 主算候选全被硬门槛剔除（日线未到当日/共振<3）→ 转本地 DAG")
                            return
                        }
                        com.chin.stockanalysis.daemon.PcCandidateBridge.recordSignals(context, fresh)
                        // 关联 PC 推送的 wave 分级（wave_alerts 顶层结构），按代码归一化取级别
                        val waGrade = runCatching {
                            com.chin.stockanalysis.daemon.PcCandidateBridge.readWaveAlerts(context)
                                ?.let { w -> (w.alerts + w.watch).associate { it.code.takeLast(6) to it.grade } }
                        }.getOrNull().orEmpty()
                        db.aiSelectedStockDao().insertAll(fresh.map { q ->
                            val sigMs = try {
                                if (q.signalTime.length >= 19)
                                    java.text.SimpleDateFormat("yyyy-MM-dd HH:mm:ss", java.util.Locale.CHINA)
                                        .parse(q.signalTime)?.time ?: 0L else 0L
                            } catch (_: Exception) { 0L }
                            com.chin.stockanalysis.stock.database.AiSelectedStockEntity(
                                stockCode = q.code, stockName = q.name,
                                source = (if (q.auction) "auto_auction_" else "auto_pc_") + q.period,
                                selectedDate = today, score = q.score,
                                reason = "PC主算 push_latest.json｜买共振${q.buyResonance}/卖共振${q.sellResonance}｜K线${q.klineDate}",
                                buyPrice = if (q.signalPrice > 0) q.signalPrice else q.price,
                                // 2026-12-07：用 PC pick_meta 的真实入选时刻落库（到秒/分钟），
                                // 2026-12-23：优先用共振信号发生时刻 signal_time。
                                createdAt = if (sigMs > 0) sigMs else
                                    (if (q.pickedAtMs > 0) q.pickedAtMs else System.currentTimeMillis()),
                                waveLevel = waGrade[q.code.takeLast(6)].orEmpty(),
                                resonance = if (q.buyResonance >= 3) 1 else 0,
                                resonanceStrength = q.buyResonance.toDouble()
                            )
                        })
                        Log.i(TAG, "☁ PC 主算候选 " + fresh.size + " 只已落库（跳过本地 DAG）")
                        // 2026-11-11 用户口径：选股（含跟随 PC 主算）与「APK 精选」账户解耦，
                        // 只落 AI 精选候选池 + 上行 PC 台账，不再自动 refine 进账户。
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

            // 3.5) 短线 K 线按需补齐（PC `_dynamic_kline.prepare` / `screen_dag` 的 APK 镜像）
            //   只在「PC 主算缺失 → APK 本地 DAG 独立兜底」这条路径执行（PC 分支上面已 return）。
            //   主库 Room 已有 ≥20 根 → 零网络直接读；只有「龙头/行业/概念」三源里
            //   真正缺 K 线的票才按需拉并落库（限量 10 只 / 8s / 失败冷却 24h / ST 清理）。
            //   绝不读 PC 云端 JSON，符合 apk-pc-data-scope。
            try {
                val dk = com.chin.stockanalysis.strategy.data.DynamicKline
                val st = dk.ensure(context, dk.localCandidates(context))
                Log.i(TAG, "[短线K线] $st")
            } catch (e: Exception) {
                Log.w(TAG, "[短线K线] 按需补齐跳过(非致命): ${e.message}")
            }

            // 4) 市场公共研判（大盘→风格→板块 + 选股公共数据准备），产出播种 stageOutputs
            StrategyEngineHolder.init(context)
            val engine = StrategyEngineHolder.get()
            val commonStrategies = engine.getEnabledStrategiesByPeriod(HoldingPeriod.SHORT)
            UseCaseLoader.init(context, commonStrategies)
            val tradeDate = today   // B1：与清理/落库/统计/上行统一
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
            //    2026-12-20 用户口径：短线→WBO主战场，中线→WBO中线(wbo_mid)，长线→四相
            val stake = resolveStake(db)
            // 2026-12-20 用户口径：大盘下跌/震荡转弱 → 中线/长线/ETF 清仓不选股，只保留短线
            val risk = com.chin.stockanalysis.strategy.techsignal.RiskRegime.evaluate(db)
            if (risk.riskOff) Log.i(TAG, "⛔ 风险闸：${risk.reason} → 中线/长线清仓跳过，只保留短线选股")
            Log.i(TAG, "短线→WBO主战场；中线→WBO中线(wbo_mid)；长线→四相 stake=$stake（$startedAt）")
            for (plan in periodPlans(stake)) {
                if (risk.riskOff && plan.shortKey != "shortterm") {
                    Log.i(TAG, "[${plan.label}] ⛔ 风险闸：${risk.reason} → 清仓不选股")
                    continue
                }
                try {
                    if (plan.shortKey == "shortterm") {
                        // WBO 短线：2026-12-08 起与 PC 同入口 —— 跑 usecase `wbo_short`
                        // （wbo_short_pipeline.xml 的 lookbackDays/maxItems/mainBoardOnly 成为两端唯一事实源），
                        // 从 stageOutputs["wbo_picks"] 取 WboShort.Pick（保留 waveLevel/resonance 字段）。
                        // UseCaseLoader 未初始化 / 执行失败时回退本机直扫，保证守护不空转。
                        val picks = runCatching {
                            val res = com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader
                                .run("wbo_short", tradeDate)
                            val fromDag = res.stageOutputs["wbo_picks"] as? List<*>
                            fromDag?.filterIsInstance<com.chin.stockanalysis.strategy.techsignal.WboShort.Pick>()
                                ?: emptyList()
                        }.getOrNull() ?: emptyList()
                        if (picks.isEmpty()) {
                            val allCodes = try {
                                val room = db.dailySnapshotDao().getAllCodes()
                                com.chin.stockanalysis.strategy.techsignal.WboUniverse
                                    .load(context, room)
                            } catch (_: Exception) { emptyList() }
                            val fallback = com.chin.stockanalysis.strategy.techsignal.WboShort
                                .scan(context, allCodes, asof = tradeDate)
                            if (fallback.isNotEmpty()) {
                                Log.i(TAG, "[WBO短线] DAG 无票 → 本机直扫回退 ${fallback.size} 只")
                            }
                            insertPicks(db, fallback, today)
                        } else {
                            insertPicks(db, picks, today)
                        }
                        Log.i(TAG, "[WBO短线] 主战场候选 ${picks.size} 只（$startedAt）")
                        continue
                    }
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
                // 2026-11-11 用户口径：基金也与其他周期一致——只入 AI 精选候选池，
                // 不再自动 refine 进 FundQuant 账户（推到账户由用户显式触发）。
                Log.i(TAG, "📥 基金轮：${fundRows.size} 只候选（仅入 AI 精选候选池，不自动进 FundQuant 账户）")
            } catch (e: Exception) {
                Log.w(TAG, "基金自动轮失败(非致命): ${e.message}")
            }

            // 5.6) 首板三闸「二次启动」（§58.5，2026-11-10 用户口径：APK 要同算法、有独立性）。
            //    PC 主算分支已在上面 return，能走到这里的只有「PC 推送缺失/非当日 → 本地 DAG 兜底」，
            //    此时 APK 用 daily_snapshot 本机数据独立算与 PC `_first_limit_gate.py` 完全同式的三闸，
            //    结果以 auto_local_first_limit 落库（与 auto_pc_* 分开，不污染胜率台账），
            //    随后与本地 DAG 结果一起走 6) 的 APK 精选建仓 + 上行。绝不读 PC 云端 JSON。
            try {
                if (com.chin.stockanalysis.daemon.AutoPickDaemon.isFirstLimitGateEnabled(context)) {
                    val fl = com.chin.stockanalysis.strategy.trade.FirstLimitGate.applyLocal(
                        context, db, today
                    )
                    android.util.Log.i(
                        TAG,
                        "🎯 首板三闸(APK本机独立算) asof=${fl.asof} 冷期=${fl.cold}" +
                            "(${((fl.rate ?: 0.0) * 100).toInt()}% n=${fl.thermoN})" +
                            " 命中=${fl.hits} 溢价剔除=${fl.premiumBlocked} 落库=${fl.inserted}" +
                            (if (fl.skipped.isNotEmpty()) "（${fl.skipped}）" else "")
                    )
                }
            } catch (e: Exception) {
                android.util.Log.w(TAG, "首板三闸本机扫描失败(非致命): ${e.message}")
            }

            // 5.7) 缩量低市值 + 超跌反包涨停（§60，2026-11-12 用户口径「资金缩量优先低市值」）
            //      PC `smalltools/_shrink_smallcap.py` 的一比一镜像，只在本地 DAG 兜底路径跑；
            //      source=auto_local_shrink_smallcap，与 PC 的 auto_pc_* 分开记账。
            try {
                if (com.chin.stockanalysis.daemon.AutoPickDaemon.isShrinkSmallCapEnabled(context)) {
                    val sk = com.chin.stockanalysis.strategy.trade.ShrinkSmallCapGate.applyLocal(
                        context, db, today
                    )
                    android.util.Log.i(
                        TAG,
                        "💰 缩量低市值(APK本机独立算) asof=${sk.asof} 量比=${sk.volRatio} " +
                            "缩量=${sk.shrink} 命中=${sk.hits} 落库=${sk.inserted}" +
                            (if (sk.skipped.isNotEmpty()) "（${sk.skipped}）" else "")
                    )
                }
            } catch (e: Exception) {
                android.util.Log.w(TAG, "缩量低市值本机扫描失败(非致命): ${e.message}")
            }

            // 6) 2026-11-11 用户口径：选股与「APK 精选 / PC 精选」账户解耦——
            //    自动选股只产出候选（写 ai_selected_stock 候选池），不再自动 refine 进账户、不调腾龙换鸟。
            //    候选→账户由用户在持仓页显式「推到账户」触发（pushApkPicks 等）。
            //    （原 pushToApkPicks 自动建仓逻辑已移除。）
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
