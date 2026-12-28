# -*- coding: utf-8 -*-
import datetime as dt
import json
import os
import tempfile
import unittest
from unittest import mock

import _event_knowledge_graph as kg


def _series(base_a, ret_a, base_b, ret_b, length=700):
    dates = [(dt.date(2019, 1, 1) + dt.timedelta(days=i)).isoformat() for i in range(length)]
    closes = [100.0] * length
    for base, ret in ((base_a, ret_a), (base_b, ret_b)):
        closes[base] = 100.0
        for h in kg.DAY_HORIZONS:
            if base + h < length:
                closes[base + h] = 100.0 * (1.0 + ret / 100.0)
    snaps = [{"date": d, "open": c, "high": c, "low": c, "close": c, "volume": 1.0}
             for d, c in zip(dates, closes)]
    return dates, snaps


def _root(dates, base_a, base_b):
    return {
        "event_types": [{"id": "ai_breakthrough", "name": "AI", "direction": 1,
                         "seed_map": {"AI": 1.0}}],
        "rapid_impact": {"events": []},
        "instances": [
            {"id": "ai_a", "event": "ai_breakthrough", "start": dates[base_a], "end": "2020-12-31", "magnitude": 1.0},
            {"id": "ai_b", "event": "ai_breakthrough", "start": dates[base_b], "end": "2021-12-31", "magnitude": 1.0},
        ],
    }


class EventKnowledgeGraphTest(unittest.TestCase):
    def test_walk_forward_no_lookahead(self):
        dates, snaps = _series(100, 2.0, 500, 6.0)
        root = _root(dates, 100, 500)
        candidate = {"secid": "sh600000", "code": "600000", "name": "AI一号",
                     "links": [{"event_type": "ai_breakthrough", "keyword": "AI", "exposure": 1.0}]}
        with mock.patch.object(kg, "load_event_root", return_value=root), \
                mock.patch.object(kg, "load_local_prices", return_value={}), \
                mock.patch.object(kg, "fetch_universe", return_value=[{"code": "600000", "name": "AI一号", "mcap": 1}]), \
                mock.patch.object(kg, "fetch_price_cached",
                                  return_value={"secid": "sh600000", "name": "AI一号", "snaps": snaps, "src": "synthetic"}):
            graph = kg.build_graph(as_of="2022-12-31", max_per_keyword=1)
        samples = {s["sample_id"]: s for s in graph["samples"] if s.get("status") == "done"}
        self.assertEqual(len(samples), 2)
        b = samples["ai_b__sh600000__day"]
        self.assertEqual(b["predictions"]["1"]["prior_count"], 1)
        self.assertEqual(b["predictions"]["1"]["predicted"], 2.0)
        self.assertEqual(b["actual_returns"]["1"], 6.0)
        overall = graph["validation"]["overall"]["1"]
        self.assertEqual(overall["direction_hit_rate"], 1.0)

    def test_pending_when_forward_window_incomplete(self):
        dates, snaps = _series(100, 2.0, 689, 6.0, length=690)
        root = _root(dates, 100, 689)
        with mock.patch.object(kg, "load_event_root", return_value=root), \
                mock.patch.object(kg, "load_local_prices", return_value={}), \
                mock.patch.object(kg, "fetch_universe", return_value=[{"code": "600000", "name": "AI一号", "mcap": 1}]), \
                mock.patch.object(kg, "fetch_price_cached",
                                  return_value={"secid": "sh600000", "name": "AI一号", "snaps": snaps, "src": "synthetic"}):
            graph = kg.build_graph(as_of="2022-12-31", max_per_keyword=1)
        self.assertTrue(any(s["sample_id"] == "ai_b__sh600000__day" and s["status"] == "pending"
                            for s in graph["samples"]))

    def test_ingest_ledger_attaches_prediction_and_calibrates(self):
        tmp = tempfile.mkdtemp()
        graph_path = os.path.join(tmp, "kg.json")
        ledger_path = os.path.join(tmp, "ledger.jsonl")
        graph = {"meta": {}, "calibration": {"by_event_type": {}}, "samples": []}
        kg._dump_json(graph, graph_path)
        row = {
            "fingerprint": "fp1", "event_id": "evt-1", "event_type": "pboc_rate_cut_fast",
            "received_at": "2026-01-01 09:30:00", "direction": 1,
            "stocks": [{"code": "600030", "name": "中信证券", "exposure": 0.65, "direction": 1,
                        "outcomes": {"%dm" % m: {"return_pct": float(m)} for m in kg.MINUTE_HORIZONS}}],
        }
        with open(ledger_path, "w", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        import _event_impact as impact
        with mock.patch.object(impact, "LEDGER_FILE", ledger_path):
            result = kg.ingest_impact_ledger(graph_path)
        self.assertEqual(result["added"], 1)
        with open(graph_path, encoding="utf-8") as f:
            written = json.load(f)
        minute_mean = written["calibration"]["by_event_type"]["pboc_rate_cut_fast"]["5"]["mean"]
        self.assertEqual(minute_mean, 5.0)
        with open(ledger_path, encoding="utf-8") as f:
            rows = [json.loads(x) for x in f if x.strip()]
        self.assertIn("knowledge_graph_prediction", rows[0])


if __name__ == "__main__":
    unittest.main()
