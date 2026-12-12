package com.chin.stockanalysis.common

import android.content.Context
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.View
import android.widget.HorizontalScrollView
import android.widget.LinearLayout
import android.widget.TextView

/**
 * ## 股票表格公共辅助类
 *
 * 备选池/自选/AI精选 共用：
 * - 创建标准表头（动态列，默认8列）
 * - 创建数据行
 * - 支持水平滚动，列数可动态配置
 * - 向后兼容：createHeaderRow / createDataRow 签名不变
 */
object StockTableHelper {

    // ═══════════════════════════════════════════════════════════════
    //  ColumnDef — 动态列定义
    // ═══════════════════════════════════════════════════════════════
    data class ColumnDef(
        val key: String,           // 唯一标识（如 "name", "sector", "change_pct"）
        val title: String,         // 表头显示文字
        val widthDp: Int,          // 列宽
        val gravity: Int = Gravity.CENTER,
        val fontSize: Float = 10f,
        val bold: Boolean = false,
        val colorHex: String = "#666666",
        /** 2026-11-08：是否可点击表头排序（↑ 递增 / ↓ 递减，再点取消） */
        val sortable: Boolean = false
    )

    // ═══════════════════════════════════════════════════════════════
    //  StockDisplayItem — 扩展字段
    // ═══════════════════════════════════════════════════════════════
    data class StockDisplayItem(
        val code: String,
        val name: String,
        val sector: String = "",
        val subSector: String = "",
        val changePct: Double = 0.0,
        val price: Double = 0.0,
        val peRatio: Double = 0.0,
        val turnoverRate: Double = 0.0,
        val marketCap: Double = 0.0,
        val changeAmount: Double = 0.0,
        val hasSnapshot: Boolean = true,
        val source: String = "",
        val score: Int = 0,
        // 扩展字段
        val high: Double = 0.0,
        val low: Double = 0.0,
        val volume: Long = 0,
        val amount: Double = 0.0,
        val pb: Double = 0.0,
        /** 2026-11-08：ATR14 / 现价 ×100（做T 振幅参考，%）。0 = 无足够历史 */
        val atrPct: Double = 0.0
    )

    // ═══════════════════════════════════════════════════════════════
    //  预设列配置
    // ═══════════════════════════════════════════════════════════════

    /** 预设列配置（与现有8列完全一致） */
    fun defaultColumns(): List<ColumnDef> = listOf(
        ColumnDef("name", "股票名称", 72, Gravity.START, 13f, true, "#1A1A2E"),
        ColumnDef("sector", "板块", 44, Gravity.START, 10f, false, "#666666"),
        ColumnDef("change_pct", "涨幅", 50, Gravity.CENTER, 11f, true),
        ColumnDef("price", "现价", 44, Gravity.CENTER, 12f, true, "#333333"),
        ColumnDef("pe", "市盈", 36, Gravity.CENTER, 10f),
        ColumnDef("turnover", "换手率", 44, Gravity.CENTER, 10f),
        ColumnDef("market_cap", "市值", 44, Gravity.CENTER, 10f),
        ColumnDef("delete", "清空", 26, Gravity.CENTER, 14f, true, "#E53935")
    )

    /**
     * 扩展列配置（备选池 / 自选 / AI精选 共用）
     *
     * 2026-11-08 调整：
     * - 去掉「最高 / 最低」两列（日内高低点对决策帮助有限）
     * - 换成「ATR%」= ATR14 / 现价 ×100，做T 的振幅尺度参考
     * - 数值列全部可点表头排序（↑ 递增 / ↓ 递减 / 再点取消）
     */
    fun extendedColumns(): List<ColumnDef> = listOf(
        ColumnDef("name", "股票名称", 72, Gravity.START, 13f, true, "#1A1A2E"),
        ColumnDef("sector", "板块", 44, Gravity.START, 10f),
        ColumnDef("change_pct", "涨幅", 50, Gravity.CENTER, 11f, true, sortable = true),
        ColumnDef("price", "现价", 44, Gravity.CENTER, 12f, true, "#333333", sortable = true),
        ColumnDef("change_amount", "涨跌", 40, Gravity.CENTER, 10f, sortable = true),
        ColumnDef("atr", "ATR%", 46, Gravity.CENTER, 10f, sortable = true),
        ColumnDef("volume", "成交量", 50, Gravity.CENTER, 10f, sortable = true),
        ColumnDef("amount", "成交额", 50, Gravity.CENTER, 10f, sortable = true),
        ColumnDef("turnover", "换手率", 44, Gravity.CENTER, 10f, sortable = true),
        ColumnDef("pe", "市盈", 36, Gravity.CENTER, 10f, sortable = true),
        ColumnDef("pb", "市净", 36, Gravity.CENTER, 10f, sortable = true),
        ColumnDef("market_cap", "市值", 50, Gravity.CENTER, 10f, sortable = true),
        ColumnDef("delete", "清空", 26, Gravity.CENTER, 14f, true, "#E53935")
    )

