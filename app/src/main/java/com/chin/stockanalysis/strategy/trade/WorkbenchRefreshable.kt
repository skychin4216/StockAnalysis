package com.chin.stockanalysis.strategy.trade

/**
 * 工作台子页刷新接口。
 * 各子 Fragment 实现后，「我的工作台」顶部 ⟳ 刷新按钮即可重跑当前激活的子页
 * （选股 / 做T / 解套 / 回测 / 统计 / 持仓 / 抄底 / SSA / 通知）。
 * 内联渲染的页面（SSA / 通知 / 抄底 / 选股三周期）由父 Fragment 直接重渲，不走此接口。
 */
interface WorkbenchRefreshable {
    fun refreshWorkbench()
}
