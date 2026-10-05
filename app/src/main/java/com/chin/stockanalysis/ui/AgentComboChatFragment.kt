package com.chin.stockanalysis.ui

import android.content.Context
import android.os.Bundle
import android.util.Log
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.view.inputmethod.InputMethodManager
import android.widget.Toast
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import androidx.recyclerview.widget.LinearLayoutManager
import com.chin.stockanalysis.ai.AiProviderPool
import com.chin.stockanalysis.agent.Agent
import com.chin.stockanalysis.agent.AgentManager
import com.chin.stockanalysis.agent.AgentPick
import com.chin.stockanalysis.agent.AgentPickParser
import com.chin.stockanalysis.databinding.FragmentAgentComboChatBinding
import com.chin.stockanalysis.stock.database.StockDataCenter
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch

/**
 * ## 智能体组合分析对话页
 *
 * 接收一组选中智能体的 id，针对同一问题让它们依次分析：
 * ① 每个智能体独立产出带标题的分析段落（prompt 与单 agent 完全一致，复用 AgentAnalysisHelper）
 * ② 各智能体选出的股票先暂存，全部完成后按「共识硬闸门」过滤再写入精选池（SkillPick）
 * ③ 全部完成后调用 LLM 做一次「组合综合结论」汇总
 */
class AgentComboChatFragment : Fragment() {

    companion object {
        private const val TAG = "AgentComboChatFragment"
        private const val ARG_AGENT_IDS = "agentIds"
        fun newInstance(agentIds: List<String>): AgentComboChatFragment {
            return AgentComboChatFragment().apply {
                arguments = Bundle().apply { putStringArrayList(ARG_AGENT_IDS, ArrayList(agentIds)) }
            }
        }
    }

    private var _binding: FragmentAgentComboChatBinding? = null
    private val binding get() = _binding!!

    private lateinit var adapter: ChatAdapter
    private val messages: MutableList<Message> = mutableListOf()
    private var agentIds: List<String> = emptyList()
    private lateinit var agents: List<Agent>

    private var apiProvider: com.chin.stockanalysis.ApiProvider? = null
    private var aiSlot: AiProviderPool.Slot? = null
    private var providerInitDone = false
    private var providerLoading = false
    private var currentJob: Job? = null
    private val agentOutputs = mutableListOf<Pair<String, String>>()
    /** 各 agent 解析出的选股，key=agentId；全部完成后由共识闸门统一落库 */
    private val agentPicks = mutableMapOf<String, List<AgentPick>>()

    // ── 共识硬闸门（组合同步选股落精选池的过滤条件）──
    // off=各自独立落库(原行为)；intersection=被 ≥minAgents 个 agent 同时选中才入选；weighted=加权分≥阈值
    private var consensusMode: String = "intersection"
    private var consensusMinAgents: Int = 2
    private var weightedThreshold: Double = 2.5

