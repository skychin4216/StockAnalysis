package com.chin.stockanalysis.daemon

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.cloud.CloudSyncManager
import com.chin.stockanalysis.notification.TradeNotifier
import com.chin.stockanalysis.service.PickAlertStore
import com.chin.stockanalysis.stock.database.AutoPickScheduler
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.trade.trading.AutoTradeExecutor
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId

/**
 * ## APK 端「PC 守护等价物」
 *
 * 与 PC `smalltools/_publish_candidates.py --daemon` 对齐的四层结构：
 *  - 墙钟时刻表（[AutoPickRhythm.nextWakeAt]）+ 盘段状态机；
 *  - 幂等状态文件（轮时刻 / 一次性 flag / 内容指纹）；
 *  - **失败也标记轮时刻**（PC 曾因异常跳过标记导致一天几百次重跑）；
 *  - 盘中只跑轻活，台账 / 胜率回写 / 参数拟合 / 上传放到收盘后一次性任务。
 *
 * 与旧实现的差别：所有协程挂在**应用级 scope**（不是 Activity 的 lifecycleScope），
 * 并由 [AutoPickForegroundService] 持前台通知 + WakeLock，[BootReceiver] 负责开机恢复。
 */
object AutoPickDaemon {
    private const val TAG = "AutoPickDaemon"
    private const val PREFS = "auto_pick_daemon"
    private const val AFTER_CLOSE_MIN = 15 * 60 + 20
    private const val MAX_AFTER_CLOSE_RETRY = 5
    private const val TAG_FOLLOW = "follow_pc"

    @Volatile
    private var appScope: CoroutineScope? = null

    @Volatile
    private var job: Job? = null

    /** 独立于「远程」面板的 push_latest 轮询：应用级 scope，关页面也不漏 PC 精选。 */
    @Volatile
    private var pushPollJob: Job? = null

    /** 2026-11-12 大盘突发异动本机监控；复用应用级 scope，不新增第四个前台服务。 */
    @Volatile
    private var shockJob: Job? = null

    @Volatile
    private var started = false

    private fun prefs(c: Context) = c.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    /** 后台自动选股总开关（默认开，设置页可关）。 */
    fun isEnabled(c: Context): Boolean = prefs(c).getBoolean("enabled", true)

    fun setEnabled(c: Context, on: Boolean) {
        prefs(c).edit().putBoolean("enabled", on).apply()
        if (on) start(c) else stop(c)
    }

    /** 自动做 T / 自动买新票（VIRTUAL 虚拟盘），默认保持原有行为。 */
    fun isAutoTradeEnabled(c: Context): Boolean = prefs(c).getBoolean("auto_trade", true)

    fun setAutoTradeEnabled(c: Context, on: Boolean) {
        prefs(c).edit().putBoolean("auto_trade", on).apply()
    }

    /** P2：PC 主算优先（消费 candidates.json），本地 DAG 仅作断网/PC 未跑时兜底。 */
    fun isFollowPcEnabled(c: Context): Boolean = prefs(c).getBoolean(TAG_FOLLOW, true)

    fun setFollowPcEnabled(c: Context, on: Boolean) {
        prefs(c).edit().putBoolean(TAG_FOLLOW, on).apply()
    }

    /** 2026-11-10 §58.5：APK 本地 DAG 兜底时启用首板三闸（PC 主算分支在上面已 return，不重复算）。
     *  PC = 主算（优先），APK = 同算法独立实现；本开关只管 APK 自己那一套。 */
    fun isFirstLimitGateEnabled(c: Context): Boolean =
        prefs(c).getBoolean("first_limit_gate", true)

    fun setFirstLimitGateEnabled(c: Context, on: Boolean) {
        prefs(c).edit().putBoolean("first_limit_gate", on).apply()
    }

    /** 2026-11-12 §60：APK 本地 DAG 兜底时启用「缩量低市值 + 超跌反包涨停」信号源
     *  （PC `smalltools/_shrink_smallcap.py` 的同算法镜像，见 ShrinkSmallCapGate.kt）。 */
    fun isShrinkSmallCapEnabled(c: Context): Boolean =
        prefs(c).getBoolean("shrink_smallcap_gate", true)

    fun setShrinkSmallCapEnabled(c: Context, on: Boolean) {
        prefs(c).edit().putBoolean("shrink_smallcap_gate", on).apply()
    }

    fun intervalMs(c: Context): Long =
        prefs(c).getLong("interval_ms", AutoPickRhythm.DEFAULT_INTERVAL_MS).coerceIn(60_000L, 3600_000L)

    fun setIntervalMinutes(c: Context, minutes: Int) {
        prefs(c).edit().putLong("interval_ms", minutes.coerceIn(1, 60) * 60_000L).apply()
    }

    /** 应用级作用域：MainActivity 也用它启动 AppBackgroundRunner，避免 Activity 销毁后全停。 */
    @Suppress("UNUSED_PARAMETER")
    @Synchronized
    fun scope(c: Context): CoroutineScope {
        appScope?.let { return it }
        val s = CoroutineScope(SupervisorJob() + Dispatchers.IO)
        appScope = s
        return s
    }

