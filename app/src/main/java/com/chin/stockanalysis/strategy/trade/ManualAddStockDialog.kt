package com.chin.stockanalysis.strategy.trade

import android.content.Context
import android.graphics.Color
import android.net.Uri
import android.text.InputType
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.storage.BackupManager
import com.chin.stockanalysis.ui.TradingDayPickerView
import com.chin.stockanalysis.util.StockSearchResolver
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.util.Locale

/**
 * 手动添加持仓（2026-11-23）—— 搜索式添加 + 批量导入，供工作台持仓页复用。
 *
 * 背景：原 `RealHoldingQuantFragment.showManualAddDialog()` 是 private 且入口被
 * `hideButtonRow=true` 屏蔽，工作台持仓页（UnwindWorkbenchFragment）调不到。
 * 本组件把它抽出来，参数化 accountId 与 lifecycleScope，两处都能用。
 *
 * 用户口径（2026-11-23）：
 *  - 方案B+C：账户块底部「＋添加股票」入口 + 搜索式联想（不手输代码）
 *  - 批量导入 CSV 也要暴露
 *  - 只允许往「apk精选(main)」和用户自建账户(acc_*)添加；pc精选(quant_auto)/qmt_live 只读
 */
object ManualAddStockDialog {

    /** 系统账户（全部只读）：apk精选为 APK 端选股生成，pc精选为 PC 推送，QMT实盘为券商回报。 */
    private val READONLY_ACCOUNTS = setOf(
        HoldingsAccountStore.ID_MAIN,
        HoldingsAccountStore.ID_PC,
        HoldingsAccountStore.ID_QMT_LIVE
    )

    /**
     * 能否手动写入持仓 —— 2026-11-23 用户最终口径：
     * **只有「用户新增的账户」(acc_*) 可写**；apk精选 / pc精选 / QMT实盘 三系统账户全部只读。
     */
    fun isWritable(accountId: String?): Boolean {
        if (accountId.isNullOrBlank()) return false
        if (accountId in READONLY_ACCOUNTS) return false
        return accountId.startsWith("acc_") || accountId.startsWith("user_")
    }

    /** 能否「批量导入(CSV) / 截图OCR」—— 与可写范围一致（仅用户新增账户）。 */
    fun canImport(accountId: String?): Boolean = isWritable(accountId)

    /** 不能导入时的说明（给 UI 提示）。 */
    fun noImportReason(accountId: String?): String = when {
        !isWritable(accountId) -> readonlyReason(accountId)
        else -> "批量导入 / 截图 OCR 仅对「用户新增的账户」开放"
    }

    fun readonlyReason(accountId: String?): String = when (accountId) {
        HoldingsAccountStore.ID_MAIN -> "apk 精选由 APK 端选股生成，仅供查看；如需手工记账请新建账户"
        HoldingsAccountStore.ID_PC -> "paper 模拟账户由 PC 端推送，手动修改会被下次推送覆盖，故只读"
        HoldingsAccountStore.ID_QMT_LIVE -> "QMT 实盘持仓由券商回报，请勿手动改，故只读"
        else -> "系统账户只读；如需手工记账请新建账户"
    }

    private fun px(ctx: Context, v: Int) = (v * ctx.resources.displayMetrics.density).toInt()

    private fun fieldLabel(ctx: Context, text: String): TextView = TextView(ctx).apply {
        this.text = text
        textSize = 12f
        setTextColor(Color.parseColor("#666666"))
        setPadding(0, px(ctx, 8), 0, px(ctx, 2))
    }

    private fun input(ctx: Context, hint: String, inputType: Int = InputType.TYPE_CLASS_TEXT): EditText =
        EditText(ctx).apply {
            this.hint = hint
            this.inputType = inputType
            setPadding(px(ctx, 8), px(ctx, 8), px(ctx, 8), px(ctx, 8))
        }

