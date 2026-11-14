package com.chin.stockanalysis.strategy.trade

import android.graphics.Color
import android.graphics.Typeface
import android.graphics.BitmapFactory
import android.widget.*
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.ai.StockEntityExtractor
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.storage.BackupManager
import com.chin.stockanalysis.stock.data.StockDataSourceFactory
import com.chin.stockanalysis.strategy.HoldingPeriod
import com.chin.stockanalysis.strategy.topology.xml.DagTradeExecutor
import com.chin.stockanalysis.strategy.topology.nodes.EtfHoldingsStore
import com.chin.stockanalysis.ui.TradingDayPickerView
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.text.TextRecognition
import com.google.mlkit.vision.text.chinese.ChineseTextRecognizerOptions
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import android.webkit.WebView
import android.os.Bundle
import java.time.LocalDate
import java.time.temporal.ChronoUnit

/**
 * ## 实仓管理 Tab — 用户真实持仓 + 大盘分析 Pipeline
 *
 * 拥有独立的 UseCase (real_holding) 和 DAG Pipeline：
 * - 大盘行情分析（冷/热/温和 + 板块轮动方向）
 * - 结论适用于所有持仓股票的评估
 *
 * ### 周期自动分类规则
 * - 持仓 ≤1 天 → 短线
 * - 持仓 2-14 天 → 短线
 * - 持仓 15-180 天 → 中线
 * - 持仓 >180 天 → 长线
 */
class RealHoldingQuantFragment : QuantFragmentBase() {

    companion object {
        private const val TAG = "RealHolding"
        const val ARG_ACCOUNT_ID = "account_id"
        const val ARG_ACCOUNT_LABEL = "account_label"
        const val ARG_HIDE_ACCOUNT_TITLE = "hide_account_title"
        const val ARG_HIDE_BUTTON_ROW = "hide_button_row"

        /**
         * @param hideButtonRow 2026-11-01 用户口径：账户详情里**不再显示选股页按钮行**
         *        （📈建仓 / 🔀Pipeline / 📦持仓 / 📊报告）—— 这些属于选股工作台，
         *        放进账户页会让人误以为在选股。买卖评估入口已挪到账户页工具条「清空」后面。
         */
        fun newInstance(
            accountId: String,
            label: String,
            hideTitle: Boolean = false,
            hideButtonRow: Boolean = false
        ) =
            RealHoldingQuantFragment().apply {
                arguments = Bundle().apply {
                    putString(ARG_ACCOUNT_ID, accountId)
                    putString(ARG_ACCOUNT_LABEL, label)
                    putBoolean(ARG_HIDE_ACCOUNT_TITLE, hideTitle)
                    putBoolean(ARG_HIDE_BUTTON_ROW, hideButtonRow)
                }
            }
    }

