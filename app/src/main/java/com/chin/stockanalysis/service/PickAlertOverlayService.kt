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
 * 与 maosheng 的差异：dev 端 SSA 体系已移除，这里不联网重算选股，只读
 * `PushBundleIngest` 落盘的 `filesDir/push_latest.json`（PC = 唯一主算），
 * 每 60 秒刷新一次；用户点【🔄 更新】才额外触发一次强制下载。
 */
class PickAlertOverlayService : Service() {

    companion object {
        private const val TAG = "PickAlertOverlay"
        private const val CHANNEL_ID = "pick_alert_overlay"
        private const val NOTIFICATION_ID = 9003
        private const val LOOP_MS = 60_000L
        const val ACTION_START = "com.chin.stockanalysis.action.PICK_OVERLAY_START"
        const val ACTION_STOP = "com.chin.stockanalysis.action.PICK_OVERLAY_STOP"
        const val ACTION_REFRESH = "com.chin.stockanalysis.action.PICK_OVERLAY_REFRESH"
        const val ACTION_RENDER = "com.chin.stockanalysis.action.PICK_OVERLAY_RENDER"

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
                if (!canRun(this)) {
                    shutdown()
                    return START_NOT_STICKY
                }
                isStarted = true
                attachOverlay()
                doRefresh(forceDownload = false)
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
                shutdown()
            }
        )
        v.attach()
        overlayView = v
    }

    /** 先渲染本地缓存（秒开），forceDownload=true 时额外走一次 PC 主算强制下载。 */
    private fun doRefresh(forceDownload: Boolean) {
        if (refreshing) return
        refreshing = true
        overlayView?.setUpdating(true)
        scope.launch {
            try {
                if (forceDownload) {
                    withContext(Dispatchers.IO) { PushBundleIngest.ingest(this@PickAlertOverlayService, true) }
                }
                val d = withContext(Dispatchers.IO) { PickAlertStore.load(this@PickAlertOverlayService) }
                overlayView?.render(d)
                val nm = getSystemService(NotificationManager::class.java)
                nm?.notify(
                    NOTIFICATION_ID,
                    buildNotification("PC 精选 ${d.rows.size} 只 · 做T ${d.tplanRows.size} 行 · ${d.generatedAt}")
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
