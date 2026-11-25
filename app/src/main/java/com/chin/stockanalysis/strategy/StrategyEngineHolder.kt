package com.chin.stockanalysis.strategy

import android.content.Context
import com.chin.stockanalysis.stock.data.StockDataSourceFactory
import com.chin.stockanalysis.strategy.data.StockScreener
import com.chin.stockanalysis.strategy.strategies.*

/**
 * ## 策略引擎单例持有者
 *
 * 整个 App 共享一个 [StrategyEngine] 实例，
 * 策略注册、启用状态、开启/关闭状态在两个 Tab 之间共享。
 *
 * ### 使用方式
 * ```kotlin
 * // Application.onCreate() 或第一个 Fragment 创建时
 * StrategyEngineHolder.init(context)
 *
 * // 任意位置获取
 * val engine = StrategyEngineHolder.get()
 * ```
 */
object StrategyEngineHolder {
    @Volatile
    private var engine: StrategyEngine? = null

    /**
     * 初始化全局引擎（只执行一次）
     */
    @Synchronized
    fun init(context: Context) {
        if (engine != null) return
        val repo = StockDataSourceFactory.createDefaultRepository(context.applicationContext)
        val screener = StockScreener(repo, context.applicationContext)
        // 2026-11-26 用户定稿：删除11个旧短线策略（放量突破/高开高走/早盘追涨/龙头轮动/
        // 板块轮动/热点驱动/尾盘低吸/情绪周期/换手活跃/K线形态/趋势加减分），
        // 它们的功能已由 WBO 主战场 + 股池龙头/行业/概念页覆盖。只保留中长线策略。
        engine = StrategyEngine(context.applicationContext, screener).apply {
            registerStrategy(MovingAverageStrategy(screener))
            registerStrategy(LowValuationStrategy(screener))
            registerStrategy(BollingerBandStrategy(screener))
            registerStrategy(RSIDivergenceStrategy(screener))
            registerStrategy(FundamentalFilterStrategy(screener))
            registerStrategy(AIPredictionStrategy(context.applicationContext))
            registerStrategy(InstitutionalAccumulationStrategy(screener))
            registerStrategy(MoatLeaderStrategy(screener))
            registerStrategy(TrendFollowingStrategy(context.applicationContext, screener))
            registerStrategy(CyclicalLowPositionStrategy(context.applicationContext, screener))
            registerStrategy(StrictSelectionStrategy(screener, context.applicationContext))
            registerStrategy(InstitutionalIntentStrategy(screener, context.applicationContext))
            // 启动时清理过期信号缓存
            cleanExpiredResults()
        }
    }

    /**
     * 获取全局引擎实例
     * @throws IllegalStateException 如果尚未初始化
     */
    fun get(): StrategyEngine = engine ?: throw IllegalStateException("StrategyEngineHolder 尚未初始化，请先调用 init()")
}