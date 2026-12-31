package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.util.Log
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.widget.EditText
import android.widget.HorizontalScrollView
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import com.chin.stockanalysis.stock.data.CosRelayClient
import com.chin.stockanalysis.stock.data.PcBridgeClient
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

/**
 * 远程控制面板（C/S · APK 客户端 · 可复用 View）
 *
 * 同一套面板可内嵌（RemoteControlDialog 已于 2026-11-08 清理）：
 * - MainActivity 底部「📡 远程」Tab（RemoteTabFragment）
 * - StrategyImportFragment「🎛 远程」卡片（compact=true）：数据→PC参数 页
 *
 * ## 布局（2026-09-22 精简版）
 * 1. `🌐 远程控制` 标题 + 中继状态（`设备ID · 同步时间 MM-dd HH:mm:ss`）+ 测试中继连接
 * 2. 快捷任务（预设控件，一键与 PC 端 exe 沟通）
 * 3. **三个 Tab**（各一套独立滚动容器，内容完全隔离）：`对话 股票 日志`，
 *    行尾是 `🗑 清空`（二次点击确认；与 Tab 同基线对齐）
 * 4. 输入框 + 发送（置于会话区**下方**）
 * 5. 任务区块（**底部常驻，默认隐藏**，仅在真有任务时显示）
 *
 * > ⚠️ 2026-09-22 由 5 个 Tab 减到 3 个：行内是固定高度横向 LinearLayout，
 * > 5 个 Tab 的总宽已超常见屏宽，把行尾 `weight=1f` 的柔性间距压成 0，
 * > **「清空」被挤出屏幕右侧**（用户反馈"清空控件没有显示"）。
 *
 * ## Tab 职责（各司其职）
 * - **对话** = 结论：`我 ↔ CodeBuddy` 的双向问答，一行摘要
 * - **股票** = ★ 选到的股票：PC 推送的选股结果，本地持久化（2026-09-22 新增）
 * - **日志** = 过程：仅 PC 端 exe 任务输出（`🖥`）
 * - ~~**任务**~~ = 移出 Tab，改**底部按需显示**（含「取消」，不能删）
 * - ~~**全部**~~ = 移出 Tab；容器仍保留并照常累积（内部排查用时间线），只是不显示
 *
 * ## 消息来源（刻意区分）
 * - `我:` —— 本机发出（右对齐绿气泡）
 * - `CodeBuddy:` —— PC 端 AI 回复（左对齐浅绿气泡）
 * - `🖥` —— PC 端 exe 任务日志（左对齐深色条，带时间戳）
 * - `🎯` —— 选股结果（左对齐蓝字浅蓝底；完整卡片在「股票」Tab）
 *
 * ## PC → APK 推送消费
 * `startMsgPolling()` 每 3 秒拉一次 `PcBridgeClient.fetchPushes()`（`pc/push/{deviceId}/`），
 * 按 `kind` 分流：`candidates/stock/picks` → 「股票」Tab；其余 → 「对话」一行摘要。
 * `fetchPushes` 自带 seq 游标，已消费的不会重复回来。
 *
 * 连接走**联网中继**（`CosRelayClient`，纯 COS）：无需填 IP / Token，两端联网即可。
 */
