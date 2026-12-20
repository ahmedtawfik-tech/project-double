"""The research view must never touch the sealed test window."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers

from double import research
from double.data import load_csv_file


class TestResearchIsolation(unittest.TestCase):
    def setUp(self):
        self.ds = load_csv_file(helpers.SAMPLE)
        self.cfg = helpers.default_config()
        self.change = {"status": "PROPOSAL", "set": {"reward_risk": 2.5}}

    def test_comparison_runs_on_validation_window(self):
        result = research.compare(self.ds, self.cfg.strategy, self.cfg.risk, self.change)
        self.assertTrue(result["ok"])
        self.assertEqual(result["segment"]["name"], "validation")
        self.assertGreater(result["segment"]["bars"], 0)
        self.assertGreater(result["sealed_test"]["bars"], 0)
        self.assertIn(result["verdict"], (
            "النسخة المقترحة أفضل على بيانات التحقق", "النسخة الأساسية أفضل",
            "لا فرق", "لا يوجد دليل كافٍ"))

    def test_changing_sealed_data_does_not_change_the_comparison(self):
        first = research.compare(self.ds, self.cfg.strategy, self.cfg.risk, self.change)
        from dataclasses import replace
        from double.data import Dataset

        start, _ = self.ds.segments()["test_sealed"]
        scaled = {}
        for symbol, series in self.ds.candles.items():
            scaled[symbol] = [
                replace(c, open=c.open * 1.5, high=c.high * 1.5, low=c.low * 1.5, close=c.close * 1.5)
                if c.ts >= start else c for c in series]
        altered = Dataset(candles=scaled, timeline=self.ds.timeline,
                          interval_minutes=self.ds.interval_minutes, source=self.ds.source)
        second = research.compare(altered, self.cfg.strategy, self.cfg.risk, self.change)
        self.assertEqual(first["delta_net_pnl"], second["delta_net_pnl"])
        self.assertEqual(first["verdict"], second["verdict"])


if __name__ == "__main__":
    unittest.main()
