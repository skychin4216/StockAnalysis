package com.chin.stockanalysis.strategy.trade

import com.chin.stockanalysis.strategy.HoldingPeriod

/**
 * ## 基金量化 Tab — 与短线/中线/长线 统一构造 UI（复用 QuantFragmentBase 共享构件）
 *
 * 选股逻辑：etf_five_condition usecase（复用 etf_pure_screen 五条件：
 * RS绿转红 + MACD金叉 + OBV>MA20 + RSI6∈[30,55] + 距250日高回撤∈[0.35,0.65]），
 * 选中后由 runDagPipeline → SimulatedPickEngine.refine 落「FundQuant」隔离账户建仓。
 *
 * 2026-10-24：原 EtfFundLabFragment（EtfStrategyLabPanel 五段式面板）下线，
 * 改与本页统一 UI（不再有 编辑参数/恢复默认/重跑/做T信号/回测/拟合/运行日志 区块）。
 */
class FundQuantFragment : QuantFragmentBase() {
    /** 周期独立账户：基金选股模拟买入落到「FundQuant」账户，与三周期/持仓 tab 隔离 */
    override var accountId = "FundQuant"

    override fun getQuantType() = "FundQuant"
    override val positionTitlePrefix = "基金量化"
    override fun getDefaultUseCaseId() = "etf_five_condition"

    override fun onBuildClick(saveAsAiOnly: Boolean) {
        runDagPipeline(
            holdingPeriod = HoldingPeriod.LONG,
            useCaseId = pendingUseCaseId ?: "etf_five_condition",
            orderType = "etf",
            importDays = 250,
            titlePrefix = "基金",
            saveAsAiOnly = saveAsAiOnly,
            seedStageOutputs = pendingSeedStageOutputs,
            parallelMode = pendingParallelMode
        )
    }

    override fun onFittingClick() {
        showFittingParamsReport(titlePrefix = "基金", periodLabel = "年线级")
    }

    override fun onBacktrackClick() {
        runHistoricalBacktrack(holdingPeriod = null, tradingDays = 30, titlePrefix = "基金")
    }

    override fun onClearClick() = clearData()

    // ── buildUI：与短线/中线/长线 完全一致的共享构件 ──
    override fun buildUI() {
        addTitleRow("📊 基金量化选股", textSize = 16f)
        rootLayout.addView(createButtonRow())
        rootLayout.addView(createExecLogPanel())
        addSeparator()
        rootLayout.addView(createContentScrollArea())
    }

    override fun getPeriodTipText(): String = "📊 ETF/基金 五条件共振 · 底仓+做T | 最多5只"

    // 2026-10-24：基金页不再展示周期窗口行（与短线页同构，逻辑由 usecase 内部五条件判定）
    override fun getPeriodOptions(): List<Pair<Int, String>> = emptyList()

    override fun getSelectedPeriod(): Int = 0
    override fun applySelectedPeriod(period: Int) {}

    /** 供外部调用的自动触发 Pipeline */
    override fun autoRunPipeline(saveAsAiOnly: Boolean) {
        if (buildBtn.isEnabled) onBuildClick(saveAsAiOnly)
    }
}
