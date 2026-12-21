package com.chin.stockanalysis.strategy.dragon

import com.chin.stockanalysis.stock.data.sources.EastMoneyHotSectorSource.LeaderStock
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.trade.FirstLimitGate
import kotlin.math.abs

/**
 * ## 龙头节点打分引擎（APK 端镜像）
 *
 * 口径与 PC `smalltools/_dragon_head.py` 一致（方案 `思路/龙头节点选股方案.md` §3.2）：
 *
 *   A 技术突破 3 分：放量破 60 日高 / 阳线实体≥70% 且上影≤15% / 封板确认
 *   B 情绪领先 4 分：板块内涨幅第一 / 有≥3 只跟涨 / 主力净流入+换手充分 / 有连板
 *   C 板块配合 3 分：主线(上涨占比≥70% 且 3日超额>0) / 梯队(涨停≥3 且有 3 板) / 领涨方向一致
 *   一票否决：连续一字板无换手（连板≥2 且 振幅<1.5%）
 *
 * ★「真龙头」判定（用户口径）：大市值老龙头常常滞涨（筹码复杂/套牢盘重/成交量小），
 *   所以真龙头 = 分够 + 情绪强 + 不是滞涨老龙头 + 有换手 + 不是一字板。
 *   板块内排序时 **真龙头永远排第一**，空间龙/高度板不排第一。
 *
 * ★ 回测依据（PC `_dragon_head_bt.py`，2019-2026 / 69829 事件，买 T+1 开盘）：
 *   真龙头 T+5 +1.28% 胜 49.3%；空间龙(3板+) 期内最低 -11.1%；连板 2 板 T+5 -0.31% 胜 41.6%；
 *   均线粘合≤4% T+5 +2.03% 胜 51.3% 回撤 -5.0%（最优可执行买点）→ 见 [planOf]。
 */
object DragonHeadEngine {

    /** 打分结果行 */
    data class Row(
        val code: String,
        val name: String,
        val price: Double,
        val chg: Double,
        val limitDays: Int,
        val amp: Double,
        val tech: Int,
        val emo: Int,
        val sec: Int,
        val score: Int,
        val isBoard: Boolean,       // 当日涨停（本地日线口径）
        val glue: Double?,          // 均线粘合度 %（越小越粘合）
        val c20: Double,            // 20 日涨幅 %
        val mcapYi: Double,
        val veto: Boolean,
        val trueDragon: Boolean,
        val notes: String,
        val preScore: Int = 0,
    ) {
        val kind: String
            get() = when {
                trueDragon -> "🐉真龙头"
                limitDays >= 3 -> "空间龙"
                score <= 5 -> "跟风"
                else -> "备选"
            }
    }

    /** 板块上下文（当日横截面，来自东财板块榜 + 本地日线） */
    data class SectorCtx(
        val upRatio: Double,        // 板块上涨占比 0~1
        val luCnt: Int,             // 板块涨停家数
        val height: Int,            // 板块最高连板
        val ret3: Double,           // 板块近 3 日涨幅 %
        val idxRet3: Double,        // 指数近 3 日涨幅 %
        val medianC20: Double,      // 板块成分 20 日涨幅中位数
    )

    fun isMainBoard(code: String): Boolean {
        // 2026-12-13：统一走 BoardUtils（旧排除法对裸码 300750 漏判）
        return com.chin.stockanalysis.util.BoardUtils.isMainBoard(code)
    }

    /** 涨停/连板统一口径：本地日线判定，替代东财 f192（f192 实为北向持股变动，不是连板数）。 */
    data class LimitInfo(val isBoard: Boolean, val limitDays: Int)

    fun limitInfo(bars: List<DailySnapshotEntity>, code: String): LimitInfo {
        if (bars.size < 2) return LimitInfo(false, 0)
        val lu = FirstLimitGate.luFlags(bars, code)
        var days = 0
        for (i in bars.indices.reversed()) {
            if (lu[i]) days++ else break
        }
        return LimitInfo(lu.lastOrNull() == true, days)
    }