    /**
     * 弹出「搜索式添加」对话框。
     *
     * @param onSaved     保存/导入成功后回调（刷新列表）
     * @param onImportCsv CSV 导入回调 —— 必须由 Fragment 提供（需要 ActivityResultLauncher）；
     *                    为 null 时隐藏「批量导入」入口
     */
    fun show(
        ctx: Context,
        scope: CoroutineScope,
        accountId: String,
        accountLabel: String,
        onSaved: () -> Unit,
        onImportCsv: (() -> Unit)? = null
    ) {
        if (!isWritable(accountId)) {
            AlertDialog.Builder(ctx)
                .setTitle("该账户只读")
                .setMessage(readonlyReason(accountId))
                .setPositiveButton("知道了", null)
                .show()
            return
        }

        val scroll = ScrollView(ctx)
        val form = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(px(ctx, 20), px(ctx, 12), px(ctx, 20), px(ctx, 12))
        }
        scroll.addView(form)

        form.addView(fieldLabel(ctx, "搜索股票（代码 / 名称 / 拼音）"))
        val searchInput = input(ctx, "如 600519 / 茅台 / mt")
        form.addView(searchInput)

        val hintView = TextView(ctx).apply {
            text = ""
            textSize = 11.5f
            setTextColor(Color.parseColor("#1E88E5"))
            setPadding(px(ctx, 4), px(ctx, 4), px(ctx, 4), px(ctx, 4))
        }
        form.addView(hintView)

        form.addView(fieldLabel(ctx, "股票代码"))
        val codeInput = input(ctx, "自动填充，或手填 sh600519")
        form.addView(codeInput)

        form.addView(fieldLabel(ctx, "股票名称"))
        val nameInput = input(ctx, "自动填充")
        form.addView(nameInput)

        form.addView(fieldLabel(ctx, "持有数量（股）"))
        val qtyInput = input(ctx, "如 1000", InputType.TYPE_CLASS_NUMBER)
        form.addView(qtyInput)

        form.addView(fieldLabel(ctx, "买入均价（元）"))
        val priceInput = input(ctx, "如 1680.50", InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL)
        form.addView(priceInput)

        form.addView(fieldLabel(ctx, "买入日期（默认最近交易日）"))
        val dateInput = input(ctx, "2026-11-23")
        runCatching { dateInput.setText(TradingDayPickerView.recentTradingDay().toString()) }
        form.addView(dateInput)

        form.addView(fieldLabel(ctx, "周期（短线/中线/长线，可空）"))
        val periodInput = input(ctx, "短线")
        form.addView(periodInput)

