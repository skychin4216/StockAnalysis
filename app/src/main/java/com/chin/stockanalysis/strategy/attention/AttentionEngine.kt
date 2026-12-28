package com.chin.stockanalysis.strategy.attention

import org.json.JSONArray
import org.json.JSONObject
import java.time.Duration
import java.time.LocalDateTime
import kotlin.math.abs
import kotlin.math.pow
import kotlin.math.round

/** 注意力方向：与 smalltools/_event_impact.py 同口径的本地规则评分，零 LLM。 */
object AttentionEngine {

    data class StockLink(
        val code: String,
        val name: String,
        val role: String,
        val relevance: Double,
        val exposure: Double,
    )

    data class KeywordLink(val keyword: String, val delta: Double)

    data class EventRule(
        val id: String,
        val name: String,
        val kind: String,
        val direction: Int,
        val keywordGroups: List<List<String>>,
        val matchAny: Boolean = false,
        val severity: Double,
        val surprise: Double,
        val propagation: Double,
        val defaultCredibility: Double,
        val rumorCeiling: Double,
        val halfLifeMinutes: Long,
        val chain: List<String>,
        val stocks: List<StockLink> = emptyList(),
        val associations: List<KeywordLink> = emptyList(),
        val invalidators: List<String>,
        val matchBasis: String,
    )

    data class HistoricalCase(
        val id: String,
        val eventName: String,
        val kind: String,
        val start: String,
        val end: String,
        val magnitude: Double,
        val note: String,
        val associations: List<KeywordLink>,
    )

    data class Library(
        val rapidRules: List<EventRule>,
        val historicalRules: List<EventRule>,
        val historicalCases: List<HistoricalCase>,
        val sourceCredibility: Map<String, Double>,
        val empiricalNotes: List<String>,
    )

    data class StockAssessment(
        val link: StockLink,
        val impactScore: Double,
        val confidence: Double,
    )

    data class Assessment(
        val matched: Boolean = false,
        val eventType: String = "",
        val eventName: String = "",
        val matchBasis: String = "",
        val sourceStatus: String = "",
        val credibility: Double = 0.0,
        val unexpectedness: Double = 0.0,
        val severity: Double = 0.0,
        val propagation: Double = 0.0,
        val freshness: Double = 0.0,
        val novelty: Double = 0.0,
        val importanceScore: Double = 0.0,
        val marketImpactScore: Double = 0.0,
        val direction: Int = 0,
        val confidence: Double = 0.0,
        val chain: List<String> = emptyList(),
        val associations: List<KeywordLink> = emptyList(),
        val stocks: List<StockAssessment> = emptyList(),
        val invalidators: List<String> = emptyList(),
        val invalidationTriggered: String = "",
    )

    private val rumorWords = listOf("传闻", "网传", "据悉", "消息人士", "消息称", "或", "可能")
    private val oldWords = listOf("旧闻", "回顾", "此前", "再次传播", "去年")
    private val refuteWords = listOf("辟谣", "否认", "不实", "未能复现", "无法复现")

