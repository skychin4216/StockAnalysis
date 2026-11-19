package com.chin.stockanalysis.util

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity

/**
 * 日线快照消毒（2026-11-20）：所有读 daily_snapshot 算指标/ATR/共振的消费端统一入口。
 *
 * 根因：平安银行 sz000001 的 11-13 被串码写成上证指数数据（high/close≈3634，正常≈12），
 * 未消毒直接算 ATR → 4320%、共振 → 假信号。此前 sanitizeOutliers 只存在于 StockDetailFragment
 * 且只看 close，埋伏页/做T信号/自选页/风控都读原始表。下沉到公共层一次修复所有链路。
 *
 * 与 PC `smalltools/_kline_store.sanitize_snaps` 严格同口径（2026-11-20 统一）：
 *  ① close 跳变>21%（涨跌停极限）→ OHLC 全压回前收；极端(>5倍)→ 视为脏点剔除且 prev 不更新（防雪崩）；
 *  ② high 偏离锚>21% / low<锚*0.79 / open 越界 → 钳到锚；
 *  ③ 正常数据原样返回（零拷贝，无性能损耗）。
 */
object DailySnapshotSanitizer {
    private const val MAX_CHG = 0.21   // 与 PC MAX_DAY_CHG 一致

    /** 消毒一份快照列表（升序），返回新列表或原对象（无需修正时）。纯内存，不写库。 */
    fun sanitize(snaps: List<DailySnapshotEntity>): List<DailySnapshotEntity> {
        if (snaps.size < 3) return snaps
        var out: MutableList<DailySnapshotEntity>? = null
        var prev = 0.0
        for (i in snaps.indices) {
            val s = snaps[i]
            val c = s.close
            val jumped = prev > 0 && c > 0 && kotlin.math.abs(c / prev - 1) > MAX_CHG
            val extreme = jumped && (c / prev > 5 || c / prev < 0.2)
            val anchor = if (jumped) prev else c
            val hiBad = anchor > 0 && s.high > anchor * (1 + MAX_CHG)
            val loBad = anchor > 0 && s.low > 0 && s.low < anchor * (1 - MAX_CHG)
            val opBad = anchor > 0 && s.open > 0 &&
                (s.open > anchor * (1 + MAX_CHG) || s.open < anchor * (1 - MAX_CHG))
            if (!jumped && !hiBad && !loBad && !opBad) {
                out?.add(s)
                if (c > 0) prev = c
                continue
            }
            if (out == null) out = snaps.subList(0, i).toMutableList()
            if (extreme) {
                // 极端脏点（如12→3634）：剔除该根，prev 保持前收（防雪崩）
                continue
            }
            val a = if (anchor > 0) anchor else c
            val fixed = if (jumped) {
                s.copy(open = a, high = a, low = a, close = a)
            } else {
                s.copy(
                    open = if (opBad) a else s.open,
                    high = if (hiBad) a else s.high,
                    low = if (loBad) a else s.low)
            }
            (out as MutableList<DailySnapshotEntity>).add(fixed)
            // 温和跳变接受新台阶（复权切换）；极端时 prev 已在 extreme 分支保持
            if (c > 0) prev = c
        }
        return out ?: snaps
    }

    /** 从 DAO 读取并消毒（IO 线程调用）。 */
    suspend fun load(ctx: Context, code: String, limit: Int = 500): List<DailySnapshotEntity> {
        val raw = StockDatabase.getInstance(ctx.applicationContext)
            .dailySnapshotDao().getByCode(code, limit).sortedBy { it.date }
        return sanitize(raw)
    }
}
