package com.chin.stockanalysis.strategy.techsignal

import android.content.Context
import com.chin.stockanalysis.stock.database.StockDatabase
import com.chin.stockanalysis.stock.database.StockNameResolver
import com.chin.stockanalysis.strategy.ResonanceAlgo
import com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity
import com.chin.stockanalysis.strategy.trade.ui.TechChartKit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * WBO 短线选股（Wave + BB + OBV 波谷共振，2026-11-26）。
 * APK 本机算法 = PC _wave_main_battle.py 的 Kotlin 镜像（WboCore.kt），
 * 不再消费 PC 推送候选（用户定稿：APK 端实现一样算法，双端口径一致）。
 *
 * WaveDirection 仅供详情页显示，不参与选股。
 */
object WboShort {

    /** 允许的形态集合（prefs: wbo_schemes，默认 "A"=分形5；2026-12-13 改名后 B=ZigZag）。 */
    private fun wboSchemes(ctx: android.content.Context): Set<String> {
        val raw = ctx.getSharedPreferences("quant_strategy", android.content.Context.MODE_PRIVATE)
            .getString("wbo_schemes", "A") ?: "A"
        return raw.replace(" ", "").split(",").filter { it.isNotBlank() }.map { it.uppercase() }.toSet()
    }


    /**
     * 2026-12-06 用户口径「12.02 有卖出信号、12.04 却还选中连涨四天的票」。
     * 镜像 PC `_wbo_short._sell_conflict / _chase_risk` + WBO_SELL_COOLDOWN / WBO_CHASE_GATE：
     *   sellCooldownMode on=硬否决（默认，A/B 正增量）/ report=标注扣分 / off=关
     *   chaseGateMode    report=标注扣分（默认，A/B n=5 且为负增量）/ on / off
     * 龙头直达路径只豁免「连涨追高」，不豁免清仓级卖出信号。
     */
    var sellCooldownMode: String = "on"
    var chaseGateMode: String = "report"

    /**
     * 2026-12-15 信号日「贴顶闸」（镜像 PC `_wbo_short._pos60_gate_mode / _pos60_range`）。
     *
     * 归因（PC smalltools/bt/loss_attribution.py，141 锚点 / 599 笔）：短线「选到跌的票」的
     * 真实机制是**选到涨太多的票（追高）**——买入日 pos60 贴顶组（85~100）胜 44.0%/PF 1.90，
     * 极低位组（0~30）胜 66.7%/PF 4.46；强势大盘下 81% 的选中票贴顶（跌透时仅 17%）。
     * 现有 chaseRisk 只查**末根**且要求「连涨≥3 日」→ 贴顶票漏过，本闸按**信号日**判定。
     *
     * ⚠ **组合级 A/B 证伪，默认 off**（PC smalltools/wbo/wbo_pos60_gate_prod_bt.py，
     * 921 锚点 / 4232 候选 / 2008-2026）：硬否决 on 轮均 −0.113pp、PF 1.03→1.00；
     * 标注 report 轮均 +0.012pp 但兑现≥3% −1.4pp。原因是**选择效应**（补位票同样差）。
     * 代码与诊断字段保留，阈值可调，供后续复核。
     *   pos60GateMode off=关（默认）/ report=标注扣分 / on=硬否决
     *   pos60GateThr 信号日收盘在近 60 日收盘**区间位置**阈值（0~100）
     */
    var pos60GateMode: String = "off"
    var pos60GateThr: Double = 75.0

    /**
     * i 日（含）收盘在近 60 日收盘**区间位置** 0~100。
     * 镜像 PC `_wbo_short._pos60_range`（同 smalltools/bt/wbo_pos60_gate_bt._pos60_at 口径）。
     * 注意与「距 60 日最高价的百分比」不是同一个量。
     */
    private fun pos60Range(bars: List<DailySnapshotEntity>, i: Int): Double? {
        if (i < 0 || i >= bars.size) return null
        val win = bars.subList(maxOf(0, i - 59), i + 1).map { it.close.toDouble() }.filter { it > 0 }
        if (win.size < 2) return null
        val lo = win.min(); val hi = win.max()
        if (hi <= lo) return 50.0
        return (bars[i].close.toDouble() - lo) / (hi - lo) * 100.0
    }

    /** 买点当日及之后又出现主战场卖点 → 返回卖点日期（卖出信号冷却）。 */
    private fun sellConflict(bars: List<DailySnapshotEntity>, hit: Int): String? {
        for (i in maxOf(30, hit) until bars.size) {
            try {
                if (WboCore.isSell(bars.subList(0, i + 1), i)) return bars[i].date
            } catch (_: Exception) { }
        }
        return null
    }