    /** 排序取值（与列 key 对应；无数据统一返回 null，排序时排到最后） */
    fun sortValue(item: StockDisplayItem, key: String): Double? = when (key) {
        "change_pct" -> if (item.hasSnapshot) item.changePct else null
        "price" -> item.price.takeIf { it > 0 }
        "change_amount" -> if (item.hasSnapshot) item.changeAmount else null
        "atr" -> item.atrPct.takeIf { it > 0 }
        "volume" -> item.volume.takeIf { it > 0 }?.toDouble()
        "amount" -> item.amount.takeIf { it > 0 }
        "turnover" -> item.turnoverRate.takeIf { it > 0 }
        "pe" -> item.peRatio.takeIf { it > 0 }
        "pb" -> item.pb.takeIf { it > 0 }
        "market_cap" -> item.marketCap.takeIf { it > 0 }
        "score" -> item.score.toDouble()
        else -> null
    }

    /** 按列 key 排序；asc=true 递增，false 递减。无值（null）恒排末尾 */
    fun sortItems(items: List<StockDisplayItem>, key: String, asc: Boolean): List<StockDisplayItem> {
        if (key.isBlank()) return items
        val (withVal, without) = items.partition { sortValue(it, key) != null }
        val sorted = withVal.sortedBy { sortValue(it, key)!! }
        return (if (asc) sorted else sorted.reversed()) + without
    }

    // ═══════════════════════════════════════════════════════════════
    //  DynamicStockTable — 动态列表格构建器
    // ═══════════════════════════════════════════════════════════════

    /**
     * 动态列定义的表格构建器。
     * 支持 addColumn / removeColumn / setColumns 动态调整列，
     * createHeaderRow / createDataRow / createBulkRows 生成带水平滚动的表格行。
     */
    class DynamicStockTable(private val context: Context) {

        private val columns = mutableListOf<ColumnDef>()

        fun addColumn(col: ColumnDef): DynamicStockTable {
            columns.add(col)
            return this
        }

        fun removeColumn(key: String): DynamicStockTable {
            columns.removeAll { it.key == key }
            return this
        }

        fun setColumns(cols: List<ColumnDef>): DynamicStockTable {
            columns.clear()
            columns.addAll(cols)
            return this
        }

        fun getColumns(): List<ColumnDef> = columns.toList()

        /** 总列宽（dp） */
        fun totalWidthDp(): Int = columns.sumOf { it.widthDp }

        // ── 表头 ──
        fun createHeaderRow(
            onClearAll: (() -> Unit)? = null,
            sortKey: String = "",
            sortAsc: Boolean = true,
            onSortClick: ((String) -> Unit)? = null
        ): LinearLayout {
            val dp = context.resources.displayMetrics.density
            val row = LinearLayout(context).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setBackgroundColor(Color.parseColor("#EEEEEE"))
                setPadding((8 * dp).toInt(), (8 * dp).toInt(), (8 * dp).toInt(), (8 * dp).toInt())
            }
            for (col in columns) {
                val active = col.sortable && col.key == sortKey
                val tv = TextView(context).apply {
                    // 2026-11-08：可排序列显示 ▲/▼ 指示，点击切换 递增 → 递减 → 取消
                    text = when {
                        !col.sortable -> col.title
                        active -> col.title + if (sortAsc) " ▲" else " ▼"
                        else -> col.title + " ⇅"
                    }
                    textSize = 10f
                    setTextColor(Color.parseColor(if (active) "#1565C0" else "#888888"))
                    setTypeface(null, Typeface.BOLD)
                    maxLines = 1
                    gravity = col.gravity
                    layoutParams = LinearLayout.LayoutParams(
                        (col.widthDp * dp).toInt(),
                        LinearLayout.LayoutParams.WRAP_CONTENT
                    )
                }
                if (col.key == "delete" && onClearAll != null) {
                    tv.setTextColor(Color.parseColor("#E53935"))
                    tv.setOnClickListener { onClearAll() }
                }
                if (col.sortable && onSortClick != null) {
                    tv.isClickable = true
                    tv.setBackgroundColor(if (active) Color.parseColor("#DDE7F5") else Color.TRANSPARENT)
                    tv.setOnClickListener { onSortClick(col.key) }
                }
                row.addView(tv)
            }
            return row
        }

