package com.chin.stockanalysis.stock.data

import android.content.Context
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.json.JSONObject

/**
 * ## APK ↔ PC 通道（联网中继版，2026-09-13 起不再使用局域网直连）
 *
 * 设计定稿：`docs/bridge-relay-design.md`（彻底取消局域网/IP 模式）。
 *
 * 变更要点：
 * - **不再需要填 IP / 端口 / token**：全部走 [CosRelayClient]（腾讯云 COS 中继），
 *   两端各自联网即可，不要求同一 WiFi、不需要端口映射。
 * - 本类**不再有任何「地址」概念**（旧 `loadHost/saveHost/loadToken/saveToken` 已删除）。
 * - PC 端 HTTP 已降为仅监听 `127.0.0.1`，由 `relay_worker.py` 在中继与本机 API 间搭桥。
 *
 * 使用前需调用一次 [init]（面板/对话框入口处调用即可，幂等）。
 */
object PcBridgeClient {

    /** 候选清单轮询间隔（中继无长轮询，改为定期间隔拉取）。 */
    private const val WATCH_INTERVAL_MS = 30_000L

    /** 主动推送轮询间隔（P3）。60s 足够"选股完成自动到达"，又不费 COS 请求数。 */
    private const val PUSH_INTERVAL_MS = 60_000L

    @Volatile
    private var appCtx: Context? = null

    @Volatile
    private var lastWarnAt = 0L

    /**
     * 限频告警（同一分钟内只打一次）。
     *
     * 2026-09-26：两个轮询循环原先都是 `catch (_: Exception) {}` **完全静默** ——
     * 出问题（403/超时/COS 不可达）时界面上只看到"没反应"，日志里也什么都没有，
     * 这正是之前"远程读取失败"查了很久的间接原因。现在至少留一行可检索的 W。
     */
    private fun warnThrottled(what: String, e: Throwable) {
        val now = System.currentTimeMillis()
        if (now - lastWarnAt < 60_000) return
        lastWarnAt = now
        android.util.Log.w(TAG_BRIDGE, "$what: ${e.javaClass.simpleName}: ${e.message}")
    }

    private const val TAG_BRIDGE = "PcBridgeClient"

    /** 绑定 Application Context（幂等；任意入口调用一次即可）。 */
    fun init(context: Context) {
        if (appCtx == null) appCtx = context.applicationContext
    }

    private fun ctx(): Context = appCtx ?: throw IllegalStateException(
        "PcBridgeClient 未初始化：请先调用 PcBridgeClient.init(context)"
    )

    private suspend fun cmd(method: String, params: JSONObject = JSONObject()): JSONObject =
        CosRelayClient.command(ctx(), method, params)

    // ───────────────────────── 远程控制（C/S）API ─────────────────────────
    // 对应 PC 端方法表 relay_worker.METHODS → AutoQuant/autoquant/data_service.py

    /**
     * 查询远程控制状态。
     * @return JSON 文本 `{ok, server, token, ...}`
     */
    suspend fun remoteStatus(): String = cmd("status.get").toString()

    /** 获取可用任务类型列表，返回 `{types:[...]}` */
    suspend fun taskTypes(): String = cmd("task.types").toString()

    /** 提交远程任务，返回 `{ok, task_id, task}` */
    suspend fun submitTask(taskType: String, params: JSONObject = JSONObject()): String {
        val body = JSONObject()
            .put("task_type", taskType)
            .put("params", params)
            .put("requester", "apk")
            .put("device_id", CosRelayClient.deviceId(ctx()))
        return cmd("task.submit", body).toString()
    }

    /** 查询任务状态，返回 `{id, state, progress, ...}` */
    suspend fun getTask(taskId: String): String =
        cmd("task.get", JSONObject().put("id", taskId)).toString()

    /** 任务列表，返回 `{tasks:[...]}` */
    suspend fun listTasks(state: String? = null): String {
        val body = JSONObject()
        if (state != null) body.put("state", state)
        return cmd("task.list", body).toString()
    }

