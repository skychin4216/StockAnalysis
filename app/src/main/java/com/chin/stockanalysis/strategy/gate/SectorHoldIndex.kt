package com.chin.stockanalysis.strategy.gate

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase

/**
 * ## 「持仓成分」板块判定（2026-11-14，股池四页共用）
 *
 * 股池 → 龙头 / 行业 / 概念 三页的公共控制条里有一组互斥 tab：
 * **持仓成分**（只留含持仓股的板块）/ **埋伏**（全部板块）。
 * 判定口径只在这里实现一次，禁止各页手搓（走形风险）。
 *
 * 数据优先级（均为本机已有文件，零网络）：
 *  ① `board_pos_map.json`（[BoardPosGate]）：`codes[code].boards` = 该票所属板块名，
 *     覆盖 5000+ 只，是「股票 → 板块」最完整的映射；
 *  ② `filesDir/sector_leaders_cache.json`（龙头页白天抓过的板块成分 BK→Top20）：
 *     映射文件缺失时用它反查「持仓股出现在哪些板块的成分里」。
 *
 * 取不到任何数据 → 返回空集合，页面据此提示「未下载板块映射」，绝不臆造。
 */
object SectorHoldIndex {

    /** `sh600141` / `600141` → `600141`。 */
    fun bare(code: String): String {
        val c = code.trim().lowercase()
        return if (c.length > 6 && (c.startsWith("sh") || c.startsWith("sz") || c.startsWith("bj"))) {
            c.substring(2)
        } else c
    }

    /** 实仓持仓裸码集合（无持仓 → 空集）。 */
    suspend fun holdCodes(ctx: Context): Set<String> = runCatching {
        StockDatabase.getInstance(ctx.applicationContext).realPositionDao().getAllActive()
            .map { bare(it.stockCode) }
            .filter { it.length == 6 && it.all { ch -> ch.isDigit() } }
            .toSet()
    }.getOrDefault(emptySet())

    /** 持仓股所属板块名集合（空集 = 无数据/无持仓）。 */
    fun holdBoards(ctx: Context, holds: Set<String>): Set<String> {
        if (holds.isEmpty()) return emptySet()
        val out = LinkedHashSet<String>()
        for (h in holds) {
            val info = BoardPosGate.info(ctx, h) ?: continue
            info.boards.filter { it.isNotBlank() }.forEach { out.add(it) }
        }
        if (out.isEmpty()) out.addAll(SectorLeaderCache.boardNamesOf(ctx, holds))
        return out
    }

    /**
     * 数据是否可用（决定页面提示语）。
     * 注意：有持仓但没有一份映射 → false，页面要明说「未下载板块位置映射」。
     */
    fun ready(ctx: Context, holds: Set<String>): Boolean {
        if (holds.isEmpty()) return false
        if (holds.any { BoardPosGate.info(ctx, it) != null }) return true
        return SectorLeaderCache.exists(ctx)
    }
}
