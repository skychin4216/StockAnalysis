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
 * 与 PC `core/trading/_kline_store.sanitize_snaps` 同口径：
 *  ① 整根异常（close 跳变>8倍）→ 该行视为脏，返回时剔除；
 *  ② 局部异常（high 偏离 close>21% / low<close*0.79）→ 钳到 close；
 *  ③ 正常数据原样返回（零拷贝，无性能损耗）。
 */
object DailySnapshotSanitizer {

    /** 消毒一份快照列表（升序），返回新列表或原对象（无需修正时）。纯内存，不写库。 */
    fun sanitize(snaps: List<DailySnapshotEntity>): List<DailySnapshotEntity> {
        if (snaps.size < 3) return snaps
        var out: MutableList<DailySnapshotEntity>? = null
        var prev = 0.0
        for (i in snaps.indices) {
            val s = snaps[i]
            val c = s.close
            val extreme = prev > 0 && c > 0 && (c / prev > 5 || c / prev < 0.2)
            val hiBad = c > 0 && s.high > c * 1.21
            val loBad = c > 0 && s.low > 0 && s.low < c * 0.79
            val bad = extreme || hiBad || loBad
            if (!bad) {
                out?.add(s)
                if (c > 0) prev = c
                continue
            }
            if (out == null) out = snaps.subList(0, i).toMutableList()
            if (extreme) {
                // 整根离群：跳过该根（不加入 out），prev 保持前收（防雪崩）
                continue
            }
            // 局部离群：钳 high/low 到 close 后保留
            val safe = out as MutableList<DailySnapshotEntity>   // 上面已确保非 null
            safe.add(s.copy(
                high = if (hiBad) c else s.high,
                low = if (loBad) c else s.low))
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
