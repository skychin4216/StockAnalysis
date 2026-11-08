package com.chin.stockanalysis.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.IBinder
import android.provider.Settings
import android.util.Log
import androidx.core.app.NotificationCompat
import com.chin.stockanalysis.R
import com.chin.stockanalysis.daemon.PushBundleIngest
import com.chin.stockanalysis.ui.MainActivity
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.util.Calendar

/**
 * PC 精选 / 做T 悬浮提醒前台服务（2026-11-07）。
 *
 * 移植 `origin/maosheng` 的 `SsaAlertOverlayService.kt` 骨架：
 * ① **三重自检**：悬浮窗授权 + 开关开启，任一不满足即 stopSelf（绝不在无授权时
 *    addView，避免 BadTokenException）；② 退到后台（MainActivity.onStop）才启动，
 *    回前台（onStart）停止；③ App 被划掉任务也不 stopSelf，浮窗常驻；
 *    ④ 前台服务 + 定时重算（本地缓存秒开）。
 *
 * 2026-11-08 用户口径：点【🔄 更新】= **重新执行一轮选股**并用本机当前时间
 * （`yyyy-MM-dd HH:mm`，带分钟）显示结果，不能再显示 PC 旧包的隔日 asof。
 * 因此更新流程 = 拉一次 PC 推送包（做T计划）→ `AutoPickScheduler.triggerRound()`
 * 重跑选股（PC 主算优先 / 断网本机 DAG 兜底）→ `PickAlertStore.saveLocalPicks()`
 * 把当日 Room `auto_*` 结果投影成浮窗数据源 → 重绘。
 * 定时循环（交易时段每 60 秒）只重绘本地缓存，不自动重跑选股。
 */
class PickAlertOverlayService : Service() {

    companion object {
        private const val TAG = "PickAlertOverlay"
        private const val CHANNEL_ID = "pick_alert_overlay"
        private const val NOTIFICATION_ID = 9003
        /** 关闭后留的「点此重新打开」通知，与前台通知不同 id，stopForeground 不会一起清掉。 */
        private const val REOPEN_NOTIFICATION_ID = 9004
        private const val LOOP_MS = 60_000L
        const val ACTION_START = "com.chin.stockanalysis.action.PICK_OVERLAY_START"
        const val ACTION_STOP = "com.chin.stockanalysis.action.PICK_OVERLAY_STOP"
        const val ACTION_REFRESH = "com.chin.stockanalysis.action.PICK_OVERLAY_REFRESH"
        const val ACTION_RENDER = "com.chin.stockanalysis.action.PICK_OVERLAY_RENDER"
        /** 从「重新打开」通知 / 桌面快捷方式启动时，自动把开关置回 on。 */
        const val EXTRA_FORCE_ENABLE = "extra_force_enable"

        private fun canRun(c: Context): Boolean =
            Settings.canDrawOverlays(c) && PickAlertStore.isEnabled(c)

        fun start(c: Context) {
            if (!canRun(c)) {
                Log.i(TAG, "自检未通过（悬浮权限/开关），不启动浮窗")
                return
            }
            val i = Intent(c, PickAlertOverlayService::class.java).apply { action = ACTION_START }
            try {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) c.startForegroundService(i)
                else c.startService(i)
            } catch (e: Exception) {
                Log.w(TAG, "启动失败: ${e.message}")
            }
        }

        fun stop(c: Context) {
            // 服务未运行时也要安全地 startForeground 后再自我停止，故 onCreate 里统一挂通知。
            try {
                c.startService(Intent(c, PickAlertOverlayService::class.java)
                    .apply { action = ACTION_STOP })
            } catch (e: Exception) {
                Log.w(TAG, "停止失败: ${e.message}")
            }
        }

        fun refresh(c: Context) {
            if (!canRun(c)) return
            try {
                c.startService(Intent(c, PickAlertOverlayService::class.java)
                    .apply { action = ACTION_REFRESH })
            } catch (e: Exception) {
                Log.w(TAG, "刷新失败: ${e.message}")
            }
        }