    var onBackClick: (() -> Unit)? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        agentIds = arguments?.getStringArrayList(ARG_AGENT_IDS) ?: emptyList()
    }

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        _binding = FragmentAgentComboChatBinding.inflate(inflater, container, false)
        return binding.root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        super.onViewCreated(view, savedInstanceState)
        agents = AgentManager(requireContext()).getAll().filter { it.id in agentIds }
        binding.tvTitle.text = "🔗 组合分析 (${agents.size})"
        initProvider()
        setupRecyclerView()
        setupInput()
        binding.btnBack.setOnClickListener { onBackClick?.invoke() }
        binding.btnRerun.setOnClickListener { rerunLast() }
        updateConsensusLabel()
        binding.btnConsensus.setOnClickListener { cycleConsensusMode() }
        if (messages.isEmpty()) {
            addBotMessage(
                "🔗 已加载 ${agents.size} 个智能体：\n" +
                    agents.joinToString("\n") { "${it.icon} ${it.name}" } +
                    "\n\n请输入问题，组合将依次分析并生成综合结论。"
            )
        }
    }

    override fun onDestroyView() {
        super.onDestroyView()
        _binding = null
    }

    override fun onDestroy() {
        super.onDestroy()
        currentJob?.cancel()
        aiSlot?.let { AiProviderPool.releaseNonBlocking(it) }
    }

    private fun initProvider() {
        if (providerInitDone || providerLoading) return
        providerLoading = true
        lifecycleScope.launch(Dispatchers.IO) {
            try {
                aiSlot = AiProviderPool.acquire(requireContext())
                if (isAdded) requireActivity().runOnUiThread {
                    apiProvider = aiSlot?.provider
                    if (apiProvider != null) providerInitDone = true
                }
            } finally { providerLoading = false }
        }
    }

    private fun setupRecyclerView() {
        adapter = ChatAdapter(messages)
        adapter.onCopyMessage = { copy(it) }
        adapter.onShare = { share(it) }
        binding.rvMessages.layoutManager = LinearLayoutManager(requireContext()).apply { stackFromEnd = true }
        binding.rvMessages.adapter = adapter
        binding.rvMessages.itemAnimator = null
    }

    private fun setupInput() {
        binding.btnSend.setOnClickListener { send() }
        binding.etInput.setOnEditorActionListener { _, actionId, _ ->
            if (actionId == android.view.inputmethod.EditorInfo.IME_ACTION_SEND) { send(); true } else false
        }
    }

    private var lastInput: String = ""

    private fun send() {
        val text = binding.etInput.text.toString().trim()
        if (text.isEmpty()) { toast("请输入内容"); return }
        lastInput = text
        runCombo(text)
    }

    private fun rerunLast() {
        if (lastInput.isBlank()) { toast("暂无可重跑的问题"); return }
        runCombo(lastInput)
    }

    private fun runCombo(userText: String) {
        val provider = apiProvider
        if (provider == null) {
            if (!providerInitDone && !providerLoading) initProvider()
            toast("⏳ AI 连接中，请稍候重试")
            return
        }
        if (agents.isEmpty()) { toast("未找到选中智能体"); return }
        addMessage(Message(content = userText, isUser = true))
        binding.etInput.setText("")
        hideKeyboard()
        agentOutputs.clear()
        currentJob = lifecycleScope.launch {
            for ((idx, agent) in agents.withIndex()) {
                val placeholder = Message(
                    content = "", isUser = false, isStreaming = true,
                    loadingStatus = "⏳ ${agent.icon} ${agent.name} 分析中 (${idx + 1}/${agents.size})..."
                )
                addMessage(placeholder)
                val msgIndex = messages.size - 1
                try {
                    val systemPrompt = AgentAnalysisHelper.buildSystemPrompt(requireContext(), agent, userText)
                    AgentAnalysisHelper.streamResponse(
                        provider = provider,
                        systemPrompt = systemPrompt,
                        history = listOf(Message(content = userText, isUser = true)),
                        onChunk = { text ->
                            if (isAdded) requireActivity().runOnUiThread {
                                if (msgIndex in messages.indices && messages[msgIndex].isStreaming) {
                                    messages[msgIndex] = messages[msgIndex].copy(
                                        content = agentHeader(agent) + text, loadingStatus = null
                                    )
                                    adapter.notifyItemChanged(msgIndex)
                                    binding.rvMessages.scrollToPosition(messages.size - 1)
                                }
                            }
                        },
                        onComplete = { full ->
                            val finalText = AgentAnalysisHelper.cleanResponse(full)
                            if (isAdded) requireActivity().runOnUiThread {
                                messages[msgIndex] = messages[msgIndex].copy(
                                    content = agentHeader(agent) + finalText, isStreaming = false, loadingStatus = null
                                )
                                adapter.notifyItemChanged(msgIndex)
                            }
                            agentOutputs.add(agent.name to finalText)
                            // 暂存本 agent 解析出的选股，待全部完成后由共识闸门统一落库
                            try { agentPicks[agent.id] = AgentPickParser.parse(finalText, agent.id) }
                            catch (e: Exception) { Log.w(TAG, "选股解析失败(${agent.name}): ${e.message}") }
                        },
                        onError = { err ->
                            if (isAdded) requireActivity().runOnUiThread {
                                messages[msgIndex] = Message(
                                    content = "❌ ${agent.name} 分析失败: $err",
                                    isUser = false, isError = true, errorMessage = err
                                )
                                adapter.notifyItemChanged(msgIndex)
                            }
                        }
                    )
                } catch (e: Exception) {
                    if (isAdded) requireActivity().runOnUiThread {
                        messages[msgIndex] = Message(
                            content = "❌ ${agent.name} 异常: ${e.message}",
                            isUser = false, isError = true, errorMessage = e.message
                        )
                        adapter.notifyItemChanged(msgIndex)
                    }
                }
            }
            // 全部 agent 完成后：共识闸门统一落库，再生成综合结论
            finalizeConsensus()
            runSynthesis(provider, userText)
        }
    }

    private fun agentHeader(agent: Agent): String = "### ${agent.icon} ${agent.name}\n\n"

    private fun runSynthesis(provider: com.chin.stockanalysis.ApiProvider, userText: String) {
        if (agentOutputs.isEmpty()) return
        val placeholder = Message(
            content = "", isUser = false, isStreaming = true,
            loadingStatus = "🧠 组合综合结论生成中..."
        )
        addMessage(placeholder)
        val msgIndex = messages.size - 1
        val combined = agentOutputs.joinToString("\n\n---\n\n") { "【${it.first}】\n${it.second}" }
        val synthPrompt = buildString {
            appendLine("以下是多个智能体对同一问题的独立分析，请综合各方观点、消除矛盾，给出统一结论：")
            appendLine("1. 各智能体共识与分歧；2. 最终推荐股票清单（格式：推荐股票：代码 名称 — 理由：XXX）；3. 风险提示。")
            appendLine()
            appendLine("用户原始问题：$userText")
            appendLine()
            appendLine("==== 各智能体输出 ====")
            appendLine(combined)
        }
        lifecycleScope.launch {
            try {
                AgentAnalysisHelper.streamResponse(
                    provider = provider,
                    systemPrompt = synthPrompt,
                    history = listOf(Message(content = userText, isUser = true)),
                    onChunk = { text ->
                        if (isAdded) requireActivity().runOnUiThread {
                            if (msgIndex in messages.indices && messages[msgIndex].isStreaming) {
                                messages[msgIndex] = messages[msgIndex].copy(
                                    content = "### 🧠 组合综合结论\n\n$text", loadingStatus = null
                                )
                                adapter.notifyItemChanged(msgIndex)
                                binding.rvMessages.scrollToPosition(messages.size - 1)
                            }
                        }
                    },
                    onComplete = { full ->
                        val finalText = AgentAnalysisHelper.cleanResponse(full)
                        if (isAdded) requireActivity().runOnUiThread {
                            messages[msgIndex] = messages[msgIndex].copy(
                                content = "### 🧠 组合综合结论\n\n$finalText", isStreaming = false, loadingStatus = null
                            )
                            adapter.notifyItemChanged(msgIndex)
                        }
                    },
                    onError = { err ->
                        if (isAdded) requireActivity().runOnUiThread {
                            messages[msgIndex] = Message(
                                content = "❌ 综合结论生成失败: $err",
                                isUser = false, isError = true, errorMessage = err
                            )
                            adapter.notifyItemChanged(msgIndex)
                        }
                    }
                )
            } catch (e: Exception) {
                if (isAdded) requireActivity().runOnUiThread {
                    messages[msgIndex] = Message(
                        content = "❌ 综合结论异常: ${e.message}",
                        isUser = false, isError = true, errorMessage = e.message
                    )
                    adapter.notifyItemChanged(msgIndex)
                }
            }
        }
    }

    /** 共识闸门：全部 agent 选股聚合后，按模式过滤，仅共识票落精选池 */
    private fun finalizeConsensus() {
        if (consensusMode == "off" || agentPicks.isEmpty()) {
            // 关闭闸门：各 agent 独立落库（原行为），便于对比
            lifecycleScope.launch(Dispatchers.IO) {
                agentPicks.forEach { (_, picks) -> storePicks(picks) }
            }
            return
        }
        // 按股票代码聚合：每个代码被哪些 agent 选中、加权分多少
        val byCode = mutableMapOf<String, MutableList<AgentPick>>()
        agentPicks.values.forEach { picks -> picks.forEach { p -> byCode.getOrPut(p.stockCode) { mutableListOf() }.add(p) } }
        val passed = mutableListOf<ConsensusResult>()
        byCode.forEach { (code, picks) ->
            val agreeAgents = picks.mapNotNull { it.sourceAgentId }.distinct().size
            val weighted = picks.sumOf { it.confidence.toDouble() }
            val ok = if (consensusMode == "weighted") weighted >= weightedThreshold
                     else agreeAgents >= consensusMinAgents
            if (ok) passed.add(ConsensusResult(code, picks.first().stockName, agreeAgents, weighted, picks))
        }
        passed.sortByDescending { it.agreement }
        lifecycleScope.launch(Dispatchers.IO) {
            val entries = passed.map { r ->
                StockDataCenter.SkillPickEntry(
                    rank = r.agreement,
                    stockCode = r.code,
                    stockName = r.name,
                    reason = "组合共识(${r.agreement}/${agents.size} 智能体, 加权${"%.1f".format(r.weighted)}): " +
                        r.picks.joinToString("；") { it.reason },
                    confidence = (r.weighted / agents.size).coerceIn(0.0, 1.0).toFloat(),
                    sourceSkillId = "combo_consensus",
                    createdAt = System.currentTimeMillis()
                )
            }
            if (entries.isNotEmpty()) StockDataCenter.addSkillPicks(entries)
            val total = byCode.size
            val summary = buildString {
                appendLine("### 🔗 组合共识闸门（${consensusLabelText()}）")
                appendLine()
                appendLine("扫描 ${agentPicks.values.sumOf { it.size }} 次选股 → ${total} 只唯一标的 → **${passed.size} 只通过共识**")
                if (passed.isEmpty()) appendLine("\n无标的达到共识阈值，本次不写入精选池。")
                else {
                    appendLine("\n| 代码 | 名称 | 共识数 | 加权分 |")
                    appendLine("|------|------|--------|--------|")
                    passed.take(15).forEach { r ->
                        appendLine("| ${r.code} | ${r.name} | ${r.agreement}/${agents.size} | ${"%.1f".format(r.weighted)} |")
                    }
                    if (passed.size > 15) appendLine("… 其余 ${passed.size - 15} 只")
                }
            }
            if (isAdded) requireActivity().runOnUiThread { addMessage(Message(content = summary, isUser = false)) }
        }
    }

    private fun storePicks(picks: List<AgentPick>) {
        try {
            if (picks.isEmpty()) return
            val entries = picks.map { pick ->
                StockDataCenter.SkillPickEntry(
                    rank = pick.rank, stockCode = pick.stockCode, stockName = pick.stockName,
                    reason = pick.reason, confidence = pick.confidence,
                    sourceSkillId = pick.sourceAgentId, createdAt = pick.createdAt
                )
            }
            StockDataCenter.addSkillPicks(entries)
        } catch (e: Exception) {
            Log.w(TAG, "选股落库失败: ${e.message}")
        }
    }

    private data class ConsensusResult(
        val code: String, val name: String,
        val agreement: Int, val weighted: Double, val picks: List<AgentPick>
    )

    private fun cycleConsensusMode() {
        consensusMode = when {
            consensusMode == "off" -> { consensusMinAgents = 2; "intersection" }
            consensusMode == "intersection" && consensusMinAgents < 3 -> { consensusMinAgents = 3; "intersection" }
            consensusMode == "intersection" -> "weighted"
            else -> "off"
        }
        updateConsensusLabel()
        toast("共识闸门：${consensusLabelText()}（重新运行生效）")
    }

    private fun consensusLabelText(): String = when (consensusMode) {
        "off" -> "关"
        "weighted" -> "加权≥%.1f".format(weightedThreshold)
        else -> "交≥$consensusMinAgents"
    }

    private fun updateConsensusLabel() {
        binding.btnConsensus.text = "共识:${consensusLabelText()}"
    }

    private fun addMessage(message: Message) {
        messages.add(message)
        adapter.notifyItemInserted(messages.size - 1)
        binding.rvMessages.scrollToPosition(messages.size - 1)
    }

    private fun addBotMessage(text: String) = addMessage(Message(content = text, isUser = false))

    private fun copy(text: String) {
        val cm = requireContext().getSystemService(Context.CLIPBOARD_SERVICE) as android.content.ClipboardManager
        cm.setPrimaryClip(android.content.ClipData.newPlainText("msg", text))
        toast("✅ 已复制")
    }

    private fun share(text: String) {
        startActivity(android.content.Intent.createChooser(
            android.content.Intent(android.content.Intent.ACTION_SEND).apply {
                type = "text/plain"; putExtra(android.content.Intent.EXTRA_TEXT, text)
            }, "分享到"))
    }

    private fun toast(msg: String) {
        if (isAdded) Toast.makeText(requireContext(), msg, Toast.LENGTH_SHORT).show()
    }

    private fun hideKeyboard() {
        (requireContext().getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager)
            .hideSoftInputFromWindow(binding.etInput.windowToken, 0)
    }
}
