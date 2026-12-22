package com.chin.stockanalysis.stock.database

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource
import com.chin.stockanalysis.strategy.topology.nodes.EtfHoldingsStore
import com.chin.stockanalysis.strategy.topology.nodes.EtfScreenMath
import com.chin.stockanalysis.ui.TradingDayPickerView
import kotlinx.coroutines.*
import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate
import java.time.format.DateTimeFormatter

/**
 * ## App 后台统一调度器
 *
 * 启动时执行：
 *  1. 热门板块池定时刷新
 *  2. 股票资料中心初始化
 *  3. 持仓监控（每 5 分钟检查一次）
 */
object AppBackgroundRunner {

    private const val TAG = "AppBgRunner"
    private val DATE_FMT = DateTimeFormatter.ofPattern("yyyy-MM-dd")
    private var monitorJob: Job? = null
    private var _appScope: CoroutineScope? = null

    /** 盘中实时行情轻量刷新间隔(毫秒) = 30 分钟 */
    private const val INTRADAY_REFRESH_INTERVAL = 30 * 60 * 1000L

    /** 全量 K 线回填分块大小（每批处理的股票数） */
    private const val UNIVERSE_KLINE_CHUNK = 15
    /** 分块之间的节流延时（毫秒），降低源站请求密度 */
    private const val UNIVERSE_KLINE_BATCH_DELAY_MS = 300L
    /** 连续失败熔断阈值：达到则暂停冷却，避免被源站封禁 */
    private const val UNIVERSE_KLINE_CIRCUIT_FAILS = 20
    /** 熔断冷却时长（毫秒） */
    private const val UNIVERSE_KLINE_COOLDOWN_MS = 60_000L

    /** 量化选股运行时设为 true，后台 AI 相关任务应暂停 */
    @Volatile
    var isQuantRunning = false

    /** 暂停起始时刻（用于超时兜底） */
    @Volatile
    private var quantPauseAt = 0L

    /** 单次暂停最长 30 分钟：即使没人调用 resume/clear（pipeline 异常提前 return），也自动恢复 */
    private const val QUANT_PAUSE_MAX_MS = 30 * 60 * 1000L

    /**
     * 是否**当前**应暂停后台 AI 任务（2026-09-25）。
     *
     * 背景：DAG 的 `bg_manager` 节点（`BackgroundManagerNode`）只负责调用 [pauseForQuant]，
     * 而 `resumeAfterQuant()` 全项目**没有调用点** —— 一旦跑过量化，标志永久为 true，
     * 新闻搜索（HotSectorNewsUpdater）会被无限跳过。故读取一律走本属性：
     * 带 30 分钟超时兜底，正常路径由 `DagTradeExecutor` 收尾时 [clearQuantFlag] 立即复位。
     */
    val isQuantPaused: Boolean
        get() = isQuantRunning &&
            (quantPauseAt <= 0 || System.currentTimeMillis() - quantPauseAt < QUANT_PAUSE_MAX_MS)

    /** 暂停后台 AI 任务（量化选股开始时调用） */
    fun pauseForQuant() {
        isQuantRunning = true
        quantPauseAt = System.currentTimeMillis()
        Log.i(TAG, "⏸️ 量化选股开始，暂停后台 AI 任务")
    }

    /**
     * 仅复位「量化运行中」标志（不重启监控任务）。
     * 供 DAG 执行器收尾调用：执行器可能就在后台任务里跑，
     * 直接调 [resumeAfterQuant] 会 cancel 掉自己的 monitorJob。
     */
    fun clearQuantFlag() {
        if (isQuantRunning) {
            isQuantRunning = false
            Log.i(TAG, "▶️ 量化选股结束，后台 AI 任务已恢复")
        }
    }

    /** 量化开始前，先确保新闻因子是最新的，然后再暂停后台 */
    suspend fun ensureNewsFreshThenPause(context: Context) {
        try {
            val updater = com.chin.stockanalysis.news.HotSectorNewsUpdater(context.applicationContext)
            updater.updateIfNeeded(forceRefresh = true)
            Log.i(TAG, "📰 新闻因子已刷新，暂停后台 AI 任务")
        } catch (e: Exception) {
            Log.w(TAG, "新闻刷新失败（不阻塞量化）: ${e.message}")
        }
        isQuantRunning = true
        quantPauseAt = System.currentTimeMillis()
    }

    /** 恢复后台 AI 任务并立即触发一次（量化选股结束时调用） */
    suspend fun resumeAfterQuant(context: Context) {
        isQuantRunning = false
        Log.i(TAG, "▶️ 量化选股结束，恢复后台 AI 任务，立即触发一次")
        monitorJob?.cancel()
        try { monitorWatchlist(context) } catch (_: Exception) {}
        _appScope?.let { startPositionMonitor(context.applicationContext, it) }
    }

    /** 触发一次持仓监控（不重启定时器，供量化结束后额外调用） */
    suspend fun monitorWatchlistDirect(context: Context) {
        try { monitorWatchlist(context) } catch (e: Exception) { Log.w(TAG, "额外监控失败: ${e.message}") }
    }

    /**
     * 盘中定时轻量刷新优先池当日实时行情（替代全量 K 线拉取，大幅降低耗时）。
     *
     * 每 30 分钟执行一次：交易时段(9:30-11:30 / 13:00-15:00)内，仅对
     * 「基本股票池 + 板块龙头 + AI精选 + 自选 + 真实持仓」调用 refreshTodayRealtime，
     * 只更新当日快照的行情字段，不重拉历史 K 线。收盘后不再刷新。
     */
    private fun startIntradayPriorityRefresh(context: Context, scope: CoroutineScope) {
        scope.launch(Dispatchers.IO) {
            while (isActive) {
                try {
                    val now = java.time.LocalTime.now()
                    val inAm = now.isAfter(java.time.LocalTime.of(9, 30)) &&
                        now.isBefore(java.time.LocalTime.of(11, 30))
                    val inPm = now.isAfter(java.time.LocalTime.of(13, 0)) &&
                        now.isBefore(java.time.LocalTime.of(15, 0))
                    if (inAm || inPm) {
                        refreshPriorityPool(context.applicationContext)
                    }
                } catch (e: Exception) {
                    Log.w(TAG, "盘中优先池刷新失败: ${e.message}")
                }
                delay(INTRADAY_REFRESH_INTERVAL)
            }
        }
    }

    /**
     * 组装优先池并轻量刷新当日行情。
     * 优先池 = 基本股票池 + 板块龙头 + 近5天AI精选 + 自选股 + 真实持仓（去重）
     */
    private suspend fun refreshPriorityPool(context: Context) {
        val codes = buildFullUniverse(context)
        if (codes.isEmpty()) return
        val start = System.currentTimeMillis()
        val updated = com.chin.stockanalysis.strategy.data.HistoricalDataFetcher(context)
            .refreshTodayRealtime(codes.toList())
        Log.i(TAG, "⏱️ 盘中优先池刷新: ${codes.size}只 更新$updated 耗时${System.currentTimeMillis() - start}ms")
    }

    /** 公开入口：对全量 universe 刷新当日实时行情（供 AutoPickScheduler 每轮选股前调用，严格绑定每次选股执行）。 */
    suspend fun refreshRealtimeForUniverse(context: Context) {
            val codes = buildFullUniverse(context)
            if (codes.isEmpty()) return
            val start = System.currentTimeMillis()
            val updated = com.chin.stockanalysis.strategy.data.HistoricalDataFetcher(context)
                .refreshTodayRealtime(codes.toList())
            Log.i(TAG, "⏱️ 全量实时刷新: ${codes.size}只 更新$updated 耗时${System.currentTimeMillis() - start}ms")
        }

