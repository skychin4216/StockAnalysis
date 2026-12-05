package com.chin.stockanalysis.strategy.attention

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.time.LocalDateTime

class AttentionEngineTest {
    private val library by lazy {
        File("src/main/assets/macro_events/event_library.json").readText()
            .let(AttentionEngine::parse)
    }
    private val now = LocalDateTime.of(2026, 12, 4, 12, 0, 5)

    @Test
    fun rsaRumorUsesRapidRuleAndKeepsLowCredibility() {
        val result = AttentionEngine.evaluate(
            library, "消息称研究人员已破解RSA加密，量子密码概念受关注", "eastmoney", now,
        )
        assertTrue(result.matched)
        assertEquals("crypto_rsa_break", result.eventType)
        assertEquals("rumor", result.sourceStatus)
        assertEquals(0.35, result.credibility, 0.001)
        assertEquals("688027", result.stocks.first().link.code)
        assertTrue(result.importanceScore > 90)
    }

    @Test
    fun officialRateCutHasHigherImpactThanRsaRumor() {
        val rumor = AttentionEngine.evaluate(library, "消息称RSA加密被破解", "eastmoney", now)
        val official = AttentionEngine.evaluate(
            library, "中国人民银行宣布下调政策利率10个基点", "pbc", now,
        )
        assertEquals("confirmed", official.sourceStatus)
        assertEquals(0.99, official.credibility, 0.001)
        assertTrue(official.marketImpactScore > rumor.marketImpactScore)
    }

    @Test
    fun similarAiNewsUsesHistoricalSkeleton() {
        val result = AttentionEngine.evaluate(
            library, "英伟达发布新一代GPU，数据中心算力需求上修", "wallstreetcn", now,
        )
        assertTrue(result.matched)
        assertEquals("ai_breakthrough", result.eventType)
        assertEquals("历史骨架", result.matchBasis)
        assertTrue(result.associations.any { it.keyword == "光模块" })
        assertTrue(result.stocks.isEmpty())
    }

    @Test
    fun unmappedNewsDoesNotForceAssociation() {
        val result = AttentionEngine.evaluate(library, "某公司召开年度工作会议", "eastmoney", now)
        assertFalse(result.matched)
    }
}
