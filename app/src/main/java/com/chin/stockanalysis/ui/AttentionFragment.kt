package com.chin.stockanalysis.ui

import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.ArrayAdapter
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.config.UiTheme
import com.chin.stockanalysis.strategy.attention.AttentionEngine
import com.chin.stockanalysis.strategy.topology.nodes.EventLibrary
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** 注意力方向：新消息快速关联 + 历史事件骨架，不自动生成订单。 */
class AttentionFragment : Fragment() {

    private var library: AttentionEngine.Library? = null
    private lateinit var input: EditText
    private lateinit var sourceSpinner: Spinner
    private lateinit var statusTv: TextView
    private lateinit var resultBox: LinearLayout
    private lateinit var content: LinearLayout
    private val sourceValues = listOf("eastmoney", "pbc", "wallstreetcn", "sina", "federalreserve")
    private val sourceLabels = listOf("财经媒体", "官方机构", "华尔街见闻", "新浪", "美联储")

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(UiTheme.bgColor(ctx))
        }
        val scroll = ScrollView(ctx)
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(8), dp(10), dp(20))
        }
        scroll.addView(box)
        root.addView(scroll, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.MATCH_PARENT
        ))

        box.addView(tv("⚡ 注意力方向", UiTheme.textPrimary(ctx), 17f, true))
        box.addView(hint(
            "先判断来源可信度、意外度、严重度、扩散速度、新鲜度，再沿历史产业链找关联标的。" +
            "事件重要性、市场冲击力、剩余可交易性分开计算；这里只做优先级排序，不自动下单。"
        ))

        input = EditText(ctx).apply {
            hint = "粘贴一条新消息，例如：消息称…RSA…被破解"
            textSize = 13f
            minLines = 2
            maxLines = 4
            setTextColor(UiTheme.textPrimary(ctx))
            setHintTextColor(UiTheme.textSecondary(ctx))
            setPadding(dp(10), dp(8), dp(10), dp(8))
            background = roundedBg(UiTheme.inputBgColor(ctx), UiTheme.dividerColor(ctx))
        }
        box.addView(input)

        sourceSpinner = Spinner(ctx).apply {
            adapter = ArrayAdapter(ctx, android.R.layout.simple_spinner_dropdown_item, sourceLabels)
        }
        box.addView(sourceSpinner)

        val actions = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, dp(6), 0, dp(4))
        }
        actions.addView(actionBtn("⚡ 立即关联", UiTheme.BLUE) { analyze() })
        actions.addView(actionBtn("RSA传闻样例", UiTheme.ORANGE) { showSample(true) })
        actions.addView(actionBtn("官方降息样例", UiTheme.GREEN) { showSample(false) })
        box.addView(actions)

        statusTv = TextView(ctx).apply {
            textSize = 11.5f
            setTextColor(UiTheme.textSecondary(ctx))
            setPadding(dp(2), dp(2), dp(2), dp(4))
            text = "正在读取事件库…"
        }
        box.addView(statusTv)
        resultBox = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        box.addView(resultBox)
        content = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        box.addView(content)

        lifecycleScope.launch {
            val loaded = withContext(Dispatchers.IO) {
                EventLibrary.loadRaw(ctx.applicationContext)?.let { raw ->
                    runCatching { AttentionEngine.parse(raw) }.getOrNull()
                }
            }
            if (loaded == null) {
                statusTv.text = "⚠️ 事件库读取失败，请检查 assets/macro_events/event_library.json"
            } else {
                library = loaded
                statusTv.text = "已载入 ${loaded.rapidRules.size} 条快速规则 + " +
                    "${loaded.historicalRules.size} 类历史骨架 + ${loaded.historicalCases.size} 个历史实例"
                renderLibrary(loaded)
            }
        }
        return root
    }

    private fun showSample(rsa: Boolean) {
        if (rsa) {
            input.setText("【演示样例】消息称研究人员已破解RSA加密，量子密码概念受关注")
            sourceSpinner.setSelection(0)
        } else {
            input.setText("【演示样例】中国人民银行宣布下调政策利率10个基点")
            sourceSpinner.setSelection(1)
        }
        analyze()
    }

    private fun analyze() {
        val lib = library ?: run { statusTv.text = "事件库尚未载入"; return }
        val title = input.text?.toString()?.trim().orEmpty()
        if (title.isEmpty()) {
            statusTv.text = "请先输入一条消息"
            return
        }
        val result = AttentionEngine.evaluate(
            library = lib,
            title = title,
            source = sourceValues[sourceSpinner.selectedItemPosition],
        )
        renderResult(result)
        statusTv.text = if (result.matched) {
            "已完成本地关联：${result.matchBasis} · ${result.eventName} · 未调用AI"
        } else "未命中快速规则或历史骨架：不入账、不下单"
    }

    private fun renderResult(r: AttentionEngine.Assessment) {
        resultBox.removeAllViews()
        if (!r.matched) {
            resultBox.addView(card {
                it.addView(tv("未找到可靠关联", UiTheme.ORANGE, 14f, true))
                it.addView(hint("这条消息不强行套用历史事件。可以先补充新的事件类型、产业链和业务暴露映射。"))
            })
            return
        }
        resultBox.addView(card {
            val direction = when {
                r.invalidationTriggered.isNotEmpty() -> "原逻辑失效"
                r.direction > 0 -> "正向映射"
                r.direction < 0 -> "负向映射"
                else -> "中性"
            }
            it.addView(tv(r.eventName, UiTheme.textPrimary(requireContext()), 15f, true))
            it.addView(hint("${r.matchBasis} · ${r.sourceStatus} · $direction · ${r.eventType}"))
            it.addView(tv(
                "事件重要性 ${r.importanceScore}  |  市场冲击力 ${r.marketImpactScore}  |  置信度 ${pct(r.confidence)}",
                if (r.marketImpactScore >= 50) UiTheme.RED else UiTheme.textPrimary(requireContext()),
                13f,
                true,
            ))
            it.addView(hint(
                "可信度 ${pct(r.credibility)} · 意外度 ${pct(r.unexpectedness)} · 严重度 ${pct(r.severity)}\n" +
                "扩散 ${pct(r.propagation)} · 新鲜度 ${pct(r.freshness)} · 新颖度 ${pct(r.novelty)}"
            ))
            if (r.chain.isNotEmpty()) {
                it.addView(tv("传导链", UiTheme.BLUE, 12.5f, true))
                it.addView(hint(r.chain.joinToString(" → ")))
            }
            if (r.stocks.isNotEmpty()) {
                it.addView(tv("关联标的（暴露为启发值，不是营收占比）", UiTheme.BLUE, 12.5f, true))
                r.stocks.forEach { stock ->
                    val link = stock.link
                    it.addView(tv(
                        "${link.name}(${link.code}) · ${link.role}\n" +
                        "关联 ${pct(link.relevance)} × 暴露 ${pct(link.exposure)} → 个股冲击 ${stock.impactScore}",
                        UiTheme.textPrimary(requireContext()), 11.5f,
                    ))
                }
                it.addView(hint("剩余可交易性：待真实行情确认；若已涨停或不可交易则为 0，不把高冲击直接当成买点。"))
            }
            if (r.associations.isNotEmpty()) {
                it.addView(tv("历史关联关键词", UiTheme.BLUE, 12.5f, true))
                it.addView(hint(r.associations.take(12).joinToString("  ") { link ->
                    "${link.keyword} ${if (link.delta >= 0) "+" else ""}${link.delta}"
                }))
            }
            if (r.invalidationTriggered.isNotEmpty()) {
                it.addView(tv("⚠️ ${r.invalidationTriggered}", UiTheme.ORANGE, 11.5f, true))
            }
            it.addView(tv("失效条件", UiTheme.ORANGE, 12f, true))
            r.invalidators.forEach { reason -> it.addView(hint("· $reason")) }
        })
    }

    private fun renderLibrary(lib: AttentionEngine.Library) {
        content.removeAllViews()
        content.addView(section("① 快速关联网络"))
        lib.rapidRules.forEach { rule ->
            content.addView(card {
                it.addView(tv(rule.name, UiTheme.textPrimary(requireContext()), 14f, true))
                it.addView(hint("触发：" + rule.keywordGroups.joinToString(" 且 ") { group ->
                    group.joinToString("/")
                }))
                it.addView(hint("传导：" + rule.chain.joinToString(" → ")))
                if (rule.stocks.isNotEmpty()) {
                    it.addView(hint("标的：" + rule.stocks.joinToString("；") { stock ->
                        "${stock.name}(${stock.role}，暴露${pct(stock.exposure)})"
                    }))
                }
                it.addView(hint("失效：" + rule.invalidators.joinToString("；")))
            })
        }

        content.addView(section("② 已发生事件 → 历史关联骨架"))
        content.addView(hint("每一类取最新实例作代表。遇到相似新消息时，快速规则未命中便回退到这些骨架，再按 seed_map 找正负关联。"))
        val representatives = lib.historicalCases.sortedByDescending { it.start }
            .distinctBy { it.eventName }
        representatives.forEach { event ->
            content.addView(card {
                it.addView(tv("${event.start} · ${event.eventName}", UiTheme.textPrimary(requireContext()), 13f, true))
                it.addView(hint("${event.kind} · magnitude=${event.magnitude} · 至 ${event.end}"))
                it.addView(hint(event.note))
                it.addView(hint("关联：" + event.associations.take(10).joinToString("  ") { link ->
                    "${link.keyword}${if (link.delta >= 0) "+" else ""}${link.delta}"
                }))
            })
        }

        content.addView(section("③ 实证与使用边界"))
        content.addView(card {
            lib.empiricalNotes.forEach { note -> it.addView(hint("· $note")) }
            it.addView(hint("· PC 事件账本记录发布时间、首次接收、首次解析、真实首次异动，以及 5/15/30/60 分钟结果；缺失值保持挂起，不伪造。"))
            it.addView(hint("· 历史实例是关联先验，不代表这次一定重复；需用后续真实行情持续校准。"))
        })
    }

    private fun section(text: String) = tv(text, UiTheme.textPrimary(requireContext()), 15f, true).apply {
        setPadding(0, dp(12), 0, dp(2))
    }

    private fun hint(text: String) = TextView(requireContext()).apply {
        this.text = text
        textSize = 11.5f
        setTextColor(UiTheme.textSecondary(requireContext()))
        setPadding(dp(1), dp(2), dp(1), dp(4))
        setLineSpacing(dp(2).toFloat(), 1f)
    }

    private fun tv(text: String, color: Int, size: Float, bold: Boolean = false) =
        TextView(requireContext()).apply {
            this.text = text
            textSize = size
            setTextColor(color)
            if (bold) setTypeface(typeface, Typeface.BOLD)
            setPadding(0, dp(1), 0, dp(1))
        }

    private fun actionBtn(label: String, color: Int, onClick: () -> Unit) = Button(requireContext()).apply {
        text = label
        textSize = 10.5f
        setTextColor(Color.WHITE)
        setBackgroundColor(color)
        setPadding(dp(2), 0, dp(2), 0)
        layoutParams = LinearLayout.LayoutParams(0, dp(36), 1f).apply { marginEnd = dp(4) }
        setOnClickListener { onClick() }
    }

    private fun card(build: (LinearLayout) -> Unit): LinearLayout {
        val ctx = requireContext()
        return LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(10), dp(8), dp(10), dp(8))
            background = roundedBg(UiTheme.cardBgColor(ctx), UiTheme.dividerColor(ctx))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(6) }
            build(this)
        }
    }

    private fun roundedBg(fill: Int, stroke: Int) = GradientDrawable().apply {
        setColor(fill)
        cornerRadius = dp(8).toFloat()
        setStroke(dp(1), stroke)
    }

    private fun pct(value: Double) = "%.0f%%".format(value * 100)
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()
}
