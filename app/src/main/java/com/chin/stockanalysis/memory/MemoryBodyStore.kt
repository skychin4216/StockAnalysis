package com.chin.stockanalysis.memory

import android.content.Context
import android.util.Log

/**
 * ## 🧠 记忆体（板块 / 个股 / 方向）
 *
 * 2026-11-05：用户在「AI 对话」页顶部「记忆体」入口手动录入的关注点，落 Room `key_memories`
 * （复用既有记忆表，不新增表、不改库版本），与对话自动提取的长期偏好共用存储，区别是：
 * - 手动录入权重 [MANUAL_WEIGHT]=0.9（自动提取仅 0.3），排序永远在最前；
 * - 类别用 sector(板块) / stock_focus(个股) / direction(方向)，渲染时带中文标签；
 * - 由 [com.chin.stockanalysis.ai.StockAIPromptBuilder] 拼进 system prompt，
 *   因此「对话 / 智能体 / AI 分析」三处自动带上 —— 属于前置上下文，不用每轮临时输入。
 */
object MemoryBodyStore {

    private const val TAG = "MemoryBodyStore"

    /** 板块 */
    const val CAT_SECTOR = "sector"

    /** 个股 */
    const val CAT_STOCK = "stock_focus"

    /** 方向（主线/风格/纪律） */
    const val CAT_DIRECTION = "direction"

    /** 手动录入默认权重：远高于 MIN_WEIGHT(0.3)，保证必被注入 */
    const val MANUAL_WEIGHT = 0.9f

    private val LABELS = mapOf(
        CAT_SECTOR to "板块",
        CAT_STOCK to "个股",
        CAT_DIRECTION to "方向",
        "indicator" to "指标",
        "trading_rule" to "规则",
        "data_source" to "数据源",
        "general" to "偏好"
    )

    private val MANUAL_CATS = setOf(CAT_SECTOR, CAT_STOCK, CAT_DIRECTION)

    @Volatile
    private var cached: String = ""

    fun categoryLabel(category: String): String = LABELS[category] ?: "偏好"

    fun isManualCategory(category: String): Boolean = category in MANUAL_CATS

    /** 当前缓存的记忆体文本（供 system prompt 拼接，无记忆时为空串） */
    fun current(): String = cached

    /** 把记忆列表渲染成 prompt 片段：手动记忆体在前（带 key），自动提取的偏好随后 */
    fun render(list: List<KeyMemoryEntity>): String {
        val rows = list.filter { it.weight >= 0.3f && it.value.isNotBlank() }
        if (rows.isEmpty()) return ""
        val manual = rows.filter { isManualCategory(it.category) }
        val auto = rows.filterNot { isManualCategory(it.category) }
        return buildString {
            appendLine()
            appendLine("【🧠 记忆体（用户长期关注，必须作为本次分析的前置约束；与实时数据冲突时以实时数据为准）】")
            for (m in manual) appendLine("- [${categoryLabel(m.category)}] ${m.key}：${m.value}")
            for (m in auto) appendLine("- [${categoryLabel(m.category)}] ${m.value}")
            appendLine()
        }
    }

    /** 从 DB 读全部记忆 → 刷新缓存（无记忆则清空），返回最新文本 */
    suspend fun refresh(context: Context): String {
        return try {
            val dao = com.chin.stockanalysis.stock.database.StockDatabase
                .getInstance(context.applicationContext).keyMemoryDao()
            val text = render(dao.getAllMemories())
            cached = text
            text
        } catch (e: Exception) {
            Log.w(TAG, "刷新记忆体失败: ${e.message}")
            cached
        }
    }
}