    /** 取消任务 */
    suspend fun cancelTask(taskId: String): String =
        cmd("task.cancel", JSONObject().put("id", taskId)).toString()

    /** 增量获取任务日志，返回 `{logs:[{ts,line}], cursor, state}` */
    suspend fun taskLogs(taskId: String, cursor: Int): String =
        cmd("task.logs", JSONObject().put("id", taskId).put("cursor", cursor)).toString()

    // ───────────────────────── APK ↔ CodeBuddy 消息桥 ─────────────────────────

    /**
     * 发送消息给 CodeBuddy，返回 `{ok, msg_id}`。
     *
     * ★ 2026-09-21：改用 `deliver()`（**只投递、不等应答**）。
     * 原实现走 `command()` 会最长等 90 秒同步应答，等不到就抛「中继超时」→ UI 报
     * 「发送失败」，但消息其实**已经落到 PC 的 cb_inbox.json**（用户实测踩到）。
     * 消息回复本来就是异步的（由 `fetchMsgReplies` 轮询），不需要同步应答。
     */
    /**
     * 发送消息给 CodeBuddy，返回 `{ok, msg_id}`。
     *
     * ★ 2026-09-21：改用 `deliver()`（**只投递、不等应答**）。
     * 原实现走 `command()` 会最长等 90 秒同步应答，等不到就抛「中继超时」→ UI 报
     * 「发送失败」，但消息其实**已经落到 PC 的 cb_inbox.json**（用户实测踩到）。
     * 消息回复本来就是异步的（由 `fetchMsgReplies` 轮询），不需要同步应答。
     *
     * ★ 2026-09-22 多设备：带上本机 `deviceId`。
     *   多台手机共用一台 PC 时，PC 侧靠它把回复**归属到具体设备**，
     *   否则 A 手机会拉到 B 手机的问答（串台 + 隐私泄露）。
     */
    suspend fun sendMsg(content: String): String {
        val msgId = CosRelayClient.deliver(
            ctx(), "msg.send",
            JSONObject()
                .put("content", content)
                .put("sender", "apk")
                .put("device_id", CosRelayClient.deviceId(ctx())))
        return JSONObject().put("ok", true).put("msg_id", msgId).toString()
    }

    /**
     * 拉取 CodeBuddy 回复，返回 `{ok, after, total, messages:[{content,ts,seq}]}`。
     *
     * ★ 2026-09-22 多设备：带上本机 `deviceId`，PC 侧只返回**本机（或广播）**的回复。
     *   不传则会拿到全部设备共享 outbox 里的所有消息 —— 单设备时无感，
     *   多设备时会看到别人的对话。
     */
    suspend fun fetchMsgReplies(after: Int): String =
        cmd("msg.replies", JSONObject()
            .put("after", after)
            .put("device_id", CosRelayClient.deviceId(ctx()))).toString()

    // ───────────────────────── 数据拉取 ─────────────────────────

    /** 拉取候选清单，返回 JSON 文本；失败抛异常。 */
    suspend fun fetchCandidates(): String = cmd("candidates.fetch").toString()

    // ───────────────────────── 交易风控闸门（2026-09-26）─────────────────────────
    // 单一事实源在 PC（data/trade_guard.json），APK 只是遥控器：
    // 手机改开关/单笔股数/单价上限 → 写 PC → PC 与 APK 的执行层下次读取即生效。

    /** 读取当前风控闸门配置，返回 `{ok, guard:{enabled,dryRun,maxOrderQty,maxOrderPrice,…}}`。 */
    suspend fun guardGet(): String = cmd("guard.get").toString()

    /** 局部更新风控闸门（只传要改的键），返回更新后的完整配置。 */
    suspend fun guardSet(patch: JSONObject): String = cmd("guard.set", patch).toString()