    /** 无本地日线时的降级：按板块阈值判断当日是否涨停（主板 9.7 / 双创 19.5 / 北交 29.5）。 */
    fun isBoardByChange(code: String, chg: Double): Boolean =
        chg >= FirstLimitGate.limitThr(code) - 0.3

    /** 均线粘合度 %：MA5/10/20/60 极差 / 均值。数据不足返回 null。 */
    fun glueOf(bars: List<DailySnapshotEntity>): Double? {
        if (bars.size < 60) return null
        val c = bars.map { it.close }
        val mas = intArrayOf(5, 10, 20, 60).map { w -> c.takeLast(w).average() }
        if (mas.any { it.isNaN() }) return null
        val m = mas.average()
        val hi = mas.maxOrNull() ?: return null
        val lo = mas.minOrNull() ?: return null
        return if (m <= 0) null else (hi - lo) / m * 100.0
    }

    /** 20 日涨幅 % */
    fun chg20Of(bars: List<DailySnapshotEntity>): Double {
        if (bars.size < 21) return 0.0
        val last = bars.last().close
        val prev = bars[bars.size - 21].close
        return if (prev > 0) (last / prev - 1.0) * 100.0 else 0.0
    }

    /**
     * 给一批板块成分打分并排序（真龙头第一，其次分数，最后连板）。
     *
     * @param barsMap 裸码 -> 日线（升序）。取不到的票只用东财横截面字段。
     */
    fun scoreSector(
        leaders: List<LeaderStock>,
        barsMap: Map<String, List<DailySnapshotEntity>>,
        ctx: SectorCtx,
    ): List<Row> {
        if (leaders.isEmpty()) return emptyList()
        val ranked = leaders.sortedByDescending { it.changePercent }
        val rankOf = HashMap<String, Int>()
        ranked.forEachIndexed { i, s -> rankOf[bare(s.code)] = i + 1 }
        val followCnt = leaders.count { it.changePercent >= 5.0 }

        val rows = leaders.map { s ->
            val bars = barsMap[bare(s.code)] ?: emptyList()
            val amp = if (bars.isEmpty()) {
                abs(s.changePercent)
            } else {
                val b = bars.last()
                if (b.close > 0) (b.high - b.low) / b.close * 100.0 else abs(s.changePercent)
            }
            val glue = glueOf(bars)
            val c20 = chg20Of(bars)
            val sb = StringBuilder()

            // ── A 技术突破 3 分 ──
            var tech = 0
            if (bars.size >= 61) {
                val last = bars.last()
                val prevHigh = bars.subList(bars.size - 61, bars.size - 1).maxOfOrNull { it.high } ?: 0.0
                val v5 = bars.subList(bars.size - 6, bars.size - 1).map { it.volume }.average()
                if (prevHigh > 0 && last.close >= prevHigh && v5 > 0 && last.volume >= 2.0 * v5) {
                    tech++; sb.append("放量破60日高 ")
                }
                val rng = last.high - last.low
                if (rng > 0) {
                    val body = (last.close - last.open) / rng
                    val upper = (last.high - last.close) / rng
                    if (body >= 0.70 && upper <= 0.15) { tech++; sb.append("实体强 ") }
                }
            }
            if (s.isBoard || s.limitDays >= 1) { tech++; sb.append("封板 ") }

            // ── 一票否决：连续一字板无换手 ──
            val veto = s.limitDays >= 2 && amp > 0 && amp < 1.5
            if (veto) sb.append("⛔一字板无换手 ")

            // ── B 情绪领先 4 分 ──
            var emo = 0
            val rk = rankOf[bare(s.code)] ?: 99
            if (rk == 1) { emo++; sb.append("板块第一 ") }
            if (followCnt >= 3 && rk <= 2) { emo++; sb.append("带${followCnt}只跟涨 ") }
            if (s.mainNetInflow > 0 && s.turnoverRate >= 2.0) { emo++; sb.append("主力流入+换手足 ") }
            if (s.limitDays >= 1) { emo++; sb.append("${s.limitDays}板 ") }

            // ── C 板块配合 3 分 ──
            var sec = 0
            if (ctx.upRatio >= 0.70 && ctx.ret3 > ctx.idxRet3) { sec++; sb.append("主线 ") }
            if (ctx.luCnt >= 3 && ctx.height >= 3) { sec++; sb.append("梯队完整 ") }
            if (rk <= 3) { sec++; sb.append("领涨方向 ") }

            // ── 真龙头修正（老龙头滞涨扣分）──
            var score = tech + emo + sec
            var lagging = false
            if (s.marketCap >= 1200 && c20 < ctx.medianC20) {
                score -= 1; lagging = true; sb.append("老龙头滞涨 ")
            }
            // 2026-12-21：预封板龙头特征（镜像 PC limit_streak3_pattern，首次涨停前5~10日）
            val pre = runCatching { PrelimitScore.score(bars, DragonHeadEngine.fullCode(s.code)) }
                .getOrElse { PrelimitScore.Result(0, emptyList()) }
            if (pre.score >= 85) score += 1
            if (pre.score >= 75) sb.append("预封板${pre.score} ")
            val trueDragon = score >= 7 && emo >= 3 && !veto && amp >= 2.0 &&
                s.turnoverRate >= 2.0 && !lagging
            Row(
                code = bare(s.code), name = s.name, price = s.price, chg = s.changePercent,
                limitDays = s.limitDays, amp = amp, tech = tech, emo = emo, sec = sec,
                score = score, isBoard = s.isBoard || s.limitDays > 0, glue = glue, c20 = c20, mcapYi = s.marketCap,
                veto = veto, trueDragon = trueDragon, notes = sb.toString().trim(),
                preScore = pre.score,
            )
        }
        return rows.sortedWith(
            compareByDescending<Row> { it.trueDragon }
                .thenByDescending { it.score }
                .thenByDescending { it.preScore }
                .thenByDescending { it.limitDays }
                .thenByDescending { it.chg }
        )
    }

