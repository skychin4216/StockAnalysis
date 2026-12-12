package com.chin.stockanalysis.util

/**
 * ## 全 APK 统一「股票搜索」入口（单一来源，2026-11-12）
 *
 * 之前六个雷达子页各自调 `FuzzySearch.matches/rank` 且 `fields` 只给 `[code, name]`，
 * 雷达页甚至只做 `String.contains` —— 所以输入「消费」「消费电子」「光」「光通信」
 * 这类**板块名**永远没有结果（个股名称里不含板块词），尽管 `FuzzySearch.score`
 * 早已预留了 `vararg tags` 分支（分值 480）。
 *
 * 现在所有页面一律走这里：
 *   - [matches] / [rank] 自动把 [BoardIndex.tagsOf] 的板块名追加为 tags；
 *   - [sectorHint] 给出「命中板块」提示，让用户输入板块词时能明确看到板块；
 *   - 保留 [FuzzySearch] 的代码 / 名称 / 拼音 / 简写 / 错字容错全部能力。
 *
 * 板块索引由公共 UI `QuantUiKit.radarBar` 在构造时 `BoardIndex.ensure(ctx)` 加载一次。
 */
object StockSearch {

    /** 单条是否命中：代码 / 名称 / 板块名 / 调用方附加标签。 */
    fun matches(query: String, code: String, name: String, vararg extraTags: String): Boolean {
        val tags = extraTags.toMutableList()
        tags.addAll(BoardIndex.tagsOf(code))
        return FuzzySearch.matches(query, code, name, *tags.toTypedArray())
    }

    /**
     * 相关度排序。`fields` 仍按 `[code, name, ...]` 提供，板块标签由本函数统一追加，
     * 各页**不要再自己拼 tags**，避免再次出现「某页能搜板块、某页不能」。
     */
    fun <T> rank(query: String, items: List<T>, fields: (T) -> List<String>): List<T> =
        FuzzySearch.rank(query, items) { item ->
            val f = fields(item).toMutableList()
            if (f.isNotEmpty()) f.addAll(BoardIndex.tagsOf(f[0]))
            f
        }

    /** 「板块：消费电子(10) · …」；无命中返回空串。 */
    fun sectorHint(query: String): String = BoardIndex.sectorHint(query)

    /** 状态行诊断（板块索引是否加载）。 */
    fun stats(): String = BoardIndex.stats()
}
