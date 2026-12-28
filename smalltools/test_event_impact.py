# -*- coding: utf-8 -*-
import datetime
import json
import os
import tempfile
import unittest

import _event_impact as impact


NOW = datetime.datetime(2026, 12, 4, 12, 0, 5)


class EventImpactTest(unittest.TestCase):
    def test_rsa_rumor_has_high_importance_but_low_credibility(self):
        result = impact.assess_news({
            "title": "消息称研究人员已破解RSA加密，量子密码概念受关注",
            "src": "eastmoney", "time": "2026-12-04 11:59:00",
        }, now=NOW)
        self.assertTrue(result["matched"])
        self.assertEqual(result["event_type"], "crypto_rsa_break")
        self.assertEqual(result["source_status"], "rumor")
        self.assertEqual(result["direction"], 1)
        self.assertLessEqual(result["credibility"], 0.35)
        self.assertGreater(result["importance_score"], 90)
        self.assertEqual(result["stocks"][0]["code"], "688027")
        self.assertIsNone(result["stocks"][0]["priced_in"])
        self.assertIsNone(result["stocks"][0]["remaining_tradability"])
        self.assertEqual(result["outcome_status"], "pending")
        self.assertEqual(result["publish_to_received_seconds"], 65.0)
        self.assertEqual(result["receive_to_parse_seconds"], 0.0)

    def test_official_rate_cut_is_confirmed(self):
        result = impact.assess_news({
            "title": "中国人民银行宣布下调政策利率10个基点",
            "src": "pbc", "time": "2026-12-04 12:00:00",
        }, now=NOW)
        self.assertTrue(result["matched"])
        self.assertEqual(result["event_type"], "pboc_rate_cut_fast")
        self.assertEqual(result["source_status"], "confirmed")
        self.assertGreaterEqual(result["credibility"], 0.99)
        self.assertEqual(result["direction"], 1)

    def test_old_repeated_news_has_low_novelty_and_freshness(self):
        result = impact.assess_news({
            "title": "回顾：此前有消息称RSA曾被破解",
            "src": "sina", "time": "2026-12-01 12:00:00",
        }, now=NOW)
        self.assertTrue(result["matched"])
        self.assertEqual(result["novelty"], 0.1)
        self.assertLess(result["freshness"], 0.01)
        self.assertLess(result["market_impact_score"], 1.0)

    def test_historical_ai_skeleton_matches_similar_news(self):
        result = impact.assess_news({
            "title": "英伟达发布新一代GPU，数据中心算力需求上修",
            "src": "wallstreetcn", "time": "2026-12-04 11:59:00",
        }, now=NOW)
        self.assertTrue(result["matched"])
        self.assertEqual(result["event_type"], "ai_breakthrough")
        self.assertEqual(result["match_basis"], "historical")
        self.assertIn("光模块", [a["keyword"] for a in result["associations"]])
        self.assertEqual(result["stocks"], [])

    def test_unmapped_news_is_not_an_event(self):
        result = impact.assess_news({"title": "某公司召开年度工作会议"}, now=NOW)
        self.assertFalse(result["matched"])
        self.assertEqual(result["stocks"], [])

    def test_refutation_invalidates_original_direction(self):
        result = impact.assess_news({
            "title": "官方辟谣：网传RSA被破解消息不实",
            "src": "xinhua", "time": "2026-12-04 11:59:00",
        }, now=NOW)
        self.assertTrue(result["matched"])
        self.assertEqual(result["source_status"], "refuted")
        self.assertEqual(result["direction"], 0)
        self.assertEqual(result["market_impact_score"], 0)
        self.assertTrue(all(s["remaining_tradability"] == 0 for s in result["stocks"]))

    def test_limit_up_is_not_remaining_tradable_opportunity(self):
        result = impact.assess_news({
            "title": "消息称RSA加密被破解", "src": "eastmoney",
            "quotes": {"688027": {"pct": 20.0, "limit_up": True}},
        }, now=NOW)
        stock = result["stocks"][0]
        self.assertEqual(stock["remaining_tradability"], 0)
        self.assertEqual(stock["tradability_status"], "涨停或不可交易")

    def test_ledger_deduplicates_and_records_real_outcome_only(self):
        item = {"title": "消息称RSA加密被破解", "src": "eastmoney",
                "time": "2026-12-04 11:59:00", "received_at": "2026-12-04 12:00:02",
                "url": "https://example.invalid/rsa"}
        with tempfile.TemporaryDirectory() as folder:
            ledger = os.path.join(folder, "ledger.jsonl")
            added = impact.process_items([item, item], now=NOW, ledger_path=ledger)
            self.assertEqual(len(added), 1)
            self.assertEqual(impact.process_items([item], now=NOW, ledger_path=ledger), [])
            row = added[0]
            self.assertEqual(row["publish_to_received_seconds"], 62.0)
            self.assertEqual(row["receive_to_parse_seconds"], 3.0)
            self.assertTrue(impact.record_market_move(row["event_id"], "688027",
                                                      "2026-12-04 12:01:02", 1.1,
                                                      ledger_path=ledger))
            moved = impact._load_ledger(ledger)[0]["stocks"][0]
            self.assertEqual(moved["first_market_move_at"], "2026-12-04 12:01:02")
            self.assertEqual(moved["first_move_pct"], 1.1)
            self.assertTrue(impact.record_outcome(row["event_id"], "688027", 5,
                                                  "2026-12-04 12:05:02", 2.3,
                                                  ledger_path=ledger))
            saved = impact._load_ledger(ledger)[0]
            self.assertEqual(saved["stocks"][0]["outcomes"]["5m"]["return_pct"], 2.3)
            self.assertIsNone(saved["stocks"][0]["outcomes"]["15m"])
            self.assertEqual(saved["outcome_status"], "partial")
            pending = impact.pending_outcomes(now=NOW, ledger_path=ledger)
            self.assertEqual(len(pending), 19)
            self.assertFalse(any(t["horizon"] == "5m" and t["code"] == "688027" for t in pending))


if __name__ == "__main__":
    unittest.main()
