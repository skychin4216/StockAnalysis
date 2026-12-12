package com.chin.stockanalysis.daemon

import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.IBinder
import android.os.PowerManager

/**
 * 选股守护的**常驻前台服务**。
 *
 * 背景：原先 `QuantForegroundService` 只在手动 pipeline 执行期间拉起（START_NOT_STICKY +
 * WakeLock 30 分钟上限），而 `AutoPickScheduler` 的自动选股轮根本不经过它，所有协程又挂在
 * Activity 的 lifecycleScope 上 —— 进程被回收 / Doze 冻结后自动选股就停了。
 *
 * 本服务对齐 PC `_daemon_ctl.py` 的常驻守护：START_STICKY + 常驻 PARTIAL_WAKE_LOCK，
 * 直到用户在设置页关掉「后台自动选股」才释放。
 */
class AutoPickForegroundService : Service() {

    companion object {
        private const val CHANNEL_ID = "auto_pick_daemon"
        private const val NOTIFY_ID = 9101

        fun start(c: Context) {
            val i = Intent(c, AutoPickForegroundService::class.java)
            // minSdk=26，startForegroundService 全版本可用
            c.startForegroundService(i)
        }

        fun stop(c: Context) {
            c.stopService(Intent(c, AutoPickForegroundService::class.java))
        }

        fun update(c: Context, text: String) {
            val nm = c.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            nm.notify(NOTIFY_ID, buildNotification(c, text))
        }

        private fun buildNotification(c: Context, text: String): Notification {
            if (android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.O) {
                val ch = NotificationChannel(
                    CHANNEL_ID, "盘段选股守护", NotificationManager.IMPORTANCE_LOW
                ).apply { description = "交易时段后台自动选股与收盘复盘" }
                (c.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager)
                    .createNotificationChannel(ch)
            }
            return Notification.Builder(c, CHANNEL_ID)
                .setSmallIcon(android.R.drawable.ic_menu_agenda)
                .setContentTitle("StockAnalysis 盘段守护")
                .setContentText(text)
                .setOngoing(true)
                // 2026-11-14 用户反馈：点通知没任何反应（原先没有 contentIntent）→
                // 现在点通知 = 打开 App 并弹出「守护状态」对话框（MainActivity.handleDaemonStatusIntent）
                .setContentIntent(daemonStatusIntent(c))
                .build()
        }

        /** 点通知 → 打开 App + 弹守护状态框 */
        private fun daemonStatusIntent(c: Context): android.app.PendingIntent {
            val i = c.packageManager.getLaunchIntentForPackage(c.packageName)
                ?: android.content.Intent().setClassName(c.packageName, "com.chin.stockanalysis.ui.MainActivity")
            i.flags = android.content.Intent.FLAG_ACTIVITY_NEW_TASK or android.content.Intent.FLAG_ACTIVITY_CLEAR_TOP
            i.putExtra("open_daemon_status", true)
            return android.app.PendingIntent.getActivity(
                c, 9102, i,
                android.app.PendingIntent.FLAG_UPDATE_CURRENT or android.app.PendingIntent.FLAG_IMMUTABLE
            )
        }
    }

    @SuppressLint("WakelockTimeout")
    private var wakeLock: PowerManager.WakeLock? = null

    override fun onCreate() {
        super.onCreate()
        startForeground(NOTIFY_ID, buildNotification(this, "守护启动中…"))
        val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
        wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "StockAnalysis:AutoPickDaemon")
            .apply {
                setReferenceCounted(false)
                acquire()
            }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        update(this, AutoPickRhythm.status(this))
        return START_STICKY
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onDestroy() {
        runCatching { wakeLock?.release() }
        wakeLock = null
        super.onDestroy()
    }
}
