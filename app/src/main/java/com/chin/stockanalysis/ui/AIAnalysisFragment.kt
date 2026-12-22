package com.chin.stockanalysis.ui

import android.graphics.Color
import android.graphics.Typeface
import android.os.Bundle
import android.view.*
import android.widget.*
import android.widget.LinearLayout.LayoutParams
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.agent.core.*
import com.chin.stockanalysis.agent.pipeline.ui.PipelineProgressView
import com.chin.stockanalysis.stock.database.StockDataCenter
import com.chin.stockanalysis.stock.database.AiSelectedStockEntity
import com.chin.stockanalysis.stock.database.AppBackgroundRunner
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.StrategyEngine
import com.chin.stockanalysis.strategy.StrategyEngineHolder
import com.chin.stockanalysis.strategy.models.StrategySignal
import com.chin.stockanalysis.strategy.predict.AIPredictionEngine
import com.chin.stockanalysis.strategy.sector.UserMarketMemory
import com.chin.stockanalysis.strategy.trade.showMarketMemoryDialog
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import com.chin.stockanalysis.ai.AiProviderPool
import com.chin.stockanalysis.ai.StockAIPromptBuilder

/**
 * ## AI 分析 Tab — v12.0
 *
 * 由量化选股的「🧠 Agent 分析」升级为独立页面：
 * - 设置/点选用户关注的板块或股票
 * - 显示分析过程（PipelineProgressView）与结果
 * - 后续可扩展更多 AI 分析能力
 */
class AIAnalysisFragment : Fragment() {

    private lateinit var layout: LinearLayout
    private lateinit var inputEt: EditText
    private lateinit var statusTv: TextView
    private lateinit var pipelineProgressView: PipelineProgressView
    private lateinit var analyzeBtn: Button
    private lateinit var answerTv: TextView
    private var engine: StrategyEngine? = null
    private lateinit var mainBoardSwitch: Switch
    /** 已关注板块/股票的容器（成员化，新增关注后用于局部刷新，2026-09-06） */
    private var focusFlow: FlowLayout? = null

    /** 2026-12-18：AI 分析页底部对话输入（旧 AI 对话框能力并入本页） */
    private lateinit var chatPanel: ScrollView
    private lateinit var chatTv: TextView
    private lateinit var chatInput: EditText
    private lateinit var chatSendBtn: Button
    private val chatMessages = mutableListOf<Message>()
    private var chatJob: Job? = null
    private var chatBusy = false

