"""Rolling windows: a different slice each run, same deterministic logic."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers

from double.config import Config
from double.data import load_csv_file, slice_by_index
from double.desk import Desk
from double.engine import Engine
from double.live import auto_offset


class TestRollingWindow(unittest.TestCase):
    def setUp(self):
        self.full = load_csv_file(helpers.SAMPLE)

    def test_window_has_the_requested_size_and_records_its_origin(self):
        window = slice_by_index(self.full, 700, 520)
        self.assertEqual(window.total_bars(), 520)
        self.assertEqual(window.source_offset, 700)
        self.assertEqual(window.source_total_bars, self.full.total_bars())
        self.assertEqual(window.timeline[0][0], self.full.timeline[700][0])
        self.assertLess(window.timeline[-1][0], self.full.timeline[-1][0])

    def test_different_windows_give_different_results(self):
        results = []
        for start in (0, 300, 700, 1040):
            window = slice_by_index(self.full, start, 400)
            engine = Engine(window, Config())
            while engine.step() is not None:
                pass
            results.append((engine.stats()["trades"], round(engine.stats()["net_pnl"], 4)))
        self.assertGreater(len(set(results)), 1, "windows must not all produce identical results")

    def test_same_window_is_reproducible(self):
        first = slice_by_index(self.full, 500, 400)
        second = slice_by_index(self.full, 500, 400)
        a = Engine(first, Config())
        b = Engine(second, Config())
        while a.step() is not None:
            pass
        while b.step() is not None:
            pass
        self.assertEqual([t.__dict__ for t in a.trades], [t.__dict__ for t in b.trades])

    def test_snapshot_carries_the_window(self):
        window = slice_by_index(self.full, 640, 480)
        desk = Desk(window, Config())
        while not desk.engine.finished:
            desk.step(200)
        snap = desk.snapshot()
        self.assertEqual(snap["window"]["bars"], 480)
        self.assertEqual(snap["window"]["offset_bars"], 640)
        self.assertEqual(snap["window"]["source_total_bars"], self.full.total_bars())
        self.assertEqual(snap["window"]["start"], window.timeline[0][0].isoformat(sep=" "))

    def test_auto_offset_stays_inside_the_file(self):
        for total, size in ((1560, 520), (1560, 1560), (100, 40)):
            offset = auto_offset(total, size)
            self.assertGreaterEqual(offset, 0)
            self.assertLess(offset, max(1, total - size) + 1)


if __name__ == "__main__":
    unittest.main()
