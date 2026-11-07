package com.chin.stockanalysis.strategy.gsp

import org.junit.Test
import kotlin.math.exp
import kotlin.math.ln
import kotlin.random.Random

/**
 * GSP 板块共振的**算力实测**（2026-11-01）。
 *
 * 目的：回答「手机端到底算不算得动」。
 * 之前我（AI）凭印象说「手机上算不动」，这是没有依据的断言 —— 本测试用
 * 真实规模的合成数据（40 只成分股 × 200 根日线，与 A 股板块实际规模同量级）
 * 直接在 JVM 上跑 `SectorResonanceEngine.analyze`，取稳态耗时。
 *
 * 说明：JVM 比 ART 略快，但同为 JIT 编译的强类型运行时，量级一致；
 * 若 JVM 上单板块 < 50ms，则 20 个板块 < 1s，手机端「算不动」的说法不成立，
 * 真正的瓶颈会转移到「读 Room 里 700 只票的日线」这一步（需要批量查询而非逐票查）。
 */
class GspBenchTest {

    /** 合成 40 只成分股 + 1 条基准：共同因子 0.6 + 个体扰动 0.4，保证相关性非 0。 */
    private fun synth(nStocks: Int, bars: Int, seed: Int): Triple<List<SectorResonanceEngine.Stock>, DoubleArray, List<String>> {
        val rnd = Random(seed)
        var m = 3000.0
        val market = DoubleArray(bars) { i ->
            if (i > 0) m *= exp(rnd.nextDouble(-0.012, 0.012))
            m
        }
        val stocks = ArrayList<SectorResonanceEngine.Stock>(nStocks)
        for (k in 0 until nStocks) {
            var p = 20.0 + rnd.nextDouble(0.0, 60.0)
            val close = DoubleArray(bars) { i ->
                if (i > 0) {
                    val mret = ln(market[i] / market[i - 1])
                    val idio = rnd.nextDouble(-0.035, 0.035)
                    p *= exp(0.6 * mret + 0.4 * idio)
                }
                p
            }
            stocks.add(SectorResonanceEngine.Stock(
                code = "sh%06d".format(600000 + k),
                name = "测试%02d".format(k),
                close = close,
                marketCap = 50_000_000_000.0 + k * 1e8
            ))
        }
        val dates = (0 until bars).map { "2026-01-" + "%02d".format(it % 28 + 1) }
        return Triple(stocks, market, dates)
    }

    @Test
    fun benchmark() {
        val bars = 200
        println("================ GSP 算力实测 ================")
        for (nStocks in intArrayOf(20, 40, 80)) {
            val (stocks, bench, dates) = synth(nStocks, bars, 7)

            // 预热（JIT）
            repeat(3) {
                SectorResonanceEngine.analyze("BK0001", "基准板块", stocks, bench, dates)
            }

            val rounds = 20
            val t0 = System.nanoTime()
            var ok = 0
            repeat(rounds) {
                if (SectorResonanceEngine.analyze("BK0001", "基准板块", stocks, bench, dates) != null) ok++
            }
            val ms = (System.nanoTime() - t0) / 1e6 / rounds

            val r = SectorResonanceEngine.analyze("BK0001", "基准板块", stocks, bench, dates)
            println("%2d 只 x %d 根 | 单板块 %6.2f ms | 20 板块 %5.0f ms | 40 板块 %5.0f ms | 成功 %d/%d | %s".format(
                nStocks, bars, ms, ms * 20, ms * 40, ok, rounds,
                "state=%s breadth=%.2f tau=%.2f %s leader=%s".format(
                    r?.state?.label, r?.breadth ?: -1.0, r?.tau ?: -1.0,
                    r?.diffusion?.label, r?.leaderName)))
        }
        println("=============================================")
    }
}
