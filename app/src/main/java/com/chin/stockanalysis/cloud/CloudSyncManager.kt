package com.chin.stockanalysis.cloud

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.config.DataConfig
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.trade.RealPositionEntity
import com.chin.stockanalysis.strategy.trade.HoldMode
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Response
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.isActive

/**
 * ## 手机端 → 腾讯云 COS 数据闭环
 *
 * 三阶段闭环：
 * 1. **手机上传**：打包数据库关键表（订单/做T/回溯/每日Pipeline/拟合参数）为 ZIP，签名直传 COS
 * 2. **PC 下载回溯**：`smalltools/cloud_download.py` 下载后本地回溯对比、拟合
 * 3. **参数回流**：PC 拟合出新参数后上传 `backtest_params.json`，手机下载并导入立即生效
 *
 * 配置（app_config.json 的 cloud_sync 区块）：
 * ```
 * "cloud_sync": {
 *   "enabled": false,
 *   "bucket": "your-bucket-1250000000",
 *   "region": "ap-guangzhou",
 *   "secret_id": "",
 *   "secret_key": "",
 *   "prefix": "stockanalysis/phone",
 *   "params_key": "stockanalysis/params/backtest_params.json"
 * }
 * ```
 *
 * bucket 建议「公有读私有写」：手机签名直传，参数文件手机可匿名下载。
 */
class CloudSyncManager(private val context: Context) {

    private val db by lazy { StockDatabase.getInstance(context) }
    private val client = OkHttpClient.Builder()
        .connectTimeout(30, java.util.concurrent.TimeUnit.SECONDS)
        .readTimeout(60, java.util.concurrent.TimeUnit.SECONDS)
        .writeTimeout(60, java.util.concurrent.TimeUnit.SECONDS)
        .build()

    private val gson = com.google.gson.Gson()

    data class CloudConfig(
        val enabled: Boolean,
        val bucket: String,
        val region: String,
        val secretId: String,
        val secretKey: String,
        val prefix: String,
        val paramsKey: String,
        val dbKey: String,
        val candidatesKey: String,
        val focusKey: String,
        val quantKey: String,
        val sectorFlowKey: String,
        val downStreakKey: String,
        /** 2026-10-27 高股息扫描结果（PC `_dividend_watch.py --upload`，供「股息」页渲染） */
        val dividendKey: String,
        /** 2026-10-27 APK 自算高股息结果上行（「股息 → ☁ 云同步」上传给 PC） */
        val dividendApkKey: String,
        /** 2026-10-28 持仓分红操盘卡（PC `_dividend_hold.py --upload`） */
        val dividendHoldKey: String,
        /** 2026-10-31 事件拦截规则表（PC `_placement_gate.py --upload`，供 PlacementGate 拦定增/减持/问询/立案） */
        val placementKey: String,
        /** 2026-11-05 📡 雷达 TOP10（PC `_ambush_rank.py --save --upload`，供雷达页「📡雷达TOP10」展示） */
        val ambushTop5Key: String,
        /** 2026-11-06 PC 推送结构化表（选股/做T），远程下载后自动出表格+图表 */
        val pushKey: String = "stockanalysis/quant/push_latest.json",
        /** 2026-11-07 APK 后台自动选股即时上行，PC 每轮同步进 APK精选台账 */
        val apkPicksKey: String = "stockanalysis/quant/apk_picks_latest.json",
        /** 2026-11-08 板块资金流强度快照（PC `_sector_flow_strength.py --upload`），供 SectorFlowStore */
        val sectorFlowStrengthKey: String = "stockanalysis/quant/sector_flow_strength.json",
        /** 2026-11-08 个股级板块位置映射（同脚本 --export），供 BoardPosGate 的 coef/标记 */
        val boardPosKey: String = "stockanalysis/quant/board_pos_map.json",
        /** 2026-11-19 用户备选池新增即时上行，PC 每轮同步进 data/watchlist.json */
        val watchlistKey: String = "stockanalysis/quant/watchlist_latest.json",
        /** 2026-12-14 康波周期定位（PC `smalltools/macro/kondratieff.py --upload`）；
         *  用户口径：**不每日推送，点「康波周期」按需下载** */
        val kondratieffKey: String = "stockanalysis/quant/kondratieff.json"
    )

    /** 读取 cloud_sync 配置 */
    fun loadConfig(): CloudConfig = CloudConfig(
        enabled = DataConfig.get("cloud_sync.enabled", "false").toBoolean(),
        bucket = DataConfig.get("cloud_sync.bucket"),
        region = DataConfig.get("cloud_sync.region", "ap-guangzhou"),
        secretId = DataConfig.get("cloud_sync.secret_id"),
        secretKey = DataConfig.get("cloud_sync.secret_key"),
        prefix = DataConfig.get("cloud_sync.prefix", "stockanalysis/phone"),
        paramsKey = DataConfig.get("cloud_sync.params_key", "stockanalysis/params/backtest_params.json"),
        dbKey = DataConfig.get("cloud_sync.db_key", "stockanalysis/db/kline_store.db"),
        candidatesKey = DataConfig.get("cloud_sync.candidates_key", "stockanalysis/quant/candidates.json"),
        focusKey = DataConfig.get("cloud_sync.focus_key", "stockanalysis/focus/user_focus_sectors.json"),
        quantKey = DataConfig.get("cloud_sync.quant_key", "stockanalysis/quant/quant_holdings.json"),
        sectorFlowKey = DataConfig.get("cloud_sync.sector_flow_key", "stockanalysis/quant/sector_flow_daily.json"),
        downStreakKey = DataConfig.get("cloud_sync.down_streak_key", "stockanalysis/quant/down_streak_picks.json"),
        dividendKey = DataConfig.get("cloud_sync.dividend_key", "stockanalysis/quant/dividend_watch.json"),
        dividendApkKey = DataConfig.get(
            "cloud_sync.dividend_apk_key", "stockanalysis/quant/dividend_apk.json"
        ),
        dividendHoldKey = DataConfig.get(
            "cloud_sync.dividend_hold_key", "stockanalysis/quant/dividend_hold.json"
        ),
        placementKey = DataConfig.get(
            "cloud_sync.placement_key", "stockanalysis/quant/placement_plan.json"
        ),
        // 2026-11-05：📡 雷达 TOP10（PC smalltools/_ambush_rank.py --save --upload）
        ambushTop5Key = DataConfig.get(
            "cloud_sync.ambush_top5_key", "stockanalysis/quant/ambush_top5.json"
        ),
        pushKey = DataConfig.get(
            "cloud_sync.push_key", "stockanalysis/quant/push_latest.json"
        ),
        apkPicksKey = DataConfig.get(
            "cloud_sync.apk_picks_key", "stockanalysis/quant/apk_picks_latest.json"
        ),
        // 2026-11-08：板块位置闸的两个数据包（PC smalltools/_sector_flow_strength.py --upload）
        sectorFlowStrengthKey = DataConfig.get(
            "cloud_sync.sector_flow_strength_key",
            "stockanalysis/quant/sector_flow_strength.json"
        ),
        boardPosKey = DataConfig.get(
            "cloud_sync.board_pos_key", "stockanalysis/quant/board_pos_map.json"
        ),
        watchlistKey = DataConfig.get(
            "cloud_sync.watchlist_key", "stockanalysis/quant/watchlist_latest.json"
        ),
        /** 2026-12-14 康波周期（PC `smalltools/macro/kondratieff.py --upload`）→ 康波页「按需下载」 */
        kondratieffKey = DataConfig.get(
            "cloud_sync.kondratieff_key", "stockanalysis/quant/kondratieff.json"
        )
    )

    fun isConfigured(cfg: CloudConfig): Boolean =
        cfg.bucket.isNotBlank() && cfg.region.isNotBlank() && cfg.secretId.isNotBlank() && cfg.secretKey.isNotBlank()