    fun isRunning(): Boolean = (started && job?.isActive == true) || shockJob?.isActive == true

    /**
     * 2026-11-07：远程精选即时写入 pc 精选不能依赖用户打开「远程」页。
     * 这里用应用级 scope 每 15 秒调用统一入口 [PushBundleIngest.ingest]；
     * 下载、内容指纹、写 quant_auto、刷新持仓页都只在该入口做一次。
     */
    @Synchronized
    private fun startPushIngest(c: Context) {
        if (pushPollJob?.isActive == true) return
        val ctx = c.applicationContext
        pushPollJob = scope(ctx).launch(Dispatchers.IO) {
            Log.i(TAG, "push_latest 后台轮询启动（15s，独立于远程面板）")
            while (isActive) {
                runCatching { PushBundleIngest.ingest(ctx) }
                    .onFailure { Log.w(TAG, "push_latest 后台轮询失败: ${it.message}") }
                delay(15_000L)
            }
        }
    }

    /**
     * 2026-11-12 大盘异动提醒：复用应用级 scope + 现有前台服务，不新建第四个 FGS。
     * 启用条件 = 后台守护开启 +（系统通知或悬浮提醒任一开启）。
     * 只跑本机 MarketShockMonitor，不接 PC/COS、不触发选股轮。
     */
    @Synchronized
    private fun startMarketShock(c: Context) {
        val ctx = c.applicationContext
        val enabled = isEnabled(ctx) &&
            (PickAlertStore.isEnabled(ctx) || TradeNotifier.isSystemEnabled(ctx))
        if (!enabled) {
            shockJob?.cancel()
            shockJob = null
            return
        }
        if (shockJob?.isActive == true) return
        shockJob = scope(ctx).launch(Dispatchers.IO) {
            Log.i(TAG, "大盘异动监控启动（本机行情 / 60s / 不读 PC-COS）")
            while (isActive) {
                try {
                    MarketShockMonitor.tick(ctx)
                } catch (t: Throwable) {
                    Log.w(TAG, "大盘异动监控失败: ${t.message}")
                }
                delay(60_000L)
            }
        }
    }

    @Synchronized
    fun start(c: Context) {
        val ctx = c.applicationContext
        // 即便用户关掉「后台自动选股」总开关，也保留 PC 远程精选 → pc 精选的即时消费。
        startPushIngest(ctx)
        // 大盘异动是本机行情轻监控；仍跟随后台守护总开关，但不拉 PC 包 / 不跑选股。
        startMarketShock(ctx)
        if (!isEnabled(ctx)) return
        if (started && job?.isActive == true) return
        started = true
        try {
            AutoPickForegroundService.start(ctx)
        } catch (e: Exception) {
            Log.w(TAG, "前台服务启动失败（自动选股仍将在进程内运行）: ${e.message}")
        }
        val s = scope(ctx)
        job?.cancel()
        job = s.launch(Dispatchers.IO) {
            Log.i(TAG, "🚀 盘段守护启动（墙钟对齐 / 失败也标记 / 唤醒补跑）")
            while (isActive) {
                try {
                    tick(ctx)
                } catch (t: Throwable) {
                    Log.w(TAG, "tick 异常: ${t.message}")
                }
                val now = System.currentTimeMillis()
                val wake = AutoPickRhythm.nextWakeAt(now)
                delay((wake - now).coerceIn(5_000L, 4 * 3600_000L))
            }
        }
    }

    fun stop(c: Context) {
        started = false
        job?.cancel()
        job = null
        shockJob?.cancel()
        shockJob = null
        runCatching { AutoPickForegroundService.stop(c.applicationContext) }
    }

    private suspend fun tick(c: Context) {
        if (!isEnabled(c)) {
            stop(c)
            return
        }
        val nowMs = System.currentTimeMillis()
        val now = LocalDateTime.ofInstant(Instant.ofEpochMilli(nowMs), ZoneId.systemDefault())
        val session = AutoPickRhythm.sessionAt(now)

        // ── 盘中：轻活，只跑选股轮 ──────────────────────────────
        if (session != null && AutoPickRhythm.inSession(now)) {
            if (AutoPickRhythm.roundDue(c, nowMs, intervalMs(c), session)) {
                var ok = false
                var note = ""
                try {
                    val n = AutoPickScheduler.triggerRound(c)
                    ok = true
                    note = "候选 $n 只"
                } catch (e: Exception) {
                    note = (e.message ?: "异常").take(48)
                    Log.w(TAG, "选股轮失败: $note")
                } finally {
                    // PC 事故驱动规范：异常也必须推进轮时刻，否则每轮立刻重跑
                    AutoPickRhythm.markRound(c, session, System.currentTimeMillis(), ok, note)
                }
                runCatching { AutoPickForegroundService.update(c, AutoPickRhythm.status(c)) }
            }
        }

        // ── 收盘后：一次性质量闭环（失败最多重试 5 次后强制置位，防夜间无限重推）──
        val hm = now.hour * 60 + now.minute
        if (hm >= AFTER_CLOSE_MIN && hm < 20 * 60 && AutoPickRhythm.needFlag(c, "after_close")) {
            val ok = runCatching { afterClose(c) }.fold(
                onSuccess = { true },
                onFailure = { Log.w(TAG, "收盘后闭环失败: ${it.message}"); false }
            )
            val retries = AutoPickRhythm.bumpFlagRetries(c, "after_close")
            if (ok || retries >= MAX_AFTER_CLOSE_RETRY) AutoPickRhythm.markFlag(c, "after_close")
        }
    }