    fun parse(raw: String): Library {
        val root = JSONObject(raw)
        val rapid = root.optJSONObject("rapid_impact") ?: JSONObject()
        val defaultHalfLife = rapid.optLong("default_half_life_minutes", 120L)
        val sources = rapid.optJSONObject("source_credibility").toDoubleMap()
        val ignored = (rapid.optJSONObject("historical_fallback")
            ?.optJSONArray("ignored_triggers")).toStringList().toSet()
        val historicalFallback = rapid.optJSONObject("historical_fallback")
            ?.optBoolean("enabled", false) == true

        val rapidRules = rapid.optJSONArray("events").toObjects().map { item ->
            EventRule(
                id = item.optString("id"),
                name = item.optString("name"),
                kind = "rapid",
                direction = item.optInt("direction"),
                keywordGroups = item.optJSONArray("all_keywords").toGroups(),
                severity = item.optDouble("severity", 0.5),
                surprise = item.optDouble("surprise", 0.5),
                propagation = item.optDouble("propagation", 0.5),
                defaultCredibility = item.optDouble("default_credibility", 0.5),
                rumorCeiling = item.optDouble("rumor_ceiling", 0.35),
                halfLifeMinutes = item.optLong("half_life_minutes", defaultHalfLife),
                chain = item.optJSONArray("chain").toStringList(),
                stocks = item.optJSONArray("stocks").toObjects().map { stock ->
                    StockLink(
                        code = stock.optString("code"),
                        name = stock.optString("name"),
                        role = stock.optString("role"),
                        relevance = stock.optDouble("relevance"),
                        exposure = stock.optDouble("exposure"),
                    )
                },
                invalidators = item.optJSONArray("invalidators").toStringList(),
                matchBasis = "快速规则",
            )
        }

        val types = root.optJSONArray("event_types").toObjects()
        val instances = root.optJSONArray("instances").toObjects()
        val cases = instances.mapNotNull { instance ->
            val type = types.firstOrNull { it.optString("id") == instance.optString("event") }
                ?: return@mapNotNull null
            val magnitude = instance.optDouble("magnitude", 1.0)
            HistoricalCase(
                id = instance.optString("id"),
                eventName = type.optString("name"),
                kind = type.optString("kind"),
                start = instance.optString("start"),
                end = instance.optString("end"),
                magnitude = magnitude,
                note = instance.optString("note").ifBlank { type.optString("note") },
                associations = type.optJSONObject("seed_map").toLinks(magnitude),
            )
        }
        val historicalRules = if (historicalFallback) types.mapNotNull { type ->
            val triggers = type.optJSONArray("trigger_keywords").toStringList()
                .filter { it.isNotBlank() && it !in ignored }
            if (triggers.isEmpty()) return@mapNotNull null
            val latest = instances.filter { it.optString("event") == type.optString("id") }
                .maxByOrNull { it.optString("start") }
            val magnitude = latest?.optDouble("magnitude", 1.0) ?: 1.0
            EventRule(
                id = type.optString("id"),
                name = type.optString("name"),
                kind = type.optString("kind"),
                direction = type.optInt("direction"),
                keywordGroups = triggers.map { listOf(it) },
                matchAny = true,
                severity = (0.45 + 0.25 * magnitude).coerceIn(0.0, 1.0),
                surprise = 0.65,
                propagation = 0.70,
                defaultCredibility = 0.55,
                rumorCeiling = 0.35,
                halfLifeMinutes = defaultHalfLife,
                chain = listOf(type.optString("note").ifBlank { "历史事件关联" }),
                associations = type.optJSONObject("seed_map").toLinks(magnitude),
                invalidators = listOf(
                    "权威主体否认或事件逻辑不再成立",
                    "关联板块未跟随且市场快速反向",
                    "候选标的名称命中但无实质业务暴露",
                ),
                matchBasis = "历史骨架",
            )
        } else emptyList()
        return Library(
            rapidRules = rapidRules,
            historicalRules = historicalRules,
            historicalCases = cases,
            sourceCredibility = sources,
            empiricalNotes = rapid.optJSONArray("empirical_notes").toStringList(),
        )
    }