    // 2026-11-20：实盘三闸（手机远程页紧急停手，PC data/_live_trade_flags.json 单一事实源）
    /** 读实盘三闸状态，返回 `{ok, gates:{TRADE_LIVE,sub:{...},effective:{...}}}`。 */
    suspend fun gateGet(): String = cmd("gate.get").toString()

    /** 写实盘闸（紧急停手传全 False），返回更新后的状态。 */
    suspend fun gateSet(patch: JSONObject): String = cmd("gate.set", patch).toString()

    /** 拉取板块轮动清单，返回 JSON 文本；失败抛异常。 */
    suspend fun fetchRotation(): String = cmd("rotation.fetch").toString()

    /** 拉取 ETF 选股名单，返回 JSON 文本；失败抛异常。 */
    suspend fun fetchEtfLive(): String = cmd("etf.live").toString()

    /**
     * 候选清单变更监听：中继无长轮询，改为每 [WATCH_INTERVAL_MS] 拉取一次，
     * 内容变化时回调 `onNew(json)`；返回可取消的 Job。
     */
    fun watch(scope: CoroutineScope, onNew: (String) -> Unit): Job {
        val job = SupervisorJob()
        return scope.launch(job) {
            var last = ""
            while (isActive) {
                try {
                    val json = cmd("candidates.fetch").toString()
                    if (json != last) {
                        last = json
                        onNew(json)
                    }
                } catch (e: Exception) {
                    // 2026-09-26：不再完全静默 —— 静默会把真因藏住（用户报"远程读取失败"时
                    // 这里曾把 403/超时全吞掉）。改成限频一行，便于排障又不刷屏。
                    warnThrottled("候选轮询失败", e)
                }
                delay(WATCH_INTERVAL_MS)
            }
        }
    }

    // ───────────────────────── PC → APK 主动推送（P3） ─────────────────────────

    /**
     * 拉取 PC 主动推送（选股完成 / 盘前情报 / 任务结束）。
     *
     * 与 [watch] 的「APK 主动问、PC 才答」互补：这类消息是 PC 侧**主动**写进
     * `pc/push/{deviceId}/` 的，APK 打开就能看到，不必等下一次轮询窗口。
     * 每条含 `title` / `content` / `payload`，`_seq` 是本地注入的序号。
     */
    suspend fun fetchPushes(limit: Int = 30, onEach: ((JSONObject) -> Unit)? = null): List<JSONObject> =
        CosRelayClient.fetchPushes(ctx(), limit, onEach)

    /** 已消费到的最大推送 seq（-1 = 从未消费）。 */
    fun pushCursor(): Int = CosRelayClient.pushCursor(ctx())

    /** 上报设备心跳（best-effort），让 PC 知道本机可推送。 */
    suspend fun beat() = CosRelayClient.beat(ctx())

    /**
     * 主动推送监听：按 [PUSH_INTERVAL_MS] 轮询 `pc/push/`，有新消息就回调。
     *
     * 与 [watch] 的差别：本方法**只在新消息到达时**回调（游标驱动），
     * 不会因为内容不变而重复触发，适合做"选股完成自动到达"的入口。
     *
     * @return 可取消的 Job
     */
    fun watchPushes(scope: CoroutineScope, onPush: (List<JSONObject>) -> Unit): Job {
        val job = SupervisorJob()
        return scope.launch(job) {
            // 启动即报一次心跳，PC 侧才知道本机可推送
            runCatching { beat() }
            while (isActive) {
                try {
                    val list = fetchPushes()
                    if (list.isNotEmpty()) onPush(list)
                } catch (e: Exception) {
                    warnThrottled("推送轮询失败", e)
                }
                delay(PUSH_INTERVAL_MS)
            }
        }
    }

    /** 连通性自检：返回 PC 服务状态（不填 IP 即可验证）。 */
    suspend fun ping(): JSONObject = CosRelayClient.ping(ctx())
}
