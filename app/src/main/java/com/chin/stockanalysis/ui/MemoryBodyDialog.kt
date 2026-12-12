package com.chin.stockanalysis.ui

import android.app.Dialog
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.text.InputType
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.fragment.app.DialogFragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.memory.KeyMemoryEntity
import com.chin.stockanalysis.memory.KeyMemoryManager
import com.chin.stockanalysis.memory.MemoryBodyStore
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * ## 🧠 记忆体（2026-11-05）
 *
 * 对话页顶部「🤖 智能体」右侧的入口。用户输入 **板块 / 个股 / 方向** 三类关注点，
 * 落本地记忆库（Room `key_memories`，权重 0.9），之后每次 AI 对话 / 智能体 / AI 分析
 * 都由 `StockAIPromptBuilder` 自动拼进 system prompt —— 即「前置上下文」，不用每轮重复交代。
 *
 * 已存记忆体可逐条删除；自动从对话里提取的偏好（权重 0.3）也会一并展示，仅统计不在此删除。
 */
class MemoryBodyDialog : DialogFragment() {

    private var category: String = MemoryBodyStore.CAT_SECTOR
    private lateinit var manager: KeyMemoryManager
    private lateinit var keyEt: EditText
    private lateinit var valueEt: EditText
    private lateinit var listCol: LinearLayout
    private lateinit var autoHint: TextView
    private val chips = mutableMapOf<String, TextView>()

    override fun onCreateDialog(savedInstanceState: Bundle?): Dialog {
        val d = super.onCreateDialog(savedInstanceState)
        d.window?.setBackgroundDrawableResource(android.R.color.transparent)
        return d
    }

    override fun onStart() {
        super.onStart()
        dialog?.window?.let { w ->
            val dm = resources.displayMetrics
            w.setLayout((dm.widthPixels * 0.92f).toInt(), WindowManager.LayoutParams.WRAP_CONTENT)
            w.setGravity(Gravity.CENTER)
        }
    }

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View {
        manager = KeyMemoryManager(requireContext())
        return buildView()
    }

    private fun dp(v: Int) = (v * resources.displayMetrics.density).toInt()