        /**
         * 全量刷新 universe（2026-10-24）：实仓 + AI精选(近5天) + 自选 + 基本股票池 + 板块龙头 + ETF成分股。
         * 实时报价与 K 线回填共用，确保「所有展示中的票」都在刷新集内。
         */
        private suspend fun buildFullUniverse(context: Context): Set<String> {
            val codes = mutableSetOf<String>()
            try { codes.addAll(com.chin.stockanalysis.strategy.data.HistoricalDataFetcher.getCoreStockPool(context)) } catch (_: Exception) {}
            try { codes.addAll(com.chin.stockanalysis.strategy.data.LeaderStockPool.getMainlineCodes(context)) } catch (_: Exception) {}
            try {
                val db = StockDatabase.getInstance(context)
                db.aiSelectedStockDao()
                    .getRecentDays(LocalDate.now().minusDays(5).format(DATE_FMT))
                    .forEach { codes.add(it.stockCode) }
                db.userWatchlistDao().getAll().forEach { codes.add(it.stockCode) }
                db.realPositionDao().getAllActive().forEach { codes.add(it.stockCode) }
            } catch (_: Exception) {}
            // ETF 成分股（核心指数ETF前十大重仓覆盖矩阵）
            try {
                val j = EtfHoldingsStore.load(context)
                val funds = (j?.optJSONArray("funds")
                    ?: j?.optJSONObject("data")?.optJSONArray("funds")) as? JSONArray
                funds?.let { f ->
                    for (i in 0 until f.length()) {
                        val top = f.optJSONObject(i)?.optJSONArray("top") ?: continue
                        for (k in 0 until top.length()) {
                            val c = top.optJSONObject(k)?.optString("code") ?: continue
                            if (c.isNotBlank()) codes.add(EtfScreenMath.prefixed(c))
                        }
                    }
                }
            } catch (_: Exception) {}
            // 核心指数（上证/深证成指/科创50/创业板）纳入刷新集，保障 MarketComposite 合成大盘态有新鲜数据
    try { codes.addAll(com.chin.stockanalysis.strategy.trade.MarketTrendGuard.ALL_INDICES) } catch (_: Exception) {}
    return codes
    }

    /**
    * 全量 K 线回填（2026-10-24）：对 universe 内每只票按「本地最后快照日+1 → 最近交易日」增量补拉日K。
     * 分块节流 + 连续失败熔断（达到阈值暂停冷却，避免被源站封禁）。
     * 稳态下每只票仅补 0-1 天；首次进入 universe 的票才补满 120 天。
     */
    private suspend fun backfillUniverseDailyKline(context: Context) {
        try {
            val ctx = context.applicationContext
            val db = StockDatabase.getInstance(ctx)
            val fetcher = com.chin.stockanalysis.strategy.data.HistoricalDataFetcher(ctx)
            val codes = buildFullUniverse(ctx)
            if (codes.isEmpty()) return
            val target = try { TradingDayPickerView.recentTradingDay() } catch (_: Exception) { LocalDate.now() }
            var done = 0
            var fails = 0
            val chunks = codes.chunked(UNIVERSE_KLINE_CHUNK)
            for (chunk in chunks) {
                if (fails >= UNIVERSE_KLINE_CIRCUIT_FAILS) {
                    Log.w(TAG, "🔌 全量K线回填熔断：连续失败$fails，冷却${UNIVERSE_KLINE_COOLDOWN_MS}ms")
                    kotlinx.coroutines.delay(UNIVERSE_KLINE_COOLDOWN_MS)
                    fails = 0
                }
                for (code in chunk) {
                    try {
                        val lastBar = db.dailySnapshotDao().getByCode(code, 1).firstOrNull()
                        val lastDate = lastBar?.date?.let { runCatching { LocalDate.parse(it, DATE_FMT) }.getOrNull() }
                        val start = (lastDate ?: LocalDate.now().minusDays(120)).plusDays(1)
                        if (!start.isAfter(target)) {
                            val (records, _) = fetcher.fetchOneStock(code, start, target)
                            if (records.isNotEmpty()) {
                                db.dailySnapshotDao().insertAll(records)
                                done++
                            }
                        } else { done++ }
                    } catch (e: Exception) {
                        fails++
                        Log.w(TAG, "全量K线回填失败 $code: ${e.message}")
                    }
                }
                kotlinx.coroutines.delay(UNIVERSE_KLINE_BATCH_DELAY_MS)
            }
            Log.i(TAG, "📊 全量K线回填完成：$done/${codes.size} 只（含熔断兜底）")
        } catch (e: Exception) {
            Log.w(TAG, "全量K线回填异常: ${e.message}")
        }
    }

    /**
     * 全量 K 线每日 3 次回填调度（2026-10-24）：开盘(09:35)/午盘(11:35)/收盘(15:15) 各一次，
     * 当日同一 slot 只跑一次。配合实时报价(refreshPriorityPool)保证「全量每日多次新鲜」。
     * 被墙兜底：fetchOneStock 内部已做 东财→新浪 源轮换；本层再加分块节流 + 连续失败熔断。
     */
    private fun startUniverseKlineRefresh(context: Context, scope: CoroutineScope) {
        scope.launch(Dispatchers.IO) {
            val doneSlots = mutableSetOf<String>()
            var cleanDate = ""
            while (isActive) {
                try {
                    val today = LocalDate.now().format(DATE_FMT)
                    if (today != cleanDate) { doneSlots.clear(); cleanDate = today }
                    val now = java.time.LocalTime.now()
                    val slot = when {
                        now.isAfter(java.time.LocalTime.of(9, 30)) && now.isBefore(java.time.LocalTime.of(11, 30)) -> "open"
                        now.isAfter(java.time.LocalTime.of(13, 0)) && now.isBefore(java.time.LocalTime.of(15, 0)) -> "mid"
                        now.isAfter(java.time.LocalTime.of(15, 5)) -> "close"
                        else -> null
                    }
                    if (slot != null && doneSlots.add("$today@$slot")) {
                        backfillUniverseDailyKline(context.applicationContext)
                    }
                } catch (_: Exception) {}
                kotlinx.coroutines.delay(5 * 60 * 1000L)
            }
        }
    }

    /** 2026-11-19 修 APK 双开：原子守卫，多入口并发调用只启动一次。 */
    private val started = java.util.concurrent.atomic.AtomicBoolean(false)