    /** AI 分析三档合一（2026-10-24 用户需求：删除切换 tab，统一一键跑完三档）。
     *  executeAIPipeline / runAllTabsSector 内部按此列表依次执行：完整闭环 + 板块多周期 + 智能体。 */
    private val aiTabDefs = listOf(
        Triple("完整闭环交易系统", AnalysisMode.DEEP, false),
        Triple("板块多周期全面深度分析", AnalysisMode.EXPERT, false),
        Triple("智能体", AnalysisMode.DEEP, true)
    )

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        StrategyEngineHolder.init(requireContext())
        engine = StrategyEngineHolder.get()
        // 🧠 记忆体：进 AI 分析页即刷新缓存，StockAIPromptBuilder 会把它拼进 system prompt
        lifecycleScope.launch(Dispatchers.IO) {
            com.chin.stockanalysis.memory.MemoryBodyStore.refresh(requireContext())
        }
        layout = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.VERTICAL; setBackgroundColor(Color.parseColor("#F5F6FA"))
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT)
        }
        buildUI(); return layout
    }

    override fun onDestroyView() {
        chatJob?.cancel()
        chatJob = null
        super.onDestroyView()
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    /** 2026-10-24：已删除三档切换 tab（用户需求：整合为单一接口）。
     *  下方 analyseHint() 仅设置输入框提示，三档由 executeAIPipeline 统一跑完。 */
    private fun analyseHint() {
        inputEt.hint = "输入代码/名称/板块 → 一键跑完 板块多周期 + 完整闭环 + 智能体 三档"
    }

    private fun buildUI() {
        val scroll = ScrollView(requireContext()).apply { isVerticalScrollBarEnabled = false }
        val content = LinearLayout(requireContext()).apply { orientation = LinearLayout.VERTICAL; setPadding(dp(12), dp(12), dp(12), dp(20)) }
        scroll.addView(content)
        layout.addView(scroll, LayoutParams(LayoutParams.MATCH_PARENT, 0, 1f))

        // ── 标题区 ──
        val titleRow = LinearLayout(requireContext()).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setPadding(dp(4), 0, 0, dp(4)) }
        titleRow.addView(TextView(requireContext()).apply { text = "🤖"; textSize = 20f; setPadding(0, 0, dp(8), 0) })
        titleRow.addView(TextView(requireContext()).apply {
            text = "AI 分析"; textSize = 18f; setTextColor(Color.parseColor("#333333")); typeface = Typeface.DEFAULT_BOLD
        })
        content.addView(titleRow)

        content.addView(TextView(requireContext()).apply {
            text = "可设置关注的板块或股票，AI 自动选择分析模式（六智体/七智体）"
            textSize = 12f; setTextColor(Color.parseColor("#888888")); setPadding(dp(4), 0, 0, dp(10))
        })
        content.addView(TextView(requireContext()).apply {
            text = "三档合一：板块多周期 + 完整闭环 + 智能体，一次输入全跑"
            textSize = 12f; setTextColor(Color.parseColor("#888888")); setPadding(dp(4), 0, 0, dp(10))
        })

        // ── 输入行 ──
        val inputRow = LinearLayout(requireContext()).apply { orientation = LinearLayout.HORIZONTAL; gravity = Gravity.CENTER_VERTICAL }
        inputEt = EditText(requireContext()).apply {
            hint = "载入热门板块中..."; textSize = 14f; setTextColor(Color.parseColor("#333333")); setHintTextColor(Color.parseColor("#AAAAAA"))
            setPadding(dp(14), dp(12), dp(14), dp(12)); setSingleLine(true)
            background = android.graphics.drawable.GradientDrawable().apply {
                setColor(Color.parseColor("#FFFFFF")); setCornerRadius(12f); setStroke(2, Color.parseColor("#E0E0E0"))
            }
            layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = dp(8) }
        }
        inputRow.addView(inputEt)
        mainBoardSwitch = Switch(requireContext()).apply {
            text = "主板"; textSize = 11f
            layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { marginEnd = dp(4) }
        }
        com.chin.stockanalysis.strategy.trade.QuantWorkbenchState.bindMainBoardSwitch(mainBoardSwitch)
        inputRow.addView(mainBoardSwitch)
        analyzeBtn = Button(requireContext()).apply {
            text = "🚀 分析"; textSize = 13f; setTextColor(Color.WHITE); setBackgroundColor(Color.parseColor("#6A1B9A"))
            setPadding(dp(14), dp(10), dp(14), dp(10)); setMinWidth(0); setMinimumWidth(0)
            setOnClickListener { executeAIPipeline(inputEt.text.toString().trim()) }
        }
        inputRow.addView(analyzeBtn)
        content.addView(inputRow)
        analyseHint()

        // ── 关注设置区 ──
        content.addView(TextView(requireContext()).apply {
            text = "🎯 已关注的板块/股票（点击填入分析框）"
            textSize = 13f; setTextColor(Color.parseColor("#666666")); typeface = Typeface.DEFAULT_BOLD
            setPadding(dp(4), dp(12), 0, dp(6))
        })
        val focusFlow = FlowLayout(requireContext()).apply { setPadding(dp(4), 0, 0, 0) }
        this.focusFlow = focusFlow
        content.addView(focusFlow)
        loadFocusSectors()
        content.addView(TextView(requireContext()).apply {
            text = "➕ 添加关注：输入板块名或股票名后点这里"
            textSize = 11f; setTextColor(Color.parseColor("#888888")); setPadding(dp(4), dp(6), 0, dp(2))
        })
        content.addView(Button(requireContext()).apply {
            text = "➕ 加入关注列表"; textSize = 11f; setTextColor(Color.parseColor("#1565C0"))
            setBackgroundColor(Color.parseColor("#E3F2FD")); setMinWidth(0); setMinimumWidth(0)
            layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { leftMargin = dp(4); topMargin = dp(2) }
            setOnClickListener { addFocusFromInput() }
        })

        content.addView(Button(requireContext()).apply {
            text = "🧠 市场记忆设置"; textSize = 11f; setTextColor(Color.parseColor("#E65100"))
            setBackgroundColor(Color.parseColor("#FFF3E0")); setMinWidth(0); setMinimumWidth(0)
            layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { leftMargin = dp(4); topMargin = dp(2) }
            setOnClickListener { showMarketMemoryDialog() }
        })

        // 2026-11-05：🧠 记忆体（板块/个股/方向）—— 落本地记忆库，自动注入所有 AI 分析的前置上下文
        content.addView(Button(requireContext()).apply {
            text = "🧠 记忆体（板块/个股/方向）"; textSize = 11f; setTextColor(Color.parseColor("#00695C"))
            setBackgroundColor(Color.parseColor("#E0F2F1")); setMinWidth(0); setMinimumWidth(0)
            layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { leftMargin = dp(4); topMargin = dp(2) }
            setOnClickListener {
                if (parentFragmentManager.findFragmentByTag("memory_body") == null) {
                    MemoryBodyDialog().show(parentFragmentManager, "memory_body")
                }
            }
        })
        // 2026-10-29 用户需求：清除当前市场记忆（抄底页「近期重点关注」banner 就是读这份记忆）
        content.addView(Button(requireContext()).apply {
            text = "🧹 清空市场记忆"; textSize = 11f; setTextColor(Color.parseColor("#C62828"))
            setBackgroundColor(Color.parseColor("#FFEBEE")); setMinWidth(0); setMinimumWidth(0)
            layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { leftMargin = dp(4); topMargin = dp(2) }
            setOnClickListener { clearMarketMemory() }
        })
        // ── 热门板块区 ──
        content.addView(TextView(requireContext()).apply {
            text = "🔥 近期热门板块（点击填入分析框）"
            textSize = 13f; setTextColor(Color.parseColor("#666666")); typeface = Typeface.DEFAULT_BOLD
            setPadding(dp(4), dp(14), 0, dp(6))
        })
        val hotFlow = FlowLayout(requireContext()).apply { setPadding(dp(4), 0, 0, 0) }
        content.addView(hotFlow)
        loadHotSectors(hotFlow)

        // ── 状态 ──
        statusTv = TextView(requireContext()).apply {
            text = "💡 输入股票代码/名称或点击上方板块开始分析"
            textSize = 12f; setTextColor(Color.parseColor("#888888")); setPadding(dp(4), dp(12), dp(4), dp(6))
        }
        content.addView(statusTv)

        // ── 分析过程/结果面板 ──
        pipelineProgressView = PipelineProgressView(requireContext()).apply { visibility = View.GONE }
        content.addView(pipelineProgressView)

        // ── 主线研究（自由输入题材/研报）结果展示 ──
        answerTv = TextView(requireContext()).apply {
            textSize = 13f; setTextColor(Color.parseColor("#222222"))
            setPadding(dp(10), dp(10), dp(10), dp(10))
            setBackgroundColor(Color.parseColor("#FFFFFF"))
            setLineSpacing(2f, 1.15f)
            visibility = View.GONE
        }
        content.addView(answerTv)

        // ── 底部对话输入栏（2026-12-18：保留旧 AI 对话框的对话输入，并入 AI 分析页底部）──
        chatPanel = ScrollView(requireContext()).apply {
            isVerticalScrollBarEnabled = true
            visibility = View.GONE
            layoutParams = LayoutParams(LayoutParams.MATCH_PARENT, dp(170))
            setBackgroundColor(Color.WHITE)
        }
        chatTv = TextView(requireContext()).apply {
            textSize = 13f; setTextColor(Color.parseColor("#222222"))
            setPadding(dp(10), dp(6), dp(10), dp(6))
            setLineSpacing(2f, 1.15f)
        }
        chatPanel.addView(chatTv)
        layout.addView(chatPanel)

        val chatBar = LinearLayout(requireContext()).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(8), dp(6), dp(8), dp(6))
            setBackgroundColor(Color.WHITE)
        }
        chatInput = EditText(requireContext()).apply {
            hint = "输入对话内容…"
            textSize = 13f; setTextColor(Color.parseColor("#333333")); setHintTextColor(Color.parseColor("#AAAAAA"))
            setPadding(dp(12), dp(8), dp(12), dp(8)); setSingleLine(true)
            background = android.graphics.drawable.GradientDrawable().apply {
                setColor(Color.parseColor("#F5F6FA")); setCornerRadius(dp(10).toFloat()); setStroke(1, Color.parseColor("#E0E0E0"))
            }
            layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = dp(8) }
            setOnEditorActionListener { _, actionId, _ ->
                if (actionId == android.view.inputmethod.EditorInfo.IME_ACTION_SEND) { sendChatMessage(); true } else false
            }
        }
        chatBar.addView(chatInput)
        chatSendBtn = Button(requireContext()).apply {
            text = "发送"; textSize = 13f; setTextColor(Color.WHITE); setBackgroundColor(Color.parseColor("#6A1B9A"))
            setPadding(dp(14), dp(8), dp(14), dp(8)); setMinWidth(0); setMinimumWidth(0)
            setOnClickListener { sendChatMessage() }
        }
        chatBar.addView(chatSendBtn)
        layout.addView(chatBar)
    }

    // ═══════════════ 底部对话（对话输入框 → 通用 LLM 对话，流式输出） ═══════════════
    private fun sendChatMessage() {
        val text = chatInput.text.toString().trim()
        if (text.isEmpty() || chatBusy) return
        chatBusy = true
        chatInput.setText("")
        chatInput.isEnabled = false
        chatSendBtn.isEnabled = false
        chatPanel.visibility = View.VISIBLE
        val history = chatMessages.toList()
        chatMessages.add(Message(content = text, isUser = true))
        chatTv.append(if (chatMessages.size == 1) "您：$text\nAI：" else "\n您：$text\nAI：")
        scrollChatToBottom()

        val appCtx = requireContext().applicationContext
        chatJob = viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            val slot = try { AiProviderPool.acquire(appCtx, "AI分析-对话") } catch (_: Exception) { null }
            if (slot == null) {
                withContext(Dispatchers.Main) {
                    if (isAdded) {
                        chatTv.append("❌ 未配置可用 AI Provider\n")
                        finishChatTurn()
                    }
                }
                return@launch
            }
            try {
                com.chin.stockanalysis.memory.MemoryBodyStore.refresh(appCtx)
                val prompt = StockAIPromptBuilder.buildBaseSystemPrompt() +
                    "\n\n用户输入：$text\n" +
                    "回答要求：直接、专业、结构化（要点/表格）；控制在 300 字以内、最多 5 个要点，只给结论+依据+风险，不要铺陈背景或复述常识。涉及投资建议末尾加「以上不构成投资建议」。严禁使用训练数据中的旧价格或过时资讯。"
                val accumulated = StringBuilder()
                val done = CompletableDeferred<Unit>()
                slot.provider.sendMessageStream(
                    messages = history,
                    systemPrompt = prompt,
                    onSuccess = { chunk ->
                        accumulated.append(chunk)
                        activity?.runOnUiThread {
                            if (isAdded) { chatTv.append(chunk); scrollChatToBottom() }
                        }
                    },
                    onComplete = { full ->
                        val finalText = full.ifEmpty { accumulated.toString() }
                        chatMessages.add(Message(content = finalText, isUser = false))
                        activity?.runOnUiThread {
                            if (isAdded) finishChatTurn()
                        }
                        done.complete(Unit)
                    },
                    onError = { err ->
                        activity?.runOnUiThread {
                            if (isAdded) {
                                chatTv.append("❌ ${err.take(120)}\n")
                                finishChatTurn()
                            }
                        }
                        done.complete(Unit)
                    }
                )
                done.await()
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    if (isAdded) {
                        chatTv.append("❌ 对话失败: ${e.message?.take(100)}\n")
                        finishChatTurn()
                    }
                }
            } finally {
                withContext(NonCancellable) { AiProviderPool.release(slot) }
            }
        }
    }

    private fun finishChatTurn() {
        chatBusy = false
        if (::chatInput.isInitialized) {
            chatInput.isEnabled = true
            chatSendBtn.isEnabled = true
        }
    }

    private fun scrollChatToBottom() {
        chatPanel.post { chatPanel.fullScroll(View.FOCUS_DOWN) }
    }

    // ═══════════════ 关注设置 ═══════════════
    private fun loadFocusSectors() {
        val flow = focusFlow ?: return
        lifecycleScope.launch(Dispatchers.IO) {
            val memory = UserMarketMemory(requireContext())
            val sectors = memory.getAllFocusSectors()
            withContext(Dispatchers.Main) {
                if (!isAdded) return@withContext
                flow.removeAllViews()
                if (sectors.isEmpty()) {
                    flow.addView(TextView(requireContext()).apply {
                        text = "（暂无，可从下方输入添加）"; textSize = 12f; setTextColor(Color.parseColor("#AAAAAA")); setPadding(dp(4), dp(4), dp(4), dp(4))
                    })
                } else {
                    for (s in sectors) {
                        flow.addView(buildChip(s.sectorName, Color.parseColor("#E8F5E9"), Color.parseColor("#2E7D32")) {
                            inputEt.setText(s.sectorName)
                            inputEt.setSelection(s.sectorName.length)
                        })
                    }
                }
            }
        }
    }

    /**
     * 2026-10-29 用户需求：一键清空「当前市场记忆」。
     *
     * 清的是哪些东西（与 [UserMarketMemory] 的存储完全对应）：
     *  · `user_focus_sector` 表里的全部关注板块/股票（含已停用的）；
     *  · prefs `market_memory` 里的 AI 板块大年判定 / 板块预警 / 上次检查日期；
     *  · 顺带让 [StrategyMarketContext] 的缓存失效（否则选股/分析还用旧记忆）。
     *
     * 抄底页顶部的「★ 近期重点关注」banner 就是读这份记忆，清空后 banner 会转成「未设置」提示。
     */
    private fun clearMarketMemory() {
        val ctx = requireContext().applicationContext
        androidx.appcompat.app.AlertDialog.Builder(requireContext())
            .setTitle("清空市场记忆")
            .setMessage(
                "将删除全部「已关注板块/股票」（含已停用的），并清除 AI 板块大年判定与板块预警。\n" +
                    "抄底页的「近期重点关注」会随之清空。此操作不可恢复。"
            )
            .setPositiveButton("清空") { _, _ ->
                lifecycleScope.launch(Dispatchers.IO) {
                    val ok = runCatching {
                        val memory = UserMarketMemory(ctx)
                        memory.getAllFocusSectors().forEach { memory.removeSector(it.sectorName) }
                        ctx.getSharedPreferences("market_memory", android.content.Context.MODE_PRIVATE)
                            .edit()
                            .remove(UserMarketMemory.KEY_AI_YEAR_DETECTION)
                            .remove(UserMarketMemory.KEY_SECTOR_ALERTS)
                            .remove(UserMarketMemory.KEY_LAST_CHECK_DATE)
                            .apply()
                        runCatching {
                            com.chin.stockanalysis.strategy.sector.StrategyMarketContext.invalidateCache()
                        }
                        true
                    }.getOrDefault(false)
                    withContext(Dispatchers.Main) {
                        if (!isAdded) return@withContext
                        Toast.makeText(
                            requireContext(),
                            if (ok) "已清空市场记忆" else "清空失败（详见日志）",
                            Toast.LENGTH_SHORT
                        ).show()
                        loadFocusSectors()
                    }
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun addFocusFromInput() {
        val text = inputEt.text.toString().trim()
        if (text.isEmpty()) { Toast.makeText(requireContext(), "请先输入板块名或股票名", Toast.LENGTH_SHORT).show(); return }
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                UserMarketMemory(requireContext()).addOrActivateSector(text)
                withContext(Dispatchers.Main) {
                    Toast.makeText(requireContext(), "已加入关注：$text", Toast.LENGTH_SHORT).show()
                    // 立即刷新下方关注列表，让新添加的板块/股票立刻可见（2026-09-06）
                    loadFocusSectors()
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) { Toast.makeText(requireContext(), "添加失败: ${e.message}", Toast.LENGTH_SHORT).show() }
            }
        }
    }

    // ═══════════════ 热门板块 ═══════════════
    private fun loadHotSectors(flow: FlowLayout) {
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val ctx = requireContext().applicationContext
                val tracker = com.chin.stockanalysis.strategy.backtest.SectorPeriodTracker(ctx)
                val weekly = tracker.getCurrentWeekTopSectors(8)
                val monthly = tracker.getCurrentMonthTopSectors(8)
                val score = mutableMapOf<String, Int>()
                weekly.forEach { score[it] = (score[it] ?: 0) + 2 }
                monthly.forEach { score[it] = (score[it] ?: 0) + 1 }
                val top = score.entries.sortedByDescending { it.value }.map { it.key }
                val sectors = if (top.isEmpty()) StockDataCenter.getHotSectorsByPeriod(30).take(10) else top
                withContext(Dispatchers.Main) {
                    if (!isAdded) return@withContext
                    flow.removeAllViews()
                    if (sectors.isEmpty()) {
                        flow.addView(TextView(requireContext()).apply {
                            text = "暂无热门板块数据"; textSize = 12f; setTextColor(Color.parseColor("#AAAAAA")); setPadding(dp(4), dp(4), dp(4), dp(4))
                        })
                    } else {
                        for (s in sectors.take(10)) {
                            flow.addView(buildChip(s, Color.parseColor("#F3E5F5"), Color.parseColor("#6A1B9A")) {
                                inputEt.setText(s)
                                inputEt.setSelection(s.length)
                            })
                        }
                    }
                    inputEt.hint = "例如：${sectors.take(2).joinToString("、")}"
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    if (!isAdded) return@withContext
                    flow.addView(TextView(requireContext()).apply {
                        text = "载入失败: ${e.message?.take(30)}"; textSize = 12f; setTextColor(Color.parseColor("#FF5252")); setPadding(dp(4), dp(4), dp(4), dp(4))
                    })
                }
            }
        }
    }

    private fun buildChip(text: String, bg: Int, fg: Int, onClick: () -> Unit): View {
        val ctx = requireContext()
        return TextView(ctx).apply {
            this.text = text; textSize = 12f; setTextColor(fg)
            setPadding(dp(14), dp(8), dp(14), dp(8))
            background = android.graphics.drawable.GradientDrawable().apply { setColor(bg); setCornerRadius(20f); setStroke(1, fg and 0x66FFFFFF) }
            layoutParams = LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { marginEnd = dp(8); topMargin = dp(4) }
            setOnClickListener { onClick() }
        }
    }

    // ═══════════════ 执行分析（移植自量化选股 executeAIPipeline） ═══════════════
    private fun executeAIPipeline(target: String) {
        if (target.isBlank()) {
            Toast.makeText(requireContext(), "请输入标的或选择板块", Toast.LENGTH_SHORT).show()
            return
        }
        analyzeBtn.isEnabled = false
        analyzeBtn.text = "⏳"
        pipelineProgressView.visibility = View.VISIBLE
        pipelineProgressView.reset()
        statusTv.text = "🧠 正在解析目标..."
        pipelineProgressView.updateSteps(DeepAnalystEngine.stepsFor(5))

        val quantProvider: suspend (String) -> List<StrategySignal> = provider@{ stockCode ->
            val eng = engine ?: return@provider emptyList<StrategySignal>()
            try {
                val feed = com.chin.stockanalysis.strategy.data.StrategyDataFeed(requireContext())
                val today = TradingDayPickerView.recentTradingDay().toString()
                val stocks = feed.prepareFromDb(today, com.chin.stockanalysis.strategy.data.StrategyDataFeed.DataFeedConfig(onlyMainBoard = com.chin.stockanalysis.strategy.trade.QuantWorkbenchState.mainBoardOnly))
                val allSignals = mutableListOf<StrategySignal>()
                for (strategy in eng.getStrategies()) {
                    if (!eng.isEnabled(strategy.id) || strategy.id == "ai_prediction") continue
                    try {
                        val result = strategy.screenWithData(stocks).getOrNull() ?: continue
                        allSignals.addAll(result.signals.filter { it.stockCode == stockCode })
                    } catch (_: Exception) { }
                }
                allSignals
            } catch (_: Exception) { emptyList() }
        }

        val stepListener = object : AnalysisStepListener {
            override fun onStepComplete(step: AnalysisStep, summary: String, result: Map<String, Any?>) {
                lifecycleScope.launch(Dispatchers.Main) {
                    pipelineProgressView.markStepComplete(step, summary)
                    statusTv.text = "🧠 ${step.name} 完成"
                }
            }
            override fun onStepError(step: AnalysisStep, error: String) {
                lifecycleScope.launch(Dispatchers.Main) {
                    pipelineProgressView.markStepError(step, error)
                    statusTv.text = "❌ ${step.name} 错误: ${error.take(40)}"
                }
            }
        }

        val appCtx = requireContext().applicationContext
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(appCtx)
                val dao = db.stockBasicDao()
                val trimmed = target.trim()
                var code: String? = null
                var name: String? = null
                val byCode = dao.getByCode(trimmed)
                if (byCode != null) {
                    code = byCode.code; name = byCode.name
                } else {
                    val candidates = dao.searchByName(trimmed)
                    val best = candidates.firstOrNull { it.name == trimmed } ?: candidates.maxByOrNull { it.name.length }
                    if (best != null) { code = best.code; name = best.name }
                }

                if (code == null) {
                    // ── 尝试解析为板块：取成分股 Top N 逐个分析，汇总结果 ──
                    val sectorKey = resolveSectorKey(db, trimmed)
                    if (sectorKey != null) {
                        val sectorName = db.sectorStockDao().getSectorName(sectorKey) ?: trimmed
                        withContext(Dispatchers.Main) { statusTv.text = "🧠 板块「$sectorName」解析成功，准备一次性执行三档..." }
                        runAllTabsSector(
                            appCtx = appCtx, sectorKey = sectorKey, sectorName = sectorName,
                            quantProvider = quantProvider, stepListener = stepListener
                        )
                        return@launch
                    }
                    // 未命中板块/个股：当作「主线/题材」自由输入，走结构化主线研究（不再硬报错）
                    val near = findNearbySectors(db, trimmed)
                    if (near.isNotEmpty()) {
                        withContext(Dispatchers.Main) {
                            statusTv.text = "💡 未找到精确板块，近似: ${near.joinToString(" / ")}；若确为题材名，已按「主线研究」分析"
                        }
                    }
                    runMainLineResearch(trimmed)
                    return@launch
                }

                val stockCode = code!!
                val stockName = name!!
                withContext(Dispatchers.Main) {
                    answerTv.visibility = View.VISIBLE
                    answerTv.text = ""
                    statusTv.text = "🧠 一次性执行三档分析：$stockName($stockCode)..."
                }
                val orchestrator = AgentOrchestrator(appCtx)
                val sb = StringBuilder()
                sb.appendLine("## 🧠 三档分析：$stockName($stockCode)")
                sb.appendLine()
                var best: AnalysisResult? = null
                aiTabDefs.forEachIndexed { tabIdx, (label, mode, framework) ->
                    withContext(Dispatchers.Main) {
                        statusTv.text = "🧠 (${tabIdx + 1}/${aiTabDefs.size}) $label 分析中 $stockName($stockCode)..."
                        pipelineProgressView.visibility = View.VISIBLE
                        pipelineProgressView.reset()
                        pipelineProgressView.updateSteps(DeepAnalystEngine.stepsFor(5))
                    }
                    val result = try {
                        orchestrator.analyzeStock(
                            stockCode = stockCode, stockName = stockName,
                            mode = mode, useAgentFramework = framework,
                            stepListener = stepListener, quantSignalsProvider = quantProvider
                        )
                    } catch (e: Exception) {
                        AnalysisResult(stockCode = stockCode, stockName = stockName, mode = mode, success = false, errorMessage = e.message ?: "")
                    }
                    if (result.success) {
                        saveAiPicks(appCtx, listOf(result))
                        if (best == null || result.overallScore > (best?.overallScore ?: -1)) best = result
                    }
                    withContext(Dispatchers.Main) {
                        sb.appendLine("### ${tabIdx + 1}. $label")
                        sb.appendLine("分数 ${result.overallScore}　通过: ${result.passed}　耗时 ${result.elapsedMs / 1000}s")
                        if (!result.success) sb.appendLine("⚠️ ${result.errorMessage?.take(80)}")
                        sb.appendLine()
                        answerTv.text = sb.toString()
                        if (tabIdx == aiTabDefs.lastIndex) pipelineProgressView.showResult(result)
                    }
                }
                withContext(Dispatchers.Main) {
                    statusTv.text = "✅ 三档分析完成（板块多周期 / 完整闭环 / 智能体）"
                    analyzeBtn.isEnabled = true; analyzeBtn.text = "🚀 分析"
                    best?.let {
                        CrossTabBus.postAiTopPicks(listOf(
                            AIPredictionEngine.AIPick(
                                stockCode = it.stockCode, stockName = it.stockName,
                                compositeScore = it.overallScore,
                                upProbability = if (it.overallScore >= 60) 75 else 50,
                                rank = 1,
                                reason = "AI智能体分析: ${it.barrierLevel ?: it.recommendation ?: "综合评估"}",
                                actionSuggestion = if (it.passed == true) "建议关注" else "风控不通过"
                            )
                        ))
                    }
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    statusTv.text = "❌ AI 智能体分析异常: ${e.message?.take(40)}"
                    analyzeBtn.isEnabled = true; analyzeBtn.text = "🚀 分析"
                }
            }
        }
    }

    /**
     * 自由输入（主线/题材/研报片段，无法解析为个股或板块代码）时，
     * 用「主线研究分析师」强框架提示词调用 LLM，产出结构化研究，避免「未找到板块」硬报错。
     */
    private suspend fun runMainLineResearch(query: String) {
        val appCtx = requireContext().applicationContext
        val slot = try { AiProviderPool.acquire(appCtx, "主线研究") } catch (_: Exception) { null }
        if (slot == null) {
            withContext(Dispatchers.Main) {
                statusTv.text = "❌ 未配置可用 AI Provider，无法做主线研究（请到设置页配置后重试）"
                analyzeBtn.isEnabled = true; analyzeBtn.text = "🚀 分析"
            }
            return
        }
        val done = kotlinx.coroutines.CompletableDeferred<Unit>()
        try {
            val systemPrompt = StockAIPromptBuilder.buildMainLineResearchPrompt()
            withContext(Dispatchers.Main) {
                answerTv.visibility = View.VISIBLE
                answerTv.text = ""
                statusTv.text = "🧠 主线研究中（结构化研究：$query）..."
                analyzeBtn.isEnabled = false; analyzeBtn.text = "⏳"
            }
            slot.provider.sendMessageStream(
                messages = emptyList(),
                systemPrompt = systemPrompt,
                onSuccess = { chunk -> activity?.runOnUiThread { answerTv.append(chunk) } },
                onComplete = { _ ->
                    activity?.runOnUiThread {
                        statusTv.text = "✅ 主线研究完成"
                        analyzeBtn.isEnabled = true; analyzeBtn.text = "🚀 分析"
                    }
                    done.complete(Unit)
                },
                onError = { err ->
                    activity?.runOnUiThread {
                        statusTv.text = "❌ 主线研究失败: ${err.take(40)}"
                        analyzeBtn.isEnabled = true; analyzeBtn.text = "🚀 分析"
                    }
                    done.complete(Unit)
                }
            )
            done.await()
        } finally {
            AiProviderPool.release(slot)
        }
    }

    /** 解析输入是否为板块（支持板块 key 或中文板块名） */
    private suspend fun resolveSectorKey(db: StockDatabase, keyword: String): String? {
        val keys = db.sectorStockDao().getAllSectorKeys()
        // 1. 精确匹配 key
        keys.firstOrNull { it.equals(keyword, ignoreCase = true) }?.let { return it }
        // 1.5 空格不敏感精确匹配（用户输入"AI 应用" → 板块"AI应用"）
        val flatKw = keyword.replace(" ", "").lowercase()
        if (flatKw.length >= 2) {
            keys.firstOrNull { it.replace(" ", "").lowercase() == flatKw }?.let { return it }
            for (key in keys) {
                val nm = db.sectorStockDao().getSectorName(key) ?: continue
                if (nm.replace(" ", "").lowercase() == flatKw) return key
            }
        }
        // 2. 按板块中文名匹配（精确 or 包含）
        for (key in keys) {
            val name = db.sectorStockDao().getSectorName(key) ?: continue
            if (name == keyword || name.contains(keyword) || keyword.contains(name)) return key
        }
        return null
    }

    /** 输入未命中板块时，返回按名称/词元打分的近似板块名（仅提示用，不自动分析） */
    private suspend fun findNearbySectors(db: StockDatabase, keyword: String, top: Int = 6): List<String> {
        val keys = db.sectorStockDao().getAllSectorKeys()
        val kwUp = keyword.uppercase()
        val tokens = keyword.split(Regex("[\\s\\-,，。、；;：:()（）/]+")).filter { it.isNotBlank() && it.length >= 2 }
        val scored = mutableListOf<Pair<Int, String>>()
        for (key in keys) {
            val name = db.sectorStockDao().getSectorName(key) ?: continue
            val upper = name.uppercase()
            var s = 0
            if (upper == kwUp) s += 80
            else if (kwUp.contains(upper) && upper.length >= 2) s += 25
            else if (upper.contains(kwUp) && kwUp.length >= 2) s += 25
            for (t in tokens) {
                if (upper.contains(t)) s += 8
                else if (t.contains(upper) && upper.length >= 2) s += 3
            }
            if (s > 0) scored.add(Pair(s, name))
        }
        return scored.sortedByDescending { it.first }.take(top).map { it.second }
    }

    /** AI分析 Tab = 跑&存：成功分析结果持久化到 AI精选（与 Chat 对话框分离，Chat 不再写入）。2026-10-23 */
    private suspend fun saveAiPicks(ctx: android.content.Context, results: List<AnalysisResult>) {
        val passed = results.filter { it.success && it.passed != false }
        if (passed.isEmpty()) return
        val today = java.time.LocalDate.now().format(java.time.format.DateTimeFormatter.ofPattern("yyyy-MM-dd"))
        val entities = passed.map { r ->
            AiSelectedStockEntity(
                stockCode = r.stockCode,
                stockName = r.stockName,
                source = "agent",
                selectedDate = today,
                score = r.overallScore,
                reason = (r.barrierLevel ?: r.recommendation ?: "AI智能体分析").toString().take(60)
            )
        }
        runCatching { AppBackgroundRunner.saveAiSelectedStocks(ctx, entities) }
    }

    /** 板块成分股逐个跑某档 (mode, framework) 分析，返回结果列表（不负责 UI/持久化，由调用方汇总） */
    private suspend fun analyzeSector(
        appCtx: android.content.Context,
        sectorKey: String,
        sectorName: String,
        mode: AnalysisMode,
        framework: Boolean,
        quantProvider: suspend (String) -> List<StrategySignal>,
        stepListener: AnalysisStepListener
    ): List<AnalysisResult> {
        val db = StockDatabase.getInstance(appCtx)
        val codes = db.sectorStockDao().getStockCodesBySector(sectorKey)
        val basics = db.stockBasicDao().getByCodes(codes)
        val candidates = basics
            .filter { !com.chin.stockanalysis.strategy.trade.QuantWorkbenchState.mainBoardOnly || isMainBoard(it.code) }
            .sortedBy { it.code }
            .take(10)

        if (candidates.isEmpty()) {
            withContext(Dispatchers.Main) {
                statusTv.text = "❌ 板块「$sectorName」暂无成分股数据，请先拉取市场数据"
            }
            return emptyList()
        }

        val results = mutableListOf<AnalysisResult>()
        for ((index, stock) in candidates.withIndex()) {
            withContext(Dispatchers.Main) {
                statusTv.text = "🧠 ($index/${candidates.size}) 正在分析 ${stock.name}(${stock.code})..."
                pipelineProgressView.updateSteps(DeepAnalystEngine.stepsFor(5))
            }
            val r = try {
                AgentOrchestrator(appCtx).analyzeStock(
                    stockCode = stock.code, stockName = stock.name,
                    mode = mode, useAgentFramework = framework,
                    stepListener = stepListener, quantSignalsProvider = quantProvider
                )
            } catch (e: Exception) {
                AnalysisResult(
                    stockCode = stock.code, stockName = stock.name,
                    mode = AnalysisMode.DEEP, success = false,
                    errorMessage = e.message ?: ""
                )
            }
            results.add(r)
        }
        return results
    }

    /** 板块：一次性执行三档（板块多周期 / 完整闭环 / 智能体），汇总 Top 与明细到结果区。 */
    private suspend fun runAllTabsSector(
        appCtx: android.content.Context,
        sectorKey: String,
        sectorName: String,
        quantProvider: suspend (String) -> List<StrategySignal>,
        stepListener: AnalysisStepListener
    ) {
        withContext(Dispatchers.Main) {
            answerTv.visibility = View.VISIBLE
            answerTv.text = ""
            statusTv.text = "🧠 板块「$sectorName」一次性执行三档分析..."
        }
        val allResults = mutableListOf<AnalysisResult>()
        val sb = StringBuilder()
        sb.appendLine("## 🧠 板块「$sectorName」三档分析")
        sb.appendLine()
        aiTabDefs.forEachIndexed { tabIdx, (label, mode, framework) ->
            withContext(Dispatchers.Main) {
                statusTv.text = "🧠 (${tabIdx + 1}/${aiTabDefs.size}) $label 分析中..."
                pipelineProgressView.visibility = View.VISIBLE
                pipelineProgressView.reset()
                pipelineProgressView.updateSteps(DeepAnalystEngine.stepsFor(5))
            }
            val results = analyzeSector(appCtx, sectorKey, sectorName, mode, framework, quantProvider, stepListener)
            allResults.addAll(results)
            withContext(Dispatchers.Main) {
                val passed = results.count { it.passed == true }
                sb.appendLine("### ${tabIdx + 1}. $label：共 ${results.size} 只，通过 $passed")
                results.sortedByDescending { it.overallScore }.take(5).forEachIndexed { i, r ->
                    sb.appendLine("  ${i + 1}. ${r.stockName}(${r.stockCode}) ${r.overallScore}分/${if (r.passed == true) "通过" else "未通过"}")
                }
                sb.appendLine()
                answerTv.text = sb.toString()
            }
        }
        saveAiPicks(appCtx, allResults)
        withContext(Dispatchers.Main) {
            statusTv.text = "✅ 板块三档分析完成"
            analyzeBtn.isEnabled = true; analyzeBtn.text = "🚀 分析"
            showSectorSummary(sectorName, allResults)
        }
    }

    /** 板块分析汇总报告 */
    private fun showSectorSummary(sectorName: String, results: List<AnalysisResult>) {
        val sb = StringBuilder()
        sb.appendLine("🔥 板块「$sectorName」成分股分析汇总")
        sb.appendLine("分析时间: ${java.time.LocalDateTime.now().toLocalDate()} | 共 ${results.size} 只")
        sb.appendLine()

        val successList = results.filter { it.success }
        val passedList = results.filter { it.passed == true }
        val failList = results.filter { !it.success }

        // Top 排行
        sb.appendLine("【推荐 Top 5】")
        successList.sortedByDescending { it.overallScore }.take(5).forEachIndexed { i, r ->
            val passedStr = if (r.passed == true) "通过" else "未通过"
            sb.appendLine("  ${i + 1}. ${r.stockName}(${r.stockCode}) ${r.overallScore}分/$passedStr")
            sb.appendLine("     建议: ${r.barrierLevel ?: r.recommendation ?: "—"}")
        }
        sb.appendLine()

        // 通过清单
        sb.appendLine("【通过六项严选】${passedList.size} 只")
        if (passedList.isNotEmpty()) {
            passedList.sortedByDescending { it.overallScore }.forEach { r ->
                sb.appendLine("  ✓ ${r.stockName}(${r.stockCode}) ${r.overallScore}分 · ${r.recommendation ?: "建议关注"}")
            }
        } else {
            sb.appendLine("  （无）")
        }
        sb.appendLine()

        // 失败清单
        if (failList.isNotEmpty()) {
            sb.appendLine("【分析失败】${failList.size} 只")
            failList.forEach { r ->
                sb.appendLine("  ✗ ${r.stockName}(${r.stockCode}) ${r.errorMessage?.take(40) ?: "未知错误"}")
            }
            sb.appendLine()
        }

        // 平均分
        if (successList.isNotEmpty()) {
            val avg = successList.map { it.overallScore }.average()
            sb.appendLine("📊 平均评分: %.1f / 100".format(avg))
        }
        statusTv.text = "✅ 板块「$sectorName」分析完成：${passedList.size}/${results.size} 通过"

        val scroll = ScrollView(requireContext()).apply { isVerticalScrollBarEnabled = true }
        scroll.addView(TextView(requireContext()).apply {
            text = sb.toString()
            setTextColor(Color.parseColor("#333333")); textSize = 12f
            setPadding(dp(16), dp(12), dp(16), dp(12))
            setLineSpacing(2f, 1.1f); typeface = Typeface.MONOSPACE
        })
        android.app.AlertDialog.Builder(requireContext())
            .setTitle("📊 板块分析汇总")
            .setView(scroll)
            .setPositiveButton("关闭") { d, _ -> d.dismiss() }
            .show()

        // 发布通过股票到跨 Tab 总线
        val picks = passedList.sortedByDescending { it.overallScore }.take(5).mapIndexed { i, r ->
            AIPredictionEngine.AIPick(
                stockCode = r.stockCode, stockName = r.stockName,
                compositeScore = r.overallScore,
                upProbability = if (r.overallScore >= 60) 75 else 50,
                rank = i + 1,
                reason = "板块分析($sectorName): ${r.barrierLevel ?: r.recommendation ?: "综合评估"}",
                actionSuggestion = "建议关注"
            )
        }
        if (picks.isNotEmpty()) CrossTabBus.postAiTopPicks(picks)
    }

    /** 判断是否主板（排除创业板300/301、科创板688、北交所bj） */
    private fun isMainBoard(code: String): Boolean =
        // 2026-12-13：统一走 BoardUtils（旧排除法对裸码 300750 漏判）
        com.chin.stockanalysis.util.BoardUtils.isMainBoard(code)
}
