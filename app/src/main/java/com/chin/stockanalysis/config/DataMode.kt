package com.chin.stockanalysis.config

import com.chin.stockanalysis.stock.StockRealtime

/**
 * 全局数据模式开关（2026-10-09）。
 *
 * BACKTEST = 模拟/回溯：离线快照（kline_store / Room dailySnapshot）作为实时价来源，允许免费源。
 * LIVE     = 实盘：只走券商 api（[liveRealtime]），禁止回退离线/免费源（腾讯/新浪/东财）。
 *
 * Kotlin 侧：APK 默认 BACKTEST（APK 不参与实盘报单）；exe(Python) 实盘时由券商 api 注入 [liveRealtime]。
 * Python 侧：core/market_data.py 与 smalltools/_data_mode.py 共用同一开关，保证 exe / smalltool 与实盘一致。
 */
enum class DataMode { BACKTEST, LIVE }

object DataModes {
    var mode: DataMode = DataMode.BACKTEST
    /** LIVE 模式下提供实时价的券商源；BACKTEST 为 null */
    var liveRealtime: (suspend (String) -> StockRealtime)? = null

    fun isLive(): Boolean = mode == DataMode.LIVE

    /**
     * 按模式解析实时价：
     * - LIVE   → 券商实时（未配置则直接报错，绝不回退离线/免费源）
     * - BACKTEST → 离线快照包装（模拟回溯接离线接口）
     *
     * @param latestClose / latestVol 仅 BACKTEST 使用，来自 Room 离线快照末根
     */
    suspend fun resolveRealtime(code: String, latestClose: Double, latestVol: Long): StockRealtime {
        return if (mode == DataMode.LIVE) {
            liveRealtime?.invoke(code)
                ?: error("LIVE 模式未配置券商实时行情源(DataModes.liveRealtime)，禁止回退离线/免费源")
        } else {
            StockRealtime(
                code = code, name = "", price = latestClose, open = 0.0, yestClose = 0.0,
                high = 0.0, low = 0.0, volume = latestVol, amount = 0.0,
                changePercent = 0.0, changeAmount = 0.0, timestamp = 0L
            )
        }
    }
}
