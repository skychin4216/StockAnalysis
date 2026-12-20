package com.chin.stockanalysis.strategy.trade

import android.graphics.Color
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.TextView
import androidx.fragment.app.Fragment
import androidx.lifecycle.lifecycleScope
import com.chin.stockanalysis.strategy.trade.ui.QuantUiKit
import com.chin.stockanalysis.strategy.trade.ui.ResonanceAmbushKit
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

/**
 * ## 🔥 共振埋伏（2026-11-16）— 雷达第 6 个子页签
 *
 * 强共振买入但股价没涨的埋伏清单，扫描器/面板与股池四页签「埋伏」按钮共用
 * [ResonanceAmbushKit]（单一来源）。只扫本机 daily_snapshot，不读 PC 名单。
 */
class ResonanceAmbushFragment : Fragment() {

    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#0E1116"))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.MATCH_PARENT
            )
        }
        val tip = TextView(ctx).apply {
            text = "🔥 共振埋伏 · 只看当天：「≥${ResonanceAmbushKit.MIN_RESONANCE}信号共振买、且无卖出信号」· 不考虑是否已涨"
            textSize = 11f; setTextColor(Color.parseColor("#90A4AE"))
            setPadding(QuantUiKit.dp(ctx, 12), QuantUiKit.dp(ctx, 10),
                QuantUiKit.dp(ctx, 12), QuantUiKit.dp(ctx, 4))
        }
        root.addView(tip)

        val status = TextView(ctx).apply {
            text = "⏳ 扫描本机全池…"
            textSize = 12f; setTextColor(Color.parseColor("#FFB74D"))
            setPadding(QuantUiKit.dp(ctx, 12), QuantUiKit.dp(ctx, 6),
                QuantUiKit.dp(ctx, 12), QuantUiKit.dp(ctx, 6))
        }
        root.addView(status)

        val host = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
            )
        }
        root.addView(host)

        fun load() {
            status.text = "⏳ 扫描本机全池当日强共振信号…"
            host.removeAllViews()
            viewLifecycleOwner.lifecycleScope.launch {
                val r = ResonanceAmbushKit.scan(ctx)
                if (!isAdded) return@launch
                status.text = "🔥 ${r.note}"
                host.addView(
                    ResonanceAmbushKit.buildPanel(ctx, r,
                        onOpen = { h ->
                            if (h.price <= 0) {
                                android.widget.Toast.makeText(ctx, "本机无 ${h.name} 日线，请先下拉或到远程补数", android.widget.Toast.LENGTH_SHORT).show()
                            } else {
                                com.chin.stockanalysis.ui.StockDetailNavigator.navigateFromFragment(
                                    this@ResonanceAmbushFragment, h.code, h.name, h.price, h.latestGainPct)
                            }
                        },
                        onAdd = { h -> ResonanceAmbushKit.addToWatchlist(ctx, this@ResonanceAmbushFragment, h, afterAdded = { load() }) }
                    ),
                    LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
                    )
                )
            }
        }
        load()
        // 2026-12-15 用户口径：后台每 3 分钟跑一次埋伏，把「选到票的分钟」记进分时列。
        // 页面开着时顺带刷新 UI；页面关掉后后台仍扫（只更新落盘的首次命中时刻，不碰 UI）。
        if (bgJob == null) {
            bgJob = com.chin.stockanalysis.daemon.AutoPickDaemon.scope(ctx).launch {
                while (isActive) {
                    delay(AMBUSH_INTERVAL_MS)
                    val cal = java.util.Calendar.getInstance()
                    val hm = cal.get(java.util.Calendar.HOUR_OF_DAY) * 60 +
                        cal.get(java.util.Calendar.MINUTE)
                    val day = cal.get(java.util.Calendar.DAY_OF_WEEK)
                    if (day == java.util.Calendar.SATURDAY || day == java.util.Calendar.SUNDAY) continue
                    // 2026-12-15 用户口径：后台 8:00~16:00 自动运行（比交易时段宽，覆盖盘前/盘后）
                    if (hm !in (8 * 60)..(16 * 60)) continue   // 8:00~16:00 之外不空转
                    if (isAdded && view != null) {
                        view?.post { if (isAdded) load() }      // 回主线程，避免碰 viewLifecycleOwner 崩
                    } else {
                        runCatching { ResonanceAmbushKit.scan(ctx.applicationContext) }
                    }
                }
            }
        }
        return root
    }

    override fun onDestroyView() {
        // 不取消 bgJob（应用级常驻）；viewLifecycleOwner 的 UI job 会随视图自动取消
        super.onDestroyView()
    }

    companion object {
        private const val AMBUSH_INTERVAL_MS = 3 * 60 * 1000L
        private var bgJob: Job? = null
    }
}