    private fun buildView(): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(14), dp(16), dp(12))
            background = GradientDrawable().apply {
                setColor(Color.WHITE)
                cornerRadius = dp(16).toFloat()
            }
        }

        // 标题行
        val titleRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        titleRow.addView(TextView(ctx).apply {
            text = "🧠 记忆体"
            textSize = 16f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#222222"))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        })
        titleRow.addView(TextView(ctx).apply {
            text = "✕"
            textSize = 15f
            setTextColor(Color.parseColor("#999999"))
            setPadding(dp(8), dp(2), dp(2), dp(4))
            isClickable = true
            setOnClickListener { dismiss() }
        })
        root.addView(titleRow)

        root.addView(TextView(ctx).apply {
            text = "输入 板块 / 个股 / 方向，存本地记忆库；之后每次 AI 对话与 AI 分析都会自动带上（前置上下文）。"
            textSize = 11f
            setTextColor(Color.parseColor("#888888"))
            setPadding(0, dp(2), 0, dp(8))
        })

        // 类别 chips
        val chipRow = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        listOf(
            MemoryBodyStore.CAT_SECTOR to "📌 板块",
            MemoryBodyStore.CAT_STOCK to "🔍 个股",
            MemoryBodyStore.CAT_DIRECTION to "🧭 方向"
        ).forEachIndexed { i, (cat, label) ->
            val tv = TextView(ctx).apply {
                text = label
                textSize = 11f
                setPadding(dp(10), dp(4), dp(10), dp(4))
                isClickable = true
                setOnClickListener { category = cat; styleChips() }
            }
            chips[cat] = tv
            chipRow.addView(tv, LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { if (i > 0) leftMargin = dp(6) })
        }
        root.addView(chipRow, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { bottomMargin = dp(6) })
        styleChips()

        // 关键词
        keyEt = EditText(ctx).apply {
            hint = "关键词，如：固态电池 / 兴发集团 / 只看主板"
            textSize = 13f
            inputType = InputType.TYPE_CLASS_TEXT
            setSingleLine(true)
            setTextColor(Color.parseColor("#333333"))
            setHintTextColor(Color.parseColor("#AAAAAA"))
            setPadding(dp(10), dp(8), dp(10), dp(8))
            background = GradientDrawable().apply {
                setColor(Color.parseColor("#F7F8FA"))
                cornerRadius = dp(10).toFloat()
                setStroke(1, Color.parseColor("#E4E7EC"))
            }
        }
        root.addView(keyEt, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { bottomMargin = dp(6) })

        // 补充说明
        valueEt = EditText(ctx).apply {
            hint = "补充说明（可选）：为什么关注 / 约束条件 / 目标价…"
            textSize = 12f
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
            minLines = 2
            maxLines = 4
            setTextColor(Color.parseColor("#333333"))
            setHintTextColor(Color.parseColor("#AAAAAA"))
            setPadding(dp(10), dp(8), dp(10), dp(8))
            background = GradientDrawable().apply {
                setColor(Color.parseColor("#F7F8FA"))
                cornerRadius = dp(10).toFloat()
                setStroke(1, Color.parseColor("#E4E7EC"))
            }
        }
        root.addView(valueEt, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { bottomMargin = dp(8) })

        // 保存
        root.addView(TextView(ctx).apply {
            text = "💾 存入记忆体"
            textSize = 13f
            gravity = Gravity.CENTER
            setTextColor(Color.WHITE)
            setTypeface(null, Typeface.BOLD)
            setPadding(0, dp(9), 0, dp(9))
            background = GradientDrawable().apply {
                setColor(Color.parseColor("#E65100"))
                cornerRadius = dp(10).toFloat()
            }
            isClickable = true
            setOnClickListener { save() }
        }, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { bottomMargin = dp(10) })

        // 分隔
        root.addView(View(ctx).apply {
            setBackgroundColor(Color.parseColor("#EEEEEE"))
        }, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(1)).apply { bottomMargin = dp(8) })

        root.addView(TextView(ctx).apply {
            text = "📚 已存记忆体（自动注入 AI 分析）"
            textSize = 12f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#444444"))
            setPadding(0, 0, 0, dp(4))
        })

        val scroll = ScrollView(ctx).apply { isFillViewport = false }
        listCol = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        scroll.addView(listCol)
        root.addView(scroll, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, dp(190)
        ))

        autoHint = TextView(ctx).apply {
            textSize = 10f
            setTextColor(Color.parseColor("#999999"))
            setPadding(0, dp(4), 0, dp(6))
        }
        root.addView(autoHint)

        loadList()
        return root
    }

    private fun styleChips() {
        chips.forEach { (cat, tv) ->
            val on = cat == category
            tv.setTextColor(Color.parseColor(if (on) "#FFFFFF" else "#666666"))
            tv.background = GradientDrawable().apply {
                setColor(Color.parseColor(if (on) "#E65100" else "#F1F3F5"))
                cornerRadius = dp(12).toFloat()
            }
        }
    }

    private fun save() {
        val key = keyEt.text.toString().trim()
        if (key.isBlank()) {
            Toast.makeText(requireContext(), "请先输入关键词", Toast.LENGTH_SHORT).show()
            return
        }
        val desc = valueEt.text.toString().trim()
        val value = if (desc.isBlank()) "重点关注「$key」" else desc
        val label = MemoryBodyStore.categoryLabel(category)
        lifecycleScope.launch {
            val ok = manager.saveMemoryBody(key, value, category)
            if (!ok) {
                Toast.makeText(requireContext(), "保存失败，请重试", Toast.LENGTH_SHORT).show()
                return@launch
            }
            withContext(Dispatchers.IO) { MemoryBodyStore.refresh(requireContext()) }
            keyEt.setText("")
            valueEt.setText("")
            Toast.makeText(requireContext(), "已存入记忆体 · $label · $key", Toast.LENGTH_SHORT).show()
            loadList()
        }
    }

    private fun loadList() {
        lifecycleScope.launch {
            val all = withContext(Dispatchers.IO) {
                MemoryBodyStore.refresh(requireContext())
                manager.getAllMemories()
            }
            val manual = all.filter { MemoryBodyStore.isManualCategory(it.category) }
            val auto = all.filterNot { MemoryBodyStore.isManualCategory(it.category) }
            listCol.removeAllViews()
            if (manual.isEmpty()) {
                listCol.addView(TextView(requireContext()).apply {
                    text = "还没有记忆体内容。上面输入一条试试，例如「板块：固态电池」。"
                    textSize = 11f
                    setTextColor(Color.parseColor("#AAAAAA"))
                    setPadding(0, dp(6), 0, dp(6))
                })
            } else {
                manual.forEach { listCol.addView(buildRow(it)) }
            }
            autoHint.text = if (auto.isEmpty()) ""
            else "另有 ${auto.size} 条从历史对话自动提取的偏好，同样会一并注入（在设置页可清理）。"
        }
    }

    private fun buildRow(m: KeyMemoryEntity): View {
        val ctx = requireContext()
        val row = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(0, dp(5), 0, dp(5))
        }
        val labelBg = when (m.category) {
            MemoryBodyStore.CAT_SECTOR -> "#E3F2FD" to "#1565C0"
            MemoryBodyStore.CAT_STOCK -> "#E8F5E9" to "#2E7D32"
            else -> "#FFF3E0" to "#E65100"
        }
        row.addView(TextView(ctx).apply {
            text = MemoryBodyStore.categoryLabel(m.category)
            textSize = 10f
            setTextColor(Color.parseColor(labelBg.second))
            setPadding(dp(6), dp(2), dp(6), dp(2))
            background = GradientDrawable().apply {
                setColor(Color.parseColor(labelBg.first))
                cornerRadius = dp(6).toFloat()
            }
        }, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { rightMargin = dp(6) })

        val textCol = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        textCol.addView(TextView(ctx).apply {
            text = m.key
            textSize = 12.5f
            setTypeface(null, Typeface.BOLD)
            setTextColor(Color.parseColor("#333333"))
        })
        textCol.addView(TextView(ctx).apply {
            text = m.value
            textSize = 10.5f
            setTextColor(Color.parseColor("#888888"))
            setPadding(0, dp(1), 0, 0)
        })
        row.addView(textCol)
        row.addView(TextView(ctx).apply {
            text = "🗑"
            textSize = 13f
            setPadding(dp(8), dp(2), dp(2), dp(2))
            isClickable = true
            setOnClickListener {
                lifecycleScope.launch {
                    withContext(Dispatchers.IO) {
                        manager.deleteMemory(m.id)
                        MemoryBodyStore.refresh(requireContext())
                    }
                    loadList()
                }
            }
        })
        return row
    }
}
