package com.chin.stockanalysis.strategy.topology.ui

import android.content.Context
import android.view.View
import android.view.ViewGroup
import android.webkit.WebView
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import com.chin.stockanalysis.strategy.topology.core.DagEdge
import com.chin.stockanalysis.strategy.topology.core.DagNode
import com.chin.stockanalysis.strategy.topology.core.DagPipeline
import com.chin.stockanalysis.strategy.topology.xml.PipelineXmlParser

/**
 * ## Pipeline 竖屏分层流程图公共工具
 *
 * 参考 57c2215 新版 UI 的显示方式：动态读取 `assets/usecases/{useCaseId}_pipeline.xml`，
 * Kahn 拓扑分层后用 WebView + HTML 弹窗展示（竖屏友好）：
 * - 每一层左侧显示分类名（L0 数据 / L1 环境 / L2 股票池 …）
 * - 层与层之间显示向下的箭头（↓），表达数据流向（从上往下）
 * - 每个节点卡片显示名称 + 模块小字
 *
 * 供 [QuantFragmentBase.openPipelineEditor] 与 [TopologyEditorActivity] 复用：
 * 当点击某个 Usecase 或 Pipeline 时，调用 [showFlowChart] 加载并按分层显示；
 * 弹窗保留「打开编辑器」入口进入画布编辑。
 */
object PipelineFlowChart {

    /** 一条可展示的链路（usecase 的一个 step）。 */
    data class ChainStep(val label: String, val assetPath: String)

    /**
     * 解析某页面「真实在跑」的链路。
     *
     * 2026-11-04 修：以前直接用 `usecases/{useCaseId}_pipeline.xml` 猜路径，导致
     *  - 长线：`long_term_pipeline.xml` 随四相迁移已删除 -> 点 Pipeline 提示「未找到 DAG Pipeline 配置」
     *  - 基金：`etf_five_condition_pipeline.xml` 根本不存在（只有 usecase）-> 同样提示
     *  - 短/中线：打开的是 legacy 基线 `short_term_pipeline.xml`，实际跑的是三态变体，看到的链是错的
     * 现在改为**按 usecase 的 steps 取真实链路**，找不到 usecase 才回落同名 pipeline。
     *
     * 四相页（long_term）会枚举 `phase_long_{stake}_usecase.xml`：三档 usecase 的 steps
     * 引用**完全相同**（都是 phase_a..e 五层 XML），只有 config 档位不同，任取一档展示即可。
     */
    fun resolveChainSteps(context: Context, useCaseId: String): List<ChainStep> {
        for (id in candidateUseCaseIds(context, useCaseId)) {
            val cfg = PipelineXmlParser.loadUseCaseFromAssets(context, "usecases/${id}_usecase.xml")
                ?: continue
            val steps = cfg.steps.mapNotNull { s ->
                val p = s as? PipelineXmlParser.StepRef.pipeline ?: return@mapNotNull null
                val path = if (p.ref.startsWith("usecases/")) p.ref else "usecases/" + p.ref
                val label = p.name.ifBlank { path.substringAfterLast('/').removeSuffix(".xml") }
                ChainStep(label, path)
            }
            if (steps.isNotEmpty()) return steps
        }
        val direct = "usecases/${useCaseId}_pipeline.xml"
        return if (assetExists(context, direct)) listOf(ChainStep(useCaseId, direct)) else emptyList()
    }

    /** 该 useCaseId 实际存在的 usecase id（供编辑器标题/回落，长线会落到 phase_long_*）。 */
    fun primaryUseCaseId(context: Context, useCaseId: String): String =
        candidateUseCaseIds(context, useCaseId).firstOrNull {
            assetExists(context, "usecases/${it}_usecase.xml")
        } ?: useCaseId

    private val PERIOD_OF = mapOf(
        "short_term" to "short", "mid_term" to "mid", "long_term" to "long",
        "short_term_period" to "short", "mid_term_period" to "mid",
        "long_term_period" to "long",
        "short" to "short", "mid" to "mid", "long" to "long"
    )

    private fun candidateUseCaseIds(context: Context, useCaseId: String): List<String> {
        val out = ArrayList<String>()
        out.add(useCaseId)
        val period = PERIOD_OF[useCaseId]
        if (period != null) {
            try {
                PipelineXmlParser.listAssets(context, "usecases")
                    .filter { it.startsWith("phase_" + period + "_") && it.endsWith("_usecase.xml") }
                    .sorted()
                    .forEach { out.add(it.removeSuffix("_usecase.xml")) }
            } catch (e: Exception) {
                // 忽略：回落到同名 pipeline
            }
        }
        return out
    }

