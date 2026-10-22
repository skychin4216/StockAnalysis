package com.chin.stockanalysis.strategy.trade

import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.ScrollView
import androidx.fragment.app.Fragment
import com.chin.stockanalysis.strategy.trade.ui.EtfStrategyLabPanel

/**
 * 基金选股思路实验室（2026-10-21 从「ETF 选股思路实验室」按钮升级为独立页签）。
 *
 * 与 ETF 页（[EtfDipFragment]，从 ETF 持仓前10 找可买股票）区分：
 * 本页专门「选 ETF / 基金」本身（五条件选股 + 买卖/做T + 回测 + 拟合修正）。
 * 内容全部由 [EtfStrategyLabPanel] 统一构件渲染。
 */
class EtfFundLabFragment : Fragment() {
    override fun onCreateView(
        inflater: LayoutInflater, container: ViewGroup?, savedInstanceState: Bundle?
    ): View {
        val ctx = requireContext()
        val scroll = ScrollView(ctx).apply {
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT
            )
        }
        if (isAdded) scroll.addView(EtfStrategyLabPanel.buildView(this))
        return scroll
    }
}
