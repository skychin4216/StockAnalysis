package com.chin.stockanalysis.daemon

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.cloud.CloudSyncManager
import com.chin.stockanalysis.strategy.trade.SimulatedPickEngine
import com.chin.stockanalysis.ui.CrossTabBus
import org.json.JSONObject

/**
 * push_latest.json 的单一消费入口（2026-11-07）。
 *
 * 之前 AutoPickDaemon 后台轮询、RemoteControlPanel 收到 candidates、手动下载三条路径
 * 各自下载并 refine 到 quant_auto，容易同一份内容重复建仓。这里统一「下载 → 内容指纹
 * → 写 pc 精选 → 刷新持仓页」，force=true 仅用于用户手工点「下载」。
 */
object PushBundleIngest {
    private const val TAG = "PushBundleIngest"
    private const val PREFS = "push_bundle_ingest"
    private const val KEY_SIG = "last_sig"

    suspend fun ingest(context: Context, force: Boolean = false): Int {
        val ctx = context.applicationContext
        return try {
            val mgr = CloudSyncManager(ctx)
            val cfg = mgr.loadConfig()
            if (!mgr.isConfigured(cfg)) return 0
            val r = mgr.downloadPushBundle(cfg)
            if (!r.isSuccess) return 0
            val text = r.getOrNull().orEmpty()
            if (text.isBlank()) return 0
            val sig = signatureOf(text)
            val prefs = ctx.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            if (!force && sig == prefs.getString(KEY_SIG, "")) return 0
            val n = SimulatedPickEngine.consumePushBundlePicks(ctx)
            CrossTabBus.postHoldingsChanged()
            // 2026-11-07：新推送到达时让后台浮窗立刻重绘（只重绘、不再下载，避免递归）。
            com.chin.stockanalysis.service.PickAlertOverlayService.render(ctx)
            prefs.edit().putString(KEY_SIG, sig).apply()
            Log.i(TAG, "push_latest 已消费: $n 只候选已写入 pc 精选")
            n
        } catch (e: Exception) {
            Log.w(TAG, "push_latest 消费失败: ${e.message}")
            0
        }
    }

    /** 按列名取代码/名称，不依赖 19 列主表的列顺序；generated_at 变化也视为新内容。 */
    fun signatureOf(text: String): String {
        val root = JSONObject(text)
        val sec = root.optJSONObject("items")?.optJSONObject("picks")
            ?: return text.hashCode().toString()
        val hdr = sec.optJSONArray("header") ?: return text.hashCode().toString()
        val rows = sec.optJSONArray("rows") ?: return text.hashCode().toString()
        val idx = HashMap<String, Int>()
        for (i in 0 until hdr.length()) idx[hdr.optString(i)] = i
        val codeIdx = idx["代码"] ?: return text.hashCode().toString()
        val nameIdx = idx["名称"] ?: 0
        val sb = StringBuilder()
            .append(root.optString("generated_at")).append('|')
            .append(sec.optString("title")).append('|')
            .append(rows.length()).append('|')
        for (i in 0 until rows.length()) {
            val r = rows.optJSONArray(i) ?: continue
            sb.append(r.optString(codeIdx)).append(',')
                .append(r.optString(nameIdx)).append(';')
        }
        return sb.toString().hashCode().toString()
    }
}