    fun start(context: Context, scope: CoroutineScope) {
        if (!started.compareAndSet(false, true)) return
        Log.i(TAG, "🚀 启动后台任务")
        EastMoneyHotSectorSource.startPoolScheduler(scope)
        StockDataCenter.init(context.applicationContext, scope)
        // 事件拦截闸（2026-10-31）：后台跑 pipeline 时也要能读到 filesDir/placement_plan.json
        try {
            com.chin.stockanalysis.strategy.trade.trading.PlacementGate.init(context.applicationContext)
        } catch (e: Exception) {
            Log.w(TAG, "事件拦截闸初始化失败: ${e.message}")
        }
        _appScope = scope

        // 启动盘中自动四周期选股（交易时段每 10 分钟一轮，结果仅系统通知栏）
        try {
            AutoPickScheduler.start(context.applicationContext, scope)
        } catch (e: Exception) {
            Log.w(TAG, "自动选股调度启动失败: ${e.message}")
        }

        // 启动每日节奏调度（08:00 盘前情报 / 09:00 亚太情报 / 15:20 表格化复盘）
        try {
            DailyRhythmScheduler.start(context.applicationContext, scope)
        } catch (e: Exception) {
            Log.w(TAG, "每日节奏调度启动失败: ${e.message}")
        }

        // 启动时执行一次：迁移超过 5 天的 AI 精选到自选股
        scope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(context.applicationContext)
                val today = LocalDate.now().format(DATE_FMT)
                migrateOldAiPicksToWatchlist(context.applicationContext, db, today)
            } catch (_: Exception) {}
        }

        // 启动时一次性修复历史成交额被放大 1e4 倍（2026-11-08，EastMoney f6 本就是元却被乘了 10000）
        scope.launch(Dispatchers.IO) {
            try {
                val prefs = context.getSharedPreferences("data_import", Context.MODE_PRIVATE)
                if (!prefs.getBoolean("amount_repair_v1", false)) {
                    val n = StockDatabase.getInstance(context.applicationContext)
                        .dailySnapshotDao().repairInflatedAmounts()
                    prefs.edit().putBoolean("amount_repair_v1", true).apply()
                    Log.i(TAG, "💰 daily_snapshot 成交额清洗完成: $n 行（÷10000）")
                }
            } catch (e: Exception) {
                Log.w(TAG, "成交额清洗失败: ${e.message}")
            }
        }

        // 启动时增量同步 daily_snapshot（拉取缺失的交易日数据），并据此反推板块每日热度
        scope.launch(Dispatchers.IO) {
            syncMissingTradingDays(context.applicationContext)
            try {
                com.chin.stockanalysis.strategy.backtest.SectorRotationEngine(context.applicationContext)
                    .rebuildSectorDailyFromSnapshots(60)
            } catch (e: Exception) {
                Log.w(TAG, "启动板块热度反推失败: ${e.message}")
            }
        }

        // 盘中(9:30-11:30/13:00-15:00)每 30 分钟轻量刷新优先池当日行情
        startIntradayPriorityRefresh(context.applicationContext, scope)

        // 全量(实仓+AI精选+候选+ETF成分股)K线每日3次回填（开盘/午盘/收盘），源轮换+分块节流+熔断兜底
        startUniverseKlineRefresh(context.applicationContext, scope)

        // 启动时收集全球 Top10 机构研报新闻因子（每日一次，多调用方共享同一 job）
        scope.launch(Dispatchers.IO) {
            com.chin.stockanalysis.news.TopInstitutionNewsCollector.ensureFreshGlobal(scope, context.applicationContext).await()
        }

        // 启动时修复 strategy_trade_orders 中缺失的股票名称
        // （选股时可能因数据未导入导致名称为空，此处自动补全）
        scope.launch(Dispatchers.IO) {
            fixMissingOrderStockNames(context.applicationContext)
        }

        // 启动时监控真实持仓做T机会（后台自动生成推荐）
        scope.launch(Dispatchers.IO) {
            monitorTTradeOpportunities(context.applicationContext)
            // 持仓管理最大闭环（与 PC 端 _holdings_mgmt.py 同源：做T+持仓/板块监控/清仓闸）
            // 改为按盘前双窗口触发：若启动时恰在窗口内则补一次，否则等循环到窗口再发，避免每次启动都推送
            maybeRunHoldingsMonitor(
                context.applicationContext,
                java.time.LocalDate.now().format(DATE_FMT),
                java.time.LocalDateTime.now()
            )
        }

        // 启动时更新板块周期摘要（每周/每月主要板块追踪）
        scope.launch(Dispatchers.IO) {
            try {
                val tracker = com.chin.stockanalysis.strategy.backtest.SectorPeriodTracker(context.applicationContext)
                tracker.update()
            } catch (e: Exception) {
                Log.w(TAG, "板块周期摘要更新失败: ${e.message}")
            }
        }

        // 启动时保存当日板块数据（供走势/轮动 Tab 使用）
        scope.launch(Dispatchers.IO) {
            try {
                // 等待板块池首次刷新完成
                kotlinx.coroutines.delay(5000)
                val engine = com.chin.stockanalysis.strategy.backtest.SectorRotationEngine(context.applicationContext)
                engine.saveDailySectorData()
            } catch (e: Exception) {
                Log.w(TAG, "板块每日数据保存失败: ${e.message}")
            }
        }

        // 启动板块龙头异动监测（盘中周期扫描行业+概念板块龙头，仅刷新选股信号供 Pipeline 融合，不独立推送）
        scope.launch(Dispatchers.IO) {
            // 等待板块池首次刷新，确保扫描有数据
            kotlinx.coroutines.delay(10_000)
            com.chin.stockanalysis.strategy.monitor.SectorLeaderMonitor.startMonitor(
                context.applicationContext,
                scope
            )
        }

        // 启动 AutoQuant 自主决策 Agent（盘中定时决策：实时价+板块信号喂参，60 分钟限流一次）
        scope.launch(Dispatchers.IO) {
            kotlinx.coroutines.delay(20_000) // 等持仓/板块数据就绪
            com.chin.stockanalysis.agent.autoquant.AutoQuantAgentRunner.start(
                context.applicationContext,
                scope
            )
        }

        // 2026-10-31：全自动做T执行器（无 UI 开关）。收盘复盘参数落库 → 次日按做T区间自动下单
        // → 成交经 PositionSync 自动回写 real_positions。行情只取实时，取不到就跳过（不回落缓存）。
        scope.launch(Dispatchers.IO) {
            kotlinx.coroutines.delay(25_000) // 等持仓/做T计划缓存就绪
            com.chin.stockanalysis.strategy.trade.trading.AutoTradeExecutor.start(
                context.applicationContext,
                scope
            )
        }

        // 启动时刷新热门板块-股票映射（确保 sector_stocks 表覆盖当前热门板块）
        scope.launch(Dispatchers.IO) {
            try {
                kotlinx.coroutines.delay(8000) // 等待板块池刷新完成
                val hotSource = EastMoneyHotSectorSource
                val sectorSource = com.chin.stockanalysis.stock.data.sources.EastMoneySectorSource()
                val db = StockDatabase.getInstance(context.applicationContext)
                // 取行业+概念热门板块（按 code 去重，用中文名作为 sectorKey）
                val hotSectors = (hotSource.industrySectors + hotSource.conceptSectors)
                    .distinctBy { it.code }
                    .map { it.code to it.name }
                if (hotSectors.isEmpty()) Log.i(TAG, "热门板块映射：东财池为空，转新浪兜底")
                var updated = 0
                for ((bkCode, sectorName) in hotSectors) {
                    try {
                        val stocks = sectorSource.fetchSectorComponents(bkCode, topN = 30, excludeKcb = false, excludeCyb = false)
                        if (stocks.isEmpty()) continue
                        val entities = stocks.map { s ->
                            SectorStockEntity(
                                sectorKey = sectorName,
                                sectorName = sectorName,
                                stockCode = s.code
                            )
                        }
                        db.sectorStockDao().insertAll(entities)
                        updated++
                    } catch (_: Exception) {}
                }
                Log.i(TAG, "🔥 热门板块映射刷新: $updated/${hotSectors.size} 个板块")
                if (updated == 0) {
                    // 东财不可达 → 新浪行业榜兜底：刷新 sector_stocks 覆盖当前热门行业
                    try {
                        val sina = com.chin.stockanalysis.stock.data.sources.SinaSectorSource()
                        val boards = sina.fetchIndustryBoards()
                        var sinaUpdated = 0
                        for (b in boards.take(40)) {
                            try {
                                val comps = sina.fetchComponents(b.node, 30)
                                if (comps.isEmpty()) continue
                                db.sectorStockDao().insertAll(comps.map {
                                    SectorStockEntity(sectorKey = b.node, sectorName = b.name, stockCode = it.symbol)
                                })
                                sinaUpdated++
                                kotlinx.coroutines.delay(150)  // 节流，防新浪限频
                            } catch (_: Exception) {}
                        }
                        Log.i(TAG, "🔥 新浪板块映射刷新（东财兜底）: $sinaUpdated/${boards.size} 个板块")
                    } catch (e: Exception) {
                        Log.w(TAG, "新浪板块映射刷新失败: ${e.message}")
                    }
                }
            } catch (e: Exception) {
                Log.w(TAG, "热门板块映射刷新失败: ${e.message}")
            }
        }

        startPositionMonitor(context.applicationContext, scope)
    }

    /**
     * 增量同步 daily_snapshot：
     * 查询本地最后一条数据日期，拉取从那天到今天之间所有缺失的交易日数据。
     *
     * - 首次安装：拉取最近 5 个交易日
     * - 正常使用：只拉取缺失的天数（通常 0-1 天）
     * - 长期未使用：拉取缺失的所有交易日（最多 30 天）
     */
    private suspend fun syncMissingTradingDays(context: Context) {
        try {
            val db = StockDatabase.getInstance(context)
            val today = LocalDate.now()

            // 查询本地最新数据日期
            val existingDates = try {
                db.dailySnapshotDao().getAvailableDates(30)
            } catch (_: Exception) { emptyList() }

            val latestDate = existingDates
                .filter { it <= today.format(DATE_FMT) }
                .maxOrNull()

            if (latestDate != null && latestDate >= today.format(DATE_FMT)) {
                Log.i(TAG, "📅 daily_snapshot 已是最新（$latestDate），跳过增量同步")
                return
            }

            // 计算需要拉取的天数
            val startLocalDate = if (latestDate != null) {
                LocalDate.parse(latestDate, DATE_FMT).plusDays(1)
            } else {
                today.minusDays(5)  // 首次安装，拉取最近 5 天
            }
            val daysToFetch = java.time.temporal.ChronoUnit.DAYS.between(startLocalDate, today).toInt().coerceIn(0, 30)

            if (daysToFetch <= 0) {
                Log.i(TAG, "📅 无需增量同步")
                return
            }

            Log.i(TAG, "📅 增量同步 daily_snapshot：从 ${startLocalDate.format(DATE_FMT)} 到 ${today.format(DATE_FMT)}（约 $daysToFetch 天）")

            val fetcher = com.chin.stockanalysis.strategy.data.HistoricalDataFetcher(context)
            val count = fetcher.fetchAllHistoricalData(
                days = daysToFetch + 2,  // 多拉 2 天保险
                startDateOverride = startLocalDate,
                onProgress = { progress ->
                    Log.d(TAG, "📅 增量同步: ${progress.completedStocks}/${progress.totalStocks} (${progress.totalRecords} 条)")
                }
            )
            Log.i(TAG, "📅 增量同步完成：写入 $count 条记录")
        } catch (e: Exception) {
            Log.w(TAG, "📅 增量同步失败（不阻塞启动）: ${e.message}")
        }
    }

    /**
     * 实仓每日真实数据补齐：手工录入/OCR 的实仓股票通常不在系统扫描池内，
     * 全市场按日同步不会覆盖它们，导致 daily_snapshot 只有新增当天补拉的少量日K，
     * 之后每个交易日不再更新 → 持仓表价格列缺失、做T引擎因历史不足（≥10天）无信号。
     *
     * 逐只实仓按「本地最后快照日 → 最近交易日」增量补拉日K并回写现价/PE/换手，
     * 与四大周期持仓保持同等的数据新鲜度。数据已最新时单条 SQL 快速跳过，开销极低。
     */
    private suspend fun syncRealPositionDailyData(context: Context) {
        try {
            val db = StockDatabase.getInstance(context)
            val positions = db.realPositionDao().getAllActive()
            if (positions.isEmpty()) return

            val targetDate = try {
                java.time.LocalDate.parse(
                    com.chin.stockanalysis.ui.TradingDayPickerView.recentTradingDay().format(DATE_FMT)
                )
            } catch (_: Exception) {
                LocalDate.now()
            }
            val fetcher = com.chin.stockanalysis.strategy.data.HistoricalDataFetcher(context)
            var updatedCodes = 0
            var totalRecords = 0
            for (p in positions) {
                try {
                    // 该股本地最新一条快照日期（daily_snapshot DESC 取最新）
                    val lastBar = db.dailySnapshotDao().getByCode(p.stockCode, 1).firstOrNull()
                    val lastDate = try {
                        lastBar?.let { LocalDate.parse(it.date, DATE_FMT) }
                    } catch (_: Exception) { null }
                    val buyDate = try {
                        if (p.buyDate.isNotBlank()) LocalDate.parse(p.buyDate, DATE_FMT) else null
                    } catch (_: Exception) { null }
                    // 无任何历史时：从买入日（缺省近 60 天）开始补齐，保证做T引擎有足够样本
                    val start = (lastDate ?: (buyDate ?: LocalDate.now().minusDays(60))).plusDays(1)
                    if (!start.isAfter(targetDate)) {
                        val (records, _) = fetcher.fetchOneStock(p.stockCode, start, targetDate)
                        if (records.isNotEmpty()) {
                            db.dailySnapshotDao().insertAll(records)
                            totalRecords += records.size
                            val latest = records.maxByOrNull { it.date }
                            if (latest != null && latest.close > 0) {
                                db.realPositionDao().updateMarketData(
                                    id = p.id,
                                    currentPrice = latest.close,
                                    pe = latest.pe,
                                    // 2026-09-22 补 pb：此前该参数根本不存在，PB 永远写不进来。
                                    // 注意日K补拉不带基本面（pe/pb 常为 0），DAO 已改为
                                    // 「仅 >0 才覆盖」，不会再把这些字段反向清零。
                                    pb = latest.pb,
                                    turnoverRate = latest.turnoverRate
                                )
                            }
                            updatedCodes++
                            Log.i(TAG, "📈 实仓 ${p.stockName}(${p.stockCode}) 日K补齐 ${records.size} 条 (${start}→${targetDate})")
                        }
                    }
                } catch (e: Exception) {
                    Log.w(TAG, "实仓日K补齐失败 ${p.stockName}(${p.stockCode}): ${e.message}")
                }
            }
            if (updatedCodes > 0) {
                Log.i(TAG, "📈 实仓每日数据同步完成: $updatedCodes/${positions.size} 只, 新增 $totalRecords 条")
            }
            // ★ 2026-09-22：补基本面（PE/PB/换手）。见函数注释 —— 实仓不在扫描池里，
            //   全市场那条基本面 pipeline 覆盖不到它们，必须单独跑一次。
            syncRealPositionFundamentals(db, positions, targetDate.format(DATE_FMT))
        } catch (e: Exception) {
            Log.w(TAG, "syncRealPositionDailyData 失败: ${e.message}")
        }
    }

    /**
     * 为**实仓专属代码**补基本面（PE / PB / 换手率 / 现价）。
     *
     * ## 为什么必须单独做（用户反馈"实仓 PE/PB 是空的"的根因）
     *
     * 项目里 PE/PB 有**两条**数据链路，而实仓两条都没走通：
     *
     * 1. **日K链路**（本类 `syncRealPositionDailyData`）走的是东财**日K接口**，
     *    该接口**不含基本面**（没有 f9/f23）→ 逐只补日K拿到的 pe/pb 恒为 0。
     * 2. **基本面链路**是 `EastMoneyStockSource.fetchRealtime` +
     *    `FundamentalsProvider.fetchBulkFinance`，但它按**扫描池**批量跑
     *    （`HistoricalDataFetcher` 里 `neededCodes = stocks`）——
     *    手工录入 / OCR 的实仓股票**不在池内**，于是永远覆盖不到。
     *
     * 这里用**同一套数据源**、对实仓代码单独拉一次实时行情，保证实仓与池内
     * 股票有同等的数据新鲜度。批量接口（50 只/次），开销很小。
     */
    private suspend fun syncRealPositionFundamentals(
        db: StockDatabase,
        positions: List<com.chin.stockanalysis.strategy.trade.RealPositionEntity>,
        date: String
    ) {
        try {
            val codes = positions.map { it.stockCode }.filter { it.isNotBlank() }.distinct()
            if (codes.isEmpty()) return
            val src = com.chin.stockanalysis.stock.data.sources.EastMoneyStockSource()
            val quoteMap = src.fetchRealtime(codes)
            if (quoteMap.isEmpty()) return
            // 财务批量（ROE/毛利率/负债率/现金流）—— 与行情同一套 FundamentalsProvider
            val financeMap =
                com.chin.stockanalysis.strategy.data.FundamentalsProvider
                    .fetchBulkFinance(neededCodes = codes)

            var hit = 0
            for (p in positions) {
                val q = quoteMap[p.stockCode] ?: continue
                // 三个字段全空则跳过，避免无谓的 DB 写
                if (q.pe <= 0 && q.pb <= 0 && q.turnoverRate <= 0 && q.price <= 0) continue

                // ① 实仓表：供实仓页面直接显示估值
                db.realPositionDao().updateMarketData(
                    id = p.id,
                    // 实时价优先；拿不到（0）时传 0，DAO 侧保留原价
                    currentPrice = if (q.price > 0) q.price else p.currentPrice,
                    pe = q.pe, pb = q.pb, turnoverRate = q.turnoverRate
                )

                // ② daily_snapshot：**这一步不能省**。
                //    选股/评估节点（DefensiveDividendNode / FinancialHealthNode /
                //    SectorRelativePeNode / QuantFragmentBase 估值过高检查）读的都是
                //    **daily_snapshot**，不是 real_positions；而且它们的门槛是硬过滤：
                //        if (snap.pb <= 0 || snap.pb >= maxPb) return@mapNotNull null
                //        if (snap.pe <= 0) return@mapNotNull null
                //    → 实仓股票 PE/PB 为 0 时会被**直接剔除出候选**（表现为"实仓分析里
                //      很多股票不见/数据空"）。所以必须把基本面回填到快照表。
                val f = financeMap[p.stockCode]
                try {
                    db.dailySnapshotDao().updateFundamentals(
                        code = p.stockCode, date = date,
                        pe = q.pe, pb = q.pb, marketCap = q.marketCap,
                        roeTTM = f?.roe ?: 0.0,
                        grossMarginTTM = f?.grossMargin ?: 0.0,
                        debtToAsset = f?.debtToAsset ?: 0.0,
                        operatingCashFlow = f?.operatingCashFlow ?: 0.0,
                        turnoverRate = q.turnoverRate
                    )
                } catch (_: Exception) { /* 快照行不存在等情况，不中断 */ }
                hit++
            }
            if (hit > 0) Log.i(TAG, "📊 实仓基本面补齐: $hit/${positions.size} 只（PE/PB/换手 → real_positions + daily_snapshot）")
        } catch (e: Exception) {
            Log.w(TAG, "实仓基本面补齐失败: ${e.message}")
        }
    }

    /**
     * OS 级兜底入口（RealPositionDailySyncWorker 每日 11:35/15:05 调用）：
     * 仅补齐实仓每日日K，不触碰现有循环/做T逻辑。与每 5 分钟循环里的
     * syncRealPositionDailyData 同实现，幂等、轻量；App 被回收后由
     * WorkManager 到点拉起执行。
     */
    suspend fun syncRealPositionsForWorker(context: Context) {
        syncRealPositionDailyData(context)
    }

    /**
     * 修复所有数据表中缺失的股票名称
     *
     * 选股管道可能选出尚未导入 daily_snapshot 的股票，导致各表中 stockName 为空。
     * 使用 StockNameResolver 统一补全，覆盖以下表：
     *   - strategy_trade_orders（策略订单）
     *   - user_watchlist（自选股）
     *   - ai_selected_stock（AI 精选）
     *   - institutional_tips（机构线索）
     */
    private suspend fun fixMissingOrderStockNames(context: Context) {
        try {
            val db = StockDatabase.getInstance(context)
            val allMissingCodes = mutableSetOf<String>()

            // 1. strategy_trade_orders
            val ordersMissing = db.strategyTradeOrderDao().getRecent(200)
                .filter { StockNameResolver.looksLikeCodeName(it.stockName, it.stockCode) }
                .map { it.id to it.stockCode }
            allMissingCodes += ordersMissing.map { it.second }

            // 2. user_watchlist
            val watchlistMissing = try {
                db.userWatchlistDao().getAll()
                    .filter { StockNameResolver.looksLikeCodeName(it.stockName, it.stockCode) }
                    .map { it.stockCode to it.stockCode }
            } catch (_: Exception) { emptyList() }
            allMissingCodes += watchlistMissing.map { it.first }

            // 3. ai_selected_stock
            val aiMissing = try {
                db.aiSelectedStockDao().getAll()
                    .filter { StockNameResolver.looksLikeCodeName(it.stockName, it.stockCode) }
                    .map { it.id to it.stockCode }
            } catch (_: Exception) { emptyList() }
            allMissingCodes += aiMissing.map { it.second }

            // 4. institutional_tips
            val today = LocalDate.now().format(DATE_FMT)
            val tipsMissing = try {
                db.institutionalTipDao().getActiveTips(today)
                    .filter { StockNameResolver.looksLikeCodeName(it.stockName, it.stockCode) }
                    .map { it.id to it.stockCode }
            } catch (_: Exception) { emptyList() }
            allMissingCodes += tipsMissing.map { it.second }

            if (allMissingCodes.isEmpty()) return

            Log.i(TAG, "🔧 fixMissingOrderStockNames: ${allMissingCodes.size} 只股票缺少名称，开始补全")

            // 统一调用 StockNameResolver 批量解析
            val nameMap = StockNameResolver.resolveBatch(context, allMissingCodes.toList())
            Log.i(TAG, "  StockNameResolver 解析命中: ${nameMap.size}/${allMissingCodes.size}")

            // 兼容带前缀 / 裸码两种 key；解析结果仍是代码样式则视为未命中
            fun lookupName(code: String): String? {
                val bare = code.removePrefix("sh").removePrefix("sz").removePrefix("bj")
                val name = nameMap[code] ?: nameMap[bare]
                return name?.takeIf { !StockNameResolver.looksLikeCodeName(it, code) }
            }

            // 回写各表
            var fixed = 0

            // strategy_trade_orders
            for ((id, code) in ordersMissing) {
                val name = lookupName(code) ?: continue
                db.strategyTradeOrderDao().updateStockName(id, name)
                fixed++
            }

            // user_watchlist（用 insert REPLACE 覆盖）
            for ((code, _) in watchlistMissing) {
                val name = lookupName(code) ?: continue
                try {
                    val existing = db.userWatchlistDao().getByCode(code)
                    if (existing != null) {
                        db.userWatchlistDao().insert(existing.copy(stockName = name))
                        fixed++
                    }
                } catch (_: Exception) {}
            }

            // ai_selected_stock
            for ((id, code) in aiMissing) {
                val name = lookupName(code) ?: continue
                try {
                    val entity = db.aiSelectedStockDao().getAll().find { it.id == id } ?: continue
                    db.aiSelectedStockDao().insert(entity.copy(stockName = name))
                    fixed++
                } catch (_: Exception) {}
            }

            // institutional_tips
            for ((id, code) in tipsMissing) {
                val name = lookupName(code) ?: continue
                try {
                    val tip = db.institutionalTipDao().getActiveTips(today).find { it.id == id } ?: continue
                    db.institutionalTipDao().insert(tip.copy(stockName = name))
                    fixed++
                } catch (_: Exception) {}
            }

            Log.i(TAG, "  ✅ fixMissingOrderStockNames 完成: 补全 $fixed 笔记录")
        } catch (e: Exception) {
            Log.w(TAG, "fixMissingOrderStockNames 失败: ${e.message}")
        }
    }

    /** 持仓监控（含板块监控推送）每日已推送日期：每交易日仅一次，避免频繁打扰 */
    private var lastHmMonitorDate: String? = null
    /** 持仓/板块监控通知（HmPublishNode）发送栏：每交易日只在「上午盘前」「下午盘前」各一次 */
    private var lastHmAmDate: String? = null
    private var lastHmPmDate: String? = null

    /**
     * 持仓/板块监控（holdings_management 闭环）只在交易日的两个盘前窗口触发，每窗口至多一次：
     *  · 上午盘前 08:00~09:30（开盘前）
     *  · 下午盘前 11:30~13:00（午后开盘前）
     * 其余时间（盘中/盘后/非交易日）不触发，避免像"每次启动/每5分钟"那样频繁推送打扰。
     */
    private suspend fun maybeRunHoldingsMonitor(context: Context, todayStr: String, now: java.time.LocalDateTime) {
        val m = now.hour * 60 + now.minute
        val inAm = m in 8 * 60..9 * 30
        val inPm = m in 11 * 60 + 30..13 * 60
        if (inAm && lastHmAmDate != todayStr) {
            runHoldingsManagement(context); lastHmAmDate = todayStr
        } else if (inPm && lastHmPmDate != todayStr) {
            runHoldingsManagement(context); lastHmPmDate = todayStr
        }
    }

    private fun startPositionMonitor(context: Context, scope: CoroutineScope) {
        monitorJob?.cancel()
        monitorJob = scope.launch(Dispatchers.IO) {
            while (isActive) {
                try {
                    val today = LocalDate.now()
                    // 非交易日（周末/节假日）不监控、不推送持仓信息
                    if (TradingDayPickerView.isTradingDay(today)) {
                        val todayStr = today.format(DATE_FMT)
                        val now = java.time.LocalDateTime.now()
                        // 持仓/板块监控通知：仅交易日「上午盘前 / 下午盘前」各一次（见 maybeRunHoldingsMonitor）
                        maybeRunHoldingsMonitor(context, todayStr, now)
                        // 持仓监控：每个交易日只发一次（当日首轮，通常在开盘前）
                        if (lastHmMonitorDate != todayStr) {
                            monitorWatchlist(context)
                            lastHmMonitorDate = todayStr
                        }
                        // 做T机会监控：盘中持续
                        monitorTTradeOpportunities(context)
                    }
                } catch (e: Exception) { Log.w(TAG, "监控异常: ${e.message}") }
                delay(5 * 60 * 1000L)
            }
        }
    }

    private suspend fun monitorWatchlist(context: Context) {
        val db = StockDatabase.getInstance(context)
        val today = LocalDate.now().format(DATE_FMT)

        // ── 1. 监控自选股买卖点 ──
        val watchlist = db.userWatchlistDao().getAll()
        if (watchlist.isNotEmpty()) {
            val codes = watchlist.map { it.stockCode }

            val snapshots = try { db.dailySnapshotDao().getByDate(today) } catch (_: Exception) { emptyList() }
            val snapMap = snapshots.associateBy { s -> s.code }

            var buySignals = 0; var sellSignals = 0
            for (item in watchlist) {
                if (item.status == "SOLD") continue
                val snap = snapMap[item.stockCode] ?: continue
                val changePct = snap.changePct

                when {
                    item.status == "WATCHING" && changePct > 2.0 -> {
                        db.userWatchlistDao().update(item.copy(status = "BOUGHT", buyPrice = snap.close, buyDate = today))
                        buySignals++
                        Log.i(TAG, "🟢 自动买入: ${item.stockName}(${item.stockCode})")
                    }
                    item.status == "BOUGHT" && (changePct > 5.0 || changePct < -3.0) -> {
                        db.userWatchlistDao().update(item.copy(status = "SOLD", sellPrice = snap.close, sellDate = today))
                        sellSignals++
                        Log.i(TAG, "🟡 自动卖出: ${item.stockName}(${item.stockCode})")
                    }
                }
            }
            if (buySignals > 0 || sellSignals > 0)
                Log.i(TAG, "📊 监控(自选): ${watchlist.size}只 买入${buySignals} 卖出${sellSignals}")
        }

        // ── 2. 监控 AI 精选股买卖点 ──
        monitorAiSelectedStocks(context, db, today)
    }

    /**
     * 保留最近 5 天的 AI 精选记录，超出的**直接清理**。
     *
     * ⚠️ 2026-10-31 用户口径修正：**不再把 AI 精选迁移进自选股**。
     * 自选只应保存「用户自己搜索 / 在 AI 分析里主动查询，且符合买入或基本面好」的票。
     * 原实现会把选出来的票（含基金）自动塞进自选，导致「股票 → 自选」被污染。
     */
    private suspend fun migrateOldAiPicksToWatchlist(context: Context, db: StockDatabase, today: String) {
        val aiDao = db.aiSelectedStockDao()
        val minDate = java.time.LocalDate.now().minusDays(5).format(DATE_FMT)
        val oldCount = aiDao.getAll().count { it.selectedDate < minDate }
        if (oldCount <= 0) return
        aiDao.deleteBeforeDate(minDate)
        Log.i(TAG, "🧹 清理 $oldCount 只超 5 天 AI 精选（不再自动进自选，用户口径 2026-10-31）")
    }

    /**
     * 监控 AI 精选股（当天）
     */
    private suspend fun monitorAiSelectedStocks(context: Context, db: StockDatabase, today: String) {
        val aiDao = db.aiSelectedStockDao()
        // 自动盘中选股(auto_*)候选不参与自动买入监控，避免盘中候选每 15 分钟把自选列表刷爆
        val aiStocks = aiDao.getByDate(today).filter { !it.source.startsWith("auto_") }
        if (aiStocks.isEmpty()) return

        val snapshots = try { db.dailySnapshotDao().getByDate(today) } catch (_: Exception) { emptyList() }
        val snapMap = snapshots.associateBy { s -> s.code }

        var buySignals = 0
        for (stock in aiStocks) {
            val snap = snapMap[stock.stockCode] ?: continue
            // ⚠️ 2026-10-31 用户口径：**不再把 AI 精选当天涨 >2% 的票自动塞进自选**。
            // 自选 = 用户主动搜索 / AI 分析里自己认定基本面好的票，不是选股结果回收站。
            // 这里只做统计日志（后续要复盘的「入选后表现」走复盘页 D+1~D+5，不占用自选）。
            if (snap.changePct > 2.0) {
                buySignals++
                Log.i(TAG, "🤖 AI精选当日强势: ${stock.stockName}(${stock.stockCode}) +%.2f%%（不入自选）"
                    .format(snap.changePct))
            }
        }
        if (buySignals > 0)
            Log.i(TAG, "📊 AI监控: ${aiStocks.size}只精选，当日走强 ${buySignals} 只（均不入自选）")
    }

    /** 将策略精选股添加到自选股 */
    suspend fun addToWatchlist(context: Context, stockCode: String, stockName: String, source: String, score: Int = 0) {
        val db = StockDatabase.getInstance(context)
        if (db.userWatchlistDao().getByCode(stockCode) == null) {
            db.userWatchlistDao().insert(UserWatchlistEntity(
                stockCode = stockCode, stockName = stockName, source = source,
                addedDate = LocalDate.now().format(DATE_FMT), scoreAtAdd = score
            ))
        }
    }

    suspend fun addBatchToWatchlist(context: Context, stocks: List<Triple<String, String, Int>>, source: String, tradeDate: String = LocalDate.now().format(DATE_FMT)) {
        StockDatabase.getInstance(context).userWatchlistDao().insertAll(
            stocks.map { (c, n, s) -> UserWatchlistEntity(stockCode = c, stockName = n, source = source, addedDate = tradeDate, scoreAtAdd = s) }
        )
    }

    /** 保存当天 AI 精选股（保留 5 天记录，清除超过 5 天的旧数据） */
    suspend fun saveAiSelectedStocks(context: Context, stocks: List<AiSelectedStockEntity>) {
        val db = StockDatabase.getInstance(context)
        val today = LocalDate.now().format(DATE_FMT)
        val minDate = LocalDate.now().minusDays(5).format(DATE_FMT)
        // 删除超过 5 天的记录，保留近 5 天
        db.aiSelectedStockDao().deleteBeforeDate(minDate)
        db.aiSelectedStockDao().insertAll(stocks)
        Log.i(TAG, "🤖 AI精选保存: ${stocks.size} 只 → ai_selected_stock（保留近 5 天）")
    }

    /** 清除当天 AI 精选（策略重新运行前调用） */
    suspend fun clearTodayAiSelected(context: Context) {
        val db = StockDatabase.getInstance(context)
        val today = LocalDate.now().format(DATE_FMT)
        db.aiSelectedStockDao().deleteByDate(today)
    }

    /**
     * 后台监控做T机会（覆盖所有周期 + 真实持仓）
     *
     * 每5分钟自动执行：
     * 1. 过期前一天仍为 PENDING 的推荐
     * 2. 扫描 4 个周期模拟持仓 + 真实持仓，生成做T信号
     * 3. 跟踪已有推荐的价格轨迹，检查目标是否触及
     * 4. 收盘时（15:00后）标记当日推荐为 TARGET_MISSED
     *
     * 用户可在「做T」面板查看推荐历史和执行状态。
     */
    /**
     * 持仓管理最大闭环（holdings_management usecase）后台常驻：
     * 跑 t_trade（做T信号，与 monitorTTradeOpportunities 同源、幂等、通知去重）+ 持仓/板块监控/清仓闸，
     * 由 HmPublishNode 汇总持仓级告警通知。宏观闸（加息/变盘/出口管制/主力）PC 守护为事实源并已推送 APK 中继。
     */
    private suspend fun runHoldingsManagement(appContext: Context) {
        try {
            val today = java.time.LocalDate.now().toString()
            Log.i(TAG, "持仓管理闭环开始: $today")
            com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.run("holdings_management", today)
            Log.i(TAG, "持仓管理闭环完成")
        } catch (e: Exception) {
            Log.w(TAG, "持仓管理闭环失败: ${e.message}")
        }
    }

    private suspend fun monitorTTradeOpportunities(context: Context) {
        val db = StockDatabase.getInstance(context)
        val tEngine = com.chin.stockanalysis.strategy.trade.TTradeEngine(context)
        val today = java.time.LocalDate.now().toString()

        // 0. 实仓每日真实数据补齐（增量、轻量）：实仓股票多不在扫描池内，
        //    需在开盘/收盘/任意打开时刻与四大周期持仓一样每天更新日K与现价，
        //    做T/盈亏分析才使用到当日真实数据
        try { syncRealPositionDailyData(context) } catch (e: Exception) {
            Log.w(TAG, "实仓每日数据补齐失败: ${e.message}")
        }

        // 1. 过期旧推荐
        try { tEngine.expireOldRecommendations() } catch (_: Exception) {}

        // 1.5 每个交易日同步实仓股价：盘中优先池刷新已回写实时价，
        //     收盘后/非盘中用当日 dailySnapshot 收盘价兜底回写（保证每个交易日实仓数据新鲜）
        try {
            val positions = db.realPositionDao().getAllActive()
            if (positions.isNotEmpty()) {
                val todaySnaps = db.dailySnapshotDao().getByDate(today)
                val snapByCode = todaySnaps.associateBy { it.code }
                for (p in positions) {
                    val snap = snapByCode[p.stockCode] ?: continue
                    if (snap.close <= 0) continue
                    db.realPositionDao().updateMarketData(
                        id = p.id,
                        currentPrice = snap.close,
                        pe = snap.pe,
                        pb = snap.pb,       // 2026-09-22：此前漏传，PB 永远写不进实仓表
                        turnoverRate = snap.turnoverRate
                    )
                }
            }
        } catch (_: Exception) {}

        // 2. 收盘结算（15:00后只执行一次）
        val now = java.time.LocalDateTime.now()
        if (now.hour >= 15 && now.minute < 5) {
            try { tEngine.markDayEnd(today) } catch (_: Exception) {}
        }

        // 3. 透过做T Pipeline 进行多维度分析（日K机构意图 + 外盘情绪 + 板块新闻）
        val periodTypes = listOf("ShortTermQuant", "MidTermQuant", "LongTermQuant")
        var totalSaved = 0
        var totalSignals = 0

        for (periodType in periodTypes) {
            try {
                val result = com.chin.stockanalysis.strategy.topology.xml.DagTradeExecutor
                    .executeTTradePipeline(context, periodType)
                totalSignals += result.signalsCount
                totalSaved += result.savedCount
            } catch (e: Exception) {
                Log.w(TAG, "做T Pipeline[$periodType] 失败: ${e.message}")
            }
        }

        // 4. 真实持仓也走 Pipeline（periodType = RealPosition）
        try {
            val positions = db.realPositionDao().getAllActive()
            if (positions.isNotEmpty()) {
                val result = com.chin.stockanalysis.strategy.topology.xml.DagTradeExecutor
                    .executeTTradePipeline(context, "RealPosition")
                totalSignals += result.signalsCount
                totalSaved += result.savedCount
            }
        } catch (e: Exception) {
            Log.w(TAG, "做T Pipeline[RealPosition] 失败: ${e.message}")
        }

        // 4.5 开盘跳空缺口做T信号（tt_gap）独立生成并落库（source=TT_GAP），供「信号」视图与通知消费
        try {
            com.chin.stockanalysis.strategy.topology.xml.UseCaseLoader.run("tt_gap", today)
            Log.i(TAG, "开盘跳空缺口做T信号(tt_gap) 已生成")
        } catch (e: Exception) {
            Log.w(TAG, "开盘跳空缺口做T信号(tt_gap) 生成失败: ${e.message}")
        }

        // 5. 跟踪已有推荐的价格轨迹（使用 daily snapshot 收盘价）
        val currentPrices = mutableMapOf<String, Double>()
        val snapshots = try { db.dailySnapshotDao().getByDate(today) } catch (_: Exception) { emptyList() }
        for (snap in snapshots) {
            currentPrices[snap.code] = snap.close
        }
        if (currentPrices.isNotEmpty()) {
            try { tEngine.trackOutcomeForRecommendations(currentPrices) } catch (_: Exception) {}
        }

        if (totalSaved > 0 || totalSignals > 0) {
            Log.i(TAG, "做T Pipeline 监控: 生成 $totalSignals 条信号，保存 $totalSaved 条推荐")

            // 6. 通知新产生的做T推荐（避免重复通知）
            try {
                val prefs = context.getSharedPreferences("t_trade_notification", Context.MODE_PRIVATE)
                val notifiedIds = prefs.getStringSet("notified_rec_ids", mutableSetOf<String>()) ?: mutableSetOf()
                val pendingRecs = db.tTradeRecommendationDao().getPendingByDate(today)
                val newRecs = pendingRecs.filter { it.id.toString() !in notifiedIds }

                if (newRecs.isNotEmpty()) {
                    val newIds = newRecs.map { it.id.toString() }.toSet()
                    val updatedNotified = notifiedIds.toMutableSet().apply { addAll(newIds) }
                    // 只保留最近 200 条记录，避免无限增长
                    val trimmed = updatedNotified.toList().takeLast(200).toSet()
                    prefs.edit().putStringSet("notified_rec_ids", trimmed).apply()

                    // 2026-12-17：盘段守护发的做T通知，点开结果页（TradeResultActivity）
                    // 读的是 TradeSignalCache（原来只有工作台手动「执行」才写）→
                    // 后台通知点开必然空白。这里把本轮新推荐同步写进缓存。
                    val cacheLines = newRecs.map { rec ->
                        val nm = rec.stockName.ifBlank { rec.stockCode }
                        "${nm}(${rec.stockCode}) ${rec.signalType} 价${"%.2f".format(rec.suggestedPrice)} → 目标${"%.2f".format(rec.targetPrice)} | ${rec.reason}"
                    }
                    try {
                        com.chin.stockanalysis.strategy.trade.TradeSignalCache.save(
                            context, "signal_ttrade", cacheLines)
                    } catch (_: Exception) {}

                    val notifier = com.chin.stockanalysis.notification.TradeNotifier
                    for (rec in newRecs) {
                        val signalLabel = when (rec.signalType) {
                            "T_BUY" -> "做T买入"
                            "T_SELL" -> "做T卖出"
                            "RT_SELL" -> "反T卖出"
                            "RT_BUY" -> "反T买回"
                            else -> rec.signalType
                        }
                        val periodLabel = when (rec.periodType) {
                            "ShortTermQuant" -> "短线"
                            "MidTermQuant" -> "中线"
                            "LongTermQuant" -> "长线"
                            "RealPosition" -> "持仓"
                            else -> rec.periodType.take(4)
                        }
                        val title = "$signalLabel — ${rec.stockName}(${rec.stockCode.takeLast(4)})"
                        val body = buildString {
                            appendLine("[$periodLabel] ${"%.2f".format(rec.suggestedPrice)} → 目标 ${"%.2f".format(rec.targetPrice)}")
                            appendLine("建议 ${rec.quantity}股 | 预期 ${"%.2f%%".format(rec.expectedProfitPct)}")
                            if (rec.reason.isNotBlank()) append(rec.reason)
                            // 附成功率统计反馈
                            try {
                                val sr = tEngine.getSuccessRate(7)
                                if (sr.total > 0) {
                                    appendLine()
                                    append("📊 近7天: ${sr.total}条信号 | 命中率 ${"%.1f%%".format(sr.overallSuccessRate)} | 盈利占比 ${"%.1f%%".format(sr.profitRate)}")
                                }
                            } catch (_: Exception) {}
                        }.trim()
                        notifier.send(context, title, body, "TREC_${rec.id}", com.chin.stockanalysis.notification.TradeNotifier.KIND_T_TRADE)
                        // 自动执行（置信度超阈值时自动买卖）
                        autoExecuteIfEligible(context, rec, tEngine, title)
                    }
                    Log.i(TAG, "做T通知: 发送 ${newRecs.size} 条新推荐通知")
                }
            } catch (e: Exception) {
                Log.w(TAG, "做T通知发送失败: ${e.message}")
            }
        }
    }

    /**
     * 自动执行做T信号：当推荐置信度 ≥ 用户设定的阈值时，
     * 自动调用 TTradeEngine.executeTTrade 完成买卖，并标记推荐为已执行。
     */
    private suspend fun autoExecuteIfEligible(
        context: Context,
        rec: com.chin.stockanalysis.strategy.trade.TTradeRecommendationEntity,
        tEngine: com.chin.stockanalysis.strategy.trade.TTradeEngine,
        title: String
    ) {
        try {
            val notifier = com.chin.stockanalysis.notification.TradeNotifier
            if (!notifier.isAutoExecuteEnabled(context)) return

            // 只自动执行开仓腿（T_BUY / RT_SELL）；配对腿依赖已有持仓，交由用户确认
            val openType = when (rec.signalType) {
                "T_BUY" -> com.chin.stockanalysis.strategy.trade.TTradeType.T_BUY
                "RT_SELL" -> com.chin.stockanalysis.strategy.trade.TTradeType.RT_SELL
                else -> return
            }

            // 从 reason 前缀解析置信度：[置信度78%...]
            val confidencePct = Regex("置信度(\\d+)%")
                .find(rec.reason)?.groupValues?.get(1)?.toIntOrNull() ?: return
            val thresholdPct = (notifier.getAutoExecuteThreshold(context) * 100).toInt()
            if (confidencePct < thresholdPct) return

            val signal = com.chin.stockanalysis.strategy.trade.TTradeSignal(
                stockCode = rec.stockCode,
                stockName = rec.stockName,
                signalType = openType,
                suggestedPrice = rec.suggestedPrice,
                targetPrice = rec.targetPrice,
                quantity = rec.quantity,
                reason = rec.reason,
                expectedProfitPct = rec.expectedProfitPct,
                periodType = rec.periodType,
                confidence = confidencePct
            )
            val recordId = tEngine.executeTTrade(signal, rec.periodType)
            tEngine.markRecommendationExecuted(rec.id, rec.suggestedPrice)
            Log.i(TAG, "🤖 自动执行: ${rec.stockName}(${rec.stockCode}) ${rec.signalType} " +
                "置信度${confidencePct}%≥${thresholdPct}% @ ${rec.suggestedPrice} → 记录#$recordId")
            notifier.send(
                context,
                "🤖 已自动执行 — $title",
                "置信度${confidencePct}% ≥ 阈值${thresholdPct}%，系统已自动${
                    if (openType == com.chin.stockanalysis.strategy.trade.TTradeType.T_BUY) "买入" else "卖出"
                }\n${rec.stockName} ${"%.2f".format(rec.suggestedPrice)} × ${rec.quantity}股",
                "AUTO_EXEC_${rec.id}"
            )
        } catch (e: Exception) {
            Log.w(TAG, "自动执行做T失败: ${e.message}")
        }
    }
}