    private fun assetExists(context: Context, path: String): Boolean = try {
        context.assets.open(path).close()
        true
    } catch (e: Exception) {
        false
    }

    /**
     * 打开某页面的链路：直接在一页展示完整 pipeline 数据流。
     * 2026-11-11 用户口径：不再弹「选择链路」让用户选段（四相引入的多段弹窗），
     * 而是把多段（四相 A~E 相 / 三态）按 DAG 拓扑顺序合并到同一页展示。
     * 单段直接展示；多段合并展示。
     */
    fun showChainPicker(
        context: Context,
        useCaseId: String,
        onOpenEditor: (() -> Unit)? = null
    ) {
        val steps = resolveChainSteps(context, useCaseId)
        if (steps.isEmpty()) {
            Toast.makeText(context, "未找到链路配置：$useCaseId", Toast.LENGTH_SHORT).show()
            onOpenEditor?.invoke()
            return
        }
        if (steps.size == 1) {
            showFlowChart(context, useCaseId, steps[0].assetPath, onOpenEditor)
        } else {
            showCombinedFlowChart(context, useCaseId, steps, onOpenEditor)
        }
    }

    /** 多段链路（四相 A~E 相）合并成一张流程图，按阶段分隔展示。 */
    fun showCombinedFlowChart(
        context: Context,
        useCaseId: String,
        steps: List<ChainStep>,
        onOpenEditor: (() -> Unit)? = null
    ) {
        val dags = steps.mapNotNull { PipelineXmlParser.loadDagPipelineFromAssets(context, it.assetPath) }
        if (dags.isEmpty()) {
            Toast.makeText(context, "未找到 DAG Pipeline 配置", Toast.LENGTH_SHORT).show()
            onOpenEditor?.invoke()
            return
        }
        val chartHtml = buildPipelineFlowHtml(dags, useCaseId, steps)
        val textHtml = buildPipelineFlowText(dags, useCaseId, steps)
        presentFlow(
            context,
            useCaseId.uppercase() + " 完整流程（${steps.size} 段合并）",
            chartHtml, textHtml, onOpenEditor
        )
    }

    /**
     * 显示指定 Pipeline 的分层流程图弹窗。
     *
     * @param context 上下文
     * @param useCaseId 周期/场景 ID（用于标题与缺省 asset 路径）
     * @param assetPath 相对 assets 的 XML 路径，缺省为 `usecases/{useCaseId}_pipeline.xml`
     * @param onOpenEditor 用户点击「打开编辑器」时的回调（进入画布编辑器）；为 null 时不显示该按钮。
     *                     若 DAG 解析失败（V1 格式 / 文件不存在），会先提示并直接调用该回调。
     */
    fun showFlowChart(
        context: Context,
        useCaseId: String,
        assetPath: String = "usecases/${useCaseId}_pipeline.xml",
        onOpenEditor: (() -> Unit)? = null
    ) {
        val dag = PipelineXmlParser.loadDagPipelineFromAssets(context, assetPath)
        if (dag == null) {
            Toast.makeText(context, "未找到 DAG Pipeline 配置: $assetPath", Toast.LENGTH_SHORT).show()
            onOpenEditor?.invoke()
            return
        }
        val chartHtml = buildPipelineFlowHtml(dag, useCaseId)
        val textHtml = buildPipelineFlowText(dag, useCaseId)
        presentFlow(context, "${useCaseId.uppercase()} 完整流程", chartHtml, textHtml, onOpenEditor)
    }

