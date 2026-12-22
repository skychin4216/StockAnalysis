package com.chin.stockanalysis.strategy.data

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.ui.TradingDayPickerView
import java.time.format.DateTimeFormatter

/**
 * 统一「本机日线数据新鲜度」闸门（2026-11-12 用户需求：除回测外一律取最新数据）。
 *
 * 口径：
 * - 期望日期 = [TradingDayPickerView.recentTradingDay]（9:30 前回退上一交易日、跳过周末/节假日）
 * - 实际日期 = `daily_snapshot` 全表 MAX(date)（不是单票 MAX，避免个别票有数据就算新鲜）
 * - fresh = 实际 >= 期望
 *
 * 必须区分两类数据，不要混为一谈：
 * ① 日线 / 形态识别 / 选股打分 / 做T区间：必须新鲜到最近交易日，但本质仍是**已收盘日线**，
 *    不能用实时分时替代（形态与振幅需要完整 OHLC）；
 * ② 现价 / 涨跌幅 / 下单成交：必须走腾讯实时接口（TradingApi.RealtimeQuoteProvider），
 *    取不到就拒单，绝不回落昨收（AutoTradeExecutor 已按此实现）。
 *
 * 本闸门只管 ①；② 由 RealtimeQuoteProvider 负责。回测按定义使用历史切片，不适用本闸门。
 */
object DataFreshness {

    data class Status(
        val latest: String?,
        val expected: String,
        val fresh: Boolean,
        val label: String
    )

    /** suspend，需在协程（IO）里调用。失败不抛异常，返回 fresh=false 让调用方决定是否阻断。 */
    suspend fun check(ctx: Context): Status = try {
        val dao = StockDatabase.getInstance(ctx.applicationContext).dailySnapshotDao()
        val latest = runCatching { dao.getAvailableDates(1).firstOrNull() }.getOrNull()
        val expected = TradingDayPickerView.recentTradingDay()
            .format(DateTimeFormatter.ofPattern("yyyy-MM-dd"))
        val fresh = latest != null && latest >= expected
        val label = "📅 数据截至 ${latest ?: "无日线"} · " +
            if (fresh) "✅ 已到最近交易日 $expected"
            else "⚠ 落后（应到 $expected），请到「远程→下载→行情库」或 adb refresh 补线"
        Status(latest, expected, fresh, label)
    } catch (e: Exception) {
        Status(null, "—", false, "⚠ 无法判定日线新鲜度：${e.message}")
    }

    /** 单票新鲜度（2026-11-12）：全表 MAX(date) 会掩盖个别票陈旧，
     *  扫描/详情页展示单票状态前必须用本方法按 code 判定。 */
    suspend fun checkCode(ctx: Context, code: String): Status = try {
        val dao = StockDatabase.getInstance(ctx.applicationContext).dailySnapshotDao()
        val latest = runCatching { dao.getByCode(code, 1).firstOrNull()?.date }.getOrNull()
        val expected = TradingDayPickerView.recentTradingDay()
            .format(DateTimeFormatter.ofPattern("yyyy-MM-dd"))
        val fresh = latest != null && latest >= expected
        Status(latest, expected, fresh,
            if (fresh) "✅ $code 日线到 $latest"
            else "⚠ $code 日线停在 ${latest ?: "无"}（应到 $expected），请下拉刷新或远程下载行情库")
    } catch (e: Exception) {
        Status(null, "—", false, "⚠ 无法判定 $code 日线新鲜度：${e.message}")
    }
}