    /**
     * 持仓编辑保存后自动 force 上传（2026-09-18 用户需求）：
     * PC 盘中守护每轮推送前会探测 COS 最新 phone 包（smalltools/cloud_download.py
     * 的 sync_holdings_if_changed），改仓后自动上传 → ≤10 分钟内被 PC 感知、
     * 先同步再分析。静默后台执行 + 60 秒节流（连续编辑只传最后的包）；
     * 云同步未配置直接跳过、失败仅 Log 留痕不打扰 UI（手动「立即上传」兜底）。
     */
    fun autoSyncAfterHoldingsEdit() {
        try {
            val cfg = loadConfig()
            if (!isConfigured(cfg)) return
            val now = System.currentTimeMillis()
            synchronized(autoSyncLock) {
                if (now - lastAutoSyncAt < 60_000L) return
            }
            // 2026-11-18 审查修：旧版发请求前就更新 lastAutoSyncAt，失败不回滚 →
            // 弱网失败后 60s 内再编辑被节流跳过，持仓改动永不上传。改为只在成功后更新时间戳。
            CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
                try {
                    val r = uploadData(cfg, force = true) { }
                    if (r.isSuccess) {
                        synchronized(autoSyncLock) { lastAutoSyncAt = System.currentTimeMillis() }
                        Log.i(TAG, "☁️ 持仓编辑自动上传成功: ${r.getOrDefault("")}")
                    } else {
                        Log.w(TAG, "☁️ 持仓编辑自动上传失败(未更新时间戳，可重试): ${r.exceptionOrNull()?.message}")
                    }
                } catch (e: Exception) {
                    Log.w(TAG, "☁️ 持仓编辑自动上传异常(忽略): ${e.message}")
                }
            }
        } catch (e: Exception) {
            Log.w(TAG, "☁️ 持仓编辑自动上传触发失败(忽略): ${e.message}")
        }
    }

    // ═══════════════════════════════════════════════════════════
    // 1. 上传：打包数据 → ZIP → COS PUT
    // ═══════════════════════════════════════════════════════════

    /** 打包当日数据库关键表为 ZIP 字节（内部为 data.json，附当日日志 log_yyyyMMdd.txt）。 */
    suspend fun buildDataPackage(today: String = todayDate()): ByteArray = withContext(Dispatchers.IO) {
        val root = JSONObject()
        root.put("meta", JSONObject().apply {
            put("export_time", nowTimestamp())
            put("app_version", appVersionName())
            put("device", android.os.Build.MODEL)
            put("data_scope", "today:$today")
        })

        // ★ 2026-10-28 用户口径：上传包收窄为「值得和 PC 端做差异对比」的表（高股息自算走
        //   uploadDividendApk 单独上行，不塞进 zip）。判定标准：PC 侧真有消费方、且能与
        //   PC 选股/高股息操盘对比。
        // ★ 2026-11-03 修：做T推荐（t_trade_recommendations）当时被误判为「PC 无消费方」而移除，
        //   但 PC `smalltools/_apk_picks.py` 的 TABLES 一直依赖它归档做T推荐台账（t_recs.jsonl），
        //   `cloud_download.TABLE_KEYS` 也列了它 → 移除后做T推荐台账断更。补回。
        root.put("strategy_trade_orders", queryOrders(today))          // APK 选股 → 对比 PC 选股
        root.put("t_trade_records", queryTTrades(today))               // 做T买卖点 → 对比做T效果
        root.put("t_trade_recommendations", queryTTradeRecommendations(today)) // 做T推荐 → _apk_picks 台账
        root.put("strategy_trade_backtests", queryBacktests(today))    // 回测 → 对比参数优劣
        root.put("ai_selected_stock", queryAiSelectedStock())          // AI 精选 → 对比 PC 精华池
        root.put("real_positions", queryRealPositions())               // 实仓持仓（必备）
        root.put("holding_accounts", queryHoldingAccounts())  // 2026-11-06：账户清单+删除墓碑
        root.put("stock_live", queryStockLive())             // 2026-12-21：逐票实盘/模拟标记（默认模拟）
        // 2026-11-18 审查修 P0：queryUserWatchlist() 早已定义但从未接入 ZIP →
        // PC cloud_download.TABLE_KEYS 有 user_watchlist 却永远收到空 → PC 自选页恒空。
        root.put("user_watchlist", queryUserWatchlist())               // 自选池 → PC 镜像

        // ZIP 压缩
        val baos = ByteArrayOutputStream()
        ZipOutputStream(baos).use { zip ->
            zip.putNextEntry(ZipEntry("data.json"))
            zip.write(root.toString(2).toByteArray(Charsets.UTF_8))
            zip.closeEntry()
            // 附加当日 logcat 日志（存在才打包）
            val todayLog = com.chin.stockanalysis.util.FileLogger.readTodayLog()
            if (todayLog.isNotBlank()) {
                zip.putNextEntry(ZipEntry("log_${today.replace("-", "")}.txt"))
                zip.write(todayLog.toByteArray(Charsets.UTF_8))
                zip.closeEntry()
            }
        }
        baos.toByteArray()
    }

    /** 上次成功上传的日期（yyyy-MM-dd），未上传过返回 null。 */
    fun lastUploadDate(): String? =
        context.getSharedPreferences("cloud_sync", Context.MODE_PRIVATE)
            .getString("last_upload_date", null)

    /** 上传当日数据包到 COS，返回 COS 对象路径。同日已上传时跳过（force=true 强制重传）。 */
    suspend fun uploadData(cfg: CloudConfig, force: Boolean = false, onStatus: (String) -> Unit = {}): Result<String> =
        withContext(Dispatchers.IO) {
            if (!isConfigured(cfg)) return@withContext Result.failure(IllegalStateException("云同步未配置（bucket/密钥缺失）"))

            val today = todayDate()
            val prefs = context.getSharedPreferences("cloud_sync", Context.MODE_PRIVATE)
            val lastUpload = prefs.getString("last_upload_date", null)
            if (!force && lastUpload == today) {
                onStatus("今日数据已上传过（$today），已跳过")
                return@withContext Result.success("今日数据已上传过，已跳过重复上传（$today）")
            }

            onStatus("正在打包今日数据…")
            val zipBytes = buildDataPackage(today)
            val filename = "phone_${timestampCompact()}.zip"
            val key = "${cfg.prefix.trim('/')}/$filename"

            onStatus("正在上传 $filename …")
            try {
                val url = "https://${cfg.bucket}.cos.${cfg.region}.myqcloud.com/$key"
                val host = "${cfg.bucket}.cos.${cfg.region}.myqcloud.com"
                val now = System.currentTimeMillis() / 1000
                val end = now + 600

                val headers = mapOf(
                    "host" to host,
                    "content-type" to "application/zip"
                )
                val auth = CosSigner.sign(
                    secretId = cfg.secretId,
                    secretKey = cfg.secretKey,
                    method = "put",
                    uriPathname = "/$key",
                    httpParameters = emptyMap(),
                    httpHeaders = headers,
                    startTime = now,
                    endTime = end
                )

                val body: RequestBody = zipBytes.toRequestBody("application/zip".toMediaType())
                val request = Request.Builder()
                    .url(url)
                    .put(body)
                    .header("Authorization", auth)
                    .header("Content-Type", "application/zip")
                    .build()

                client.newCall(request).execute().use { resp ->
                    if (resp.isSuccessful) {
                        prefs.edit().putString("last_upload_date", today).apply()
                        onStatus("上传成功 ✓ $filename")
                        Result.success(key)
                    } else {
                        val err = resp.body?.string() ?: resp.code.toString()
                        onStatus("上传失败: HTTP ${resp.code}")
                        Result.failure(RuntimeException("COS 上传失败 HTTP ${resp.code}: $err"))
                    }
                }
            } catch (e: Exception) {
                onStatus("上传失败: ${e.message}")
                Result.failure(e)
            }
        }

    // ═══════════════════════════════════════════════════════════
    // 1b. 用户关注板块同步：采集 → user_focus_sectors.json → COS PUT
    // ═══════════════════════════════════════════════════════════

    /**
     * 采集用户「重点关注板块」并上传到 COS（focus_key），供 PC 侧三段推送
     * 「📌 用户重点关注板块·ETF重仓低吸观察」使用。
     * 不做按日去重：用户随时可能增删关注，每次上传均同步最新状态。
     *
     * @return COS 对象路径（失败返回 failure）
     */
    suspend fun uploadFocusSectors(cfg: CloudConfig, onStatus: (String) -> Unit = {}): Result<String> =
        withContext(Dispatchers.IO) {
            if (!isConfigured(cfg)) return@withContext Result.failure(IllegalStateException("云同步未配置（bucket/密钥缺失）"))
            if (cfg.focusKey.isBlank()) {
                return@withContext Result.failure(IllegalStateException("focus_key 未配置"))
            }

            onStatus("正在采集用户关注板块…")
            val root = try {
                FocusSectorsExporter(context).buildJson()
            } catch (e: Exception) {
                Log.e(TAG, "采集关注板块失败: ${e.message}", e)
                return@withContext Result.failure(e)
            }
            val sectors = root.optJSONArray("sectors")?.length() ?: 0
            val stocks = root.optJSONArray("stocks")?.length() ?: 0
            val bodyBytes = root.toString(2).toByteArray(Charsets.UTF_8)

            onStatus("正在上传关注板块（sectors=$sectors, stocks=$stocks）…")
            try {
                val url = "https://${cfg.bucket}.cos.${cfg.region}.myqcloud.com/${cfg.focusKey}"
                val host = "${cfg.bucket}.cos.${cfg.region}.myqcloud.com"
                val now = System.currentTimeMillis() / 1000
                val end = now + 600
                val headers = mapOf(
                    "host" to host,
                    "content-type" to "application/json"
                )
                val auth = CosSigner.sign(
                    secretId = cfg.secretId,
                    secretKey = cfg.secretKey,
                    method = "put",
                    uriPathname = "/${cfg.focusKey}",
                    httpParameters = emptyMap(),
                    httpHeaders = headers,
                    startTime = now,
                    endTime = end
                )
                val body: RequestBody = bodyBytes.toRequestBody("application/json".toMediaType())
                val request = Request.Builder()
                    .url(url)
                    .put(body)
                    .header("Authorization", auth)
                    .header("Content-Type", "application/json")
                    .build()
                client.newCall(request).execute().use { resp ->
                    if (resp.isSuccessful) {
                        onStatus("关注板块上传成功 ✓ ${cfg.focusKey}")
                        Result.success(cfg.focusKey)
                    } else {
                        val err = resp.body?.string() ?: resp.code.toString()
                        onStatus("关注板块上传失败: HTTP ${resp.code}")
                        Result.failure(RuntimeException("COS 上传失败 HTTP ${resp.code}: ${err.take(300)}"))
                    }
                }
            } catch (e: Exception) {
                onStatus("关注板块上传失败: ${e.message}")
                Result.failure(e)
            }
        }

    // ═══════════════════════════════════════════════════════════
    // 2. 参数回流：下载 backtest_params.json 并导入
    // ═══════════════════════════════════════════════════════════

    /** 从 COS 下载参数文件并导入 App（返回导入消息）。 */
    suspend fun downloadParams(cfg: CloudConfig, onStatus: (String) -> Unit = {}): Result<String> =
        withContext(Dispatchers.IO) {
            if (cfg.bucket.isBlank() || cfg.paramsKey.isBlank()) {
                return@withContext Result.failure(IllegalStateException("参数回流未配置（bucket/params_key 缺失）"))
            }
            onStatus("正在下载最新参数…")
            try {
                val url = "https://${cfg.bucket}.cos.${cfg.region}.myqcloud.com/${cfg.paramsKey}"
                val host = "${cfg.bucket}.cos.${cfg.region}.myqcloud.com"
                val now = System.currentTimeMillis() / 1000
                val end = now + 600
                val auth = CosSigner.sign(
                    secretId = cfg.secretId,
                    secretKey = cfg.secretKey,
                    method = "get",
                    uriPathname = "/${cfg.paramsKey}",
                    httpParameters = emptyMap(),
                    httpHeaders = mapOf("host" to host),
                    startTime = now,
                    endTime = end
                )
                val request = Request.Builder()
                    .url(url)
                    .get()
                    .header("Authorization", auth)
                    .header("Host", host)
                    .build()
                client.newCall(request).execute().use { resp ->
                    if (!resp.isSuccessful) {
                        onStatus("参数下载失败: HTTP ${resp.code}")
                        return@withContext Result.failure(RuntimeException("下载参数失败 HTTP ${resp.code}"))
                    }
                    val jsonText = resp.body?.string() ?: ""
                    if (jsonText.isBlank()) {
                        onStatus("参数文件为空")
                        return@withContext Result.failure(RuntimeException("参数文件为空"))
                    }
                    // 落盘供回溯导入
                    val file = java.io.File(context.filesDir, "cloud_backtest_params.json")
                    file.writeText(jsonText)

                    // 通过 BacktestParamsLoader 导入立即生效
                    val result = com.chin.stockanalysis.strategy.backtest.BacktestParamsLoader.importParams(context, jsonText)
                    if (result == null) {
                        onStatus("参数导入成功 ✓")
                        // 只展示参数名/生成时间(如 v7(2026-09-04 22:10 拟合))或文件名，不显示完整 COS 路径
                        val dispName = parseParamsDisplayName(jsonText, cfg.paramsKey)
                        Result.success("参数导入成功: $dispName")
                    } else {
                        onStatus("参数导入失败: $result")
                        Result.failure(RuntimeException("参数导入失败: $result"))
                    }
                }
            } catch (e: Exception) {
                onStatus("参数下载失败: ${e.message}")
                Result.failure(e)
            }
        }

    /** 从参数 JSON 提取展示名（meta.name 优先，其次 v<version>(<generated> 生成)，兜底文件名），
     *  避免在提示中显示完整 COS 路径而看不清参数文件名/生成时间。 */
    private fun parseParamsDisplayName(jsonText: String, fallbackKey: String): String {
        val fallback = fallbackKey.substringAfterLast('/')
        return try {
            val j = JSONObject(jsonText)
            j.optJSONObject("meta")?.optString("name")?.trim()?.takeIf { it.isNotBlank() }?.let { return it }
            val v = j.optString("version").trim()
            val g = j.optString("generated").trim()
            when {
                v.isNotBlank() && v != "-" && g.isNotBlank() -> "v$v（$g 生成）"
                v.isNotBlank() && v != "-" -> "v$v"
                g.isNotBlank() -> "（$g 生成）"
                else -> fallback
            }
        } catch (e: Exception) {
            fallback
        }
    }

    // ═══════════════════════════════════════════════════════════
    // 3. 行情库同步：下载 PC 端上传的市场库，导入 Room daily_snapshot
    // ═══════════════════════════════════════════════════════════

    /**
     * 2026-11-15：从「命名 push」固定目录导入行情库（USB 直连 push，免 COS 大流量）。
     * 目录无文件返回 failure，调用方据此回落到 downloadMarketDb。
     */
    suspend fun importMarketDbFromPush(onStatus: (String) -> Unit = {}): Result<String> =
        withContext(Dispatchers.IO) {
            val src = java.io.File(pushDir(), PUSH_DB_NAME)
            if (!src.exists() || src.length() < 4096L)
                return@withContext Result.failure(IllegalStateException("push 目录无行情库：${src.absolutePath}"))
            try {
                onStatus("从电脑 push 导入行情库（${src.length() / 1048576} MB）…")
                val msg = importMarketDb(src)
                Result.success("$msg（来源 USB push）")
            } catch (e: Exception) {
                Result.failure(RuntimeException("push 行情库导入失败：${e.message}"))
            }
        }

    /**
     * 下载市场库文件并导入本地。
     * 2026-11-08：PC 侧两个上传脚本历史上分别用 `market_data.db` / `kline_store.db`，
     * 只按 cfg.dbKey 取一个必然 404（用户报「行情库无法下载」）。主 key 未命中自动回退备用 key。
     */
    suspend fun downloadMarketDb(cfg: CloudConfig, onStatus: (String) -> Unit = {}): Result<String> =
        withContext(Dispatchers.IO) {
            if (cfg.bucket.isBlank() || cfg.dbKey.isBlank()) {
                return@withContext Result.failure(IllegalStateException("行情库同步未配置（bucket/db_key 缺失）"))
            }
            val primary = cfg.dbKey.lstripSlash()
            val alt = if (primary.contains("market_data.db"))
                "stockanalysis/db/kline_store.db" else "stockanalysis/db/market_data.db"
            val r1 = downloadDbByKey(cfg, primary, onStatus)
            if (r1.isSuccess) return@withContext r1
            onStatus("主 key 未命中，改用备用 key…")
            val r2 = downloadDbByKey(cfg, alt, onStatus)
            if (r2.isSuccess) return@withContext r2
            Result.failure(RuntimeException(
                "行情库下载失败（已尝试 $primary 与 $alt）：${r2.exceptionOrNull()?.message}"))
        }

    private suspend fun downloadDbByKey(
        cfg: CloudConfig, key: String, onStatus: (String) -> Unit
    ): Result<String> = withContext(Dispatchers.IO) {
        onStatus("正在下载行情库（$key）…")
        try {
            val host = "${cfg.bucket}.cos.${cfg.region}.myqcloud.com"
            val now = System.currentTimeMillis() / 1000
            val auth = CosSigner.sign(
                secretId = cfg.secretId,
                secretKey = cfg.secretKey,
                method = "get",
                uriPathname = "/$key",
                httpParameters = emptyMap(),
                httpHeaders = mapOf("host" to host),
                startTime = now,
                endTime = now + 600
            )
            val request = Request.Builder()
                .url("https://$host/$key")
                .get()
                .header("Authorization", auth)
                .header("Host", host)
                .build()
            client.newCall(request).execute().use { resp ->
                if (!resp.isSuccessful) {
                    onStatus("$key 下载失败: HTTP ${resp.code}")
                    return@withContext Result.failure(RuntimeException("下载行情库失败 HTTP ${resp.code}"))
                }
                // 2026-11-08 关键修复：原来 `resp.body.bytes()` 把 130MB+ 的库一次性读进
                // byte[]，Android 上必然 OOM / 下载失败（用户报「行情库无法下载」）。
                // 改成 64KB 缓冲流式写临时文件，写完再原子替换，内存占用恒定。
                val body = resp.body
                    ?: return@withContext Result.failure(RuntimeException("行情库响应体为空"))
                val file = java.io.File(context.filesDir, "kline_store.db")
                val tmp = java.io.File(context.filesDir, "kline_store.db.tmp")
                var written = 0L
                try {
                    body.byteStream().use { input ->
                        java.io.FileOutputStream(tmp).use { out ->
                            val buf = ByteArray(64 * 1024)
                            while (true) {
                                val n = input.read(buf)
                                if (n < 0) break
                                out.write(buf, 0, n)
                                written += n
                            }
                        }
                    }
                } catch (e: Exception) {
                    tmp.delete()
                    return@withContext Result.failure(RuntimeException("行情库写入失败：${e.message}"))
                }
                if (written < 4096) {
                    tmp.delete()
                    return@withContext Result.failure(RuntimeException("行情库文件异常（过小 $written B）"))
                }
                if (file.exists()) file.delete()
                if (!tmp.renameTo(file)) {
                    return@withContext Result.failure(RuntimeException("行情库落盘失败"))
                }
                onStatus("正在导入行情数据（${written / 1048576} MB，可能要几分钟）…")
                val msg = importMarketDb(file)
                onStatus("行情库同步完成 ✓")
                Result.success("$msg（来源 $key）")
            }
        } catch (e: Exception) {
            onStatus("行情库下载失败: ${e.message}")
            Result.failure(e)
        }
    }

    // ═══════════════════════════════════════════════════════════
    // 4. PC 候选清单（2026-11-09 用户需求⑥：candidates.json 通道已整体删除，
    //    PC 主算候选统一走 push_latest.json → PushBundleIngest）
    // ═══════════════════════════════════════════════════════════

    /** 2026-11-06：PC 推送结构化表（选股/做T）→ filesDir/push_latest.json。
       下载完由 DownloadResultView 自动渲染表格 + JsonChartView 图表。 */
    suspend fun downloadPushBundle(cfg: CloudConfig): Result<String> =
        downloadJsonTo(cfg, cfg.pushKey, "push_latest.json", "推送表格")

    /** 2026-12-09：竞价龙头单独下载（PC push_bundle.uploadAuctionLeaders 上传）。 */
    suspend fun downloadAuctionLeaders(cfg: CloudConfig): Result<String> {
        val base = cfg.pushKey.trim().trimEnd('/').substringBeforeLast('/')
        return downloadJsonTo(cfg, "$base/auction_leaders.json", "auction_leaders.json", "竞价龙头")
    }

    suspend fun downloadJsonTo(
        cfg: CloudConfig,
        key: String,
        fileName: String,
        label: String,
        onStatus: (String) -> Unit = {}
    ): Result<String> = withContext(Dispatchers.IO) {
        if (cfg.bucket.isBlank() || key.isBlank()) {
            return@withContext Result.failure(
                IllegalStateException("$label 未配置（bucket/key 缺失）"))
        }
        onStatus("正在下载$label…")
        try {
            val k = key.lstripSlash()
            val host = "${cfg.bucket}.cos.${cfg.region}.myqcloud.com"
            val targetFile = java.io.File(context.filesDir, fileName)
            val etagPrefs = context.getSharedPreferences("cos_etag", Context.MODE_PRIVATE)
            val etagKey = "etag_" + k.replace('/', '_')
            // 2026-12-09 用户反馈「COS 最近很费钱」：本方法每 15s 被后台轮询调一次，
            // 旧实现每次都全量 GET（push_latest 约 1.2MB）→ 一天几 GB 下行流量。
            // 现在先发 **HEAD**（无 body、几乎不计流量费）比对 ETag：
            //   · 未变化 → 直接返回本地已有文件内容（内容签名一致，上层去重照常）
            //   · 变化/无 ETag/HEAD 失败 → 回落全量 GET
            val now = System.currentTimeMillis() / 1000
            val localEtag = etagPrefs.getString(etagKey, null)
            if (localEtag != null && targetFile.isFile && targetFile.length() > 0) {
                val headAuth = CosSigner.sign(
                    secretId = cfg.secretId,
                    secretKey = cfg.secretKey,
                    method = "head",
                    uriPathname = "/$k",
                    httpParameters = emptyMap(),
                    httpHeaders = mapOf("host" to host),
                    startTime = now,
                    endTime = now + 600
                )
                val headReq = Request.Builder()
                    .url("https://$host/$k")
                    .head()
                    .header("Authorization", headAuth)
                    .header("Host", host)
                    .build()
                val remoteEtag = try {
                    client.newCall(headReq).execute().use { hr ->
                        if (hr.isSuccessful) hr.header("ETag") else null
                    }
                } catch (_: Exception) {
                    null
                }
                if (remoteEtag != null && remoteEtag == localEtag) {
                    onStatus("$label 未变化（ETag 命中，跳过下载）")
                    return@withContext Result.success(targetFile.readText())
                }
            }
            val auth = CosSigner.sign(
                secretId = cfg.secretId,
                secretKey = cfg.secretKey,
                method = "get",
                uriPathname = "/$k",
                httpParameters = emptyMap(),
                httpHeaders = mapOf("host" to host),
                startTime = now,
                endTime = now + 600
            )
            val request = Request.Builder()
                .url("https://$host/$k")
                .get()
                .header("Authorization", auth)
                .header("Host", host)
                .build()
            client.newCall(request).execute().use { resp ->
                if (!resp.isSuccessful) {
                    onStatus("$label 下载失败: HTTP ${resp.code}")
                    return@withContext Result.failure(
                        RuntimeException("$label 下载失败 HTTP ${resp.code}"))
                }
                val text = resp.body?.string() ?: ""
                if (text.isBlank()) {
                    return@withContext Result.failure(RuntimeException("$label 为空"))
                }
                // 2026-11-12：配合远程页「暂停/取消」。旧实现 writeText 直接覆盖目标文件，
                // 中断/失败会留下半个 JSON。现改为：落盘前查协程活跃 → 写 .tmp →
                // 成功后原子替换；取消或异常都不破坏已有好文件。
                if (!isActive) {
                    return@withContext Result.failure(RuntimeException("$label 已取消"))
                }
                val target = java.io.File(context.filesDir, fileName)
                val tmp = java.io.File(context.filesDir, "$fileName.tmp")
                try {
                    tmp.writeText(text)
                    if (!isActive) {
                        tmp.delete()
                        return@withContext Result.failure(RuntimeException("$label 已取消"))
                    }
                    if (!tmp.renameTo(target)) {
                        tmp.copyTo(target, overwrite = true)
                        tmp.delete()
                    }
                    if (!target.exists() || target.length() == 0L) {
                        return@withContext Result.failure(RuntimeException("$label 落盘校验失败"))
                    }
                } catch (e: Exception) {
                    tmp.delete()
                    throw e
                }
                // 记住 ETag，下次 HEAD 命中就不再下载全文
                try {
                    resp.header("ETag")?.let { etagPrefs.edit().putString(etagKey, it).apply() }
                } catch (_: Exception) {}
                onStatus("$label 下载成功 ✓")
                Result.success(text)
            }
        } catch (e: Exception) {
            onStatus("$label 下载失败: ${e.message}")
            Result.failure(e)
        }
    }

    /** 板块资金流强度快照 → filesDir/sector_flow_strength.json（SectorFlowStore 读）。 */
    suspend fun downloadSectorFlowStrength(
        cfg: CloudConfig,
        onStatus: (String) -> Unit = {}
    ): Result<String> = downloadJsonTo(
        cfg, cfg.sectorFlowStrengthKey, "sector_flow_strength.json", "板块资金流强度", onStatus
    )

    /** 个股级板块位置映射 → filesDir/board_pos_map.json（BoardPosGate 读）。 */
    suspend fun downloadBoardPosMap(
        cfg: CloudConfig,
        onStatus: (String) -> Unit = {}
    ): Result<String> = downloadJsonTo(
        cfg, cfg.boardPosKey, "board_pos_map.json", "板块位置映射", onStatus
    )


    /** 通用小 JSON 上传（官方 SDK，带 Content-Type: application/json）。 */
    suspend fun uploadJsonTo(
        cfg: CloudConfig,
        key: String,
        jsonText: String,
        label: String,
        onStatus: (String) -> Unit = {}
    ): Result<String> = withContext(Dispatchers.IO) {
        if (!isConfigured(cfg) || key.isBlank()) {
            return@withContext Result.failure(
                IllegalStateException("云端未配置（bucket/密钥/key 缺失）"))
        }
        val c = CosXmlClient.of(cfg)
            ?: return@withContext Result.failure(
                IllegalStateException("COS SDK 不可用（未 init context）"))
        onStatus("正在上传$label…")
        val (ok, code, msg) = c.putText(key.lstripSlash(), jsonText)
        if (ok) {
            onStatus("$label 已上传 ✓")
            Result.success(key)
        } else {
            onStatus("$label 上传失败: $code $msg")
            Result.failure(RuntimeException("$label 上传失败: $code $msg"))
        }
    }

    /** APK 自算的高股息结果上行（PC `_dividend_watch.pull_apk()` 可取）。 */
    suspend fun uploadDividendApk(
        cfg: CloudConfig,
        jsonText: String,
        onStatus: (String) -> Unit = {}
    ): Result<String> =
        uploadJsonTo(cfg, cfg.dividendApkKey, jsonText, "本机股息结果", onStatus)

    /**
     * 2026-11-07：APK 后台自动选股 → 固定键 JSON 上行（不走每日 ZIP / 不依赖 COS SDK 初始化）。
     * PC `cloud_download.sync_apk_picks_latest()` 每轮守护读取后写入 `data/apk_picks/orders.jsonl`。
     */
    suspend fun uploadApkPicksLatest(
        cfg: CloudConfig,
        jsonText: String
    ): Result<String> = withContext(Dispatchers.IO) {
        if (!isConfigured(cfg) || cfg.apkPicksKey.isBlank()) {
            return@withContext Result.failure(IllegalStateException("云端未配置（bucket/密钥/apk_picks_key 缺失）"))
        }
        val key = cfg.apkPicksKey.lstripSlash()
        val host = "${cfg.bucket}.cos.${cfg.region}.myqcloud.com"
        val url = "https://$host/$key"
        val now = System.currentTimeMillis() / 1000
        val headers = mapOf("host" to host, "content-type" to "application/json")
        return@withContext try {
            val auth = CosSigner.sign(
                secretId = cfg.secretId,
                secretKey = cfg.secretKey,
                method = "put",
                uriPathname = "/$key",
                httpParameters = emptyMap(),
                httpHeaders = headers,
                startTime = now,
                endTime = now + 600
            )
            val body: RequestBody = jsonText.toRequestBody("application/json".toMediaType())
            val request = Request.Builder()
                .url(url)
                .put(body)
                .header("Authorization", auth)
                .header("Content-Type", "application/json")
                .build()
            client.newCall(request).execute().use { resp ->
                if (resp.isSuccessful) Result.success(key)
                else Result.failure(RuntimeException(
                    "APK精选上行失败 HTTP ${resp.code}: ${resp.body?.string().orEmpty()}"))
            }
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    /**
     * 2026-11-19：用户备选池新增股票 → 固定键即时上行（不走每日 ZIP）。
     * 与 [uploadApkPicksLatest] 同构；PC `cloud_download.sync_watchlist_latest()`
     * 每轮守护读取后合并进 `data/watchlist.json`，做到「加完即同步、PC 自动下载」。
     */
    suspend fun uploadWatchlistLatest(cfg: CloudConfig, jsonText: String): Result<String> =
        withContext(Dispatchers.IO) {
            if (!isConfigured(cfg) || cfg.watchlistKey.isBlank()) {
                return@withContext Result.failure(IllegalStateException("云端未配置（bucket/密钥/watchlist_key 缺失）"))
            }
            val key = cfg.watchlistKey.lstripSlash()
            val host = "${cfg.bucket}.cos.${cfg.region}.myqcloud.com"
            val url = "https://$host/$key"
            val now = System.currentTimeMillis() / 1000
            val headers = mapOf("host" to host, "content-type" to "application/json")
            return@withContext try {
                val auth = CosSigner.sign(
                    secretId = cfg.secretId, secretKey = cfg.secretKey, method = "put",
                    uriPathname = "/$key", httpParameters = emptyMap(),
                    httpHeaders = headers, startTime = now, endTime = now + 600
                )
                val body: RequestBody = jsonText.toRequestBody("application/json".toMediaType())
                val request = Request.Builder().url(url).put(body)
                    .header("Authorization", auth)
                    .header("Content-Type", "application/json").build()
                client.newCall(request).execute().use { resp ->
                    if (resp.isSuccessful) Result.success(key)
                    else Result.failure(RuntimeException(
                        "备选池上行失败 HTTP ${resp.code}: ${resp.body?.string().orEmpty()}"))
                }
            } catch (e: Exception) {
                Result.failure(e)
            }
        }

    /**
     * 只排除**程序自动写入**的 source，其余（含将来新增来源）默认上行。
     *
     * 2026-12-14 修：原实现是白名单 `{manual, search_add, sector_search, apk}`，
     * 真机库实测 46 只自选里有 23 只（`highdiv` 20 / `resonance_ambush` 2 / `shortterm` 1）
     * **从不上行** → PC 端 `data/picks/watchlist.json` 永远缺这些票 → 补 K 线/埋伏/雷达
     * 全看不到（用户反馈「某某票根本不在库」的真因之一）。黑名单只挡自动源，
     * 避免以后再新增一个来源就静默丢失。
     */
    private val SYSTEM_ONLY_SOURCES = setOf("auto", "system", "pc_push")

    /**
     * 供 UI 在「用户新增股票成功后」调用：把 user_watchlist 里用户主动新增的票
     * 打包成固定键 JSON 即时上行。异步 fire-and-forget，未配置静默跳过，失败仅 Log。
     * 独立 1 秒防抖（连续添加只传最后一份全量快照，传的是全量所以顺序无关）。
     */
    @Volatile
    private var lastWatchlistSyncAt = 0L

    fun autoSyncWatchlistFromUi() {
        try {
            val cfg = loadConfig()
            if (!isConfigured(cfg)) return
            val now = System.currentTimeMillis()
            synchronized(autoSyncLock) {
                if (now - lastWatchlistSyncAt < 1_000L) return
                lastWatchlistSyncAt = now
            }
            CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
                try {
                    val rows = org.json.JSONArray()
                    for (w in db.userWatchlistDao().getAll()) {
                        if (w.source in SYSTEM_ONLY_SOURCES) continue
                        rows.put(org.json.JSONObject().apply {
                            put("stock_code", w.stockCode)
                            put("stock_name", w.stockName)
                            put("source", w.source)
                            put("added_date", w.addedDate)
                            put("notes", w.notes)
                        })
                    }
                    val doc = org.json.JSONObject().apply {
                        put("asof", nowTimestamp())
                        put("items", rows)
                    }
                    val r = uploadWatchlistLatest(cfg, doc.toString())
                    if (r.isSuccess) Log.i(TAG, "☁ 备选池新增即时上行 ${rows.length()} 只 → ${cfg.watchlistKey}")
                    else Log.w(TAG, "备选池上行失败(可重试): ${r.exceptionOrNull()?.message}")
                } catch (e: Exception) {
                    Log.w(TAG, "备选池上行异常(忽略): ${e.message}")
                }
            }
        } catch (e: Exception) {
            Log.w(TAG, "备选池上行触发失败(忽略): ${e.message}")
        }
    }

    private fun String.lstripSlash(): String = trimStart('/')

    /**
     * 取远端对象最后修改时间（epoch 毫秒），用于「本机缓存是否过期」判断。
     * 2026-11-13 用户口径：远程下载行要按「数据是否更新」决定要不要重新下载——
     * 远端修改时间比本机新才下载，否则直接用缓存。
     *
     * 实现用 GET + `Range: bytes=0-0`：只拉首字节（行情库 130MB 也不会全量下载），
     * 复用已验证可用的 GET 签名路径，同时仍能拿到响应头里的 `Last-Modified`。
     * 失败（签名/网络/404）返回 null，调用方据此回退「用缓存」。
     *
     * @param keys 候选 key（行情库主/备 key 都传，取较新者）
     */
    suspend fun remoteLastModified(cfg: CloudConfig, vararg keys: String?): Long? =
        withContext(Dispatchers.IO) {
            if (cfg.bucket.isBlank() || keys.isEmpty()) return@withContext null
            var best: Long? = null
            for (rawKey in keys) {
                val k = rawKey?.lstripSlash()
                if (k.isNullOrBlank()) continue
                try {
                    val host = "${cfg.bucket}.cos.${cfg.region}.myqcloud.com"
                    val now = System.currentTimeMillis() / 1000
                    val auth = CosSigner.sign(
                        secretId = cfg.secretId, secretKey = cfg.secretKey, method = "get",
                        uriPathname = "/$k", httpParameters = emptyMap(),
                        httpHeaders = mapOf("host" to host), startTime = now, endTime = now + 600
                    )
                    val request = Request.Builder().url("https://$host/$k").get()
                        .header("Authorization", auth).header("Host", host)
                        .header("Range", "bytes=0-0")
                        .build()
                    client.newCall(request).execute().use { resp ->
                        if (!resp.isSuccessful && resp.code != 206) return@use
                        val t = resp.headers.getDate("Last-Modified")?.time ?: return@use
                        val cur = best
                        best = if (cur == null) t else maxOf(cur, t)
                    }
                } catch (_: Exception) { /* 单 key 失败不影响其它候选 */ }
            }
            best
        }

    // ═══════════════════════════════════════════════════════════
    // 4c. 高股息包：PC `_dividend_watch.py --upload` 生成的 dividend_watch.json（2026-10-27）
    // ═══════════════════════════════════════════════════════════

    /** 从 COS 下载高股息扫描结果（dividend_key），落盘 dividend_watch.json 并返回 JSON 文本。 */
    suspend fun downloadDividend(cfg: CloudConfig, onStatus: (String) -> Unit = {}): Result<String> =
        withContext(Dispatchers.IO) {
            if (cfg.bucket.isBlank() || cfg.dividendKey.isBlank()) {
                return@withContext Result.failure(IllegalStateException("高股息包未配置（bucket/dividend_key 缺失）"))
            }
            onStatus("正在下载高股息包…")
            try {
                val key = cfg.dividendKey.lstripSlash()
                val host = "${cfg.bucket}.cos.${cfg.region}.myqcloud.com"
                val url = "https://$host/$key"
                val now = System.currentTimeMillis() / 1000
                val auth = CosSigner.sign(
                    secretId = cfg.secretId,
                    secretKey = cfg.secretKey,
                    method = "get",
                    uriPathname = "/$key",
                    httpParameters = emptyMap(),
                    httpHeaders = mapOf("host" to host),
                    startTime = now,
                    endTime = now + 600
                )
                val request = Request.Builder()
                    .url(url)
                    .get()
                    .header("Authorization", auth)
                    .header("Host", host)
                    .build()
                client.newCall(request).execute().use { resp ->
                    if (!resp.isSuccessful) {
                        onStatus("高股息包下载失败: HTTP ${resp.code}")
                        return@withContext Result.failure(RuntimeException("下载高股息包失败 HTTP ${resp.code}"))
                    }
                    val jsonText = resp.body?.string() ?: ""
                    if (jsonText.isBlank()) {
                        return@withContext Result.failure(RuntimeException("高股息包为空"))
                    }
                    java.io.File(context.filesDir, "dividend_watch.json").writeText(jsonText)
                    onStatus("高股息包下载成功 ✓")
                    Result.success(jsonText)
                }
            } catch (e: Exception) {
                onStatus("高股息包下载失败: ${e.message}")
                Result.failure(e)
            }
        }

    /** 事件拦截规则表（PC `_placement_gate.py --upload`）→ filesDir/placement_plan.json（2026-10-31） */
    suspend fun downloadPlacement(
        cfg: CloudConfig,
        onStatus: (String) -> Unit = {}
    ): Result<String> =
        downloadJsonTo(cfg, cfg.placementKey, "placement_plan.json", "事件拦截表", onStatus)

    /** 🧠 多 Agent 复盘摘要（PC `smalltools/_postmortem_agents.py` → COS postmortem.json，2026-11-14） */
    suspend fun downloadPostmortem(
        cfg: CloudConfig,
        onStatus: (String) -> Unit = {}
    ): Result<String> =
        downloadJsonTo(cfg, "postmortem.json", "postmortem.json", "多Agent复盘", onStatus)

    /**
     * 2026-11-14：APK 本机自动复盘（LocalPostmortem）**上行** COS → 固定 key `postmortem_local.json`。
     * PC `cloud_download.sync_apk_postmortem()` 每轮守护读取后落 `data/postmortem/apk_local.json`，
     * exe「复盘」Tab 的「🧠 本机复盘（APK）」段可直接看。
     * 注意：与 PC 自己的 `postmortem.json`（多Agent复盘）**分开两个 key**，互不覆盖。
     */
    suspend fun uploadPostmortemLocal(
        cfg: CloudConfig,
        jsonText: String,
        onStatus: (String) -> Unit = {}
    ): Result<String> =
        uploadJsonTo(cfg, "postmortem_local.json", jsonText, "本机复盘", onStatus)

    /** 📡 雷达 TOP10（PC `smalltools/_ambush_rank.py --save --upload`）→ filesDir/ambush_top5.json（2026-11-05） */
    suspend fun downloadAmbushTop5(
        cfg: CloudConfig,
        onStatus: (String) -> Unit = {}
    ): Result<String> =
        downloadJsonTo(cfg, cfg.ambushTop5Key, "ambush_top5.json", "雷达TOP10", onStatus)

    /**
     * 康波周期（PC `smalltools/macro/kondratieff.py --upload`）→ filesDir/kondratieff.json（2026-12-14）。
     * 用户口径：**不每日推送**，只在康波页点「下载」时才拉（约 30KB）。
     */
    suspend fun downloadKondratieff(
        cfg: CloudConfig,
        onStatus: (String) -> Unit = {}
    ): Result<String> =
        downloadJsonTo(cfg, cfg.kondratieffKey, "kondratieff.json", "康波周期", onStatus)

    /** 从 COS 下载工作台统计（workbench_stats.json），落盘并返回 JSON 文本。点4 2026-10-08。 */
    suspend fun downloadWorkbenchStats(cfg: CloudConfig, onStatus: (String) -> Unit = {}): Result<String> =
        withContext(Dispatchers.IO) {
            if (cfg.bucket.isBlank()) {
                return@withContext Result.failure(IllegalStateException("云同步未配置（bucket 缺失）"))
            }
            onStatus("正在下载工作台统计…")
            try {
                val key = "workbench_stats.json"
                val url = "https://${cfg.bucket}.cos.${cfg.region}.myqcloud.com/$key"
                val host = "${cfg.bucket}.cos.${cfg.region}.myqcloud.com"
                val now = System.currentTimeMillis() / 1000
                val end = now + 600
                val auth = CosSigner.sign(
                    secretId = cfg.secretId,
                    secretKey = cfg.secretKey,
                    method = "get",
                    uriPathname = "/$key",
                    httpParameters = emptyMap(),
                    httpHeaders = mapOf("host" to host),
                    startTime = now,
                    endTime = end
                )
                val request = Request.Builder()
                    .url(url)
                    .get()
                    .header("Authorization", auth)
                    .header("Host", host)
                    .build()
                client.newCall(request).execute().use { resp ->
                    if (!resp.isSuccessful) {
                        onStatus("统计下载失败: HTTP ${resp.code}")
                        return@withContext Result.failure(RuntimeException("下载工作台统计失败 HTTP ${resp.code}"))
                    }
                    val jsonText = resp.body?.string() ?: ""
                    if (jsonText.isBlank()) {
                        onStatus("统计文件为空")
                        return@withContext Result.failure(RuntimeException("工作台统计文件为空"))
                    }
                    val file = java.io.File(context.filesDir, "workbench_stats.json")
                    file.writeText(jsonText)
                    onStatus("工作台统计下载成功 ✓")
                    Result.success(jsonText)
                }
            } catch (e: Exception) {
                onStatus("统计下载失败: ${e.message}")
                Result.failure(e)
            }
        }


    // ═══════════════════════════════════════════════════════════
    // 5. PC 自动量化持仓：下载 quant_holdings.json 并入 real_positions(quant_auto)
    // ═══════════════════════════════════════════════════════════

    /** 从 COS 下载自动量化持仓（quant_key），并入 real_positions（账户 quant_auto，独立于 实仓镜像 main/ID1/ID2）。 */
    suspend fun downloadQuantHoldings(cfg: CloudConfig, onStatus: (String) -> Unit = {}): Result<String> =
        withContext(Dispatchers.IO) {
            if (cfg.bucket.isBlank() || cfg.quantKey.isBlank()) {
                return@withContext Result.failure(IllegalStateException("量化持仓同步未配置（bucket/quant_key 缺失）"))
            }
            onStatus("正在下载自动量化持仓…")
            try {
                val url = "https://${cfg.bucket}.cos.${cfg.region}.myqcloud.com/${cfg.quantKey}"
                val host = "${cfg.bucket}.cos.${cfg.region}.myqcloud.com"
                val now = System.currentTimeMillis() / 1000
                val end = now + 600
                val auth = CosSigner.sign(
                    secretId = cfg.secretId, secretKey = cfg.secretKey, method = "get",
                    uriPathname = "/${cfg.quantKey}", httpParameters = emptyMap(),
                    httpHeaders = mapOf("host" to host), startTime = now, endTime = end
                )
                val request = Request.Builder().url(url).get()
                    .header("Authorization", auth).header("Host", host).build()
                client.newCall(request).execute().use { resp ->
                    if (!resp.isSuccessful) {
                        onStatus("量化持仓下载失败: HTTP ${resp.code}")
                        return@withContext Result.failure(RuntimeException("下载量化持仓失败 HTTP ${resp.code}"))
                    }
                    val jsonText = resp.body?.string() ?: ""
                    if (jsonText.isBlank()) {
                        onStatus("量化持仓文件为空")
                        return@withContext Result.failure(RuntimeException("量化持仓文件为空"))
                    }
                    val msg = importQuantHoldings(jsonText)
                    onStatus("量化持仓同步完成 ✓")
                    Result.success(msg)
                }
            } catch (e: Exception) {
                onStatus("量化持仓下载失败: ${e.message}")
                Result.failure(e)
            }
        }

    /** 把 PC 自动量化持仓 JSON 并入本地 real_positions（账户 quant_auto，自动买卖测试仓库）。
     *  与 实仓镜像（main/ID1/ID2 人工账户）严格分离；按 (accountId, stockCode) upsert；
     *  auto_trader 当前只买不卖，故仅新增/更新、不删除。 */
    private suspend fun importQuantHoldings(jsonText: String): String {
        val root = try { JSONObject(jsonText) } catch (e: Exception) { return "量化持仓 JSON 解析失败" }
        val arr = root.optJSONArray("positions") ?: return "无 positions"
        var upserted = 0
        val accountId = "quant_auto"   // 自动买卖测试仓独立账户，绝不并入 实仓镜像 main/ID1/ID2
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            val code = o.optString("stockCode")
            val name = o.optString("stockName", code)
            val qty = o.optInt("quantity", 0)
            val price = o.optDouble("avgBuyPrice", 0.0)
            val buyDate = o.optString("buyDate", todayDate())
            val period = mapQuantPeriod(o.optString("periodType", ""))
            if (code.isBlank() || qty <= 0) continue
            val dao = db.realPositionDao()
            val existing = dao.getByAccountAndCode(accountId, code)
            if (existing != null) {
                dao.updatePosition(existing.id, qty, price, name, "", "", existing.isCore, System.currentTimeMillis())
            } else {
                dao.insert(
                    RealPositionEntity(
                        stockCode = code,
                        stockName = name,
                        quantity = qty,
                        avgBuyPrice = price,
                        buyDate = buyDate,
                        periodType = period,
                        accountId = accountId,
                        isActive = true,
                        sector = "",
                        notes = "自动量化买入",
                        createdAt = System.currentTimeMillis(),
                        updatedAt = System.currentTimeMillis()
                    )
                )
            }
            upserted++
        }
        return "量化持仓并入 $upserted 只（账户 $accountId）"
    }

    /** PC 周期口径 → APK periodType。 */
    private fun mapQuantPeriod(p: String): String = when (p) {
        "短线" -> "ShortTermQuant"
        "中线" -> "MidTermQuant"
        "长线" -> "LongTermQuant"
        else -> "ShortTermQuant"
    }

    /**
     * 把下载的市场库（表 kline: secid/date/open/high/low/close/volume/change_pct/turnover/name）
     * 导入 Room daily_snapshot 表（code/name/date/open/close/high/low/volume/amount/change_pct/turnover_rate...）。
     *
     * 兼容 minSdk 26 的 SQLite（无 UPSERT 语法），采用「先 UPDATE 已有行、无则 INSERT」，
     * 已有行仅更新行情字段，保留本地基本面（pe/pb/roe 等）与 amount 数据不被云端覆盖。
     */
    private fun importMarketDb(srcFile: java.io.File): String {
        val dest = db.openHelper.writableDatabase
        var src: android.database.sqlite.SQLiteDatabase? = null
        var inserted = 0
        var updated = 0
        try {
            src = android.database.sqlite.SQLiteDatabase.openDatabase(
                srcFile.absolutePath, null,
                android.database.sqlite.SQLiteDatabase.OPEN_READONLY
            )
            // 2026-11-10 审计修复：只更新纯行情列，不再覆盖 name / turnover_rate。
            // PC kline.name 多为 ""（_market_db.py:337 `name or ""`），turnover 对指数/ETF 为 0；
            // 本地 HistoricalDataStore 专门有 updateName / CASE WHEN 保护这两列，导入却把它们洗掉。
            val upd = dest.compileStatement(
                "UPDATE daily_snapshot SET open=?, close=?, high=?, low=?, volume=?, change_pct=? " +
                    "WHERE code=? AND date=?"
            )
            // 2026-11-10 真机实测修复：Room Entity 的 Kotlin 默认值**不会**写进 SQLite DDL，
            // 所有 NOT NULL 且无 DEFAULT 的列在裸 SQL INSERT 时必须显式给值，否则报
            // `NOT NULL constraint failed: daily_snapshot.main_net_inflow`（行情库能下载但导入全失败）。
            // 改从 PRAGMA 动态读补列，以后 Entity 再加字段也不会漏。
            val baseCols = listOf("code", "name", "date", "open", "close", "high", "low",
                "volume", "amount", "change_pct", "turnover_rate")
            val extraCols = mutableListOf<Pair<String, String>>()
            dest.query("PRAGMA table_info(daily_snapshot)", emptyArray<Any>()).use { p ->
                val iName = p.getColumnIndexOrThrow("name")
                val iNotNull = p.getColumnIndexOrThrow("notnull")
                val iDflt = p.getColumnIndexOrThrow("dflt_value")
                val iPk = p.getColumnIndexOrThrow("pk")
                val iType = p.getColumnIndexOrThrow("type")
                while (p.moveToNext()) {
                    val nm = p.getString(iName) ?: continue
                    if (nm in baseCols || p.getInt(iPk) > 0) continue
                    if (p.getInt(iNotNull) == 1 && p.isNull(iDflt)) {
                        extraCols += nm to (p.getString(iType) ?: "REAL")
                    }
                }
            }
            val allCols = baseCols + extraCols.map { it.first }
            val placeholders = allCols.joinToString(",") { "?" }
            val ins = dest.compileStatement(
                "INSERT INTO daily_snapshot (${allCols.joinToString(",")}) VALUES ($placeholders)"
            )
            src.rawQuery(
                "SELECT secid, name, date, open, high, low, close, volume, change_pct, turnover FROM kline ORDER BY secid, date",
                null
            ).use { c ->
                dest.beginTransaction()
                try {
                    while (c.moveToNext()) {
                        val code = c.getString(0)
                        val name = c.getString(1) ?: ""   // PC kline.name 可空，Room name 是 NOT NULL
                        val date = c.getString(2)
                        val open = c.getDouble(3)
                        val high = c.getDouble(4)
                        val low = c.getDouble(5)
                        val close = c.getDouble(6)
                        // PC kline.volume 单位=手（_update_cache_inc.py:234），本地
                        // daily_snapshot.volume 单位=股（HistoricalDataFetcher.kt:242 ×100）。
                        // 原 getLong(7) 既小 100 倍又截断 REAL 小数。
                        val volume = (c.getDouble(7) * 100.0).toLong()
                        val changePct = c.getDouble(8)
                        val turnover = c.getDouble(9)

                        // 1) 尝试更新已有行（name / turnover_rate 由 upd SQL 保留本地值）
                        upd.bindDouble(1, open)
                        upd.bindDouble(2, close)
                        upd.bindDouble(3, high)
                        upd.bindDouble(4, low)
                        upd.bindLong(5, volume)
                        upd.bindDouble(6, changePct)
                        upd.bindString(7, code)
                        upd.bindString(8, date)
                        if (upd.executeUpdateDelete() > 0) {
                            updated++
                        } else {
                            // 2) 不存在则插入（基本面/资金流字段用默认 0，按列类型绑定）
                            ins.bindString(1, code)
                            ins.bindString(2, name)
                            ins.bindString(3, date)
                            ins.bindDouble(4, open)
                            ins.bindDouble(5, close)
                            ins.bindDouble(6, high)
                            ins.bindDouble(7, low)
                            ins.bindLong(8, volume)
                            ins.bindDouble(9, volume * close) // amount 估算：股数 × 收盘价
                            ins.bindDouble(10, changePct)
                            ins.bindDouble(11, turnover)
                            var xi = 12
                            for ((_, type) in extraCols) {
                                when {
                                    type.contains("CHAR", true) || type.contains("TEXT", true) ||
                                        type.contains("CLOB", true) -> ins.bindString(xi, "")
                                    type.contains("INT", true) -> ins.bindLong(xi, 0L)
                                    else -> ins.bindDouble(xi, 0.0)
                                }
                                xi++
                            }
                            ins.executeInsert()
                            inserted++
                        }
                    }
                    dest.setTransactionSuccessful()
                } finally {
                    dest.endTransaction()
                }
            }
            return "导入完成：新增 $inserted 行、更新 $updated 行（daily_snapshot）"
        } catch (e: Exception) {
            throw e
        } finally {
            src?.close()
        }
    }

    // ═══════════════════════════════════════════════════════════
    // 数据查询（与 DataExportImport 输出键保持一致）
    // ═══════════════════════════════════════════════════════════

    private suspend fun queryOrders(today: String): JSONArray {
        val arr = JSONArray()
        try {
            for (o in db.strategyTradeOrderDao().getByDate(today)) {
                arr.put(JSONObject().apply {
                    put("strategy_id", o.strategyId)
                    put("stock_code", o.stockCode)
                    put("stock_name", o.stockName)
                    put("trade_date", o.tradeDate)
                    put("buy_price", o.buyPrice)
                    put("buy_time", o.buyTime)
                    put("quantity", o.quantity)
                    put("order_type", o.orderType)
                    put("sell_price", o.sellPrice)
                    put("sell_time", o.sellTime)
                    put("profit_pct", o.profitPct)
                    put("status", o.status)
                    put("reason", o.reason)
                    put("score_at_buy", o.scoreAtBuy)
                })
            }
        } catch (e: Exception) { Log.w(TAG, "queryOrders: ${e.message}") }
        return arr
    }

    private suspend fun queryTTrades(today: String): JSONArray {
        val arr = JSONArray()
        val seen = HashSet<String>()
        fun emit(t: com.chin.stockanalysis.strategy.trade.TTradeRecordEntity) {
            val k = "${t.tradeDate}|${t.stockCode}|${t.tradeType}|${t.price}|${t.quantity}|${t.status}"
            if (!seen.add(k)) return
            arr.put(JSONObject().apply {
                put("stock_code", t.stockCode)
                put("stock_name", t.stockName)
                put("trade_date", t.tradeDate)
                put("trade_type", t.tradeType)
                put("quantity", t.quantity)
                put("price", t.price)
                put("paired_price", t.pairedPrice)
                put("profit", t.profit)
                put("profit_pct", t.profitPct)
                put("status", t.status)
                put("period_type", t.periodType)
            })
        }
        try {
            // 今天各周期（含 OPEN 开仓腿，供实时对比）
            for (period in PERIODS) for (t in db.tTradeRecordDao().getByPeriodAndDate(period, today)) emit(t)
            // 2026-11-15 用户需求：历史已配对(CLOSED)做T记录也要上传，否则 PC 端做T成功率永远无数据
            // （原实现只导出 today，历史记录永远传不上去）。取近 365 天。
            val cal = java.util.Calendar.getInstance()
            cal.add(java.util.Calendar.DAY_OF_YEAR, -365)
            val since = java.text.SimpleDateFormat("yyyy-MM-dd", java.util.Locale.US).format(cal.time)
            for (t in db.tTradeRecordDao().getClosedSince(since)) emit(t)
        } catch (e: Exception) { Log.w(TAG, "queryTTrades: ${e.message}") }
        return arr
    }

    private suspend fun queryBacktests(today: String): JSONArray {
        val arr = JSONArray()
        try {
            for (b in db.strategyTradeBacktestDao().getByDate(today)) {
                arr.put(JSONObject().apply {
                    put("period_key", b.periodKey)
                    put("strategy_id", b.strategyId)
                    put("strategy_name", b.strategyName)
                    put("trade_date", b.tradeDate)
                    put("total_days", b.totalDays)
                    put("signal_count", b.signalCount)
                    put("correct_count", b.correctCount)
                    put("accuracy", b.accuracy)
                    put("avg_return", b.avgReturn)
                    put("max_gain", b.maxGain)
                    put("max_loss", b.maxLoss)
                    put("created_at", b.createdAt)
                })
            }
        } catch (e: Exception) { Log.w(TAG, "queryBacktests: ${e.message}") }
        return arr
    }

    private suspend fun queryDailyPeriods(today: String): JSONArray {
        val arr = JSONArray()
        try {
            for (p in db.dailyPeriodResultDao().getByDate(today)) {
                arr.put(JSONObject().apply {
                    put("strategy_id", p.strategyId)
                    put("trade_date", p.tradeDate)
                    put("period_days", p.periodDays)
                    put("stock_codes", p.stockCodesJson)
                    put("final_top3", p.finalTop3Json)
                    put("filtered_reason", p.filteredReasonJson)
                })
            }
        } catch (e: Exception) { Log.w(TAG, "queryDailyPeriods: ${e.message}") }
        return arr
    }

    private suspend fun querySectorDailyRecords(today: String): JSONArray {
        val arr = JSONArray()
        try {
            for (s in db.sectorDailyRecordDao().getByDate(today)) {
                arr.put(JSONObject().apply {
                    put("date", s.date)
                    put("sector_code", s.sectorCode)
                    put("sector_name", s.sectorName)
                    put("change_pct", s.changePct)
                    put("main_net_inflow", s.mainNetInflow)
                    put("hot_score", s.hotScore)
                    put("composite_score", s.compositeScore)
                    put("rank", s.rank)
                    put("is_hot", s.isHot)
                    put("consecutive_hot_days", s.consecutiveHotDays)
                })
            }
        } catch (e: Exception) { Log.w(TAG, "querySectorDailyRecords: ${e.message}") }
        return arr
    }

    private suspend fun queryFittingParams(today: String): JSONArray {
        val arr = JSONArray()
        try {
            for (p in db.strategyTradeFittingParamDao().getByDate(today)) {
                arr.put(JSONObject().apply {
                    put("strategy_id", p.strategyId)
                    put("trade_date", p.tradeDate)
                    put("period_days", p.periodDays)
                    put("param_json", p.paramJson)
                    put("fitting_round", p.fittingRound)
                    put("accuracy", p.accuracy)
                    put("avg_return", p.avgReturn)
                })
            }
        } catch (e: Exception) { Log.w(TAG, "queryFittingParams: ${e.message}") }
        return arr
    }

    private suspend fun queryTTradeRecommendations(today: String): JSONArray {
        val arr = JSONArray()
        try {
            for (r in db.tTradeRecommendationDao().getByDate(today)) {
                arr.put(JSONObject().apply {
                    put("stock_code", r.stockCode)
                    put("stock_name", r.stockName)
                    put("trade_date", r.tradeDate)
                    put("period_type", r.periodType)
                    put("signal_type", r.signalType)
                    put("suggested_price", r.suggestedPrice)
                    put("target_price", r.targetPrice)
                    put("quantity", r.quantity)
                    put("expected_profit_pct", r.expectedProfitPct)
                    put("range_pos", r.rangePos ?: JSONObject.NULL)
                    put("range_timing", r.rangeTiming ?: "")
                    put("status", r.status)
                    put("reason", r.reason)
                })
            }
        } catch (e: Exception) { Log.w(TAG, "queryTTradeRecommendations: ${e.message}") }
        return arr
    }

    /** 账户清单 + 删除墓碑：PC 据此按 apk精选/pc精选/ID1 分类展示做T建议。 */
    private fun queryHoldingAccounts(): org.json.JSONArray {
        val arr = org.json.JSONArray()
        val alive = com.chin.stockanalysis.strategy.trade.HoldingsAccountStore.load(context)
        val ids = alive.map { it.id }.toSet()
        for (x in alive) {
            arr.put(org.json.JSONObject().put("id", x.id).put("label", x.label).put("deleted", false))
        }
        val sp = context.getSharedPreferences("holding_accounts", android.content.Context.MODE_PRIVATE)
        for (id in (sp.getStringSet("deleted_ids", emptySet()) ?: emptySet())) {
            if (id !in ids) arr.put(org.json.JSONObject().put("id", id).put("label", "").put("deleted", true))
        }
        return arr
    }

    /** 2026-12-21：逐票实盘/模拟标记（HoldMode SharedPreferences → stock_live JSON）。 */
    private fun queryStockLive(): JSONObject {
        val obj = JSONObject()
        try {
            HoldMode.exportLive(context).forEach { (code, live) -> obj.put(code, live) }
        } catch (_: Exception) { }
        return obj
    }

    private suspend fun queryRealPositions(): JSONArray {
        val arr = JSONArray()
        try {
            for (p in db.realPositionDao().getAllActive()) {
                arr.put(JSONObject().apply {
                    put("stock_code", p.stockCode)
                    put("stock_name", p.stockName)
                    put("period_type", p.periodType)
                    put("quantity", p.quantity)
                    put("avg_buy_price", p.avgBuyPrice)
                    put("buy_date", p.buyDate)
                    put("current_price", p.currentPrice)
                    put("sector", p.sector)
                    // 2026-09-28 用户需求：带上账户归属（apk精选=main / pc精选=quant_auto / ID1 / D2…），
                    // 供 PC 侧按「工作台-持仓」各 tab 分批分析（老包无此字段时 PC 侧兜底为 main）
                    put("account_id", p.accountId)
                })
            }
        } catch (e: Exception) { Log.w(TAG, "queryRealPositions: ${e.message}") }
        return arr
    }

    /** 2026-10-23：上传 AI 精选（最近 5 天），供 PC 端镜像 AI精选 周期分组视图。 */
    private suspend fun queryAiSelectedStock(): JSONArray {
        val arr = JSONArray()
        try {
            val sdf = SimpleDateFormat("yyyy-MM-dd", Locale.getDefault())
            val cal = java.util.Calendar.getInstance().apply { add(java.util.Calendar.DAY_OF_MONTH, -5) }
            val minDate = sdf.format(cal.time)
            for (s in db.aiSelectedStockDao().getRecentDays(minDate)) {
                arr.put(JSONObject().apply {
                    put("stock_code", s.stockCode)
                    put("stock_name", s.stockName)
                    put("source", s.source)
                    put("selected_date", s.selectedDate)
                    put("score", s.score)
                    put("reason", s.reason)
                    put("buy_price", s.buyPrice)
                })
            }
        } catch (e: Exception) { Log.w(TAG, "queryAiSelectedStock: ${e.message}") }
        return arr
    }

    /** 2026-10-23：上传用户自选（全量），供 PC 端镜像 自选 平面清单视图。 */
    private suspend fun queryUserWatchlist(): JSONArray {
        val arr = JSONArray()
        try {
            for (w in db.userWatchlistDao().getAll()) {
                arr.put(JSONObject().apply {
                    put("stock_code", w.stockCode)
                    put("stock_name", w.stockName)
                    put("source", w.source)
                    put("added_date", w.addedDate)
                    put("status", w.status)
                    put("buy_price", w.buyPrice)
                    put("notes", w.notes)
                })
            }
        } catch (e: Exception) { Log.w(TAG, "queryUserWatchlist: ${e.message}") }
        return arr
    }

    private suspend fun queryHoldingProfit(today: String): JSONArray {
        val arr = JSONArray()
        try {
            for (h in db.periodHoldingProfitDao().getByDate(today)) {
                arr.put(JSONObject().apply {
                    put("period_type", h.periodType)
                    put("trade_date", h.tradeDate)
                    put("holding_count", h.holdingCount)
                    put("total_cost", h.totalCost)
                    put("total_value", h.totalValue)
                    put("total_pnl", h.totalPnl)
                    put("total_pnl_pct", h.totalPnlPct)
                    put("stock_codes", h.stockCodes)
                })
            }
        } catch (e: Exception) { Log.w(TAG, "queryHoldingProfit: ${e.message}") }
        return arr
    }

    /** 从 PackageManager 读取版本名（项目未开启 buildConfig，避免依赖 BuildConfig）。 */
    private fun appVersionName(): String =
        try {
            context.packageManager
                .getPackageInfo(context.packageName, 0)
                .versionName ?: "unknown"
        } catch (e: Exception) {
            "unknown"
        }

    companion object {
        private const val TAG = "CloudSyncManager"
        private val PERIODS = listOf("UltraShortQuant", "ShortTermQuant", "MidTermQuant", "LongTermQuant")
        private val autoSyncLock = Any()

        /**
         * 2026-11-19：供 UI 在用户新增股票后调用的静态入口（CloudSyncManager 是 class 非 object）。
         * 构造临时实例转发到实例方法 autoSyncWatchlistFromUi()。失败静默，绝不阻塞 UI。
         */
        fun autoSyncWatchlistFromUi(context: Context) {
            try {
                CloudSyncManager(context.applicationContext).autoSyncWatchlistFromUi()
            } catch (_: Exception) {}
        }

        /**
         * 2026-11-15「命名 push」固定目录：PC 用 `python smalltools/push_bigfile.py db`
         * 经 USB 把大文件 adb push 到这里，下载页「行情库」优先读它导入，免走 COS 流量。
         * 用 app 外部私有目录：targetSdk34 下读写无需存储权限，adb push 可达。
         */
        const val PUSH_DIR_REL = "Android/data/com.chin.stockanalysis/files/push"
        const val PUSH_DB_NAME = "market_data.db"
        fun pushDir(): java.io.File =
            java.io.File(android.os.Environment.getExternalStorageDirectory(), PUSH_DIR_REL)
        /** 持仓编辑自动 force 上传的节流时间戳（60s 内多次编辑只传最后一次触发的包） */
        private var lastAutoSyncAt = 0L

        private fun nowTimestamp(): String =
            SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).format(Date())

        private fun timestampCompact(): String =
            SimpleDateFormat("yyyyMMdd_HHmmss", Locale.CHINA).format(Date())

        /** 当日日期（yyyy-MM-dd），用于按日增量查询与上传去重。 */
        private fun todayDate(): String =
            SimpleDateFormat("yyyy-MM-dd", Locale.CHINA).format(Date())
    }
}
