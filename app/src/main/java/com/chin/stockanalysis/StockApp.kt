package com.chin.stockanalysis

import android.app.Application
import com.chin.stockanalysis.config.DataConfig
import com.chin.stockanalysis.daemon.AutoPickDaemon
import com.chin.stockanalysis.daemon.AutoPickWatchdogWorker
import com.chin.stockanalysis.stock.database.AppBackgroundRunner
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/**
 * 应用级入口：把后台调度从 Activity 的 lifecycleScope 迁到进程级 scope。
 *
 * 以前所有守护协程都绑在 `MainActivity.lifecycleScope` 上，Activity finish / 进程回收
 * 后自动选股、K 线保鲜、每日节奏全部停止。现在统一由 [AutoPickDaemon] 持有。
 */
class StockApp : Application() {
    companion object {
        /** 进程级 Context，供无参数据 Provider（如机构评级仓库）访问 filesDir。 */
        @Volatile lateinit var instance: StockApp
            private set
    }

    override fun onCreate() {
        super.onCreate()
        instance = this
        DataConfig.load(this)

        // 前台服务必须在 startForegroundService 后尽快 startForeground，故守护立即起
        AutoPickDaemon.start(this)
        AutoPickWatchdogWorker.schedule(this)

        // 数据保鲜 / 同步等重活错开冷启动 8s，仍用应用级 scope（进程在就一直跑）
        val s = AutoPickDaemon.scope(this)
        s.launch(Dispatchers.IO) {
            delay(8_000L)
            runCatching {
                AppBackgroundRunner.start(this@StockApp, s)
            }
            // 2026-12-04：日线冷热分层（近 3 年热表，更早搬冷表），每日一次
            runCatching { com.chin.stockanalysis.storage.HistoryTrim.trim(this@StockApp) }
            // 2026-12-14：change_pct 一次性校正（真机实测 14.6% 行与 close 不符；幂等，跑过一次即跳过）
            runCatching { com.chin.stockanalysis.storage.SnapshotPctFixer.fix(this@StockApp) }
            // 2026-12-14：自选上行补传。上行只在「用户加票」时触发 → 存量自选
            // （highdiv/resonance_ambush/shortterm 等 23 只）永远同步不到 PC，
            // PC 补 K 线/埋伏/雷达对它们全静默跳过。这里每天冷启补传一次全量快照。
            runCatching {
                val sp = getSharedPreferences("quant_strategy", MODE_PRIVATE)
                val today = java.text.SimpleDateFormat("yyyy-MM-dd", java.util.Locale.CHINA)
                    .format(java.util.Date())
                if (sp.getString("watchlist_up_sync_date", "") != today) {
                    sp.edit().putString("watchlist_up_sync_date", today).apply()
                    com.chin.stockanalysis.cloud.CloudSyncManager
                        .autoSyncWatchlistFromUi(this@StockApp)
                }
            }
            // 2026-12-04：USB 分片导入（push/kline/kline_snap_YYYY.jsonl.gz）
            runCatching { com.chin.stockanalysis.storage.KlineYearImporter.importIfAny(this@StockApp) }
            // 2026-12-05：模拟持仓零成本回填（K线导入之后才有价格）
            runCatching { com.chin.stockanalysis.storage.PositionPriceRepair.repair(this@StockApp) }
        }
    }
}