    /** 把流程图/文字版 HTML 渲染进一个带「流程图/选股思路」双 Tab 的弹窗（单段与合并展示共用）。 */
    private fun presentFlow(
        context: Context,
        title: String,
        chartHtml: String,
        textHtml: String,
        onOpenEditor: (() -> Unit)? = null
    ) {
        val chartView = WebView(context).apply {
            setBackgroundColor(0xFF1A1D29.toInt())
            settings.javaScriptEnabled = true
            loadDataWithBaseURL(null, chartHtml, "text/html", "UTF-8", null)
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                (context.resources.displayMetrics.heightPixels * 0.72f).toInt()
            )
        }
        val textView = WebView(context).apply {
            setBackgroundColor(0xFF1A1D29.toInt())
            settings.javaScriptEnabled = true
            loadDataWithBaseURL(null, textHtml, "text/html", "UTF-8", null)
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                (context.resources.displayMetrics.heightPixels * 0.72f).toInt()
            )
        }
        textView.visibility = View.GONE

        val tabChart = TextView(context).apply {
            text = "📊 流程图"; textSize = 13f; setTextColor(0xFFFFFFFF.toInt())
            setPadding(24, 10, 24, 10); setBackgroundColor(0xFF2D6A4F.toInt())
        }
        val tabText = TextView(context).apply {
            text = "📝 选股思路"; textSize = 13f; setTextColor(0xFFE6EDF7.toInt())
            setPadding(24, 10, 24, 10); setBackgroundColor(0xFF33415C.toInt())
        }
        tabChart.setOnClickListener {
            chartView.visibility = View.VISIBLE; textView.visibility = View.GONE
            tabChart.setBackgroundColor(0xFF2D6A4F.toInt()); tabText.setBackgroundColor(0xFF33415C.toInt())
        }
        tabText.setOnClickListener {
            chartView.visibility = View.GONE; textView.visibility = View.VISIBLE
            tabText.setBackgroundColor(0xFF2D6A4F.toInt()); tabChart.setBackgroundColor(0xFF33415C.toInt())
        }
        val tabRow = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL; setBackgroundColor(0xFF1A1D29.toInt())
            addView(tabChart); addView(tabText)
        }
        val container = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            addView(tabRow); addView(chartView); addView(textView)
        }

        val builder = AlertDialog.Builder(context)
            .setTitle("📊 $title")
            .setView(container)
            .setNegativeButton("关闭", null)
        if (onOpenEditor != null) {
            builder.setPositiveButton("打开编辑器") { _, _ -> onOpenEditor() }
        }
        builder.show()
    }

    /**
     * Kahn 拓扑分层：返回每层节点列表。
     *
     * 注意：`DagNode.dependencies` 在解析时未填充，因此必须基于 `dag.edges`
     * 计算入度。忽略引用了不存在节点的边；若存在环（如互依赖），将剩余节点
     * 整体作为最后一层兜底，保证所有节点都被展示。
     */
    fun kahnLayers(dag: DagPipeline): List<List<DagNode>> {
        val nodeIds = dag.nodes.map { it.nodeId }.toSet()
        val inDegree = dag.nodes.associate { it.nodeId to 0 }.toMutableMap()
        val adjacency = mutableMapOf<String, MutableList<DagEdge>>()
        dag.edges.forEach { e ->
            if (e.sourceNodeId in nodeIds && e.targetNodeId in nodeIds) {
                adjacency.getOrPut(e.sourceNodeId) { mutableListOf() }.add(e)
                inDegree[e.targetNodeId] = (inDegree[e.targetNodeId] ?: 0) + 1
            }
        }
        val remaining = nodeIds.toMutableSet()
        val layers = mutableListOf<List<DagNode>>()
        val nodeMap = dag.nodes.associateBy { it.nodeId }
        while (remaining.isNotEmpty()) {
            val ready = remaining.filter { inDegree[it] == 0 }
            if (ready.isEmpty()) {
                // 环保护：把剩余节点按原顺序并入最后一层，避免无限循环
                layers.add(remaining.mapNotNull { nodeMap[it] })
                break
            }
            layers.add(ready.mapNotNull { nodeMap[it] })
            ready.forEach { id ->
                remaining.remove(id)
                adjacency[id]?.forEach { e ->
                    inDegree[e.targetNodeId] = (inDegree[e.targetNodeId] ?: 1) - 1
                }
            }
        }
        return layers
    }

    /** 节点 → CSS 分类（数据/环境/股票池/策略/AI/订单）。 */
    fun nodeCssClass(dagNode: DagNode): String {
        val m = dagNode.node.nodeId.lowercase()
        return when {
            m.startsWith("data") || m == "t_holdings_load" -> "n-data"
            m in setOf(
                "market_context", "bg_manager", "adaptive_params", "market_ma_unified",
                "a_market_analysis", "multi_period_hot", "cross_day_aggregation", "crosstab_publish"
            ) -> "n-env"
            m in setOf(
                "stock_pool", "sector_stock_pool", "candidate_pool", "holding_guard",
                "intraday_analysis", "holding_diagnostic"
            ) -> "n-pool"
            m.contains("ai_") || m in setOf(
                "smart_money_filter", "candle_pattern", "news_guard",
                "holding_prediction", "real_holding_eval"
            ) -> "n-ai"
            m in setOf(
                "generate_orders", "swap_weak", "position_merge", "t1_auto_sell",
                "t_signal_synthesize", "t_trade_import", "t_trade_eval",
                "t_inst_intent", "t_recommend_save"
            ) -> "n-order"
            else -> "n-strat"
        }
    }

    /** 层标签分类名：统计该层出现最多的节点分类。 */
    private fun layerCategory(layer: List<DagNode>): String {
        val counts = HashMap<String, Int>()
        layer.forEach { n ->
            val c = nodeCssClass(n)
            counts[c] = (counts[c] ?: 0) + 1
        }
        val top = counts.maxByOrNull { it.value }?.key ?: "n-strat"
        return when (top) {
            "n-data" -> "数据"
            "n-env" -> "环境"
            "n-pool" -> "股票池"
            "n-ai" -> "AI 过滤"
            "n-order" -> "交易操作"
            else -> "策略"
        }
    }

    /** 生成分层流程图 HTML（参考 57c2215 新版 UI：层标签 + 层间箭头 + 节点卡片）。 */
    fun buildPipelineFlowHtml(dag: DagPipeline, useCaseId: String): String {
        val layers = kahnLayers(dag)
        // 层间边的统计：source 在上层、target 在下层
        val edgeBetween = HashMap<Pair<Int, Int>, Int>()
        dag.edges.forEach { e: DagEdge ->
            val si = layers.indexOfFirst { it.any { n -> n.nodeId == e.sourceNodeId } }
            val ti = layers.indexOfFirst { it.any { n -> n.nodeId == e.targetNodeId } }
            if (si >= 0 && ti >= 0 && si < ti) {
                val k = si to ti
                edgeBetween[k] = (edgeBetween[k] ?: 0) + 1
            }
        }

        val sb = StringBuilder()
        sb.append("<!DOCTYPE html><html><head><meta charset=\"UTF-8\">")
        sb.append("<meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\">")
        sb.append("<style>")
        sb.append("body{background:#1A1D29;color:#E6EDF7;font-family:sans-serif;margin:0;padding:12px;}")
        sb.append("h2{font-size:15px;text-align:center;margin:4px 0 12px;color:#7EB6FF;}")
        sb.append(".layer{display:flex;align-items:flex-start;margin-bottom:2px;}")
        sb.append(".lbl{min-width:58px;font-size:11px;color:#8FA3C0;padding-top:6px;font-weight:600;flex-shrink:0;}")
        sb.append(".nodes{flex:1;display:flex;flex-wrap:wrap;gap:6px;}")
        sb.append(".node{padding:5px 9px;border-radius:8px;font-size:11px;font-weight:600;color:#fff;")
        sb.append("border:1px solid rgba(255,255,255,.22);min-width:86px;text-align:center;line-height:1.25;}")
        sb.append(".node .sub{display:block;font-size:9px;font-weight:400;color:rgba(255,255,255,.72);margin-top:2px;word-break:break-all;}")
        sb.append(".arrow{display:flex;align-items:center;gap:10px;margin:0 0 2px 58px;padding-left:8px;color:#4E7DB3;font-size:13px;line-height:1.2;}")
        sb.append(".n-data{background:#2D6A4F;}.n-env{background:#1B4965;}.n-pool{background:#6C4AB6;}")
        sb.append(".n-strat{background:#B3541E;}.n-ai{background:#9B2226;}.n-order{background:#0B525B;}")
        sb.append(".note{font-size:10px;color:#8FA3C0;margin-top:8px;line-height:1.6;}")
        sb.append("</style></head><body>")
        sb.append("<h2>${escapeHtml(dag.name)}（$useCaseId）</h2>")
        if (dag.description.isNotBlank()) sb.append("<div class=\"note\">${escapeHtml(dag.description)}</div>")

        layers.forEachIndexed { i, layer ->
            sb.append("<div class=\"layer\"><div class=\"lbl\">L$i ${layerCategory(layer)}</div><div class=\"nodes\">")
            layer.forEach { n ->
                val cls = nodeCssClass(n)
                val tip = n.nodeName.ifBlank { n.nodeId }
                val sub = n.node.nodeId.ifBlank { n.nodeId }
                sb.append("<div class=\"node $cls\">${escapeHtml(tip)}<span class=\"sub\">${escapeHtml(sub)}</span></div>")
            }
            sb.append("</div></div>")
            // 层间箭头：统计从本层指向更下层的边数，决定向下箭头数量
            if (i < layers.size - 1) {
                var down = 0
                for (j in (i + 1) until layers.size) down += edgeBetween[i to j] ?: 0
                val arrowCount = down.coerceIn(1, 6)
                sb.append("<div class=\"arrow\">${"↓ ".repeat(arrowCount)}</div>")
            }
        }

        sb.append("<div class=\"note\">颜色分类：数据 / 环境 / 股票池 / 策略 / AI 过滤 / 交易操作；箭头表示上层向下层的数据流向。</div>")
        sb.append("</body></html>")
        return sb.toString()
    }

    /** 文字版选股思路：与流程图同源（均由 DAG 生成），改 XML/节点即同步。 */
    fun buildPipelineFlowText(dag: DagPipeline, useCaseId: String): String {
        val layers = kahnLayers(dag)
        val sb = StringBuilder()
        sb.append("<!DOCTYPE html><html><head><meta charset=\"UTF-8\">")
        sb.append("<meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\">")
        sb.append("<style>")
        sb.append("body{background:#1A1D29;color:#E6EDF7;font-family:sans-serif;margin:0;padding:12px;}")
        sb.append("h2{font-size:15px;color:#7EB6FF;margin:4px 0 10px;}")
        sb.append(".stage{margin:0 0 10px;padding:8px 10px;border-left:3px solid #4E7DB3;background:rgba(126,182,255,.06);border-radius:4px;}")
        sb.append(".t{font-size:12px;font-weight:700;color:#9EC5FF;}")
        sb.append(".node{font-size:12px;margin:3px 0 0 10px;line-height:1.5;}")
        sb.append(".node b{color:#FFD9A0;}")
        sb.append(".sub{color:#8FA3C0;font-size:10px;}")
        sb.append(".desc{color:#A9BBD6;font-size:11px;margin-top:8px;line-height:1.6;}")
        sb.append("</style></head><body>")
        sb.append("<h2>${escapeHtml(dag.name)}（$useCaseId）选股思路</h2>")
        if (dag.description.isNotBlank()) sb.append("<div class=\"desc\">${escapeHtml(dag.description)}</div>")
        layers.forEachIndexed { i, layer ->
            sb.append("<div class=\"stage\"><div class=\"t\">L$i ${layerCategory(layer)}（${layer.size} 个环节）</div>")
            layer.forEach { n ->
                val tip = n.nodeName.ifBlank { n.nodeId }
                val sub = n.node.nodeId.ifBlank { n.nodeId }
                sb.append("<div class=\"node\">• <b>${escapeHtml(tip)}</b> <span class=\"sub\">[${escapeHtml(sub)}]</span></div>")
            }
            sb.append("</div>")
        }
        sb.append("<div class=\"desc\">流程自上而下：${layers.indices.joinToString(" → ") { "L$it ${layerCategory(layers[it])}" }}。节点执行顺序由 DAG 依赖决定，箭头表示上层向下层的数据流向。</div>")
        sb.append("</body></html>")
        return sb.toString()
    }

    private fun escapeHtml(s: String): String = s
        .replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        .replace("\"", "&quot;").replace("'", "&#39;")

    /** 抽取 HTML 的 <style> 与 <body> 内部内容，供多段链路拼接。 */
    private fun extractStyleBody(html: String): Pair<String, String> {
        val style = html.substringAfter("<style>").substringBefore("</style>")
        val body = html.substringAfter("<body>").substringBefore("</body>")
        return style to body
    }

    /** 多段链路（四相 A~E 相）合并成一张流程图：每段各取 DAG 分层 HTML，按阶段分隔拼接。 */
    fun buildPipelineFlowHtml(
        dags: List<DagPipeline>, useCaseId: String, steps: List<ChainStep>
    ): String {
        val parts = ArrayList<String>()
        var css = ""
        dags.forEachIndexed { i, dag ->
            val (c, b) = extractStyleBody(buildPipelineFlowHtml(dag, useCaseId))
            if (i == 0) css = c + ".stage-sep{text-align:center;color:#FFD54F;font-size:13px;font-weight:700;margin:14px 0 6px;}"
            parts.add("<div class=\"stage-sep\">── ${escapeHtml(steps[i].label)} ──</div>$b")
        }
        return "<!DOCTYPE html><html><head><meta charset=\"UTF-8\">$css</head><body>" +
                parts.joinToString("") + "</body></html>"
    }

    /** 多段链路合并文字版。 */
    fun buildPipelineFlowText(
        dags: List<DagPipeline>, useCaseId: String, steps: List<ChainStep>
    ): String {
        val parts = ArrayList<String>()
        var css = ""
        dags.forEachIndexed { i, dag ->
            val (c, b) = extractStyleBody(buildPipelineFlowText(dag, useCaseId))
            if (i == 0) css = c + ".stage-sep{color:#FFD54F;font-size:13px;font-weight:700;margin:14px 0 6px;}"
            parts.add("<div class=\"stage-sep\">── ${escapeHtml(steps[i].label)} ──</div>$b")
        }
        return "<!DOCTYPE html><html><head><meta charset=\"UTF-8\">$css</head><body>" +
                parts.joinToString("") + "</body></html>"
    }
}
