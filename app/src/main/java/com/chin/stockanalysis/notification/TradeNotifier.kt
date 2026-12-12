package com.chin.stockanalysis.notification

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.app.TaskStackBuilder
import androidx.core.content.ContextCompat
import com.chin.stockanalysis.R
import com.chin.stockanalysis.config.DataConfig
import com.chin.stockanalysis.ui.MainActivity
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

/**
 * 交易通知服务 — 做T信号 / 建仓信号 推送
 *
 * 支持两种通知渠道：
 * 1. Android 系统通知（状态栏推送）
 * 2. 微信推送（ServerChan — 通过 ServerChan 公众号推送到微信）
 *
 * 用户可在设置中配置：
 * - 是否启用系统通知
 * - 是否启用微信推送
 * - ServerChan SendKey
 */
object TradeNotifier {

    private const val TAG = "TradeNotifier"
    private const val CHANNEL_ID = "trade_signals"
    private const val CHANNEL_NAME = "交易信号"
    private const val PREFS_NAME = "trade_notification"
    private const val KEY_SYSTEM_ENABLED = "system_enabled"
    private const val KEY_WECHAT_ENABLED = "wechat_enabled"
    private const val KEY_SERVERCHAN_KEY = "serverchan_sendkey"
    private const val KEY_PUSHPLUS_TOKEN = "pushplus_token"
    private const val KEY_PUSHPLUS_ENABLED = "pushplus_enabled"
    private const val KEY_AUTO_EXECUTE = "auto_execute_enabled"
    private const val KEY_AUTO_EXEC_THRESHOLD = "auto_execute_threshold"
    private const val NOTIFICATION_ID_BASE = 9000

    // ── 通知来源分类（通知中心按此打徽标，与 NotifEntity.kindLabel 对应）──
    const val KIND_NOTICE = "notice"
    const val KIND_T_TRADE = "t_trade"
    const val KIND_AUTOQUANT = "autoquant"
    const val KIND_PC_PUSH = "pc_push"
    const val KIND_INTEL = "intel"
    const val KIND_REVIEW = "review"
    const val KIND_SIGNAL = "signal"

    /**
     * 通知类型 → 工作台顶部视图模式（与 QuantWorkbenchFragment.setViewMode 对应）：
     * 0选股 / 1做T / 2解套 / 3回测 / 4SSA / 5统计
     * 点击通知后回到主界面并直接切到对应 tab，不再打开全屏通知中心。
     */
    fun kindToMode(kind: String): Int = when (kind) {
        KIND_T_TRADE -> 1
        KIND_SIGNAL -> 2
        KIND_AUTOQUANT -> 1
        KIND_REVIEW -> 5
        KIND_INTEL -> 5
        KIND_PC_PUSH -> 0
        else -> 1
    }

    // ═══════════════════════════════════════
    //  偏好设置
    // ═══════════════════════════════════════

    fun isSystemEnabled(ctx: Context): Boolean =
        ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getBoolean(KEY_SYSTEM_ENABLED, true)

    fun setSystemEnabled(ctx: Context, enabled: Boolean) =
        ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit().putBoolean(KEY_SYSTEM_ENABLED, enabled).apply()

    fun isWechatEnabled(ctx: Context): Boolean =
        ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getBoolean(KEY_WECHAT_ENABLED, false)

    fun setWechatEnabled(ctx: Context, enabled: Boolean) =
        ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit().putBoolean(KEY_WECHAT_ENABLED, enabled).apply()

    fun getServerChanKey(ctx: Context): String =
        ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getString(KEY_SERVERCHAN_KEY, "") ?: ""

    fun setServerChanKey(ctx: Context, key: String) =
        ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit().putString(KEY_SERVERCHAN_KEY, key).apply()

    fun getPushPlusToken(ctx: Context): String =
        ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getString(KEY_PUSHPLUS_TOKEN, "") ?: ""

    fun setPushPlusToken(ctx: Context, token: String) =
        ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit().putString(KEY_PUSHPLUS_TOKEN, token).apply()

    fun isPushPlusEnabled(ctx: Context): Boolean =
        ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getBoolean(KEY_PUSHPLUS_ENABLED, false)

    fun setPushPlusEnabled(ctx: Context, enabled: Boolean) =
        ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit().putBoolean(KEY_PUSHPLUS_ENABLED, enabled).apply()

    fun isAutoExecuteEnabled(ctx: Context): Boolean =
        ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getBoolean(KEY_AUTO_EXECUTE, false)

    fun setAutoExecuteEnabled(ctx: Context, enabled: Boolean) =
        ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit().putBoolean(KEY_AUTO_EXECUTE, enabled).apply()

