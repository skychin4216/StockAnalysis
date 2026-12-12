package com.chin.stockanalysis.util

import kotlin.math.abs
import kotlin.math.min

/**
 * ## 本地「智能模糊搜索」（2026-11-06 用户口径：输入不完全正确也要直接给出相关结果）
 *
 * 雷达六个子页（抄底 / ETF / 高息 / 因子 / 指标 / 雷达TOP）共用。
 *
 * **不调云端 LLM**：搜索要「输入即出」且需离线可用，密钥 / 网络 / 延迟都不可接受。
 * 这里用多策略**相关度打分**代替布尔过滤，实现「AI 式判断」的效果：
 *
 * ```
 * 精确 1000 > 名称前缀 880 > 代码前缀 900 > 名称包含 780 > 代码包含 800
 *   > 拼音首字母 700/600 > 拼音全拼 690/590 > 中文简写子序列 620
 *   > 板块/行业/别名标签 480 > 编辑距离 1 容错 300 / 2 容错 200
 * ```
 *
 * 返回分值而非布尔，调用方按分排序 = **相关结果自动排到前面**，
 * 而不是「拼错就一个结果都没有」。拼音复用 [PinyinUtils]（A 股常用字表，minSdk 26 可用，
 * 不依赖 API 29+ 的 android.icu Transliterator）。
 *
 * 典型：
 * - `xw` / `xinxi` / `新希` / `新望` → 新希望
 * - `长电` → 长江电力（子序列）
 * - `60018` → sh600188（代码前缀）
 * - `煤碳` → 兖矿能源（板块标签 + 错字容错）
 */
object FuzzySearch {

    /** 全角→半角、去空白与常见分隔符、统一小写。 */
    fun normalize(s: String): String {
        val sb = StringBuilder(s.length)
        for (ch in s) {
            when {
                ch == '\u3000' -> sb.append(' ')
                ch.code in 0xFF01..0xFF5E -> sb.append((ch.code - 0xFEE0).toChar())
                ch.isWhitespace() -> Unit
                ch == '*' || ch == '.' || ch == '-' || ch == '_' || ch == '/' -> Unit
                else -> sb.append(ch.lowercaseChar())
            }
        }
        return sb.toString()
    }

    /** q 是否为 text 的子序列（中文简写：「长电」→「长江电力」）。 */
    private fun isSubSequence(q: String, text: String): Boolean {
        if (q.isEmpty() || q.length > text.length) return false
        var i = 0
        for (c in text) {
            if (c == q[i]) {
                i++
                if (i == q.length) return true
            }
        }
        return false
    }

    /** 编辑距离；超过 cutoff 立即返回 cutoff+1，避免长串 O(n*m) 失控。 */
    fun editDistance(a: String, b: String, cutoff: Int = 2): Int {
        if (a == b) return 0
        if (abs(a.length - b.length) > cutoff) return cutoff + 1
        var prev = IntArray(b.length + 1) { it }
        for (i in 1..a.length) {
            val cur = IntArray(b.length + 1)
            cur[0] = i
            var rowMin = i
            for (j in 1..b.length) {
                cur[j] = min(
                    min(prev[j] + 1, cur[j - 1] + 1),
                    prev[j - 1] + if (a[i - 1] == b[j - 1]) 0 else 1
                )
                if (cur[j] < rowMin) rowMin = cur[j]
            }
            if (rowMin > cutoff) return cutoff + 1
            prev = cur
        }
        return prev[b.length]
    }

    /**
     * 相关度分值：**0 = 不匹配**，越大越相关。
     *
     * @param code 完整代码（sh600188）或裸码
     * @param name 中文名称
     * @param tags 额外可搜文本：板块 / 行业 / 别名 / 来源等
     */
    fun score(query: String, code: String, name: String, vararg tags: String): Int {
        val q = normalize(query)
        if (q.isEmpty()) return 100
        val c = normalize(code)
        val bare = c.removePrefix("sh").removePrefix("sz").removePrefix("bj")
        val n = normalize(name)
        var best = 0

        // ── 1. 代码 / 名称 精确・前缀・包含 ──
        if (q == c || q == bare || q == n) best = maxOf(best, 1000)
        if (c.startsWith(q) || bare.startsWith(q)) best = maxOf(best, 900 - q.length)
        if (n.startsWith(q)) best = maxOf(best, 880 - q.length)
        if (c.contains(q) || bare.contains(q)) best = maxOf(best, 800 - q.length)
        if (n.contains(q)) best = maxOf(best, 780 - q.length)

        // ── 2. 中文简写：「长电」→「长江电力」 ──
        if (isSubSequence(q, n)) best = maxOf(best, 620 - q.length)

        // ── 3. 拼音首字母 / 全拼（仅纯拉丁查询，避免中文误入） ──
        if (q.length >= 2 && q.all { it in 'a'..'z' }) {
            val abbr = PinyinUtils.toPinyinAbbrLower(name)
            val full = PinyinUtils.toPinyinFullLower(name).replace(" ", "")
            if (abbr.startsWith(q)) best = maxOf(best, 700 - q.length)
            else if (abbr.contains(q)) best = maxOf(best, 600 - q.length)
            if (full.startsWith(q)) best = maxOf(best, 690 - q.length)
            else if (full.contains(q)) best = maxOf(best, 590 - q.length)
        }

        // ── 4. 语义标签：板块 / 行业 / 别名 ──
        for (t in tags) {
            val tn = normalize(t)
            if (tn.isEmpty()) continue
            if (tn.contains(q)) best = maxOf(best, 480 - q.length)
            else if (q.length >= 2 && q.all { it in 'a'..'z' } &&
                PinyinUtils.toPinyinAbbrLower(t).contains(q)
            ) best = maxOf(best, 420)
        }
        if (best > 0) return best

        // ── 5. 错别字 / 少一字容错（≥3 字才启用，防止 2 字查询满屏命中） ──
        if (q.length >= 3) {
            val d = min(editDistance(q, n, 2), editDistance(q, bare, 2))
            if (d == 1) return 300
            if (d == 2) return 200
        }
        return 0
    }

    /** 单条是否命中（只过滤不排序时用）。 */
    fun matches(query: String, code: String, name: String, vararg tags: String): Boolean =
        score(query, code, name, *tags) > 0

    /**
     * **直接给出相关结果**：按相关度降序，同分保持原顺序（稳定排序）。
     * `fields` 返回 `[code, name, tag1, tag2, ...]`。
     */
    fun <T> rank(query: String, items: List<T>, fields: (T) -> List<String>): List<T> {
        if (normalize(query).isEmpty()) return items
        return items.mapIndexedNotNull { idx, item ->
            val f = fields(item)
            val s = score(
                query,
                f.getOrElse(0) { "" },
                f.getOrElse(1) { "" },
                *f.drop(2).toTypedArray()
            )
            if (s > 0) Triple(s, idx, item) else null
        }
            .sortedWith(compareByDescending<Triple<Int, Int, T>> { it.first }.thenBy { it.second })
            .map { it.third }
    }
}
