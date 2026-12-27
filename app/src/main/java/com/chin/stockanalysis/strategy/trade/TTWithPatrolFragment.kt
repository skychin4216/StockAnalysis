package com.chin.stockanalysis.strategy.trade

import android.graphics.Color
import android.os.Bundle
import android.view.Gravity
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.TextView
import androidx.fragment.app.Fragment

// 固定容器 id：跨重建稳定，避免 childFragment 恢复时找不到容器；不依赖 View.generateViewId
private const val TT_HOST_ID = 0x00A10001

/**
 * 做T 复合页（2026-12-27，持仓 6 页 → 5 页）：
 *   顶部二级切换「做T信号 | 做T巡诊」，把原独立「做T巡诊」并入「做T」。
 *   两个子页逻辑完全复用 SignalWorkbenchFragment(filter=tt) 与 TPatrolFragment。
 */
class TTWithPatrolFragment : Fragment(), WorkbenchRefreshable {
    private lateinit var btnSignal: TextView
    private lateinit var btnPatrol: TextView
    private lateinit var host: LinearLayout
    private var showingPatrol = false

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    override fun onCreateView(inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?): View {
        val ctx = requireContext()
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.parseColor("#F5F6F8"))
        }
        val bar = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.WHITE)
            elevation = 2f
        }
        fun tab(text: String, on: Boolean): TextView = TextView(ctx).apply {
            this.text = text
            textSize = 11f
            gravity = Gravity.CENTER
            setPadding(dp(10), dp(7), dp(10), dp(7))
            setTextColor(Color.parseColor(if (on) "#E65100" else "#999999"))
            isClickable = true
            layoutParams = LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f)
        }
        btnSignal = tab("做T信号", true)
        btnPatrol = tab("做T巡诊", false)
        btnSignal.setOnClickListener { show(false) }
        btnPatrol.setOnClickListener { show(true) }
        bar.addView(btnSignal)
        bar.addView(btnPatrol)
        root.addView(bar)
        host = LinearLayout(ctx).apply {
            id = TT_HOST_ID
            orientation = LinearLayout.VERTICAL
        }
        host.layoutParams = LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f)
        root.addView(host)
        if (savedInstanceState == null) show(false)
        return root
    }

    private fun show(patrol: Boolean) {
        showingPatrol = patrol
        btnSignal.setTextColor(Color.parseColor(if (patrol) "#999999" else "#E65100"))
        btnPatrol.setTextColor(Color.parseColor(if (patrol) "#E65100" else "#999999"))
        val frag: Fragment = if (patrol) TPatrolFragment() else SignalWorkbenchFragment().apply {
            arguments = Bundle().apply {
                putBoolean("signal_only", true)
                putString("signal_filter", "tt")
            }
        }
        val tag = if (patrol) "tt_patrol" else "tt_signal"
        childFragmentManager.beginTransaction().replace(host.id, frag, tag).commitNowAllowingStateLoss()
    }

    override fun refreshWorkbench() {
        val tag = if (showingPatrol) "tt_patrol" else "tt_signal"
        (childFragmentManager.findFragmentByTag(tag) as? WorkbenchRefreshable)?.refreshWorkbench()
    }
}