    /**
     * P2 质量闭环：参数回流 → PC 候选下载 → 胜率回写 → 当日选股上传。
     * 每一步独立 try，任何一步失败不影响其它步（PC 的「盘中只做轻活」原则）。
     */
    suspend fun afterClose(c: Context) {
        val mgr = CloudSyncManager(c)
        val cfg = runCatching { mgr.loadConfig() }.getOrNull()

        if (cfg != null && cfg.enabled) {
            runCatching { mgr.downloadParams(cfg) }
                .onFailure { Log.w(TAG, "参数回流失败: ${it.message}") }
            // 2026-11-09 用户需求⑥：candidates.json 通道已删（PC 主算候选统一走 push_latest，
            // 由 15s PushBundleIngest 轮询下载），这里不再重复下载。
        }

        // 胜率 / 平均收益回写（旧实现 accuracy/avgReturn 恒为 0）
        runCatching {
            val (acc, avg) = computeAccuracy(c)
            AutoTradeExecutor.ReviewParamStore.save(
                c, AutoTradeExecutor.ReviewParamStore.load(c),
                LocalDate.now().toString(), acc, avg
            )
            Log.i(TAG, "📊 胜率回写 accuracy=$acc avgReturn=$avg")
        }.onFailure { Log.w(TAG, "胜率回写失败: ${it.message}") }

        // 当日选股上传 PC（按指纹限频，避免每轮上传）
        if (cfg != null && cfg.enabled) {
            val today = LocalDate.now().toString()
            val sig = runCatching {
                StockDatabase.getInstance(c).aiSelectedStockDao().getByDate(today)
                    .map { it.stockCode }.sorted().joinToString(",")
            }.getOrDefault("")
            if (sig.isNotBlank() && AutoPickRhythm.shouldUpload(c, sig, System.currentTimeMillis())) {
                runCatching { mgr.uploadData(cfg, force = true) }
                    .onFailure { Log.w(TAG, "选股包上传失败: ${it.message}") }
            }
        }
        // 2026-11-14 用户口径：每天收盘后**自动复盘**（本机算，不依赖 PC/LLM），
        //   结果落 filesDir/postmortem_local.json → 统计页末尾自动显示、对话框说「复盘」也读同一份；
        //   并上行 COS（postmortem_local.json）让 PC 复盘 Tab 也能看到。
        runCatching {
            val txt = com.chin.stockanalysis.strategy.review.LocalPostmortem.run(c, days = 60)
            Log.i(TAG, "🧠 收盘自动复盘完成（" + txt.lineSequence().firstOrNull() + "）")
            val raw = com.chin.stockanalysis.strategy.review.LocalPostmortem.cachedJson(c)
            if (cfg != null && cfg.enabled && raw != null) {
                mgr.uploadPostmortemLocal(cfg, raw)
                    .onFailure { Log.w(TAG, "本机复盘上行失败: ${it.message}") }
            }
        }.onFailure { Log.w(TAG, "收盘自动复盘失败: ${it.message}") }

        runCatching { AutoPickForegroundService.update(c, AutoPickRhythm.status(c) + " · 收盘闭环完成") }
    }

    /**
     * 近 20 日 `auto_*` 选股，按 T+3 收盘对 buy_price 结算（>0.2% 记胜）。
     * 口径与 PC `_stats_workbench.py` 的巡诊一致；数据不足的票跳过不计数。
     */
    private suspend fun computeAccuracy(c: Context): Pair<Double, Double> {
        val db = StockDatabase.getInstance(c)
        var n = 0
        var win = 0
        var sum = 0.0
        for (d in 1..20) {
            val date = LocalDate.now().minusDays(d.toLong()).toString()
            val rows = runCatching { db.aiSelectedStockDao().getByDate(date) }.getOrDefault(emptyList())
            for (r in rows) {
                if (!r.source.startsWith("auto_") || r.buyPrice <= 0.0) continue
                val snaps = runCatching {
                    db.dailySnapshotDao().getByCode(r.stockCode.takeLast(6), 30).sortedBy { it.date }
                }.getOrDefault(emptyList())
                val idx = snaps.indexOfFirst { it.date > date }
                if (idx < 0 || idx + 2 >= snaps.size) continue
                val ret = (snaps[idx + 2].close.toDouble() / r.buyPrice - 1.0) * 100.0
                n++
                sum += ret
                if (ret > 0.2) win++
            }
        }
        if (n == 0) return 0.0 to 0.0
        return win * 100.0 / n to sum / n
    }
}
