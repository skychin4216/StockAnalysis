package com.chin.stockanalysis.daemon

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/**
 * 开机自启：PC 守护由 `_daemon_ctl.py` + watchdog 保证常驻，APK 原先没有任何
 * BOOT_COMPLETED 接收者，手机重启后必须手动打开 App 才会重新选股。
 */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val action = intent.action ?: return
        if (action != Intent.ACTION_BOOT_COMPLETED &&
            action != Intent.ACTION_LOCKED_BOOT_COMPLETED &&
            action != Intent.ACTION_MY_PACKAGE_REPLACED
        ) return
        val c = context.applicationContext
        if (!AutoPickDaemon.isEnabled(c)) return
        AutoPickDaemon.start(c)
    }
}