    /** 多账号：当前持仓所属账户（main=量化持仓主账户；其余为其他券商/账号 ID1/ID2…） */
    override var accountId: String = "main"
    private var accountLabel: String = "量化持仓"
    /** 最近一次保存是否命中「同票合并加仓」（用于提示文案） */
    private var _lastMerged: Boolean = false
    private var hideTitle: Boolean = false
    /** 账户详情模式：隐藏选股工作台的按钮行（建仓/Pipeline/持仓/报告） */
    private var hideButtonRow: Boolean = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        accountId = arguments?.getString(ARG_ACCOUNT_ID) ?: "main"
        hideTitle = arguments?.getBoolean(ARG_HIDE_ACCOUNT_TITLE, false) ?: false
        hideButtonRow = arguments?.getBoolean(ARG_HIDE_BUTTON_ROW, false) ?: false
        accountLabel = arguments?.getString(ARG_ACCOUNT_LABEL) ?: when (accountId) {
            "main" -> "apk 精选"
            "quant_auto" -> "pc 精选"
            else -> accountId
        }
        // 2026-10-12：同步/解套闭合后刷新本持仓页（修复「点同步 PC精选 不更新」）
        lifecycleScope.launch {
            com.chin.stockanalysis.ui.CrossTabBus.holdingsChanged.collect { refreshPositions() }
        }
    }

    /** 截图选择器（用于 OCR 导入） */
    private val screenshotPicker = registerForActivityResult(
        ActivityResultContracts.GetContent()
    ) { uri ->
        uri?.let { processScreenshotOcr(it) }
    }

    /** 表格(CSV)导入选择器（任务5：批量录入持仓） */
    private val importTableLauncher = registerForActivityResult(
        ActivityResultContracts.GetContent()
    ) { uri -> uri?.let { parseAndInsertHoldingsFromCsv(it) } }

    /**
     * 任务5：从 CSV 表格批量导入真实持仓。
     * 约定列：代码,名称,数量,买入均价,买入日期(可空→最近交易日)
     * 复用 RealPositionEntity + insertAll 链路（与 OCR 入库一致）。
     */
    private fun parseAndInsertHoldingsFromCsv(uri: android.net.Uri) {
        val ctx = requireContext()
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val raw = ctx.contentResolver.openInputStream(uri)?.bufferedReader()?.readText() ?: ""
                val lines = raw.lines().map { it.trim() }.filter { it.isNotEmpty() }
                if (lines.isEmpty()) {
                    withContext(Dispatchers.Main) { Toast.makeText(ctx, "表格为空", Toast.LENGTH_SHORT).show() }
                    return@launch
                }
                // 跳过表头（首行含「代码/名称/code」等非数字列）
                val first = lines.first()
                val dataLines = if (first.contains("代码") || first.contains("名称")
                    || first.contains("code", true)) lines.drop(1) else lines
                val db = StockDatabase.getInstance(ctx)
                val baseId = db.realPositionDao().getMaxId()
                val positions = mutableListOf<RealPositionEntity>()
                var skipped = 0
                dataLines.forEachIndexed { i, line ->
                    val cols = line.split(",", "\t", ";").map { it.trim() }
                    if (cols.size < 3) { skipped++; return@forEachIndexed }
                    val codeRaw = cols[0]
                    val name = if (cols.size >= 2) cols[1] else ""
                    val qty = cols.getOrNull(2)?.toIntOrNull() ?: 0
                    val price = cols.getOrNull(3)?.toDoubleOrNull() ?: 0.0
                    if (codeRaw.isEmpty() || qty <= 0 || price <= 0.0) { skipped++; return@forEachIndexed }
                    val date = cols.getOrNull(4)?.takeIf { it.matches(Regex("""\d{4}-\d{2}-\d{2}""")) } ?: TradingDayPickerView.recentTradingDay().toString()
                    positions.add(RealPositionEntity(
                        id = baseId + i + 1,
                        stockCode = toPrefixedCode(codeRaw),
                        stockName = name,
                        quantity = qty,
                        avgBuyPrice = price,
                        buyDate = date,
                        periodType = "",
                        accountId = this@RealHoldingQuantFragment.accountId
                    ))
                }
                if (positions.isNotEmpty()) db.realPositionDao().insertAll(positions)
                withContext(Dispatchers.Main) {
                    if (!isAdded) return@withContext
                    Toast.makeText(
                        ctx, "✅ 导入 ${positions.size} 只（跳过 $skipped 行）", Toast.LENGTH_SHORT
                    ).show()
                    refreshPositions()
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    Toast.makeText(ctx, "导入失败：${e.message}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    override fun getQuantType() = "RealHolding"

    override fun onFittingClick() {
        Toast.makeText(requireContext(), com.chin.stockanalysis.R.string.real_holding_no_fitting, Toast.LENGTH_SHORT).show()
    }

    override fun onBacktrackClick() {
        Toast.makeText(requireContext(), com.chin.stockanalysis.R.string.real_holding_no_backtrack, Toast.LENGTH_SHORT).show()
    }

    override fun onClearClick() {
        val items = arrayOf(
            "做T信号记录 (t_trade_records)",
            "做T推荐记录 (t_trade_recommendations)",
            "卖出评估缓存",
            "Pipeline 报告",
            "── 全部清空 ──"
        )
        AlertDialog.Builder(requireContext())
            .setTitle("🧹 清空实仓数据")
            .setItems(items) { _, which ->
                when (which) {
                    0 -> clearTTradeRecords()
                    1 -> clearTTradeRecommendations()
                    2 -> clearSellCache()
                    3 -> clearPipelineReports()
                    4 -> clearAllRealPositionData()
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun clearTTradeRecords() {
        AlertDialog.Builder(requireContext())
            .setTitle("🧹 清空做T信号记录")
            .setMessage("确定要清空所有做T执行记录吗？此操作不可撤销。")
            .setPositiveButton("确定") { _, _ ->
                viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                    try {
                        val db = StockDatabase.getInstance(requireContext())
                        db.tTradeRecordDao().deleteAll()
                        withContext(Dispatchers.Main) {
                            statusTv.text = "✅ 做T信号记录已清空"
                            Toast.makeText(requireContext(), "做T信号记录已清空", Toast.LENGTH_SHORT).show()
                        }
                    } catch (e: Exception) {
                        withContext(Dispatchers.Main) { statusTv.text = "❌ 清空失败: ${e.message?.take(40)}" }
                    }
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun clearTTradeRecommendations() {
        AlertDialog.Builder(requireContext())
            .setTitle("🧹 清空做T推荐记录")
            .setMessage("确定要清空所有做T推荐信号吗？此操作不可撤销。")
            .setPositiveButton("确定") { _, _ ->
                viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                    try {
                        val db = StockDatabase.getInstance(requireContext())
                        db.tTradeRecommendationDao().deleteAll()
                        withContext(Dispatchers.Main) {
                            statusTv.text = "✅ 做T推荐记录已清空"
                            Toast.makeText(requireContext(), "做T推荐记录已清空", Toast.LENGTH_SHORT).show()
                        }
                    } catch (e: Exception) {
                        withContext(Dispatchers.Main) { statusTv.text = "❌ 清空失败: ${e.message?.take(40)}" }
                    }
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun clearSellCache() {
        sellDecisionsCache = emptyList()
        statusTv.text = "✅ 卖出评估缓存已清空"
        Toast.makeText(requireContext(), "卖出评估缓存已清空", Toast.LENGTH_SHORT).show()
    }

    private fun clearPipelineReports() {
        AlertDialog.Builder(requireContext())
            .setTitle("🧹 清空Pipeline报告")
            .setMessage("确定要清空所有实仓Pipeline报告记录吗？")
            .setPositiveButton("确定") { _, _ ->
                viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                    try {
                        val db = StockDatabase.getInstance(requireContext())
                        val entities = db.dailyPeriodResultDao().getRecent(1000)
                        for (e in entities) {
                            try { db.dailyPeriodResultDao().deleteByDate(e.tradeDate) } catch (_: Exception) {}
                        }
                        withContext(Dispatchers.Main) {
                            statusTv.text = "✅ Pipeline报告已清空"
                            Toast.makeText(requireContext(), "Pipeline报告已清空", Toast.LENGTH_SHORT).show()
                        }
                    } catch (e: Exception) {
                        withContext(Dispatchers.Main) { statusTv.text = "❌ 清空失败: ${e.message?.take(40)}" }
                    }
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    private fun clearAllRealPositionData() {
        AlertDialog.Builder(requireContext())
            .setTitle("🧹 全部清空")
            .setMessage("确定要清空实仓所有数据吗？\n\n• 做T信号记录\n• 做T推荐记录\n• 卖出评估缓存\n• Pipeline报告\n\n此操作不可撤销！")
            .setPositiveButton("确定") { _, _ ->
                viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                    try {
                        val db = StockDatabase.getInstance(requireContext())
                        db.tTradeRecordDao().deleteAll()
                        db.tTradeRecommendationDao().deleteAll()
                        val entities = db.dailyPeriodResultDao().getRecent(1000)
                        for (e in entities) {
                            try { db.dailyPeriodResultDao().deleteByDate(e.tradeDate) } catch (_: Exception) {}
                        }
                        withContext(Dispatchers.Main) {
                            sellDecisionsCache = emptyList()
                            statusTv.text = "✅ 实仓数据已全部清空"
                            Toast.makeText(requireContext(), "实仓数据已全部清空", Toast.LENGTH_SHORT).show()
                            refreshPositions()
                        }
                    } catch (e: Exception) {
                        withContext(Dispatchers.Main) { statusTv.text = "❌ 清空失败: ${e.message?.take(40)}" }
                    }
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    override fun initEngine() {
        super.initEngine()
    }

    /** 实仓持仓菜单：增加「清空实仓数据」选项 */
    override fun showHoldingMenu() {
        // 2026-10-07：移除冗余的「💰 查看持仓详情」——其 handler 仅调用 loadPositions()，
        // 等于重新加载一遍本来就显示的持仓列表，无任何额外详情，故删除。
        val items = arrayOf(
            "✏️ 编辑持仓",
            "💰 卖出/减仓",
            "📋 查看交易记录",
            "🧹 清空持仓",
            "🧹 清空实仓数据 (做T/评估/报告)"
        )
        AlertDialog.Builder(requireContext())
            .setTitle("📦 持仓管理 — 实仓")
            .setItems(items) { _, which ->
                when (which) {
                    0 -> showEditRealPositionDialog()
                    1 -> showSellRealPositionDialog()
                    2 -> showTradeHistory()
                    3 -> confirmClearRealPositions()
                    4 -> onClearClick()
                }
            }
            .setNegativeButton("关闭", null)
            .show()
    }

    // 2026-11-01 用户口径：原「📊报告」入口（openReportForAccount → 选股工作台报告中心）
    // 已删除。账户维度报告统一走「持仓 → 账户」页工具条「报告」。

    /**
     * 2026-10-16：供「我的工作台 → 持仓」内联持仓页调用 —— 直接弹出「📦 持仓管理」菜单
     * （编辑持仓 / 卖出减仓 / 交易记录 / 清空持仓 / 清空实仓数据），
     * 使工作台内的账户编辑入口与「选股 → 持仓」页完全一致。
     */
    fun openHoldingMenu() = showHoldingMenu()

    /** 账户显示名（供工作台内联页标题展示） */
    fun accountLabel(): String = accountLabel

    /** 清空真实持仓（从 realPositionDao 删除，而非 strategyTradeOrderDao） */
    private fun confirmClearRealPositions() {
        AlertDialog.Builder(requireContext())
            .setTitle("🧹 清空 $accountLabel")
            .setMessage("确定要清空当前账号（${accountLabel}）的全部持仓记录吗？此操作不可撤销。")
            .setPositiveButton("确定") { _, _ ->
                viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                    try {
                        val db = StockDatabase.getInstance(requireContext())
                        // 2026-09-26 修复：原 getAllActive() 会清空【所有账户】，
                        // 改为只清当前账号（accountId），避免误删 ID1 等其它券商持仓。
                        val positions = db.realPositionDao().getAllActiveByAccount(accountId)
                        db.realPositionDao().deleteByAccount(accountId)
                        withContext(Dispatchers.Main) {
                            refreshPositions()
                            statusTv.text = "✅ ${accountLabel} 已清空 (${positions.size} 只)"
                            Toast.makeText(requireContext(), "${accountLabel} 已清空", Toast.LENGTH_SHORT).show()
                        }
                        // 清空属于重大持仓变更 → 自动 force 上传云端（PC 盘中守护 ≤10 分钟感知）
                        try {
                            com.chin.stockanalysis.cloud.CloudSyncManager(requireContext().applicationContext)
                                .autoSyncAfterHoldingsEdit()
                        } catch (_: Exception) {}
                    } catch (e: Exception) {
                        withContext(Dispatchers.Main) { statusTv.text = "❌ 清空失败: ${e.message?.take(40)}" }
                    }
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 覆盖基类：实仓的「清空持仓」应清空 realPositionDao */
    override fun confirmAndClearPositions() = confirmClearRealPositions()

    /** 账户级总资金汇总行（2026-10-07） */
    private var capitalTv: TextView? = null

    override fun buildUI() {
        // 2026-09-23 用户要求：与三周期用**同一套 UI API** —— 标题字号 / 日志面板 /
        // 按钮行 / 内容滚动区 全部对齐（此前实仓用 18f 标题 + createProgressRow，样式不一致）。
        if (!hideTitle) addTitleRow("📌 $accountLabel")
        // 2026-11-03 用户口径：国家队(汇金)ETF 成本卡已**搬到 ETF 页**（见 EtfHoldingsFragment.nationalTeamCard），
        // 账户/持仓页不再展示（这里原本是 2026-10-21 加的 banner）。
        // 2026-10-07：账户级总资金 / 持仓市值 / 仓位占用比 汇总行
        capitalTv = TextView(requireContext()).apply {
            textSize = 12f
            setPadding(12, 6, 12, 4)
            setTextColor(Color.parseColor("#E65100"))
            text = "💰 读取总资金中…"
        }
        rootLayout.addView(capitalTv)
        rootLayout.addView(createExecLogPanel())
        // 2026-11-01：账户详情模式不显示选股按钮行（建仓/Pipeline/持仓/报告）。
        // 买卖评估已挪到账户页工具条「清空」后面；报告看账户页「报告」按钮（按账户分类汇总）。
        if (!hideButtonRow) rootLayout.addView(createButtonRow())
        addSeparator()
        rootLayout.addView(createContentScrollArea())
        refreshPositions()
    }

    /**
     * 国家队(汇金)ETF 持仓成本参考卡：读 assets/_national_team_cost.json（PC 端
     * smalltools/_national_team_cost.py --json 生成并打包进 assets）。
     * 展示各宽基 ETF 的主仓成本 / 近期成本 / 当前净值 / 主仓盈亏%，以及各买入批次结论。
     * 读取失败（无该 asset 或解析异常）时返回 null，调用方自动跳过，不影响持仓页其余功能。
     */
    private fun buildNationalTeamBanner(ctx: android.content.Context): LinearLayout? {
        return try {
            val rawText = ctx.assets.open("_national_team_cost.json").bufferedReader().use { it.readText() }
            val j = org.json.JSONObject(rawText)
            val gen = j.optString("generated", "")
            val etfs = j.optJSONArray("etfs") ?: org.json.JSONArray()
            val summary = j.optJSONArray("index_summary") ?: org.json.JSONArray()

            val card = LinearLayout(ctx).apply {
                orientation = LinearLayout.VERTICAL
                setPadding(12, 8, 12, 8)
                setBackgroundColor(Color.parseColor("#FFF8E1"))
            }
            card.addView(TextView(ctx).apply {
                text = "🏦 国家队(汇金)ETF持仓成本参考" + if (gen.isNotBlank()) " · $gen" else ""
                textSize = 12f
                setTextColor(Color.parseColor("#E65100"))
                setPadding(0, 0, 0, 4)
            })

            // 两列网格紧凑展示各 ETF 成本/盈亏
            val grid = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL }
            val colL = LinearLayout(ctx).apply {
                orientation = LinearLayout.VERTICAL
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            }
            val colR = LinearLayout(ctx).apply {
                orientation = LinearLayout.VERTICAL
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            }
            for (i in 0 until etfs.length()) {
                val e = etfs.optJSONObject(i) ?: continue
                val name = e.optString("name", "?")
                val main = e.optDouble("main_cost", Double.NaN)
                val cur = e.optDouble("cur", Double.NaN)
                val pnl = e.optDouble("main_pnl_pct", Double.NaN)
                val mc = if (main.isNaN()) "—" else "%.3f".format(main)
                val cc = if (cur.isNaN()) "—" else "%.3f".format(cur)
                val pp = if (pnl.isNaN()) "—" else "%+.1f%%".format(pnl)
                val cell = TextView(ctx).apply {
                    text = "$name\n主仓 $mc · 现 $cc · $pp"
                    textSize = 9.5f
                    setTextColor(Color.parseColor("#5D4037"))
                    setPadding(0, 2, 0, 2)
                }
                if (i % 2 == 0) colL.addView(cell) else colR.addView(cell)
            }
            grid.addView(colL); grid.addView(colR)
            card.addView(grid)

            // 各买入批次结论行（主仓底仓 / 关税坑抄底 / 各 cohort）
            val sb = StringBuilder()
            for (i in 0 until summary.length()) {
                val s = summary.optJSONObject(i) ?: continue
                sb.append("${s.optString("label", "")}:${s.optString("verdict", "")} ")
            }
            if (sb.isNotEmpty()) {
                card.addView(TextView(ctx).apply {
                    text = "批次结论：$sb"
                    textSize = 9.5f
                    setTextColor(Color.parseColor("#8D6E63"))
                    setPadding(0, 4, 0, 0)
                })
            }
            card
        } catch (e: Exception) {
            android.util.Log.w(TAG, "国家队成本卡读取失败: ${e.message}")
            null
        }
    }

    /** 实仓的建仓按钮 → 弹出菜单：分析Pipeline / 手动添加 / 截图导入 */
    override fun onBuildClick(saveAsAiOnly: Boolean) {
        val items = arrayOf(
            getString(com.chin.stockanalysis.R.string.real_holding_pipeline),
            getString(com.chin.stockanalysis.R.string.real_holding_manual_add),
            getString(com.chin.stockanalysis.R.string.real_holding_ocr_import),
            "📋 导入表格(CSV)"
        )
        android.app.AlertDialog.Builder(requireContext())
            .setTitle(com.chin.stockanalysis.R.string.real_holding_build_title)
            .setItems(items) { _, which ->
                when (which) {
                    0 -> runRealHoldingPipeline()
                    1 -> showManualAddDialog()
                    2 -> screenshotPicker.launch("image/*")
                    3 -> importTableLauncher.launch("*/*")
                }
            }
            .show()
    }

    /** 执行实仓分析 Pipeline */
    private fun runRealHoldingPipeline() {
        // 2026-09-24 多账号：分析前锁定当前账号，RealHoldingAnalysisNode 据此只读该账号持仓
        com.chin.stockanalysis.strategy.topology.nodes.RealHoldingAnalysisNode.currentAccountId = accountId
        runDagPipeline(
            holdingPeriod = HoldingPeriod.MID,
            useCaseId = "real_holding",
            orderType = "RealHolding",
            importDays = 120,
            titlePrefix = "实仓分析"
        )
    }

    /** Pipeline 按钮 → 显示流程图弹窗 */
    override fun openPipelineEditor() {
        val html = """
            <!DOCTYPE html>
            <html><head><meta charset="utf-8">
            <style>
              * { margin:0; padding:0; box-sizing:border-box; }
              body { background:#1a1a2e; font-family:'Microsoft YaHei',sans-serif; color:#e0e0e0; padding:12px; }
              h3 { text-align:center; font-size:14px; color:#90caf9; margin-bottom:12px; }
              .dag { display:flex; flex-direction:column; gap:8px; }
              .layer { display:flex; gap:8px; align-items:center; }
              .label { font-size:9px; color:#546e7a; min-width:50px; text-align:right; padding-right:6px; }
              .nodes { display:flex; gap:6px; flex-wrap:wrap; }
              .node { padding:6px 10px; border-radius:8px; font-size:11px; font-weight:600;
                      border:1px solid #334; min-width:90px; text-align:center; }
              .arrow { text-align:center; color:#455a64; font-size:16px; line-height:1; padding:2px 0 2px 50px; }
              .n-import { background:#2e7d32; border-color:#4caf50; color:#fff; }
              .n-market { background:#1565c0; border-color:#2196f3; color:#fff; }
              .n-news { background:#e65100; border-color:#ff9800; color:#fff; }
              .n-eval { background:#6a1b9a; border-color:#9c27b0; color:#fff; }
              .n-diag { background:#ad1457; border-color:#e91e63; color:#fff; }
              .n-predict { background:#00838f; border-color:#00bcd4; color:#fff; }
              .n-ttrade { background:#c62828; border-color:#f44336; color:#fff; }
              .desc { font-size:9px; color:#78909c; margin-top:8px; line-height:1.4; padding:0 50px; }
            </style></head><body>
            <h3>实仓分析 Pipeline v4</h3>
            <div class="dag">
              <div class="layer"><div class="label">L0 数据</div><div class="nodes">
                <div class="node n-import">数据导入(120天)</div>
                <div class="node n-import" style="opacity:.6">后台暂停</div>
              </div></div>
              <div class="arrow">↓ ↓</div>
              <div class="layer"><div class="label">L1 环境</div><div class="nodes">
                <div class="node n-market">大盘K线六维分析</div>
                <div class="node n-news">新闻力度(实时)</div>
              </div></div>
              <div class="arrow">↓ ↓ &nbsp;&nbsp; ↓ ↓</div>
              <div class="layer"><div class="label">L2 诊断</div><div class="nodes">
                <div class="node n-eval">逐股K线评估</div>
                <div class="node n-diag">持仓诊断<br><span style="font-size:9px;font-weight:normal">技术·风险·资金·板块</span></div>
              </div></div>
              <div class="arrow">↓</div>
              <div class="layer"><div class="label">L3 预测</div><div class="nodes">
                <div class="node n-predict">走势预测 + 场景分析<br><span style="font-size:9px;font-weight:normal">支撑/阻力·操作计划</span></div>
              </div></div>
              <div class="arrow">↓</div>
              <div class="layer"><div class="label">L4 操作</div><div class="nodes">
                <div class="node n-ttrade">做T/反T建议</div>
              </div></div>
            </div>
            <div class="desc">
              诊断维度: 技术健康分(MA排列+动量) + 风险分(止损距离+回撤) + 资金分(量价关系) + 板块集中度<br>
              预测输出: 短期趋势(看涨/震荡/看跌) + 支撑/阻力位 + 乐观/悲观场景 + 操作计划
            </div>
            </body></html>
        """.trimIndent()

        val webView = WebView(requireContext()).apply {
            settings.javaScriptEnabled = false
            loadDataWithBaseURL(null, html, "text/html", "UTF-8", null)
        }

        AlertDialog.Builder(requireContext())
            .setTitle("📊 实仓 Pipeline 流程")
            .setView(webView)
            .setPositiveButton("关闭", null)
            .setNeutralButton("执行 Pipeline") { _, _ -> runRealHoldingPipeline() }
            .show()
    }

    /** 当前账号可见的持仓：严格按 accountId 过滤。
     *
     * 云端同步下来的历史记录 accountId 为空串 → 归入主账号(main)，否则主账号会看不到自己的票。
     *
     * 2026-09-27 修复：此前所有标签页都用 getAllActive()（**全账号**）取数，
     * 导致 ID1 / ID2 / pc精选 / apk精选 显示的都是同一份全量持仓（用户反馈"三个都变成跟ID2一样"）。
     */
    private fun positionsOfAccount(all: List<RealPositionEntity>): List<RealPositionEntity> =
        all.filter { it.accountId == accountId || (it.accountId.isBlank() && accountId == "main") }

    override fun refreshPositions() {
        android.util.Log.i(TAG, "🔄 refreshPositions START, isAdded=$isAdded")
        if (!isAdded) {
            android.util.Log.w(TAG, "⚠️ refreshPositions ABORT: fragment not added")
            return
        }
        val ctx = requireContext().applicationContext
        viewLifecycleOwner.lifecycleScope.launch {
            // ── ① 秒开（2026-09-26 用户反馈「打开 App 持仓信息要很久才显示」）──
            //    本页原来必须等「哈希(含实时行情请求) → 完整渲染(再一次行情请求)」串行跑完才上屏，
            //    首屏被两次网络请求阻塞。这里先在容器为空时用**本地数据**渲染一版立刻上屏，
            //    随后下面的正式流程再取实时价覆盖。
            val firstPaint = positionContainer.childCount == 0
            if (firstPaint) {
                val quick = withContext(Dispatchers.Default) {
                    buildRealHoldingReport(ctx, skipRealtime = true)
                }
                if (isAdded && positionContainer.childCount == 0) {
                    positionContainer.addView(quick)
                    android.util.Log.i(TAG, "⚡ 秒开：本地数据先上屏（不等实时行情）")
                }
            }

            // ── ② 数据哈希比对：未变化则跳过重新渲染 ──
            val dataHash = withContext(Dispatchers.IO) {
                computeRealHoldingHash(ctx)
            }
            if (dataHash == lastRefreshHash && !firstPaint) {
                android.util.Log.d(TAG, "⏭️ refreshPositions: 数据未变化，跳过重新渲染 (hash=$dataHash)")
                return@launch
            }
            lastRefreshHash = dataHash
            android.util.Log.d(TAG, "🔄 refreshPositions: 数据已变化，重新渲染 (hash=$dataHash)")

            android.util.Log.i(TAG, "🔄 refreshPositions: building report on Default dispatcher...")
            val report = withContext(Dispatchers.Default) {
                buildRealHoldingReport(ctx)
            }
            android.util.Log.i(TAG, "🔄 refreshPositions: report built, childCount=${report.childCount}, switching to Main")

            withContext(Dispatchers.Main) {
                if (!isAdded) {
                    android.util.Log.w(TAG, "⚠️ refreshPositions: fragment detached before UI update, abort")
                    return@withContext
                }
                android.util.Log.i(TAG, "🔄 refreshPositions: positionContainer BEFORE update, childCount=${positionContainer.childCount}")
                positionContainer.removeAllViews()
                positionContainer.addView(report)
                updateCapitalSummary(ctx)
                android.util.Log.i(TAG, "🔄 refreshPositions: positionContainer AFTER update, childCount=${positionContainer.childCount}")
                // 渲染完成后自动检测做T机会
                checkRealPositionTSignals()
                // 自愈：老持仓若日K不足，补拉一次（技术指标表/做T需要），避免只有 OCR 新建的才补
                maybeBackfillMissingSnapshots()
                // PC 自动量化持仓 → 本机 real_positions(quant_auto) 云同步（auto_trader 测试仓，独立于实仓镜像）
                syncQuantHoldingsFromCloud(ctx)
                android.util.Log.i(TAG, "🔄 refreshPositions DONE")
            }
        }
    }

    /** 账户级总资金汇总（2026-10-08 动态）：总资金(动态净值) / 基准 / 持仓市值 / 仓位占用比 */
    private fun updateCapitalSummary(ctx: android.content.Context) {
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            val info = accountCapitalInfo(ctx, accountId)
            withContext(Dispatchers.Main) {
                if (!isAdded) return@withContext
                val tv = capitalTv ?: return@withContext
                if (info.baseline <= 0) {
                    tv.text = "💰 总资金未设置（长按顶部账号标签设置）｜ 持仓市值 ¥${"%,.0f".format(info.marketValue)}"
                } else {
                    val ratio = info.marketValue / info.capital * 100
                    tv.text = "💰 总资金(动态) ¥${"%,.0f".format(info.capital)} ｜ 基准 ¥${"%,.0f".format(info.baseline)} ｜ 持仓市值 ¥${"%,.0f".format(info.marketValue)} ｜ 仓位占用 ${"%.1f".format(ratio)}%"
                }
            }
        }
    }

    /** 仅刷新顶部「总资金/持仓市值/仓位占用比」汇总行（切页/改总资金后调用，避免整表重建） */
    fun refreshCapitalSummary(ctx: android.content.Context) = updateCapitalSummary(ctx)

    /**
     * 计算实仓数据哈希（orders + realPositions + picks + 实时行情）。
     *
     * 2026-09-11 修复：哈希必须包含实时价。此前只含持仓结构（id/code），
     * 于是持仓不变时点 🔄 或切回本页都会命中「数据未变化，跳过重新渲染」，
     * 现价/盈亏永远停在首次渲染那一刻（用户反馈「实仓没有实时更新价格」）。
     * 把现价按 0.0001 精度并入哈希后：价动则重渲染，确实没变才跳过。
     */
    private suspend fun computeRealHoldingHash(ctx: android.content.Context): Int {
        val db = StockDatabase.getInstance(ctx)
        val orders = withContext(Dispatchers.IO) {
            db.strategyTradeOrderDao().getRecent(500)
        }.filter { it.status == "BUYING" || it.status == "PENDING" || it.status == "HOLDING" }
        val realPositions = withContext(Dispatchers.IO) {
            // 2026-09-27：改为按当前账号过滤（空 accountId 归主账号，见 positionsOfAccount）。
            // 原 getAllActive() 取全账号 → 每个标签页都显示同一份数据。
            positionsOfAccount(db.realPositionDao().getAllActive())
        }
        val pickDate = TradingDayPickerView.recentTradingDay(browsingDate).format(DATE_FMT)
        // 2026-09-24 多账号：选股（Pipeline 结果）仅主账户「量化持仓」展示；子账号靠 PC 推送
        val picks = withContext(Dispatchers.IO) {
            if (accountId == "main") db.userWatchlistDao().getBySourceAndDate("RealHolding", pickDate)
            else emptyList()
        }
        var h = 17
        // 2026-09-26：把 quantity / isActive 纳入哈希 —— 否则「加仓 / 清仓」后结构哈希不变，
        // 会命中「数据未变化，跳过重新渲染」（用户看到「点了清仓，股票没有立即消失」）。
        for (o in orders) {
            h = h * 31 + o.id.hashCode(); h = h * 31 + (o.stockCode ?: "").hashCode()
            h = h * 31 + o.quantity
        }
        for (rp in realPositions) {
            h = h * 31 + rp.id.hashCode(); h = h * 31 + (rp.stockCode ?: "").hashCode()
            h = h * 31 + rp.quantity
            h = h * 31 + (if (rp.isActive) 1 else 0)
        }
        for (p in picks) { h = h * 31 + (p.stockCode ?: "").hashCode(); h = h * 31 + (p.addedDate ?: "").hashCode() }

        // 实时价并入哈希（统一「带前缀」口径；getRealtime 返回的 key 也是带前缀）。
        // 2026-09-12 修复：此前这里去掉前缀 → rtMap[bare] 永远取不到价 → 实时价恒为 0
        // → 哈希不随价格变化 → 打开/切页时命中「数据未变化」短路，实仓价格/盈亏不再刷新。
        val codes = (realPositions.map { it.stockCode } + orders.map { it.stockCode ?: "" })
            .map { toPrefixedCode(it) }
            .filter { it.isNotBlank() }
            .distinct()
        if (codes.isNotEmpty()) {
            try {
                val rtMap = withContext(Dispatchers.IO) {
                    com.chin.stockanalysis.stock.data.StockDataSourceFactory
                        .createDefaultRepository(ctx)
                        .getRealtime(codes)
                }
                for (c in codes) {
                    val price = rtMap[c]?.price ?: 0.0
                    h = h * 31 + c.hashCode()
                    h = h * 31 + (price * 10000).toInt()
                }
            } catch (e: Exception) {
                android.util.Log.w(TAG, "refreshPositions 哈希取实时价失败，退化为结构哈希: ${e.message}")
            }
        }
        return h
    }

    /** 已尝试补拉的代码（每代码每会话只尝试一次，避免渲染→补拉→刷新 的循环） */
    private val backfillAttempted = mutableSetOf<String>()

    /** 最近一次 OCR 识别的原始文字（确认框「查看原文」核对用） */
    private var lastOcrRawText: String = ""

    /**
     * 自愈：找出日K不足 30 根的老持仓并补拉一次。
     * OCR 新建的持仓已在导入路径补拉；这里是给「以前手工/历史遗留、当时没补上」的持仓兜底，
     * 否则实仓「技术指标」表会因缺K线整表空白。
     */
    private fun maybeBackfillMissingSnapshots() {
        if (!isAdded) return
        val ctx = requireContext().applicationContext
        lifecycleScope.launch(Dispatchers.IO) {
            val db = try { StockDatabase.getInstance(ctx) } catch (_: Exception) { return@launch }
            val positions = try { db.realPositionDao().getAllActive() } catch (_: Exception) { return@launch }
            val todo = positions
                .map { toPrefixedCode(it.stockCode) to it.stockName }
                .distinctBy { it.first }
                .filter { (code, _) ->
                    if (!backfillAttempted.add(code)) return@filter false
                    // daily_snapshot 以「带前缀」code 存储，此处必须同口径，否则恒判定「K线不足」
                    try { db.dailySnapshotDao().getByCode(code, 30).size < 30 } catch (_: Exception) { false }
                }
            if (todo.isEmpty()) return@launch
            android.util.Log.i(TAG, "实仓自愈：${todo.size} 只持仓日K不足30根，补拉中")
            withContext(Dispatchers.Main) { backfillRealPositionDaily(todo) }
        }
    }

    /**
     * 2026-09-11 修复：持仓建仓后补齐日K快照（技术指标表/做T均依赖）。
     *
     * 技术指标表（PickTechTable.buildRow）要求日K ≥30 根，OCR 识别 / 手工新增的持仓
     * 往往不在系统扫描池内、没有历史快照 → 该行返回 null → 整张「技术指标」表空白
     * （用户反馈「实仓没有技术假设表格」）。这里对快照不足的代码补拉 60 日，补完再刷新。
     */
    /**
     * 量化持仓云同步：PC 自动买卖仓库（auto_trader）经 COS 下发，并入本机 real_positions(main)。
     * 静默后台执行：云未配置/失败仅 Log，不打扰 UI。
     */
    private fun syncQuantHoldingsFromCloud(ctx: android.content.Context) {
        val mgr = com.chin.stockanalysis.cloud.CloudSyncManager(ctx)
        val cfg = mgr.loadConfig()
        if (!mgr.isConfigured(cfg)) return
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                mgr.downloadQuantHoldings(cfg) { }
            } catch (e: Exception) {
                android.util.Log.w(TAG, "☁️ 量化持仓云同步异常(忽略): ${e.message}")
            }
        }
    }

    private fun backfillRealPositionDaily(list: List<Pair<String, String>>) {
        if (list.isEmpty() || !isAdded) return
        val ctx = requireContext().applicationContext
        lifecycleScope.launch(Dispatchers.IO) {
            for ((raw, name) in list.distinctBy { it.first }) {
                val code = toPrefixedCode(raw)   // daily_snapshot 用带前缀 code
                val count = try {
                    StockDatabase.getInstance(ctx).dailySnapshotDao().getByCode(code, 30).size
                } catch (_: Exception) { 0 }
                if (count < 30) {
                    android.util.Log.i(TAG, "实仓 $name($code) 日K仅 $count 根，补拉后再刷新")
                    ensureRealPositionDailyData(code, name)
                }
            }
        }
    }

    /**
     * 📊 统一技术/基本面表（2026-09-26 用户需求 #4，列口径与盘中推送 `_publish_candidates` 统一表一致）
     *
     * 完整 30 列：名称/代码/主力成本/国家队/机构股/PE静/PB/营收%/净利%/ROE%/PEG/距60日高/今日/
     * 所属ETF/做T计划区间/趋势图谱/星后形态/RSI/MACD/OBV/KDJ/BOLL/均线粘合/换手/量比/VOL/趋势/合同/市值/备注。
     *
     * 数据来源（与盘中推送同口径）：
     * - 技术列（RSI/MACD/OBV/KDJ/BOLL/均线粘合/距60日高/今日/趋势）：[PickTechTable] 由日K快照纯计算；
     * - 国家队/机构股：复用 [PickTechTable] 的 `inst`；PE静/PB/换手/今日：实时行情+实仓同步字段；
     * - 主力成本：近期主力成本（CostMetrics.recentMainCost，近15日量加权+底部倾斜，反映暴跌期当前主力=抄底资金/国家队；本地日线估算）；
     * - 量比：今量/近5日均量（本地日线快照）；VOL：实时成交量；
     * - 营收%/净利%/ROE%/PEG：EastMoney F10（[FactorDataProvider] 随行拉取，秒开模式跳过）；
     * - 所属ETF：待接 ETF 持仓映射（暂「—」）。
     */
    private suspend fun renderUnifiedHoldingSection(
        container: LinearLayout,
        realPositions: List<RealPositionEntity>,
        picks: List<com.chin.stockanalysis.stock.database.UserWatchlistEntity>,
        db: StockDatabase,
        skipRealtime: Boolean = false,
        realtimeMap: Map<String, com.chin.stockanalysis.stock.StockRealtime> = emptyMap()
    ) {
        val ctx = requireContext()
        // 2026-10-24 修复：持仓/入选票渲染前补拉过期日K（光迅科技等此前不在守护刷新集，
        // 120根快照冻结在陈旧日→主力成本/量比算死在旧值）。与做T页/解套页同口径调用 SnapshotRefresher。
        try {
            val codes = (realPositions.map { toPrefixedCode(it.stockCode) }
                    + picks.map { toPrefixedCode(it.stockCode) }).distinct()
            SnapshotRefresher.refresh(ctx, codes)
        } catch (_: Exception) { }
        TPlanCache.load(ctx)
        val seen = mutableSetOf<String>()
        val rows = mutableListOf<UnifiedRow>()
        val dcList = mutableListOf<Triple<String, String, DeadCatResult>>()   // 死猫跳诊断（每只持仓）code,name,dc
        val curMap = mutableMapOf<String, Double>()                            // 每只持仓实时价（回补点突破提醒）
        for (rp in realPositions) {
            val code = toPrefixedCode(rp.stockCode)
            if (!seen.add(code)) continue
            rows.add(UnifiedRow(code, rp.stockName, "持仓", rp))
        }
        for (pick in picks) {
            val code = toPrefixedCode(pick.stockCode)
            if (!seen.add(code)) continue
            rows.add(UnifiedRow(code, pick.stockName, "入选", null))
        }
        if (rows.isEmpty()) return

        // 2026-10-08：按推送统一表标准恢复 30 列（用户要求与盘中推送同口径，勿删列）。
        // PE静/PB/换手/市值/VOL/今日 由实时行情(realtimeMap) + 持仓同步字段填充；
        // 主力成本/营收%/净利%/PEG/所属ETF/量比 暂以「—」占位（需筹码分布/东财财报/ETF持仓映射，下一轮接云推送补齐）。
        val head = listOf(
            "名称", "代码", "主力成本", "ETF抄底", "国家队", "机构股", "PE静", "PB", "营收%", "净利%", "ROE%", "PEG",
            "距60高", "今日", "所属ETF", "做T计划区间", "趋势图谱", "星后形态", "RSI", "MACD", "OBV", "KDJ", "BOLL",
            "均线粘合", "换手", "量比", "VOL", "趋势", "合同", "市值", "死猫跳", "成本"
        )
        // 2026-11-13 用户口径：删除「备注」列（有用信息整合进股票详情页「本仓分析」）
        val w = intArrayOf(72, 60, 70, 84, 84, 84, 52, 48, 52, 52, 50, 46, 58, 58, 70, 116, 104, 76, 44, 76, 64, 84, 52, 58, 52, 48, 56, 104, 70, 70, 84, 96)

        val scroll = HorizontalScrollView(ctx).apply { isHorizontalScrollBarEnabled = true }
        val table = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        val hr = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setPadding(0, 2, 0, 4)
            setBackgroundColor(Color.parseColor("#E8EAF6"))
        }
        head.forEachIndexed { i, t -> hr.addView(mkUCell(ctx, t, w[i], "#283593", 9f, true)) }
        table.addView(hr)

        val U_UP = 0xFFFF5A5A.toInt()
        val U_DOWN = 0xFF34C759.toInt()
        val U_FLAT = 0xFF1A1A2E.toInt()
        fun colorOf(idx: Int, v: String): Int = when (idx) {
            3 -> if (v.contains("✅")) U_DOWN else U_FLAT   // ETF抄底：处低点区(✅)=绿(可抄底)
            4, 5 -> when { // 国家队 / 机构股
                v == "✔" || v.startsWith("A") || v == "机构" -> U_UP
                v.startsWith("C") -> U_DOWN
                else -> U_FLAT
            }
            9 -> v.toDoubleOrNull()?.let { if (it > 15) U_UP else U_FLAT } ?: U_FLAT   // ROE%
            12 -> if (v.startsWith("-")) U_UP else U_DOWN   // 距60高：高于高点=红(超买)，低于=绿
            18 -> v.toDoubleOrNull()?.let { if (it < 30) U_DOWN else if (it > 70) U_UP else U_FLAT } ?: U_FLAT // RSI
            19 -> if (v.contains("金叉") || v.contains("红柱")) U_UP
            else if (v.contains("死叉") || v.contains("绿柱")) U_DOWN else U_FLAT          // MACD
            21 -> { // KDJ：看 J
                val j = "J(-?\\d+)".toRegex().find(v)?.groupValues?.get(1)?.toIntOrNull()
                when { j != null && j > 100 -> U_UP; j != null && j < 0 -> U_DOWN; else -> U_FLAT }
            }
            22 -> v.removeSuffix("%").toDoubleOrNull()?.let { if (it > 100) U_UP else if (it < 0) U_DOWN else U_FLAT } ?: U_FLAT // BOLL %b
            23 -> if (v == "粘合") U_UP else U_FLAT   // 均线粘合
            27 -> if (v.contains("↑") || v.contains("上涨")) U_UP
            else if (v.contains("↓") || v.contains("下跌")) U_DOWN else U_FLAT            // 趋势
            30 -> when (v) {   // 死猫跳诊断列（删备注列后左移一位）
                "死猫跳" -> U_UP          // 红=卖出信号
                "底部" -> U_DOWN          // 绿=持有/加仓
                "观察" -> 0xFFFF8A65.toInt()
                else -> U_FLAT
            }
            else -> U_FLAT
        }

    /** 量比 = 今量 / 近5日均量（本地日线快照）。 */
    fun volumeRatio(snaps: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>): Double {
        val v = snaps.map { it.volume }
        if (v.size < 6) return 0.0
        val today = v.last()
        val base = v.takeLast(6).dropLast(1).average()
        return if (base > 0) today / base else 0.0
    }

    /** 个股「所属 ETF」：读 assets/data/_etf_holdings.json 反查基金名（口径同 TTradeNotifyCard）。 */
    fun etfNamesOf(ctx: android.content.Context, code6: String, max: Int = 3): String {
        return try {
            val j = EtfHoldingsStore.load(ctx)
            val funds = j?.optJSONArray("funds") ?: return "—"
            val st = j.optJSONObject("stocks")?.optJSONObject(code6) ?: return "—"
            val codes = st.optJSONArray("funds") ?: return "—"
            val nameOf = HashMap<String, String>()
            for (i in 0 until funds.length()) {
                val f = funds.optJSONObject(i) ?: continue
                val c = f.optString("code")
                if (c.isNotBlank()) nameOf[c] = f.optString("name")
            }
            val names = ArrayList<String>()
            for (i in 0 until codes.length()) {
                nameOf[codes.optString(i)]?.takeIf { it.isNotBlank() }?.let { names.add(it) }
            }
            when {
                names.isEmpty() -> "—"
                names.size > max -> names.take(max).joinToString(" / ") + " 等${names.size}只"
                else -> names.joinToString(" / ")
            }
        } catch (_: Exception) { "—" }
    }

        for (r in rows) {
            val tech = try { PickTechTable.buildRow(db, r.code, r.name, r.status, ctx) } catch (_: Exception) { null }
            val inst = tech?.inst ?: "—"
            val guojia = if (inst.contains("国家")) "✔" else if (inst.startsWith("A")) "机构" else "—"
            // 2026-10-08：PE静/PB/换手/市值/VOL/今日 优先取实时行情，回落到持仓同步字段
            val rt = realtimeMap[r.code]
            val pe = rt?.pe ?: (r.pos?.pe ?: 0.0)
            val pb = rt?.pb ?: (r.pos?.pb ?: 0.0)
            val turnover = rt?.turnoverRate ?: (r.pos?.turnoverRate ?: 0.0)
            val cur = rt?.price ?: (r.pos?.currentPrice ?: 0.0)
            val vol = rt?.volume ?: 0L
            val cap = if ((rt?.marketCap ?: 0.0) > 0) rt!!.marketCap
                else (r.pos?.let { p -> (if (p.currentPrice > 0) p.currentPrice else p.avgBuyPrice) * p.quantity } ?: 0.0)
            val bare = r.code.replace("sh", "", true).replace("sz", "", true).replace("bj", "", true)
            // 主力成本 = 动态口径（CostMetrics.dynamicMainCost）：按个股对应指数行情阶段切换算法——
            //   上升期跟随近期、震荡期120日筹码、下跌期近期偏下、暴跌期锚定放量低点(抄底/国家队成本)；
            // 量比 = 今量 / 近5日均量（本地日线快照）；两者均无需联网。
            val snaps = try { db.dailySnapshotDao().getByCode(r.code, 120) } catch (_: Exception) { emptyList() }   // 死猫跳/筹码成本需120根日线
            val idxRegime = try {
                val idxCode = MarketTrendGuard.indexForStock(r.code)
                val idxSnaps = db.dailySnapshotDao().getByCode(idxCode, 120)
                MarketTrendGuard.regimeOf(idxSnaps)
            } catch (_: Exception) { MarketRegime.OSCILLATION }
            val cost = CostMetrics.dynamicMainCost(snaps, idxRegime)
            val sb = com.chin.stockanalysis.strategy.topology.nodes.swingBottomSupportFor(snaps)
            val sbValue = if (sb != null && sb.slo > 0)
                "%.2f%s@%s".format(sb.slo, if (sb.inLowZone) "✅" else "",
                    snaps.maxByOrNull { it.date }?.date?.takeLast(5) ?: "") else "—"
            val vr = volumeRatio(snaps)
            val dc = detectDeadCat(snaps)
            dcList.add(Triple(r.code, r.name, dc))   // 死猫跳诊断（连跌8-9→弱反弹≤1.5%）
            curMap[r.code] = cur.toDouble()           // 实时价（回补点突破提醒）
            // 财务(ROE/营收同比/净利同比) 随行拉取（EastMoney F10，秒开模式跳过；与推送表同口径）
            val fin = if (!skipRealtime) try {
                com.chin.stockanalysis.strategy.data.FactorDataProvider().getFinanceData(r.code)
            } catch (_: Exception) { null } else null
            val rev = fin?.revenueGrowth ?: 0.0
            val net = fin?.netProfitGrowth ?: 0.0
            val roe = fin?.roe ?: 0.0
            val note = (r.pos?.notes ?: "").let {
                if (it.startsWith("SIMJSON::")) "模拟" else it.take(8)
            }
            val contract = (r.pos?.periodType ?: "").ifBlank { "—" }
            val vals = listOf(
                r.name + (if (note == "模拟") "·模拟" else ""), r.code.takeLast(6),
                if (cost > 0) "%.2f".format(cost) else "—",                  // 主力成本 = 动态口径（dynamicMainCost，按行情阶段切换）
                sbValue,                                                    // ETF抄底价（slo 支撑带下沿 + 日期；✅=当前处低点区可抄底）
                guojia, inst,
                if (pe > 0) "%.1f".format(pe) else "—",                      // PE静（实时/持仓）
                if (pb > 0) "%.2f".format(pb) else "—",                      // PB（实时/持仓）
                if (rev != 0.0) "%.1f".format(rev) else "—",                 // 营收同比%（东财F10）
                if (net != 0.0) "%.1f".format(net) else "—",                 // 净利同比%（东财F10）
                if (roe > 0) "%.1f".format(roe) else "—",                    // ROE%
                if (pe > 0 && rev > 0) "%.2f".format(pe / rev.coerceAtLeast(1.0)) else "—", // PEG = PE/营收增速
                "%.1f".format(tech?.dd60 ?: 0.0),                           // 距60高
                if (cur > 0) "%.3f".format(cur) else "%.3f".format(tech?.close ?: 0.0),  // 今日
                etfNamesOf(ctx, bare),                                    // 所属ETF（读 _etf_holdings.json 反查基金名）
                TPlanCache.rangeFor(r.code) ?: "—",                       // 今日做T计划区间（PC _t_range 推，TPlanCache 缓存，覆盖全部持仓含微利票）
                tech?.trend ?: "—",
                tech?.kline ?: "—",
                "%.0f".format(tech?.rsi6 ?: 50.0),
                tech?.macd ?: "—",
                tech?.obv ?: "—",
                tech?.kdj ?: "—",
                tech?.boll ?: "—",
                tech?.maConv ?: "—",
                if (turnover > 0) "%.2f".format(turnover) else "—",          // 换手（实时/持仓）
                if (vr > 0) "%.2f".format(vr) else "—",                      // 量比（今量/5日均量）
                if (vol > 0) "%.1f万手".format(vol / 100000.0) else "—",     // VOL（实时）
                tech?.dir ?: "—",
                contract,
                if (cap > 0) fmtCap(cap) else "—",                           // 市值（实时/持仓估算）
                dcStatus(dc),                                               // 死猫跳诊断（与个股一一对应列）
                run {
                    val trapc = CostMetrics.trappedCost(snaps, cur.toDouble())
                    "实时价 ${if (cur > 0) "%.2f".format(cur) else "—"}\n主力 ${if (cost > 0) "%.2f".format(cost) else "—"}\n套牢 ${if (trapc != null) "%.2f".format(trapc) else "—"}"
                }                                                           // 成本列：实时价/主力成本/套牢成本
            )
            val tr = LinearLayout(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                setPadding(0, 2, 0, 2)
            }
            vals.forEachIndexed { i, t -> tr.addView(mkUCell(ctx, t, w[i], "#%06X".format(0xFFFFFF and colorOf(i, t)), 8.5f, false)) }
            // 2026-11-14 用户需求：长按某只票 → 加仓 / 减仓 / 删除（不用再进编辑页）
            tr.setOnLongClickListener {
                if (r.pos != null) showHoldingActions(ctx, r)
                true
            }
            table.addView(tr)
        }
        scroll.addView(table)
        container.addView(TextView(ctx).apply {
            text = "📊 统一技术/基本面（${rows.size} 只 · 持仓+选股，与盘中推送同口径）"
            textSize = 12f; setTextColor(Color.parseColor("#283593"))
            setPadding(0, 10, 0, 4)
        })
        container.addView(scroll)
        // 🐱 死猫跳诊断（每只持仓，本地60日K线；口径同 smalltools/_streak_rebound_bt.detect）
        val dcHitCnt = dcList.count { it.third.hit }
        container.addView(TextView(ctx).apply {
            text = "🐱 死猫跳诊断（连跌8-9天→弱反弹≤1.5%，本地60日K线；命中 $dcHitCnt/${dcList.size}）"
            textSize = 12f; setTextColor(Color.parseColor("#FF8A65"))
            setPadding(0, 12, 0, 4)
        })
        for ((c, nm, dc) in dcList) container.addView(buildDeadCatCard(ctx, nm, dc, curMap[c] ?: 0.0))
    }

    private data class UnifiedRow(
        val code: String, val name: String, val status: String, val pos: RealPositionEntity?
    )

    // ── 持仓行长按：加仓 / 减仓 / 删除（2026-11-14 用户需求）────────────────────

    /**
     * 长按实仓行 → 三选一。等价于进「✏ 编辑持仓」再改数字，但少走三层页面。
     *
     * · 加仓：数量 + 价格 → 加权成本合并（`(旧量×旧价 + 新量×新价) / 总数量`）
     * · 减仓：扣减数量；减到 0 自动清仓（markInactive），不留 0 股僵尸行
     * · 删除：直接清仓（二次确认）
     *
     * 全部写 `real_positions`（与编辑页同一张表，页面刷新即生效）；
     * 锁定仓（is_core）照样能改 —— 锁定只约束**程序自动交易**，不约束人工操作。
     */
    private fun showHoldingActions(ctx: android.content.Context, r: UnifiedRow) {
        val pos = r.pos ?: return
        val bare = r.code.takeLast(6)
        val title = "%s %s ｜ %d股 成本%.3f".format(r.name, bare, pos.quantity, pos.avgBuyPrice)
        val items = arrayOf("➕ 加仓", "➖ 减仓", "🗑 删除（清仓）")
        AlertDialog.Builder(ctx)
            .setTitle(title)
            .setItems(items) { _, which ->
                when (which) {
                    0 -> askQtyPrice(ctx, r, pos, add = true)
                    1 -> askQtyPrice(ctx, r, pos, add = false)
                    else -> AlertDialog.Builder(ctx)
                        .setTitle("删除持仓")
                        .setMessage("把 %s %s 从持仓里清掉？\n（= 清仓，数量归 0；不是卖出委托）".format(r.name, bare))
                        .setPositiveButton("删除") { _, _ -> applyHoldingChange(ctx, r, pos, 0, 0.0, add = false) }
                        .setNegativeButton("取消", null)
                        .show()
                }
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 弹「数量 + 价格」输入框（价格默认取现价/成本，减少手输）。 */
    private fun askQtyPrice(ctx: android.content.Context, r: UnifiedRow, pos: RealPositionEntity, add: Boolean) {
        val dp = { v: Int -> (v * ctx.resources.displayMetrics.density).toInt() }
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(8), dp(16), 0)
        }
        val qtyEt = EditText(ctx).apply {
            hint = if (add) "加仓数量（股，100 的整数倍）" else "减仓数量（股，最多 ${pos.quantity}）"
            inputType = android.text.InputType.TYPE_CLASS_NUMBER
            setText(if (add) "100" else "")
        }
        val priceEt = EditText(ctx).apply {
            hint = "成交价（默认现价）"
            inputType = android.text.InputType.TYPE_CLASS_NUMBER or
                android.text.InputType.TYPE_NUMBER_FLAG_DECIMAL
            val px = if (pos.currentPrice > 0) pos.currentPrice else pos.avgBuyPrice
            setText("%.3f".format(px))
        }
        box.addView(qtyEt)
        box.addView(priceEt)
        box.addView(TextView(ctx).apply {
            text = if (add) "加仓后成本按加权平均重算" else "减到 0 会自动清仓"
            textSize = 10f
            setTextColor(android.graphics.Color.parseColor("#90A4AE"))
            setPadding(0, dp(4), 0, 0)
        })
        AlertDialog.Builder(ctx)
            .setTitle((if (add) "加仓 " else "减仓 ") + r.name + " " + r.code.takeLast(6))
            .setView(box)
            .setPositiveButton("确定") { _, _ ->
                val q = qtyEt.text.toString().trim().toIntOrNull() ?: 0
                val px = priceEt.text.toString().trim().toDoubleOrNull() ?: 0.0
                if (q <= 0) {
                    Toast.makeText(ctx, "数量要大于 0", Toast.LENGTH_SHORT).show()
                    return@setPositiveButton
                }
                if (!add && q > pos.quantity) {
                    Toast.makeText(ctx, "最多减 ${pos.quantity} 股", Toast.LENGTH_SHORT).show()
                    return@setPositiveButton
                }
                applyHoldingChange(ctx, r, pos, q, px, add)
            }
            .setNegativeButton("取消", null)
            .show()
    }

    /** 真正落库 + 刷新页面。 */
    private fun applyHoldingChange(
        ctx: android.content.Context, r: UnifiedRow, pos: RealPositionEntity,
        qty: Int, price: Double, add: Boolean
    ) {
        val db = StockDatabase.getInstance(ctx)
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                if (add) {
                    val px = if (price > 0) price else pos.avgBuyPrice
                    val nq = pos.quantity + qty
                    val na = if (nq > 0) (pos.quantity * pos.avgBuyPrice + qty * px) / nq else px
                    db.realPositionDao().updatePosition(
                        pos.id, nq, na, pos.stockName, pos.sector, pos.notes, pos.isCore
                    )
                } else {
                    val nq = pos.quantity - qty
                    if (nq <= 0) {
                        db.realPositionDao().markInactive(pos.id)
                    } else {
                        db.realPositionDao().updatePosition(
                            pos.id, nq, pos.avgBuyPrice, pos.stockName, pos.sector, pos.notes, pos.isCore
                        )
                    }
                }
                withContext(Dispatchers.Main) {
                    Toast.makeText(
                        ctx,
                        if (add) "已加仓 %d 股".format(qty) else "已减仓 %d 股".format(qty),
                        Toast.LENGTH_SHORT
                    ).show()
                    refreshPositions()   // 持仓表 / 概览 / 纪律卡片一起刷新
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    Toast.makeText(ctx, "保存失败: ${e.message}", Toast.LENGTH_LONG).show()
                }
            }
        }
    }

    // ── 死猫跳诊断（连跌8-9天→弱反弹≤1.5%，本地60日K线；口径同 smalltools/_streak_rebound_bt.detect）──
    private data class DeadCatResult(
        val hit: Boolean,
        val streakDays: Int,
        val reboundDate: String?,
        val reboundGainPct: Double,
        val sellPrice: Double,
        val priorLow: Double,
        val priorLowDate: String?,
        val streakStart: String?,
        val newLow20: Boolean,        // 反弹后是否曾跌破"连跌段最低收盘"(前低)
        val isBottom: Boolean,        // 前低未破且距弱反弹≥20日 = 底部反转(持有/加仓)
        val daysSinceRebound: Int,    // 距弱反弹日的交易日数
        val verdict: String
    )

    private fun detectDeadCat(snaps: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>): DeadCatResult {
        val bars = snaps.sortedBy { it.date }
        if (bars.size < 40) return DeadCatResult(false, 0, null, 0.0, 0.0, 0.0, null, null, false, false, 0, "样本不足(<40)")
        val n = bars.size
        val vol = { i: Int -> bars[i].volume.toDouble() }
        var best: DeadCatResult? = null
        var i = 9
        while (i < n) {
            // 连跌9天（i-8..i）
            val caseB = (0..8).all { j -> bars[i - j].close < bars[i - j - 1].close }
            val avgVol = if (i >= 20) (i - 20 until i).sumOf { vol(it) } / 20.0 else 0.0
            // 连跌8天 + 缩量
            val caseA = !caseB && (0 until 8).all { j -> bars[i - j].close < bars[i - j - 1].close }
                    && avgVol > 0 && vol(i) < 0.7 * avgVol
            if (!caseA && !caseB) { i++; continue }
            // 向后找第一根阳线（反弹）
            var rebI: Int? = null
            for (j in (i + 1) until minOf(i + 1 + 10, n)) {
                if (bars[j].close > bars[j - 1].close) { rebI = j; break }
            }
            if (rebI == null) { i++; continue }
            val rebGain = (bars[rebI].close - bars[rebI - 1].close) / bars[rebI - 1].close
            if (!(rebGain > 0 && rebGain <= 0.015)) { i = rebI; continue }   // 仅弱反弹(≤1.5%)
            // 连跌段最低收盘 = 回补参考价 / 买入参考点
            val loRange = maxOf(0, i - 9)..i
            val priorLow = loRange.minOf { bars[it].close }
            val priorLowDate = bars[loRange.first { bars[it].close == priorLow }].date
            val streakStart = bars[maxOf(0, i - 9)].date
            val base = bars[rebI].close
            // 反弹后是否曾跌破"连跌段最低收盘"(前低)：跌破=下跌中继；未破=疑似/确认底部
            val after = (rebI + 1 until n)
            val brokeLow = after.any { bars[it].close < priorLow }
            val daysSince = n - 1 - rebI
            val verdict = when {
                brokeLow -> "下跌中继·弱反弹=减仓/做T卖出"
                daysSince >= 20 -> "底部反转·前低未破=持有/加仓信号"
                else -> "弱反弹后前低未破·观察(疑似底部)"
            }
            best = DeadCatResult(
                hit = true, streakDays = if (caseB) 9 else 8,
                reboundDate = bars[rebI].date, reboundGainPct = rebGain * 100,
                sellPrice = base, priorLow = priorLow, priorLowDate = priorLowDate,
                streakStart = streakStart, newLow20 = brokeLow,
                isBottom = !brokeLow && daysSince >= 20, daysSinceRebound = daysSince,
                verdict = verdict
            )
            i = rebI
        }
        return best ?: DeadCatResult(false, 0, null, 0.0, 0.0, 0.0, null, null, false, false, 0, "未命中(近60日无连跌8-9+弱反弹)")
    }

    /** 死猫跳诊断 → 账户表「死猫跳」列短状态（与个股一一对应）。 */
    private fun dcStatus(dc: DeadCatResult): String = when {
        !dc.hit -> "—"
        dc.isBottom -> "底部"
        dc.newLow20 -> "死猫跳"
        else -> "观察"
    }

    /** 回补点接实时价：破前低=突破提醒，否则显示距前低百分比。 */
    private fun rebuyLine(priorLow: Double, curPx: Double, brokeLabel: String, pendingLabel: String): String =
        if (curPx <= priorLow) brokeLabel else pendingLabel

    private fun buildDeadCatCard(ctx: android.content.Context, name: String, dc: DeadCatResult, curPx: Double): LinearLayout {
        val isObs = dc.hit && !dc.newLow20 && !dc.isBottom   // 弱反弹但前低暂未破、时间不足
        val card = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(12, 8, 12, 8)
            setBackgroundColor(when {
                dc.isBottom -> 0xFF10261A.toInt()      // 底部：深绿
                dc.hit -> 0xFF33231E.toInt()           // 死猫跳：红褐
                else -> 0xFF161B22.toInt()             // 未命中：灰
            })
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { setMargins(0, 6, 0, 6) }
        }
        val title = (when {
            dc.isBottom -> "🟢 底部反转 · $name"
            dc.hit -> "🐱 死猫跳命中 · $name"
            else -> "🐱 死猫跳诊断 · $name：未命中"
        }) + if (curPx > 0) " · 实时价 ${"%.2f".format(curPx)}" else " · 实时价缺失"
        card.addView(TextView(ctx).apply {
            text = title
            textSize = 12f
            setTextColor(when {
                dc.isBottom -> 0xFF34C759.toInt()
                dc.hit -> 0xFFFF8A65.toInt()
                else -> 0xFF8A8F98.toInt()
            })
            setTypeface(null, android.graphics.Typeface.BOLD)
            setPadding(0, 0, 0, 4)
        })
        if (dc.hit) {
            val b = StringBuilder()
            when {
                dc.isBottom -> {
                    b.append("连跌${dc.streakDays}天 → 弱反弹 ${dc.reboundDate} +${"%.2f".format(dc.reboundGainPct)}%\n")
                    b.append("前低 ${dc.priorLowDate} ${"%.2f".format(dc.priorLow)} 至今未破（已${dc.daysSinceRebound}日）\n")
                    b.append("结论: ${dc.verdict}（历史同类20日 +20.8% / 胜率100%，非死猫跳）\n")
                    b.append("操作: 持有或逢调仓低吸，勿在弱反弹日割肉")
                }
                isObs -> {
                    b.append("连跌${dc.streakDays}天 → 弱反弹 ${dc.reboundDate} +${"%.2f".format(dc.reboundGainPct)}%（前低暂未破，已${dc.daysSinceRebound}日）\n")
                    b.append("结论: ${dc.verdict} —— 若20日内不破前低 ${"%.2f".format(dc.priorLow)} 则转为底部信号\n")
                    b.append("操作: 暂持观察，破前低则减仓/做T卖出\n")
                    if (curPx > 0) b.append(rebuyLine(dc.priorLow, curPx,
                        "🔔 已破前低 → 转下跌中继，减仓/做T卖出",
                        "现价 ${"%.2f".format(curPx)}，前低未破（距回补 ${"%.2f".format((curPx - dc.priorLow) / dc.priorLow * 100)}%）"))
                }
                else -> {
                    b.append("连跌${dc.streakDays}天 → 弱反弹 ${dc.reboundDate} +${"%.2f".format(dc.reboundGainPct)}% ＝ 减仓/做T卖出信号\n")
                    b.append("买入参考: 连跌起点 ${dc.streakStart} / 前低 ${dc.priorLowDate} ${"%.2f".format(dc.priorLow)}\n")
                    b.append("卖出点: 弱反弹日 ${dc.reboundDate} 收盘 ${"%.2f".format(dc.sellPrice)}\n")
                    b.append("回补点: 破前低 ${"%.2f".format(dc.priorLow)}（历史90%概率20日内破 → 卖出后等此处回补）\n")
                    b.append("结论: ${dc.verdict}\n")
                    if (curPx > 0) b.append(rebuyLine(dc.priorLow, curPx,
                        "🔔 已破前低 → 回补点已到（现价 ${"%.2f".format(curPx)} ≤ 前低 ${"%.2f".format(dc.priorLow)}），可买回/加仓",
                        "回补进度: 现价 ${"%.2f".format(curPx)}，距前低还差 ${"%.2f".format((curPx - dc.priorLow) / dc.priorLow * 100)}%"))
                }
            }
            card.addView(TextView(ctx).apply {
                text = b.toString(); textSize = 11.5f
                setTextColor(if (dc.isBottom) 0xFFB9F6CA.toInt() else 0xFFE6EDF3.toInt())
                setPadding(0, 2, 0, 2)
            })
        } else {
            card.addView(TextView(ctx).apply {
                text = if (curPx > 0) "实时价 ${"%.2f".format(curPx)} · 当前未命中死猫跳，回补点跟踪待命中后启用"
                      else "（无实时价，回补点跟踪不可用）"
                textSize = 11f
                setTextColor(0xFF8A8F98.toInt())
                setPadding(0, 2, 0, 2)
            })
        }
        return card
    }

    /** 市值格式化：元 → 亿/万 */
    private fun fmtCap(v: Double): String = when {
        v >= 1e8 -> "%.1f亿".format(v / 1e8)
        v >= 1e4 -> "%.0f万".format(v / 1e4)
        else -> "%.0f".format(v)
    }

    private fun mkUCell(ctx: android.content.Context, text: String, w: Int, color: String, size: Float, bold: Boolean): TextView {
        return TextView(ctx).apply {
            this.text = text
            textSize = size
            setTextColor(Color.parseColor(color))
            if (bold) setTypeface(null, android.graphics.Typeface.BOLD)
            setPadding((3 * ctx.resources.displayMetrics.density + 0.5f).toInt(), 2, (3 * ctx.resources.displayMetrics.density + 0.5f).toInt(), 2)
            layoutParams = LinearLayout.LayoutParams(
                (w * ctx.resources.displayMetrics.density + 0.5f).toInt(), LinearLayout.LayoutParams.WRAP_CONTENT
            )
            maxLines = 1
        }
    }

    /**
     * @param skipRealtime true = **跳过实时行情请求**，只用本地 K 线/成本价渲染。
     *   2026-09-26 用于「秒开」：打开 App 时先渲染一版本地数据（毫秒级上屏），
     *   随后 refreshPositions 再取实时行情做正式渲染 —— 解决「持仓信息要很久才显示」。
     */
    /**
     * ③ APK 内联渲染：为单只持仓构建「减仓/做T建议」卡片（浅黄底，紧跟持仓表下方）。
     */
    /**
     * ③ APK 内联渲染：为单只持仓构建「减仓/做T建议」折叠块（默认收起，点标题展开）。
     * 内容含减仓结论 + 做T区间 + 机构时效（来自 PC 减仓决策推送，经 TrimAdviceCache 缓存）。
     * 无建议时调用方不会创建本块（自动隐藏）。
     */
    private suspend fun buildTrimAdviceCard(
        ctx: android.content.Context,
        name: String,
        code: String,
        advice: String
    ): LinearLayout {
        val card = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(12, 8, 12, 8)
            setBackgroundColor(0xFFFBE9C7.toInt())
            val lp = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            )
            lp.setMargins(0, 6, 0, 6)
            layoutParams = lp
        }
        val baseTitle = "📋 减仓/做T建议 · $name($code)"
        val body = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            visibility = android.view.View.GONE
        }
        body.addView(TextView(ctx).apply {
            text = advice
            textSize = 11f
            setTextColor(0xFF5D4037.toInt())
            setLineSpacing(2f, 1.0f)
        })
        val header = TextView(ctx).apply {
            text = "$baseTitle  ▸"
            textSize = 12f
            setTextColor(0xFFB26A00.toInt())
            setTypeface(null, Typeface.BOLD)
            setPadding(0, 0, 0, 4)
        }
        header.setOnClickListener {
            val expanded = body.visibility == android.view.View.VISIBLE
            body.visibility = if (expanded) android.view.View.GONE else android.view.View.VISIBLE
            header.text = if (expanded) "$baseTitle  ▸" else "$baseTitle  ▾"
        }
        // 2026-10-07：账户总资金上下文（做T/减仓 考虑总资金）
        val capInfo = accountCapitalInfo(ctx, accountId)
        val bare = code.replace(Regex("^(sh|sz|bj)"), "")
        val db = StockDatabase.getInstance(ctx)
        val thisMv = try {
            db.realPositionDao().getAllActiveByAccount(accountId.ifBlank { "main" })
                .filter { it.stockCode.replace(Regex("^(sh|sz|bj)"), "") == bare }
                .sumOf { (if (it.currentPrice > 0) it.currentPrice else it.avgBuyPrice) * it.quantity }
        } catch (_: Exception) { 0.0 }
        // 2026-10-08：做T区间回测样本数 n（近20日有效窗口，作为概率置信度）
        val btN = try {
            val snaps = db.dailySnapshotDao().getByCode(toPrefixedCode(code), 20)
            snaps.count { s -> s.high > 0 && s.low > 0 && s.close > 0 && s.high > s.low }
        } catch (_: Exception) { 0 }
        val footer = TextView(ctx).apply {
            text = capitalHintText(capInfo, thisMv, btN)
            textSize = 11f
            setTextColor(0xFF8D6E63.toInt())
            setPadding(0, 4, 0, 0)
        }
        card.addView(header)
        card.addView(footer)
        card.addView(body)
        return card
    }

    private suspend fun buildRealHoldingReport(
        ctx: android.content.Context,
        skipRealtime: Boolean = false
    ): LinearLayout {
        android.util.Log.i(TAG, "📋 buildRealHoldingReport START")
        val container = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(8, 4, 8, 4)
        }

        val db = StockDatabase.getInstance(ctx)

        // 只读取真实持仓（去重：同一 stockCode 只保留最新一笔）
        val allRealPositions = withContext(Dispatchers.IO) {
            // 2026-09-27：按当前账号取（原 getAllActive 取全账号 → 各标签页数据串成一样）
            positionsOfAccount(db.realPositionDao().getAllActive())
        }
        android.util.Log.i(TAG, "📋 buildRealHoldingReport: DB raw — allRealPositions=${allRealPositions.size}")
        if (allRealPositions.isNotEmpty()) {
            for (rp in allRealPositions) {
                android.util.Log.d(TAG, "   DB row: id=${rp.id} code=${rp.stockCode} name=${rp.stockName} qty=${rp.quantity} price=${rp.avgBuyPrice} active=${rp.isActive}")
            }
        }
        val realPositions = allRealPositions
            .groupBy { it.stockCode.replace(Regex("^(sh|sz|bj)"), "") }
            .mapValues { (_, list) -> list.maxByOrNull { it.id }!! }
            .values.toList()
            .sortedByDescending { it.id }
        android.util.Log.i(TAG, "📊 buildRealHoldingReport: realPositions=${realPositions.size} (去重前${allRealPositions.size})")

        // 读取选股（Pipeline 选出的股票存在 user_watchlist）
        val pickDate = TradingDayPickerView.recentTradingDay(browsingDate).format(DATE_FMT)
        // 2026-09-24 多账号：选股（Pipeline 结果）仅主账户「量化持仓」展示；子账号靠 PC 推送
        val picks = withContext(Dispatchers.IO) {
            if (accountId == "main") db.userWatchlistDao().getBySourceAndDate("RealHolding", pickDate)
            else emptyList()
        }

        // 2026-10-23 修复：渲染前对展示票补拉过期日K，确保「主力成本」基于最新快照而非冻结值(如170)
        val refreshCodes = (realPositions.map { toPrefixedCode(it.stockCode) } + picks.map { toPrefixedCode(it.stockCode) }).distinct()
        withContext(Dispatchers.IO) { com.chin.stockanalysis.strategy.trade.SnapshotRefresher.refresh(ctx, refreshCodes) }

        if (realPositions.isEmpty() && picks.isEmpty()) {
            android.util.Log.i(TAG, "📋 buildRealHoldingReport: all empty (realPositions/picks), showing placeholder")
            container.addView(TextView(ctx).apply {
                text = "暂无持仓记录\n\n点击「📈建仓」执行大盘分析 Pipeline\n点击「📦持仓」添加真实持仓"
                setTextColor(Color.GRAY)
                textSize = 14f
                setPadding(16, 32, 16, 32)
            })
            android.util.Log.i(TAG, "📋 buildRealHoldingReport DONE (placeholder), childCount=${container.childCount}")
            return container
        }

        // ── 将真实持仓转换为 StrategyTradeOrderEntity 格式，复用表格渲染 ──
        val orders = realPositions.map { rp ->
            // 统一「带前缀」code：priceMap / getRealtime / 做T引擎 全链路同口径。
            // 2026-09-12 修复：此前用 bareCode，导致 priceMap[order.stockCode] 取不到现价，
            // 现价/盈亏永远回落到买入成本价。
            StrategyTradeOrderEntity(
                id = rp.id,
                strategyId = "RealHolding",
                stockCode = toPrefixedCode(rp.stockCode),
                stockName = rp.stockName,
                tradeDate = rp.buyDate.ifEmpty { LocalDate.now().format(DATE_FMT) },
                buyPrice = rp.avgBuyPrice,
                buyTime = rp.buyDate.ifEmpty { LocalDate.now().format(DATE_FMT) },
                quantity = rp.quantity,
                orderType = "RealHolding",
                status = "BUYING",
                reason = "真实持仓",
                scoreAtBuy = 0
            )
        }

        // ── 获取日期列表和价格数据 ──
        val minTradeDate = orders.minByOrNull { it.tradeDate }?.tradeDate ?: browsingDate.format(DATE_FMT)
        val allDates = db.dailySnapshotDao().getAvailableDates(20)
        var dates = allDates
            .filter { it >= minTradeDate && it <= browsingDate.format(DATE_FMT) }
            .filter { dateStr ->
                try {
                    val d = java.time.LocalDate.parse(dateStr)
                    com.chin.stockanalysis.ui.TradingDayPickerView.isTradingDay(d)
                } catch (_: Exception) { false }
            }
            .sorted().takeLast(10)

        val priceMap = mutableMapOf<String, MutableMap<String, Double>>()
        for (date in dates) {
            val snaps = db.dailySnapshotDao().getByDate(date)
            for (snap in snaps) {
                priceMap.getOrPut(snap.code) { mutableMapOf() }[date] = snap.close
            }
        }

        // 实时行情补充（skipRealtime=true 时不请求，直接给空 —— 见函数注释「秒开」）
        val todayStr = browsingDate.format(DATE_FMT)
        val realtimeMap: Map<String, com.chin.stockanalysis.stock.StockRealtime> =
            if (skipRealtime) {
                emptyMap()
            } else {
                try {
                    com.chin.stockanalysis.stock.data.StockDataSourceFactory
                        .createDefaultRepository(ctx)
                        .getRealtime(orders.map { it.stockCode })
                } catch (_: Exception) {
                    emptyMap()
                }
            }
        if (realtimeMap.isNotEmpty()) {
            for ((code, rt) in realtimeMap) {
                if (rt.price > 0) {
                    priceMap.getOrPut(code) { mutableMapOf() }[todayStr] = rt.price
                }
            }
            if (todayStr !in dates) {
                dates.toMutableList().also {
                    it.add(todayStr); it.sort()
                }.let { dates = it }
            }
        }

        // ── 组合纪律卡片（个性化单票上限：核心仓/健康分 → 30%~50%）──
        if (orders.isNotEmpty()) {
            // 复用持仓诊断的健康分（0~100）作为「预期好」的代理，免于重复实现评分逻辑
            val disciplineHealthMap = withContext(Dispatchers.IO) {
                realPositions.associate { pos ->
                    pos.stockCode to try {
                        com.chin.stockanalysis.strategy.topology.nodes.HoldingDiagnosticNode
                            .healthScoreFor(db, pos)
                    } catch (_: Exception) { 50 }
                }
            }
            addPortfolioDisciplineCard(
                container, ctx, orders, priceMap, dates, realPositions, disciplineHealthMap
            )
        }
        // ── 真实持仓区（统一持仓明细表，与三周期 100% 同 UI） ──
        if (orders.isNotEmpty()) {
            android.util.Log.i(TAG, "📋 buildRealHoldingReport: rendering ${orders.size} real positions as table")
            // 2026-09-26 修复（用户反馈「点 － 报未找到该实仓记录」）：
            //   ① ref 必须保留 **RealPositionEntity**，否则 ＋/× 会去写 strategy_trade_orders（错表）；
            //   ② 「－」原实现按 accountId 反查 DB —— 云端同步下来的记录 accountId 为空，
            //      当前账号是 main → 恒查不到 → 恒报「未找到该实仓记录」。改为直接用行内 ref。
            val rhRows = orders.mapIndexed { idx, o ->
                QuantFragmentBase.Companion.HoldingRow(
                    o.stockCode, o.stockName, o.tradeDate, o.buyPrice, o.quantity,
                    ref = realPositions.getOrNull(idx) ?: o
                )
            }
            val rhTable = buildHoldingTable(
                ctx = ctx,
                orders = rhRows,
                dates = dates,
                priceMap = priceMap,
                sellAction = { row ->
                    val pos = row.ref as? RealPositionEntity
                    if (pos != null) showSellRealPositionForm(pos)
                    else Toast.makeText(ctx, "该行不是实仓记录", Toast.LENGTH_SHORT).show()
                },
                clearAction = { confirmClearRealPositions() },
                refreshAction = { refreshPositions() },
                titleColor = "#1565C0",
                sectionTitle = if (hideTitle) "" else accountLabel,
                // 2026-09-26：操作列三个小圆钮（＋加仓 / －编辑卖出 / ×清仓该只）
                buyAction = { r -> showAddMorePositionDialog(r) },
                clearOneAction = { r ->
                    confirmClearOnePosition(
                        r, priceMap[r.stockCode]?.get(dates.lastOrNull() ?: "") ?: r.buyPrice
                    )
                },
                // 2026-09-27 用户需求：逐行刷新钮（↻）↔ 重新执行做T pipeline
                refreshTAction = { r ->
                    val pos = r.ref as? RealPositionEntity
                    val code = pos?.stockCode ?: r.stockCode
                    val qty = pos?.quantity ?: r.quantity
                    android.util.Log.i(TAG, "🔄 refreshTAction: 重新生成做T信号 $code x$qty")
                    viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                        try {
                            val engine = TTradeEngine(requireContext())
                            val sigs = engine.generateSignals(code, qty, "RealPosition")
                            if (sigs.isNotEmpty()) {
                                engine.saveRecommendations(sigs, "REAL")
                                // 自动执行：达到置信度阈值则自动落库本地做T台账并推送
                                for (s in sigs) {
                                    try { engine.autoExecuteIfEnabled(requireContext(), s, "RealPosition") } catch (_: Exception) {}
                                }
                            }
                            android.util.Log.i(TAG, "🔄 refreshTAction: 生成 ${sigs.size} 个做T信号")
                        } catch (e: Exception) {
                            android.util.Log.e(TAG, "🔄 refreshTAction failed: ${e.message}")
                        }
                        withContext(Dispatchers.Main) {
                            if (isAdded) refreshPositions()
                        }
                    }
                },
                onNameClick = { row ->
                    com.chin.stockanalysis.ui.StockDetailNavigator.navigateFromFragment(
                        this@RealHoldingQuantFragment, row.stockCode, row.stockName, price = row.buyPrice
                    )
                }
            )
            container.addView(rhTable)
        }

        // ── ③ APK 内联渲染：PC 减仓决策推送的逐标的建议（缓存自 RemoteControlPanel.consumePush）──
        try {
            TrimAdviceCache.load(ctx)
            for (rp in realPositions) {
                val advice = TrimAdviceCache.adviceFor(rp.stockCode)
                if (!advice.isNullOrBlank()) {
                    container.addView(buildTrimAdviceCard(ctx, rp.stockName, rp.stockCode, advice))
                }
            }
        } catch (_: Exception) {
        }

        // ── 模拟精选 5 日统计（apk精选 / pc精选 账户）──
        if (accountId == "main" || accountId == "quant_auto") {
            try {
                val statLine = SimulatedPickEngine.simStats(ctx, accountId)
                container.addView(TextView(ctx).apply {
                    text = statLine
                    textSize = 11f
                    setTextColor(Color.parseColor("#1565C0"))
                    setPadding(0, 6, 0, 4)
                })
            } catch (_: Exception) {
            }
        }

        // ── 选股区（Pipeline 选出的股票） ──
        if (picks.isNotEmpty()) {
            container.addView(TextView(ctx).apply {
                text = "🎯 实仓选股 (${picks.size} 只)"
                setTextColor(Color.parseColor("#6A1B9A"))
                textSize = 14f
                setPadding(0, 12, 0, 4)
            })
            for (pick in picks) {
                container.addView(TextView(ctx).apply {
                    text = buildString {
                        append("▸ ${pick.stockName}(${pick.stockCode}) ")
                        append("评分${pick.scoreAtAdd}")
                        if (pick.notes.isNotEmpty()) append(" — ${pick.notes}")
                    }
                    setTextColor(Color.parseColor("#4A148C"))
                    textSize = 12f
                    setPadding(16, 2, 0, 2)
                })
            }
        }

        // ── 📊 统一技术/基本面表（2026-09-26 用户需求 #4：换成盘中推送那种格式）──
        // 列：名称/代码/国家队/机构股/PE静/PB/ROE%/距60高/今日/趋势图谱/星后形态/RSI/MACD/OBV/KDJ/BOLL/均线粘合/换手/VOL/趋势/合同/市值/备注
        // 2026-10-08：移除 APK 端永远无数据源的列（主力成本/营收%/净利%/PEG/所属ETF/量比）；PE静/PB/换手/市值/VOL/今日 由实时行情填充。
        // 数据 = 当前真实持仓 + 本次 Pipeline 选股，按代码去重、持仓优先。
        renderUnifiedHoldingSection(container, realPositions, picks, db, skipRealtime, realtimeMap)

        android.util.Log.i(TAG, "📋 buildRealHoldingReport DONE, childCount=${container.childCount}")
        return container
    }

    /**
     * 真实持仓明细表已统一走基类共享 [QuantFragmentBase.buildHoldingTable]（见 [buildRealHoldingReport]），
     * 与三周期 100% 同 UI，本类不再维护重复实现。
     */

    /**
     * 按持仓天数归类周期，边界与 [HoldingPeriod.holdingDays] 保持一致：
     * SHORT=1~29天、MID=30~180天、LONG=181天以上。
     * （2026-10-10：short_term 短线已下线，1天归入 SHORT。）
     */
    private fun classifyPeriod(daysHeld: Int): HoldingPeriod {
        return when {
            daysHeld <= 29 -> HoldingPeriod.SHORT
            daysHeld <= 180 -> HoldingPeriod.MID
            else -> HoldingPeriod.LONG
        }
    }

    /**
     * 组合级风控纪律卡片（机构化一期）：与微信推送同一套阈值
     * 单票≤30%(占总持仓市值) / 前2大≤55% / 整体止损-8%。
     * 现价口径与表格一致：dates.lastDate 价（实时行情已并入 priceMap）。
     */
    /**
     * 组合纪律卡片（机构化一期升级：单票上限个性化）。
     *
     * ## 2026-10-06 改：单票上限不再拍平 30%
     * - **核心仓**（real_positions.is_core=1）：直接允许到硬上限 50%；
     * - **其余**：按持仓诊断健康分 healthScore(0~100) 线性放宽：
     *     0.30 + max(0,(hs-50)/50)*0.20，封顶 0.50。
     *   即健康分 50 维持 30%、75→40%、100→50%；差票不会被迫超过 30%。
     * - 前2大集中度(55%)与整体止损(-8%)保持原逻辑。
     * 这样「预期好 / 我看好的票」可以占比高一点，不再一刀切减到 30%。
     */
    private fun addPortfolioDisciplineCard(
        container: LinearLayout,
        ctx: android.content.Context,
        orders: List<StrategyTradeOrderEntity>,
        priceMap: Map<String, Map<String, Double>>,
        dates: List<String>,
        realPositions: List<RealPositionEntity>,
        healthMap: Map<String, Int>
    ) {
        val hardCap = 0.50
        val baseCap = 0.30
        val top2Max = 0.55
        val stopPct = -8.0
        val strip = { c: String -> c.replace(Regex("^(sh|sz|bj)"), "") }
        val coreMap = realPositions.associateBy({ strip(it.stockCode) }, { it.isCore })
        val hMap = healthMap.mapKeys { (k, _) -> strip(k) }
        // 个性化单票上限：核心仓=50%；其余按健康分 30%~50%
        val capFor: (String) -> Double = { code ->
            val bare = strip(code)
            val hs = hMap[bare] ?: 50
            val uplift = if (hs > 50) (hs - 50) / 50.0 * 0.20 else 0.0
            (baseCap + if (coreMap[bare] == true) 0.20 else uplift).coerceAtMost(hardCap)
        }
        val lastDate = dates.lastOrNull() ?: return
        val valid = orders.filter { it.quantity > 0 && it.buyPrice > 0 }
        if (valid.isEmpty()) return
        val curOf: (StrategyTradeOrderEntity) -> Double = { o ->
            priceMap[o.stockCode]?.get(lastDate) ?: o.buyPrice
        }
        val costMv = valid.sumOf { it.buyPrice * it.quantity }
        val curMv = valid.sumOf { curOf(it) * it.quantity }
        if (curMv <= 0 || costMv <= 0) return
        val pnlPct = (curMv / costMv - 1) * 100
        val ranked = valid.sortedByDescending { curOf(it) * it.quantity }
        val alerts = mutableListOf<String>()
        ranked.filter { curOf(it) * it.quantity / curMv > capFor(it.stockCode) }.take(3)
            .forEach {
                val ratio = curOf(it) * it.quantity / curMv * 100
                val cap = (capFor(it.stockCode) * 100).toInt()
                val bare = strip(it.stockCode)
                val tag = if (coreMap[bare] == true) "（核心仓）"
                else "（预期分${hMap[bare] ?: 50}）"
                alerts.add("  🔴 %s(%s) 占持仓%.0f%% 超个性化上限%d%% %s→ 建议减至≤%d%%".format(
                    it.stockName, it.stockCode.takeLast(6), ratio, cap, tag, cap))
            }
        if (valid.size >= 3) {
            val top2 = ranked.take(2).sumOf { curOf(it) * it.quantity }
            if (top2 / curMv > top2Max) {
                alerts.add("  🟠 前2大持仓占%.0f%% 超集中度上限%d%% → 建议分散至≥3只".format(
                    top2 / curMv * 100, (top2Max * 100).toInt()))
            }
        }
        if (pnlPct <= stopPct) {
            alerts.add("  🔻 组合整体浮亏%.1f%% 达整体止损%d%% → 建议降仓防守".format(
                pnlPct, (-stopPct).toInt()))
        }
        if (alerts.isEmpty()) {
            alerts.add("  ✅ 持仓%d只 整体%+.1f%% 无超限（核心仓≤%d%%/其余按预期分30~%d%%/前2≤%d%%）".format(
                valid.size, pnlPct, (hardCap * 100).toInt(), (hardCap * 100).toInt(), (top2Max * 100).toInt()))
        }
        val pnlColor = if (pnlPct >= 0) "#D32F2F" else "#2E7D32"
        container.addView(TextView(ctx).apply {
            text = "⚠️ 组合纪律  整体 %s%.1f%%".format(if (pnlPct >= 0) "+" else "", pnlPct)
            textSize = 12f
            setTypeface(null, android.graphics.Typeface.BOLD)
            setTextColor(Color.parseColor(pnlColor))
            setPadding(0, 8, 0, 2)
        })
        container.addView(TextView(ctx).apply {
            text = alerts.joinToString("\n")
            textSize = 10.5f
            setTextColor(Color.parseColor("#455A64"))
            setPadding(8, 0, 0, 2)
        })
    }

    override fun getDefaultUseCaseId(): String = "real_holding"

    // ═══════════════════════════════════════
    // 手动添加持仓
    // ═══════════════════════════════════════

    /** 显示手动添加持仓对话框 */
    private fun showManualAddDialog() {
        val ctx = requireContext()
        val scroll = ScrollView(ctx)
        val form = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(32, 16, 32, 16)
        }
        scroll.addView(form)

        // 必填项标签（红色 * 标记）
        fun fieldLabel(labelText: String, required: Boolean = true): TextView = TextView(ctx).apply {
            text = if (required) "$labelText *" else labelText
            textSize = 12f
            setPadding(0, 4, 0, 2)
            if (required) setTextColor(Color.RED) else setTextColor(Color.parseColor("#666666"))
        }

        val codeInput = EditText(ctx).apply {
            hint = "股票代码（仅数字 / sh·sz·bj 前缀，如 sh600519）"
            inputType = android.text.InputType.TYPE_CLASS_TEXT
            // 只允许代码字符：数字 + sh/sz/bj 前缀字母 + 点；中文名称会被即时过滤掉
            filters = arrayOf(android.text.InputFilter { src, _, _, _, _, _ ->
                (src ?: "").filter { it.isDigit() || it in "shszbjSHSZBJ." }
            })
            setPadding(8, 8, 8, 8)
        }
        val nameInput = EditText(ctx).apply {
            hint = "股票名称（可只填名称，自动补全代码）"
            inputType = android.text.InputType.TYPE_CLASS_TEXT
            setPadding(8, 8, 8, 8)
        }
        // 代码 ↔ 名称 单向编辑、另一项自动补全（避免误把名称填进代码框卡死）
        var suppressAutoFill = false
        val basicDao = StockDatabase.getInstance(ctx.applicationContext).stockBasicDao()
        suspend fun resolveNameByCode(raw: String): String {
            val bare = raw.replace(Regex("^(sh|sz|bj)"), "")
            if (bare.length < 4 || !bare.all { it.isDigit() }) return ""
            return basicDao.getByCode(toPrefixedCode(raw))?.name
                ?: basicDao.getByCode(raw)?.name
                ?: basicDao.getByCode("sh$bare")?.name
                ?: basicDao.getByCode("sz$bare")?.name
                ?: ""
        }
        codeInput.addTextChangedListener(object : android.text.TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, st: Int, c: Int, a: Int) {}
            override fun onTextChanged(s: CharSequence?, st: Int, b: Int, c: Int) {}
            override fun afterTextChanged(s: android.text.Editable?) {
                if (suppressAutoFill) return
                val code = s?.toString()?.trim() ?: return
                viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                    val want = resolveNameByCode(code)
                    withContext(Dispatchers.Main) {
                        if (suppressAutoFill) return@withContext
                        if (want.isNotBlank() && nameInput.text.toString().trim() != want) {
                            suppressAutoFill = true
                            nameInput.setText(want)
                            nameInput.setSelection(want.length)
                            suppressAutoFill = false
                        }
                    }
                }
            }
        })
        nameInput.addTextChangedListener(object : android.text.TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, st: Int, c: Int, a: Int) {}
            override fun onTextChanged(s: CharSequence?, st: Int, b: Int, c: Int) {}
            override fun afterTextChanged(s: android.text.Editable?) {
                if (suppressAutoFill) return
                val name = s?.toString()?.trim() ?: return
                if (name.isNotEmpty() && codeInput.text.toString().trim().isEmpty()) {
                    val code = StockEntityExtractor.resolveSync(name)
                    if (!code.isNullOrBlank()) {
                        suppressAutoFill = true
                        codeInput.setText(code)
                        codeInput.setSelection(code.length)
                        suppressAutoFill = false
                    }
                }
            }
        })
        val qtyInput = EditText(ctx).apply {
            hint = "持有数量（股）"; inputType = android.text.InputType.TYPE_CLASS_NUMBER
            setPadding(8, 8, 8, 8)
        }
        val priceInput = EditText(ctx).apply {
            hint = "买入均价（元）"; inputType = android.text.InputType.TYPE_CLASS_NUMBER or android.text.InputType.TYPE_NUMBER_FLAG_DECIMAL
            setPadding(8, 8, 8, 8)
        }
        val dateInput = EditText(ctx).apply {
            hint = "买入日期（yyyy-MM-dd）"; inputType = android.text.InputType.TYPE_CLASS_TEXT
            // 2026-09-27 用户需求：默认显示「最近的交易日」而非当天
            setText(TradingDayPickerView.recentTradingDay().toString())
            setPadding(8, 8, 8, 8)
        }
        val periodSpinner = Spinner(ctx).apply {
            adapter = ArrayAdapter(ctx, android.R.layout.simple_spinner_dropdown_item,
                listOf("未分类", "短线", "中线", "长线"))
        }

        form.addView(fieldLabel("股票代码"))
        form.addView(codeInput)
        form.addView(fieldLabel("股票名称"))
        form.addView(nameInput)
        form.addView(fieldLabel("持有数量"))
        form.addView(qtyInput)
        form.addView(fieldLabel("买入均价"))
        form.addView(priceInput)
        form.addView(fieldLabel("买入日期", required = false))
        form.addView(dateInput)
        form.addView(fieldLabel("持仓周期", required = false))
        form.addView(periodSpinner)
        val coreCheck = android.widget.CheckBox(ctx).apply {
            text = "★ 核心仓（预期好，组合纪律单票上限放宽至 50%）"
            textSize = 12f
            setTextColor(android.graphics.Color.parseColor("#B26A00"))
        }
        form.addView(coreCheck)
        form.addView(TextView(ctx).apply {
            text = "带 * 为必填项；股票代码框仅允许代码（数字 / sh·sz·bj），输中文会被过滤；只填代码或只填名称，另一项自动补全"
            textSize = 10f
            setTextColor(Color.parseColor("#999999"))
            setPadding(0, 8, 0, 0)
        })

        val dialog = android.app.AlertDialog.Builder(ctx)
            .setTitle("✏️ 手动添加持仓")
            .setView(scroll)
            .setPositiveButton("添加", null)
            .setNegativeButton("取消", null)
            .create()

        // 使用 setOnShowListener 接管「添加」按钮，校验失败时保持对话框打开
        dialog.setOnShowListener {
            dialog.getButton(android.app.AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                var code = codeInput.text.toString().trim()
                val name = nameInput.text.toString().trim()
                val qty = qtyInput.text.toString().toIntOrNull() ?: 0
                val price = priceInput.text.toString().toDoubleOrNull() ?: 0.0
                val date = dateInput.text.toString().trim()
                val periodIdx = periodSpinner.selectedItemPosition
                val period = when (periodIdx) {
                    1 -> "ShortTermQuant"; 2 -> "MidTermQuant"
                    3 -> "LongTermQuant"; else -> ""
                }
                val isCore = coreCheck.isChecked

                // 代码为空时尝试按名称自动解析
                if (code.isEmpty() && name.isNotEmpty()) {
                    code = StockEntityExtractor.resolveSync(name) ?: ""
                }

                // 必选项校验：代码/名称/数量/均价（日期、周期有默认值）
                val missing = mutableListOf<String>()
                if (code.isEmpty()) missing.add("股票代码")
                if (name.isEmpty()) missing.add("股票名称")
                if (qty <= 0) missing.add("持有数量")
                if (price <= 0.0) missing.add("买入均价")

                if (missing.isNotEmpty()) {
                    Toast.makeText(ctx, "请填写必选项: ${missing.joinToString("、")}", Toast.LENGTH_LONG).show()
                    return@setOnClickListener // 不关闭对话框，等待补齐
                }

                dialog.dismiss()
                saveRealPosition(code, name, qty, price, date, period, isCore)
            }
        }
        dialog.show()
    }

    /** 保存真实持仓到数据库 */
    private fun saveRealPosition(rawCode: String, name: String, qty: Int, price: Double, date: String, period: String, isCore: Boolean = false) {
        val ctx = requireContext().applicationContext
        // 入库即统一「带前缀」口径（daily_snapshot / getRealtime 全链路同 key），
        // 避免 DB 里混存 bare/prefixed 导致查价、查K线互相 miss（2026-09-12 修复）。
        val code = toPrefixedCode(rawCode)
        android.util.Log.i(TAG, "📥 saveRealPosition: code=$code name=$name qty=$qty price=$price date=$date period=$period")
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(ctx)
                // 2026-09-27：同账号同票**去重合并**（加仓语义）——
                // 原实现无条件 insert，同一只票加两次会产生两行独立记录（数量/成本各算各的）。
                // 现改为：数量相加，成本按成交金额加权平均。
                val bare = code.replace(Regex("^(sh|sz|bj)"), "")
                val same = db.realPositionDao().getAllActive().firstOrNull {
                    it.stockCode.replace(Regex("^(sh|sz|bj)"), "") == bare &&
                        (it.accountId == accountId || (it.accountId.isBlank() && accountId == "main"))
                }
                var merged = false
                if (same != null) {
                    val newQty = same.quantity + qty
                    val newAvg = if (newQty > 0)
                        (same.quantity * same.avgBuyPrice + qty * price) / newQty else price
                    // ★ 记录原始买入价（做T 备查）：做T引擎读 avgBuyPrice 作为成本基准，
                    //   合并后 avgBuyPrice 会变成加权均价，原始价会被覆盖 —— 故把
                    //   「加仓前成本 / 本次加仓价 / 合并后均价」追加进 notes，逐笔可追溯。
                    val fmt = { v: Double -> "%.2f".format(java.util.Locale.US, v) }
                    val addNote = "加仓${if (date.isNotBlank()) " $date" else ""} " +
                        "${qty}@${fmt(price)}（加仓前 ${same.quantity}@${fmt(same.avgBuyPrice)}" +
                        " → 合并 ${newQty}@${fmt(newAvg)}）"
                    val newNotes = if (same.notes.isBlank()) addNote else same.notes + " | " + addNote
                    db.realPositionDao().updatePosition(
                        same.id, newQty, newAvg,
                        if (name.isNotBlank()) name else same.stockName,
                        same.sector, newNotes, same.isCore
                    )
                    merged = true
                    android.util.Log.i(TAG, "📥 saveRealPosition: 合并加仓 id=${same.id} " +
                        "${same.quantity}@${same.avgBuyPrice} + $qty@$price → $newQty@$newAvg")
                } else {
                    // 分配唯一 ID：避免 REPLACE 策略下 id=0 覆盖已有记录
                    val nextId = db.realPositionDao().getMaxId() + 1
                    android.util.Log.i(TAG, "📥 saveRealPosition: nextId=$nextId, inserting...")
                    val entity = RealPositionEntity(
                        id = nextId,
                        stockCode = code, stockName = name, quantity = qty,
                        avgBuyPrice = price, buyDate = date, periodType = period,
                        accountId = this@RealHoldingQuantFragment.accountId,
                        isCore = isCore
                    )
                    db.realPositionDao().insert(entity)
                    BackupManager.scheduleBackup(this@RealHoldingQuantFragment.requireContext())
                }
                _lastMerged = merged
                android.util.Log.i(TAG, "📥 saveRealPosition: insert() returned, verifying...")
                val afterInsert = db.realPositionDao().getAllActive()
                android.util.Log.i(TAG, "📥 saveRealPosition: verify — DB now has ${afterInsert.size} active positions")
                withContext(Dispatchers.Main) {
                    if (!isAdded) {
                        android.util.Log.w(TAG, "⚠️ saveRealPosition: fragment detached, skip refresh")
                        return@withContext
                    }
                    Toast.makeText(
                        ctx,
                        if (_lastMerged) "✅ 已合并加仓 $name($code)（数量相加、成本加权平均）"
                        else "✅ 已添加 $name($code)",
                        Toast.LENGTH_SHORT
                    ).show()
                    if (qty < 100) {
                        Toast.makeText(ctx, "⚠️ 底仓不足 100 股，做T引擎可能无信号", Toast.LENGTH_SHORT).show()
                    }
                    android.util.Log.i(TAG, "✅ saveRealPosition: calling refreshPositions()")
                    refreshPositions()
                }
                // 补齐该股日K快照（做T引擎要求 daily_snapshot ≥10 天，手工添加的股票往往无历史数据），
                // 完成后再次刷新触发做T检测
                ensureRealPositionDailyData(code, name)
                // 持仓变更自动 force 上传云端（PC 盘中守护 ≤10 分钟感知；60s 节流/未配置静默跳过）
                try {
                    com.chin.stockanalysis.cloud.CloudSyncManager(ctx.applicationContext)
                        .autoSyncAfterHoldingsEdit()
                } catch (_: Exception) {}
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    Toast.makeText(ctx, "添加失败: ${e.message}", Toast.LENGTH_SHORT).show()
                }
            }
        }
    }

    // ═══════════════════════════════════════
    // 截图 OCR 识别
    // ═══════════════════════════════════════

    /** AI 解析结果：区分成功、超时、获取失败 */
    private sealed class AiParseResult {
        data class Success(val positions: List<RealPositionEntity>) : AiParseResult()
        object Timeout : AiParseResult()
        object AcquireFailed : AiParseResult()
        data class ParseError(val msg: String) : AiParseResult()
    }

    /** 处理截图 OCR：识别文字 → AI 解析持仓 → 确认添加 */
    private fun processScreenshotOcr(uri: android.net.Uri) {
        val ctx = requireContext()
        statusTv.text = "🔄 正在识别截图..."

        try {
            // 2026-09-12：原实现直接 decodeStream 原图（手机截图常 1080×2400+），
            // 既易 OOM 又拖慢识别；改为按最长边降采样到 ≤2000px 再交给 MLKit。
            val bitmap = decodeOcrBitmap(uri)
            if (bitmap == null) {
                statusTv.text = "❌ 无法读取图片"
                return
            }

            val image = InputImage.fromBitmap(bitmap, 0)
            val recognizer = TextRecognition.getClient(ChineseTextRecognizerOptions.Builder().build())

            recognizer.process(image)
                .addOnSuccessListener { visionText ->
                    try { recognizer.close() } catch (_: Exception) {}
                    if (!isAdded) return@addOnSuccessListener
                    val rawText = visionText.text
                    lastOcrRawText = rawText
                    android.util.Log.i(TAG, "OCR 原文:\n$rawText")

                    // 使用 AI 解析 OCR 文字
                    statusTv.text = "🤖 AI 正在解析持仓信息..."
                    viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                        val result = parseHoldingWithAi(rawText)

                        withContext(Dispatchers.Main) {
                            if (!isAdded) return@withContext
                            when (result) {
                                is AiParseResult.Success -> {
                                    android.util.Log.i(TAG, "AI 返回 ${result.positions.size} 只持仓")
                                    if (result.positions.isNotEmpty()) {
                                        showOcrConfirmDialog(result.positions)
                                    } else {
                                        // AI 返回空结果，尝试正则备选
                                        android.util.Log.i(TAG, "AI 返回空，尝试正则备选...")
                                        val fallback = parseHoldingFromOcr(rawText)
                                        android.util.Log.i(TAG, "正则备选结果: ${fallback.size} 只")
                                        if (fallback.isEmpty()) {
                                            statusTv.text = "⚠️ 未识别到持仓信息，请确保截图包含持仓数据"
                                            showOcrRawText(rawText)
                                        } else {
                                            showOcrConfirmDialog(fallback)
                                        }
                                    }
                                }
                                is AiParseResult.Timeout, is AiParseResult.AcquireFailed -> {
                                    // 2026-09-11 修复：AI 不可用（超时 / 无可用 provider）时先走本地正则兜底，
                                    // 避免用户只看到「AI 解析失败」而完全无法建仓。
                                    android.util.Log.i(TAG, "AI 不可用(${if (result is AiParseResult.AcquireFailed) "no-provider" else "timeout"})，尝试正则兜底...")
                                    val fallback = parseHoldingFromOcr(rawText)
                                    android.util.Log.i(TAG, "正则兜底结果: ${fallback.size} 只")
                                    if (fallback.isEmpty()) {
                                        statusTv.text = if (result is AiParseResult.AcquireFailed)
                                            "⚠️ AI 服务繁忙，请稍后重试" else "⚠️ AI 解析超时，请重试"
                                        showAiRetryDialog(rawText)
                                    } else {
                                        showOcrConfirmDialog(fallback)
                                    }
                                }
                                is AiParseResult.ParseError -> {
                                    // AI 解析失败，尝试正则备选
                                    android.util.Log.i(TAG, "AI 解析失败(${result.msg})，尝试正则备选...")
                                    val fallback = parseHoldingFromOcr(rawText)
                                    android.util.Log.i(TAG, "正则备选结果: ${fallback.size} 只")
                                    if (fallback.isEmpty()) {
                                        statusTv.text = "⚠️ 解析失败: ${result.msg}"
                                        showOcrRawText(rawText)
                                    } else {
                                        showOcrConfirmDialog(fallback)
                                    }
                                }
                            }
                        }
                    }
                }
                .addOnFailureListener { e ->
                    try { recognizer.close() } catch (_: Exception) {}
                    if (!isAdded) return@addOnFailureListener
                    statusTv.text = "❌ OCR 识别失败: ${e.message}"
                }
        } catch (e: Exception) {
            if (isAdded) statusTv.text = "❌ 图片处理失败: ${e.message}"
        }
    }

    /**
     * 解码截图并降采样（2026-09-12）：OCR 只需文字可读，超大原图既易 OOM 又拖慢识别。
     * 按最长边不超过 [maxDim] 计算 inSampleSize（2 的幂），避免整图载入内存。
     */
    private fun decodeOcrBitmap(uri: android.net.Uri, maxDim: Int = 2000): android.graphics.Bitmap? {
        return try {
            val resolver = requireContext().contentResolver
            val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            resolver.openInputStream(uri)?.use {
                BitmapFactory.decodeStream(it, null, bounds)
            }
            val w = bounds.outWidth
            val h = bounds.outHeight
            if (w <= 0 || h <= 0) return null
            var sample = 1
            while (w / sample > maxDim || h / sample > maxDim) sample *= 2
            val opts = BitmapFactory.Options().apply { inSampleSize = sample }
            resolver.openInputStream(uri)?.use {
                BitmapFactory.decodeStream(it, null, opts)
            }
        } catch (e: Exception) {
            android.util.Log.w(TAG, "decodeOcrBitmap 失败: ${e.message}")
            null
        }
    }

    /**
     * 使用 AI 从 OCR 文字中解析持仓信息。
     * AI 会理解表格结构，正确关联股票名称、代码、数量、价格等。
     */
    private suspend fun parseHoldingWithAi(ocrText: String): AiParseResult {
        val slot = com.chin.stockanalysis.ai.AiProviderPool.acquire(
            requireContext(),
            callerTag = "RealHoldingOCR",
            timeoutMs = 60_000L
        ) ?: return AiParseResult.AcquireFailed

        try {
            // 预处理 OCR 文字：去除明显的 UI 噪音
            val cleanedText = preprocessOcrText(ocrText)
            android.util.Log.i(TAG, "OCR 清理后:\n$cleanedText")

            val prompt = buildOcrPrompt(cleanedText)

            val response = withTimeoutOrNull(90_000L) {
                kotlinx.coroutines.suspendCancellableCoroutine<String> { cont ->
                    slot.provider.sendMessageStream(
                        messages = emptyList(),
                        systemPrompt = prompt,
                        onSuccess = {},
                        onComplete = { full -> cont.resumeWith(Result.success(full)) },
                        onError = { err -> cont.resumeWith(Result.failure(Exception(err))) }
                    )
                }
            }

            if (response == null) {
                android.util.Log.w(TAG, "AI 解析超时")
                return AiParseResult.Timeout
            }

            android.util.Log.i(TAG, "AI 解析结果: $response")

            // 解析 JSON 响应
            val positions = parseAiResponse(response)
            return AiParseResult.Success(positions)
        } catch (e: Exception) {
            android.util.Log.e(TAG, "AI 解析失败: ${e.message}", e)
            return AiParseResult.ParseError(e.message ?: "未知错误")
        } finally {
            com.chin.stockanalysis.ai.AiProviderPool.releaseNonBlocking(slot)
        }
    }

    /**
     * 预处理 OCR 文字：去除券商 APP 截图中的 UI 噪音
     */
    private fun preprocessOcrText(raw: String): String {
        // 需要过滤的常见 UI 元素
        val noisePatterns = listOf(
            // 导航栏
            Regex("""(?m)^\s*(上证指数|深证成指|创业板指|沪深300|上证50|中证500|中证1000)\s*[\d,.]+\s*[-+]?[\d.]+%?\s*$"""),
            Regex("""(?m)^\s*(自选|市场|发现|理财|资讯|交易|我的)\s*$"""),
            Regex("""(?m)^\s*(涨|跌|平|Q刷新|更多)\s*$"""),
            // 状态栏
            Regex("""(?m)^\s*(Wifi|4G|5G|LTE|📶|🔋|📱)\s*"""),
            // 时间格式（通常是 HH:mm）
            Regex("""(?m)^\s*\d{1,2}:\d{2}\s*$"""),
            // 纯百分比（无股票代码关联）
            Regex("""(?m)^\s*[-+]?\d+\.\d+%\s*$"""),
            // 底部导航
            Regex("""(?m)^\s*(园|资讯|涨跌)\s*$"""),
        )

        var cleaned = raw
        for (pattern in noisePatterns) {
            cleaned = pattern.replace(cleaned, "")
        }

        // 去除连续空行
        cleaned = cleaned.replace(Regex("""\n{3,}"""), "\n\n")

        // 去除每行首尾空白
        cleaned = cleaned.lines().joinToString("\n") { it.trim() }

        return cleaned
    }

    /**
     * 构建高质量的 OCR 解析 Prompt
     */
    private fun buildOcrPrompt(cleanedOcrText: String): String = buildString {
        appendLine("## 任务：从券商APP截图OCR文字中提取持仓信息")
        appendLine()
        appendLine("### 背景")
        appendLine("这是从券商APP截图中通过OCR识别出的文字。由于OCR限制，文字可能：")
        appendLine("- 原本在表格同一行的数据被拆成多行")
        appendLine("- 股票名称、代码、数量、价格分散在不同位置")
        appendLine("- 包含一些无关的UI文字（已过滤大部分）")
        appendLine()
        appendLine("### 提取规则")
        appendLine("1. **股票代码**：6位数字，如 601168、000037、300750")
        appendLine("   - 6开头 → 上海(sh)")
        appendLine("   - 0或3开头 → 深圳(sz)")
        appendLine("   - 4或8开头 → 北京(bj)")
        appendLine("2. **股票名称**：通常是2-4个中文字，与代码相邻")
        appendLine("3. **数量**：通常是100的整数倍（如100、500、1000、2400）")
        appendLine("4. **价格**：带小数点的数字（如43.07、154.78）")
        appendLine("5. **持仓周期**：如「4天1板」「3天1板」表示持仓天数和涨停次数")
        appendLine()
        appendLine("### 关联逻辑")
        appendLine("- 股票名称和代码通常相邻出现")
        appendLine("- 数量（整数）和价格（小数）通常在同一区域")
        appendLine("- 涨跌幅百分比不是价格，不要混淆")
        appendLine("- 「X天Y板」是持仓统计，不是价格")
        appendLine()
        appendLine("### OCR文字（已清理）")
        appendLine("---")
        appendLine(cleanedOcrText)
        appendLine("---")
        appendLine()
        appendLine("### 输出格式")
        appendLine("严格返回JSON数组，不要有任何其他文字：")
        appendLine("""[{"code":"601168","name":"西部矿业","quantity":1000,"price":43.07}]""")
        appendLine()
        appendLine("如果某个字段无法确定：")
        appendLine("- quantity 默认 100")
        appendLine("- price 根据上下文合理推断")
        appendLine("- name 用代码代替")
    }

    /**
     * 解析 AI 返回的 JSON 响应（可能混杂思考过程）
     */
    private fun parseAiResponse(response: String): List<RealPositionEntity> {
        val results = mutableListOf<RealPositionEntity>()

        // 策略1：尝试逐个提取 JSON 对象（处理 AI 返回多个 JSON 片段的情况）
        val objRegex = Regex("""\{\s*"code"\s*:\s*"([^"]*)"[^}]*"name"\s*:\s*"([^"]*)"[^}]*"quantity"\s*:\s*(\d+)[^}]*"price"\s*:\s*([\d.]+)[^}]*\}""")
        val objMatches = objRegex.findAll(response)
        for (match in objMatches) {
            val rawCode = match.groupValues[1]
            val name = match.groupValues[2]
            val quantity = match.groupValues[3].toIntOrNull() ?: continue
            val price = match.groupValues[4].toDoubleOrNull() ?: continue
            val codeMatch = Regex("""(\d{6})""").find(rawCode) ?: continue
            val code = codeMatch.groupValues[1]
            if (code.length != 6) continue
            val fullCode = normalizeStockCode(code)
            if (quantity > 0 && price > 0) {
                if (results.none { it.stockCode == fullCode }) {
                    results.add(RealPositionEntity(
                        stockCode = fullCode, stockName = name,
                        quantity = quantity, avgBuyPrice = price,
                        buyDate = LocalDate.now().toString()
                    ))
                }
            }
        }
        if (results.isNotEmpty()) {
            android.util.Log.i(TAG, "AI 响应解析成功（逐对象提取）: ${results.size} 只")
            return results
        }

        // 策略2：尝试提取完整 JSON 数组
        try {
            val jsonMatch = Regex("""\[[\s\S]*?]""").find(response)
            val jsonStr = jsonMatch?.value ?: response
            val jsonArray = org.json.JSONArray(jsonStr)
            for (i in 0 until jsonArray.length()) {
                val obj = jsonArray.getJSONObject(i)
                val rawCode = obj.optString("code", "")
                val name = obj.optString("name", "未知")
                val quantity = obj.optInt("quantity", 0)
                val price = obj.optDouble("price", 0.0)
                val codeMatch = Regex("""(\d{6})""").find(rawCode) ?: continue
                val code = codeMatch.groupValues[1]
                if (code.length != 6) continue
                val fullCode = normalizeStockCode(code)
                if (quantity > 0 && price > 0) {
                    if (results.none { it.stockCode == fullCode }) {
                        results.add(RealPositionEntity(
                            stockCode = fullCode, stockName = name,
                            quantity = quantity, avgBuyPrice = price,
                            buyDate = LocalDate.now().toString()
                        ))
                    }
                }
            }
            if (results.isNotEmpty()) {
                android.util.Log.i(TAG, "AI 响应解析成功（JSON数组）: ${results.size} 只")
                return results
            }
        } catch (_: Exception) { }

        android.util.Log.w(TAG, "AI 响应无法提取 JSON，将使用正则备选")
        return results
    }

    /**
     * 为股票代码添加交易所前缀
     */
    private fun normalizeStockCode(code: String): String {
        return when {
            code.startsWith("6") -> "sh$code"
            code.startsWith("0") || code.startsWith("3") -> "sz$code"
            code.startsWith("4") || code.startsWith("8") -> "bj$code"
            else -> "sh$code"
        }
    }

    /**
     * 统一为「带交易所前缀」口径（幂等）：`600519`/`sh600519` → `sh600519`。
     *
     * 2026-09-12 修复：实仓此前把代码去掉前缀（bare）后再查 `daily_snapshot` / `getRealtime`，
     * 而全库与实时接口均以带前缀为 key（`EastMoneyStockSource.normalizeBack`）。
     * 导致：① `priceMap[bare]` 永远 miss → 现价/盈亏回落到成本价；
     * ② 哈希里实时价恒为 0 → 打开/切页时命中「数据未变化」短路 → 实仓不再实时刷新；
     * ③ `PickTechTable` 取不到 K 线 → 「技术指标」表空白。
     * 三周期之所以正常，正是因为全链路用的是带前缀 code（见 `QuantFragmentBase` 的
     * `getRealtime(watchlistItems.map { it.stockCode })`）。此处对齐同一口径。
     */
    private fun toPrefixedCode(raw: String?): String {
        val s = (raw ?: "").trim().lowercase()
        if (s.isEmpty()) return ""
        if (s.startsWith("sh") || s.startsWith("sz") || s.startsWith("bj")) return s
        return normalizeStockCode(s)
    }

    /**
     * 从 OCR 文字中直接解析持仓信息（不依赖 AI）
     *
     * 券商 APP 截图 OCR 特点：
     * - 股票名称+代码可能在同一行或不同行
     * - 价格（现价区）和代码（持仓区）分散在不同区域
     * - 大盘指数价格混在中间
     *
     * 策略：
     * 1. 提取所有6位股票代码及关联名称
     * 2. 定位「交易/现价」区域，提取该区域的价格
     * 3. 按位置顺序匹配代码与价格
     */
    private fun parseHoldingFromOcr(text: String): List<RealPositionEntity> {
        val results = mutableListOf<RealPositionEntity>()

        // ── Step 1: 提取所有股票代码（按出现顺序）──
        val codeRegex = Regex("""(\d{6})""")
        val allCodes = mutableListOf<String>()
        val seenCodes = mutableSetOf<String>()
        for (m in codeRegex.findAll(text)) {
            val code = m.groupValues[1]
            if (code.length == 6
                && !code.all { it == code[0] }  // 排除 000000, 111111 等
                && !seenCodes.contains(code)
            ) {
                seenCodes.add(code)
                allCodes.add(code)
            }
        }
        if (allCodes.isEmpty()) {
            android.util.Log.w(TAG, "正则解析：未找到股票代码")
            return results
        }
        android.util.Log.i(TAG, "正则解析：找到 ${allCodes.size} 个代码: $allCodes")

        // ── Step 2: 为每个代码关联名称 ──
        val codeNameMap = mutableMapOf<String, String>()
        val lines = text.lines()
        for (line in lines) {
            val codeMatch = codeRegex.find(line) ?: continue
            val code = codeMatch.groupValues[1]
            if (code.length != 6 || code.all { it == code[0] }) continue
            if (!seenCodes.contains(code)) continue

            // 同行中查找中文名称
            val before = line.substring(0, codeMatch.range.first)
            val after = line.substring(codeMatch.range.last + 1)
            val nameBefore = Regex("""[\u4e00-\u9fa5]{2,4}""").find(before)?.value
            val nameAfter = Regex("""[\u4e00-\u9fa5]{2,4}""").find(after)?.value
            val name = (nameBefore ?: nameAfter)?.let {
                // 过滤常见噪音词
                if (it in listOf("融通", "自选", "持仓", "精选", "高评分", "金叉", "涨跌幅", "现价", "交易", "首页")) null else it
            }
            if (name != null && !codeNameMap.containsKey(code)) {
                codeNameMap[code] = name
            }
        }

        // 对于没有名称的代码，尝试在前面的行中查找
        for (i in lines.indices) {
            val codeMatch = codeRegex.find(lines[i]) ?: continue
            val code = codeMatch.groupValues[1]
            if (code.length != 6 || !seenCodes.contains(code)) continue
            if (codeNameMap.containsKey(code)) continue

            // 向上查找最近的中文名称
            for (j in (i - 1) downTo maxOf(0, i - 3)) {
                val nameMatch = Regex("""([\u4e00-\u9fa5]{2,4})""").find(lines[j])
                val name = nameMatch?.groupValues?.get(1)
                if (name != null && name !in listOf("融通", "自选", "持仓", "精选", "高评分", "金叉", "涨跌幅", "现价", "交易", "首页", "上证指数", "深证成指", "创业板指", "沪深300")) {
                    codeNameMap[code] = name
                    break
                }
            }
        }

        // ── Step 3: 定位价格区域 ──
        // 券商截图中，「交易」「现价」标记后面的数字是股票价格
        // 大盘指数价格在上方区域
        val priceSectionStart = findPriceSectionStart(lines)
        val priceSection = if (priceSectionStart >= 0) text.substring(priceSectionStart) else text
        val allPrices = Regex("""(\d+\.\d{1,2})""")
            .findAll(priceSection)
            .map { it.groupValues[1].toDouble() }
            .filter { it > 1.0 && it < 10000.0 }
            .toList()

        // 取最后 N 个价格（N = 代码数量），因为股票价格通常在文字最后
        val stockPrices = if (allPrices.size >= allCodes.size) {
            allPrices.takeLast(allCodes.size)
        } else {
            allPrices
        }
        android.util.Log.i(TAG, "正则解析：价格区域提取 ${allPrices.size} 个，取 ${stockPrices.size} 个匹配代码")

        // ── Step 4: 按位置匹配构建结果 ──
        for (i in allCodes.indices) {
            val code = allCodes[i]
            val fullCode = normalizeStockCode(code)
            val name = codeNameMap[code] ?: "未知"
            val price = stockPrices.getOrNull(i) ?: continue

            if (results.none { it.stockCode == fullCode }) {
                results.add(RealPositionEntity(
                    stockCode = fullCode,
                    stockName = name,
                    quantity = 100,  // 默认数量
                    avgBuyPrice = price,
                    buyDate = LocalDate.now().toString()
                ))
            }
        }

        android.util.Log.i(TAG, "正则解析结果: ${results.size} 只持仓")
        return results
    }

    /**
     * 定位价格区域的起始位置
     * 券商截图中，股票价格通常在「交易」「现价」「客户号」等标记之后
     */
    private fun findPriceSectionStart(lines: List<String>): Int {
        // 在行中查找价格区域标记
        val markers = listOf("客户号", "客户号", "交易", "现价", "现价")
        var charOffset = 0
        for (line in lines) {
            for (marker in markers) {
                if (line.contains(marker)) {
                    return charOffset
                }
            }
            charOffset += line.length + 1  // +1 for newline
        }

        // 如果找不到标记，尝试用大盘指数位置来估算
        // 找到最后一个指数关键词的位置，之后的文字视为价格区域
        val indexMarkers = listOf("创业极指", "创业板指", "创业板指", "沪深300", "沪深300", "中证500", "中证500")
        var lastIdxPos = -1
        charOffset = 0
        for (line in lines) {
            for (marker in indexMarkers) {
                if (line.contains(marker)) {
                    lastIdxPos = charOffset + line.length + 1
                }
            }
            charOffset += line.length + 1
        }
        return if (lastIdxPos > 0) lastIdxPos else -1
    }

    /**
     * 用网络实时行情数据增强 OCR 解析结果。
     * - 补充 PE、换手率、当前价等字段（OCR 现价经常不准，用 API 现价替换 currentPrice）
     * - 同时更新 stockName（以 API 返回的为准）
     *
     * 注意：avgBuyPrice 是**持仓成本价**，来自 OCR 截图，不能被 API 现价覆盖，
     * 否则后续统计盈亏会把成本当成现价，导致利润恒为 0。
     */
    private suspend fun enrichWithRealtimeData(positions: List<RealPositionEntity>): List<RealPositionEntity> {
        if (positions.isEmpty()) return positions
        val ctx = requireContext()
        val codes = positions.map { it.stockCode }
        android.util.Log.i(TAG, "📡 enrichWithRealtimeData: 获取 ${codes.size} 只股票实时行情: $codes")

        return try {
            val realtimeMap = withContext(Dispatchers.IO) {
                StockDataSourceFactory.createDefaultRepository(ctx).getRealtime(codes)
            }
            android.util.Log.i(TAG, "📡 enrichWithRealtimeData: 获取到 ${realtimeMap.size} 只行情")

            positions.map { p ->
                val rt = realtimeMap[p.stockCode]
                if (rt != null && rt.price > 0) {
                    android.util.Log.i(TAG, "📡 ${p.stockName}(${p.stockCode}): 成本=${p.avgBuyPrice} 现价=${rt.price}, PE=${rt.pe}, 换手率=${rt.turnoverRate}")
                    p.copy(
                        currentPrice = rt.price,
                        pe = rt.pe,
                        turnoverRate = rt.turnoverRate,
                        stockName = if (rt.name.isNotBlank()) rt.name else p.stockName
                    )
                } else {
                    android.util.Log.w(TAG, "⚠️ ${p.stockName}(${p.stockCode}): 未获取到行情，保留OCR数据")
                    p
                }
            }
        } catch (e: Exception) {
            android.util.Log.e(TAG, "❌ enrichWithRealtimeData 失败: ${e.message}", e)
            positions
        }
    }

    /** 显示 OCR 识别结果确认对话框 */
    private fun showOcrConfirmDialog(positions: List<RealPositionEntity>) {
        if (!isAdded) return
        val ctx = requireContext()
        android.util.Log.i(TAG, "📋 showOcrConfirmDialog: ${positions.size} 只待确认")
        for (p in positions) {
            android.util.Log.i(TAG, "   → ${p.stockName}(${p.stockCode}) id=${p.id} qty=${p.quantity} price=${p.avgBuyPrice} date=${p.buyDate} active=${p.isActive}")
        }

        // 先获取实时行情增强数据，再显示确认框
        statusTv.text = "📡 正在获取实时行情..."
        viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
            val enriched = enrichWithRealtimeData(positions)

            withContext(Dispatchers.Main) {
                if (!isAdded) return@withContext
                showOcrConfirmDialogInner(enriched)
            }
        }
    }

    /** 显示确认对话框（内部，数据已增强） */
    private fun showOcrConfirmDialogInner(positions: List<RealPositionEntity>) {
        val ctx = requireContext()
        android.util.Log.i(TAG, "📋 showOcrConfirmDialogInner: ${positions.size} 只（已增强）")

        val msg = buildString {
            appendLine("识别到 ${positions.size} 只持仓（已获取实时行情）：\n")
            for (p in positions) {
                appendLine("  ${p.stockName}(${p.stockCode})")
                append("    ${p.quantity}股 ¥${"%.2f".format(p.avgBuyPrice)}")
                if (p.pe > 0) append("  PE ${"%.1f".format(p.pe)}")
                if (p.turnoverRate > 0) append("  换手 ${"%.2f".format(p.turnoverRate)}%")
                appendLine()
            }
            appendLine("\n确认添加？")
        }

        android.app.AlertDialog.Builder(ctx)
            .setTitle("📷 截图识别结果")
            .setMessage(msg)
            .setPositiveButton("确认添加") { _, _ ->
                android.util.Log.i(TAG, "✅ 用户确认添加 ${positions.size} 只持仓")
                viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                    try {
                        val db = StockDatabase.getInstance(ctx)
                        // 读取现有持仓，建立 bareCode → entity 映射
                        // 2026-09-27 修复：原 getAllActive() 取【全部账号】，导致在 ID2 导入他人持股时，
                        // 若同 bareCode 已存在于 apk精选/pc精选/ID1，会命中 update 分支去
                        // updateQuantity(别的账号那一行) → 其它账号的数量/成本价被替换，且该票没进当前账号。
                        // 改为只取当前 accountId，账号之间互不影响。
                        // 2026-09-27 再修：云端同步下来的历史记录 accountId 为空字符串，
                        // 若严格按 accountId 过滤，主账号(main)导入时会看不到这些遗留记录
                        // → 走 insert 分支产生重复行。故空 accountId 视为归属主账号。
                        val existingAll = positionsOfAccount(db.realPositionDao().getAllActive())
                        android.util.Log.i(TAG, "📥 insertAll: account=$accountId existing active positions=${existingAll.size}")
                        val existingMap = existingAll
                            .groupBy { it.stockCode.replace(Regex("^(sh|sz|bj)"), "") }
                            .mapValues { (_, list) -> list.maxByOrNull { it.id }!! }

                        var updatedCount = 0
                        var insertedCount = 0
                        val newPositions = mutableListOf<RealPositionEntity>()

                        for (p in positions) {
                            val bareCode = p.stockCode.replace(Regex("^(sh|sz|bj)"), "")
                            val existing = existingMap[bareCode]
                            if (existing != null) {
                                // 已有持仓 → 直接更新数量和价格 + 行情数据
                                android.util.Log.i(TAG, "📥 updateQuantity: id=${existing.id} ${p.stockName}($bareCode) oldQty=${existing.quantity} → newQty=${p.quantity} price=${p.avgBuyPrice}")
                                db.realPositionDao().updateQuantity(
                                    existing.id, p.quantity, p.avgBuyPrice
                                )
                                if (p.currentPrice > 0 || p.pe > 0 || p.pb > 0 || p.turnoverRate > 0) {
                                    // 2026-09-22：补 p.pb（此前漏传 → 从 COS 镜像导入实仓时
                                    // PB 永远写不进去，是"实仓 PE/PB 空"的第三条链路）
                                    db.realPositionDao().updateMarketData(
                                        existing.id, p.currentPrice, p.pe, p.pb, p.turnoverRate
                                    )
                                }
                                updatedCount++
                            } else {
                                // 新持仓 → 加入待插入列表
                                android.util.Log.i(TAG, "📥 newPosition queued: ${p.stockName}($bareCode) qty=${p.quantity} price=${p.avgBuyPrice}")
                                newPositions.add(p)
                                insertedCount++
                            }
                        }

                        // 批量插入新持仓
                        if (newPositions.isNotEmpty()) {
                            val baseId = db.realPositionDao().getMaxId()
                            android.util.Log.i(TAG, "📥 insertAll: baseId=$baseId, inserting ${newPositions.size} new positions")
                            val uniquePositions = newPositions.mapIndexed { i, p ->
                                val newId = baseId + i + 1
                                android.util.Log.i(TAG, "   → insert[$i]: id=$newId ${p.stockName}(${p.stockCode}) qty=${p.quantity}")
                                p.copy(id = newId, accountId = this@RealHoldingQuantFragment.accountId)
                            }
                            db.realPositionDao().insertAll(uniquePositions)
                            android.util.Log.i(TAG, "📥 insertAll: insertAll() returned, verifying...")

                            // 验证写入是否成功（同账号口径，避免被其它账号数量干扰判断）
                            val afterInsert = db.realPositionDao().getAllActiveByAccount(accountId)
                            android.util.Log.i(TAG, "📥 insertAll: verify — account=$accountId now has ${afterInsert.size} active positions (was ${existingAll.size})")
                        }

                        android.util.Log.i(TAG, "✅ DB write complete: updated=${updatedCount}, inserted=${insertedCount}, calling refreshPositions()")

                        // 补齐日K快照（技术指标表要求 ≥30 根；OCR 新增的持仓通常没有历史快照）
                        backfillRealPositionDaily(positions.map {
                            it.stockCode.replace(Regex("^(sh|sz|bj)"), "") to it.stockName
                        })

                        withContext(Dispatchers.Main) {
                            if (!isAdded) {
                                android.util.Log.w(TAG, "⚠️ insertAll: fragment detached before UI refresh, skip")
                                return@withContext
                            }
                            val summary = buildString {
                                if (updatedCount > 0) append("更新${updatedCount}只")
                                if (updatedCount > 0 && insertedCount > 0) append("，")
                                if (insertedCount > 0) append("新增${insertedCount}只")
                                if (isEmpty()) append("无变更")
                            }
                            statusTv.text = "✅ $summary"
                            Toast.makeText(ctx, "✅ $summary", Toast.LENGTH_SHORT).show()
                            android.util.Log.i(TAG, "✅ calling refreshPositions() from insertAll callback")
                            refreshPositions()
                        }
                        // OCR 批量导入持仓 → 自动 force 上传云端（PC 盘中守护 ≤10 分钟感知）
                        try {
                            com.chin.stockanalysis.cloud.CloudSyncManager(ctx.applicationContext)
                                .autoSyncAfterHoldingsEdit()
                        } catch (_: Exception) {}
                    } catch (e: Exception) {
                        android.util.Log.e(TAG, "❌ 插入失败: ${e.message}", e)
                        withContext(Dispatchers.Main) {
                            if (!isAdded) return@withContext
                            Toast.makeText(ctx, "添加失败: ${e.message}", Toast.LENGTH_SHORT).show()
                        }
                    }
                }
            }
            .setNegativeButton("取消", null)
            .setNeutralButton("查看原文") { _, _ ->
                // 2026-09-12 修复：此前是空实现（点了没反应，用户误以为「OCR 不好用」）
                if (lastOcrRawText.isBlank()) {
                    Toast.makeText(requireContext(), "无 OCR 原文可查看", Toast.LENGTH_SHORT).show()
                } else {
                    showOcrRawText(lastOcrRawText)
                }
            }
            .show()
    }

    /** 显示 OCR 原始文字（用于调试或识别失败时） */
    private fun showOcrRawText(text: String) {
        android.app.AlertDialog.Builder(requireContext())
            .setTitle("OCR 识别原文")
            .setMessage(text.take(2000))
            .setPositiveButton("确定", null)
            .show()
    }

    /** AI 解析失败/超时时显示重试对话框 */
    private fun showAiRetryDialog(rawOcrText: String) {
        if (!isAdded) return
        val ctx = requireContext()
        android.app.AlertDialog.Builder(ctx)
            .setTitle("AI 解析未完成")
            .setMessage("AI 服务不可用（超时 / 无可用模型），本地正则也未能识别出持仓。\n\n您可以：\n• 重试：再次调用 AI 解析\n• 查看原文：查看 OCR 识别的文字，或在设置中配置 AI Key")
            .setPositiveButton("重试") { _, _ ->
                viewLifecycleOwner.lifecycleScope.launch(Dispatchers.IO) {
                    statusTv.text = "🤖 重新解析中..."
                    val result = parseHoldingWithAi(rawOcrText)
                    withContext(Dispatchers.Main) {
                        if (!isAdded) return@withContext
                        when (result) {
                            is AiParseResult.Success -> {
                                if (result.positions.isNotEmpty()) {
                                    showOcrConfirmDialog(result.positions)
                                } else {
                                    statusTv.text = "⚠️ AI 未识别到持仓"
                                    showOcrRawText(rawOcrText)
                                }
                            }
                            is AiParseResult.Timeout, is AiParseResult.AcquireFailed -> {
                                // 重试仍不可用 → 本地正则再兜底一次
                                val fallback = parseHoldingFromOcr(rawOcrText)
                                if (fallback.isNotEmpty()) {
                                    showOcrConfirmDialog(fallback)
                                } else {
                                    statusTv.text = "⚠️ 重试仍然超时，请稍后再试"
                                    Toast.makeText(ctx, "AI 服务暂时不可用，且本地未能识别，请稍后再试", Toast.LENGTH_LONG).show()
                                }
                            }
                            is AiParseResult.ParseError -> {
                                statusTv.text = "⚠️ 解析失败: ${result.msg}"
                                showOcrRawText(rawOcrText)
                            }
                        }
                    }
                }
            }
            .setNegativeButton("取消", null)
            .setNeutralButton("查看原文") { _, _ ->
                showOcrRawText(rawOcrText)
            }
            .show()
    }
}
