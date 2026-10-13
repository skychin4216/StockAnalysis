package com.chin.stockanalysis.strategy.trade

import kotlin.math.abs
import kotlin.math.max
import kotlin.math.sqrt

/**
 * 奇异谱分析（SSA）走势判断（2026-10-11）。
 * 嵌入(trajectory matrix) → 协方差 Jacobi SVD 取前 k 主成分 → Hankel 平均重构趋势分量
 * → 对趋势分量做最小二乘斜率判定 上行/下行/震荡。
 * 纯标准库实现（Android 无 numpy）。原型对应 smalltools/_ssa.py。
 */
data class SsaResult(
    val trend: List<Double>,
    val direction: String,
    val slopePct: Double
)

object SsaAnalyzer {

    fun analyze(closes: List<Double>, lag: Int? = null, k: Int = 1): SsaResult {
        val n = closes.size
        if (n < 6) return SsaResult(closes, "样本不足", 0.0)
        var L = lag ?: max(2, n / 3)
        L = minOf(L, n - 1)
        val X = embed(closes, L)
        if (X.isEmpty()) return SsaResult(closes, "样本不足", 0.0)
        val vecs = covTopEigvec(X, L, k)
        val recon = DoubleArray(n)
        val cnt = IntArray(n)
        for (vec in vecs) {
            for (r in X.indices) {
                val row = X[r]
                var coeff = 0.0
                for (i in 0 until L) coeff += row[i] * vec[i]
                for (i in 0 until L) {
                    val idx = r + i
                    if (idx < n) {
                        recon[idx] += coeff * vec[i]
                        cnt[idx]++
                    }
                }
            }
        }
        val trend = List(n) { i -> if (cnt[i] > 0) recon[i] / cnt[i] else closes[i] }
        val meanY = trend.average()
        var num = 0.0
        var den = 0.0
        for (i in 0 until n) {
            val d = i - (n - 1) / 2.0
            num += d * (trend[i] - meanY)
            den += d * d
        }
        val slopePer = if (den != 0.0) num / den else 0.0
        val rel = slopePer / (abs(meanY) + 1e-9)
        val direction = when {
            rel > 0.0006 -> "上行"
            rel < -0.0006 -> "下行"
            else -> "震荡"
        }
        val slopePct = if (meanY != 0.0) (trend.last() - trend.first()) / abs(meanY) * 100 else 0.0
        return SsaResult(trend, direction, slopePct)
    }

    /** 从任意快照列表提取收盘价后分析（getClose 返回 null 的跳过）。 */
    fun <T> analyzeSnaps(snaps: List<T>, getClose: (T) -> Double?, lag: Int? = null): SsaResult {
        val closes = snaps.mapNotNull { getClose(it) }
        return analyze(closes, lag)
    }

    private fun embed(series: List<Double>, lag: Int): List<DoubleArray> {
        val n = series.size
        if (n < lag + 1) return emptyList()
        return List(n - lag + 1) { i -> DoubleArray(lag) { j -> series[i + j] } }
    }

    private fun covTopEigvec(mat: List<DoubleArray>, lag: Int, k: Int): List<DoubleArray> {
        val m = mat.size
        if (m == 0) return listOf(DoubleArray(lag))
        val C = Array(lag) { DoubleArray(lag) }
        for (a in mat) for (i in 0 until lag) for (j in 0 until lag) C[i][j] += a[i] * a[j]
        val denom = max(1, m - 1).toDouble()
        for (i in 0 until lag) for (j in 0 until lag) C[i][j] /= denom
        val V = Array(lag) { i -> DoubleArray(lag) { j -> if (i == j) 1.0 else 0.0 } }
        repeat(200) {
            var p = 0
            var q = 1
            var maxv = 0.0
            for (i in 0 until lag) for (j in i + 1 until lag) {
                if (abs(C[i][j]) > maxv) {
                    maxv = abs(C[i][j])
                    p = i
                    q = j
                }
            }
            if (maxv < 1e-9) return@repeat
            val theta = if (C[p][q] != 0.0) (C[q][q] - C[p][p]) / (2 * C[p][q]) else 0.0
            val t = if (theta != 0.0) Math.copySign(1.0, theta) / (abs(theta) + sqrt(theta * theta + 1)) else 1.0
            val c = 1.0 / sqrt(t * t + 1)
            val s = t * c
            for (i in 0 until lag) {
                val pi = C[i][p]; val qi = C[i][q]
                C[i][p] = c * pi - s * qi; C[i][q] = s * pi + c * qi
            }
            for (i in 0 until lag) {
                val pi = C[p][i]; val qi = C[q][i]
                C[p][i] = c * pi - s * qi; C[q][i] = s * pi + c * qi
            }
            for (i in 0 until lag) {
                val pi = V[i][p]; val qi = V[i][q]
                V[i][p] = c * pi - s * qi; V[i][q] = s * pi + c * qi
            }
        }
        val eig = List(lag) { i -> Pair(C[i][i], DoubleArray(lag) { j -> V[j][i] }) }
            .sortedByDescending { it.first }
        return eig.take(k).map { it.second }
    }
}