        // ── 单行数据 ──
        fun createDataRow(
            item: StockDisplayItem,
            isLast: Boolean,
            onItemClick: ((StockDisplayItem) -> Unit)? = null,
            onDelete: ((StockDisplayItem) -> Unit)? = null
        ): View {
            val dp = context.resources.displayMetrics.density

            val wrapper = LinearLayout(context).apply {
                orientation = LinearLayout.VERTICAL
                setBackgroundColor(Color.WHITE)
            }

            val row = LinearLayout(context).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                setPadding((8 * dp).toInt(), (8 * dp).toInt(), (8 * dp).toInt(), (8 * dp).toInt())
            }

            val priceColor = when {
                !item.hasSnapshot -> Color.parseColor("#999999")
                item.changePct > 0 -> Color.parseColor("#E53935")
                item.changePct < 0 -> Color.parseColor("#43A047")
                else -> Color.parseColor("#333333")
            }

            for (col in columns) {
                val cell = buildCell(col, item, priceColor, dp, onDelete)
                row.addView(cell)
            }

            wrapper.addView(row)

            if (!isLast) {
                wrapper.addView(View(context).apply {
                    layoutParams = LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.MATCH_PARENT, 1
                    ).apply {
                        setMargins((8 * dp).toInt(), 0, (8 * dp).toInt(), 0)
                    }
                    setBackgroundColor(Color.parseColor("#F0F0F0"))
                })
            }

            if (onItemClick != null) {
                wrapper.setOnClickListener { onItemClick(item) }
            }

            return wrapper
        }

        // ── 批量行 ──
        fun createBulkRows(
            items: List<StockDisplayItem>,
            onItemClick: ((StockDisplayItem) -> Unit)? = null,
            onDelete: ((StockDisplayItem) -> Unit)? = null
        ): LinearLayout {
            val container = LinearLayout(context).apply {
                orientation = LinearLayout.VERTICAL
            }
            for ((index, item) in items.withIndex()) {
                container.addView(createDataRow(item, isLast = index == items.lastIndex, onItemClick, onDelete))
            }
            return container
        }

        // ── 单元格渲染 ──
        private fun buildCell(
            col: ColumnDef,
            item: StockDisplayItem,
            priceColor: Int,
            dp: Float,
            onDelete: ((StockDisplayItem) -> Unit)?
        ): View {
            val widthPx = (col.widthDp * dp).toInt()

            return when (col.key) {
                // ── 股票名称（两行：名称+质量标签 + 代码） ──
                "name" -> {
                    LinearLayout(context).apply {
                        orientation = LinearLayout.VERTICAL
                        gravity = Gravity.START
                        layoutParams = LinearLayout.LayoutParams(widthPx, LinearLayout.LayoutParams.WRAP_CONTENT)
                    }.also { cell ->
                        // 名称行：名称 + 利润质量标签（水平排列）
                        val nameRow = LinearLayout(context).apply {
                            orientation = LinearLayout.HORIZONTAL
                            gravity = Gravity.CENTER_VERTICAL
                        }
                        nameRow.addView(TextView(context).apply {
                            text = item.name.take(8)
                            textSize = col.fontSize
                            setTextColor(Color.parseColor(col.colorHex))
                            setTypeface(null, Typeface.BOLD)
                            maxLines = 1
                            ellipsize = android.text.TextUtils.TruncateAt.END
                        })
                        // 预留利润质量标签（异步填充）
                        nameRow.addView(TextView(context).apply {
                            text = "⚪"
                            textSize = 10f
                            setPadding((2 * dp).toInt(), 0, 0, 0)
                            tag = "qualityLabel_${item.code}"
                        })
                        cell.addView(nameRow)
                        cell.addView(TextView(context).apply {
                            text = item.code.takeLast(6)
                            textSize = 9f
                            setTextColor(Color.parseColor("#AAAAAA"))
                            setPadding(0, (1 * dp).toInt(), 0, 0)
                        })
                    }
                }

                // ── 板块 ──
                "sector" -> {
                    TextView(context).apply {
                        text = when {
                            item.subSector.isNotBlank() && item.subSector != "其他" -> item.subSector.take(6)
                            item.sector.isNotBlank() && item.sector != "其他" -> item.sector.take(6)
                            else -> ""
                        }
                        textSize = col.fontSize
                        setTextColor(Color.parseColor(col.colorHex))
                        maxLines = 1
                        ellipsize = android.text.TextUtils.TruncateAt.END
                        gravity = col.gravity
                        layoutParams = LinearLayout.LayoutParams(widthPx, LinearLayout.LayoutParams.WRAP_CONTENT)
                    }
                }

                // ── 涨幅（带颜色背景） ──
                "change_pct" -> {
                    val changeText = when {
                        !item.hasSnapshot -> "--"
                        item.changePct > 0 -> "+${String.format("%.2f", item.changePct)}%"
                        else -> "${String.format("%.2f", item.changePct)}%"
                    }
                    val changeBg = when {
                        !item.hasSnapshot -> Color.TRANSPARENT
                        item.changePct > 0 -> Color.parseColor("#FFF0F0")
                        item.changePct < 0 -> Color.parseColor("#F0FFF0")
                        else -> Color.parseColor("#F5F5F5")
                    }
                    TextView(context).apply {
                        text = changeText
                        textSize = col.fontSize
                        setTextColor(priceColor)
                        setTypeface(null, Typeface.BOLD)
                        gravity = col.gravity
                        setPadding((4 * dp).toInt(), (1 * dp).toInt(), (4 * dp).toInt(), (1 * dp).toInt())
                        background = GradientDrawable().apply {
                            shape = GradientDrawable.RECTANGLE
                            setColor(changeBg)
                            cornerRadius = 2f * dp
                        }
                        layoutParams = LinearLayout.LayoutParams(widthPx, LinearLayout.LayoutParams.WRAP_CONTENT)
                    }
                }

                // ── 现价 ──
                "price" -> {
                    TextView(context).apply {
                        text = if (item.hasSnapshot) String.format("%.2f", item.price) else "--"
                        textSize = col.fontSize
                        setTextColor(priceColor)
                        setTypeface(null, Typeface.BOLD)
                        gravity = col.gravity
                        layoutParams = LinearLayout.LayoutParams(widthPx, LinearLayout.LayoutParams.WRAP_CONTENT)
                    }
                }

                // ── 涨跌 ──
                "change_amount" -> {
                    val amountText = when {
                        !item.hasSnapshot -> "--"
                        item.changeAmount > 0 -> "+${String.format("%.2f", item.changeAmount)}"
                        else -> String.format("%.2f", item.changeAmount)
                    }
                    TextView(context).apply {
                        text = amountText
                        textSize = col.fontSize
                        setTextColor(priceColor)
                        gravity = col.gravity
                        layoutParams = LinearLayout.LayoutParams(widthPx, LinearLayout.LayoutParams.WRAP_CONTENT)
                    }
                }

                // ── ATR%（ATR14 / 现价，做T 振幅尺度） ──
                "atr" -> {
                    TextView(context).apply {
                        text = if (item.atrPct > 0) String.format("%.1f%%", item.atrPct) else "-"
                        textSize = col.fontSize
                        setTextColor(Color.parseColor(
                            when {
                                item.atrPct >= 5.0 -> "#C62828"   // 振幅大，适合做T
                                item.atrPct >= 3.0 -> "#EF6C00"
                                item.atrPct > 0 -> "#666666"
                                else -> "#AAAAAA"
                            }
                        ))
                        gravity = col.gravity
                        layoutParams = LinearLayout.LayoutParams(widthPx, LinearLayout.LayoutParams.WRAP_CONTENT)
                    }
                }

                // ── 最高 ──
                "high" -> {
                    TextView(context).apply {
                        text = if (item.high > 0) String.format("%.2f", item.high) else "-"
                        textSize = col.fontSize
                        setTextColor(Color.parseColor(col.colorHex))
                        gravity = col.gravity
                        layoutParams = LinearLayout.LayoutParams(widthPx, LinearLayout.LayoutParams.WRAP_CONTENT)
                    }
                }

                // ── 最低 ──
                "low" -> {
                    TextView(context).apply {
                        text = if (item.low > 0) String.format("%.2f", item.low) else "-"
                        textSize = col.fontSize
                        setTextColor(Color.parseColor(col.colorHex))
                        gravity = col.gravity
                        layoutParams = LinearLayout.LayoutParams(widthPx, LinearLayout.LayoutParams.WRAP_CONTENT)
                    }
                }

                // ── 成交量（格式化为万/亿） ──
                "volume" -> {
                    TextView(context).apply {
                        text = formatVolume(item.volume)
                        textSize = col.fontSize
                        setTextColor(Color.parseColor(col.colorHex))
                        gravity = col.gravity
                        layoutParams = LinearLayout.LayoutParams(widthPx, LinearLayout.LayoutParams.WRAP_CONTENT)
                    }
                }

                // ── 成交额（格式化为万/亿） ──
                "amount" -> {
                    TextView(context).apply {
                        text = formatAmount(item.amount)
                        textSize = col.fontSize
                        setTextColor(Color.parseColor(col.colorHex))
                        gravity = col.gravity
                        layoutParams = LinearLayout.LayoutParams(widthPx, LinearLayout.LayoutParams.WRAP_CONTENT)
                    }
                }

                // ── 换手率 ──
                "turnover" -> {
                    TextView(context).apply {
                        text = if (item.turnoverRate > 0) String.format("%.2f%%", item.turnoverRate) else "-"
                        textSize = col.fontSize
                        setTextColor(Color.parseColor(col.colorHex))
                        gravity = col.gravity
                        layoutParams = LinearLayout.LayoutParams(widthPx, LinearLayout.LayoutParams.WRAP_CONTENT)
                    }
                }

                // ── 市盈率 ──
                "pe" -> {
                    TextView(context).apply {
                        text = if (item.peRatio > 0) String.format("%.1f", item.peRatio) else "-"
                        textSize = col.fontSize
                        setTextColor(Color.parseColor(col.colorHex))
                        gravity = col.gravity
                        layoutParams = LinearLayout.LayoutParams(widthPx, LinearLayout.LayoutParams.WRAP_CONTENT)
                    }
                }

                // ── 市净率 ──
                "pb" -> {
                    TextView(context).apply {
                        text = if (item.pb > 0) String.format("%.2f", item.pb) else "-"
                        textSize = col.fontSize
                        setTextColor(Color.parseColor(col.colorHex))
                        gravity = col.gravity
                        layoutParams = LinearLayout.LayoutParams(widthPx, LinearLayout.LayoutParams.WRAP_CONTENT)
                    }
                }

                // ── 市值（亿） ──
                "market_cap" -> {
                    TextView(context).apply {
                        text = if (item.marketCap > 0) String.format("%.0f", item.marketCap) else "-"
                        textSize = col.fontSize
                        setTextColor(Color.parseColor(col.colorHex))
                        gravity = col.gravity
                        layoutParams = LinearLayout.LayoutParams(widthPx, LinearLayout.LayoutParams.WRAP_CONTENT)
                    }
                }

                // ── 删除按钮 ──
                "delete" -> {
                    TextView(context).apply {
                        text = "\u2715"  // ✕
                        textSize = col.fontSize
                        setTextColor(Color.parseColor("#E53935"))
                        setTypeface(null, Typeface.BOLD)
                        gravity = col.gravity
                        setPadding((4 * dp).toInt(), (4 * dp).toInt(), (4 * dp).toInt(), (4 * dp).toInt())
                        layoutParams = LinearLayout.LayoutParams(widthPx, LinearLayout.LayoutParams.WRAP_CONTENT)
                        setOnClickListener { onDelete?.invoke(item) }
                    }
                }

                // ── 未知 key，显示 "- " ──
                else -> {
                    TextView(context).apply {
                        text = "-"
                        textSize = col.fontSize
                        setTextColor(Color.parseColor(col.colorHex))
                        gravity = col.gravity
                        layoutParams = LinearLayout.LayoutParams(widthPx, LinearLayout.LayoutParams.WRAP_CONTENT)
                    }
                }
            }
        }

        // ── 数值格式化工具 ──
        private fun formatVolume(volume: Long): String {
            if (volume <= 0) return "-"
            return when {
                volume >= 100_000_000 -> String.format("%.2f亿", volume / 100_000_000.0)
                volume >= 10_000 -> String.format("%.1f万", volume / 10_000.0)
                else -> volume.toString()
            }
        }

        private fun formatAmount(amount: Double): String {
            if (amount <= 0) return "-"
            return when {
                amount >= 100_000_000.0 -> String.format("%.2f亿", amount / 100_000_000.0)
                amount >= 10_000.0 -> String.format("%.1f万", amount / 10_000.0)
                else -> String.format("%.0f", amount)
            }
        }
    }

    // ═══════════════════════════════════════════════════════════════
    //  公开 API — 向后兼容（签名不变）
    // ═══════════════════════════════════════════════════════════════

    /**
     * 创建表头行（兼容现有签名，内部使用 DynamicStockTable + defaultColumns）。
     * 返回 HorizontalScrollView 包裹的表头，当列总宽超过屏幕时可水平滚动。
     */
    fun createHeaderRow(context: Context, onClearAll: (() -> Unit)? = null): View {
        return createDynamicHeaderRow(context, defaultColumns(), onClearAll)
    }

    /**
     * 创建数据行（兼容现有签名，内部使用 DynamicStockTable + defaultColumns）。
     * 返回 HorizontalScrollView 包裹的数据行。
     */
    fun createDataRow(
        context: Context,
        item: StockDisplayItem,
        isLast: Boolean,
        onItemClick: ((StockDisplayItem) -> Unit)? = null,
        onDelete: ((StockDisplayItem) -> Unit)? = null
    ): View {
        return createDynamicDataRow(context, defaultColumns(), item, isLast, onItemClick, onDelete)
    }

    // ═══════════════════════════════════════════════════════════════
    //  公开 API — 动态列版本（新增）
    // ═══════════════════════════════════════════════════════════════

    /**
     * 使用自定义列配置创建表头行。
     * 返回 HorizontalScrollView，当列总宽超过屏幕时可水平滚动。
     */
    fun createDynamicHeaderRow(
        context: Context,
        columns: List<ColumnDef>,
        onClearAll: (() -> Unit)? = null,
        sortKey: String = "",
        sortAsc: Boolean = true,
        onSortClick: ((String) -> Unit)? = null
    ): HorizontalScrollView {
        val table = DynamicStockTable(context).apply { setColumns(columns) }
        val headerRow = table.createHeaderRow(onClearAll, sortKey, sortAsc, onSortClick)
        return wrapInScrollView(context, headerRow)
    }

    /**
     * 使用自定义列配置创建数据行。
     * 返回 HorizontalScrollView，当列总宽超过屏幕时可水平滚动。
     */
    fun createDynamicDataRow(
        context: Context,
        columns: List<ColumnDef>,
        item: StockDisplayItem,
        isLast: Boolean,
        onItemClick: ((StockDisplayItem) -> Unit)? = null,
        onDelete: ((StockDisplayItem) -> Unit)? = null
    ): View {
        val table = DynamicStockTable(context).apply { setColumns(columns) }
        val row = table.createDataRow(item, isLast, onItemClick, onDelete)
        return wrapInScrollView(context, row)
    }

    /**
     * 使用自定义列配置批量创建数据行（共用一个 HorizontalScrollView）。
     */
    fun createDynamicBulkRows(
        context: Context,
        columns: List<ColumnDef>,
        items: List<StockDisplayItem>,
        onItemClick: ((StockDisplayItem) -> Unit)? = null,
        onDelete: ((StockDisplayItem) -> Unit)? = null
    ): View {
        val table = DynamicStockTable(context).apply { setColumns(columns) }
        val container = table.createBulkRows(items, onItemClick, onDelete)
        return wrapInScrollView(context, container)
    }

    /**
     * 使用自定义列配置创建完整表格（表头 + 数据行，共用一个 HorizontalScrollView）。
     */
    fun createDynamicTable(
        context: Context,
        columns: List<ColumnDef>,
        items: List<StockDisplayItem>,
        onClearAll: (() -> Unit)? = null,
        onItemClick: ((StockDisplayItem) -> Unit)? = null,
        onDelete: ((StockDisplayItem) -> Unit)? = null,
        sortKey: String = "",
        sortAsc: Boolean = true,
        onSortClick: ((String) -> Unit)? = null
    ): HorizontalScrollView {
        val table = DynamicStockTable(context).apply { setColumns(columns) }
        val container = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
        }
        container.addView(table.createHeaderRow(onClearAll, sortKey, sortAsc, onSortClick))
        for ((index, item) in items.withIndex()) {
            container.addView(table.createDataRow(item, isLast = index == items.lastIndex, onItemClick, onDelete))
        }
        return wrapInScrollView(context, container)
    }

    // ═══════════════════════════════════════════════════════════════
    //  内部工具
    // ═══════════════════════════════════════════════════════════════

    /**
     * 将内容包裹在 HorizontalScrollView 中。
     * 如果内容宽度 <= 屏幕宽度，则不添加滚动条（设置 horizontalScrollBarEnabled = false）。
     */
    private fun wrapInScrollView(context: Context, content: View): HorizontalScrollView {
        return HorizontalScrollView(context).apply {
            isHorizontalScrollBarEnabled = true
            addView(content)
        }
    }
}
