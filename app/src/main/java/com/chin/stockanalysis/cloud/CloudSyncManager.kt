package com.chin.stockanalysis.cloud

import android.content.Context
import android.util.Log
import com.chin.stockanalysis.config.DataConfig
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.trade.RealPositionEntity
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
        val dipUniverseKey: String,
        /** 2026-10-27 复盘包（PC `_review_bundle.py` 生成，供工作台「📝 复盘」页渲染） */
        val reviewKey: String,
        /** 2026-10-27 高股息扫描结果（PC `_dividend_watch.py --upload`，供「股息」页渲染） */
        val dividendKey: String,
        /** 2026-10-27 复盘历史（PC 近 10 天合并包，供「📝 复盘 → ⟳ 刷新」看历史推送） */
        val reviewHistoryKey: String,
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
        val apkPicksKey: String = "stockanalysis/quant/apk_picks_latest.json"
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
        downStreakKey = DataConfig.get("cloud_sync.down_streak_key", "stockanalysis/quant/_down_streak_picks.json"),
        dipUniverseKey = DataConfig.get("cloud_sync.dip_universe_key", "dip_universe_cache.json"),
        reviewKey = DataConfig.get("cloud_sync.review_key", "stockanalysis/quant/review_latest.json"),
        dividendKey = DataConfig.get("cloud_sync.dividend_key", "stockanalysis/quant/dividend_watch.json"),
        reviewHistoryKey = DataConfig.get(
            "cloud_sync.review_history_key", "stockanalysis/quant/review_history.json"
        ),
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
            synchronized(lastAutoSyncAt) {
                if (now - lastAutoSyncAt < 60_000L) return
                lastAutoSyncAt = now
            }
            CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
                try {
                    val r = uploadData(cfg, force = true) { }
                    if (r.isSuccess) {
                        Log.i(TAG, "☁️ 持仓编辑自动上传成功: ${r.getOrDefault("")}")
                    } else {
                        Log.w(TAG, "☁️ 持仓编辑自动上传失败: ${r.exceptionOrNull()?.message}")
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

    /** 下载市场库文件并导入本地。 */
    suspend fun downloadMarketDb(cfg: CloudConfig, onStatus: (String) -> Unit = {}): Result<String> =
        withContext(Dispatchers.IO) {
            if (cfg.bucket.isBlank() || cfg.dbKey.isBlank()) {
                return@withContext Result.failure(IllegalStateException("行情库同步未配置（bucket/db_key 缺失）"))
            }
            onStatus("正在下载行情库…")
            try {
                val url = "https://${cfg.bucket}.cos.${cfg.region}.myqcloud.com/${cfg.dbKey}"
                val host = "${cfg.bucket}.cos.${cfg.region}.myqcloud.com"
                val now = System.currentTimeMillis() / 1000
                val end = now + 600
                val auth = CosSigner.sign(
                    secretId = cfg.secretId,
                    secretKey = cfg.secretKey,
                    method = "get",
                    uriPathname = "/${cfg.dbKey}",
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
                        onStatus("行情库下载失败: HTTP ${resp.code}")
                        return@withContext Result.failure(RuntimeException("下载行情库失败 HTTP ${resp.code}"))
                    }
                    val bytes = resp.body?.bytes() ?: byteArrayOf()
                    if (bytes.size < 4096) {
                        onStatus("行情库文件异常（过小）")
                        return@withContext Result.failure(RuntimeException("行情库文件异常（过小 ${bytes.size} B）"))
                    }
                    // 落盘（盘后同步的 K 线库：与 PC 端 kline_store 同命名，保持 SQLite 格式）
                    val file = java.io.File(context.filesDir, "kline_store.db")
                    file.writeBytes(bytes)

                    // 导入 Room daily_snapshot
                    onStatus("正在导入行情数据（${bytes.size / 1048576} MB）…")
                    val msg = importMarketDb(file)
                    onStatus("行情库同步完成 ✓")
                    Result.success(msg)
                }
            } catch (e: Exception) {
                onStatus("行情库下载失败: ${e.message}")
                Result.failure(e)
            }
        }

    // ═══════════════════════════════════════════════════════════
    // 4. PC 候选清单：下载 smalltools 发布的 candidates.json
    // ═══════════════════════════════════════════════════════════

    /** 上次成功下载 PC 候选的时间戳（毫秒），无记录返回 0。 */
    fun lastCandidatesFetchedAt(): Long =
        context.getSharedPreferences("cloud_sync", Context.MODE_PRIVATE)
            .getLong("last_candidates_fetched_at", 0L)

    /** 从 COS 下载 PC 候选清单（candidates_key），落盘并返回 JSON 文本。 */
    suspend fun downloadCandidates(cfg: CloudConfig, onStatus: (String) -> Unit = {}): Result<String> =
        withContext(Dispatchers.IO) {
            if (cfg.bucket.isBlank() || cfg.candidatesKey.isBlank()) {
                return@withContext Result.failure(IllegalStateException("PC 候选未配置（bucket/candidates_key 缺失）"))
            }
            onStatus("正在下载 PC 候选清单…")
            try {
                val url = "https://${cfg.bucket}.cos.${cfg.region}.myqcloud.com/${cfg.candidatesKey}"
                val host = "${cfg.bucket}.cos.${cfg.region}.myqcloud.com"
                val now = System.currentTimeMillis() / 1000
                val end = now + 600
                val auth = CosSigner.sign(
                    secretId = cfg.secretId,
                    secretKey = cfg.secretKey,
                    method = "get",
                    uriPathname = "/${cfg.candidatesKey}",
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
                        onStatus("候选下载失败: HTTP ${resp.code}")
                        return@withContext Result.failure(RuntimeException("下载 PC 候选失败 HTTP ${resp.code}"))
                    }
                    val jsonText = resp.body?.string() ?: ""
                    if (jsonText.isBlank()) {
                        onStatus("候选文件为空")
                        return@withContext Result.failure(RuntimeException("PC 候选文件为空"))
                    }
                    val file = java.io.File(context.filesDir, "pc_candidates.json")
                    file.writeText(jsonText)
                    context.getSharedPreferences("cloud_sync", Context.MODE_PRIVATE)
                        .edit().putLong("last_candidates_fetched_at", System.currentTimeMillis()).apply()
                    onStatus("PC 候选下载成功 ✓")
                    Result.success(jsonText)
                }
            } catch (e: Exception) {
                onStatus("候选下载失败: ${e.message}")
                Result.failure(e)
            }
        }

    // ═══════════════════════════════════════════════════════════
    // 4b. 复盘包：PC `_review_bundle.py` 生成的 review_latest.json（2026-10-27）
    // ═══════════════════════════════════════════════════════════

    /** 从 COS 下载复盘包（review_key），落盘 review_latest.json 并返回 JSON 文本。 */
    suspend fun downloadReview(cfg: CloudConfig, onStatus: (String) -> Unit = {}): Result<String> =
        withContext(Dispatchers.IO) {
            if (cfg.bucket.isBlank() || cfg.reviewKey.isBlank()) {
                return@withContext Result.failure(IllegalStateException("复盘包未配置（bucket/review_key 缺失）"))
            }
            onStatus("正在下载复盘包…")
            try {
                val key = cfg.reviewKey.lstripSlash()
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
                        onStatus("复盘包下载失败: HTTP ${resp.code}")
                        return@withContext Result.failure(RuntimeException("下载复盘包失败 HTTP ${resp.code}"))
                    }
                    val jsonText = resp.body?.string() ?: ""
                    if (jsonText.isBlank()) {
                        return@withContext Result.failure(RuntimeException("复盘包为空"))
                    }
                    java.io.File(context.filesDir, "review_latest.json").writeText(jsonText)
                    onStatus("复盘包下载成功 ✓")
                    Result.success(jsonText)
                }
            } catch (e: Exception) {
                onStatus("复盘包下载失败: ${e.message}")
                Result.failure(e)
            }
        }

    /**
     * 通用 JSON 下载（2026-10-27）：签名 GET → 落盘 `filesDir/<fileName>`。
     *
     * 复盘历史「⟳ 刷新」要展示「APK 自算 + PC 历史推送」，历史包由 PC
     * `_review_bundle.py` 每天归档并合并成近 10 天的 review_history.json。
     */
    /** 2026-11-06：PC 推送结构化表（选股/做T）→ filesDir/push_latest.json。
       下载完由 DownloadResultView 自动渲染表格 + JsonChartView 图表。 */
    suspend fun downloadPushBundle(cfg: CloudConfig): Result<String> =
        downloadJsonTo(cfg, cfg.pushKey, "push_latest.json", "推送表格")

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
            val now = System.currentTimeMillis() / 1000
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
                java.io.File(context.filesDir, fileName).writeText(text)
                onStatus("$label 下载成功 ✓")
                Result.success(text)
            }
        } catch (e: Exception) {
            onStatus("$label 下载失败: ${e.message}")
            Result.failure(e)
        }
    }

    /** 复盘历史包（PC 近 10 天合并）→ filesDir/review_history.json */
    suspend fun downloadReviewHistory(
        cfg: CloudConfig,
        onStatus: (String) -> Unit = {}
    ): Result<String> =
        downloadJsonTo(cfg, cfg.reviewHistoryKey, "review_history.json", "复盘历史", onStatus)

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

    private fun String.lstripSlash(): String = trimStart('/')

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

    /** 📡 雷达 TOP10（PC `smalltools/_ambush_rank.py --save --upload`）→ filesDir/ambush_top5.json（2026-11-05） */
    suspend fun downloadAmbushTop5(
        cfg: CloudConfig,
        onStatus: (String) -> Unit = {}
    ): Result<String> =
        downloadJsonTo(cfg, cfg.ambushTop5Key, "ambush_top5.json", "雷达TOP10", onStatus)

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
    // 4.5 抄底全宇宙缓存：下载 PC 收盘扫描产物 dip_universe_cache.json
    // ═══════════════════════════════════════════════════════════

    /** 上次成功下载抄底缓存的时间戳（毫秒），无记录返回 0。 */
    fun lastDipUniverseFetchedAt(): Long =
        context.getSharedPreferences("cloud_sync", Context.MODE_PRIVATE)
            .getLong("last_dip_universe_fetched_at", 0L)

    /** 从 COS 下载抄底全宇宙缓存（dip_universe_key），落盘 filesDir/dip_universe_cache.json 并返回 JSON 文本。2026-10-24。 */
    suspend fun downloadDipUniverse(cfg: CloudConfig, onStatus: (String) -> Unit = {}): Result<String> =
        withContext(Dispatchers.IO) {
            if (cfg.bucket.isBlank()) {
                return@withContext Result.failure(IllegalStateException("云同步未配置（bucket 缺失）"))
            }
            onStatus("正在下载抄底候选缓存…")
            try {
                val key = cfg.dipUniverseKey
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
                        onStatus("抄底缓存下载失败: HTTP ${resp.code}")
                        return@withContext Result.failure(RuntimeException("下载抄底缓存失败 HTTP ${resp.code}"))
                    }
                    val jsonText = resp.body?.string() ?: ""
                    if (jsonText.isBlank()) {
                        onStatus("抄底缓存文件为空")
                        return@withContext Result.failure(RuntimeException("抄底缓存文件为空"))
                    }
                    val file = java.io.File(context.filesDir, "dip_universe_cache.json")
                    file.writeText(jsonText)
                    context.getSharedPreferences("cloud_sync", Context.MODE_PRIVATE)
                        .edit().putLong("last_dip_universe_fetched_at", System.currentTimeMillis()).apply()
                    onStatus("抄底候选缓存下载成功 ✓")
                    Result.success(jsonText)
                }
            } catch (e: Exception) {
                onStatus("抄底缓存下载失败: ${e.message}")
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
            val upd = dest.compileStatement(
                "UPDATE daily_snapshot SET name=?, open=?, close=?, high=?, low=?, volume=?, change_pct=?, turnover_rate=? " +
                    "WHERE code=? AND date=?"
            )
            val ins = dest.compileStatement(
                "INSERT INTO daily_snapshot (code, name, date, open, close, high, low, volume, amount, change_pct, turnover_rate) " +
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?)"
            )
            src.rawQuery(
                "SELECT secid, name, date, open, high, low, close, volume, change_pct, turnover FROM kline ORDER BY secid, date",
                null
            ).use { c ->
                dest.beginTransaction()
                try {
                    while (c.moveToNext()) {
                        val code = c.getString(0)
                        val name = c.getString(1)
                        val date = c.getString(2)
                        val open = c.getDouble(3)
                        val high = c.getDouble(4)
                        val low = c.getDouble(5)
                        val close = c.getDouble(6)
                        val volume = c.getLong(7)
                        val changePct = c.getDouble(8)
                        val turnover = c.getDouble(9)

                        // 1) 尝试更新已有行
                        upd.bindString(1, name)
                        upd.bindDouble(2, open)
                        upd.bindDouble(3, close)
                        upd.bindDouble(4, high)
                        upd.bindDouble(5, low)
                        upd.bindLong(6, volume)
                        upd.bindDouble(7, changePct)
                        upd.bindDouble(8, turnover)
                        upd.bindString(9, code)
                        upd.bindString(10, date)
                        if (upd.executeUpdateDelete() > 0) {
                            updated++
                        } else {
                            // 2) 不存在则插入（基本面字段用默认 0）
                            ins.bindString(1, code)
                            ins.bindString(2, name)
                            ins.bindString(3, date)
                            ins.bindDouble(4, open)
                            ins.bindDouble(5, close)
                            ins.bindDouble(6, high)
                            ins.bindDouble(7, low)
                            ins.bindLong(8, volume)
                            ins.bindDouble(9, 0.0) // amount 无数据
                            ins.bindDouble(10, changePct)
                            ins.bindDouble(11, turnover)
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
        try {
            for (period in PERIODS) {
                for (t in db.tTradeRecordDao().getByPeriodAndDate(period, today)) {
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
            }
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
        private val PERIODS = listOf("ShortTermQuant", "MidTermQuant", "LongTermQuant")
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
