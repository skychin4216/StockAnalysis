package com.chin.stockanalysis.strategy.trade

import android.content.Context
import com.chin.stockanalysis.stock.database.StockBasicEntity
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.backtest.MathIndicators

/**
 * 主力启动信号（Kotlin 移植，镜像 PC smalltools/_launch_signal.py 技术/资金核心维度）。
 *
 * 维度：位置(低/中/高) + 横盘蓄势(均线粘合) + 放量突破/缩量回踩不破 + 均线多头
 *      + MACD金叉红柱 + 资金(主力在场/OBV/机构吸筹/主力阶段BUILD·WASH·PULL·DUMP)
 *      + 题材代理(个股20日相对强度 vs 上证) + 四维共振闸(技术面/资金面各自过闸)。
 *
 * 说明：PC 端基本面兜底(腾讯PE/东财净利ROE)与真实板块共振(_industry_leader_map)依赖网络/文件，
 * APK 端无该数据源，故按「离线中性」降级（不影响技术内核打分，与 Python 离线回测口径一致）。
 * 真要抬赔率时由云端/后端补这两层，本端只跑可离线复现的技术+资金信号。
 */
object LaunchSignal {

    data class Pick(val name: String, val code: String, val score: Int, val tags: String)

    // —— 权重（镜像 Python DEFAULT_CFG 技术/资金核心）——
    private const val POS_LOW = 14
    private const val POS_MID = 6
    private const val POS_HIGH = -8
    private const val SQUEEZE = 12
    private const val BREAKOUT = 18
    private const val BREAKOUT_ONLY = 8
    private const val HIGH_BREAKOUT_PEN = -6
    private const val MA_BULL = 8
    private const val MACD_CROSS = 12
    private const val MACD_BAR = 6
    private const val MACD_POS = 3
    private const val PULLBACK = 6
    private const val MF_PRESENCE = 10
    private const val MF_PRESENCE_PEN = -10
    private const val OBV = 6
    private const val OBV_DIV = 6
    private const val ACC = 6
    private const val MF_STAGE = 8
    private const val MF_DUMP = -12
    private const val DIST_WARN = -8
    private const val REL_UP = 6
    private const val REL_DOWN = -4
    private const val GATE_TECH = 16
    private const val GATE_CAP = 12

    /** 扫描池（bare 6位代码），返回得分≥40 的候选（按分降序）。 */
    suspend fun scan(
        ctx: Context,
        all: List<StockBasicEntity>,
        pool: Set<String>,
        nameOf: Map<String, String>,
        threshold: Int = 40,
        maxScan: Int = 500
    ): List<Pick> {
        val db = StockDatabase.getInstance(ctx)
        val idxCloses = try {
            db.dailySnapshotDao().getByCode("sh000001", 260).map { it.close }
        } catch (_: Exception) {
            emptyList()
        }
        val out = mutableListOf<Pick>()
        val scanSet = if (pool.size > maxScan) pool.take(maxScan) else pool.toList()
        for (bare in scanSet) {
            val code = all.firstOrNull { it.code.takeLast(6) == bare }?.code ?: continue
            val snaps = try {
                db.dailySnapshotDao().getByCode(code, 260)
            } catch (_: Exception) {
                emptyList<DailySnapshotEntity>()
            }
            if (snaps.size < 60) continue
            val r = score(snaps, idxCloses)
            if (r.score >= threshold) {
                out.add(Pick(nameOf[bare] ?: bare, bare, r.score, r.tags))
            }
        }
        out.sortByDescending { it.score }
        return out.take(30)
    }

    private data class ScoreResult(val score: Int, val resonant: Boolean, val label: String, val tags: String)

