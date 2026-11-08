package com.chin.stockanalysis.service

import android.app.Activity
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.widget.Toast

/**
 * 桌面长按图标 → 「打开悬浮提醒」的透明跳板 Activity（2026-11-08）。
 *
 * 关掉浮窗后不必再走「APK → 我的 → 后台悬浮提醒」：
 * ① 长按桌面图标点快捷方式；② 或点通知栏「悬浮提醒已关闭 · 点此重新打开」。
 * 两者都把开关置回 on 再启动 [PickAlertOverlayService]，本 Activity 不留历史、不进最近任务。
 * 若没有 SYSTEM_ALERT_WINDOW 授权，直接跳系统授权页。
 */
class OverlayLaunchActivity : Activity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M && !Settings.canDrawOverlays(this)) {
            Toast.makeText(this, "请先授予「显示在其他应用上层」权限", Toast.LENGTH_SHORT).show()
            runCatching {
                startActivity(
                    Intent(
                        Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                        Uri.parse("package:$packageName")
                    ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                )
            }
        } else {
            PickAlertStore.setEnabled(this, true)
            PickAlertOverlayService.start(this)
            Toast.makeText(this, "正在打开悬浮提醒", Toast.LENGTH_SHORT).show()
        }
        finish()
    }
}