    /** 末根起连涨天数 + 是否贴近/创 60 日新高（追高）。 */
    private fun chaseRisk(bars: List<DailySnapshotEntity>): Pair<Int, Boolean> {
        var up = 0
        for (i in bars.size - 1 downTo 1) {
            val c0 = bars[i].close.toDouble()
            val c1 = bars[i - 1].close.toDouble()
            if (c1 > 0 && c0 > c1) up++ else break
        }
        val hi = bars.takeLast(60).maxOfOrNull { it.high.toDouble() } ?: 0.0
        val c = bars.last().close.toDouble()
        val nearHigh = hi > 0 && c > 0 && (c / hi - 1) >= -0.02
        return up to nearHigh
    }

    /** 振幅>=3%（镜像 _wbo_short._amp_ge3）。 */
    private fun ampGe3(bars: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>, i: Int, thr: Double = 3.0): Boolean {
        if (i < 20) return false
        val amps = mutableListOf<Double>()
        for (k in i - 19..i) {
            if (k <= 0) continue
            val pc = bars[k - 1].close.toDouble()
            if (pc > 0) amps.add((bars[k].high.toDouble() - bars[k].low.toDouble()) / pc * 100)
        }
        if (amps.isEmpty()) return false
        val sorted = amps.sorted()
        val med = if (sorted.size % 2 == 1) sorted[sorted.size / 2]
                  else (sorted[sorted.size / 2 - 1] + sorted[sorted.size / 2]) / 2
        return med >= thr
    }

    /** KDJ J 值(9,3,3)，镜像 _market_regime_boost.kdj_j。 */
    private fun kdjJ(bars: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>, i: Int): Double {
        if (i < 8) return 50.0
        var k = 50.0; var d = 50.0
        // 与 PC _market_regime_boost.kdj_j 同口径：从第8根一路递归平滑到 i（原来只算最近9根，J值偏差大）
        for (t in 8..i) {
            val hh = bars.subList(t - 8, t + 1).maxOfOrNull { it.high.toDouble() } ?: continue
            val ll = bars.subList(t - 8, t + 1).minOfOrNull { it.low.toDouble() } ?: continue
            val rsv = if (hh > ll) (bars[t].close.toDouble() - ll) / (hh - ll) * 100 else 50.0
            k = (2 * k + rsv) / 3; d = (2 * d + k) / 3
        }
        return 3 * k - 2 * d
    }

    /** 市场分档补充（镜像 PC _market_regime_boost.regime_boost + _market_env.state3）。 */
    private fun regimeBonus(bars: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>,
                            i: Int, marketBars: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>): Pair<Int, String> {
        if (marketBars.size < 60) return 0 to ""
        val mc = marketBars.map { it.close.toDouble() }
        val c = mc.last()
        val m20 = mc.takeLast(20).average()
        val m60 = mc.takeLast(60).average()
        val ret5 = (c / mc[mc.size - 6] - 1) * 100
        val ret20 = (c / mc[mc.size - 21] - 1) * 100
        val lo60 = mc.takeLast(60).minOrNull() ?: c
        val hi60 = mc.takeLast(60).maxOrNull() ?: c
        val pos60 = if (hi60 > lo60) (c - lo60) / (hi60 - lo60) * 100 else 50.0
        // 与 PC _market_env.state3 同档（原来用±10%简单阈值，与 PC 不一致）
        val lab = when {
            ret5 <= -4.0 || (c < m60 && pos60 <= 20.0 && ret20 <= -5.0) -> "跌透"
            c > m20 && m20 > m60 && ret20 >= 3.0 -> "强势"
            else -> "中线"
        }
        val chg20 = if (i >= 20) bars[i].close.toDouble() / bars[i - 20].close.toDouble() - 1 else 0.0
        val up = chg20 > 0.10
        val vr = if (i >= 5) {
            val base = bars.subList(i - 5, i).map { it.volume.toDouble() }.average()
            if (base > 0) bars[i].volume.toDouble() / base else 1.0
        } else 1.0
        var bonus = 0; val notes = StringBuilder()
        if (lab == "跌透") {
            val j = kdjJ(bars, i)
            if (j < 20) { bonus += 5; notes.append(" 熊市KDJ超卖(${j.toInt()})") }
            if (up && vr < 0.8) { bonus += 6; notes.append(" 已涨缩量惜售") }
        } else if (lab == "中线") {
            if (up && vr < 0.8) { bonus += 2; notes.append(" 已涨缩量") }
            if (up && peak6(bars, i)) { bonus += 3; notes.append(" 六维波峰提示(减仓信号)") }
        }
        return bonus to notes.toString()
    }

