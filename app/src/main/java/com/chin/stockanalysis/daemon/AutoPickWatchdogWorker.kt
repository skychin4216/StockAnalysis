package com.chin.stockanalysis.daemon

import android.content.Context
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import java.time.LocalTime
import java.util.concurrent.TimeUnit

/**
 * OS 级 watchdog：PC 端由 `_watchdog.py`（60s 巡检 + stale 重启）与 Windows 计划任务
 * 保证守护常驻；APK 端前台服务仍可能被厂商/Doze 杀掉，用 WorkManager 周期任务兜底：
 *  - 守护没在跑 → 重新拉起；
 *  - 收盘后 → 独立跑一次质量闭环（参数回流 / 胜率回写 / 上传），不依赖 App 是否打开。
 *
 * WorkManager 最小周期 15 分钟，Doze 下可能延迟，故只作兜底，盘中主节奏仍由
 * [AutoPickDaemon] 的墙钟循环负责。
 */
class AutoPickWatchdogWorker(
    ctx: Context,
    params: WorkerParameters
) : CoroutineWorker(ctx, params) {

    override suspend fun doWork(): Result {
        val c = applicationContext
        if (!AutoPickDaemon.isEnabled(c)) return Result.success()
        if (!AutoPickDaemon.isRunning()) {
            AutoPickDaemon.start(c)
        }
        val now = LocalTime.now()
        val hm = now.hour * 60 + now.minute
        if (hm in (15 * 60 + 20)..(19 * 60) && AutoPickRhythm.needFlag(c, "wm_after_close")) {
            val ok = runCatching { AutoPickDaemon.afterClose(c) }.isSuccess
            val retries = AutoPickRhythm.bumpFlagRetries(c, "wm_after_close")
            if (ok || retries >= 5) AutoPickRhythm.markFlag(c, "wm_after_close")
        }
        return Result.success()
    }

    companion object {
        private const val NAME = "auto_pick_watchdog"

        fun schedule(c: Context) {
            val req = PeriodicWorkRequestBuilder<AutoPickWatchdogWorker>(15, TimeUnit.MINUTES)
                .setConstraints(
                    Constraints.Builder()
                        .setRequiredNetworkType(NetworkType.CONNECTED)
                        .build()
                )
                .build()
            WorkManager.getInstance(c.applicationContext).enqueueUniquePeriodicWork(
                NAME, ExistingPeriodicWorkPolicy.KEEP, req
            )
        }
    }
}