        // ── 搜索联想：防抖 450ms → StockSearchResolver ──────
        var resolveJob: kotlinx.coroutines.Job? = null
        searchInput.addTextChangedListener(object : android.text.TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
            override fun onTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {}
            override fun afterTextChanged(s: android.text.Editable?) {
                val q = s?.toString()?.trim().orEmpty()
                resolveJob?.cancel()
                if (q.length < 2) { hintView.text = ""; return }
                resolveJob = scope.launch {
                    kotlinx.coroutines.delay(450)
                    val r = runCatching { StockSearchResolver.resolve(q, ctx) }.getOrNull()
                    withContext(Dispatchers.Main) {
                        if (r == null) {
                            hintView.setTextColor(Color.parseColor("#E53935"))
                            hintView.text = "未识别「$q」，可手填下方代码"
                        } else {
                            hintView.setTextColor(Color.parseColor("#1E88E5"))
                            hintView.text = "✅ 已识别：${r.code} ${r.name}（点这里填入）"
                            hintView.setOnClickListener {
                                codeInput.setText(r.code)
                                nameInput.setText(r.name)
                            }
                        }
                    }
                }
            }
        })

        // 2026-11-23 用户口径：导入/OCR 仅「用户新增的账户」有
        val allowImport = canImport(accountId) && onImportCsv != null
        if (allowImport) {
            form.addView(TextView(ctx).apply {
                text = "📋 批量导入表格(CSV)"
                textSize = 13f
                setTextColor(Color.parseColor("#1976D2"))
                setPadding(0, px(ctx, 14), 0, px(ctx, 4))
                setOnClickListener { onImportCsv?.invoke() }
            })
            form.addView(TextView(ctx).apply {
                text = "CSV 列约定：代码,名称,数量,买入均价,买入日期(可空)\n💡 截图 OCR 导入请在「个股建仓」页使用"
                textSize = 10.5f
                setTextColor(Color.parseColor("#999999"))
            })
        } else {
            form.addView(TextView(ctx).apply {
                text = "ℹ️ 批量导入 / 截图 OCR 仅对「用户新增的账户」开放"
                textSize = 10.5f
                setTextColor(Color.parseColor("#999999"))
                setPadding(0, px(ctx, 14), 0, px(ctx, 2))
            })
        }

        val dialog = AlertDialog.Builder(ctx)
            .setTitle("添加股票 · $accountLabel")
            .setView(scroll)
            .setPositiveButton("保存", null)
            .setNegativeButton("取消", null)
            .create()

        dialog.setOnShowListener {
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                val rawCode = codeInput.text.toString().trim()
                val name = nameInput.text.toString().trim()
                val qty = qtyInput.text.toString().trim().toIntOrNull() ?: 0
                val price = priceInput.text.toString().trim().toDoubleOrNull() ?: 0.0
                val date = dateInput.text.toString().trim()
                val period = periodInput.text.toString().trim()

                if (rawCode.isEmpty()) { toast(ctx, "请填写股票代码（或在上方搜索识别）"); return@setOnClickListener }
                if (qty <= 0) { toast(ctx, "数量必须大于 0"); return@setOnClickListener }
                if (price <= 0) { toast(ctx, "买入均价必须大于 0"); return@setOnClickListener }
                save(ctx, scope, accountId, rawCode, name, qty, price, date, period) {
                    dialog.dismiss()
                    onSaved()
                }
            }
        }
        dialog.show()
    }

    // ── 保存（加权合并，与 RealHoldingQuantFragment.saveRealPosition 同口径）──
    private fun save(
        ctx: Context,
        scope: CoroutineScope,
        accountId: String,
        rawCode: String,
        name: String,
        qty: Int,
        price: Double,
        date: String,
        period: String,
        onDone: () -> Unit
    ) {
        val code = StockSearchResolver.fullCodeOf(rawCode)
        scope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(ctx)
                val bare = code.replace(Regex("^(sh|sz|bj)"), "")
                val same = db.realPositionDao().getAllActive().firstOrNull {
                    it.stockCode.replace(Regex("^(sh|sz|bj)"), "") == bare &&
                        (it.accountId == accountId ||
                            (it.accountId.isBlank() && accountId == HoldingsAccountStore.ID_MAIN))
                }
                if (same != null) {
                    val newQty = same.quantity + qty
                    val newAvg = if (newQty > 0)
                        (same.quantity * same.avgBuyPrice + qty * price) / newQty else price
                    val fmt = { v: Double -> "%.2f".format(Locale.US, v) }
                    val addNote = "加仓${if (date.isNotBlank()) " $date" else ""} " +
                        "${qty}@${fmt(price)}（加仓前 ${same.quantity}@${fmt(same.avgBuyPrice)}" +
                        " → 合并 ${newQty}@${fmt(newAvg)}）"
                    val newNotes = if (same.notes.isBlank()) addNote else same.notes + " | " + addNote
                    db.realPositionDao().updatePosition(
                        same.id, newQty, newAvg,
                        if (name.isNotBlank()) name else same.stockName,
                        same.sector, newNotes, same.isCore
                    )
                    withContext(Dispatchers.Main) {
                        toast(ctx, "✅ 已加仓 $bare → ${newQty}@${fmt(newAvg)}")
                        onDone()
                    }
                } else {
                    val nextId = db.realPositionDao().getMaxId() + 1
                    val entity = RealPositionEntity(
                        id = nextId,
                        stockCode = code,
                        stockName = name,
                        quantity = qty,
                        avgBuyPrice = price,
                        buyDate = date,
                        periodType = period,
                        accountId = accountId
                    )
                    db.realPositionDao().insert(entity)
                    runCatching { BackupManager.scheduleBackup(ctx) }
                    withContext(Dispatchers.Main) {
                        toast(ctx, "✅ 已添加 $code ${name}")
                        onDone()
                    }
                }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) { toast(ctx, "保存失败：${e.message}") }
            }
        }
    }

    /**
     * 解析并批量导入 CSV（供 Fragment 的 ActivityResultLauncher 回调调用）。
     * CSV 列约定：代码,名称,数量,买入均价,买入日期(可空→最近交易日)
     */
    fun parseCsvAndInsert(
        ctx: Context,
        scope: CoroutineScope,
        uri: Uri,
        accountId: String,
        onDone: (inserted: Int, skipped: Int) -> Unit
    ) {
        // 2026-11-23：批量导入仅对「用户新增的账户」开放，系统账户直接拒绝
        if (!canImport(accountId)) {
            toast(ctx, readonlyReason(accountId))
            onDone(0, 0)
            return
        }
        scope.launch(Dispatchers.IO) {
            var inserted = 0
            var skipped = 0
            try {
                val raw = ctx.contentResolver.openInputStream(uri)?.bufferedReader()?.readText() ?: ""
                val lines = raw.lines().map { it.trim() }.filter { it.isNotEmpty() }
                if (lines.isEmpty()) {
                    withContext(Dispatchers.Main) { toast(ctx, "表格为空"); onDone(0, 0) }
                    return@launch
                }
                val first = lines.first()
                val dataLines = if (first.contains("代码") || first.contains("名称")
                    || first.contains("code", true)) lines.drop(1) else lines
                val db = StockDatabase.getInstance(ctx)
                val baseId = db.realPositionDao().getMaxId()
                val positions = mutableListOf<RealPositionEntity>()
                val today = runCatching { TradingDayPickerView.recentTradingDay().toString() }
                    .getOrDefault("")
                dataLines.forEachIndexed { i, line ->
                    val cols = line.split(",", "\t", ";").map { it.trim() }
                    if (cols.size < 3) { skipped++; return@forEachIndexed }
                    val codeRaw = cols[0]
                    val name = if (cols.size >= 2) cols[1] else ""
                    val qty = cols.getOrNull(2)?.toIntOrNull() ?: 0
                    val price = cols.getOrNull(3)?.toDoubleOrNull() ?: 0.0
                    if (codeRaw.isEmpty() || qty <= 0 || price <= 0.0) { skipped++; return@forEachIndexed }
                    val date = cols.getOrNull(4)?.takeIf { it.matches(Regex("""\d{4}-\d{2}-\d{2}""")) } ?: today
                    positions.add(
                        RealPositionEntity(
                            id = baseId + i + 1,
                            stockCode = StockSearchResolver.fullCodeOf(codeRaw),
                            stockName = name,
                            quantity = qty,
                            avgBuyPrice = price,
                            buyDate = date,
                            periodType = "",
                            accountId = accountId
                        )
                    )
                }
                if (positions.isNotEmpty()) {
                    db.realPositionDao().insertAll(positions)
                    inserted = positions.size
                    runCatching { BackupManager.scheduleBackup(ctx) }
                }
                withContext(Dispatchers.Main) { onDone(inserted, skipped) }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) {
                    toast(ctx, "导入失败：${e.message}")
                    onDone(inserted, skipped)
                }
            }
        }
    }

    private fun toast(ctx: Context, msg: String) {
        Toast.makeText(ctx, msg, Toast.LENGTH_SHORT).show()
    }
}