    /** 六维波峰卖点（镜像 PC _market_regime_boost.peak6：build_turn_maps sell 近2日）。 */
    private fun peak6(bars: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>, i: Int): Boolean {
        if (i < 30) return false
        return try {
            val (_, sell) = WboCore.turnMaps(bars.subList(0, i + 1))
            (maxOf(0, i - 2)..i).any { sell.contains(it) }
        } catch (_: Exception) { false }
    }

    /**
     * 买共振状态（镜像 PC _resonance_gate.state_of_snaps / ResonanceGateNode.stateOf）：
     * 近 fresh(10) 日内存在信号日：当天买共振>=3 且当天无卖点；
     * 次日若出现卖点且收盘下跌（次日收盘<信号日收盘）→ 前一日买点失效。
     * @return Triple(active, buyStrength, freshness)
     */
    private fun resStrongBuy(bars: List<com.chin.stockanalysis.strategy.backtest.DailySnapshotEntity>,
                             i: Int): Triple<Boolean, Int, Int> {
        val snaps = bars.subList(0, i + 1)
        if (snaps.size < 40) return Triple(false, 0, 0)
        val tb = ResonanceAlgo.toBars(snaps)
        val n = tb.size
        val outcome = TechSignalEngine.evaluate(tb, TechSignalEngine.Sig.values().toSet())
            ?: return Triple(false, 0, 0)
        val hi = n - 1
        val bm = HashMap<Int, MutableSet<TechSignalEngine.Sig>>()
        val sm = HashMap<Int, MutableSet<TechSignalEngine.Sig>>()
        outcome.plots.forEach { (sig, pl) ->
            pl.buys.forEach { idx ->
                if (idx in 0..hi) for (d in maxOf(0, idx - 2)..minOf(hi, idx + 2))
                    bm.getOrPut(d) { HashSet() }.add(sig)
            }
            pl.sells.forEach { idx ->
                if (idx in 0..hi) for (d in maxOf(0, idx - 2)..minOf(hi, idx + 2))
                    sm.getOrPut(d) { HashSet() }.add(sig)
            }
        }
        val strength = (maxOf(0, hi - 2)..hi).map { bm[it]?.size ?: 0 }.maxOrNull() ?: 0
        if (strength < 3) return Triple(false, strength, 0)
        // 2026-12-26 信号日细化：信号日当天原始计数（不扩散）
        val rawB = HashMap<Int, Int>()
        val rawS = HashMap<Int, Int>()
        outcome.plots.forEach { (_, pl) ->
            pl.buys.distinct().forEach { idx -> if (idx in 0..hi) rawB[idx] = (rawB[idx] ?: 0) + 1 }
            pl.sells.distinct().forEach { idx -> if (idx in 0..hi) rawS[idx] = (rawS[idx] ?: 0) + 1 }
        }
        for (t0 in hi downTo maxOf(0, hi - 10)) {
            val sb = rawB[t0] ?: 0
            val ss = rawS[t0] ?: 0
            // 当天买>=3 且 当天无卖点（同日卖点→买点失效）
            if (!(ss == 0 && sb >= 3)) continue
            // 次日出现卖点且收盘下跌→前一日失效
            if (t0 + 1 <= hi) {
                val s1 = rawS[t0 + 1] ?: 0
                val c0 = tb[t0].close.toDouble()
                val c1 = tb[t0 + 1].close.toDouble()
                if (s1 > 0 && c0 > 0.0 && c1 > 0.0 && c1 < c0) continue
            }
            return Triple(true, strength, hi - t0)
        }
        return Triple(false, strength, 0)
    }

    data class Pick(
        val code: String,
        val name: String,
        val score: Int,
        val reason: String,
        val scheme: String,
        val flag: String,
        val signalDate: String,
        /** 六维波谷级别（S/A/B；空 = 未达级） */
        val waveLevel: String = "",
        /** 是否存在共振信号（0/1） */
        val resonance: Int = 0,
        /** 共振强度分（0 = 无共振） */
        val resonanceStrength: Double = 0.0,
        /** 入选日收盘价（2026-12-08：此前没有价 → 落库 buyPrice=0，APK 精选显示「成本缺失」） */
        val price: Double = 0.0
    )