class RemoteControlPanel(context: Context, private val compact: Boolean = false) :
    LinearLayout(context) {

    private val density = context.resources.displayMetrics.density
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var pollJob: Job? = null
    private var msgPollJob: Job? = null

    private var statusTv: TextView? = null
    private var syncTv: TextView? = null   // 设备·同步时间文本（2026-09-24 起作为「快捷任务」区标题常驻显示）

    // 会话区（对话 / 日志 / 全部 / 任务 —— 四个 Tab 各自一套独立滚动容器）
    private var msgInput: EditText? = null
    private var lastReplySeq = prefs().getInt(PREF_SEQ, 0)

    /** Tab 类别 -> 该 Tab 的滚动容器 / 内容盒子。四者互不干扰，各自保留滚动位置。 */
    private val chatScrolls = mutableMapOf<String, ScrollView>()
    /** ★ bodyHost 的**直接子 View**（横向滚动容器，带 weight=1）。
     *  切 Tab 时必须连同它一起 GONE，否则 4 个容器会一直平分 bodyHost 高度。 */
    private val chatHosts = mutableMapOf<String, HorizontalScrollView>()
    private val chatBoxes = mutableMapOf<String, LinearLayout>()
    private val filterTabs = mutableMapOf<String, TextView>()
    /** Tab 上的计数（对话=N / 日志=N / 全部=N / 任务=N） */
    private val tabLabels = mutableMapOf<String, String>()
    private val tabCounts = mutableMapOf<String, Int>()
    private var chatFilter = CAT_CHAT

    /** 回放历史时置位：此期间的 addMsgRow 不再重复落盘（否则会自我叠加） */
    private var restoring = false

    /** 「正在分析 ...」占位行的 view 引用（结果到达时原地更新，不新增一条）。 */
    private var pendingAnalysisRefs: MutableList<TextView>? = null

    private companion object {
        const val CAT_CHAT = "chat"   // 对话（我 / CodeBuddy）
        const val CAT_LOG = "log"     // PC 端 exe 任务日志
            const val CAT_ALL = "all"     // 全部（对话+日志的完整时间线）
        const val CAT_TASK = "task"   // 任务列表（原底部区块，已收编为 Tab）
        const val CAT_STOCK = "stock" // ★ 选到的股票（2026-09-22 新增，持久化保存选股结果）

        /** PC 端日志行的来源标签（exe 侧输出；CodeBuddy 的回复走 CAT_CHAT）。 */
        const val PC_LOG_PREFIX = "🖥"

        /** 「股票」Tab 的来源标签；PC 推送的选股结果用它标记。 */

        /** 占位气泡前缀：APK 据此识别「正在执行」占位行，结果到达时原地替换。
         *  ★ 2026-10-07 两段式状态：PC 回「执行{任务名}任务（真正执行）」作为占位，
         *    并以 endsWith("（真正执行）") 精确识别；「收到{任务名}任务（命令到达）」为普通消息。 */
        const val PC_ANALYZING = "执行"
        const val STOCK_PREFIX = "🎯"

        /**
         * PC → APK 推送里代表「选股结果」的 kind 取值。
         * `relay_push.py` 定义的语义：notice / candidates / intel / signal；
         * 选股命中 `candidates`，另兼容 `stock`、`picks` 以防 PC 侧后续改名。
         */
        val STOCK_KINDS = setOf("candidates", "stock", "picks", "pick")

        /** 「对话」Tab 一行结论的最大字数；超出则折叠，完整内容转入「日志」。 */
        const val CHAT_SUMMARY_MAX = 60

        // ── 聊天记录持久化（跨 Dialog 开关 / 跨进程重启保留）──
        private const val TAG = "RemoteControlPanel"

        const val PREF_FILE = "remote_control"
        const val PREF_HISTORY = "history"
        const val PREF_SEQ = "reply_seq"
        // 注：PC 推送的已读游标由 CosRelayClient 内部维护（KEY_PUSH_SEQ），
        //     本面板不另存，避免两处游标不一致导致漏消费或重复消费。
        const val PREF_STOCKS = "stocks"        // ★ 选股结果单独持久化（不与会话共用上限）
        const val PREF_LAST_PURGE = "last_purge_day"
        const val HISTORY_MAX = 300      // 超过则丢弃最旧的，避免无限膨胀
        const val STOCK_MAX = 500        // 「股票」Tab 最多保留的条数
        // 跨日环形缓存：每日自动清空(PREF_HISTORY/PREF_STOCKS)时保留最近 N 条，
        // 让「对话/日志/推送明细/精选」跨天仍有内容（手动清空仍会清掉）。
        const val PREF_PUSH_CACHE = "push_cache"
        const val PUSH_CACHE_MAX = 300
        const val PREF_STOCK_CACHE = "stock_cache"
        const val STOCK_CACHE_MAX = 500
        // 2026-11-13：跨日清空窗口改为「次日早上 8:00~9:00」。
        // 原实现一过 00:00 打开面板就清（今天 00:15 那次），凌晨/早盘前用户看不到昨夜推送。
        const val PURGE_HOUR_START = 8
        const val PURGE_HOUR_END = 9

        /**
         * 手机上**内联显示**的关键列（按名在表头里定位）。
         *
         * 2026-11-07 用户口径：所有股票表统一按 `_useful_cols.COLS` 19 列展示，
         * 但 36 列归档表仍保留（它是 PC 侧 csv_meta 的数据源）→ 双轨兼容：
         * 命中 >=4 个 19 列列名就用新列组，否则回落到旧归档列组。
         * 手机上横着放会滚到看不见「名称」，故内联只放最常扫的几列，
         * **点行**再看全部字段；两组都找不到时兜底前 8 列。
         */
        val TABLE_INLINE_COLS_19 = listOf(
            "名称", "代码", "成本", "低吸", "高抛", "振幅%", "仓位建议/止损", "距60日高", "入选理由"
        )
        val TABLE_INLINE_COLS = listOf(
            "股票名称", "代码", "主力成本", "机构股", "国家队", "PE静", "距60日高", "今日", "备注"
        )

        /**
         * Tab 展示顺序（2026-09-22 精简为 3 个）。
         *
         * ## 为什么从 5 个减到 3 个
         * Tab 行是**固定高度、横向 LinearLayout**，各 Tab 均为 `WRAP_CONTENT`。
         * 5 个 Tab 的总宽已超过常见手机屏宽，行尾那个 `weight=1f` 的柔性间距被压成 0，
         * **「🗑 清空」被挤出屏幕右侧 → 用户反馈"清空控件没有显示"**。
         * 减到 3 个后留白充足，清空稳定可见（这是本次改动的直接目的）。
         *
         * - 「任务」→ 2026-10-28 用户口径：底部「共 N 个任务（最近）| 中继」区块**整体删除**
         *   （连同 taskBlock / taskListBox / taskCard / refreshTasks）。提交任务的即时反馈
         *   改由命令页顶部一行轻量 statusTv 承载。
         * - 「全部」→ 容器保留并照常累积（完整时间线，内部排查用），只是不再显示。
         */
        val TAB_ORDER = listOf(CAT_CHAT, CAT_STOCK, CAT_LOG)

        /**
         * 不占 Tab 位、但容器必须存在以承接写入的分类。
         * 若容器不存在，`addTo(CAT_ALL, …)` 的时间线会静默丢失（后续排查无据可查）。
         */
        val HIDDEN_CATS = listOf(CAT_ALL)
    }

    private fun prefs() =
        context.applicationContext.getSharedPreferences(PREF_FILE, Context.MODE_PRIVATE)

    private fun Int.dp() = (this * density + 0.5f).toInt()

    init {
        orientation = LinearLayout.VERTICAL
        // 联网中继需要 Application Context（PC 地址/token 均已废弃，无需用户填写任何地址）
        PcBridgeClient.init(context)
        // buildView() 内部已把子视图 addView 到 this（root），这里不能再 addView 返回值，
        // 否则会把自己添加为自己，形成父子循环引用 → resetResolvedLayoutDirection 无限递归 → StackOverflowError
        buildView()
        // 2026-11-13：跨日清空只在次日早上 8:00~9:00 窗口执行；清空后 restoreHistory
        // 会自动从跨日环形缓存回放最近记录，面板不会突然变空。
        dailyPurge()
        restoreHistory()   // 恢复上一次的聊天/日志记录（2026-09-21：不要每次打开都从零开始）
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        startMsgPolling()
    }

    override fun onDetachedFromWindow() {
        shutdown()
        super.onDetachedFromWindow()
    }

    /** 供 Dialog dismiss 时显式回收协程 */
    fun shutdown() {
        pollJob?.cancel()
        msgPollJob?.cancel()
        scope.cancel()
    }

    private fun buildView(): View {
        val root = this

        // ── 顶部头部：标题「🌐 远程控制  🔗 中继连接」──
        // 2026-09-24 用户：标题含双连接标识；「测试中继连接」按钮按用户要求删除（连接状态改由下方 syncTv 常驻显示）。
        // 测试按钮上提到标题行；设备/同步文本「没必要」单独显示（连接结果走 Toast + 任务区 statusTv）。
        val cfgBox = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(12.dp(), 6.dp(), 12.dp(), 6.dp())
            setBackgroundColor(0xFFEDE7F6.toInt())
        }
        val headRow = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        if (compact) {
            headRow.addView(TextView(context).apply {
                text = "🌐 远程控制   🔗 中继连接"
                textSize = 15f
                setTextColor(0xFF4527A0.toInt())
                setTypeface(null, Typeface.BOLD)
                }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                    rightMargin = 8.dp()
                })
            }
            cfgBox.addView(headRow)
        root.addView(cfgBox)

        // ── 2026-10-28 用户口径：远程页拆成三页 ──
        //   ①「命令」= 快捷任务 + 风控闸门 + 会话区（原全部内容）
        //   ②「下载」= PC→APK 各数据包（选股候选/复盘/统计/股息/参数/行情库/量化持仓）
        //   ③「下载」= PC→APK 各数据包（选股候选/复盘/统计/股息/参数/行情库/量化持仓）
        // 原来散落在工作台各页的「☁ 云同步」与「我的」页「云端数据同步」分区统一收口到这里。
        val cmdPage = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
        fun mkPage() = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
        }
        val uploadPage = mkPage()
        val downloadPage = mkPage()
        val pageBar = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(12.dp(), 6.dp(), 12.dp(), 6.dp())
            setBackgroundColor(0xFFF3E5F5.toInt())
        }
        fun mkSwitch(t: String) = TextView(context).apply {
            text = t; textSize = 12.5f; gravity = Gravity.CENTER
            setPadding(12.dp(), 5.dp(), 12.dp(), 5.dp())
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { rightMargin = 6.dp() }
        }
        val switchCmd = mkSwitch("⚡ 消息")
        val switchUp = mkSwitch("📤 上传")
        val switchDown = mkSwitch("📥 下载")
        val pages = listOf(cmdPage, downloadPage, uploadPage)
        val switchViews = listOf(switchCmd, switchDown, switchUp)
        fun applyPage(idx: Int) {
            pages.forEachIndexed { i, v -> v.visibility = if (i == idx) View.VISIBLE else View.GONE }
            switchViews.forEachIndexed { i, v ->
                val on = i == idx
                v.background = rnd(if (on) 0xFF4527A0.toInt() else 0xFFDDDDDD.toInt(), 12.dp())
                v.setTextColor(if (on) Color.WHITE else 0xFF4527A0.toInt())
            }
        }
        switchViews.forEachIndexed { i, v -> v.setOnClickListener { applyPage(i) } }
        switchViews.forEach { pageBar.addView(it) }
        // 2026-11-12 用户口径：远程页默认停在「📥 下载」（pages[1]），不再默认「⚡ 命令」
        applyPage(1)
        root.addView(pageBar, LinearLayout.LayoutParams(MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        root.addView(cmdPage, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        root.addView(uploadPage, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        root.addView(downloadPage, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        uploadPage.addView(buildSyncPage(upload = true))
        downloadPage.addView(buildSyncPage(upload = false))

        // ── 快捷任务按钮 ──
        val quick = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(12.dp(), 8.dp(), 12.dp(), 8.dp())
        }
        // 2026-09-24：原「快捷任务（预设控件，一键与 exe 沟通）」标题，按用户要求改为
        // 「常驻的设备·同步时间」文本（syncTv）——连接状态随时可见；下方按钮仍是一键与 exe 沟通。
        syncTv = TextView(context).apply {
            text = syncStatusText()
            textSize = 13f
            setTextColor(0xFF4527A0.toInt())
            setTypeface(null, Typeface.BOLD)
        }
        quick.addView(syncTv)
        // 2026-11-24 用户重做：紧凑网格 2行×3列 —— 选股/加仓/减仓/紧急停手/一键清仓
        // 实盘由PC+QMT决定，这里只发操作意图；加仓/减仓弹持仓选择+数量
        val grid = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(8.dp(), 6.dp(), 8.dp(), 6.dp())
        }
        fun cmdBtn(label: String, color: Int, action: () -> Unit): TextView =
            TextView(context).apply {
                text = label; textSize = 12.5f; setTextColor(Color.WHITE)
                gravity = Gravity.CENTER; setPadding(10.dp(), 4.dp(), 10.dp(), 4.dp())
                minHeight = 0; minimumHeight = 0; minWidth = 0; minimumWidth = 0
                background = rnd(color, 8.dp())
                setOnClickListener { v ->
                    v.isEnabled = false
                    (v as TextView).background = rnd(0xFF90A4AE.toInt(), 8.dp())
                    action()
                    v.postDelayed({
                        v.isEnabled = true
                        v.background = rnd(color, 8.dp())
                    }, 1200)
                }
            }
        val row1 = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
        row1.addView(cmdBtn("📊 选股", 0xFF00838F.toInt()) { submit("select.run") },
            LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { rightMargin = 4.dp() })
        row1.addView(cmdBtn("➕ 加仓", 0xFF2E7D32.toInt()) { showTradeDialog("buy") },
            LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { rightMargin = 4.dp() })
        row1.addView(cmdBtn("➖ 减仓", 0xFFEF6C00.toInt()) { showTradeDialog("sell") },
            LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        grid.addView(row1)
        val row2 = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, 6.dp(), 0, 0)
        }
        row2.addView(cmdBtn("🛑 紧急停手", 0xFFC62828.toInt()) { submit("trade.emergency_stop") },
            LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { rightMargin = 4.dp() })
        row2.addView(cmdBtn("🗑 一键清仓", 0xFFB71C1C.toInt()) { submit("trade.close_all") },
            LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { rightMargin = 4.dp() })
        // 2026-11-25 用户要求：锁仓/解锁（锁定=程序完全不碰，防止误操作）
        row2.addView(cmdBtn("🔒 锁仓/解锁", 0xFF6A1B9A.toInt()) { showLockDialog() },
            LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        grid.addView(row2)
        // 第3行：同步持仓（操作前拉最新PC/QMT持仓，避免基于陈旧数据决策）
        val row3 = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, 6.dp(), 0, 0)
        }
        row3.addView(cmdBtn("📋 同步持仓", 0xFF00838F.toInt()) { submit("holdings.sync") },
            LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { rightMargin = 4.dp() })
        row3.addView(cmdBtn("🔄 刷新数据", 0xFF455A64.toInt()) { submit("data.refresh") },
            LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        grid.addView(row3)
        quick.addView(grid)
        cmdPage.addView(quick)

        // ── 🛡 交易风控闸门（2026-09-26 用户需求）──
        //    单一事实源在 PC（data/trade_guard.json，smalltools/_trade_guard.py），
        //    这里只是遥控器：改完保存即写 PC，PC/APK 执行层下次读取即生效。
        // 2026-11-24 用户要求：删除实盘闸/风控闸（实盘由PC+QMT决定），只保留操作按钮

        // ── 💬 会话区（微信/QQ 气泡式：对话记录 + PC 端 exe 日志；输入框在下方） ──
        val msgPanel = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(8.dp(), 6.dp(), 8.dp(), 6.dp())
            setBackgroundColor(0xFFF2F3F5.toInt())
        }
        // ── 三个 Tab（2026-09-22 精简）：内容**完全隔离**，各自一套容器 ──
        //   对话 = 我 ↔ CodeBuddy 的双向问答（结论，一行摘要）
        //   股票 = ★ 选到的股票（PC 推送的选股结果，本地持久化）
        //   推送明细 = 仅 PC 端推送明细（选股/情报/复盘等，🖥），不含聊天
        //   守护日志 = PC 守护 stdout（独立中继下发，不进推送明细/全部）
        //
        // 「任务」「全部」已移出 Tab 行（见 TAB_ORDER 注释：5 个 Tab 会把行尾
        // 「清空」挤出屏幕）。Tab 内边距同时从 14dp 收到 11dp，进一步留出余量，
        // 保证窄屏（320dp）下「清空」也完整可见。
        val tabs = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        // 2026-10-29 用户口径：Tab 文案改短（对话 / 精选 / 推送明细 / 日志），
        // 全部纯文字不带图标；文字后的条数徽标保留（"$label N"）。
        listOf(
            "对话" to CAT_CHAT,
            "精选" to CAT_STOCK,
            "推送明细" to CAT_LOG,
        ).forEach { (label, cat) ->
            tabs.addView(TextView(context).apply {
                text = "$label 0"
                textSize = 12f
                gravity = Gravity.CENTER
                setPadding(11.dp(), 4.dp(), 11.dp(), 4.dp())
                background = rnd(0xFFDDDDDD.toInt(), 12.dp())
                tabLabels[cat] = label
                tabCounts[cat] = 0
                filterTabs[cat] = this
                setOnClickListener { setChatFilter(cat) }
            }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                rightMargin = 6.dp()
                bottomMargin = 4.dp()
            })
        }
        // ── 🗑 清空：放在 Tab 行末尾（清空会话+选股记录，不动「任务」）──
        tabs.addView(View(context), LinearLayout.LayoutParams(0, 1, 1f))   // 柔性间距，把它推到最右
        var clearArmed = false
        tabs.addView(TextView(context).apply {
            text = "清空"
            textSize = 12f
            gravity = Gravity.CENTER
            setPadding(10.dp(), 4.dp(), 10.dp(), 4.dp())
            setTextColor(0xFFC62828.toInt())
            background = rnd(0xFFFFEBEE.toInt(), 12.dp())
            setOnClickListener {
                // 防误触：第一次点击进入「待确认」状态，3 秒内再点一次才真正清空
                if (!clearArmed) {
                    clearArmed = true
                    text = "再点确认"
                    postDelayed({ clearArmed = false; text = "清空" }, 3000)
                    return@setOnClickListener
                }
                clearArmed = false
                text = "清空"
                clearHistory()
                Toast.makeText(context, "已清空（任务列表保留）", Toast.LENGTH_SHORT).show()
            }
            // ★ 2026-09-22 修正「清空偏下」：Tab 行是 CENTER_VERTICAL 居中，而各 Tab
            //   都带 bottomMargin=4dp，唯独清空没有 → 它的盒子比 Tab 矮 4dp，居中时
            //   整体下移 2dp，肉眼看着就比 Tab 低一截。补上同样的 bottomMargin 即对齐。
            includeFontPadding = false          // 去除字体上下留白，基线再准一点
        }, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply {
            bottomMargin = 4.dp()
            gravity = Gravity.CENTER_VERTICAL
        })
        msgPanel.addView(tabs)

        // 每个 Tab 一套**独立的** ScrollView + 内容盒：各自累积、各自保留滚动位置，
        // 同一时刻只显示当前 Tab 的那一个 —— 内容真正隔离，不会互相挤到一起。
        val bodyHost = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            // 兜底：若上层容器给的是 UNSPECIFIED（部分嵌入式宿主 / 键盘弹起瞬间），
            // LinearLayout 的 weight 会失效，内容区会塌成一小条。给一个屏高 35% 的下限，
            // 保证「Tab 标题行 → 输入框」之间始终有一整块可见区域。
            minimumHeight = maxOf(240.dp(), (resources.displayMetrics.heightPixels * 0.35f).toInt())
        }
        // 2026-10-29 用户口径：会话区要能**上下 + 左右**滚（表格行/日志行超宽时滑到最右看全）。
        // 结构 = HorizontalScrollView(横) > ScrollView(竖) > box(内容)。
        // box 的 minimumWidth = 屏宽 - 左右 padding：默认正好贴满整屏（观感不变），
        // 只有内容超宽时才横向溢出 → 此时才有左右滚动。
        val bodyMinWidth = resources.displayMetrics.widthPixels - 12.dp()
        TAB_ORDER.forEach { cat ->
            val sv = ScrollView(context).apply {
                isFillViewport = true
                isVerticalScrollBarEnabled = true
                setBackgroundColor(Color.WHITE)
            }
            val box = LinearLayout(context).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(6.dp(), 6.dp(), 6.dp(), 6.dp())
                minimumWidth = bodyMinWidth
                // 2026-11-01 用户口径：对话内容要「下移」贴在底部（像微信），
                // 内容不足一屏时从底部往上堆，而不是孤零零挂在这块区域的最上面。
                gravity = Gravity.BOTTOM
            }
            sv.addView(box, ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ))
            // 让内容盒至少和可视区一样高，配合 gravity=BOTTOM 才能真正沉底。
            // ★ 2026-11-05：原来只在 sv.post{} 里同步一次，切 Tab / 键盘弹出 / 高度变化后
            //   box.minimumHeight 还停在旧值（甚至旧值只有 1/4 屏），内容就沉不到真正的底部。
            //   改成长监听：任何一次布局高度变化都对齐到当前可视高度。
            sv.addOnLayoutChangeListener { v, _, _, _, _, _, _, _, _ ->
                val h = v.height
                if (h > 0 && box.minimumHeight != h) {
                    v.post { if (box.minimumHeight != h) box.minimumHeight = h }
                }
            }
            val hsv = HorizontalScrollView(context).apply {
                isFillViewport = true
                isHorizontalScrollBarEnabled = true
                // ★ 初始就只留当前 Tab 可见；否则 4 个 weight=1 的容器会平分高度
                visibility = if (cat == chatFilter) View.VISIBLE else View.GONE
                addView(sv, ViewGroup.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.MATCH_PARENT
                ))
            }
            chatScrolls[cat] = sv
            chatHosts[cat] = hsv
            chatBoxes[cat] = box
            bodyHost.addView(hsv, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        }
        // 隐藏容器：不进 bodyHost（不占显示），但必须存在以承接写入 —— 否则
        // 「全部」时间线会在 addTo 时静默丢弃，出问题时无从追溯。
        HIDDEN_CATS.forEach { cat ->
            chatBoxes[cat] = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
        }
        // 2026-11-01 用户口径：「推送明细 / 日志」区太矮，看不清。
        // compact（嵌在设置页卡片里）原来写死 160dp → 改为按屏高 40%（最少 260dp）；
        // 非 compact（远程页 / 全屏 Dialog）继续用 weight 吃掉全部剩余空间。
        val compactBodyH = maxOf(260.dp(), (resources.displayMetrics.heightPixels * 0.40f).toInt())
        msgPanel.addView(
            bodyHost,
            LinearLayout.LayoutParams(MATCH_PARENT, if (compact) compactBodyH else 0, 1f)
        )
        renderTabs()

        // 输入行：放在会话区**下方**，与微信/QQ 一致
        val inputRow = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        msgInput = EditText(context).apply {
            hint = "输入指令…（发送后由 PC 处理并回复）"
            textSize = 13f
            setSingleLine(false)
            maxLines = 3
        }
        inputRow.addView(msgInput, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        inputRow.addView(TextView(context).apply {
            text = "发送"
            textSize = 13f
            setTextColor(Color.WHITE)
            gravity = Gravity.CENTER
            setPadding(16.dp(), 8.dp(), 16.dp(), 8.dp())
            background = rnd(0xFF2E7D32.toInt(), 6.dp())
            setOnClickListener { sendToCodeBuddy() }
        }, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            leftMargin = 6.dp()
        })
        // ★ 2026-11-06 用户口径：「输入框(发送)」与底部「对话/远程/股票/量化选股/我的」之间
        //   有一块空白 → 输入框要下移贴底。
        //   原顺序：msgPanel(weight) 内 tabs → bodyHost(weight) → inputRow，
        //   之后 cmdPage 还有一个**空 statusTv 常占一行**；weight 链一旦在 AT_MOST 测量下失效
        //   （键盘弹起 / 嵌入式宿主），inputRow 就被钉在屏高中部，下方整片留白。
        //   现改为：statusTv 提到 msgPanel 顶部做轻量状态行，inputRow 脱离 msgPanel 的 weight 链、
        //   作为 cmdPage 最后一个子 View，由 msgPanel(weight) 把剩余空间吃满 → 必然贴页面底部。
        val st = TextView(context).apply {
            setPadding(14.dp(), 1.dp(), 14.dp(), 1.dp())
            textSize = 11f
            setTextColor(0xFF546E7A.toInt())
            text = ""
        }
        statusTv = st
        msgPanel.addView(st, 0, LinearLayout.LayoutParams(
            MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ))
        cmdPage.addView(msgPanel, LinearLayout.LayoutParams(MATCH_PARENT, 0, if (compact) 1f else 2f))
        cmdPage.addView(inputRow, LinearLayout.LayoutParams(
            MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT
        ).apply { topMargin = 6.dp() })

        // 注1：原先这里还有一个独立的深色「日志区」—— 已并入会话区，成为「日志」Tab。
        // 注2：「任务」原收编为 Tab，2026-09-22 因 Tab 行溢出而回归底部，改为按需显示。
        return root
    }

    /**
     * 📥 同步中心（2026-10-28 用户口径）。
     *
     * 背景：原来「☁ 云同步」按钮散落在工作台选股页/持仓页、复盘页、股息页，
     * 用户觉得乱。现在统一收到远程页第 2 页：
     * - **PC → APK**：各数据包一键下载（选股候选/复盘/统计/高股息/参数/行情库/量化持仓）
     * - **APK → PC**：只上传值得做对比的 6 类（选股、做T、持仓、回测、AI精选、高股息自算）
     */
    /**
     * 🔒 锁定/解锁持仓（2026-11-14 用户需求：远程命令页也要能改）。
     *
     * 直接写 `real_positions.is_core`（与「★ 核心仓」勾选同一字段），**不经过 PC** ——
     * 即使 PC 没开也能立刻让执行器停下：`AutoTradeExecutor` 的止损止盈 / 做T / 超限削仓
     * 三处都读 isCore（见 lockedBare()）。
     */
    /**
     * 2026-11-24：加仓/减仓命令弹窗。
     * 手输代码+数量（PC 是持仓事实源），发 PC 同步命令；实盘由PC+QMT决定。
     * 支持 1/5~4/5 快捷比例（按 PC 持仓自动算）。
     */
    /**
     * 2026-11-24 用户要求：加仓/减仓【弹QMT持仓表格】，不用手输代码。
     * 数据源 = PC 推送到本地 Room 的 qmt_live 账户持仓（股票名称+代码+数量）。
     * 选中股票 → 输入加仓数量 或 选减仓比例 → 发 PC 命令（实盘由PC+QMT决定）。
     */
    private fun showTradeDialog(side: String) {
        val ctx = context.applicationContext
        val isBuy = side == "buy"
        // 异步读 QMT 持仓（Room DAO 是 suspend，必须在 IO 线程）
        CoroutineScope(Dispatchers.IO).launch {
            val pos = try {
                val dao = com.chin.stockanalysis.stock.database.StockDatabase
                    .getInstance(ctx).realPositionDao()
                val qmt = dao.getAllActiveByAccount(
                    com.chin.stockanalysis.strategy.trade.HoldingsAccountStore.ID_QMT_LIVE)
                // QMT 无持仓时回退到全部持仓（用户可能还没同步 QMT）
                (if (qmt.isNotEmpty()) qmt else dao.getAllActive()).filter { it.quantity > 0 }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    Toast.makeText(context, "读持仓失败: ${e.message}", Toast.LENGTH_SHORT).show()
                }
                return@launch
            }
            withContext(Dispatchers.Main) {
                if (pos.isEmpty()) {
                    Toast.makeText(context, "暂无持仓，请先同步PC/QMT持仓", Toast.LENGTH_SHORT).show()
                    return@withContext
                }
                // 表格化列表：名称(代码) + 持仓数量 —— 用户一眼看到有什么票、多少股
                val rows = pos.map { p ->
                    "${p.stockName.padEnd(8)} ${p.stockCode.takeLast(6)}  ×${p.quantity}股"
                }.toTypedArray()
                val qtyEt = EditText(context).apply {
                    inputType = android.text.InputType.TYPE_CLASS_NUMBER
                    hint = if (isBuy) "加仓数量（股）" else "减仓数量（股，或选下方比例）"
                }
                val container = LinearLayout(context).apply {
                    orientation = LinearLayout.VERTICAL
                    setPadding(12.dp(), 6.dp(), 12.dp(), 6.dp())
                    addView(TextView(context).apply {
                        text = "选择持仓股票："; textSize = 11f
                        setTextColor(0xFF546E7A.toInt()); setPadding(0, 0, 0, 3.dp())
                    })
                }
                var picked = 0
                val ratios = arrayOf("全仓", "4/5", "3/5", "2/5", "1/5")
                if (!isBuy) {
                    val ratioRow = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
                    ratios.forEachIndexed { i, r ->
                        val tv = TextView(context).apply {
                            text = r; textSize = 11f; setTextColor(Color.WHITE)
                            gravity = Gravity.CENTER; setPadding(8.dp(), 3.dp(), 8.dp(), 3.dp())
                            background = rnd(if (i == 0) 0xFFC62828.toInt() else 0xFF757575.toInt(), 6.dp())
                            setOnClickListener {
                                picked = -1 - i  // 比例模式
                                qtyEt.setText(listOf("ALL", "0.8", "0.6", "0.4", "0.2")[i])
                                for (k in 0 until ratioRow.childCount) {
                                    val c = ratioRow.getChildAt(k) as TextView
                                    c.background = rnd(if (k == i) 0xFFC62828.toInt() else 0xFF757575.toInt(), 6.dp())
                                }
                            }
                        }
                        ratioRow.addView(tv, LinearLayout.LayoutParams(0,
                            ViewGroup.LayoutParams.WRAP_CONTENT, 1f).apply { rightMargin = 3.dp() })
                    }
                    container.addView(ratioRow)
                }
                container.addView(qtyEt)
                android.app.AlertDialog.Builder(context)
                    .setTitle(if (isBuy) "➕ 加仓（QMT持仓选择）" else "➖ 减仓（QMT持仓选择）")
                    .setSingleChoiceItems(rows, 0) { _, which ->
                        if (picked < -1) picked = which  // 切回按股数模式时记忆选中行
                        else picked = which
                        qtyEt.hint = "${pos[which].stockName} 当前${pos[which].quantity}股 · 输入数量"
                    }
                    .setView(container)
                    .setPositiveButton("发送命令") { _, _ ->
                        val idx = if (picked < 0) 0 else picked
                        val p = pos[idx]
                        val qty = qtyEt.text.toString().trim()
                        if (qty.isBlank()) {
                            Toast.makeText(context, "请输入数量或选比例", Toast.LENGTH_SHORT).show()
                            return@setPositiveButton
                        }
                        submit("trade.adjust", mapOf(
                            "side" to side,
                            "code" to p.stockCode,
                            "name" to p.stockName,
                            "qty" to qty,
                            "held" to p.quantity.toString()))
                    }
                    .setNegativeButton("取消", null)
                    .show()
            }
        }
    }

    private fun showLockDialog() {
        val ctx = context.applicationContext
        CoroutineScope(Dispatchers.IO).launch {
            val pos = try {
                com.chin.stockanalysis.stock.database.StockDatabase.getInstance(ctx)
                    .realPositionDao().getAllActive().filter { it.quantity > 0 }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    Toast.makeText(context, "读持仓失败: ${e.message}", Toast.LENGTH_SHORT).show()
                }
                return@launch
            }
            withContext(Dispatchers.Main) {
                if (pos.isEmpty()) {
                    Toast.makeText(context, "当前没有持仓", Toast.LENGTH_SHORT).show()
                    return@withContext
                }
                val names = pos.map {
                    "%s %s".format(it.stockName, it.stockCode.takeLast(6)) +
                        (if (it.isCore) "（已锁定）" else "")
                }.toTypedArray()
                val checked = BooleanArray(pos.size) { pos[it].isCore }
                android.app.AlertDialog.Builder(context)
                    .setTitle("选择要锁定的持仓（勾选=程序不碰）")
                    .setMultiChoiceItems(names, checked) { _, which, isChecked -> checked[which] = isChecked }
                    .setPositiveButton("保存") { _, _ ->
                        val db = com.chin.stockanalysis.stock.database.StockDatabase.getInstance(ctx)
                        CoroutineScope(Dispatchers.IO).launch {
                            var n = 0
                            pos.forEachIndexed { i, p ->
                                if (p.isCore == checked[i]) return@forEachIndexed
                                try {
                                    db.realPositionDao().updatePosition(
                                        p.id, p.quantity, p.avgBuyPrice, p.stockName,
                                        p.sector, p.notes, checked[i]
                                    )
                                    n++
                                } catch (_: Exception) {
                                }
                            }
                            withContext(Dispatchers.Main) {
                                Toast.makeText(context, "已更新 $n 只的锁定状态", Toast.LENGTH_SHORT).show()
                            }
                        }
                    }
                    .setNegativeButton("取消", null)
                    .show()
            }
        }
    }

    private fun buildSyncPage(upload: Boolean): View {
        val ctx = context
        val cloud = com.chin.stockanalysis.cloud.CloudSyncManager(ctx)
        val cfg = cloud.loadConfig()
        val ok = cloud.isConfigured(cfg)
        val sv = ScrollView(ctx).apply {
            isFillViewport = true
            setBackgroundColor(0xFFF2F3F5.toInt())
        }
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(12.dp(), 8.dp(), 12.dp(), 16.dp())
        }
        sv.addView(box, ViewGroup.LayoutParams(MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))

        val hint = TextView(ctx).apply {
            text = when {
                !ok -> "⚠️ 云同步未配置：请到 设置 → 云端同步 填写 COS 参数"
                upload -> "上传 / 交 PC 处理：把 APK 数据推给 PC 做对比（选股 / 做T / 回测 / AI精选 / 持仓 / 高股息），并让 PC 跑拟合与回测"
                else -> "下载中心：把 PC 数据拉到本机，之后到对应页面查看（复盘 / 统计 / 股息 / 持仓）"
            }
            textSize = 11.5f
            setTextColor(if (ok) 0xFF546E7A.toInt() else 0xFFC62828.toInt())
            setPadding(0, 0, 0, 8.dp())
        }
        box.addView(hint)

        fun section(t: String) {
            box.addView(TextView(ctx).apply {
                text = t; textSize = 13f; setTypeface(null, Typeface.BOLD)
                setTextColor(0xFF1E88E5.toInt())
                setPadding(0, 12.dp(), 0, 4.dp())
            })
        }

        fun fmtMtime(name: String?): String {
            if (name == null) return ""
            val f = java.io.File(ctx.filesDir, name)
            if (!f.exists() || f.length() == 0L) return "未同步"
            return "上次 " + SimpleDateFormat("MM-dd HH:mm", Locale.CHINA).format(Date(f.lastModified()))
        }

        /** 2026-10-29：下载完成后显示的「内容摘要」——直接告诉用户下载到了什么。 */
        fun brief(name: String?): String {
            if (name == null || !name.endsWith(".json")) return ""
            val f = java.io.File(ctx.filesDir, name)
            if (!f.exists() || f.length() == 0L) return ""
            return try {
                val j = JSONObject(f.readText())
                val parts = ArrayList<String>()
                j.optString("date").takeIf { it.isNotBlank() }?.let { parts.add(it) }
                j.optString("generated_at").takeIf { it.isNotBlank() }?.let { parts.add(it) }
                if (j.has("groups")) {
                    val g = j.optJSONObject("groups")
                    var total = 0
                    if (g != null) {
                        for (k in g.keys().asSequence().toList()) {
                            val c = g.optJSONArray(k)?.length() ?: 0
                            total += c
                            if (c > 0) parts.add("$k $c")
                        }
                    }
                    val prep = j.optJSONArray("prepared")?.length() ?: 0
                    if (prep > 0) parts.add("预备 $prep")
                    parts.add("共 $total 只")
                } else if (j.has("items")) {
                    val it = j.optJSONObject("items")
                    if (it != null && it.length() > 0) {
                        parts.add("含 " + it.keys().asSequence().toList().joinToString("/"))
                    }
                } else if (j.has("funds")) {
                    parts.add("ETF " + (j.optJSONArray("funds")?.length() ?: 0) + " 只")
                } else {
                    val rows = j.optJSONArray("rows") ?: j.optJSONArray("list")
                        ?: j.optJSONArray("hits")
                    if (rows != null) parts.add("${rows.length()} 条")
                    if (parts.size <= 2) {
                        parts.add("字段 " + j.keys().asSequence().toList().take(5).joinToString("/"))
                    }
                }
                parts.joinToString(" · ").take(110)
            } catch (_: Exception) { "" }
        }

        fun row(label: String, note: String, btnText: String, file: String? = null,
                requireCloud: Boolean = true,
                cosKey: String? = null, cosKeyAlt: String? = null,
                pushFile: String? = null,
                run: suspend () -> Result<String>) {
            val card = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding(10.dp(), 8.dp(), 10.dp(), 8.dp())
                setBackgroundColor(Color.WHITE)
                layoutParams = LinearLayout.LayoutParams(MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                    .apply { bottomMargin = 6.dp() }
            }
            val col = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
            col.addView(TextView(ctx).apply {
                text = label; textSize = 12.5f; setTypeface(null, Typeface.BOLD)
                setTextColor(0xFF212121.toInt())
            })
            col.addView(TextView(ctx).apply {
                text = note; textSize = 10.5f; setTextColor(0xFF757575.toInt())
            })
            val timeTv = TextView(ctx).apply {
                text = fmtMtime(file); textSize = 10f; setTextColor(0xFF9E9E9E.toInt())
            }
            col.addView(timeTv)
            // 2026-10-29 用户口径：下载完要能直接看到「下载到了什么」，不只是落个文件
            val detailTv = TextView(ctx).apply {
                textSize = 10.5f
                setTextColor(0xFF37474F.toInt())
                setPadding(0, 2.dp(), 0, 0)
                visibility = View.GONE
            }
            col.addView(detailTv)
            card.addView(col, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            val btn = TextView(ctx).apply {
                text = btnText; textSize = 12f; gravity = Gravity.CENTER
                setTextColor(Color.WHITE)
                setPadding(14.dp(), 6.dp(), 14.dp(), 6.dp())
                background = rnd(0xFF2E7D32.toInt(), 8.dp())
            }
            // 2026-11-12 用户口径：点一次「下载/上传」后出现「⏸ 暂停 / ✕ 取消」两个控件。
            // 说明：OkHttp 同步请求无法真正挂起，「暂停」= 中断本次传输并保留「▶ 继续」重跑；
            // 取消后不写盘、不弹结果视图、不刷新 mtime（配合 CloudSyncManager 原子写保护）。
            val ctrlBox = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                visibility = View.GONE
            }
            fun smallBtn(t: String, color: Int) = TextView(ctx).apply {
                text = t; textSize = 11f; gravity = Gravity.CENTER
                setTextColor(Color.WHITE)
                setPadding(8.dp(), 5.dp(), 8.dp(), 5.dp())
                background = rnd(color, 6.dp())
                layoutParams = LinearLayout.LayoutParams(
                    ViewGroup.LayoutParams.WRAP_CONTENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT
                ).apply { marginStart = 4.dp() }
            }
            val pauseBtn = smallBtn("⏸ 暂停", 0xFFF57C00.toInt())
            val cancelBtn = smallBtn("✕ 取消", 0xFFC62828.toInt())
            val resumeBtn = smallBtn("▶ 继续", 0xFF2E7D32.toInt()).apply { isEnabled = false }
            ctrlBox.addView(pauseBtn)
            ctrlBox.addView(cancelBtn)
            ctrlBox.addView(resumeBtn)
            var job: kotlinx.coroutines.Job? = null
            var paused = false
            fun updBtn() {
                pauseBtn.isEnabled = !paused
                resumeBtn.isEnabled = paused
            }

            fun restore() {
                btn.visibility = View.VISIBLE
                btn.isEnabled = true
                btn.text = btnText
                ctrlBox.visibility = View.GONE
                pauseBtn.text = "⏸ 暂停"
                paused = false
                updBtn()
                job = null
            }

            fun start() {
                btn.visibility = View.GONE
                ctrlBox.visibility = View.GONE
                pauseBtn.text = "⏸ 暂停"
                paused = false
                updBtn()
                hint.text = "$label：执行中…"
                val dl = scope.launch {
                    // 2026-11-13 用户口径：下载很快（<5s）时不显示 暂停/取消 控件，
                    // 只有超过 5s 仍未完成的「长下载」才把这两个控件亮出来。
                    val ctrlJob = launch {
                        delay(5000)
                        // ctrlJob 是 dl 的子协程：dl 完成即被取消 → isActive 仍可正确判断下载仍在进行
                        if (isActive) ctrlBox.visibility = View.VISIBLE
                    }
                    val r = runCatching { run() }.getOrElse { Result.failure(it) }
                    ctrlJob.cancel()
                    // 被暂停/取消：UI 由两个控件自己管理，这里不 restore、不展示结果
                    if (!isActive) return@launch
                    val msg = r.getOrNull() ?: (r.exceptionOrNull()?.message ?: "失败")
                    // 2026-11-01 用户口径：**不要显示 JSON 文件名/字段** —— 下载只负责落到本机，
                    // 结果一律由 DownloadResultView 转成表格展示；卡片上只留一句「已保存」。
                    hint.text = if (r.isSuccess) "$label：✅ 已保存到本机"
                                else "$label：❌ ${msg.take(80)}"
                    if (r.isSuccess) {
                        timeTv.text = fmtMtime(file)
                        detailTv.visibility = View.GONE
                        try {
                            com.chin.stockanalysis.strategy.trade.ui.DownloadResultView.show(
                                ctx, label, file, msg
                            )
                        } catch (e: Exception) {
                            Log.w(TAG, "下载结果弹窗失败: ${e.message}")
                        }
                    } else {
                        Toast.makeText(ctx, "$label 下载失败：${msg.take(80)}", Toast.LENGTH_LONG).show()
                    }
                    Log.i(TAG, "同步 $label → $msg")
                    restore()
                }
                job = dl
            }

            // 2026-11-13 用户口径（修订）：已下载过（本机有缓存）时，先比对远端修改时间 ——
            // 远端更新了（时间不一样）才重新下载；没更新就直接用缓存打开，不重复下载。
            // 长按 = 强制刷新（忽略远端时间，必定重新下载）。
            fun openCache(fname: String, lbl: String) {
                val mt = fmtMtime(fname)
                hint.text = "$lbl：📂 使用本机缓存${mt.removePrefix("上次 ")}"
                try {
                    com.chin.stockanalysis.strategy.trade.ui.DownloadResultView.show(
                        ctx, lbl, fname, "已使用本机缓存（$mt）"
                    )
                } catch (e: Exception) {
                    Log.w(TAG, "缓存打开失败: ${e.message}")
                }
            }

            btn.setOnClickListener {
                // 走中继（如「同步 APK 持仓」）的行不依赖 COS 配置，不受云同步门禁限制
                if (requireCloud && !ok) {
                    Toast.makeText(ctx, "云同步未配置（设置 → 云端同步）", Toast.LENGTH_SHORT).show()
                    return@setOnClickListener
                }
                // 2026-11-15：走「命名 push」的行（pushFile 有值）且电脑已 push 好文件 → 直接 start() 导入，
                // 跳过「缓存 vs 远端时间」比对，否则本地有旧 kline_store.db 时会误用缓存、不读新 push 文件。
                val pushReady = pushFile != null &&
                    java.io.File(com.chin.stockanalysis.cloud.CloudSyncManager.pushDir(), pushFile)
                        .let { it.exists() && it.length() > 4096L }
                // 2026-11-13 用户口径（修订）：仅「有远端 COS key」的下载行做"缓存 vs 重新下载"判断；
                // 中继/本地型行（无 cosKey，如同步 APK 持仓、选股/做T推送表）一律走原逻辑 start()。
                if (file != null && cosKey != null && !pushReady) {
                    val fname = file
                    val cached = java.io.File(ctx.filesDir, fname)
                    if (cached.exists() && cached.length() > 0L) {
                        // 异步比对远端最后修改时间，决定「下载」还是「用缓存」（避免 130MB 行情库无谓重拉）
                        scope.launch {
                            val remoteMt = withContext(Dispatchers.IO) {
                                cloud.remoteLastModified(cfg, cosKey, cosKeyAlt)
                            }
                            withContext(Dispatchers.Main) {
                                val localMt = cached.lastModified()
                                if (remoteMt == null || remoteMt <= localMt) {
                                    openCache(fname, label)
                                } else {
                                    hint.text = "$label：🌐 远端已更新，重新下载…"
                                    start()
                                }
                            }
                        }
                        return@setOnClickListener
                    }
                }
                start()
            }
            btn.setOnLongClickListener {
                if (requireCloud && !ok) {
                    Toast.makeText(ctx, "云同步未配置（设置 → 云端同步）", Toast.LENGTH_SHORT).show()
                    return@setOnLongClickListener true
                }
                hint.text = "$label：🔄 强制刷新（忽略远端时间）…"
                start()
                true
            }
            pauseBtn.setOnClickListener {
                if (job?.isActive == true) {
                    job?.cancel()
                    paused = true
                    hint.text = "$label：⏸ 已暂停（本次传输已中断，点继续重跑）"
                    updBtn()
                }
            }
            resumeBtn.setOnClickListener {
                if (paused) {
                    hint.text = "$label：▶ 继续（重新下载）…"
                    start()
                }
            }
            cancelBtn.setOnClickListener {
                job?.cancel()
                restore()
                hint.text = "$label：✕ 已取消"
            }
            card.addView(btn)
            card.addView(ctrlBox)
            box.addView(card)
        }

        if (!upload) {
        section("PC → APK（下载）")
        // 2026-11-09 用户需求⑥：「PC 选股候选」行已删（candidates.json 通道整体下线）。
        // PC 每轮精选 = push_latest.json 的 items.picks，后台 15s 自动并入 pc 精选（PushBundleIngest），
        // 不再需要手动下载候选。
        // 2026-11-06：PC 推送（选股/做T）→ 结构化 JSON → 表格 + 图表
        // 2026-11-07：手动下载也立即把 items.picks 写入「持仓 → pc 精选」。
        row("选股结果", "只取 picks + tplan → paper 模拟账户 + 做T计划", "下载", "push_latest.json") {
            val (n, m) = com.chin.stockanalysis.daemon.PushBundleIngest.ingestLite(ctx, force = true)
            Result.success("已下载选股结果 · paper 模拟账户 $n 只 · 做T消息 $m 条")
        }
        // 2026-12-09：原来整包里的雷达/板块池/期货/长线价值表另开一项，
        // 只在需要这些数据时下载，避免「选股/做T」被大包拖慢。
        // 2026-12-25 用户口径：面向 QMT/APK 精选与 PC 账户的做T消息整包。
        row("做T消息", "push_latest → 远程推送精选 + 持仓做T计划 + QMT实盘持仓", "下载", "push_latest.json") {
            val n = com.chin.stockanalysis.daemon.PushBundleIngest.ingest(ctx, force = true)
            Result.success("已下载做T消息 · 候选 $n 只")
        }
        // 2026-12-09：竞价龙头（PC 09:25 推「推送明细」消息，这里补可回看的下载项）
        row("竞价龙头", "auction_leaders → 09:25 竞价榜（可回看）", "下载", "auction_leaders.json") {
            val r = cloud.downloadAuctionLeaders(cfg)
            if (!r.isSuccess) return@row Result.failure(
                r.exceptionOrNull() ?: RuntimeException("竞价龙头下载失败"))
            val doc = org.json.JSONObject(r.getOrNull().orEmpty())
            val arr = doc.optJSONArray("leaders") ?: org.json.JSONArray()
            // 2026-12-11：老包只有代码没有名称，用本地 push_latest 主表补名，避免下载后只显示代码。
            val nameMap = mutableMapOf<String, String>()
            runCatching {
                val pf = java.io.File(ctx.filesDir, "push_latest.json")
                if (pf.isFile) {
                    val pj = org.json.JSONObject(pf.readText())
                    val rows = (pj.optJSONObject("items")?.optJSONObject("picks")?.optJSONArray("rows"))
                    if (rows != null) for (i in 0 until rows.length()) {
                        val row = rows.optJSONArray(i) ?: continue
                        val nm = row.optString(0)
                        val cd = row.optString(1).takeLast(6)
                        if (nm.isNotBlank() && cd.isNotBlank()) nameMap[cd] = nm
                    }
                }
            }
            for (i in 0 until arr.length()) {
                val o = arr.optJSONObject(i) ?: continue
                val bare = o.optString("code").takeLast(6)
                val nm = o.optString("name")
                if (nm.isBlank() || nm == bare) {
                    o.put("name", nameMap[bare] ?: bare)
                }
            }
            ctx.openFileOutput("auction_leaders.json", Context.MODE_PRIVATE).use {
                it.write(doc.toString().toByteArray())
            }
            // 2026-12-15：PC 涨停池真龙头（9:25秒板+零炸板，每板块top2）随文件下发，
            // 这里只报数量（完整字段已随 doc.toString() 落盘，APK 只展示不宣称必涨）。
            val luN = doc.optJSONArray("limit_up_leaders")?.length() ?: 0
            Result.success("已下载竞价龙头 ${arr.length()} 只 · 秒板零炸板候选 $luN 只" +
                "（asof=${doc.optString("asof")}）")
        }

        row("工作台统计", "workbench_stats → 统计页", "下载", "workbench_stats.json",
            cosKey = "workbench_stats.json") {
            cloud.downloadWorkbenchStats(cfg)
        }
        // 2026-11-14 用户口径（更正）：远程页**保留**「多Agent复盘」下载 —— PC 的 LLM 多角色归因
        //   仍是本机规则复盘补充不了的部分；本机复盘另有「APK → PC 上传」行，两者互不覆盖。
        row("多Agent复盘", "postmortem → 统计页末尾（PC 多角色 + 进化提案）", "下载", "postmortem.json",
            cosKey = "postmortem.json") {
            cloud.downloadPostmortem(cfg)
        }
        row("高息扫描", "dividend_watch → 高息页", "下载", "dividend_watch.json",
            cosKey = cfg.dividendKey) {
            cloud.downloadDividend(cfg)
        }
        // 2026-11-05：📡 雷达 TOP10（PC smalltools/_ambush_rank.py --save --upload）→ 策略页「📡雷达」
        row("雷达TOP10", "ambush_top5 → 雷达页", "下载", "ambush_top5.json",
            cosKey = cfg.ambushTop5Key) {
            cloud.downloadAmbushTop5(cfg)
        }
        // 2026-12-31 用户口径：APK 备选池埋伏保留本机自己算；远程下载拉 PC 1m 分时计算出的
        // 买点与 D+1~D+5 纯最高价巡诊结果，供对照，不收窄 APK 本机扫描范围。
        row("备选池埋伏分时巡诊", "PC 1m 分时买点/最高价巡诊 → 对照参考（APK 仍本机自算）",
            "下载", "resonance_ambush_minute.json", cosKey = "resonance_ambush_minute.json") {
            cloud.downloadJsonTo(cfg, "resonance_ambush_minute.json", "resonance_ambush_minute.json", "备选池埋伏分时巡诊")
        }
        // 2026-12-14 用户口径：康波周期**按需下载**（不随每日推送；PC kondratieff.py --upload）
        row("康波周期", "kondratieff → 统计页「十一、🌊 康波周期」+ 波形页（约 30KB，点了才拉）",
            "下载", "kondratieff.json",
            cosKey = cfg.kondratieffKey) {
            cloud.downloadKondratieff(cfg)
        }
        // 2026-11-08：板块位置闸两个包（PC smalltools/_sector_flow_strength.py --upload）
        //   board_pos_map → 「板块位置」胶囊的档位/加减分；sector_flow_strength → 板块强度快照
        row("板块位置映射", "board_pos_map → 板块位置（低位 +8 / 中位 −4 / 高位 −12）",
            "下载", "board_pos_map.json",
            cosKey = cfg.boardPosKey) {
            cloud.downloadBoardPosMap(cfg)
        }
        row("板块资金流强度", "板块强度/位置快照（PC 收盘跑 _sector_flow_strength.py 自动上传）",
            "下载", "sector_flow_strength.json",
            cosKey = cfg.sectorFlowStrengthKey) {
            cloud.downloadSectorFlowStrength(cfg)
        }
        // 2026-10-31：事件拦截表（定增/减持/问询/立案）→ GenerateOrdersNode 直接拦单
        row("事件拦截表", "placement_plan → 下单前拦截（定增/减持/问询/立案）", "下载", "placement_plan.json",
            cosKey = cfg.placementKey) {
            cloud.downloadPlacement(cfg)
        }
        row("拟合参数", "backtest_params → 导入并立即生效", "下载", "cloud_backtest_params.json",
            cosKey = cfg.paramsKey) {
            cloud.downloadParams(cfg)
        }
        row("行情库", "只走电脑 USB push 的 market_data.db（>1MB 不再上传/下载 COS，省钱）；无 push 文件会提示，不联网", "下载", null,
            requireCloud = false, pushFile = com.chin.stockanalysis.cloud.CloudSyncManager.PUSH_DB_NAME) {
            // 2026-11-15 用户硬口径：>1MB 大文件**完全不走 COS**（上传/下载都不做，浪费钱）。
            // 只从电脑 adb push 的固定目录导入；无文件明确报错，不回落 COS。
            cloud.importMarketDbFromPush { hint.text = it }
        }
        row("PC 自动量化持仓", "PC 虚拟盘【已成交记账】(数量/成本/买入日) → 直接写入 real_positions，非券商实盘", "下载", "quant_holdings.json",
            cosKey = cfg.quantKey) {
            cloud.downloadQuantHoldings(cfg)
        }

        } else {
        section("APK → PC（上传）")
        // 2026-10-29 用户口径：原在「命令」页的「同步APK持仓」移到上传页（它就属于 APK→PC）。
        row("同步 APK 持仓", "让 PC 立刻按手机最新持仓重算（盘中守护 ≤10 分钟也会自动感知）",
            "同步", requireCloud = false) {
            submitAwait("holdings.sync")
        }
        row("上传对比包", "选股 / 做T / 回测 / AI精选 / 持仓（5 张表）", "上传") {
            cloud.uploadData(cfg, force = true)
        }
        row("高息自算结果", "dividend_apk → 与 PC 高息操盘做差异对比", "上传", "dividend_local.json") {
            val f = java.io.File(ctx.filesDir, "dividend_local.json")
            if (!f.exists() || f.length() == 0L)
                Result.failure(IllegalStateException("本机还没生成：先到高息页点 ⟳ 刷新"))
            else cloud.uploadDividendApk(cfg, f.readText())
        }
        // 2026-11-14 用户需求：本机自动复盘结论上行 PC（与 PC 自己的 postmortem.json 分开两个 key）
        row("本机复盘结论", "postmortem_local → PC 复盘 Tab「本机复盘(APK)」", "上传", "postmortem_local.json") {
            val raw = com.chin.stockanalysis.strategy.review.LocalPostmortem.cachedJson(ctx)
            if (raw == null) Result.failure(IllegalStateException("本机还没生成：收盘后自动生成，或到「对话」说「复盘」"))
            else com.chin.stockanalysis.cloud.CloudSyncManager(ctx).uploadPostmortemLocal(cfg, raw)
        }
        }
        // ── 批处理任务（2026-10-29 从「命令」页下沉）──
        // 2026-10-31 用户口径：删掉「☁ 上传拟合参数 / 📈 滚动回测 / 📋 季度复盘 / 🚦 DUMP出货回测」
        // 四个「交给 PC 处理」的入口 —— 这些都是 PC 自己按定时任务跑的，手机上是重复入口。
        // 2026-10-31 二次：下载页「数据维护（刷新K线缓存 / 强制拉全历史）」同样是让 PC 干活，
        // 合并到上传页「⚙ 自动拟合参数」旁边，下载页不再重复出现。
        if (upload) {
            section("交给 PC 处理（批处理）")
            box.addView(flowRow(arrayOf(
                "⚙ 自动拟合参数" to "fit.auto",
                "🗄 刷新K线缓存" to "data.refresh",
                "🗂 强制拉全历史" to "data.backfill",
            )) { submit(it) })
        }
        return sv
    }

    /**
     * 🛡 交易风控闸门控件区（2026-09-26 用户需求）。
     *
     * 用户要能在手机上随时改：要不要自动买卖 / 单笔最多多少股 / 单价不超过多少。
     * 配置**不放 APK**（换手机、重装就丢），而是写 PC 的 `data/trade_guard.json`；
     * PC 与 APK 的执行层（`_trade_gateway.place()` 等）下单前统一读它。
     */
    private fun buildGuardBox(): LinearLayout {
        val box = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(12.dp(), 6.dp(), 12.dp(), 8.dp())
            setBackgroundColor(0xFFFFF8E1.toInt())
        }
        // 2026-11-01 用户口径：风控闸门默认**收起**（只留一行标题，点标题展开/收起），
        // 把省下来的高度让给下面的「对话 / 推送明细 / 日志」区 —— 原来它只有 ~160dp，太矮。
        // 按 apk-ui-style：折叠区点标题即切换，不加 ▶/▼ 三角。
        val gBody = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
        }
        box.addView(TextView(context).apply {
            text = "🛡 交易风控闸门（点标题展开设置）"
            textSize = 12f
            setTextColor(0xFF6D4C41.toInt())
            setTypeface(null, Typeface.BOLD)
            setPadding(0, 0, 0, 0)
            setOnClickListener {
                val show = gBody.visibility != View.VISIBLE
                gBody.visibility = if (show) View.VISIBLE else View.GONE
                (it as TextView).text = if (show)
                    "🛡 交易风控闸门（点标题收起）"
                else "🛡 交易风控闸门（点标题展开设置）"
            }
        })
        box.addView(gBody)

        val row = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val swAuto = android.widget.Switch(context).apply {
            text = "自动买卖"; textSize = 12f
            setTextColor(0xFF4E342E.toInt())
        }
        val etQty = EditText(context).apply {
            hint = "最大股数"; textSize = 12f; isSingleLine = true
            inputType = android.text.InputType.TYPE_CLASS_NUMBER
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        val etAmount = EditText(context).apply {
            hint = "限制总价（0=不限制）"; textSize = 12f; isSingleLine = true
            inputType = android.text.InputType.TYPE_CLASS_NUMBER or
                android.text.InputType.TYPE_NUMBER_FLAG_DECIMAL
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        row.addView(swAuto)
        row.addView(etQty)
        row.addView(etAmount)
        gBody.addView(row)

        // 2026-12-24：分品类持仓只数上限（ETF 1~2 / 股票 1~4，现先各 1）
        val etEtfPos = EditText(context).apply {
            hint = "ETF持仓≤"; textSize = 12f; isSingleLine = true
            inputType = android.text.InputType.TYPE_CLASS_NUMBER
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        val etStockPos = EditText(context).apply {
            hint = "股票持仓≤"; textSize = 12f; isSingleLine = true
            inputType = android.text.InputType.TYPE_CLASS_NUMBER
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        val posRow = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        posRow.addView(etEtfPos)
        posRow.addView(etStockPos)
        gBody.addView(posRow)

        val status = TextView(context).apply {
            text = "…读取中"; textSize = 11f
            setTextColor(0xFF795548.toInt())
            setPadding(0, 4.dp(), 0, 0)
        }
        val btnRow = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }

        btnRow.addView(TextView(context).apply {
            text = "💾 保存到 PC"
            textSize = 12f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
            setPadding(14.dp(), 8.dp(), 14.dp(), 8.dp())
            background = rnd(0xFF00897B.toInt(), 6.dp())
            setOnClickListener { self ->
                val patch = JSONObject()
                    .put("enabled", swAuto.isChecked)
                    .put("maxOrderQty",
                        etQty.text.toString().trim().toIntOrNull() ?: 500)
                    .put("maxOrderAmount",
                        etAmount.text.toString().trim().toDoubleOrNull() ?: 0.0)
                    .put("maxEtfPositions",
                        (etEtfPos.text.toString().trim().toIntOrNull() ?: 1).coerceIn(0, 2))
                    .put("maxStockPositions",
                        (etStockPos.text.toString().trim().toIntOrNull() ?: 1).coerceIn(0, 4))
                status.text = "保存中…"
                self.isEnabled = false
                self.background = rnd(0xFF26A69A.toInt(), 6.dp())
                scope.launch {
                    try {
                        val j = JSONObject(PcBridgeClient.guardSet(patch))
                        status.text = if (j.optBoolean("ok"))
                            "✅ 已写入 PC：" + describeGuard(j.optJSONObject("guard"))
                        else "❌ " + j.optString("error", "保存失败")
                    } catch (e: Exception) {
                        status.text = "❌ 保存失败：${e.message}"
                    } finally {
                        self.isEnabled = true
                        self.background = rnd(0xFF00897B.toInt(), 6.dp())
                    }
                }
            }
        })
        btnRow.addView(TextView(context).apply {
            text = "🔄 读取"
            textSize = 12f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
            setPadding(14.dp(), 8.dp(), 14.dp(), 8.dp())
            background = rnd(0xFF5C6BC0.toInt(), 6.dp())
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { marginStart = 6.dp() }
            setOnClickListener { v ->
                val tv = v as TextView
                tv.isEnabled = false
                tv.background = rnd(0xFF9FA8DA.toInt(), 6.dp())
                tv.postDelayed({
                    tv.isEnabled = true
                    tv.background = rnd(0xFF5C6BC0.toInt(), 6.dp())
                }, 1500)
                loadGuard(swAuto, etQty, etAmount, etEtfPos, etStockPos, status)
            }
        })
        gBody.addView(btnRow)
        gBody.addView(status)
        loadGuard(swAuto, etQty, etAmount, etEtfPos, etStockPos, status)
        return box
    }

    /**
     * 2026-11-20：实盘三闸（手机远程紧急停手）。
     * 单一事实源在 PC data/live_trade_flags.json；这里只读状态 + 一键停/开，
     * 与「交易风控闸门」(trade_guard.json) 是两套独立配置，不可混淆。
     */
    private fun buildGateBox(): LinearLayout {
        val box = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(12.dp(), 6.dp(), 12.dp(), 8.dp())
            setBackgroundColor(0xFFFDE7E7.toInt())
        }
        val title = TextView(context).apply {
            text = "🔴 实盘闸（总闸 + 四周期）"
            textSize = 12f; setTextColor(0xFFB71C1C.toInt())
            setTypeface(null, Typeface.BOLD)
        }
        val body = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
        }
        title.setOnClickListener {
            body.visibility = if (body.visibility == View.VISIBLE) View.GONE else View.VISIBLE
        }
        box.addView(title)
        box.addView(body)
        val status = TextView(context).apply {
            text = "…读取中"; textSize = 11f; setTextColor(0xFF8E0000.toInt())
            setPadding(0, 4.dp(), 0, 4.dp())
        }
        body.addView(status)

        fun applyPatch(patch: JSONObject, tip: String) {
            status.text = tip
            scope.launch {
                try {
                    val j = JSONObject(PcBridgeClient.gateSet(patch))
                    if (j.optBoolean("ok")) showGateStatus(j.optJSONObject("gates"), status)
                    else status.text = "❌ " + j.optString("error", "写入失败")
                } catch (e: Exception) {
                    status.text = "❌ ${e.message}"
                }
            }
        }
        val btnRow = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
        btnRow.addView(TextView(context).apply {
            text = "🔴 一键开实盘"; textSize = 12f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
            setPadding(12.dp(), 8.dp(), 12.dp(), 8.dp())
            background = rnd(0xFFC62828.toInt(), 6.dp())
            setOnClickListener {
                applyPatch(JSONObject()
                    .put("TRADE_LIVE", true)
                    .put("LIVE_SHORT", true).put("LIVE_MID", true)
                    .put("LIVE_LONG", true).put("LIVE_FUND", true), "开启中…")
            }
        })
        btnRow.addView(TextView(context).apply {
            text = "🛑 紧急停手"; textSize = 12f; setTextColor(Color.WHITE); gravity = Gravity.CENTER
            setPadding(12.dp(), 8.dp(), 12.dp(), 8.dp())
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { marginStart = 6.dp() }
            background = rnd(0xFF2E7D32.toInt(), 6.dp())
            setOnClickListener {
                applyPatch(JSONObject()
                    .put("TRADE_LIVE", false)
                    .put("LIVE_SHORT", false).put("LIVE_MID", false)
                    .put("LIVE_LONG", false).put("LIVE_FUND", false), "停手中…")
            }
        })
        btnRow.addView(TextView(context).apply {
            text = "🔄"; textSize = 13f; setTextColor(0xFF1565C0.toInt()); gravity = Gravity.CENTER
            setPadding(10.dp(), 8.dp(), 10.dp(), 8.dp())
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT
            ).apply { marginStart = 6.dp() }
            setOnClickListener { loadGateStatus(status, title) }
        })
        body.addView(btnRow)
        body.addView(TextView(context).apply {
            text = "⚠ 周期开关只拦新开仓买单；止损/解套/反T由个股 mode 控制；APK 永远虚拟盘。"; textSize = 10f
            setTextColor(0xFF8E0000.toInt())
        })
        loadGateStatus(status, title)
        return box
    }

    /** 拉 PC 实盘闸状态 → 更新标题色 + 状态文本。 */
    private fun loadGateStatus(status: TextView, title: TextView) {
        scope.launch {
            try {
                val j = JSONObject(PcBridgeClient.gateGet())
                if (j.optBoolean("ok")) showGateStatus(j.optJSONObject("gates"), status, title)
                else status.text = "❌ " + j.optString("error", "读取失败")
            } catch (e: Exception) {
                status.text = "❌ 读取失败：${e.message}"
            }
        }
    }

    private fun showGateStatus(g: JSONObject?, status: TextView, title: TextView? = null) {
        if (g == null) { status.text = "⚠ PC 未返回闸状态"; return }
        val eff = g.optJSONObject("effective") ?: JSONObject()
        val live = listOf("short", "mid", "long", "fund").any { eff.optBoolean(it, false) }
        title?.setTextColor(if (live) 0xFFC62828.toInt() else 0xFF2E7D32.toInt())
        title?.text = if (live) "🔴 实盘已开（总闸+周期）"
                      else "🔒 实盘全关（点标题展开 · 一键开）"
        val sub = g.optJSONObject("periods") ?: g.optJSONObject("sub") ?: JSONObject()
        status.text = "总闸 ${if (g.optBoolean("TRADE_LIVE")) "开" else "关"} · " +
            "短线${if (sub.optBoolean("short")) "开" else "关"} / " +
            "中线${if (sub.optBoolean("mid")) "开" else "关"} / " +
            "长线${if (sub.optBoolean("long")) "开" else "关"} / " +
            "基金${if (sub.optBoolean("fund")) "开" else "关"} · " +
            "生效 ${if (live) "🔴允许真单" else "🔒模拟"}"
    }

    /** 读 PC 风控闸门并回填控件。 */
    private fun loadGuard(
        swAuto: android.widget.Switch,
        etQty: EditText,
        etAmount: EditText,
        etEtfPos: EditText,
        etStockPos: EditText,
        status: TextView
    ) {
        scope.launch {
            try {
                val j = JSONObject(PcBridgeClient.guardGet())
                val g = j.optJSONObject("guard")
                if (j.optBoolean("ok") && g != null) {
                    swAuto.isChecked = g.optBoolean("enabled", false)
                    etQty.setText(g.optInt("maxOrderQty", 500).toString())
                    etAmount.setText(g.optDouble("maxOrderAmount", 0.0).toString())
                    etEtfPos.setText(g.optInt("maxEtfPositions", 1).toString())
                    etStockPos.setText(g.optInt("maxStockPositions", 1).toString())
                    status.text = "PC 当前：" + describeGuard(g)
                } else {
                    status.text = "❌ " + j.optString("error", "读取失败")
                }
            } catch (e: Exception) {
                // 2026-10-07：此处失败仅代表「风控参数」这一项读取失败，
                // 与「任务提交/执行」走不同通道——绝不能写成「中继不可达」误导用户以为命令没发出去。
                status.text = "⚠️ 风控参数读取失败（中继暂不可达，点「读取」可重试；任务提交与执行不受影响）"
            }
        }
    }

    /** 把闸门 JSON 压成一行人话。 */
    private fun describeGuard(g: JSONObject?): String {
        if (g == null) return "—"
        return "%s · 影子模式%s · 单笔≤%d股 · 总价≤%.0f · 每日≤%d笔 · 持仓ETF≤%d/股票≤%d（%s）".format(
            if (g.optBoolean("enabled", false)) "自动买卖：开" else "自动买卖：关",
            if (g.optBoolean("dryRun", true)) "开" else "关",
            g.optInt("maxOrderQty", 0),
            g.optDouble("maxOrderAmount", 0.0),
            g.optInt("dailyMaxOrders", 0),
            g.optInt("maxEtfPositions", 1),
            g.optInt("maxStockPositions", 1),
            g.optString("updatedAt", "未更新"),
        )
    }

    private fun flowRow(pairs: Array<Pair<String, String>>, onClick: (String) -> Unit): LinearLayout {
        val row = LinearLayout(context).apply { orientation = LinearLayout.HORIZONTAL }
        val half = (pairs.size + 1) / 2
        val left = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
        val right = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
        pairs.forEachIndexed { i, (label, type) ->
            val btn = TextView(context).apply {
                text = label
                textSize = 12f
                setTextColor(Color.WHITE)
                gravity = Gravity.CENTER
                setPadding(0, 9.dp(), 0, 9.dp())
                val baseColor = if (type.contains("select")) 0xFF00838F.toInt() else 0xFF4527A0.toInt()
                background = rnd(baseColor, 6.dp())
                setOnClickListener { v ->
                    // 即时视觉反馈：变灰+禁用 1.5s + toast，避免“点了没反应”
                    val tv = v as TextView
                    tv.isEnabled = false
                    tv.background = rnd(0xFF90A4AE.toInt(), 6.dp())
                    Toast.makeText(context, "已提交：$label", Toast.LENGTH_SHORT).show()
                    tv.postDelayed({
                        tv.isEnabled = true
                        tv.background = rnd(baseColor, 6.dp())
                    }, 1500)
                    onClick(type)
                }
            }
            val box = if (i < half) left else right
            box.addView(btn, LinearLayout.LayoutParams(MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                topMargin = 3.dp()
                leftMargin = if (i < half) 0 else 3.dp()
                rightMargin = if (i < half) 3.dp() else 0
            })
        }
        row.addView(left, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        row.addView(right, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        return row
    }

    private fun rnd(color: Int, radius: Int) = GradientDrawable().apply {
        setColor(color)
        cornerRadius = radius.toFloat()
    }

    // ═══════════════════════════════════════════
    // 操作
    // ═══════════════════════════════════════════

    /** 中继模式已无「地址」概念；保留空串仅为兼容旧调用点。 */
    private fun host(): String = ""

    /** 测试中继连通性（无需任何地址 / token 输入）。 */
    private fun saveAndTest() {
        statusTv?.text = "测试中继连接…"
        scope.launch {
            try {
                val j = PcBridgeClient.ping()
                statusTv?.text = "✅ 中继已连通 ${j.optString("server", "PC")}"
                syncTv?.text = syncStatusText()      // 刷新「设备 · 同步时间」
                Toast.makeText(context, "✅ 中继已连通", Toast.LENGTH_SHORT).show()
                startMsgPolling()
            } catch (e: Exception) {
                statusTv?.text = "❌ 中继连接失败: ${e.message}"
                Toast.makeText(context, "中继连接失败: ${e.message}", Toast.LENGTH_LONG).show()
            }
        }
    }

    // ═══════════════════════════════════════════
    // CodeBuddy 消息
    // ═══════════════════════════════════════════

    private fun sendToCodeBuddy() {
        val content = msgInput?.text?.toString()?.trim().orEmpty()
        if (content.isBlank()) {
            Toast.makeText(context, "请输入消息内容", Toast.LENGTH_LONG).show()
            return
        }
        // ★ 乐观 UI（2026-09-21）：**先上屏再发送**，不必等中继往返几十秒。
        //   气泡下方实时显示状态：发送中… → ✅ 已送达 / ❌ 发送失败（QQ 风格）
        val refs = addMsgRow(content, prefix = "我:", category = CAT_CHAT,
            fromApk = true, status = "发送中…")
        msgInput?.setText("")
        scope.launch {
            try {
                val r = PcBridgeClient.sendMsg(content = content)
                val j = JSONObject(r)
                if (j.optBoolean("ok", false)) {
                    // 已送达后淡出（4 秒），不长期占用视觉
                    setStatus(refs, "✅ 已送达", 0xFF7CB342.toInt(), clearAfterMs = 4000)
                    Toast.makeText(context, "已发送", Toast.LENGTH_SHORT).show()
                } else {
                    val err = j.optString("error", "未知错误")
                    setStatus(refs, "❌ 失败：$err", 0xFFC62828.toInt())
                    Toast.makeText(context, "发送失败: $err", Toast.LENGTH_LONG).show()
                }
            } catch (e: Exception) {
                setStatus(refs, "❌ 失败：${e.message}", 0xFFC62828.toInt())
                Toast.makeText(context, "发送失败: ${e.message}", Toast.LENGTH_LONG).show()
            }
        }
    }

    /** 轮询 CodeBuddy 回复（outbox） */
    private fun startMsgPolling() {
        msgPollJob?.cancel()
        msgPollJob = scope.launch {
            while (isActive) {
                // ── ① 拉 AI 回复（outbox）与 ② 拉 PC 主动推送，**必须各自独立 try** ──
                //
                // ★ 2026-09-22 修复：原先 fetchPushes 嵌在回复轮询的 try 里面
                //   （内层还有一个自己的 catch，但**外层一抛就整段跳过**）。
                //   后果：只要回复接口有任何一次失败（网络抖动 / 中继超时 / 返回非 JSON），
                //   当轮的「选股推送」就完全不消费 —— 表现就是用户反馈的
                //   **「股票 Tab 一直没有收到推送」**。两个通道本无依赖，不该互相拖累。
                try {
                    val r = PcBridgeClient.fetchMsgReplies(after = lastReplySeq)
                    val j = JSONObject(r)
                    val msgs = j.optJSONArray("messages") ?: JSONArray()
                    for (i in 0 until msgs.length()) {
                        val m = msgs.getJSONObject(i)
                        // content = 结论 → 对话（一行摘要）；detail = 过程 → 日志（逐行）
                        // ★ 2026-09-23 用户口径：去掉「CodeBuddy:」前缀；PC 的
                        //   「收到，正在执行…」占位行在结果到达时**原地更新**（微信式）。
                        val text = m.optString("content")
                        if (text.startsWith(PC_ANALYZING) && text.endsWith("（真正执行）") && pendingAnalysisRefs != null) {
                            // 重复占位（含具体任务名），忽略
                        } else if (text.startsWith(PC_ANALYZING) && text.endsWith("（真正执行）")) {
                            // 占位行：不持久化（结果到达时原地更新并另行落历史）
                            pendingAnalysisRefs = addMsgRow(text, prefix = "",
                                category = CAT_CHAT, fromApk = false, persist = false)
                        } else if (pendingAnalysisRefs != null) {
                            val refs = pendingAnalysisRefs!!
                            if (refs.size >= 2) {
                                refs[0].text = text                 // 时间线：完整
                                refs[1].text = summarize(text, "")  // 对话：一行摘要
                            } else {
                                refs.forEach { it.text = text }
                            }
                            pendingAnalysisRefs = null
                            appendHistory(text, "", CAT_CHAT, fromApk = false)
                        } else {
                            addMsgRow(text, prefix = "",
                                category = CAT_CHAT, fromApk = false)
                        }
                        val detail = m.optString("detail")
                        if (detail.isNotBlank()) {
                            addMsgRow(detail, prefix = "🖥 明细:", category = CAT_LOG)
                        }
                    }
                    lastReplySeq = j.optInt("after", lastReplySeq)
                    // 持久化已读游标 → 重开面板不会把历史回复再灌一遍
                    prefs().edit().putInt(PREF_SEQ, lastReplySeq).apply()
                } catch (e: Exception) {
                    // 未连接 / 网络不可达 / 返回非 JSON：只记日志，**不阻断下面的推送轮询**
                    Log.w(TAG, "拉取回复失败（不影响推送轮询）: ${e.message}")
                }

                // ── ② PC 主动推送（选股结果 / 情报 / 信号）──
                // fetchPushes 内部自带 seq 游标（CosRelayClient.KEY_PUSH_SEQ），
                // 已消费的不会重复回来，重启也不会漏。
                try {
                    for (p in PcBridgeClient.fetchPushes(limit = 30)) consumePush(p)
                } catch (e: Exception) {
                    Log.w(TAG, "拉取推送失败: ${e.message}")
                }
                // 2026-11-25：3秒→10秒。原3秒=每分钟20个msg.replies任务，
                // relay_worker处理不过来导致 pc/outbox 堆积→任务提交超时90s。
                delay(10000)
            }
        }
    }

    /**
     * 消费一条 PC 主动推送（`pc/push/{deviceId}/`）。
     *
     * ## ⚠️ 信封字段：消息类型在 `method` 而不是 `kind`（2026-09-22 修复）
     *
     * `cos_relay.make_envelope(kind, method, params, ...)` 的信封是：
     * ```
     * {v, msgId, deviceId, seq, ts, kind, method, params, replyTo, ok, data, err, sig}
     *                     ↑      ↑
     *                  'push'   'candidates' / 'notice' / 'intel'   ← 真正的消息类型
     * ```
     * 即 **`kind` 恒为字符串 `"push"`（信封类型），业务类型在 `method`**。
     *
     * 本方法原先读的是 `p.optString("kind")` → 永远拿到 `"push"`，
     * 永远不等于 `candidates` → **「股票」Tab 从上线起一条都收不到**
     * （正是用户反馈的"股票 tab 没有收到推送"）。
     * 现已改为优先读 `method`，并保留 `kind` 兜底以防 PC 侧后续改口径。
     */
    private fun consumePush(p: JSONObject) {
        // 优先 method（正确字段）；kind 仅作兜底（老格式 / 未来改动）
        val kind = p.optString("method").ifBlank { p.optString("kind") }
        val params = p.optJSONObject("params") ?: return
        val title = params.optString("title")
        val content = params.optString("content")
        // ③ APK 内联渲染：PC 减仓决策推送 → 解析逐标的建议并缓存（供持仓页展示）
        try {
            val trimText = title + "\n" + content
            if (trimText.contains("持仓减仓决策")) TrimAdviceCache.ingest(trimText, context)
        } catch (_: Exception) {
        }
        // ③ 今日做T计划区间推送 → 解析逐标的「低吸/高抛」并缓存（供持仓统一表展示，覆盖全部持仓含微利票）
        try {
            val tplanText = title + "\n" + content
            // 2026-10-31：PC 做T推送标题改为「持仓做T计划」（用户指定排版），旧标题「今日做T计划」兼容保留
            if (tplanText.contains("做T计划")) TPlanCache.ingest(tplanText, context)
        } catch (_: Exception) {
        }
        val payload = params.optJSONObject("payload")
        val stamp = p.optLong("ts", System.currentTimeMillis() / 1000) * 1000
        val ts = SimpleDateFormat("MM-dd HH:mm", Locale.getDefault()).format(Date(stamp))

        // 2026-11-07：PC 每轮 candidates 中继前已把同一份 19 列主表写到 COS；
        // APK 收到推送后立刻下载 push_latest.json → 写入「持仓 → pc 精选」，无需用户点下载。
        if (kind in STOCK_KINDS) {
            scope.launch {
                runCatching { com.chin.stockanalysis.daemon.PushBundleIngest.ingest(context) }
                    .onFailure { Log.w(TAG, "PC candidates 推送消费失败: ${it.message}") }
            }
        }

        // ★ 2026-09-22：非选股类推送（情报 / 信号 / 复盘 / 盘中总结…）改投**日志 Tab**。
        //   原先一律进「对话」，而盘中每 10 分钟一轮选股/情报，把对话刷得看不见真正问答
        //   —— 用户要求「对话 Tab 只显示我输入的指令和 AI 的响应」。
        //   日志 Tab 本来就是「PC 端 exe 输出」，这些节奏性推送正属此类。
        if (kind !in STOCK_KINDS) {
            val one = listOf(title, content).filter { it.isNotBlank() }.joinToString(" — ")
            if (one.isNotBlank()) {
                addMsgRow(one, prefix = "🔔", category = CAT_LOG, fromApk = false)
            }
            return
        }

        // ★★ 2026-09-22 用户方案A：**结构化表格段**（APK 原生渲染，不传图）。
        //   体积 12.2 KB vs 长图 1517 KB（**降约 124 倍**），且文字可复制、可搜索、
        //   点行看全字段。长图是当初为「微信比例字体」做的妥协，APK 没有这个约束。
        val sections = payload?.optJSONArray("sections")
        if (sections != null && sections.length() > 0) {
            addStockTable(sections, ts, title)
            appendStockFiles(payload, ts)      // 兼容：若同时带了附件（按需导出场景）
            return
        }

        // ① 优先用结构化清单（payload.list / codes / items）
        val list = payload?.optJSONArray("list")
            ?: payload?.optJSONArray("codes")
            ?: payload?.optJSONArray("items")
        if (list != null && list.length() > 0) {
            for (i in 0 until list.length()) {
                val it = list.get(i)
                if (it is JSONObject) {
                    addStockPick(
                        code = it.optString("code").ifBlank { it.optString("symbol") },
                        name = it.optString("name"),
                        price = it.optString("price"),
                        pct = it.optString("pct").ifBlank { it.optString("change") },
                        reason = it.optString("reason").ifBlank { it.optString("why") },
                        ts = ts
                    )
                } else {
                    addStockPick(code = it.toString(), ts = ts)
                }
            }
            // 2026-11-18 用户Q2/Q3：批量候选**一次性汇总展示**在「推送明细」，
            // 不再只写一行"见量化精选Tab"（用户找不到、且每次一行要向上翻）。
            if (title.isNotBlank() && !title.contains("竞价")) {
                val names = (0 until list.length()).joinToString("、") { i ->
                    val it = list.get(i)
                    if (it is JSONObject) {
                        val nm = it.optString("name").ifBlank { it.optString("code") }
                        val cd = it.optString("code").ifBlank { it.optString("symbol") }.takeLast(6)
                        "$nm($cd)"
                    } else it.toString()
                }
                addMsgRow("$title（${list.length()} 只）：\n$names\n👉 完整卡片见「精选」Tab",
                    prefix = STOCK_PREFIX, category = CAT_LOG, fromApk = false)
            }
            // ★ 2026-09-22：附件（合并长图 PNG / XLSX）—— 这是本轮新增的主通道。
            //   企业微信被屏蔽后，图片/文件**只有企微支持**，所以 APK 这条才是主通道。
            appendStockFiles(payload, ts)
            return
        }

        // 无结构化清单时也要处理附件（有些推送只带文件不带 list）
        appendStockFiles(payload, ts)

        // ② 没有结构化清单 → 只收真股票行；标题/详情/报告说明一律不进「精选」
        val lines = content.split("\n").map { it.trim() }
            .filter { it.isNotBlank(); looksLikeStockLine(it) }
        if (lines.isEmpty()) return
        for (line in lines) {
            val c6 = codeOf(line)
            val lp = localPick(c6)
            val nm = lp?.optString("name")?.takeIf { it.isNotBlank() }
                ?: Regex("([^ (]{2,10})[(][a-z]{0,2}[0-9]{6}[)]").find(line)?.groupValues?.get(1)
                ?: c6
            val sector = lp?.optString("sector")?.takeIf { it.isNotBlank() } ?: "—"
            val bits = mutableListOf<String>()
            bits.add("板块:$sector")
            lp?.optString("reason")?.takeIf { it.isNotBlank() }?.let { bits.add("入选理由:$it") }
            lp?.optString("buy")?.takeIf { it.isNotBlank() }?.let { bits.add("低吸:$it") }
            lp?.optString("sell")?.takeIf { it.isNotBlank() }?.let { bits.add("高抛:$it") }
            // 19 列主表：资金/筹码 + BB/WR 买卖点参考 + 股息率 + 仓位建议
            listOf(
                "mainCost" to "主力成本", "inst" to "机构/国家队",
                "bb" to "BB", "wr" to "WR", "div" to "股息%", "posAdvice" to "仓位"
            ).forEach { (k, label) ->
                lp?.optString(k)?.takeIf { it.isNotBlank() && it != "—" }
                    ?.let { bits.add("$label:$it") }
            }
            bits.add("原文:$line")
            addStockPick(code = c6, name = nm,
                price = lp?.optString("price")?.takeIf { it.isNotBlank() } ?: "",
                pct = "", reason = bits.joinToString(" / "), ts = ts)
        }
        if (title.isNotBlank()) {
            // 2026-11-18 用户Q3：推送明细里直接列出全部股票名，不再只写"见量化精选Tab"
            addMsgRow("$title（${lines.size} 只）：\n${lines.joinToString("\n")}\n👉 完整卡片见「精选」Tab",
                prefix = STOCK_PREFIX, category = CAT_LOG, fromApk = false)
        }
    }

    /**
     * 追加一条消息。
     *
     * ### 「结论 vs 过程」分工（2026-09-21 与用户确认的口径）
     * - **对话 Tab** = 结论：只放**一行摘要**（换行折叠、超长截断并标注「详见日志」）
     * - **日志 Tab** = 过程：完整原文 / 分步明细 / 任务流水
     * - **全部 Tab** = 完整时间线：对话 + 日志按发生顺序穿插，**不截断**
     *
     * 因此同一条内容在不同 Tab 里的详细程度是刻意不同的：
     * 对话里能一眼看清「发生了什么」，日志里才看「怎么发生的」。
     *
     * @param category CAT_CHAT(对话/结论) / CAT_LOG(PC 端 exe 日志)
     * @param fromApk  true=我方（右对齐绿气泡）；false=对端（左对齐）
     * @param prefix   来源标签，如 `我:` / `CodeBuddy:` / `🖥`
     */
    private fun addMsgRow(
        text: String,
        prefix: String = "",
        category: String = CAT_CHAT,
        fromApk: Boolean = false,
        persist: Boolean = true,
        card: Boolean = false,
        ts: String = "",
        status: String? = null
    ): MutableList<TextView> {
        val stamp = ts.ifBlank { nowTs() }
        val refs = mutableListOf<TextView>()
        fun add(containerCat: String, t: String, p: String, styleCat: String) {
            addTo(containerCat, t, p, styleCat, fromApk, stamp, status)?.let { refs.add(it) }
        }
        if (category == CAT_LOG) {
            add(CAT_ALL, text, prefix, CAT_LOG)                 // 时间线：完整
            add(CAT_LOG, text, prefix, CAT_LOG)                 // 日志：完整过程
            bump(CAT_ALL); bump(CAT_LOG)
        } else if (card) {
            // 结构化卡片（如选股清单）：多行直接进「对话」，**不折叠**、不转日志
            add(CAT_ALL, text, prefix, CAT_CHAT)
            add(CAT_CHAT, text, prefix, CAT_CHAT)
            bump(CAT_ALL); bump(CAT_CHAT)
            if (persist && !restoring) appendHistory(text, prefix, category, fromApk, card = true, ts = stamp)
            renderTabs(); autoScroll(); return refs
        } else {
            val full = if (prefix.isBlank()) text else "$prefix $text"
            val summary = summarize(text, prefix)
            val folded = summary != full                        // 被折叠 ⇒ 详情转入日志
            add(CAT_ALL, text, prefix, CAT_CHAT)                // 时间线：完整不截断
            add(CAT_CHAT, summary, "", CAT_CHAT)                // 对话：一行结论
            bump(CAT_ALL); bump(CAT_CHAT)
            if (folded) {
                add(CAT_LOG, text, prefix, CAT_CHAT)            // 日志：完整原文
                bump(CAT_LOG)
            }
        }
        if (persist && !restoring) appendHistory(text, prefix, category, fromApk, ts = stamp)
        renderTabs()
        autoScroll()
        return refs
    }

    // ── 聊天记录持久化（2026-09-21：重开面板不再从零开始）──

    private fun loadHistory(): JSONArray {
        val s = prefs().getString(PREF_HISTORY, null) ?: return JSONArray()
        return try {
            JSONArray(s)
        } catch (_: Exception) {
            JSONArray()
        }
    }

    private fun appendHistory(text: String, prefix: String, category: String,
                              fromApk: Boolean, card: Boolean = false, ts: String = "") {
        try {
            var arr = loadHistory()
            val obj = JSONObject().apply {
                put("t", text); put("p", prefix)
                put("c", category); put("me", fromApk)
                if (card) put("card", true)
                put("ts", ts.ifBlank { nowTs() })
            }
            arr.put(obj)
            if (arr.length() > HISTORY_MAX) {          // 超出上限 → 丢弃最旧的
                val trimmed = JSONArray()
                for (i in arr.length() - HISTORY_MAX until arr.length()) trimmed.put(arr.get(i))
                arr = trimmed
            }
            prefs().edit().putString(PREF_HISTORY, arr.toString()).apply()
            appendRing(PREF_PUSH_CACHE, obj, PUSH_CACHE_MAX)
        } catch (_: Exception) {
            // 持久化失败不应影响 UI 正常使用
        }
    }

    /** panel 创建时回放历史记录（回放期间 `restoring=true`，不再重复落盘）。 */
    private fun restoreHistory() {
        restoring = true
        try {
            var arr = loadHistory()
            if (arr.length() == 0) arr = loadRing(PREF_PUSH_CACHE)   // 跨日缓存兜底
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                addMsgRow(o.optString("t"), o.optString("p"),
                    o.optString("c", CAT_CHAT), o.optBoolean("me", false),
                    persist = false, card = o.optBoolean("card", false),
                    ts = o.optString("ts"))
            }
        } catch (_: Exception) {
        } finally {
            restoring = false
        }
        restoreStocks()     // ★ 选股结果是独立持久化的，单独回放
        renderTabs()
    }

    /** 2026-11-06：对话/精选/推送明细/日志每天自动清空一次（保留已读游标）。 */
    private fun dailyPurge() {
        val sp = prefs()
        val today = java.text.SimpleDateFormat("yyyy-MM-dd", java.util.Locale.CHINA)
            .format(java.util.Date())
        if (sp.getString(PREF_LAST_PURGE, "") == today) return
        sp.edit().putString(PREF_LAST_PURGE, today).apply()
        clearHistory(keepSeq = true)
    }

    /** 清空历史（同时重置 Tab 计数与容器；**「任务」Tab 不受影响**）。 */
    fun clearHistory(keepSeq: Boolean = false) {
        val ed = prefs().edit().remove(PREF_HISTORY).remove(PREF_STOCKS)
        if (!keepSeq) ed.remove(PREF_PUSH_CACHE).remove(PREF_STOCK_CACHE).putInt(PREF_SEQ, 0)
        ed.apply()
        if (!keepSeq) lastReplySeq = 0
        chatBoxes.forEach { (cat, box) -> if (cat != CAT_TASK) box.removeAllViews() }
        TAB_ORDER.forEach { cat -> if (cat != CAT_TASK) tabCounts[cat] = 0 }
        renderTabs()
    }

    // ── ★「股票」Tab：选中的股票（2026-09-22 新增）──
    //
    // 数据来源：PC 端推送到微信群的同时，经中继写 `pc/push/{deviceId}/`
    // （`relay_push.py`，kind="candidates"）。面板轮询拉取，**只挑选股结果**
    // 进这个 Tab —— 情报/信号等其他通知不进来，免得把选股淹没。
    // 本地用 SharedPreferences 持久化，关掉面板/重启进程都还在。

    // 2026-11-06：精选只收股票行；名称/板块/区间/理由从本地推送表补
    private val stockCodeRe = Regex("([0-9]{6})")

    private fun looksLikeStockLine(line: String): Boolean {
        if (!stockCodeRe.containsMatchIn(line)) return false
        val bad = listOf("daily_auto", "每日自动分析", "详情:", "报告", "口径:", "说明:", "合计", "生成于")
        return bad.none { line.contains(it) }
    }

    private fun codeOf(line: String): String =
        stockCodeRe.find(line)?.groupValues?.get(1) ?: ""

    private fun localPick(c6: String): JSONObject? {
        if (c6.isBlank()) return null
        return try {
            val f = java.io.File(context.filesDir, "push_latest.json")
            if (!f.exists()) return null
            val sec = JSONObject(f.readText()).optJSONObject("items")?.optJSONObject("picks") ?: return null
            val hdr = sec.optJSONArray("header") ?: return null
            val rows = sec.optJSONArray("rows") ?: return null
            val idx = HashMap<String, Int>()
            for (i in 0 until hdr.length()) idx[hdr.optString(i)] = i
            fun cell(r: JSONArray, key: String) = r.optString(idx[key] ?: -1)
            for (i in 0 until rows.length()) {
                val r = rows.optJSONArray(i) ?: continue
                val codeCell = cell(r, "代码")
                if (listOf(codeCell == c6, codeCell.endsWith(c6)).any { it }) {
                    return JSONObject().apply {
                        // 2026-12-02：主表名称列可能缺失/写成代码，统一过更名表。
                        put("name", com.chin.stockanalysis.util.StockNameFix.nameOf(
                            c6, cell(r, "名称")))
                        put("sector", cell(r, "板块"))
                        put("reason", cell(r, "入选理由"))
                        put("buy", cell(r, "低吸"))
                        put("sell", cell(r, "高抛"))
                        put("price", cell(r, "入选价"))
                        // 2026-11-07：19 列主表新增字段，一律按列名取值，
                        // 列顺序调整或旧 13 列兜底表都不会崩（缺列返回空串）。
                        put("mainCost", cell(r, "主力成本"))
                        put("inst", cell(r, "机构/国家队"))
                        put("bb", cell(r, "BB(BOLL)"))
                        put("wr", cell(r, "WR(10)"))
                        put("div", cell(r, "股息率%"))
                        put("posAdvice", cell(r, "仓位建议/止损"))
                    }
                }
            }
            null
        } catch (_: Exception) { null }
    }


    /**
     * 2026-12-02：远程「精选」只有代码没有名称的统一兜底。
     * 优先级：已知更名表 > 本地 push_latest 主表「名称」列 > 原值/代码。
     * 这里刻意不联网，推送到达时 push_latest 已在本地，避免在主线程卡 UI。
     */
    private fun normalizeRemoteName(code: String, supplied: String?): String {
        val c6 = code.takeLast(6)
        val fixed = com.chin.stockanalysis.util.StockNameFix.nameOf(c6, supplied)
        if (!com.chin.stockanalysis.stock.database.StockNameResolver
                .looksLikeCodeName(fixed, c6)) return fixed
        val pushed = localPick(c6)?.optString("name").orEmpty()
        val fromPush = com.chin.stockanalysis.util.StockNameFix.nameOf(c6, pushed)
        return if (!com.chin.stockanalysis.stock.database.StockNameResolver
                .looksLikeCodeName(fromPush, c6)) fromPush else fixed
    }

    /** 追加一条选股结果：完整卡片进「股票」Tab，一行摘要进「全部」。 */
    private fun addStockPick(
        code: String, name: String = "", price: String = "", pct: String = "",
        reason: String = "", ts: String = "", persist: Boolean = true
    ) {
        val t = ts.ifBlank { nowTs() }
        val finalName = normalizeRemoteName(code, name)
        chatBoxes[CAT_STOCK]?.addView(
            buildStockCard(code, finalName, price, pct, reason, t),
            LinearLayout.LayoutParams(MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                .apply { bottomMargin = 4.dp() })
        val one = listOf(code, finalName, price, pct).filter { it.isNotBlank() }.joinToString(" ")
        addTo(CAT_ALL, one, STOCK_PREFIX, CAT_STOCK, false, t, null)
        bump(CAT_STOCK)
        bump(CAT_ALL)
        if (persist) appendStock(code, finalName, price, pct, reason, t)
        renderTabs()
        autoScroll()
    }

    /**
     * 处理推送里的附件清单（`payload.files`）。
     *
     * PC 端每轮选股会产出「合并长图 PNG + XLSX」，上传到
     * `stockanalysis/bridge/files/<ascii_key>`，payload 只带 key + 元信息。
     */
    /**
     * 「股票」Tab 的**原生表格**（2026-09-22 用户方案A）。
     *
     * ## 为什么不再显示长图
     *
     * 长图是当初为「**微信比例字体**」做的妥协（文本表在微信里会错乱），
     * 但 **APK 没有这个约束** —— 它可以画出真正对齐的表。
     * 实测结构化 payload **12.2 KB vs 长图 1517 KB（降约 124 倍）**。
     *
     * ## 手机上的取舍
     *
     * 完整表 29 列，手机上横向铺开会滚到看不见「股票名称」。
     * 所以**内联只放关键列**（`TABLE_INLINE_COLS`），**点行**再看全部字段。
     * 兜底：若 PC 改表头导致这些列都找不到，退化为前 8 列。
     */
    private fun addStockTable(sections: JSONArray, ts: String, title: String) {
        val box = chatBoxes[CAT_STOCK] ?: return
        for (si in 0 until sections.length()) {
            val sec = sections.optJSONObject(si) ?: continue
            val headArr = sec.optJSONArray("header") ?: continue
            val rowsArr = sec.optJSONArray("rows") ?: continue
            if (rowsArr.length() == 0) continue
            val head = (0 until headArr.length()).map { headArr.optString(it) }

            // 内联列：19 列统一口径优先（命中 >=4 列），否则回落 36 列归档列组；
            // 两组都没命中就用前 8 列。
            val modern = TABLE_INLINE_COLS_19.mapNotNull { w -> head.indexOf(w).takeIf { it >= 0 } }
            var cols = if (modern.size >= 4) modern
            else TABLE_INLINE_COLS.mapNotNull { w -> head.indexOf(w).takeIf { it >= 0 } }
            if (cols.isEmpty()) cols = (0 until minOf(head.size, 8)).toList()

            val card = LinearLayout(context).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(8.dp(), 8.dp(), 8.dp(), 8.dp())
                background = rnd(0xFFE3F2FD.toInt(), 8.dp())
            }
            card.addView(TextView(context).apply {
                text = "📊 ${sec.optString("title").ifBlank { title }}（${rowsArr.length()} 行）"
                textSize = 13f
                setTypeface(null, Typeface.BOLD)
                setTextColor(0xFF0D47A1.toInt())
                enableCopy()
            })

            // 2026-12-10 用户口径：推送不再出表格，只出可点击文字行。
            for (r in 0 until rowsArr.length()) {
                val cells = rowsArr.optJSONArray(r) ?: continue
                val vals = cols.map { i -> if (i < cells.length()) cells.optString(i) else "" }
                val line = vals.filter { it.isNotBlank() }.joinToString("  ")
                val codeIdx = head.indexOfFirst { it == "代码" || it == "股票代码" }
                val code = if (codeIdx >= 0 && codeIdx < cells.length()) cells.optString(codeIdx) else ""
                val nameIdx = head.indexOf("名称")
                val name = if (nameIdx >= 0 && nameIdx < cells.length()) cells.optString(nameIdx) else ""
                card.addView(TextView(context).apply {
                    text = line
                    textSize = 12f
                    setTextColor(Color.parseColor("#1565C0"))
                    setPadding(0, 3.dp(), 0, 3.dp())
                    isClickable = true
                    setOnClickListener {
                        var c: android.content.Context? = context
                        while (c is android.content.ContextWrapper && c !is android.app.Activity) c = c.baseContext
                        val act = c as? androidx.fragment.app.FragmentActivity
                        if (act != null && code.isNotBlank()) {
                            com.chin.stockanalysis.ui.StockDetailNavigator.navigateFromActivity(act, code, name)
                        } else if (act != null) {
                            showRowDetail(sec.optString("title"), head, cells)
                        }
                    }
                })
            }
            card.addView(TextView(context).apply {
                text = "点击任意行 → 查看全部 ${head.size} 个字段（长按可复制）"
                textSize = 10f
                setTextColor(0xFF78909C.toInt())
                setPadding(0, 4.dp(), 0, 0)
            })
            // ★ 按需导出 XLSX：默认**不上传**（用户方案A 省流量），点这里才让 PC 上传。
            card.addView(TextView(context).apply {
                text = "📥 导出 XLSX（按需上传）"
                textSize = 12f
                gravity = Gravity.CENTER
                setTextColor(Color.WHITE)
                setPadding(0, 7.dp(), 0, 7.dp())
                background = rnd(0xFF1565C0.toInt(), 6.dp())
                setOnClickListener { requestXlsxExport() }
            }, LinearLayout.LayoutParams(
                MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { topMargin = 6.dp() })
            card.addView(TextView(context).apply {
                text = ts
                textSize = 10f
                setTextColor(0xFF90A4AE.toInt())
                setPadding(0, 2.dp(), 0, 0)
            })
            box.addView(card, LinearLayout.LayoutParams(
                MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { bottomMargin = 6.dp() })
        }
        bump(CAT_STOCK)
        renderTabs()
        autoScroll()
    }

    /**
     * 请求 PC 上传本轮 XLSX（**按需**，不是每轮都传）。
     *
     * 用户方案A：长图不传、XLSX 也不随每轮推送上传 —— 只有点这里才让 PC 上传一次
     * 到 COS，再把 key 以 `kind=candidates` 回传；APK 的 `appendStockFiles`
     * 会接到并给出下载按钮。
     *
     * 走 `/export` 这类**确定性指令**（PC 侧 `_msg_responder` 直接处理，不进 LLM）：
     * 省 token，且结果可预期 —— 不该让 LLM 决定"上传哪个文件"。
     */
    private fun requestXlsxExport() {
        Toast.makeText(context, "已请求导出，上传完成后会自动出现下载项…", Toast.LENGTH_SHORT).show()
        scope.launch {
            try {
                val r = PcBridgeClient.sendMsg(content = "/export xlsx")
                val j = JSONObject(r)
                if (!j.optBoolean("ok", false)) {
                    Toast.makeText(context,
                        "请求失败: ${j.optString("error", "未知")}", Toast.LENGTH_LONG).show()
                }
            } catch (e: Exception) {
                Toast.makeText(context, "请求失败: ${e.message}", Toast.LENGTH_LONG).show()
            }
        }
    }

    /** 表格的一行（表头加粗灰底；数据行白底）。单元格可长按复制。 */
    private fun buildTableRow(vals: List<String>, isHead: Boolean): View =
        LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(5.dp(), 5.dp(), 5.dp(), 5.dp())
            background = rnd(if (isHead) 0xFFD6E4F0.toInt() else 0xFFFFFFFF.toInt(), 4.dp())
            for (v in vals) {
                val multi = v.contains("\n")
                addView(TextView(context).apply {
                    text = v.ifBlank { "—" }
                    textSize = 11f
                    if (isHead) setTypeface(null, Typeface.BOLD)
                    setTextColor(if (isHead) 0xFF37474F.toInt() else 0xFF263238.toInt())
                    if (multi) {
                        // 国家队列（国/基/社/北）用 \n 分行 → 允许换行，避免被单行截断
                        setHorizontallyScrolling(false)
                        maxLines = 6
                    } else {
                        setSingleLine(true)
                        setHorizontallyScrolling(true)
                    }
                    enableCopy()
                    setPadding(5.dp(), 0, 5.dp(), 0)
                }, LinearLayout.LayoutParams(
                    if (multi) 120.dp() else (if (v.length > 6) 98.dp() else 74.dp()),
                    ViewGroup.LayoutParams.WRAP_CONTENT))
            }
        }

    /** 点行 → 弹出全部字段（隐藏空值/占位），可长按复制。 */
    private fun showRowDetail(title: String, head: List<String>, cells: JSONArray) {
        val lines = ArrayList<String>()
        for (i in head.indices) {
            val v = if (i < cells.length()) cells.optString(i) else ""
            if (v.isNotBlank() && v != "—") lines.add("${head[i]}: $v")
        }
        val tv = TextView(context).apply {
            text = lines.joinToString("\n").ifBlank { "（无有效字段）" }
            textSize = 12f
            setTextColor(0xFF263238.toInt())
            setPadding(20.dp(), 16.dp(), 20.dp(), 16.dp())
            setTextIsSelectable(true)
        }
        android.app.AlertDialog.Builder(context)
            .setTitle(title.ifBlank { "标的详情" })
            .setView(ScrollView(context).apply { addView(tv) })
            .setPositiveButton("关闭", null)
            .show()
    }

    private fun appendStockFiles(payload: JSONObject?, ts: String) {
        val files = payload?.optJSONArray("files") ?: return
        for (i in 0 until files.length()) {
            val f = files.optJSONObject(i) ?: continue
            addStockFile(
                name = f.optString("name"),
                key = f.optString("key"),
                type = f.optString("type"),
                size = f.optLong("size"),
                ts = ts,
            )
        }
    }

    /**
     * 「股票」Tab 的附件卡（合并长图 / XLSX）。
     *
     * ## 为什么按需下载而不是随推送下发
     *
     * 长图几百 KB、XLSX 可达几 MB，而中继箱是给**几十 KB 的小 JSON** 用的，
     * APK 每 3 秒轮询一次 —— 塞大文件会同时压垮 COS 流量与内存。
     * 所以 payload 只给 key，**要看再下载**（原则：推送轻、拉取重）。
     *
     * 图片自动加载（一眼看到成果）；表格类手动点，避免无谓流量与误触。
     */
    private fun addStockFile(name: String, key: String, type: String, size: Long, ts: String) {
        if (key.isBlank()) return
        val box = chatBoxes[CAT_STOCK] ?: return

        val card = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(10.dp(), 8.dp(), 10.dp(), 8.dp())
            background = rnd(0xFFE8F5E9.toInt(), 8.dp())
        }
        val szTxt = if (size > 0) "  (%.0f KB)".format(size / 1024.0) else ""
        card.addView(TextView(context).apply {
            text = "📎 $name$szTxt"
            textSize = 12f
            setTypeface(null, Typeface.BOLD)
            setTextColor(0xFF1B5E20.toInt())
            enableCopy()
        })
        val status = TextView(context).apply {
            text = if (type == "image") "⏳ 正在加载长图…" else "⏳ 未下载（点下方按钮）"
            textSize = 11f
            setTextColor(0xFF607D8B.toInt())
            setPadding(0, 3.dp(), 0, 0)
        }
        card.addView(status)

        val load: () -> Unit = {
            status.text = "⏳ 下载中…"
            scope.launch {
                val bytes = try {
                    CosRelayClient.downloadObject(context, key)
                } catch (_: Exception) {
                    null
                }
                when {
                    bytes == null || bytes.isEmpty() ->
                        status.text = "❌ 下载失败（中继不可用 / 对象不存在）"

                    type == "image" -> {
                        val bmp = android.graphics.BitmapFactory
                            .decodeByteArray(bytes, 0, bytes.size)
                        if (bmp == null) {
                            status.text = "❌ 图片解码失败"
                        } else {
                            val iv = ImageView(context).apply {
                                setImageBitmap(bmp)
                                adjustViewBounds = true
                                setPadding(0, 6.dp(), 0, 0)
                                isClickable = true
                                setOnClickListener { showZoomDialog(bmp) }
                            }
                            card.addView(iv, LinearLayout.LayoutParams(
                                MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
                            status.text = "🖼 长图已加载（%.0f KB，点图放大）".format(bytes.size / 1024.0)
                        }
                    }

                    else -> {
                        // 表格类：落盘到 cacheDir；能开就交给系统应用，不能开则给出路径
                        val safe = name.ifBlank { "picks.xlsx" }
                        val f = java.io.File(context.cacheDir, safe)
                        try {
                            f.writeBytes(bytes)
                            status.text = "✅ 已保存 ${f.name}（%.0f KB）".format(bytes.size / 1024.0)
                            tryOpenFile(f)
                        } catch (e: Exception) {
                            status.text = "❌ 保存失败：${e.message}"
                        }
                    }
                }
            }
        }

        if (type == "image") {
            load()          // 图片自动加载
        } else {
            card.addView(TextView(context).apply {
                text = "📥 下载并打开"
                textSize = 12f
                gravity = Gravity.CENTER
                setTextColor(Color.WHITE)
                setPadding(0, 7.dp(), 0, 7.dp())
                background = rnd(0xFF2E7D32.toInt(), 6.dp())
                setOnClickListener { load() }
            }, LinearLayout.LayoutParams(MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
                .apply { topMargin = 6.dp() })
        }
        card.addView(TextView(context).apply {
            text = ts
            textSize = 10f
            setTextColor(0xFF90A4AE.toInt())
            setPadding(0, 3.dp(), 0, 0)
        })

        box.addView(card, LinearLayout.LayoutParams(
            MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply { bottomMargin = 4.dp() })
        bump(CAT_STOCK)
        renderTabs()
        autoScroll()
    }

    /** 全屏看图（pinch 缩放 / 双击放大 / 单击关闭）—— 微信式体验。 */
    private fun showZoomDialog(bmp: android.graphics.Bitmap) {
        val dialog = android.app.Dialog(context, android.R.style.Theme_Black_NoTitleBar_Fullscreen)
        val iv = ZoomImageView(context).apply {
            setImageBitmap(bmp)
            onTap = { dialog.dismiss() }
        }
        dialog.setContentView(iv, ViewGroup.LayoutParams(MATCH_PARENT, MATCH_PARENT))
        dialog.show()
    }

    /**
     * 尝试用系统应用打开已落盘的表格。
     *
     * 走 FileProvider 是正路，但**需要 manifest 声明 + paths 资源**；
     * 若未配置会抛异常 —— 这里**不静默失败**，而是明确提示文件路径，
     * 用户仍可在文件管理器里打开。避免为了"能打开"而在清单里加权限。
     */
    private fun tryOpenFile(f: java.io.File) {
        try {
            val uri = androidx.core.content.FileProvider.getUriForFile(
                context, context.packageName + ".fileprovider", f)
            val mime = when {
                f.name.endsWith(".xlsx") ->
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                f.name.endsWith(".csv") -> "text/csv"
                else -> "*/*"
            }
            val it = Intent(Intent.ACTION_VIEW).apply {
                setDataAndType(uri, mime)
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            context.startActivity(Intent.createChooser(it, "打开表格"))
        } catch (e: Exception) {
            Toast.makeText(context,
                "已存到 ${f.absolutePath}\n（未配置 FileProvider，无法直接打开，可从文件管理器打开）",
                Toast.LENGTH_LONG).show()
        }
    }

    /** 选股卡片：代码·名称 / 价格·涨幅 / 理由 / 时间。 */
    private fun buildStockCard(
        code: String, name: String, price: String, pct: String, reason: String, ts: String
    ): View = LinearLayout(context).apply {
        orientation = LinearLayout.VERTICAL
        setPadding(10.dp(), 8.dp(), 10.dp(), 8.dp())
        // 2026-11-25 用户要求：点击精选卡片直接进股票详情页
        // 注意：子TextView setTextIsSelectable 会吞父点击 → 子view也绑定同一跳转
        fun jumpDetail() {
            try {
                // ContextThemeWrapper 要逐层 unwrap 才能拿到 Activity
                var ctx: android.content.Context? = context
                while (ctx is android.content.ContextWrapper && ctx !is android.app.Activity) {
                    ctx = ctx.baseContext
                }
                val act = ctx as? androidx.fragment.app.FragmentActivity
                val frag = act?.supportFragmentManager?.fragments
                    ?.firstOrNull { it is com.chin.stockanalysis.ui.RemoteTabFragment }
                if (frag != null) {
                    com.chin.stockanalysis.ui.StockDetailNavigator
                        .navigateFromFragment(frag, code, name)
                } else if (act != null) {
                    com.chin.stockanalysis.ui.StockDetailNavigator
                        .navigateFromActivity(act, code, name)
                }
            } catch (e: Exception) {
                android.widget.Toast.makeText(context, "打开详情失败: ${e.message}",
                    android.widget.Toast.LENGTH_SHORT).show()
            }
        }
        setOnClickListener { jumpDetail() }
        // 子view可复制会拦截点击，给所有子TextView单独绑定
        background = rnd(0xFFE3F2FD.toInt(), 8.dp())
        addView(TextView(context).apply {
            // 2026-12-02：名称在前、代码在后，且名称是代码样式时不再重复显示两遍代码。
            val shownName = name.takeIf {
                !com.chin.stockanalysis.stock.database.StockNameResolver
                    .looksLikeCodeName(it, code)
            }
            text = if (shownName.isNullOrBlank()) code else "$shownName  $code"
            textSize = 14f
            setTypeface(null, Typeface.BOLD)
            setTextColor(0xFF0D47A1.toInt())
            enableCopy()                        // ★ 代码/名称可复制
        })
        // 2026-11-25 用户要求：加六维波谷/Wave共振分级 + 高胜率特殊标志
        // 数据源：push_latest.json 顶层 wave_alerts（PC推送的S/A/B/C分级）
        val alert = runCatching {
            com.chin.stockanalysis.daemon.PcCandidateBridge
                .readWaveAlerts(context.applicationContext)
        }.getOrNull()?.let { wa ->
            (wa.alerts + wa.watch).firstOrNull { a ->
                a.code.takeLast(6) == code.takeLast(6)
            }
        }
        // 优先用PC推送的分级；没有则本机算（六维+Wave共振+市场闸门+D型）
        val gradeTxt: String
        val gradeColor: String
        var waveTxt = ""
        if (alert != null) {
            val special = when (alert.grade) {
                "S" -> "⚡极好·建议重仓"; "A" -> "🔥很好·建议多买"
                "B" -> "✅较好·正常仓"; else -> "○普通·小仓"
            }
            gradeTxt = "$special  六维胜率${alert.win.toInt()}%/期望${alert.avg}%"
            gradeColor = when (alert.grade) {
                "S" -> "#D32F2F"; "A" -> "#F57C00"
                "B" -> "#1976D2"; else -> "#757575"
            }
            // 2026-11-25 双向 wave：明确显示向上/向下 + 拐头动作 + 留仓做T
            if (alert.waveWhy.isNotBlank()) {
                val dirEmoji = when (alert.waveDir) { "UP" -> "📈"; "DOWN" -> "📉"; else -> "➖" }
                waveTxt = "$dirEmoji ${alert.waveWhy}" +
                    (if (alert.buyType.isNotBlank()) " · ${alert.buyType}" else "")
            }
            // 2026-12-13 主战场特殊标记（改名后）：B=ZigZag陡拐 / A=分形突破；缠论档已删
            if (alert.mainFlag.isNotBlank()) {
                waveTxt = "${alert.mainFlag}  $waveTxt"
            }
            // 2026-11-26 题材龙头标记（🔥题材龙头可入手 / 🎯游资龙头高风险 / 🔄反包龙头 / 📈趋势龙头）
            if (alert.themeTag.isNotBlank()) {
                waveTxt = "${alert.themeTag}  $waveTxt"
            }
        } else {
            // 本机兜底：不阻塞查库，显示提示（完整六维判定见埋伏面板「本地」列/详情页）
            gradeTxt = "○ 六维/Wave：本机判定见埋伏面板·详情页"
            gradeColor = "#90A4AE"
        }
        addView(TextView(context).apply {
            text = gradeTxt
            textSize = 10.5f
            setTextColor(android.graphics.Color.parseColor(gradeColor))
            setPadding(0, 2.dp(), 0, 0)
            setTypeface(null, android.graphics.Typeface.BOLD)
            enableCopy()
            setOnClickListener { jumpDetail() }
        })
        if (waveTxt.isNotBlank()) addView(TextView(context).apply {
            text = waveTxt
            textSize = 10f
            setTextColor(android.graphics.Color.parseColor("#26C6DA"))
            setPadding(0, 2.dp(), 0, 0)
            enableCopy()
            setOnClickListener { jumpDetail() }
        })
        val mid = listOf(price, pct).filter { it.isNotBlank() }.joinToString("   ")
        if (mid.isNotBlank()) addView(TextView(context).apply {
            text = mid
            textSize = 12f
            setTextColor(0xFF37474F.toInt())
            setPadding(0, 2.dp(), 0, 0)
            enableCopy()
            setOnClickListener { jumpDetail() }
        })
        if (reason.isNotBlank()) addView(TextView(context).apply {
            text = reason
            textSize = 11f
            setTextColor(0xFF607D8B.toInt())
            setPadding(0, 2.dp(), 0, 0)
            setSingleLine(false)
            setHorizontallyScrolling(true)      // 长理由不撑破布局，可横向拖
            enableCopy()
            setOnClickListener { jumpDetail() }
        })
        addView(TextView(context).apply {
            text = ts
            textSize = 10f
            setTextColor(0xFF90A4AE.toInt())
            setPadding(0, 3.dp(), 0, 0)
            enableCopy()
            setOnClickListener { jumpDetail() }
        })
    }

    private fun appendStock(code: String, name: String, price: String, pct: String,
                            reason: String, ts: String) {
        try {
            val arr = loadStocks()
            val obj = JSONObject().apply {
                put("code", code); put("name", name); put("price", price)
                put("pct", pct); put("reason", reason); put("ts", ts)
            }
            arr.put(obj)
            val trimmed = JSONArray()
            val from = if (arr.length() > STOCK_MAX) arr.length() - STOCK_MAX else 0
            for (i in from until arr.length()) trimmed.put(arr.get(i))
            prefs().edit().putString(PREF_STOCKS, trimmed.toString()).apply()
            appendRing(PREF_STOCK_CACHE, obj, STOCK_CACHE_MAX)
        } catch (_: Exception) {
            // 持久化失败不影响 UI
        }
    }

    private fun loadStocks(): JSONArray {
        val s = prefs().getString(PREF_STOCKS, null) ?: return JSONArray()
        return try { JSONArray(s) } catch (_: Exception) { JSONArray() }
    }

    /** 读取跨日环形缓存。 */
    private fun loadRing(key: String): JSONArray {
        val s = prefs().getString(key, null) ?: return JSONArray()
        return try { JSONArray(s) } catch (_: Exception) { JSONArray() }
    }

    /** 环形追加（按 ts+text+code 去重，超过 max 丢弃最旧）。 */
    private fun appendRing(key: String, obj: JSONObject, max: Int) {
        try {
            val arr = loadRing(key)
            val sig = obj.optString("t") + "|" + obj.optString("ts") + "|" + obj.optString("code")
            for (i in 0 until arr.length()) {
                val ex = arr.getJSONObject(i)
                if (ex.optString("t") + "|" + ex.optString("ts") + "|" + ex.optString("code") == sig) {
                    arr.remove(i); break
                }
            }
            arr.put(obj)
            val trimmed = JSONArray()
            val from = if (arr.length() > max) arr.length() - max else 0
            for (i in from until arr.length()) trimmed.put(arr.get(i))
            prefs().edit().putString(key, trimmed.toString()).apply()
        } catch (_: Exception) { }
    }

    /** 回放已保存的选股结果（panel 创建时调用）。 */
    private fun restoreStocks() {
        try {
            val arr = loadStocks()
            if (arr.length() == 0) {
                val cache = loadRing(PREF_STOCK_CACHE)
                if (cache.length() > 0) {
                    for (i in 0 until cache.length()) {
                        val o = cache.getJSONObject(i)
                        addStockPick(o.optString("code"), o.optString("name"),
                            o.optString("price"), o.optString("pct"),
                            o.optString("reason"), o.optString("ts"), persist = false)
                    }
                    return
                }
                chatBoxes[CAT_STOCK]?.addView(TextView(context).apply {
                    text = "暂无量化精选记录。\nPC 端推送选股结果（kind=candidates）后会自动出现在这里，并保留在本地。"
                    textSize = 11f
                    setTextColor(0xFF90A4AE.toInt())
                    setPadding(8.dp(), 14.dp(), 8.dp(), 14.dp())
                })
                return
            }
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                addStockPick(o.optString("code"), o.optString("name"),
                    o.optString("price"), o.optString("pct"),
                    o.optString("reason"), o.optString("ts"), persist = false)
            }
        } catch (_: Exception) {
        }
    }

    /** 往指定 Tab 容器追加一行（View 只能有一个父容器 → 每个 Tab 各建一份实例）。 */
    private fun addTo(containerCat: String, text: String, prefix: String,
                      styleCat: String, fromApk: Boolean,
                      ts: String, status: String?): TextView? {
        val ref = buildRow(text, prefix, styleCat, fromApk, ts, status)
        chatBoxes[containerCat]?.addView(
            ref.root, LinearLayout.LayoutParams(MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        return ref.statusTv
    }

    private fun bump(cat: String) { tabCounts[cat] = (tabCounts[cat] ?: 0) + 1 }

    /**
     * 对话用的**一行结论**：换行折叠成「 / 」、超长截断并提示详见日志。
     * 与完整原文不同（即发生折叠）时，调用方会把完整内容额外投放到「日志」Tab。
     */
    private fun summarize(text: String, prefix: String): String {
        val multiline = text.contains("\n")
        val one = text.replace(Regex("\\s*\\n+\\s*"), " / ").trim()
        val folded = multiline || one.length > CHAT_SUMMARY_MAX
        val head = if (one.length <= CHAT_SUMMARY_MAX) one else one.take(CHAT_SUMMARY_MAX) + "…"
        val s = if (prefix.isBlank()) head else "$prefix $head"
        return if (folded) "$s  （详见日志）" else s
    }

    /** 一行消息的视图引用：root 用于挂载，statusTv 用于后续更新「发送中/已送达/失败」。 */
    private class RowRef(val root: View, val statusTv: TextView?)

    /**
     * 构建单条气泡行（QQ 风格）：气泡 + 下方一行小字「时间戳 · 发送状态」。
     * 每行的气泡再套一层 HorizontalScrollView 以支持左右滚动。
     */
    /**
     * 让文本可被**长按选中 / 复制**（2026-09-22：对话·股票·任务·日志·全部 五个 Tab 全支持）。
     *
     * 用 Android 原生能力 `setTextIsSelectable(true)`：长按弹出系统「全选/复制」菜单，
     * 能正确复制**用户选中的部分**，比自己写剪贴板更稳（也自带粘贴光标）。
     *
     * 两个注意点：
     * - 该方法内部已把 TextView 设为可聚焦，无需再设 `isFocusableInTouchMode`，
     *   否则父容器（HorizontalScrollView）的横向拖动会被首个长按抢走。
     * - 与「长行横向滚动」不冲突：选择由系统处理，滚动仍归外层容器。
     */
    private fun TextView.enableCopy() {
        setTextIsSelectable(true)
        // 选中后光标可见；不改变布局，也不拦截触摸
        setCursorVisible(true)
    }

    private fun buildRow(
        text: String,
        prefix: String,
        category: String,
        fromApk: Boolean,
        ts: String,
        status: String?
    ): RowRef {
        val bubble = TextView(context).apply {
            // 2026-11-24：老推送写「量化精选」，APK 实际 Tab 叫「精选」→ 统一显示名，避免找不到
            val fixedText = text.replace("量化精选", "精选")
            this.text = if (prefix.isBlank()) fixedText else "$prefix $fixedText"
            textSize = 12f
            setTextColor(
                if (fromApk) Color.WHITE
                else if (category == CAT_LOG) 0xFFCFD8DC.toInt()
                else if (category == CAT_STOCK) 0xFF0D47A1.toInt()   // ★ 选股：蓝字
                else 0xFF263238.toInt()
            )
            setPadding(10.dp(), 6.dp(), 10.dp(), 6.dp())
            background = rnd(
                if (fromApk) 0xFF2E7D32.toInt()
                else if (category == CAT_LOG) 0xFF263238.toInt()
                else if (category == CAT_STOCK) 0xFFBBDEFB.toInt()   // ★ 选股：浅蓝底
                else 0xFFDCEDC8.toInt(), 8.dp()
            )
            // 关键：关掉自动换行、仍保留 \n 换行 → 超长行交给外层横向滚动
            setSingleLine(false)
            setHorizontallyScrolling(true)
            enableCopy()                        // ★ 长按可选中/复制
            // 2026-11-24 用户反馈：「见量化精选Tab」提示点不了且Tab实际叫「精选」。
            // 在渲染层统一处理（覆盖实时推送 + 历史回放两条路径）。
            if ((text.contains("量化精选") || text.contains("见「精选」Tab")) &&
                category != CAT_STOCK) {
                setTextColor(0xFF4DD0E1.toInt())
                setOnClickListener {
                    chatFilter = CAT_STOCK
                    renderTabs()
                    autoScroll()
                }
            }
        }
        val hsv = HorizontalScrollView(context).apply {
            isFillViewport = false              // 短气泡保持内容宽度，长气泡才横向滚
            isHorizontalScrollBarEnabled = true
            addView(bubble, ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        }
        // ── 气泡下方的小字：时间戳 + 发送状态（QQ/微信风格）──
        val meta = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        meta.addView(TextView(context).apply {
            this.text = ts
            textSize = 9f
            setTextColor(0xFF9E9E9E.toInt())
            enableCopy()
        })
        val statusTv = TextView(context).apply {
            this.text = status.orEmpty()
            textSize = 9f
            setTextColor(0xFF9E9E9E.toInt())
            setPadding(6.dp(), 0, 0, 0)
            visibility = if (status.isNullOrBlank()) View.GONE else View.VISIBLE
            enableCopy()
        }
        meta.addView(statusTv)

        val col = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            gravity = if (fromApk) Gravity.END else Gravity.START
            addView(hsv, LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            addView(meta, LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
                topMargin = 1.dp()
            })
        }
        val row = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = if (fromApk) Gravity.END else Gravity.START
        }
        row.addView(col, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        row.layoutParams = LinearLayout.LayoutParams(
            MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT).apply {
            topMargin = 3.dp()
            leftMargin = if (fromApk) 40.dp() else 0
            rightMargin = if (fromApk) 0 else 40.dp()
        }
        return RowRef(row, statusTv)
    }

    /** 更新某条消息的发送状态（并可选若干毫秒后自动清空，QQ 的「已读」淡出效果）。 */
    private fun setStatus(refs: List<TextView>, text: String, okColor: Int? = null,
                          clearAfterMs: Long = 0) {
        refs.forEach { tv ->
            tv.text = text
            tv.visibility = if (text.isBlank()) View.GONE else View.VISIBLE
            if (okColor != null) tv.setTextColor(okColor)
            if (clearAfterMs > 0) {
                tv.postDelayed({
                    tv.text = ""
                    tv.visibility = View.GONE
                }, clearAfterMs)
            }
        }
    }

    private fun nowTs() = SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date())

    // ── Tab 切换：只显示当前 Tab 的滚动容器，其余彻底隐藏（内容互不干扰） ──

    private fun setChatFilter(cat: String) {
        chatFilter = cat
        renderTabs()
        autoScroll()
    }

    /** 渲染 Tab：高亮当前项 + 显示各自条数（对话 3 / 精选 N / 推送明细 N / 日志 N）。
     *
     *  ★ 2026-11-05 修「四个 Tab 内容区很矮」：bodyHost 里装的是 **HorizontalScrollView**
     *    （每个 weight=1），以前这里只切了内层 ScrollView 的 VISIBLE/GONE，外层 4 个容器
     *    始终全 VISIBLE → LinearLayout 把高度平分成 4 份，当前 Tab 只占 1/4，其余 3/4 空白。
     *    现在外层容器一起切，当前 Tab 独占从 Tab 标题行到输入框的全部剩余高度。
     */
    private fun renderTabs() {
        filterTabs.forEach { (cat, tv) ->
            val on = (cat == chatFilter)
            tv.text = "${tabLabels[cat] ?: cat} ${tabCounts[cat] ?: 0}"
            tv.setTextColor(if (on) Color.WHITE else 0xFF546E7A.toInt())
            tv.background = rnd(if (on) 0xFF4527A0.toInt() else 0xFFDDDDDD.toInt(), 12.dp())
        }
        chatScrolls.forEach { (c, sv) ->
            sv.visibility = if (c == chatFilter) View.VISIBLE else View.GONE
        }
        chatHosts.forEach { (c, hsv) ->
            hsv.visibility = if (c == chatFilter) View.VISIBLE else View.GONE
        }
        // 切 Tab 时先把内容盒高度对齐到整块内容区，避免「先出现在中部、再跳到底部」。
        // 首次构造时 bodyHost.height=0（还没布局），交给上面的 OnLayoutChangeListener 兜底。
        val hostH = (chatHosts[chatFilter]?.parent as? View)?.height ?: 0
        if (hostH > 0) {
            chatBoxes[chatFilter]?.let { box ->
                if (box.minimumHeight != hostH) box.minimumHeight = hostH
            }
        }
    }

    /** 把**当前可见**的 Tab 滚到底部（隐藏的 Tab 不打扰，各自保留自己的滚动位置）。 */
    private fun autoScroll() {
        val sv = chatScrolls[chatFilter] ?: return
        sv.post { sv.fullScroll(View.FOCUS_DOWN) }
    }

    /** 中继状态：设备 ID（如 sms9280-xxxx）+ **具体同步时间点**（绝对时间，非「X分钟前」）。 */
    private fun syncStatusText(): String {
        val dev = CosRelayClient.deviceId(context)
        val last = CosRelayClient.lastOkAt(context)
        val t = if (last <= 0L) "尚未同步"
        else SimpleDateFormat("MM-dd HH:mm:ss", Locale.getDefault()).format(Date(last))
        return "$dev · 同步时间 $t"
    }

    private fun submit(taskType: String, params: Map<String, String> = emptyMap()) {
        statusTv?.text = "提交任务 $taskType …"
        scope.launch {
            try {
                val pj = org.json.JSONObject()
                params.forEach { (k, v) -> pj.put(k, v) }
                val r = PcBridgeClient.submitTask(taskType = taskType, params = pj)
                val j = JSONObject(r)
                if (j.optBoolean("ok", false)) {
                    val tid = j.optString("task_id")
                    statusTv?.text = "✅ 已提交 $taskType（$tid）"
                    Toast.makeText(context, "任务已提交: $tid", Toast.LENGTH_SHORT).show()
                    startPolling(tid)
                } else {
                    statusTv?.text = "❌ ${j.optString("error", "提交失败")}"
                }
            } catch (e: Exception) {
                statusTv?.text = "❌ 提交失败: ${e.message}"
            }
        }
    }

    /**
     * 与 [submit] 同效，但**同步返回结果**（供同步页 row 的 suspend 回调复用）。
     * 中继调用放 IO 线程，避免主线程阻塞。
     */
    private suspend fun submitAwait(taskType: String): Result<String> = try {
        val r = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            PcBridgeClient.submitTask(taskType = taskType)
        }
        val j = JSONObject(r)
        if (j.optBoolean("ok", false)) {
            val tid = j.optString("task_id")
            startPolling(tid)
            Result.success("已提交（任务 $tid）")
        } else {
            Result.failure(IllegalStateException(j.optString("error", "提交失败")))
        }
    } catch (e: Exception) {
        Result.failure(e)
    }

    private fun showLogs(taskId: String) {
        scope.launch {
            try {
                val r = PcBridgeClient.taskLogs(taskId = taskId, cursor = 0)
                val logs = JSONObject(r).optJSONArray("logs") ?: JSONArray()
                addMsgRow("── 任务 $taskId 日志（${logs.length()} 行）──",
                    prefix = PC_LOG_PREFIX, category = CAT_LOG)
                for (i in 0 until logs.length()) {
                    val item = logs.getJSONObject(i)
                    addMsgRow("${item.optString("ts")}  ${item.optString("line")}",
                        prefix = PC_LOG_PREFIX, category = CAT_LOG)
                }
            } catch (e: Exception) {
                statusTv?.text = "❌ 日志获取失败: ${e.message}"
            }
        }
    }

    /** 轮询任务状态与日志直到结束 */
    private fun startPolling(taskId: String) {
        if (compact) return
        pollJob?.cancel()
        pollJob = scope.launch {
            var cursor = 0
            while (isActive) {
                try {
                    val r = PcBridgeClient.taskLogs(taskId = taskId, cursor = cursor)
                    val j = JSONObject(r)
                    val logs = j.optJSONArray("logs") ?: JSONArray()
                    for (i in 0 until logs.length()) {
                        val item = logs.getJSONObject(i)
                        addMsgRow("${item.optString("ts")}  ${item.optString("line")}",
                            prefix = PC_LOG_PREFIX, category = CAT_LOG)
                    }
                    cursor = j.optInt("cursor", cursor)
                    val state = j.optString("state")
                    if (state == "success" || state == "failed" || state == "cancelled") {
                        statusTv?.text = "任务 $taskId 结束: $state"
                        break
                    }
                } catch (_: Exception) {
                }
                delay(2000)
            }
        }
    }
}
