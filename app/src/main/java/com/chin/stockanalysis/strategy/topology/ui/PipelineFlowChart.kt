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
 * 2026-11-11 重做（先在 exe 的 `AutoQuant/autoquant/gui/pipeline_flow.py` 验证，
 * 同一套布局/配色再 port 到此）。动态读取 `assets/usecases/{useCaseId}_pipeline.xml`：
 * - 最长路径分层（比 Kahn 入度分层更紧凑）+ 层内按上游平均列排序减少连线交叉
 * - **每条 DAG 边画一条贝塞尔曲线 + 箭头**，可追踪真实数据依赖（旧版只画层间通用 ↓）
 * - 深色渐变节点卡片（名称 + module 小字）+ 六类配色图例
 * - 窄屏 JS 自动等比缩放，保证手机竖屏一屏看全；四相 A~E 多段共用一份 CSS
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

    /** 把流程图/文字版 HTML 渲染进一个全屏 Dialog（带「流程图/选股思路」双 Tab）。
     *  2026-11-17 用户口径「工作台显示 pipeline 用全屏，目前屏幕太小」。 */
    private fun presentFlow(
        context: Context,
        title: String,
        chartHtml: String,
        textHtml: String,
        onOpenEditor: (() -> Unit)? = null
    ) {
        val chartView = WebView(context).apply {
            setBackgroundColor(0xFF1A1D29.toInt())
            settings.javaScriptEnabled = true       // 新版流程图靠 JS 做窄屏自适应
            settings.useWideViewPort = false  // 2026-11-17：CSS 视口内自行 transform，禁用 WebView 桌面视口
            settings.loadWithOverviewMode = false
            settings.setSupportZoom(false)    // 关闭内置缩放，避免与 JS pointer 手势冲突
            settings.setDisplayZoomControls(false)
            settings.textZoom = 100           // 节点字号已在 CSS 内缩小，不再二次放大
            loadDataWithBaseURL(null, chartHtml, "text/html", "UTF-8", null)
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f)   // 全屏 Dialog：占满剩余高度
        }
        val textView = WebView(context).apply {
            setBackgroundColor(0xFF1A1D29.toInt())
            settings.javaScriptEnabled = true
            settings.textZoom = 110
            loadDataWithBaseURL(null, textHtml, "text/html", "UTF-8", null)
            layoutParams = LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f)   // 全屏 Dialog：占满剩余高度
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
        // 全屏 Dialog 没有系统按钮区 → 把「关闭/打开编辑器」放进顶栏
        val btnClose = TextView(context).apply {
            text = "✕"; textSize = 16f; setTextColor(0xFFFFFFFF.toInt())
            setPadding(14, 8, 14, 8); setBackgroundColor(0xFF5C3341.toInt())
        }
        val topRow = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(0xFF12151F.toInt())
            addView(tabRow)
            addView(TextView(context).apply {
                text = "📊 $title"; textSize = 12f; setTextColor(0xFF7EB6FF.toInt())
                setPadding(10, 8, 6, 8)
            }, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
            if (onOpenEditor != null) {
                addView(TextView(context).apply {
                    text = "编辑器"; textSize = 12f; setTextColor(0xFFE6EDF7.toInt())
                    setPadding(12, 8, 12, 8); setBackgroundColor(0xFF33415C.toInt())
                    setOnClickListener { onOpenEditor() }
                })
            }
            addView(btnClose)
        }
        val container = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(0xFF1A1D29.toInt())
            addView(topRow, LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
            addView(chartView, LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
            addView(textView, LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        }

        val dialog = android.app.Dialog(context, android.R.style.Theme_NoTitleBar_Fullscreen)
        dialog.setContentView(container)
        btnClose.setOnClickListener { dialog.dismiss() }
        dialog.show()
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
            "n-order" -> ""   // 2026-11-17 用户口径：删除「交易操作」四字
            else -> "策略"
        }
    }

    // ── 2026-11-11 新版流程图：最长路径分层 + 节点间真实 SVG 连线 ──────────
    // 与 PC 端 AutoQuant/autoquant/gui/pipeline_flow.py 同一套布局/配色逻辑：
    //   · 最长路径分层（比 Kahn 入度分层更紧凑）；层内按上游平均列排序减少交叉
    //   · 每条 DAG 边画一条贝塞尔曲线 + 箭头，可追踪真实数据依赖（旧版只画层间通用 ↓）
    //   · 深色渐变卡片 + 六类配色 + 图例；窄屏自动等比缩放

    // 2026-11-17：用户反馈「图太大，尤其那个框」——节点框与间距整体缩到约一半，
    // 配合下方 JS 画布的 zoom/pan（缩小后仍可双指放大看细节）。
    private const val F_NW = 96
    private const val F_NH = 42
    private const val F_CG = 26
    private const val F_RG = 30

    private data class FlowPos(val col: Int, val layer: Int)
    private data class FlowLayout(
        val pos: Map<String, FlowPos>,
        val edges: List<Pair<String, String>>,
        val maxLayer: Int,
        val maxCol: Int
    )

    /** 计算节点坐标（对齐 PC 端 layout()）。 */
    private fun flowLayout(dag: DagPipeline): FlowLayout {
        val ids = dag.nodes.map { it.nodeId }
        val idset = ids.toSet()
        val adj = HashMap<String, MutableList<String>>()
        val rev = HashMap<String, MutableList<String>>()
        val edges = ArrayList<Pair<String, String>>()
        dag.edges.forEach { e ->
            if (e.sourceNodeId in idset && e.targetNodeId in idset && e.sourceNodeId != e.targetNodeId) {
                adj.getOrPut(e.sourceNodeId) { ArrayList() }.add(e.targetNodeId)
                rev.getOrPut(e.targetNodeId) { ArrayList() }.add(e.sourceNodeId)
                edges.add(e.sourceNodeId to e.targetNodeId)
            }
        }
        val indeg = HashMap<String, Int>()
        ids.forEach { indeg[it] = 0 }
        edges.forEach { indeg[it.second] = (indeg[it.second] ?: 0) + 1 }
        val queue = java.util.ArrayDeque<String>()
        ids.forEach { if ((indeg[it] ?: 0) == 0) queue.addLast(it) }
        val order = ArrayList<String>()
        while (!queue.isEmpty()) {
            val u = queue.removeFirst()
            order.add(u)
            adj[u]?.forEach { v ->
                val d = (indeg[v] ?: 1) - 1
                indeg[v] = d
                if (d == 0) queue.addLast(v)
            }
        }
        ids.forEach { if (it !in order) order.add(it) }   // 环保护
        val layer = HashMap<String, Int>()
        ids.forEach { layer[it] = 0 }
        order.forEach { u ->
            val lu = layer[u] ?: 0
            adj[u]?.forEach { v -> layer[v] = maxOf(layer[v] ?: 0, lu + 1) }
        }
        val byLayer = HashMap<Int, MutableList<String>>()
        ids.forEach { byLayer.getOrPut(layer[it] ?: 0) { ArrayList() }.add(it) }
        val col = HashMap<String, Int>()
        val maxLayer = layer.values.maxOrNull() ?: 0
        for (L in 0..maxLayer) {
            val members = byLayer[L] ?: continue
            members.sortWith(compareBy<String> { id ->
                val ps = rev[id]
                if (ps == null || ps.isEmpty()) 0.0
                else ps.map { (col[it] ?: 0).toDouble() }.average()
            }.thenBy { it })
            members.forEachIndexed { idx, id -> col[id] = idx }
        }
        val pos = HashMap<String, FlowPos>()
        ids.forEach { pos[it] = FlowPos(col[it] ?: 0, layer[it] ?: 0) }
        return FlowLayout(pos, edges, maxLayer, col.values.maxOrNull() ?: 0)
    }

    private val FLOW_CSS = """
      *{box-sizing:border-box;}
      body{background:#1A1D29;color:#E6EDF7;font-family:-apple-system,Segoe UI,Roboto,sans-serif;margin:0;padding:14px;}
      h2{font-size:17px;text-align:center;color:#7EB6FF;margin:0 0 6px;}
      .legend{text-align:center;margin:4px 0 12px;}
      .lg{display:inline-block;color:#fff;font-size:12px;padding:2px 9px;border-radius:10px;margin:0 3px;}
      .stg{text-align:center;color:#9FB4D6;font-size:13px;font-weight:700;margin:14px 0 8px;letter-spacing:1px;}
      /* 2026-11-17：固定高度视口 + 隐藏溢出，平移/缩放全部交给 JS（支持上下左右拖动） */
      .fit{width:100%;height:52vh;min-height:240px;overflow:hidden;position:relative;
           touch-action:none;user-select:none;border:1px solid #33415C;border-radius:8px;
           background:#141824;}
      .stagewrap{position:absolute;left:0;top:0;transform-origin:top left;
                 will-change:transform;cursor:grab;}
      .stagewrap.dragging{cursor:grabbing;}
      .zoombar{position:absolute;right:8px;bottom:8px;z-index:9;display:inline-flex;gap:6px;
               align-items:center;background:rgba(26,29,41,.88);padding:4px 6px;border-radius:8px;}
      .zoombar button{color:#E6EDF7;background:#2D4263;border:1px solid #4A6A99;
               border-radius:6px;font-size:13px;padding:3px 10px;cursor:pointer;}
      .zoomtip{color:#8FA3C0;font-size:10px;margin-right:4px;white-space:nowrap;}
      svg{position:absolute;left:0;top:0;}
      .edge{fill:none;stroke:#6E92C0;stroke-width:1.5;opacity:.72;}
      .node{position:absolute;border-radius:8px;padding:3px 6px;color:#fff;
            box-shadow:0 2px 6px rgba(0,0,0,.38);border:1px solid rgba(255,255,255,.20);
            display:flex;flex-direction:column;justify-content:center;overflow:hidden;}
      .node .nm{font-size:11px;font-weight:700;line-height:1.2;
            display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;
            white-space:normal;word-break:break-all;overflow:hidden;}
      .node .sub{font-size:8px;opacity:.8;margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;}
      .n-data{background:linear-gradient(160deg,#2D6A4F,#1E4D39);}
      .n-env{background:linear-gradient(160deg,#1B4965,#123247);}
      .n-pool{background:linear-gradient(160deg,#6C4AB6,#4A3180);}
      .n-strat{background:linear-gradient(160deg,#B3541E,#7E3A14);}
      .n-ai{background:linear-gradient(160deg,#9B2226,#6B1417);}
      .n-order{background:linear-gradient(160deg,#0B525B,#073A41);}
      .note{font-size:12px;color:#8FA3C0;margin-top:8px;line-height:1.6;}
      .stage-sep{text-align:center;color:#FFD54F;font-size:15px;font-weight:700;margin:14px 0 6px;}
    """.trimIndent()

    /**
     * 2026-11-17 画布交互：固定视口内 transform 缩放/平移。
     *  · 默认「可读优先」：初始缩放下限 1.0（2026-12-06，中线/长线/基金长链不再被压成 0.25）
     *  · 「全览」按钮一键按宽度适配看全貌；短线 3 节点链仍保持原来的 1.35
     *  · 单指/鼠标拖动 = 上下左右平移；双指捏合 = 以两指中点为锚缩放；滚轮 = 桌面缩放
     *  · +/−/复位/全览 按钮供不熟悉手势的用户使用
     */
    private val FLOW_FIT_JS = """
      (function(){
        function setup(fit){
          var inner=fit.querySelector('.stagewrap'); if(!inner) return;
          // 2026-12-06「中线/长线/基金流程图默认太小」：短线 WBO 链只有 3 节点，
          // 按宽度适配能到 1.35；长链节点多、画布宽，原来被压到 MIN=0.25 → 字小到看不清。
          // 现在给初始缩放一个可读下限 MIN_INIT=1.0，长链默认与短线同量级；
          // 想看全貌点「全览」一键回到按宽度适配，双指/按钮缩放与拖动平移全部保留。
          var sc=1,tx=0,ty=0,MIN=0.25,MIN_INIT=1.0,MAX=3;
          var bar=document.createElement('div'); bar.className='zoombar';
          var hint=document.createElement('span'); hint.className='zoomtip';
          hint.textContent='双指缩放·拖动·全览';
          bar.appendChild(hint);
          var names=['+','−','复位','全览'];
          for(var bi=0;bi<names.length;bi++){
            var btn=document.createElement('button'); btn.textContent=names[bi];
            (function(idx){ btn.onclick=function(e){
              e.stopPropagation();
              if(idx===0) sc=Math.min(MAX,sc*1.25);
              else if(idx===1) sc=Math.max(MIN,sc/1.25);
              else if(idx===2) { fitInit(); return; }
              else { fitAll(); return; }
              apply();
            };})(bi);
            bar.appendChild(btn);
          }
          fit.appendChild(bar);   // 放进视口内部，absolute 定位固定在右下角
          // 按钮区域的 pointer/touch/click 不得冒泡到画布，否则点按钮会触发拖动
          ['pointerdown','pointermove','touchstart','touchmove','mousedown','click'].forEach(
            function(ev){ bar.addEventListener(ev,function(e){ e.stopPropagation(); }); });
          function clamp(){
            var fw=fit.clientWidth||1, fh=fit.clientHeight||1;
            var iw=inner.offsetWidth*sc, ih=inner.offsetHeight*sc, m=56;
            if(iw<=fw) tx=(fw-iw)/2; else tx=Math.min(m,Math.max(fw-iw-m,tx));
            if(ih<=fh) ty=8; else ty=Math.min(m,Math.max(fh-ih-m,ty));
          }
          function apply(){ clamp(); inner.style.transform='translate('+tx+'px,'+ty+'px) scale('+sc+')'; }
          function fitScale(){
            var avail=(fit.clientWidth||document.body.clientWidth)-16;
            var w=inner.offsetWidth||1;
            return Math.min(1.35,avail/w);
          }
          function fitInit(){ sc=Math.max(MIN_INIT,fitScale()); tx=8; ty=8; apply(); }
          function fitAll(){ sc=Math.max(MIN,fitScale()); tx=0; ty=0; apply(); }
          fitInit();
          var pts={}, lastD=0, lastCx=0, lastCy=0, lastX=0, lastY=0;
          function list(){ var a=[]; for(var k in pts) a.push(pts[k]); return a; }
          fit.addEventListener('pointerdown',function(e){
            try{fit.setPointerCapture(e.pointerId);}catch(err){}
            pts[e.pointerId]={x:e.clientX,y:e.clientY};
            inner.classList.add('dragging');
            var t=list();
            if(t.length===1){ lastX=e.clientX; lastY=e.clientY; }
            else if(t.length===2){
              lastD=Math.hypot(t[0].x-t[1].x,t[0].y-t[1].y);
              lastCx=(t[0].x+t[1].x)/2; lastCy=(t[0].y+t[1].y)/2;
            }
            e.preventDefault();
          });
          fit.addEventListener('pointermove',function(e){
            if(!(e.pointerId in pts)) return;
            pts[e.pointerId]={x:e.clientX,y:e.clientY};
            var t=list();
            if(t.length===1){
              tx+=e.clientX-lastX; ty+=e.clientY-lastY;
              lastX=e.clientX; lastY=e.clientY;
            } else if(t.length>=2){
              var d=Math.hypot(t[0].x-t[1].x,t[0].y-t[1].y);
              var cx=(t[0].x+t[1].x)/2, cy=(t[0].y+t[1].y)/2;
              if(lastD>0){
                var ns=Math.max(MIN,Math.min(MAX,sc*d/lastD));
                var r=fit.getBoundingClientRect();
                var ox=cx-r.left-tx, oy=cy-r.top-ty;
                tx-=ox*(ns/sc-1); ty-=oy*(ns/sc-1); sc=ns;
              }
              tx+=cx-lastCx; ty+=cy-lastCy;
              lastD=d; lastCx=cx; lastCy=cy;
            }
            apply(); e.preventDefault();
          });
          function end(e){
            delete pts[e.pointerId]; var t=list();
            if(t.length===1){ lastX=t[0].x; lastY=t[0].y; }
            if(t.length<2) lastD=0;
            if(!t.length) inner.classList.remove('dragging');
          }
          fit.addEventListener('pointerup',end);
          fit.addEventListener('pointercancel',end);
          fit.addEventListener('wheel',function(e){
            e.preventDefault();
            sc=Math.max(MIN,Math.min(MAX,sc*(e.deltaY>0 ? 0.9 : 1.1)));
            apply();
          },{passive:false});
        }
        var fits=document.querySelectorAll('.fit');
        for(var i=0;i<fits.length;i++) setup(fits[i]);
      })();
    """.trimIndent()

    private fun flowLegend(): String {
        val items = listOf(
            "n-data" to "数据", "n-env" to "环境", "n-pool" to "股票池",
            "n-strat" to "策略", "n-ai" to "AI过滤"  // 2026-11-17：删除「交易操作」四字
        )
        val colors = mapOf(
            "n-data" to "#2D6A4F", "n-env" to "#1B4965", "n-pool" to "#6C4AB6",
            "n-strat" to "#B3541E", "n-ai" to "#9B2226", "n-order" to "#0B525B"
        )
        val sb = StringBuilder("<div class=\"legend\">")
        items.forEach { (k, v) ->
            sb.append("<span class=\"lg\" style=\"background:").append(colors[k]).append("\">")
                .append(v).append("</span>")
        }
        return sb.append("</div>").toString()
    }

    /** 生成一段 DAG 的画布：SVG 贝塞尔连线 + 绝对定位节点卡片。 */
    private fun buildFlowStage(dag: DagPipeline): String {
        val lay = flowLayout(dag)
        val W = lay.maxCol * (F_NW + F_CG) + F_NW + 36
        val H = lay.maxLayer * (F_NH + F_RG) + F_NH + 36
        val sb = StringBuilder()
        sb.append("<div class=\"fit\"><div class=\"stagewrap\" style=\"width:").append(W)
            .append("px;height:").append(H).append("px\">")
        sb.append("<svg width=\"").append(W).append("\" height=\"").append(H).append("\">")
        sb.append("<defs><marker id=\"arw\" markerWidth=\"9\" markerHeight=\"9\" refX=\"6.5\" ")
            .append("refY=\"3\" orient=\"auto\"><path d=\"M0,0 L6.5,3 L0,6 Z\" fill=\"#6E92C0\"/>")
            .append("</marker></defs>")
        lay.edges.forEach { (s, t) ->
            val a = lay.pos[s] ?: return@forEach
            val b = lay.pos[t] ?: return@forEach
            val sx = a.col * (F_NW + F_CG) + F_NW / 2
            val sy = a.layer * (F_NH + F_RG) + F_NH
            val tx = b.col * (F_NW + F_CG) + F_NW / 2
            val ty = b.layer * (F_NH + F_RG)
            val cy = (ty - sy) / 2
            sb.append("<path class=\"edge\" marker-end=\"url(#arw)\" d=\"M")
                .append(sx).append(" ").append(sy).append(" C ")
                .append(sx).append(" ").append(sy + cy).append(" ")
                .append(tx).append(" ").append(ty - cy).append(" ")
                .append(tx).append(" ").append(ty).append("\"/>")
        }
        sb.append("</svg>")
        dag.nodes.forEach { n ->
            val p = lay.pos[n.nodeId] ?: FlowPos(0, 0)
            val tip = escapeHtml(n.nodeName.ifBlank { n.nodeId })
            var sub = escapeHtml(n.node.nodeId.ifBlank { n.nodeId })
            if (sub.length > 22) sub = sub.substring(0, 21) + "…"
            sb.append("<div class=\"node ").append(nodeCssClass(n)).append("\" style=\"left:")
                .append(p.col * (F_NW + F_CG)).append("px;top:")
                .append(p.layer * (F_NH + F_RG)).append("px;width:").append(F_NW)
                .append("px;height:").append(F_NH).append("px\">")
                .append("<div class=\"nm\">").append(tip).append("</div>")
                .append("<div class=\"sub\">").append(sub).append("</div></div>")
        }
        sb.append("</div></div>")
        return sb.toString()
    }

    /** 生成分层流程图 HTML：真实节点间连线（2026-11-11 新版，对齐 PC 端）。 */
    fun buildPipelineFlowHtml(dag: DagPipeline, useCaseId: String): String {
        val sb = StringBuilder()
        sb.append("<!DOCTYPE html><html><head><meta charset=\"UTF-8\">")
        sb.append("<meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\">")
        sb.append("<style>").append(FLOW_CSS).append("</style></head><body>")
        sb.append("<h2>").append(escapeHtml(dag.name)).append("（")
            .append(escapeHtml(useCaseId)).append("） · 流程图</h2>")
        sb.append(flowLegend())
        if (dag.description.isNotBlank()) {
            sb.append("<div class=\"note\">").append(escapeHtml(dag.description)).append("</div>")
        }
        sb.append(buildFlowStage(dag))
        sb.append("<div class=\"note\">颜色分类：数据 / 环境 / 股票池 / 策略 / AI 过滤；")
            .append("曲线箭头为节点间真实数据依赖。</div>")
        sb.append("<script>").append(FLOW_FIT_JS).append("</script>")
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
        sb.append("h2{font-size:17px;color:#7EB6FF;margin:4px 0 10px;}")
        sb.append(".stage{margin:0 0 10px;padding:8px 10px;border-left:3px solid #4E7DB3;background:rgba(126,182,255,.06);border-radius:4px;}")
        sb.append(".t{font-size:14px;font-weight:700;color:#9EC5FF;}")
        sb.append(".node{font-size:14px;margin:3px 0 0 10px;line-height:1.6;}")
        sb.append(".node b{color:#FFD9A0;}")
        sb.append(".sub{color:#8FA3C0;font-size:12px;}")
        sb.append(".desc{color:#A9BBD6;font-size:13px;margin-top:8px;line-height:1.6;}")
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

    /** 多段链路（四相 A~E 相）合并成一张流程图：共用一份 CSS/图例，每段一块 SVG 画布。 */
    fun buildPipelineFlowHtml(
        dags: List<DagPipeline>, useCaseId: String, steps: List<ChainStep>
    ): String {
        val sb = StringBuilder()
        sb.append("<!DOCTYPE html><html><head><meta charset=\"UTF-8\">")
        sb.append("<meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\">")
        sb.append("<style>").append(FLOW_CSS).append("</style></head><body>")
        sb.append("<h2>").append(escapeHtml(useCaseId.uppercase())).append(" · 完整流程（")
            .append(dags.size).append(" 段合并）</h2>")
        sb.append(flowLegend())
        dags.forEachIndexed { i, dag ->
            val label = steps.getOrNull(i)?.label ?: ("段 " + (i + 1))
            sb.append("<div class=\"stage-sep\">── ").append(escapeHtml(label)).append(" ──</div>")
            sb.append(buildFlowStage(dag))
        }
        sb.append("<script>").append(FLOW_FIT_JS).append("</script>")
        sb.append("</body></html>")
        return sb.toString()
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
        // 2026-11-12 修「满屏乱码」：extractStyleBody 返回的是去掉 <style> 标签的纯 CSS，
        // 旧代码直接塞进 <head> 会被 WebView 当普通文本渲染出来 → 必须重新包 <style>。
        return "<!DOCTYPE html><html><head><meta charset=\"UTF-8\">" +
                "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\">" +
                "<style>$css</style></head><body>" +
                parts.joinToString("") + "</body></html>"
    }
}
