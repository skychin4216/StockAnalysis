package com.chin.stockanalysis.util

import android.content.Context
import android.graphics.Color
import android.view.Gravity
import android.view.View
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.appcompat.app.AlertDialog
import androidx.fragment.app.FragmentActivity
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.stock.database.UserWatchlistEntity
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * 股池页搜索框「查个股」的共享 UI（单一事实源）。
 *
 * 行业/概念页（SectorTabFragment）与龙头页（SectorLeaderMapFragment）都是板块列表，
 * 搜索框回车输入个股代码/名称时，在当前页顶部显示一个个股卡片：
 *  - 命中（联网/本机）→ 直接显示卡片；
 *  - 未命中 → 弹确认，用户确认后写自选并显示卡片。
 *
 * 2026-11-19。备选池页本身是个股列表，已有独立完整链路，不走这里。
 */
object StockSearchCardUI {

    /** 在当前页的 box 容器里渲染单个个股卡片；onClose 用于外部清空状态。 */
    fun renderInto(
        box: LinearLayout?, ctx: Context, r: StockSearchResolver.Result,
        onOpenDetail: (StockSearchResolver.Result) -> Unit,
        onClose: () -> Unit
    ) {
        if (box == null) return
        val density = ctx.resources.displayMetrics.density
        fun dp(v: Int) = (v * density + 0.5f).toInt()
        box.removeAllViews()
        box.visibility = View.VISIBLE
        val card = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.parseColor("#FFF8E1"))
            setPadding(dp(12), dp(8), dp(12), dp(8))
            gravity = Gravity.CENTER_VERTICAL
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT)
        }
        card.addView(TextView(ctx).apply {
            text = "🔍 ${r.name}  ${r.code}"
            textSize = 14f; setTextColor(Color.parseColor("#1A1A2E"))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        })
        card.addView(TextView(ctx).apply {
            text = "详情 ›"; textSize = 13f; setTextColor(Color.parseColor("#E65100"))
            setPadding(dp(8), 0, 0, 0)
            setOnClickListener { onOpenDetail(r) }
        })
        card.addView(TextView(ctx).apply {
            text = "✕"; textSize = 13f; setTextColor(Color.parseColor("#5A6270"))
            setPadding(dp(10), 0, 0, 0)
            setOnClickListener { box.visibility = View.GONE; onClose() }
        })
        box.addView(card)
    }

    /** 打开个股详情（各页统一入口）。 */
    fun openDetail(ctx: Context, r: StockSearchResolver.Result) {
        try {
            val frag = com.chin.stockanalysis.ui.StockDetailFragment.newInstance(r.code, r.name)
            (ctx as? FragmentActivity)?.supportFragmentManager
                ?.beginTransaction()?.replace(android.R.id.content, frag)
                ?.addToBackStack("stock_detail")?.commit()
        } catch (_: Exception) {}
    }

    /**
     * 解析搜索词 → 命中显示卡片 / 未命中提示添加。在 Fragment 的 lifecycleScope 里调用。
     * @param onHit 命中（含用户确认添加）后回调，外部在此调用 renderInto 保存状态
     */
    fun handleQuery(
        query: String, ctx: Context, scope: androidx.lifecycle.LifecycleCoroutineScope,
        onHit: (StockSearchResolver.Result) -> Unit
    ) {
        val q = query.trim()
        if (q.isEmpty()) return
        scope.launch(Dispatchers.IO) {
            val found = StockSearchResolver.resolve(q, ctx)
            withContext(Dispatchers.Main) {
                if (found != null) {
                    onHit(found)
                } else {
                    AlertDialog.Builder(ctx)
                        .setTitle("未找到「$q」")
                        .setMessage("本机与联网都未识别到该股票。仍要把它加入自选并在本页显示吗？")
                        .setPositiveButton("添加") { _, _ ->
                            val bare = q.filter { it.isDigit() }
                            val code = if (bare.length == 6) StockSearchResolver.fullCodeOf(bare) else bare
                            if (code.length >= 6) {
                                val r = StockSearchResolver.Result(code, q)
                                addToWatchlist(r, ctx, scope)
                                onHit(r)
                            } else {
                                Toast.makeText(ctx, "未识别股票代码，无法添加", Toast.LENGTH_SHORT).show()
                            }
                        }
                        .setNegativeButton("取消", null)
                        .show()
                }
            }
        }
    }

    private fun addToWatchlist(r: StockSearchResolver.Result, ctx: Context, scope: androidx.lifecycle.LifecycleCoroutineScope) {
        scope.launch(Dispatchers.IO) {
            try {
                val db = StockDatabase.getInstance(ctx)
                if (db.userWatchlistDao().getByCode(r.code) == null) {
                    db.userWatchlistDao().insertAll(listOf(
                        UserWatchlistEntity(
                            stockCode = r.code, stockName = r.name, source = "sector_search",
                            addedDate = java.time.LocalDate.now().toString(), buyPrice = 0.0,
                            scoreAtAdd = 0, status = "WATCHING", notes = "股池搜索添加"
                        )))
                }
                // 2026-11-19：新增即自动云同步 → PC 自动下载合并进备选池
                com.chin.stockanalysis.cloud.CloudSyncManager.autoSyncWatchlistFromUi(ctx)
            } catch (_: Exception) {}
        }
    }
}
