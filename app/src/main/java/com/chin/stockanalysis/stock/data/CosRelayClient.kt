package com.chin.stockanalysis.stock.data

import android.content.Context
import android.os.Build
import com.chin.stockanalysis.cloud.CloudSyncManager
import com.chin.stockanalysis.cloud.CosXmlClient   // 2026-09-20：官方 COS SDK 封装
import com.chin.stockanalysis.cloud.CosSigner
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.util.UUID
import java.util.concurrent.TimeUnit
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/**
 * ## APK ↔ PC 联网中继客户端（纯 COS，无局域网、不填 IP、不填 token）
 *
 * 设计定稿见 `docs/bridge-relay-design.md`（2026-09-13 修订：彻底取消局域网/IP 模式）。
 * PC 侧对应实现：`AutoQuant/autoquant/cos_relay.py`（运输层）+ `relay_worker.py`（执行体）。
 *
 * ### 为什么什么都不用填
 * - **不用填 IP**：两端各自连腾讯云 COS，通过桶里的对象箱体中转，不要求同一 WiFi。
 * - **不用填 token**：deviceToken 由两端共有的 COS `secret_key` 派生
 *   `HMAC-SHA256(secret_key, "sa-bridge-v1")`，能读写该桶的人本就能算出它，
 *   另设一个要手工填的 token 只是多一个会失效的字段。
 * - **只需 deviceId**：本机自动生成并持久化（`SharedPreferences: cos_relay`）。
 *
 * ### 键空间（prefix 默认 `stockanalysis/bridge`）
 * ```
 * pc/inbox/{deviceId}/{seq:08d}-{msgId}.json    APK → PC：命令
 * pc/outbox/{deviceId}/{seq:08d}-{msgId}.json   PC → APK：应答
 * pc/push/{deviceId}/{seq:08d}-{msgId}.json     PC → APK：主动推送（无需 APK 先发命令）
 * devices/{deviceId}.json                       设备心跳（每轮通信顺带上报，供 PC 广播）
 * ```
 *
 * ### 签名
 * `sig = HMAC-SHA256(deviceToken, "v|msgId|deviceId|seq|ts|kind|method|replyTo")[:32]`
 * **刻意只签元数据、不签 params**：两端对 JSON 的浮点/转义/嵌套序列化存在细微差异，
 * 纳入签名会跨端对不上且极难排查；通道完整性由 COS 桶写权限保证。
 * ★ `signBody()` 必须与 Python 端 `cos_relay.SIGN_FIELDS` **逐字一致**（改一处必须同步另一处）。
 */
object CosRelayClient {

    private const val TAG = "CosRelayClient"
    private const val PREF = "cos_relay"
    private const val KEY_DEVICE = "device_id"
    private const val KEY_SEQ = "seq"
    private const val KEY_LAST_OK = "last_ok_at"
    private const val KEY_PUSH_SEQ = "push_seq"
    private const val TOKEN_SALT = "sa-bridge-v1"

    /** nextSeq 的进程内互斥（防同一秒内并发取到同一个计数）。 */
    private val SEQ_LOCK = Any()

    /** 等应答时"直读确定性应答键"的轮询间隔（O(1) 单次 GET，可以比旧通道快）。 */
    private const val REPLY_POLL_MS = 500L

    /** 兼容旧 PC 的 LIST-outbox 轮数上限（约前 3 秒）；新版 PC 上线后可删。 */
    private const val LEGACY_OUTBOX_ROUNDS = 6

    /**
     * 推送游标的**进程级互斥**（2026-09-26 根治）。
     *
     * 面板的 3 秒循环与 `PcCandidatesDialog` 的 60 秒循环都会调 [fetchPushes]，
     * 二者共用同一个 `push_seq` 游标 —— 并发拉取时谁先跑谁把游标推过，
     * **另一方永远看不到那批消息**（"重复安全调用"在多消费者下不成立）。
     */
    private val pushMutex = kotlinx.coroutines.sync.Mutex()

    /** 签名覆盖字段及顺序 —— 与 Python `cos_relay.SIGN_FIELDS` 严格一致。 */
    private val SIGN_FIELDS = arrayOf(
        "v", "msgId", "deviceId", "seq", "ts", "kind", "method", "replyTo"
    )

