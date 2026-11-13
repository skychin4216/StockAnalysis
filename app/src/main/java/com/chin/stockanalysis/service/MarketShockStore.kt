package com.chin.stockanalysis.service

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import com.chin.stockanalysis.notification.TradeNotifier
import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * 本机「大盘突发异动」卡片缓存（2026-11-12）。
 *
 * 数据边界：只保存 APK 本机 MarketShockMonitor 生成的结果，不读 / 不下载 PC / COS 包；
 * 浮窗启动和 60 秒重绘只读这个缓存；只有 Monitor 产出非空结论才覆盖，空结论不顶掉旧卡。
 * 卡片显示时间严格取 generated_at，不取当前时间。
 */
object MarketShockStore {
    private const val FILE = "market_shock_latest.json"
    private const val REQ_POST_NOTIFICATIONS = 9312

    data class Card(
        val generatedAt: String,
        val direction: String,
        val title: String,
        val lines: List<String>
    ) {
        fun fullText(): String =
            (listOf(title, "数据生成 $generatedAt") + lines).joinToString("\n")
    }

    /** 纯读缓存，不联网、不跑选股、不触发下载。 */
    fun load(c: Context): Card? {
        val root = readJson(File(c.filesDir, FILE)) ?: return null
        val arr = root.optJSONArray("lines") ?: return null
        val lines = ArrayList<String>()
        for (i in 0 until arr.length()) {
            val s = arr.optString(i)
            if (s.isNotBlank()) lines.add(s)
        }
        if (lines.isEmpty()) return null
        val title = root.optString("title").ifBlank { "大盘异动" }
        val direction = root.optString("direction").ifBlank { "异动" }
        return Card(root.optString("generated_at"), direction, title, lines)
    }

    /** 空结论不覆盖旧缓存（与 PickAlertStore「APK 0 候选不顶 PC」同口径）。 */
    fun save(c: Context, card: Card): Boolean {
        val clean = card.lines.map { it.trim() }.filter { it.isNotBlank() }
        if (card.generatedAt.isBlank() || card.title.isBlank() || clean.isEmpty()) return false
        val arr = JSONArray()
        clean.forEach { arr.put(it) }
        val doc = JSONObject().apply {
            put("generated_at", card.generatedAt)
            put("direction", card.direction)
            put("title", card.title)
            put("source", "apk_local_market_shock")
            put("lines", arr)
        }
        return runCatching {
            File(c.filesDir, FILE).writeText(doc.toString())
            true
        }.getOrDefault(false)
    }

    /** Android 13+ 首次进入主界面申请通知权限；已有系统通知开关关闭时不打扰用户。 */
    fun requestNotificationPermissionIfNeeded(activity: Activity) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return
        if (!TradeNotifier.isSystemEnabled(activity)) return
        if (ContextCompat.checkSelfPermission(activity, Manifest.permission.POST_NOTIFICATIONS)
            == PackageManager.PERMISSION_GRANTED
        ) return
        runCatching {
            ActivityCompat.requestPermissions(
                activity,
                arrayOf(Manifest.permission.POST_NOTIFICATIONS),
                REQ_POST_NOTIFICATIONS
            )
        }
    }

    private fun readJson(f: File): JSONObject? = try {
        if (f.isFile && f.length() >= 4) JSONObject(f.readText()) else null
    } catch (_: Exception) {
        null
    }
}