    fun getAutoExecuteThreshold(ctx: Context): Double =
        ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getFloat(KEY_AUTO_EXEC_THRESHOLD, 0.7f).toDouble()

    fun setAutoExecuteThreshold(ctx: Context, threshold: Double) =
        ctx.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit().putFloat(KEY_AUTO_EXEC_THRESHOLD, threshold.toFloat()).apply()

    // ═══════════════════════════════════════
    //  通知渠道初始化
    // ═══════════════════════════════════════

    fun ensureChannel(ctx: Context) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val manager = ctx.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            if (manager.getNotificationChannel(CHANNEL_ID) == null) {
                val channel = NotificationChannel(
                    CHANNEL_ID, CHANNEL_NAME, NotificationManager.IMPORTANCE_HIGH
                ).apply {
                    description = "做T信号、建仓信号等交易通知"
                    enableVibration(true)
                }
                manager.createNotificationChannel(channel)
            }
        }
    }

    // ═══════════════════════════════════════
    //  发送通知（统一入口）
    // ═══════════════════════════════════════

    /**
     * 发送交易信号通知
     * @param ctx Context
     * @param title 通知标题（如 "做T买入信号"）
     * @param body 通知内容
     * @param tag 信号标签（用于去重，如 "T_BUY_000650_20240804"）
     * @param kind 通知来源分类（做T/AutoQuant/PC推送…，进通知中心后按此分类显示）
     */
    suspend fun send(ctx: Context, title: String, body: String, tag: String = "", kind: String = KIND_NOTICE) {
        val appCtx = ctx.applicationContext
        // 2026-10-12：始终落库通知中心（与系统通知开关无关，否则关闭系统通知后历史全空）
        val rowId = record(appCtx, title, body, tag, kind)
        // 1. Android 系统通知
        if (isSystemEnabled(appCtx)) {
            sendSystemNotification(appCtx, title, body, tag, kind, rowId)
        }
        // 2. 微信推送
        if (isWechatEnabled(appCtx)) {
            val scKey = getServerChanKey(appCtx)
            if (scKey.isNotBlank()) {
                sendServerChan(scKey, title, body)
            }
            val ppToken = getPushPlusToken(appCtx)
            if (ppToken.isNotBlank() && isPushPlusEnabled(appCtx)) {
                sendPushPlus(ppToken, title, body)
            }
        }
    }

    /**
     * 仅发送 Android 系统通知（不触发微信/pushplus 渠道）。
     * 供盘中自动选股等纯通知栏场景使用，避免骚扰微信推送。
     */
    suspend fun sendSystemOnly(
        ctx: Context,
        title: String,
        body: String,
        tag: String = "",
        kind: String = KIND_NOTICE
    ) {
        val appCtx = ctx.applicationContext
        val rowId = record(appCtx, title, body, tag, kind)
        if (isSystemEnabled(appCtx)) {
            sendSystemNotification(appCtx, title, body, tag, kind, rowId)
        }
    }

    /**
     * 批量发送做T信号通知
     */
    suspend fun sendTTradeSignals(
        ctx: Context,
        signals: List<com.chin.stockanalysis.strategy.trade.TTradeSignal>,
        periodType: String
    ) {
        if (signals.isEmpty()) return
        val appCtx = ctx.applicationContext
        val periodLabel = when (periodType) {
            "ShortTermQuant" -> "短线"
            "MidTermQuant" -> "中线"
            "LongTermQuant" -> "长线"
            "RealPosition" -> "真实持仓"
            else -> periodType
        }

        // 逐条发送系统通知
        for ((idx, signal) in signals.withIndex()) {
            val title = "${signal.signalType.label} — ${signal.stockName}(${signal.stockCode.takeLast(6)})"
            // 2026-09-26 用户需求：正文由 TTradeNotifyCard 组装成「富卡片」——
            // 除原有的价格/数量/区间/原因外，补齐 股票名称+代码 / 趋势图 / RSI/SAR/MACD/OBV /
            // VOL(量比·成交额) / 主力成本(20日VWAP) / 主力净流入 / 机构股 / 所属ETF，
            // 口径与「盘中选股推送表」一致（见 TTradeNotifyCard 注释表格）。
            val body = com.chin.stockanalysis.strategy.trade.TTradeNotifyCard
                .build(appCtx, signal, periodLabel)
            val tag = "T_${signal.signalType.name}_${signal.stockCode}_${System.currentTimeMillis()}"
            send(appCtx, title, body.trim(), tag, KIND_T_TRADE)
            // 系统通知限流：避免短时间内大量推送
            if (idx > 0 && idx % 3 == 0) {
                kotlinx.coroutines.delay(1000)
            }
        }
    }

    // ═══════════════════════════════════════
    //  Android 系统通知
    // ═══════════════════════════════════════

    /**
     * 落库（通知中心历史）。失败绝不阻断通知本身。
     * @return 新记录 id；落库失败返回 -1
     */
    private suspend fun record(ctx: Context, title: String, body: String, tag: String, kind: String): Long =
        withContext(Dispatchers.IO) {
            try {
                com.chin.stockanalysis.stock.database.StockDatabase.getInstance(ctx)
                    .notifDao()
                    .insert(NotifEntity(title = title, content = body, tag = tag, kind = kind))
            } catch (e: Exception) {
                Log.w(TAG, "通知落库失败(不影响发送): ${e.message}")
                -1L
            }
        }

    private suspend fun sendSystemNotification(
        ctx: Context,
        title: String,
        body: String,
        tag: String,
        kind: String = KIND_NOTICE,
        rowId: Long = -1L
    ) {
        try {
            ensureChannel(ctx)

            // 检查通知权限（Android 13+）
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                if (ContextCompat.checkSelfPermission(ctx, android.Manifest.permission.POST_NOTIFICATIONS)
                    != PackageManager.PERMISSION_GRANTED) {
                    Log.w(TAG, "无通知权限，跳过系统通知")
                    return
                }
            }

            // 点击通知后的跳转目标（统一用 TaskStackBuilder 补 MainActivity 根，
            // 保证从通知栏冷启也能「立即进入对应页面」，且返回键回到 App 主界面）：
            // - 做T信号(KIND_T_TRADE)：独立结果界面 TradeResultActivity
            // - 其它信息类：独立详情界面 PushDetailActivity（直接展示全文，不进主界面）
            // - 建仓信号(KIND_SIGNAL)：回到主界面并切到对应工作台 tab
            val target = if (kind == KIND_T_TRADE) {
                Intent(ctx, com.chin.stockanalysis.strategy.trade.TradeResultActivity::class.java).apply {
                    putExtra(com.chin.stockanalysis.strategy.trade.TradeResultActivity.EXTRA_USECASE, "signal_ttrade")
                }
            } else if (kind != KIND_SIGNAL) {
                Intent(ctx, PushDetailActivity::class.java).apply {
                    putExtra(PushDetailActivity.EXTRA_TITLE, title)
                    putExtra(PushDetailActivity.EXTRA_BODY, body)
                }
            } else {
                Intent(ctx, com.chin.stockanalysis.ui.MainActivity::class.java).apply {
                    putExtra(com.chin.stockanalysis.ui.MainActivity.EXTRA_TRADE_MODE, kindToMode(kind))
                }
            }

            val pendingIntent = if (kind == KIND_SIGNAL) {
                PendingIntent.getActivity(
                    ctx, rowId.toInt(), target,
                    PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
                )
            } else {
                val stackBuilder = androidx.core.app.TaskStackBuilder.create(ctx)
                stackBuilder.addNextIntent(Intent(ctx, com.chin.stockanalysis.ui.MainActivity::class.java).apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                })
                stackBuilder.addNextIntent(target)
                stackBuilder.getPendingIntent(
                    rowId.toInt(),
                    PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
                )
            }

            val notification = NotificationCompat.Builder(ctx, CHANNEL_ID)
                .setSmallIcon(android.R.drawable.ic_dialog_info)
                .setContentTitle(title)
                .setContentText(body.lines().firstOrNull() ?: "")
                .setStyle(NotificationCompat.BigTextStyle().bigText(body))
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setContentIntent(pendingIntent)
                .setAutoCancel(true)
                .build()

            NotificationManagerCompat.from(ctx).notify(
                tag.ifBlank { title },
                NOTIFICATION_ID_BASE + (rowId % 100000).toInt(),
                notification
            )
            Log.i(TAG, "系统通知已发送: $title")
        } catch (e: Exception) {
            Log.w(TAG, "系统通知发送失败: ${e.message}")
        }
    }

    // ═══════════════════════════════════════
    //  ServerChan 微信推送
    // ═══════════════════════════════════════

    /**
     * ServerChan 推送（https://sctapi.ftqq.com/）
     *
     * 用户在 https://sct.ftqq.com 注册获取 SendKey，
     * 关注「ServerChan」公众号即可收到微信推送。
     */
    private suspend fun sendServerChan(sendKey: String, title: String, body: String): Boolean = withContext(Dispatchers.IO) {
        try {
            val url = URL("${DataConfig.notifyServerchanUrl}/$sendKey.send")
            val conn = url.openConnection() as HttpURLConnection
            conn.requestMethod = "POST"
            conn.doOutput = true
            conn.connectTimeout = 10_000
            conn.readTimeout = 10_000

            val params = "title=${URLEncoder.encode(title.take(100), "UTF-8")}" +
                    "&desp=${URLEncoder.encode(body.take(2000), "UTF-8")}"
            conn.outputStream.use { os ->
                os.write(params.toByteArray(Charsets.UTF_8))
            }

            val code = conn.responseCode
            val resp = conn.inputStream.bufferedReader().readText()
            conn.disconnect()

            if (code == 200 && resp.contains("\"code\":0")) {
                Log.i(TAG, "ServerChan 推送成功: $title")
                true
            } else {
                Log.w(TAG, "ServerChan 推送失败: $code $resp")
                false
            }
        } catch (e: Exception) {
            Log.w(TAG, "ServerChan 推送异常: ${e.message}")
            false
        }
    }

    /** 测试 ServerChan 推送（不依赖微信总开关，便于校验 SendKey）。返回是否发送成功。 */
    suspend fun testServerChan(ctx: Context): Boolean {
        val key = getServerChanKey(ctx.applicationContext)
        if (key.isBlank()) return false
        return sendServerChan(key, "✅ 测试推送", "ServerChan 微信推送配置成功（${System.currentTimeMillis()}）")
    }

    // ═══════════════════════════════════════
    //  PushPlus 微信推送（备选）
    // ═══════════════════════════════════════

    /**
     * PushPlus 推送（https://www.pushplus.plus/）
     *
     * 用户在 PushPlus 注册获取 Token，
     * 关注「pushplus推送助手」公众号即可收到微信推送。
     */
    private suspend fun sendPushPlus(token: String, title: String, body: String): Boolean = withContext(Dispatchers.IO) {
        try {
            val url = URL(DataConfig.notifyPushplusUrl)
            val conn = url.openConnection() as HttpURLConnection
            conn.requestMethod = "POST"
            conn.doOutput = true
            conn.setRequestProperty("Content-Type", "application/json")
            conn.connectTimeout = 10_000
            conn.readTimeout = 10_000

            val json = """{"token":"$token","title":"${title.take(100).replace("\"", "\\\"")}","content":"${body.take(2000).replace("\"", "\\\"").replace("\n", "\\n")}","template":"txt"}"""
            conn.outputStream.use { os ->
                os.write(json.toByteArray(Charsets.UTF_8))
            }

            val code = conn.responseCode
            val resp = conn.inputStream.bufferedReader().readText()
            conn.disconnect()

            if (code == 200 && resp.contains("\"code\":200")) {
                Log.i(TAG, "PushPlus 推送成功: $title")
                true
            } else {
                Log.w(TAG, "PushPlus 推送失败: $code $resp")
                false
            }
        } catch (e: Exception) {
            Log.w(TAG, "PushPlus 推送异常: ${e.message}")
            false
        }
    }

    /** 测试 PushPlus 推送（需先开启 PushPlus 开关并填 Token）。返回是否发送成功。 */
    suspend fun testPushPlus(ctx: Context): Boolean {
        val appCtx = ctx.applicationContext
        if (!isPushPlusEnabled(appCtx)) return false
        val token = getPushPlusToken(appCtx)
        if (token.isBlank()) return false
        return sendPushPlus(token, "✅ 测试推送", "PushPlus 微信推送配置成功（${System.currentTimeMillis()}）")
    }

    /**
     * 推送回溯/拟合报告到微信
     * 自动截取前 2000 字符（ServerChan 限制）
     */
    suspend fun sendBacktestReport(ctx: Context, reportTitle: String, reportContent: String) {
        val title = "📊 $reportTitle"
        // ServerChan body 限制 2000 字符
        val body = if (reportContent.length > 1900) {
            reportContent.take(1900) + "\n\n... (报告过长已截断)"
        } else reportContent

        send(ctx, title, body, "backtest_${System.currentTimeMillis()}", KIND_REVIEW)
    }

    /**
     * 推送建仓信号到微信
     */
    suspend fun sendBuildPositionSignal(
        ctx: Context,
        periodLabel: String,
        stockCode: String,
        stockName: String,
        price: Double,
        passCount: Int,
        reason: String
    ) {
        val title = "🔔 $periodLabel 建仓信号: $stockName"
        val body = buildString {
            appendLine("股票: $stockName($stockCode)")
            appendLine("价格: $price")
            appendLine("严选通过: $passCount/7")
            appendLine("原因: $reason")
        }
        send(ctx, title, body, "build_${stockCode}_${System.currentTimeMillis()}", KIND_SIGNAL)
    }
}