    /**
     * 2026-12-07 用户口径：**买点共振是充要条件**（对应 PC `WBO_RES_REQUIRE=1`）。
     * true = 无 active_buy 且无共振埋伏的票直接剔除；false = 旧版「只 +8 加分不删票」。
     */
    private const val RES_REQUIRE = true

    /** 从本机日线扫描近 lookback 日的主战场买点（同PC算法）。 */
    suspend fun scan(ctx: Context, codes: List<String>, asof: String? = null,
                     lookback: Int = 3, maxItems: Int = 5,
                     mainBoard: Boolean = true): List<Pick> = withContext(Dispatchers.IO) {
        val dao = StockDatabase.getInstance(ctx.applicationContext).dailySnapshotDao()
        val marketBars = try {
            dao.getByCode("sh000001", 60).sortedBy { it.date }
        } catch (_: Exception) { emptyList() }
        // 2026-11-29 §128：PC 下发的共振埋伏+20（与 _wbo_short.resonance_bonus 同口径）
        val ambushCodes = try {
            val f = java.io.File(ctx.filesDir, "resonance_ambush.json")
            if (f.exists()) {
                val arr = org.json.JSONObject(f.readText()).optJSONArray("codes")
                (0 until (arr?.length() ?: 0)).mapNotNull { arr?.optString(it) }.toSet()
            } else emptySet()
        } catch (_: Exception) { emptySet() }
        val out = mutableListOf<Pick>()
        for (code in codes) {
            if (code.startsWith("sh000") || code.startsWith("sz399")) continue
            // 2026-12-14：A 档改波浪（ATR 自适应阈值 + 多段摆动）需更长历史：120→250 根
            val bars = try {
                dao.getByCode(code, 250).sortedBy { it.date }
                    .filter { asof == null || it.date <= asof }
            } catch (_: Exception) { emptyList() }
            if (bars.size < 90) continue
            val schemesNow = wboSchemes(ctx)
            val useWave = schemesNow.contains("A") &&
                (ctx.getSharedPreferences("quant_strategy", android.content.Context.MODE_PRIVATE)
                    .getString("wbo_wave_a", "on") ?: "on")
                    .lowercase() !in setOf("off", "0", "false", "no")
            val waveSig = if (useWave) runCatching {
                ElliotWave.signals(
                    bars.map { if (it.high > 0) it.high.toDouble() else it.close.toDouble() },
                    bars.map { if (it.low > 0) it.low.toDouble() else it.close.toDouble() },
                    bars.map { it.close.toDouble() })
            }.getOrDefault(emptySet()) else emptySet()
            val useLegacyMark = !useWave || schemesNow.any { it == "B" || it == "C" }
            // 主板过滤（与PC main_board_only默认开一致；2026-12-08 由 XML mainBoardOnly 控制）
            val bare = code.replace("sh", "").replace("sz", "")
            if (mainBoard && !(bare.startsWith("600") || bare.startsWith("601") || bare.startsWith("603") ||
                  bare.startsWith("605") || bare.startsWith("000") || bare.startsWith("001") ||
                  bare.startsWith("002") || bare.startsWith("003"))) continue
            var hit: Int? = null
            var flag = ""
            for (k in 1..lookback) {
                val i = bars.size - k
                if (i < 30) break
                if (useWave && i in waveSig) { hit = i; flag = "🎯A·波浪"; break }
                if (useLegacyMark) {
                    val mk = WboCore.mark(bars, i)
                    if (mk.isNotBlank() && !mk.contains("卖")) {
                        hit = i; flag = mk; break
                    }
                }
            }
            // ── 2026-12-15 最终档位映射（与 PC wbo_short + wbo_abcd_bt 同式）──
            val sch = wboSchemes(ctx)
            // D = D型转折确认日买（直达订单，优先判定不被 B 吞）
            if (hit == null && ("D" in sch || "C" in sch)) {
                for (k in 2..minOf(lookback, 6)) {
                    val i = bars.size - k
                    if (i < 32) break
                    if (runCatching {
                        com.chin.stockanalysis.strategy.techsignal.WaveLocalEngine.isTurningD(bars, i - 1)
                    }.getOrDefault(false) &&
                        com.chin.stockanalysis.strategy.techsignal.FourIndexGate.dOk(ctx, bars, i, asof)) {
                        hit = i; flag = "🎯D·D型转折(直达)"; break
                    }
                }
            }
            // C = 涨停回踩 + 竞价龙头秒板零炸（PC 产物 filesDir/auction_leaders.json）
            if (hit == null && "C" in sch) {
                for (k in 1..6) {
                    val i = bars.size - k
                    if (i < 30) break
                    if (runCatching { WboCore.limitPullbackHit(bars, i) }.getOrDefault(false)) {
                        hit = i; flag = "🎯C·涨停回踩"; break
                    }
                }
                if (hit == null) {
                    val bare = code.filter { it.isDigit() }.takeLast(6)
                    runCatching {
                        val lf = java.io.File(ctx.filesDir, "auction_leaders.json")
                        if (lf.isFile) {
                            val lu = org.json.JSONObject(lf.readText()).optJSONArray("limit_up_leaders")
                            if (lu != null && (0 until lu.length()).any {
                                lu.optJSONObject(it)?.optString("code")?.takeLast(6) == bare }) {
                                hit = bars.size - 1; flag = "🎯C·竞价龙头(秒板零炸)"
                            }
                        }
                    }
                }
            }
            // B = 共振≥3 + MACD 绿翻红（回测 PF1.84 最优）
            if (hit == null && ("B" in sch || "C" in sch)) {
                val cl = bars.map { it.close.toDouble() }
                for (k in 1..minOf(lookback, 5)) {
                    val i = bars.size - k
                    if (i < 30) break
                    val sub = bars.subList(maxOf(0, i - 60), i + 1)
                    val resOk = runCatching {
                        val outcome = com.chin.stockanalysis.strategy.techsignal.TechSignalEngine
                            .evaluate(com.chin.stockanalysis.strategy.trade.ui.TechChartKit.barsOf(sub),
                                com.chin.stockanalysis.strategy.techsignal.TechSignalEngine.Sig.values().toSet())
                        val (rawB, rawS) = com.chin.stockanalysis.strategy.trade.ui.TechChartKit
                            .rawResonanceCounts(outcome ?: return@runCatching false, sub.size)
                        // 2026-12-26 信号日细化：当天买>=3 且 当天无卖点；次日卖点+收盘下跌→前日失效
                        (maxOf(0, sub.size - 3) until sub.size).any { ix ->
                            val b = rawB[ix] ?: 0
                            val s = rawS[ix] ?: 0
                            if (!(s == 0 && b >= 3)) return@any false
                            if (ix + 1 < sub.size) {
                                val s1 = rawS[ix + 1] ?: 0
                                val c0 = sub[ix].close
                                val c1 = sub[ix + 1].close
                                if (s1 > 0 && c0 > 0.0 && c1 > 0.0 && c1 < c0) return@any false
                            }
                            true
                        }
                    }.getOrDefault(false)
                    val macdOk = if (!resOk) false else runCatching {
                        MacdTurnAlgo.hit(cl.subList(0, i + 1)).hit
                    }.getOrDefault(false)
                    if (resOk && macdOk) { hit = i; flag = "🎯B·共振+MACD翻红"; break }
                }
            }

            // ── 2026-12-15 E 档：左侧低吸 + 右侧确认 双入口 ──
            // 回测 smalltools/bt/rebound_pattern_bt.py（400 只 × 3000 根，确认日买入，−5% 止损）：
            //   左侧低吸(深跌 pos60≤−30% + 长下影)  n=836 fwd5 +1.66% 胜47.5% PF1.82 兑现52.3%
            //   右侧确认(T+1涨+站MA5/10/20)          n=120 fwd5 +6.05% 胜67.5% PF6.77 兑现82.5%
            //   未确认(T+1 跌)                       n=314 fwd5 −0.81% 胜31.8% PF0.72 → 负期望硬排除
            // 用户口径「长下影后容易反弹，尤其放量」：实测「放量」单独看无增量（PF1.16 < 基准1.28），
            // 超额几乎全部来自超跌（pos60 分层 PF1.83 vs 1.22），故 E 档核心是 **深跌**。
            // 默认只做右侧确认（左侧 PF 仅 1.82）；prefs wbo_e_right_confirm=off 放开纯左侧试错。
            var eHit: WboRebound.Hit? = null
            if (hit == null && "E" in sch) {
                eHit = runCatching {
                    WboRebound.scan(bars, lookback = minOf(lookback, 4),
                        rightOnly = WboRebound.rightOnly(ctx))
                }.getOrDefault(null)
                if (eHit != null) {
                    hit = eHit.index
                    flag = eHit.flag
                }
            }

            val hi = hit ?: continue     // 局部非空值，避免 lambda 捕获导致 smart cast 失效
            // 2026-12-15 新档位标记（按 flag 判定，与 PC scheme 同式）
            val scheme = when {
                flag.contains("🅴E·") -> "E"
                flag.contains("D·") -> "D"
                flag.contains("B·") -> "B"
                flag.contains("C") -> "C"
                else -> "A"
            }
            // 2026-12-06：卖出信号冷却（硬否决）+ 连涨追高（默认只标注），与 PC scan_short 同式
            val cdMode = sellCooldownMode
            val chMode = chaseGateMode
            val sellDate = sellConflict(bars, hi)
            val (upDays, nearHigh) = chaseRisk(bars)
            val sellNote = if (sellDate != null) " ⚠卖出信号冷却($sellDate)" else ""
            val chaseNote = if (upDays >= 3 && nearHigh) " ⚠连涨${upDays}日且贴60日高" else ""
            // 2026-12-15 信号日「贴顶闸」：按**信号日**判定区间位置是否贴顶（0~100）。
            // 与 chaseRisk（末根 + 连涨≥3 日）互补——贴顶但没连涨 3 日的票照样会漏过。
            val p60Mode = pos60GateMode
            val p60Sig = pos60Range(bars, hi)
            val p60Top = p60Sig != null && p60Sig >= pos60GateThr
            val p60Note = if (p60Top && p60Sig != null) " ⚠位置偏高(区间pos60 ${p60Sig.toInt()}%)" else ""
            if ((sellNote.isNotEmpty() && cdMode == "on") ||
                (chaseNote.isNotEmpty() && chMode == "on") ||
                (p60Note.isNotEmpty() && p60Mode == "on")) continue
            // 2026-12-15 杂质过滤：B共振+MACD / C涨停回踩 信号日涨幅>5% 不追高（与 PC 同式）
            if (scheme in setOf("B", "C") && hi >= 1 && bars[hi - 1].close > 0) {
                val sigGain = (bars[hi].close / bars[hi - 1].close - 1.0) * 100.0
                if (sigGain > 5.0) continue
            }
            val reportNote = (if (cdMode == "report") sellNote else "") +
                             (if (chMode == "report") chaseNote else "") +
                             (if (p60Mode == "report") p60Note else "")
            // 2026-11-28 §120 方法论修正：WBO买点已含OBV谷拐上；MA多头/OBV近5日不下降
            // 与谷拐互斥（重叠3.6%/17.6%），移除；只保留正向补充振幅>=3%（+0.394pp/+0.81pp）
            if (!ampGe3(bars, hi)) continue
            if (scheme !in wboSchemes(ctx) && !(("C" in wboSchemes(ctx)) && scheme in setOf("B","D"))) continue
            // 2026-12-13 用户口径：默认**只 A 档**（= 原 B 分形5：正确率 50.0%、兑现 75.4%、
            // 均值 +0.69%、PF1.46）。ZigZag(B) 样本仅 1 笔，需要时改 prefs wbo_schemes=A,B。
            // 2026-11-28 §122 深跌加分（pos60<=-30% +12；-30~-15% 半吊子 -5）
            val hi60 = bars.subList(maxOf(0, hi - 59), hi + 1).maxOfOrNull { it.high.toDouble() } ?: 0.0
            val pos = if (hi60 > 0) bars[hi].close.toDouble() / hi60 - 1 else 0.0
            val deepBonus = if (pos <= -0.30) 12 else if (pos <= -0.15) -5 else 0
            val posNote = if (pos <= -0.30) " +深跌优先(${(pos*100).toInt()}%)"
                          else if (pos <= -0.15) " ⚠半吊子下跌(${(pos*100).toInt()}%)" else ""
            // 2026-11-29 §126：详情页信号共振≥3 加分（四档正向 +0.22pp/+1.7pp，不删票只提排序）
            // 与 PC _wbo_short 用的 _resonance_gate.state_of_snaps 同口径（±TOL2 扩散+fresh10+activeBuy）
            var resBonus = 0
            var resNote = ""
            var resActive = 0
            var resStrength = 0.0
            try {
                val (active, strength, fresh) = resStrongBuy(bars, hi)
                if (active) {
                    resBonus = 8; resNote = " +共振$strength(距今${fresh}日)"
                    resActive = 1; resStrength = strength.toDouble()
                }
            } catch (_: Exception) { }
            // 六维波谷级别（同 WaveSixDimScore 评估口径；C 档视为未达级留空）
            val waveGrade = try {
                val w = WaveSixDimScore.evaluate(bars, hi)
                if (w.grade == "C") "" else w.grade
            } catch (_: Exception) { "" }
            val (rgBonus, rgNote) = regimeBonus(bars, hi, marketBars)
            val ambushBonus = if (ambushCodes.contains(code)) 20 else 0
            val ambushNote = if (ambushBonus > 0) " +共振埋伏" else ""
            // 2026-12-07 用户口径（覆盖 §126）：买点共振是充要条件 → 无共振且无共振埋伏直接剔除。
            // 与 PC wbo_short.py 的 WBO_RES_REQUIRE=1 同口径。
            // 2026-12-15：E 档（深跌长下影 + 右侧确认）豁免此闸 —— 它自带形态确认
            //   （回测右侧确认组 PF6.77/兑现82.5%），不依赖共振打分；否则 E 档会被全灭。
            // 2026-12-23 用户定稿：选出的票共振信号数必须≥3，E档/共振埋伏不再豁免
            if (RES_REQUIRE && resActive == 0) continue
            // 2026-12-08 用户反馈「金健米业不是上升趋势」→ 明显下降趋势不选（同 PC WBO_FALLING_GATE）：
            // 近 20 日 ≤ -15% 且 收盘 < MA60 = 接飞刀，直接跳过。
            // 2026-12-15：E 档右侧确认已站回 MA5/10/20 → 不属于接飞刀，跳过此闸；
            //   仅未确认（左侧裸买）时仍受此闸约束（与 PC 同式）。
            val eConfirmed = eHit?.confirmed == true
            if (!eConfirmed && bars.size >= 61) {
                val cls = bars.map { it.close.toDouble() }
                val c = cls.last()
                val ma60 = cls.takeLast(60).average()
                val r20 = if (cls[cls.size - 21] > 0) c / cls[cls.size - 21] - 1 else 0.0
                if (r20 <= -0.15 && c < ma60) continue
            }
            // 2026-12-13 A/B（PC 240 只×100 根，1232 买点）：放量(≥1.5×前5日均量)
            // 把「兑现≥3%」从 62.8% 提到 67.5%、均值 +6.87→+7.24；斜率只有 +2pp、
            // 低位无增量、三者叠加只剩 5 笔 → 只做**加分软条件**（同 PC WBO_VOL_BONUS）。
            var volBonus = 0
            var volNote = ""
            var volPen = 0
            var volPenNote = ""
            run {
                val vs = (maxOf(0, hi - 5)..hi).map { bars[it].volume.toDouble() }
                if (vs.size >= 6 && vs.last() > 0) {
                    val vma = vs.dropLast(1).average()
                    val vr = if (vma > 0) vs.last() / vma else 0.0
                    if (vr >= 1.5) {
                        volBonus = 8
                        volNote = " +放量%.1f×".format(vr)
                    }
                    // 2026-12-21 用户口径：真正该罚的是放量滞涨、破位放量（镜像 PC WBO_VOL_PENALTY）
                    if (hi >= 10 && bars[hi - 1].close > 0) {
                        val gain = (bars[hi].close / bars[hi - 1].close - 1.0) * 100.0
                        val upper = (bars[hi].high - maxOf(bars[hi].close, bars[hi].open)) /
                            bars[hi - 1].close * 100.0
                        val ma10 = bars.take(hi + 1).takeLast(10).map { it.close }.average()
                        val stall = (vr >= 1.8 && Math.abs(gain) <= 1.0) ||
                            (vr >= 1.5 && gain < 2.0 && upper >= 2.0)
                        val brk = gain <= -3.0 && vr >= 1.5 && ma10 > 0 &&
                            bars[hi].close < ma10 * 0.99
                        if (stall) { volPen -= 15; volPenNote += " -放量滞涨%.1f×".format(vr) }
                        if (brk) { volPen -= 20; volPenNote += " -破位放量%.1f×".format(vr) }
                    }
                }
            }
            // 名称优先取本机快照里的中文名；快照无名时先占位 code，收尾统一解析补全
            val snapName = bars.firstOrNull { it.name.isNotBlank() }?.name.orEmpty()
            // 2026-12-14 用户口径：缠论底分型保留为 +2 加分（同分排序用，不改变谁入选）
            val chan3Bonus = if (runCatching { WboCore.chan3Hit(bars, hi) }.getOrDefault(false)) 2 else 0
            // 2026-12-15 E 档评分（回测 rebound_pattern_bt）：右侧确认 PF6.77 兑现82.5% → 95；
            //   左侧裸买仅 PF1.82 → 72（弱，且默认只做右侧）。确认强度 +5/+10/+15（同 PC）。
            val eBonus = if (scheme == "E" && eHit != null) WboRebound.confirmBonus(eHit) else 0
            val eNote = if (scheme == "E" && eHit != null) {
                if (eHit.confirmed) " +右侧确认${eHit.confirmLabel}(+$eBonus)"
                else " ⚠左侧未确认(试错仓)"
            } else ""
            // 2026-12-20：大涨前四特征（涨停/连阳/放量/向上缺口）—— 默认加分优先（镜像 PC rally4）
            val r4 = Rally4.evaluate(bars, hi, code, snapName)
            val r4Mode = runCatching {
                ctx.getSharedPreferences("quant_strategy", android.content.Context.MODE_PRIVATE)
                    .getString("rally4_mode", "bonus") ?: "bonus"
            }.getOrDefault("bonus").lowercase()
            if (r4Mode == "on" && !r4.passed) continue
            val r4Bonus = if (r4Mode == "off") 0 else r4.score.toInt()
            val r4Note = if (r4Mode == "off") "" else Rally4.tag(r4)
            out.add(Pick(
                code = code, name = snapName.ifBlank { code },
                // 2026-12-13 改名后：B=ZigZag 80 分 / A=分形5 70 分
                // 2026-12-15 与 PC wbo_abcd_bt 同式：B共振+MACD 90 / C涨停回踩 85 / A波浪 80 / D型 75
                // 2026-12-15 E 档：右侧确认 95 / 左侧裸买 72（同 PC wbo_rebound 回测口径）
                score = when (scheme) {
                    "E" -> if (eConfirmed) 95 else 72
                    "B" -> 90; "C" -> 85; "D" -> 75; else -> 80
                }
                        + deepBonus + resBonus + rgBonus + ambushBonus + volBonus + volPen + chan3Bonus + eBonus + r4Bonus
                        - (if (reportNote.isNotEmpty()) 15 else 0),
                reason = "WBO主战场买($scheme) ${bars[hi].date} $flag$posNote$resNote$rgNote$volNote$volPenNote$ambushNote$reportNote$eNote$r4Note",
                scheme = scheme, flag = flag, signalDate = bars[hi].date,
                waveLevel = waveGrade, resonance = resActive, resonanceStrength = resStrength,
                price = try { bars.last().close.toDouble() } catch (_: Exception) { 0.0 }
            ))
        }
        out.sortByDescending { it.score }
        // 2026-12-27 三类买点是「四个大盘」信号：大盘买点日按 WBO 打分巡诊最佳票入手（top3 强制打底仓），
        // 与 PC wbo_short.four_index_gate 同口径（WBO 排序已按 score 降序）。
        val bp = runCatching { BuyPointGate.evaluate(ctx, asof) }.getOrNull()
        if (bp != null && bp.anyOk) {
            val tag = "🟢 三类买点·${bp.label}(${bp.date}) → 大盘买点日 WBO 巡诊最佳票·强制打底仓"
            return@withContext out.take(maxItems).mapIndexed { i, p ->
                p.copy(reason = "${p.reason} ｜$tag${if (i < 3) "·底仓" else ""}")
            }
        }
        // 2026-12-13：四大指数闸（PC wbo_short.four_index_gate 同式）。
        // 短线是低吸型，四大指数集体走强（UP>=阈值）＝位置高，本轮不新开。
        val trimmed = FourIndexGate.apply(ctx, out.take(maxItems), asof)
        // 伪名称（快照无名 / 被写成代码）统一走三级解析补中文名，失败保留 code
        val needName = trimmed.filter { StockNameResolver.looksLikeCodeName(it.name, it.code) }
        if (needName.isEmpty()) return@withContext trimmed
        val nameMap = StockNameResolver.resolveBatch(ctx.applicationContext, needName.map { it.code })
        trimmed.map { p ->
            val resolved = nameMap[p.code]
                ?: nameMap[p.code.removePrefix("sh").removePrefix("sz").removePrefix("bj")]
            if (resolved != null && !StockNameResolver.looksLikeCodeName(resolved, p.code))
                p.copy(name = resolved) else p
        }
    }

    /** 卖出检查：波峰 + BB/OBV 峰拐下（同PC清仓口径）。 */
    suspend fun sellCheck(ctx: Context, code: String): Pair<Boolean, String> = withContext(Dispatchers.IO) {
        val bars = try {
            StockDatabase.getInstance(ctx.applicationContext).dailySnapshotDao()
                .getByCode(code, 120).sortedBy { it.date }
        } catch (_: Exception) { emptyList() }
        if (bars.size < 30) return@withContext false to "数据不足"
        if (WboCore.isSell(bars)) true to "主战场卖：波峰+BB/OBV峰拐下→清仓"
        else false to "无卖点"
    }
}