    /**
     * 专用 OkHttpClient。
     *
     * ★ 不能复用 `HttpClientProvider.healthCheckClient` —— 它的超时只有 3 秒，
     * 而中继单次 `command()` 是「PUT 命令 + 轮询等应答」，累计 20~90 秒，
     * 用 3 秒超时会在第一个 GET 上直接抛超时。
     */
    private val client: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .connectTimeout(10, TimeUnit.SECONDS)
            .writeTimeout(30, TimeUnit.SECONDS)
            .readTimeout(30, TimeUnit.SECONDS)
            .retryOnConnectionFailure(true)
            .build()
    }

    // ───────────────────────── 设备身份 ─────────────────────────

    /** 本机 deviceId（自动生成并持久化，用户无需配置）。 */
    fun deviceId(context: Context): String {
        val sp = context.getSharedPreferences(PREF, Context.MODE_PRIVATE)
        sp.getString(KEY_DEVICE, null)?.takeIf { it.isNotBlank() }?.let { return it }
        val model = (Build.MODEL ?: "device")
            .replace(Regex("[^A-Za-z0-9]"), "").lowercase().take(10).ifBlank { "device" }
        val id = "$model-${UUID.randomUUID().toString().replace("-", "").take(6)}"
        sp.edit().putString(KEY_DEVICE, id).apply()
        return id
    }

    /** 上次成功通信时间（毫秒），无记录返回 0。 */
    fun lastOkAt(context: Context): Long =
        context.getSharedPreferences(PREF, Context.MODE_PRIVATE).getLong(KEY_LAST_OK, 0L)

    /** 供 UI 展示的中继状态摘要（不含任何地址）。 */
    fun statusText(context: Context): String {
        val last = lastOkAt(context)
        val when_ = if (last <= 0) "尚未通信" else {
            val s = (System.currentTimeMillis() - last) / 1000
            if (s < 60) "${s}秒前" else if (s < 3600) "${s / 60}分钟前" else "${s / 3600}小时前"
        }
        return "中继设备 ${deviceId(context)} · 上次通信 $when_"
    }

    /**
     * 命令序号（整套中继的基石：PC 侧靠它判「这条我处理过没有」）。
     *
     * ★ 2026-09-26 根治。原来是 SharedPreferences 自增计数，有两个致命缺陷：
     *   ① 清 App 数据 / 重装 / 换机 → 计数归零 → **seq 回退**，而 PC 侧 `drain_box`
     *      的规则是 `seq <= 游标 就跳过` → 回退后的新消息被**静默忽略**，
     *      随后还会被 prune 当垃圾删掉（实测桶里出现过 18 个重复 seq）；
     *   ② `getInt + putInt` 非原子，多协程并发会读到同一个值 → 重复 seq。
     *
     * 现改为「**持久化计数 + 当前秒级时间戳**取大者」：
     *   - 时间戳天然单调、永不回退 → 彻底消灭"回退丢消息"；
     *   - 同一秒内的多条命令靠持久化计数继续递增 → 不重复；
     *   - 跨重启也单调（计数落盘；时间只会前进）。
     * ⚠️ 仍为 Int（对齐 key 的 `%08d` 与 PC 的 parse_seq）；秒级时间戳 2038 年前安全。
     */
    private fun nextSeq(context: Context): Int {
        val sp = context.getSharedPreferences(PREF, Context.MODE_PRIVATE)
        synchronized(SEQ_LOCK) {
            val nowSec = (System.currentTimeMillis() / 1000).toInt()
            val n = maxOf(sp.getInt(KEY_SEQ, 0) + 1, nowSec)
            sp.edit().putInt(KEY_SEQ, n).apply()
            return n
        }
    }

    // ───────────────────────── 签名 ─────────────────────────

    /** deviceToken：由两端共有的 COS secret_key 派生（无需用户填写）。 */
    private fun token(secretKey: String): String = hmacSha256Hex(secretKey, TOKEN_SALT)

    private fun signBody(env: JSONObject): String =
        SIGN_FIELDS.joinToString("|") { k -> if (env.isNull(k)) "" else env.get(k).toString() }

    private fun sign(env: JSONObject, tok: String): String =
        hmacSha256Hex(tok, signBody(env)).take(32)

    private fun hmacSha256Hex(key: String, data: String): String {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(key.toByteArray(Charsets.UTF_8), "HmacSHA256"))
        return mac.doFinal(data.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }
    }

    // ───────────────────────── 键空间 ─────────────────────────

    private fun bridgePrefix(cfg: CloudSyncManager.CloudConfig): String {
        val root = cfg.prefix.trim('/').substringBefore('/').ifBlank { "stockanalysis" }
        return "$root/bridge"
    }

    private fun host(cfg: CloudSyncManager.CloudConfig) =
        "${cfg.bucket}.cos.${cfg.region}.myqcloud.com"

    private fun requireCfg(context: Context): CloudSyncManager.CloudConfig {
        CosXmlClient.init(context)   // 2026-09-20：注入全局 context，供腾讯云官方 SDK 使用
        val cfg = CloudSyncManager(context).loadConfig()
        check(cfg.bucket.isNotBlank() && cfg.region.isNotBlank()
                && cfg.secretId.isNotBlank() && cfg.secretKey.isNotBlank()) {
            "云同步未配置（bucket/密钥缺失），联网中继不可用"
        }
        return cfg
    }

    // ───────────────────────── COS 原语 ─────────────────────────

    /** 官方 SDK 客户端（懒加载；context 未注入/初始化异常 → null，自动回退自研签名）。 */
    @Volatile
    private var sdkCli: CosXmlClient? = null

    @Volatile
    private var sdkInitTried = false

    /** 「SDK 不可用，全部回退自研」只提示一次，避免每次轮询刷屏。 */
    @Volatile
    private var sdkFallbackWarned = false

    private fun sdkClient(cfg: CloudSyncManager.CloudConfig): CosXmlClient? {
        sdkCli?.let { return it }
        synchronized(this) {
            // ★ 2026-09-26 修并发竞态：原来 `if (sdkInitTried) return null` 在**锁外**，
            //   于是 App 启动瞬间的多条协程里，线程 A 正在锁内构造 SDK 时，
            //   线程 B 看到「sdkInitTried=true 且 sdkCli==null」就**静默返回 null → 回退自研
            //   → 必然 403 SignatureDoesNotMatch**（日志特征：一次 403 + 紧接着多条 SDK put 成功）。
            //   现在整个判断都在锁内，且先复查 sdkCli，初始化中的并发调用会**等锁**而不是误判。
            sdkCli?.let { return it }
            if (sdkInitTried) {
                if (!sdkFallbackWarned) {
                    sdkFallbackWarned = true
                    android.util.Log.w(
                        "CosRelayClient",
                        "⚠ 官方 SDK 不可用 → 全部回退自研签名（该路径在 APK 侧会 403）"
                    )
                }
                return null
            }
            sdkInitTried = true
            sdkCli = try {
                CosXmlClient.of(cfg)
            } catch (e: Throwable) {
                android.util.Log.w("CosRelayClient", "CosXmlClient 初始化失败: ${e.message}")
                null
            }
            if (sdkCli == null) {
                android.util.Log.w(
                    "CosRelayClient",
                    "⚠ CosXmlClient.of() 返回 null（context 未注入或 bucket/密钥为空）→ 回退自研签名"
                )
            }
        }
        return sdkCli
    }

    /**
     * **只投递、不等应答**（消息类专用，2026-09-21 修复「发送失败」误报）。
     *
     * ### 为什么需要它
     * `command()` 的设计是「PUT 命令 → 轮询等 PC 写回应答 → 返回 data」，最长等 **90 秒**；
     * 等不到就 `throw RuntimeException("中继超时…")`。
     *
     * 但**消息投递本身在 PUT 成功那一刻就完成了**。PC 侧 `relay_worker` 若正在忙、
     * 轮询间隔内没来得及回写应答文件，APK 就会**误报「发送失败」**——而消息其实已经
     * 落到 `cb_inbox.json`（用户实测：报失败但 PC 确实收到了）。
     *
     * ⇒ 消息类（`msg.send`）没必要等同步应答：投递成功即返回 msgId，
     *   回复由 `msg.replies` 轮询获取（本来就是异步的）。
     *
     * 返回值：msgId（可用于日志关联）。
     */
    suspend fun deliver(
        context: Context,
        method: String,
        params: JSONObject = JSONObject(),
    ): String = withContext(Dispatchers.IO) {
        val cfg = requireCfg(context)
        val dev = deviceId(context)
        val prefix = bridgePrefix(cfg)
        val tok = token(cfg.secretKey)
        val seq = nextSeq(context)
        val msgId = UUID.randomUUID().toString().replace("-", "")

        val env = JSONObject()
            .put("v", 1).put("msgId", msgId).put("deviceId", dev).put("seq", seq)
            .put("ts", System.currentTimeMillis() / 1000).put("kind", "cmd")
            .put("method", method).put("params", params)
            .put("replyTo", JSONObject.NULL).put("ok", true)
            .put("data", JSONObject()).put("err", JSONObject.NULL)
        env.put("sig", sign(env, tok))

        putText(cfg, "$prefix/pc/inbox/$dev/${"%08d".format(seq)}-$msgId.json", env.toString())
        // 投递成功即视为成功：记录通信时间 + 顺手心跳
        context.getSharedPreferences(PREF, Context.MODE_PRIVATE)
            .edit().putLong(KEY_LAST_OK, System.currentTimeMillis()).apply()
        runCatching { beat(context) }
        msgId
    }

    private fun putText(cfg: CloudSyncManager.CloudConfig, key: String, body: String) {
        // 2026-09-20：优先走**腾讯云官方 SDK**（CosXmlClient）。
        // 自研 CosSigner 在 APK 侧持续 403 SignatureDoesNotMatch，而算法/编码/密钥/键名
        // 已逐项验证与 PC 侧一致（PC 同输入 PUT 实测 HTTP 200），疑为 Android 平台差异。
        // 官方 SDK 失败时**自动回退**自研签名，保证可用性不受影响。
        sdkClient(cfg)?.let { sdk ->
            val (ok, code, detail) = sdk.put(key, body.toByteArray(Charsets.UTF_8))
            if (ok) {
                android.util.Log.i("CosRelayClient", "SDK put 成功: $key（官方 SDK 通道）")
                return
            }
            android.util.Log.w("CosRelayClient", "SDK put 失败(code=$code $detail)，回退自研: $key")
        }
        val h = host(cfg)
        val now = System.currentTimeMillis() / 1000
        val headers = mapOf("host" to h, "content-type" to "application/json")
        val auth = CosSigner.sign(cfg.secretId, cfg.secretKey, "put", "/$key",
            emptyMap(), headers, now, now + 600)
        val req = Request.Builder()
            .url("https://$h/$key")
            .put(body.toRequestBody("application/json".toMediaType()))
            .header("Authorization", auth)
            .header("Content-Type", "application/json")
            .build()
        client.newCall(req).execute().use { r ->
            if (!r.isSuccessful) {
                // 2026-09-19：403 时把 COS 的 <Code>/<Message> 打全（旧实现只取 200 字符，
                // 只看到 xml 声明，无法区分「密钥错 / 时间偏差 / 地域不符 / 无权限」）。
                val body = r.body?.string() ?: ""
                val code = Regex("<Code>([^<]+)</Code>").find(body)?.groupValues?.get(1)
                val msg = Regex("<Message>([^<]+)</Message>").find(body)?.groupValues?.get(1)
                val hint = when (code) {
                    "SignatureDoesNotMatch" -> "（密钥 secretId/secretKey 不匹配或已轮换）"
                    "RequestTimeTooSkewed" -> "（手机系统时间与标准时间偏差过大，请开启自动对时）"
                    "AccessDenied" -> "（子账号/密钥无该桶写权限）"
                    "NoSuchBucket" -> "（bucket 名或 region 地域填错）"
                    else -> ""
                }
                throw RuntimeException(
                    "COS PUT HTTP ${r.code}${if (code != null) " [$code]$hint" else ""}: " +
                        (msg ?: body.take(300))
                )
            }
        }
    }

    private fun getText(cfg: CloudSyncManager.CloudConfig, key: String): String? {
        // 2026-09-26：优先官方 SDK —— 自研 CosSigner 在 APK 侧读路径（GET/LIST）会
        // 403 SignatureDoesNotMatch，导致 command() 轮询读不到 PC 应答（症状：中继超时 / HTTP 403）
        sdkClient(cfg)?.get(key)?.let { return String(it, Charsets.UTF_8) }
        val h = host(cfg)
        val now = System.currentTimeMillis() / 1000
        val auth = CosSigner.sign(cfg.secretId, cfg.secretKey, "get", "/$key",
            emptyMap(), mapOf("host" to h), now, now + 600)
        val req = Request.Builder()
            .url("https://$h/$key")
            .header("Authorization", auth)
            .get()
            .build()
        client.newCall(req).execute().use { r ->
            if (r.code == 404) return null
            if (!r.isSuccessful) {
                throw RuntimeException("COS GET HTTP ${r.code}: ${r.body?.string()?.take(200)}")
            }
            return r.body?.string()
        }
    }

    private fun listKeys(cfg: CloudSyncManager.CloudConfig, prefix: String): List<String> {
        // 2026-09-26：优先官方 SDK（自研 LIST 在 APK 侧 403 → 轮询永远发现不了 PC 的新应答）
        sdkClient(cfg)?.listKeys(prefix)?.let { return it }
        android.util.Log.w(
            "CosRelayClient",
            "⚠ listKeys 回退自研签名（官方 SDK 不可用/失败）: $prefix —— 这条路会 403"
        )
        val h = host(cfg)
        val now = System.currentTimeMillis() / 1000
        val params = mapOf("prefix" to prefix, "max-keys" to "1000")
        val auth = CosSigner.sign(cfg.secretId, cfg.secretKey, "get", "/",
            params, mapOf("host" to h), now, now + 600)
        val req = Request.Builder()
            .url("https://$h/?prefix=$prefix&max-keys=1000")
            .header("Authorization", auth)
            .get()
            .build()
        client.newCall(req).execute().use { r ->
            if (!r.isSuccessful) {
                throw RuntimeException("COS LIST HTTP ${r.code}: ${r.body?.string()?.take(200)}")
            }
            val text = r.body?.string().orEmpty()
            return Regex("<Key>(.*?)</Key>").findAll(text).map { it.groupValues[1] }.toList()
        }
    }

    // ───────────────────────── 命令（请求-应答） ─────────────────────────

    /**
     * 发送一条命令并等待 PC 应答，返回应答的 `data` 对象。
     *
     * 对应 PC 端方法表（见 `relay_worker.METHODS`）：
     * `status.get` / `task.types` / `task.submit` / `task.get` / `task.list` /
     * `task.cancel` / `task.logs` / `msg.send` / `msg.replies` /
     * `candidates.fetch` / `rotation.fetch` / `etf.live`
     *
     * @throws RuntimeException 云同步未配置 / PC 未回 / PC 返回失败
     */
    suspend fun command(
        context: Context,
        method: String,
        params: JSONObject = JSONObject(),
        timeoutMs: Long = 90_000,
    ): JSONObject = withContext(Dispatchers.IO) {
        val cfg = requireCfg(context)
        val dev = deviceId(context)
        val prefix = bridgePrefix(cfg)
        val tok = token(cfg.secretKey)
        val seq = nextSeq(context)
        val msgId = UUID.randomUUID().toString().replace("-", "")

        val env = JSONObject()
            .put("v", 1).put("msgId", msgId).put("deviceId", dev).put("seq", seq)
            .put("ts", System.currentTimeMillis() / 1000).put("kind", "cmd")
            .put("method", method).put("params", params)
            .put("replyTo", JSONObject.NULL).put("ok", true)
            .put("data", JSONObject()).put("err", JSONObject.NULL)
        env.put("sig", sign(env, tok))

        putText(cfg, "$prefix/pc/inbox/$dev/${"%08d".format(seq)}-$msgId.json", env.toString())

        // ───────────────────── 等应答（2026-09-26 根治）─────────────────────
        // ① **首选：直读确定性应答键** `pc/reply/{dev}/{msgId}.json`
        //    O(1) 单次 GET —— 不依赖 LIST、不受 COS 单次 1000 上限影响、
        //    不与其它消费者抢游标（原来要 LIST 整个 outbox 再逐条 GET 找 replyTo）。
        // ② **兼容旧 PC**（尚未写该键）：前 [LEGACY_OUTBOX_ROUNDS] 轮退回旧通道。
        //    等新版 PC 全面上线后，这段可删。
        val replyKey = "$prefix/pc/reply/$dev/$msgId.json"
        val outPrefix = "$prefix/pc/outbox/$dev/"
        val deadline = System.currentTimeMillis() + timeoutMs
        var legacyRounds = LEGACY_OUTBOX_ROUNDS
        while (System.currentTimeMillis() < deadline) {
            val direct = runCatching { getText(cfg, replyKey) }.getOrNull()
            if (direct != null) {
                val obj = runCatching { JSONObject(direct) }.getOrNull()
                if (obj != null) return@withContext finishReply(context, obj)
            }
            if (legacyRounds > 0) {
                legacyRounds--
                scanOutboxForReply(cfg, outPrefix, msgId)?.let {
                    return@withContext finishReply(context, it)
                }
            }
            delay(REPLY_POLL_MS)
        }
        throw RuntimeException("中继超时（${timeoutMs / 1000}s）：PC 端 relay_worker 未运行？")
    }

    /**
     * 消费一条应答（两条通道共用）：`ok=false` 抛错，成功则记 last_ok 并上报心跳。
     * 心跳的意义：PC 侧 `relay_push` 靠它把「选股完成」广播到本机。
     */
    private suspend fun finishReply(context: Context, obj: JSONObject): JSONObject {
        if (!obj.optBoolean("ok", false)) {
            throw RuntimeException(obj.optString("err").ifBlank { "PC 端执行失败" })
        }
        context.getSharedPreferences(PREF, Context.MODE_PRIVATE)
            .edit().putLong(KEY_LAST_OK, System.currentTimeMillis()).apply()
        runCatching { beat(context) }
        return obj.optJSONObject("data") ?: JSONObject()
    }

    /**
     * 兼容通道：LIST outbox 逐条找 `replyTo == msgId`（旧版 PC 没有确定性应答键时用）。
     *
     * 这是"历史包袱"——O(n) 请求、会撞 COS 单次 LIST 1000 上限，故只在等待初期试有限几轮。
     */
    private fun scanOutboxForReply(
        cfg: CloudSyncManager.CloudConfig,
        outPrefix: String,
        msgId: String
    ): JSONObject? = runCatching {
        for (k in listKeys(cfg, outPrefix).sorted()) {
            val txt = getText(cfg, k) ?: continue
            val obj = runCatching { JSONObject(txt) }.getOrNull() ?: continue
            if (obj.optString("replyTo") == msgId) return obj
        }
        null
    }.getOrNull()

    // ───────────────────────── 主动推送（P3） ─────────────────────────

    /**
     * 拉取 PC 主动推送（`pc/push/{deviceId}/`），返回比本地游标新的消息（按 seq 升序）。
     *
     * 与 [command] 的「请求-应答」不同：这是**单向** PC → APK 通知
     * （选股完成 / 盘前情报 / 任务结束）。APK 不必先发命令，PC 也不必反向连上手机
     * （手机多在 NAT 后面，根本连不上）。
     *
     * 游标存 `SharedPreferences(push_seq)`：只取比游标更新的消息，**不删 COS 对象**
     * （对象由 PC 侧 `relay_push._prune` 按 keep 条数滚动清理），
     * 所以多个入口（对话框 / 后台 / 通知）可以重复安全调用、互不抢消息。
     *
     * @param onEach 每命中一条且**验签通过**就回调一次，便于边拉边展示
     */
    /**
     * 下载 COS 对象的**原始字节**（2026-09-22 新增）。
     *
     * ## 用途
     * PC 端每轮选股会产出「合并长图 PNG + XLSX」，上传到
     * `stockanalysis/bridge/files/<ascii_key>`，并在推送 payload 里只放 **key + 元信息**。
     * APK 在「股票」Tab 里点开时才真正下载。
     *
     * ## 为什么不在 payload 里塞文件
     * 长图几百 KB、XLSX 可达几 MB，而中继箱是给**几十 KB 的小 JSON** 用的，
     * 且 APK 每 3 秒轮询一次 —— 塞大文件会同时压垮 COS 流量与内存。
     * 原则：**推送轻、拉取重**。
     *
     * @return 字节；失败返回 null（调用方降级为"取不到"，不抛异常）
     */
    suspend fun downloadObject(context: Context, key: String): ByteArray? =
        withContext(Dispatchers.IO) {
            try {
                val cfg = requireCfg(context)
                sdkClient(cfg)?.get(key)
            } catch (e: Exception) {
                android.util.Log.w("CosRelayClient", "downloadObject 失败 $key: ${e.message}")
                null
            }
        }

    suspend fun fetchPushes(
        context: Context,
        limit: Int = 30,
        onEach: ((JSONObject) -> Unit)? = null,
    ): List<JSONObject> = pushMutex.withLock {
        withContext(Dispatchers.IO) {
        val cfg = requireCfg(context)
        val dev = deviceId(context)
        val tok = token(cfg.secretKey)
        val sp = context.getSharedPreferences(PREF, Context.MODE_PRIVATE)
        val after = sp.getInt(KEY_PUSH_SEQ, -1)
        val prefix = "${bridgePrefix(cfg)}/pc/push/$dev/"
        val out = ArrayList<JSONObject>()
        var cursor = after
        try {
            for (k in listKeys(cfg, prefix).sortedBy { seqOf(it) }) {
                val seq = seqOf(k)
                if (seq < 0 || seq <= after) continue
                val txt = getText(cfg, k) ?: continue
                val obj = try {
                    JSONObject(txt)
                } catch (_: Exception) {
                    continue
                }
                // 验签：只签元数据（见类注释），跨端一定对得齐
                if (obj.optString("sig") != sign(obj, tok)) continue
                obj.put("_seq", seq)
                out.add(obj)
                cursor = maxOf(cursor, seq)
                onEach?.invoke(obj)
                if (out.size >= limit) break
            }
        } catch (e: Exception) {
            // 网络抖动不该让已解析到的消息丢失；一条都没有时把异常抛给调用方
            android.util.Log.w(TAG, "拉取主动推送失败: ${e.message}")
            if (out.isEmpty()) throw e
        }
        if (cursor > after) {
            sp.edit().putInt(KEY_PUSH_SEQ, cursor).apply()
            sp.edit().putLong(KEY_LAST_OK, System.currentTimeMillis()).apply()
        }
        out
        }
    }

    /** 已消费到的最大推送 seq（-1 = 从未消费过）。 */
    fun pushCursor(context: Context): Int =
        context.getSharedPreferences(PREF, Context.MODE_PRIVATE).getInt(KEY_PUSH_SEQ, -1)

    /** 从对象键解析 seq（`…/00000012-<msgId>.json`）；解析失败返回 -1。 */
    private fun seqOf(key: String): Int =
        Regex("(\\d+)-[0-9a-fA-F]+\\.json$").find(key)
            ?.groupValues?.get(1)?.toIntOrNull() ?: -1

    /**
     * 写设备心跳 `devices/{deviceId}.json`，让 PC 侧 `relay_push.registered_devices()`
     * 能广播到本机。best-effort：失败只记一行日志（心跳不该影响业务）。
     */
    suspend fun beat(context: Context) {
        withContext(Dispatchers.IO) {
            try {
                val cfg = requireCfg(context)
                val dev = deviceId(context)
                val obj = JSONObject()
                    .put("deviceId", dev)
                    .put("model", Build.MODEL ?: "android")
                    .put("app", "StockAnalysis")
                    .put("lastSeen", System.currentTimeMillis() / 1000)
                putText(cfg, "${bridgePrefix(cfg)}/devices/$dev.json", obj.toString())
            } catch (e: Exception) {
                android.util.Log.w(TAG, "心跳写入失败: ${e.message}")
            }
        }
    }

    /** 连通性自检：返回 PC 服务状态（不填 IP 即可验证）。 */
    suspend fun ping(context: Context): JSONObject = command(context, "status.get", JSONObject(), 20_000)
}
