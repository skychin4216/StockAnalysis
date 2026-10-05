package com.chin.stockanalysis.ui

import android.content.Context
import com.chin.stockanalysis.ApiProvider
import com.chin.stockanalysis.ai.StockAIPromptBuilder
import com.chin.stockanalysis.ai.StockEntityExtractor
import com.chin.stockanalysis.agent.Agent
import com.chin.stockanalysis.skill.SkillEngine
import com.chin.stockanalysis.skill.SkillOrchestrator
import com.chin.stockanalysis.stock.StockQueryEngine
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext

/**
 * 智能体分析复用助手：从 AgentChatFragment 提炼「构建 prompt + 流式调用 + 清理输出」逻辑，
 * 供单智能体对话与「组合多选」并行调用共用，避免逻辑漂移。
 */
object AgentAnalysisHelper {

    /** 匹配智能体触发关键词（提炼自 AgentChatFragment.matchesAgentTrigger） */
    fun matchesTrigger(agent: Agent, userText: String): Boolean {
        if (agent.name.isBlank()) return false
        val nameTokens = agent.name
            .split(Regex("[\\s\\-_,.，。、；;：:（）()]+"))
            .flatMap { seg ->
                Regex("[\\u4e00-\\u9fff]+|[A-Za-z0-9]+").findAll(seg).map { it.value }.toList()
            }
            .filter { it.length in 2..12 && it !in listOf("选股", "技巧", "选股技巧") }
            .toSet()
        val keywordTokens = agent.triggerKeywords.toSet()
        val commandTriggers = if (agent.quickPrompt.isNotBlank()) {
            agent.quickPrompt.lines()
                .mapNotNull { it.trim().split(Regex("[\\s　]+")).firstOrNull() }
                .filter { it.isNotBlank() && it.length >= 2 }
                .toSet()
        } else emptySet()
        val allTriggers = nameTokens + keywordTokens + commandTriggers
        if (allTriggers.isEmpty()) return false
        return allTriggers.any { userText.contains(it, ignoreCase = true) }
    }

    /** 构建发送给 LLM 的 system prompt（含实时行情注入） */
    suspend fun buildSystemPrompt(context: Context, agent: Agent, userText: String): String {
        val queryEngine = StockQueryEngine.create(context, SkillOrchestrator(SkillEngine(context)))
        val stockData = try {
            withContext(Dispatchers.IO) {
                queryEngine.buildSystemPrompt(userText = userText, baseSystemPrompt = "")
            }
        } catch (e: Exception) { "" }
        val basePrompt = StockAIPromptBuilder.buildBaseSystemPrompt()
        val isSkillTriggered = matchesTrigger(agent, userText)
        val prompt = if (isSkillTriggered) {
            buildString {
                if (agent.systemPrompt.isNotBlank()) {
                    appendLine(agent.systemPrompt)
                    appendLine()
                    appendLine("【补充指令】")
                    appendLine(agent.quickPrompt)
                } else {
                    appendLine(agent.quickPrompt)
                }
                appendLine()
                appendLine("【输出要求】")
                appendLine("分析结束后，请明确列出你推荐的股票，格式如：")
                appendLine("推荐股票：600519 贵州茅台 — 理由：XXX")
                appendLine("推荐股票：sz000858 五粮液 — 理由：XXX")
            }
        } else basePrompt
        val resolvedStocks = try {
            StockEntityExtractor.extractSync(userText)
        } catch (_: Exception) { emptyList() }
        val stockHint = if (resolvedStocks.isNotEmpty()) {
            val list = resolvedStocks.joinToString("\n") { e ->
                "  ${e.name}(${e.code}) — 匹配方式:${e.matchType}"
            }
            "\n\n【已识别的股票的】\n$list\n请针对以上股票进行分析。"
        } else ""
        return if (stockData.isNotBlank()) "$stockData\n\n$prompt$stockHint" else "$prompt$stockHint"
    }

    /** 流式请求（提炼自 AgentChatFragment.sendWithRetry 的流式部分，去掉重试简化） */
    suspend fun streamResponse(
        provider: ApiProvider,
        systemPrompt: String,
        history: List<Message>,
        onChunk: (String) -> Unit,
        onComplete: (String) -> Unit,
        onError: (String) -> Unit
    ) {
        val accumulated = StringBuilder()
        try {
            suspendCancellableCoroutine<Unit> { cont ->
                provider.sendMessageStream(
                    messages = history,
                    systemPrompt = systemPrompt,
                    onSuccess = { chunk ->
                        accumulated.append(chunk)
                        onChunk(accumulated.toString())
                    },
                    onComplete = { full ->
                        onComplete(full.ifEmpty { accumulated.toString() })
                        cont.resumeWith(Result.success(Unit))
                    },
                    onError = { errMsg ->
                        cont.resumeWith(Result.failure(Exception(errMsg)))
                    }
                )
            }
        } catch (e: Exception) {
            onError(e.message ?: "stream error")
        }
    }

    /** 清理 LLM 原始输出（提炼自 AgentChatFragment.cleanAgentResponse） */
    fun cleanResponse(text: String): String {
        return text
            .replace(Regex("<thinking>[\\s\\S]*?</thinking>", RegexOption.IGNORE_CASE), "")
            .replace(Regex("```json[\\s\\S]*?```", RegexOption.IGNORE_CASE), "")
            .replace(Regex("```[\\s\\S]*?```"), "")
            .lines()
            .filter { line ->
                val t = line.trim()
                if (t.isBlank()) return@filter false
                if (t.matches(Regex("^[{}\\[\\],:]\\s*$"))) return@filter false
                if (t.matches(Regex("^\"[^\"]+\"\\s*:\\s*.+\$"))) return@filter false
                if (t.matches(Regex("^-?\\d+(\\.\\d+)?\$"))) return@filter false
                true
            }
            .joinToString("\n")
            .trim()
    }
}