        /** 新推送到达后只重绘本地缓存，**不触发下载**（否则与 ingest 形成递归）。 */
        fun render(c: Context) {
            if (!canRun(c)) return
            try {
                c.startService(Intent(c, PickAlertOverlayService::class.java)
                    .apply { action = ACTION_RENDER })
            } catch (e: Exception) {
                Log.w(TAG, "重绘失败: ${e.message}")
            }
        }

        /** A 股交易时段：周一~周五 09:30–11:30 / 13:00–15:00。 */
        private fun isTradingTime(): Boolean {
            val c = Calendar.getInstance()
            val dow = c.get(Calendar.DAY_OF_WEEK)
            if (dow == Calendar.SATURDAY || dow == Calendar.SUNDAY) return false
            val m = c.get(Calendar.HOUR_OF_DAY) * 60 + c.get(Calendar.MINUTE)
            return (m in 570..690) || (m in 780..900)
        }
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private var loopJob: Job? = null
    private var overlayView: PickAlertOverlayView? = null
    private var isStarted = false
    private var refreshing = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        createChannel()
        // 无论收到哪个 action 都先挂前台通知：后台 startService 误启动也不会触发
        // "did not call startForeground" 崩溃。
        try {
            startForeground(NOTIFICATION_ID, buildNotification("悬浮提醒启动中…"))
        } catch (e: Exception) {
            Log.e(TAG, "startForeground 失败: ${e.message}")
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_START -> {
                // 「重新打开」通知 / 桌面快捷方式带 FORCE_ENABLE：先把开关恢复，再走自检
                if (intent?.getBooleanExtra(EXTRA_FORCE_ENABLE, false) == true) {
                    PickAlertStore.setEnabled(this, true)
                }
                if (!canRun(this)) {
                    shutdown()
                    return START_NOT_STICKY
                }
                getSystemService(NotificationManager::class.java)
                    ?.cancel(REOPEN_NOTIFICATION_ID)
                isStarted = true
                attachOverlay()
                // 首次启用（本机结果文件还没生成）就先重跑一轮，避免一直显示 PC 旧包隔日 asof；
                // 之后每次退到后台只重绘缓存，不重复全量选股。
                val hasLocal = java.io.File(filesDir, "local_picks_latest.json").exists()
                doRefresh(forceDownload = !hasLocal)
                startLoop()
            }
            ACTION_REFRESH -> {
                if (!isStarted) {
                    shutdown()
                    return START_NOT_STICKY
                }
                doRefresh(forceDownload = true)
            }
            ACTION_RENDER -> {
                if (!isStarted) shutdown() else doRefresh(forceDownload = false)
            }
            ACTION_STOP -> shutdown()
            else -> shutdown()
        }
        return START_STICKY
    }

    /** 用户划掉任务卡时浮窗常驻（maosheng 同款）。 */
    override fun onTaskRemoved(rootIntent: Intent?) {
        super.onTaskRemoved(rootIntent)
    }

    override fun onDestroy() {
        loopJob?.cancel()
        overlayView?.detach()
        overlayView = null
        scope.cancel()
        super.onDestroy()
        Log.i(TAG, "浮窗服务销毁")
    }

    private fun shutdown() {
        isStarted = false
        loopJob?.cancel()
        overlayView?.detach()
        overlayView = null
        @Suppress("DEPRECATION")
        stopForeground(true)
        stopSelf()
    }

    private fun attachOverlay() {
        if (overlayView != null) return
        if (!Settings.canDrawOverlays(this)) return
        val v = PickAlertOverlayView(
            this,
            onUpdate = { doRefresh(forceDownload = true) },
            onClose = {
                PickAlertStore.setEnabled(this, false)
                // 2026-11-08：关闭后留一条「点此重新打开」通知，不用再进 我的 → 后台悬浮提醒
                showReopenNotification()
                shutdown()
            }
        )
        v.attach()
        overlayView = v
    }

    /** 关闭浮窗后的一键重开入口（通知常驻直到点击；另一入口是桌面长按图标的快捷方式）。 */
    private fun showReopenNotification() {
        // 走 Activity 跳板而不是 PendingIntent.getService：Android 8+ 后台启动服务受限，
        // 从通知点开的 Activity 再由它调 startForegroundService 最稳，且和桌面快捷方式共用一套逻辑。
        val pi = PendingIntent.getActivity(
            this, 1,
            Intent(this, OverlayLaunchActivity::class.java).apply {
                putExtra(EXTRA_FORCE_ENABLE, true)
            },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val n = NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle("悬浮提醒已关闭")
            .setContentText("点此重新打开 · 也可长按桌面图标选「打开悬浮提醒」")
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentIntent(pi)
            .setAutoCancel(true)
            .build()
        runCatching {
            getSystemService(NotificationManager::class.java)
                ?.notify(REOPEN_NOTIFICATION_ID, n)
        }
    }

    /**
     * forceDownload=true = 用户点【🔄 更新】/ 首次启用：
     *   先拉 PC 推送包 → **PC generated_at 当日且 10 分钟内才算实时** → 实时就用 PC 主表，
     *   不实时（断网 / 包过期 / 非交易日 PC 没推）才让 APK 自己跑一轮选股并显示结果。
     * false = 定时循环 / 新推送到达：只重绘已有缓存，不跑选股。
     */
    private fun doRefresh(forceDownload: Boolean) {
        if (refreshing) return
        refreshing = true
        overlayView?.setUpdating(true)
        scope.launch {
            try {
                if (forceDownload) {
                    withContext(Dispatchers.IO) {
                        // ① 拉 PC 推送包（内部会发 ACTION_RENDER，但此时 refreshing=true
                        //    会直接 return，不会形成递归）
                        runCatching { PushBundleIngest.ingest(this@PickAlertOverlayService, true) }
                        // ② PC 实时优先：只有 generated_at 当日且 10 分钟内才用 PC 主表；
                        //    否则本机重跑（allowStale 保证非交易日/日线没同步时也有结果）
                        if (!PickAlertStore.pushIsFresh(this@PickAlertOverlayService)) {
                            Log.i(TAG, "PC 包非实时 → APK 本机重跑一轮选股")
                            runCatching {
                                com.chin.stockanalysis.stock.database.AutoPickScheduler
                                    .triggerRound(this@PickAlertOverlayService, allowStale = true)
                            }
                            // ③ 投影成本机结果 + 当前时间（yyyy-MM-dd HH:mm）
                            PickAlertStore.saveLocalPicks(this@PickAlertOverlayService)
                        } else {
                            Log.i(TAG, "PC 包实时 → 直接用 PC 主表")
                        }
                    }
                }
                val d = withContext(Dispatchers.IO) { PickAlertStore.load(this@PickAlertOverlayService) }
                overlayView?.render(d)
                val nm = getSystemService(NotificationManager::class.java)
                nm?.notify(
                    NOTIFICATION_ID,
                    buildNotification("${d.sourceLabel} · 选股 ${d.rows.size} 只 · 做T ${d.tplanRows.size} 行 · ${d.generatedAt}")
                )
            } catch (e: Exception) {
                Log.w(TAG, "刷新失败: ${e.message}")
            } finally {
                refreshing = false
                overlayView?.setUpdating(false)
            }
        }
    }

    private fun startLoop() {
        loopJob?.cancel()
        loopJob = scope.launch {
            while (isStarted) {
                delay(LOOP_MS)
                if (isStarted && isTradingTime()) doRefresh(forceDownload = false)
            }
        }
    }

    private fun createChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val ch = NotificationChannel(
                CHANNEL_ID, "PC 精选悬浮提醒", NotificationManager.IMPORTANCE_LOW
            ).apply { description = "后台展示 PC 主算选股与做T计划" }
            getSystemService(NotificationManager::class.java)?.createNotificationChannel(ch)
        }
    }

    private fun buildNotification(text: String): Notification {
        val pi = PendingIntent.getActivity(
            this, 0,
            Intent(this, MainActivity::class.java).apply {
                flags = Intent.FLAG_ACTIVITY_SINGLE_TOP
            },
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle("PC 精选悬浮提醒")
            .setContentText(text)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentIntent(pi)
            .setOngoing(true)
            .build()
    }
}
