package com.chin.stockanalysis.ui

import android.app.Dialog
import android.content.Context
import android.view.Gravity
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.TextView
import androidx.appcompat.app.AlertDialog
import com.chin.stockanalysis.daemon.AutoPickRhythm
import com.chin.stockanalysis.stock.database.StockDatabase
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.time.LocalDate
import java.time.format.DateTimeFormatter

/** 盘段守护状态弹窗：显示状态 + 当日候选股票列表，点股票进详情页。 */
object DaemonStatusDialog {

    fun show(ctx: Context, scope: CoroutineScope, onOpenStock: (String, String) -> Unit) {
        val msg = runCatching { AutoPickRhythm.status(ctx) }
            .getOrDefault("守护状态未知（服务可能未启动）")
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(24, 20, 24, 12)
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT)
        }
        box.addView(TextView(ctx).apply {
            text = msg
            textSize = 12f
            setTextColor(0xFF37474F.toInt())
            setPadding(0, 0, 0, 12)
        })
        val listBox = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        val loading = TextView(ctx).apply {
            text = "⏳ 读取本次候选…"
            textSize = 13f
            setTextColor(0xFF78909C.toInt())
            setPadding(0, 16, 0, 16)
        }
        listBox.addView(loading)
        box.addView(listBox, ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        val dlg = AlertDialog.Builder(ctx).setTitle("盘段守护状态")
            .setView(box).setPositiveButton("关闭", null).create()
        dlg.show()
        scope.launch(Dispatchers.IO) {
            val rows = runCatching {
                val today = LocalDate.now().format(DateTimeFormatter.ISO_LOCAL_DATE)
                val minDate = LocalDate.now().minusDays(3).format(DateTimeFormatter.ISO_LOCAL_DATE)
                val db = StockDatabase.getInstance(ctx.applicationContext)
                val all = db.aiSelectedStockDao().getRecentDays(minDate)
                // 优先今日，回退最近一批
                val todayRows = all.filter { it.selectedDate == today }
                (if (todayRows.isNotEmpty()) todayRows else all.take(10)).distinctBy { it.stockCode }
                    .take(15).map { it.stockCode to it.stockName }
            }.getOrDefault(emptyList())
            withContext(Dispatchers.Main) {
                listBox.removeAllViews()
                if (rows.isEmpty()) {
                    listBox.addView(TextView(ctx).apply {
                        text = "（本交易日暂无候选明细）"
                        textSize = 12f; setTextColor(0xFF90A4AE.toInt())
                        gravity = Gravity.CENTER
                        setPadding(0, 16, 0, 16)
                    })
                    return@withContext
                }
                listBox.addView(TextView(ctx).apply {
                    text = "候选明细（点击进详情页）："
                    textSize = 12f; setTextColor(0xFF546E7A.toInt())
                })
                rows.forEach { (code, name) ->
                    val row = TextView(ctx).apply {
                        text = "• $name  ${code.takeLast(6)}"
                        textSize = 13f
                        setTextColor(0xFF0D47A1.toInt())
                        setPadding(12, 10, 12, 10)
                        isClickable = true
                        setOnClickListener {
                            dlg.dismiss()
                            onOpenStock(code, name)
                        }
                    }
                    listBox.addView(row, LinearLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))
                }
            }
        }
    }
}
