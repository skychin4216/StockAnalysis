package com.chin.stockanalysis.news

import android.graphics.Color

/**
 * 2026-12-13 用户口径：行情里的每条消息要总结成 **S / A / B / C** 等级。
 *
 * 单一事实源（PC 与 APK 同式）：
 *   PC 镜像 = `smalltools/news/news_grade.py::grade_of()`
 *   改判据必须两处同改，否则列表徽标与推送/统计口径会漂。
 *
 * 打分 = 入库强度 [impactStrength] + 可执行性加权（明确个股 / 板块 / 标签 / 关键词）
 *        + 来源权威度 + 时效衰减，最后按阈值分档：
 *   S ≥ 88 → 重大（直接影响下单判断）
 *   A ≥ 72 → 重要
 *   B ≥ 55 → 一般
 *   C < 55 → 参考
 */
object NewsGrade {

    const val S = "S"
    const val A = "A"
    const val B = "B"
    const val C = "C"

    data class Grade(val level: String, val score: Int, val color: Int, val label: String, val reason: String)

    /** 直接冲击交易的关键词：出现即视为「可执行」，加权重。 */
    private val HARD_KEYS = listOf(
        "降准", "降息", "加息", "涨停", "跌停", "重组", "并购", "退市", "暴雷", "违约",
        "业绩预增", "业绩预亏", "停产", "复产", "制裁", "关税", "出口管制", "重大合同",
        "中标", "回购", "增持", "减持", "停牌", "复牌", "突发", "重磅"
    )

    /** 权威来源（与 PC `news_watch.collect_authoritative` 的六类源一致）。 */
    private val AUTH_SOURCES = listOf(
        "xinhua", "新华", "eastmoney", "东财", "tonghuashun", "同花顺", "cninfo", "巨潮",
        "wsj", "华尔街见闻", "reuters", "路透", "bloomberg", "彭博", "fed", "美联储"
    )

    fun scoreOf(n: NewsFactorEntity, today: java.time.LocalDate = java.time.LocalDate.now()): Int {
        var s = n.impactStrength.coerceIn(0, 100)
        // 可执行性：有明确个股 > 只有板块 > 只有标签
        if (n.stockCode.isNotBlank()) s += 8
        if (n.sector.isNotBlank()) s += 4
        if (n.tags.split(",").count { it.isNotBlank() } >= 3) s += 3
        // 关键事件词
        val hit = HARD_KEYS.count { n.title.contains(it) }
        s += (hit * 6).coerceAtMost(18)
        // 来源权威度
        val src = (n.source + " " + n.sourceUrl).lowercase()
        if (AUTH_SOURCES.any { src.contains(it) }) s += 5
        // 时效：越新越该被看见；超过一周的旧闻降档
        val age = runCatching { java.time.temporal.ChronoUnit.DAYS.between(java.time.LocalDate.parse(n.newsDate), today) }
            .getOrDefault(0L)
        s += when {
            age <= 0L -> 4
            age <= 1L -> 3
            age <= 3L -> 0
            age <= 7L -> -5
            else -> -12
        }
        return s.coerceIn(0, 100)
    }

    fun of(n: NewsFactorEntity): Grade {
        val score = scoreOf(n)
        val level = when {
            score >= 88 -> S
            score >= 72 -> A
            score >= 55 -> B
            else -> C
        }
        val color = when (level) {
            S -> Color.parseColor("#D32F2F")
            A -> Color.parseColor("#F57C00")
            B -> Color.parseColor("#1976D2")
            else -> Color.parseColor("#78909C")
        }
        val label = when (level) {
            S -> "重大"
            A -> "重要"
            B -> "一般"
            else -> "参考"
        }
        val reason = buildString {
            append("强度${n.impactStrength}")
            if (n.stockCode.isNotBlank()) append(" · 明确个股")
            if (n.sector.isNotBlank()) append(" · 板块${n.sector}")
            val hit = HARD_KEYS.filter { n.title.contains(it) }
            if (hit.isNotEmpty()) append(" · 关键词").append(hit.take(2).joinToString("/"))
        }
        return Grade(level, score, color, label, reason)
    }
}