    fun evaluate(
        library: Library,
        title: String,
        source: String,
        now: LocalDateTime = LocalDateTime.now(),
        published: LocalDateTime? = now,
    ): Assessment {
        val text = title.trim()
        val rapid = library.rapidRules.filter { it.matches(text) }
            .maxByOrNull { it.severity * it.surprise }
        val rule = rapid ?: library.historicalRules.filter { it.matches(text) }
            .maxWithOrNull(compareBy<EventRule> { it.specificity(text) }
                .thenBy { it.severity * it.surprise })
        if (rule == null) return Assessment()

        var credibility = (library.sourceCredibility[source]
            ?: rule.defaultCredibility).coerceIn(0.0, 1.0)
        val official = credibility >= 0.95
        val rumor = rumorWords.any { text.contains(it) }
        val invalidated = refuteWords.any { text.contains(it) }
        val sourceStatus = when {
            invalidated -> "refuted"
            rumor -> "rumor"
            official -> "confirmed"
            else -> "unconfirmed"
        }
        if (rumor) credibility = minOf(credibility, rule.rumorCeiling)
        val freshness = if (published == null) 0.5 else {
            val age = Duration.between(published, now).seconds.coerceAtLeast(0L) / 60.0
            0.5.pow(age / rule.halfLifeMinutes.coerceAtLeast(1L))
        }
        val novelty = if (oldWords.any { text.contains(it) }) 0.10 else 1.0
        val importance = round1(100.0 * rule.severity * (0.5 + 0.5 * rule.surprise))
        var impact = round1(100.0 * credibility * rule.surprise * rule.severity *
            rule.propagation * freshness * novelty)
        val direction = if (invalidated) 0 else rule.direction
        if (invalidated) impact = 0.0
        val confidence = round2(credibility * if (published == null) 0.8 else 1.0)
        return Assessment(
            matched = true,
            eventType = rule.id,
            eventName = rule.name,
            matchBasis = rule.matchBasis,
            sourceStatus = sourceStatus,
            credibility = round2(credibility),
            unexpectedness = rule.surprise,
            severity = rule.severity,
            propagation = rule.propagation,
            freshness = round(freshness * 1000) / 1000,
            novelty = novelty,
            importanceScore = importance,
            marketImpactScore = impact,
            direction = direction,
            confidence = confidence,
            chain = rule.chain,
            associations = rule.associations.sortedByDescending { abs(it.delta) },
            stocks = rule.stocks.map { stock ->
                StockAssessment(
                    link = stock,
                    impactScore = round1(impact * stock.relevance * stock.exposure),
                    confidence = round2(confidence * stock.relevance),
                )
            },
            invalidators = rule.invalidators,
            invalidationTriggered = if (invalidated) "原文含否认/辟谣/无法复现" else "",
        )
    }

    private fun EventRule.matches(text: String): Boolean {
        val lower = text.lowercase()
        return if (matchAny) {
            keywordGroups.any { group -> group.any { lower.contains(it.lowercase()) } }
        } else {
            keywordGroups.isNotEmpty() && keywordGroups.all { group ->
                group.any { lower.contains(it.lowercase()) }
            }
        }
    }

    private fun EventRule.specificity(text: String): Int = keywordGroups.flatten()
        .filter { text.contains(it, ignoreCase = true) }.maxOfOrNull { it.length } ?: 0

    private fun JSONObject?.toDoubleMap(): Map<String, Double> {
        if (this == null) return emptyMap()
        val out = mutableMapOf<String, Double>()
        keys().forEach { key -> out[key] = optDouble(key, 0.0) }
        return out
    }

    private fun JSONObject?.toLinks(magnitude: Double): List<KeywordLink> {
        if (this == null) return emptyList()
        val out = mutableListOf<KeywordLink>()
        keys().forEach { key -> out.add(KeywordLink(key, optDouble(key) * magnitude)) }
        return out.sortedByDescending { abs(it.delta) }
    }

    private fun JSONArray?.toObjects(): List<JSONObject> =
        if (this == null) emptyList() else (0 until length()).map { getJSONObject(it) }

    private fun JSONArray?.toStringList(): List<String> =
        if (this == null) emptyList() else (0 until length()).map { optString(it) }

    private fun JSONArray?.toGroups(): List<List<String>> {
        if (this == null) return emptyList()
        return (0 until length()).map { i -> optJSONArray(i).toStringList() }
    }

    private fun round1(value: Double) = round(value * 10.0) / 10.0
    private fun round2(value: Double) = round(value * 100.0) / 100.0
}