    /**
     * 短线执行建议（回测口径）：
     *   · 粘合≤4% → 低吸（不打高开）：T+5 +2.03%/胜 51.3%/回撤 -5.0%，最优可执行买点
     *   · 真龙头   → 回踩低吸，别追涨
     *   · 连板≥2   → 只在情绪主升期轻仓，否则放弃（2 板期望 -0.31%）
     */
    fun planOf(r: Row, phase: String): String = when {
        r.veto -> "放弃(一字板开板即踩踏)"
        r.limitDays >= 2 && phase != "主升" -> "放弃(非主升期追板，回测期望为负)"
        r.glue != null && r.glue <= 4.0 -> "低吸(不打高开)"
        r.trueDragon -> "回踩低吸·可小仓"
        r.limitDays >= 2 -> "轻仓打板(只看主升期)"
        else -> "观察"
    }

    /** 裸码（去掉 sh/sz/bj 前缀） */
    fun bare(code: String): String {
        var c = code.trim().lowercase()
        if (c.length > 6 && (c.startsWith("sh") || c.startsWith("sz") || c.startsWith("bj"))) {
            c = c.substring(2)
        }
        return c
    }

    /** 裸码 → 全码 */
    fun fullCode(code: String): String {
        val s = code.trim().lowercase()
        if (s.length > 6) return s
        if (s.length != 6 || !s.all { it.isDigit() }) return s
        return when (s[0]) {
            in "56" -> "sh$s"
            in "013" -> "sz$s"
            '4', '8', '9' -> "bj$s"
            else -> "sz$s"
        }
    }

    /** 情绪阶段代理（个股级）：连板高度 + 涨停数，用于决定「能不能追板」。 */
    fun phaseOf(luCnt: Int, height: Int): String = when {
        height >= 4 && luCnt >= 12 -> "主升"
        height <= 2 && luCnt <= 4 -> "冰点"
        luCnt >= 20 && height >= 4 -> "高潮"
        else -> "分歧"
    }
}