    private fun score(snaps: List<DailySnapshotEntity>, idxCloses: List<Double>): ScoreResult {
        val closes = snaps.map { it.close }
        val vols = snaps.map { it.volume.toDouble() }
        var score = 0
        var tech = 0
        var cap = 0
        val tags = mutableListOf<String>()

        // —— 位置（低位优先，高位警惕）——
        val pos = positionOf(closes, 60)
        when (pos) {
            "low" -> { score += POS_LOW; tech += POS_LOW }
            "mid" -> { score += POS_MID; tech += POS_MID }
            else -> { score += POS_HIGH; tech += POS_HIGH }
        }

        // —— 横盘蓄势（均线粘合）——
        if (maSqueeze(closes)) { score += SQUEEZE; tech += SQUEEZE; tags.add("蓄势") }

        // —— 放量突破（量比 + 突破 MA20/MA60/平台）——
        val vr = MathIndicators.volumeRatio(vols.map { it.toLong() }, 5)
        val ma20 = ma(closes, 20)
        val ma60 = ma(closes, 60)
        var breakout = false
        if (ma20 > 0 && ma60 > 0 && closes.last() > ma20 && ma20 > ma60) breakout = true
        if (closes.size >= 60 && ma60 > 0 && closes.last() >= closes.takeLast(60).maxOrNull()!! * 0.99) breakout = true
        if (vr >= 1.5 && breakout) {
            if (pos != "high") { score += BREAKOUT; tech += BREAKOUT; tags.add("放量突破") }
            else { score += HIGH_BREAKOUT_PEN; tags.add("高位爆量(风险)") }
        } else if (breakout && pos != "high") { score += BREAKOUT_ONLY; tech += BREAKOUT_ONLY }

        // —— 均线多头 ——
        if (ma20 > 0 && ma60 > 0 && ma20 > ma60 && closes.last() > ma20) {
            score += MA_BULL; tech += MA_BULL; tags.add("多头")
        }

        // —— MACD 金叉红柱 / 红柱放大 ——
        val m = MathIndicators.macd(closes)
        if (closes.size >= 27) {
            val pm = MathIndicators.macd(closes.dropLast(1))
            val cross = pm.first <= pm.second && m.first > m.second
            when {
                cross && m.third > 0 -> { score += MACD_CROSS; tech += MACD_CROSS; tags.add("MACD金叉") }
                m.third > 0 && m.third >= 0 -> { score += MACD_BAR; tech += MACD_BAR; tags.add("红柱") }
                m.third > 0 -> { score += MACD_POS; tech += MACD_POS }
            }
        }

        // —— 缩量回踩不破（突破后近5日量缩且价在 MA20 上；仅低位/中位有效）——
        if (vols.size >= 10 && ma20 > 0 && pos != "high") {
            val recent = vols.takeLast(5).average()
            val prev = vols.take(vols.size - 5).takeLast(5).average()
            if (prev > 0 && recent <= prev * 1.1 && closes.last() >= ma20 * 0.97) {
                score += PULLBACK; tech += PULLBACK; tags.add("缩量不破")
            }
        }

        // —— 资金面：主力在场（量价代理）——
        val mp = mainForcePresence(closes, vols)
        when (mp) {
            "在场" -> { score += MF_PRESENCE; cap += MF_PRESENCE }
            "派发" -> { score += MF_PRESENCE_PEN; cap += MF_PRESENCE_PEN }
        }

        // —— 资金面：OBV ——
        val obv = obvSeries(closes, vols)
        if (obv.size > 20 && obv.last() > obv[obv.size - 21]) { score += OBV; cap += OBV; tags.add("OBV↑") }
        if (obvDivergence(closes, obv) == "bottom") { score += OBV_DIV; cap += OBV_DIV; tags.add("底背离") }

        // —— 资金面：机构吸筹（VWAP 代理）——
        val vwap = vwapOf(closes, vols, 120)
        if (vwap > 0 && closes.last() >= vwap * 0.95 && closes.last() <= vwap * 1.05 && mp == "在场") {
            score += ACC; cap += ACC; tags.add("吸筹")
        }

        // —— 资金面：主力阶段（轻量代理）——
        val stage = mainForceStage(closes, vols, obv)
        if (stage in listOf("BUILD", "WASH", "PULL")) { score += MF_STAGE; cap += MF_STAGE; tags.add(stage) }
        if (stage == "DUMP") { score += MF_DUMP; cap += MF_DUMP; tags.add("派发") }

        // —— 派发预警（近60日高位且量能放大但价不新高）——
        if (closes.size >= 60) {
            val hi60 = closes.takeLast(60).maxOrNull() ?: 0.0
            val lo60 = closes.takeLast(60).minOrNull() ?: 0.0
            val atHigh = hi60 > 0 && lo60 > 0 && closes.last() >= hi60 * 0.97
            if (atHigh && vr >= 2.0 && closes.last() < hi60) { score += DIST_WARN; cap += DIST_WARN; tags.add("高位派发") }
        }

        // —— 题材代理：相对强度 vs 上证 ——
        val n = minOf(closes.size, idxCloses.size)
        if (n >= 60) {
            val cc = closes.takeLast(n)
            val ic = idxCloses.takeLast(n)
            val bc = cc[cc.size - 60]
            val bi = ic[ic.size - 60]
            if (bc > 0 && bi > 0) {
                val rs = (cc.last() / bc - 1) - (ic.last() / bi - 1)
                if (rs > 0.05) { score += REL_UP; cap += REL_UP; tags.add("强于大盘") }
                else if (rs < -0.05) score += REL_DOWN
            }
        }

        score = score.coerceIn(0, 100)
        val resonant = tech >= GATE_TECH && cap >= GATE_CAP
        val label = if (score >= 60 && resonant) "🚀启动共振" else if (score >= 40) "🔍蓄势" else "—"
        return ScoreResult(score, resonant, label, tags.joinToString("·"))
    }

    // ── 辅助指标 ──
    private fun ma(closes: List<Double>, k: Int): Double =
        if (closes.size >= k) closes.takeLast(k).average() else 0.0

    private fun positionOf(closes: List<Double>, n: Int): String {
        if (closes.size < n) return "mid"
        val w = closes.takeLast(n)
        val hi = w.maxOrNull() ?: 0.0
        val lo = w.minOrNull() ?: 0.0
        if (hi <= lo) return "mid"
        val pct = (closes.last() - lo) / (hi - lo)
        return when {
            pct < 0.33 -> "low"
            pct > 0.66 -> "high"
            else -> "mid"
        }
    }

    private fun maSqueeze(closes: List<Double>): Boolean {
        if (closes.size < 60) return false
        val mas = listOf(ma(closes, 5), ma(closes, 10), ma(closes, 20), ma(closes, 60)).filter { it > 0 }
        if (mas.size < 3) return false
        val mx = mas.maxOrNull()!!
        val mn = mas.minOrNull()!!
        return (mx - mn) / mn < 0.03
    }

    private fun obvSeries(closes: List<Double>, vols: List<Double>): List<Double> {
        val out = mutableListOf(0.0)
        for (i in 1 until closes.size) {
            val sign = when {
                closes[i] > closes[i - 1] -> 1.0
                closes[i] < closes[i - 1] -> -1.0
                else -> 0.0
            }
            out.add(out.last() + sign * vols[i])
        }
        return out
    }

    private fun obvDivergence(closes: List<Double>, obv: List<Double>): String {
        if (closes.size < 20 || obv.size < 20) return ""
        val c = closes.takeLast(20)
        val o = obv.takeLast(20)
        val priceDown = c.last() < c.first()
        val obvUp = o.last() > o.first()
        return if (priceDown && obvUp) "bottom" else ""
    }

    private fun vwapOf(closes: List<Double>, vols: List<Double>, n: Int): Double {
        val w = (closes zip vols).takeLast(n)
        val sv = w.sumOf { it.second }
        if (sv <= 0) return 0.0
        val num = w.sumOf { it.first * it.second }
        return num / sv
    }

    /** 主力在场（量价代理）：近5日均量>近15日均量且价在20日线上=在场；量爆但价不涨=派发。 */
    private fun mainForcePresence(closes: List<Double>, vols: List<Double>): String {
        if (closes.size < 20 || vols.size < 20) return "—"
        val v5 = vols.takeLast(5).average()
        val v20 = vols.take(vols.size - 5).takeLast(15).average()
        val up = closes.last() > closes.takeLast(20).average()
        return when {
            v20 > 0 && v5 > v20 * 1.1 && up -> "在场"
            v20 > 0 && v5 > v20 * 1.5 && !up -> "派发"
            else -> "—"
        }
    }

    /** 主力阶段（轻量代理）：趋势+量+OBV 判定 BUILD/WASH/PULL/DUMP。 */
    private fun mainForceStage(closes: List<Double>, vols: List<Double>, obv: List<Double>): String {
        if (closes.size < 60) return "NONE"
        val ma20 = ma(closes, 20)
        val ma60 = ma(closes, 60)
        val upTrend = ma20 > ma60 && closes.last() > ma20
        val obvUp = obv.size > 20 && obv.last() > obv[obv.size - 21]
        val volUp = vols.takeLast(5).average() > vols.take(vols.size - 5).takeLast(15).average()
        val atHigh = closes.last() >= closes.takeLast(60).maxOrNull()!! * 0.97
        return when {
            atHigh && volUp && !upTrend -> "DUMP"
            upTrend && volUp && obvUp -> "PULL"
            upTrend && !volUp -> "WASH"
            !upTrend && volUp -> "BUILD"
            else -> "NONE"
        }
    }
}
