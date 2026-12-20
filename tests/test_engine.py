"""Engine guarantees: fills, costs, limits, missing data, no future leakage."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers

from double.data import load_csv_file, parse_csv_text
from double.engine import Engine


def run_engine(dataset, config, guard=None):
    engine = Engine(dataset, config)
    limit = guard or (len(dataset.timeline) + 10)
    steps = 0
    while steps < limit and engine.step() is not None:
        steps += 1
    return engine


class TestFillsAndCosts(unittest.TestCase):
    def setUp(self):
        self.ds = helpers.dataset_from_bars(helpers.breakout_series())
        self.cfg = helpers.permissive_config()
        self.engine = run_engine(self.ds, self.cfg)

    def test_a_trade_happens_and_is_journaled(self):
        self.assertGreaterEqual(len(self.engine.trades), 1)
        trade = self.engine.trades[0]
        self.assertGreater(trade.qty, 0)
        self.assertIn(trade.exit_reason, ("TARGET", "STOP", "TIME"))

    def test_fill_is_next_bar_open_not_the_decision_bar(self):
        order = self.engine.orders[0]
        series = self.ds.candles[order.symbol]
        next_open = series[order.created_index + 1].open
        slip = self.cfg.risk["slippage_bps_per_side"] / 10000.0
        trade = self.engine.trades[0]
        self.assertAlmostEqual(trade.entry_price, round(next_open * (1 + slip), 6), places=6)
        self.assertNotAlmostEqual(trade.entry_price, series[order.created_index].close, places=6)

    def test_fee_accounting_is_exact(self):
        trade = self.engine.trades[0]
        fee_bps = self.cfg.risk["fee_bps_per_side"]
        entry_notional = trade.entry_price * trade.qty
        exit_notional = trade.exit_price * trade.qty
        expected_fees = (entry_notional + exit_notional) * fee_bps / 10000.0
        self.assertAlmostEqual(trade.fees, expected_fees, places=4)
        self.assertAlmostEqual(trade.gross_pnl, (trade.exit_price - trade.entry_price) * trade.qty, delta=0.05)
        self.assertAlmostEqual(trade.net_pnl, trade.gross_pnl - trade.fees, delta=0.01)
        self.assertLess(trade.net_pnl, trade.gross_pnl, "costs must reduce the result")

    def test_equity_equals_cash_plus_open_positions(self):
        engine = self.engine
        expected = engine.cash + sum(
            p.qty * engine.last_close.get(s, p.entry_price) for s, p in engine.positions.items())
        self.assertAlmostEqual(engine.equity, expected, places=6)


class TestIntrabarConservatism(unittest.TestCase):
    def test_bar_touching_stop_and_target_is_booked_as_a_stop(self):
        base = 1.1000
        bars = [(base, base + 0.0002, base - 0.0002, base, 100) for _ in range(8)]
        bars.append((base, base + 0.0045, base - 0.0002, base + 0.0040, 900))
        bars.append((base + 0.0040, base + 0.0300, base - 0.0300, base + 0.0040, 400))
        bars.append((base + 0.0040, base + 0.0042, base + 0.0038, base + 0.0040, 200))
        ds = helpers.dataset_from_bars(bars)
        cfg = helpers.permissive_config()
        engine = run_engine(ds, cfg)
        self.assertEqual(len(engine.trades), 1)
        trade = engine.trades[0]
        self.assertTrue(trade.exit_reason.startswith("STOP"), trade.exit_reason)
        slip = cfg.risk["slippage_bps_per_side"] / 10000.0
        stop = engine.orders[0].stop
        self.assertAlmostEqual(trade.exit_price, round(stop * (1 - slip), 6), places=6)


class TestPositionLimits(unittest.TestCase):
    def test_never_more_than_the_configured_number_of_open_positions(self):
        ds = load_csv_file(helpers.SAMPLE)
        cfg = helpers.permissive_config(risk={"max_open_positions": 1})
        engine = Engine(ds, cfg)
        peak = 0
        while engine.step() is not None:
            peak = max(peak, len(engine.positions))
        self.assertEqual(peak, 1)
        self.assertTrue(any("الحد الأقصى" in r.reason for r in engine.rejections))

    def test_exposure_cap_rejects(self):
        from double.agents import risk

        ds, cfg, view, cand, proposal = helpers.make_proposal()
        state = helpers.base_state(proposal, exposure=9990.0)
        verdict = risk.check(proposal, state, cfg.risk)
        self.assertEqual(verdict["status"], "REJECTED")
        self.assertIn("التعرض", verdict["reason"])


class TestMissingCandles(unittest.TestCase):
    def test_gap_blocks_new_orders(self):
        head = "timestamp,symbol,open,high,low,close,volume\n"
        rows = []
        base = 1.1000
        times = ["09:00", "09:05", "09:10", "09:15", "09:20", "09:25", "09:30", "09:35"]
        for t in times:
            rows.append("2026-03-02 %s:00,EURUSD,%s,%s,%s,%s,100" % (
                t, base, base + 0.0002, base - 0.0002, base))
        rows.append("2026-03-02 09:45:00,EURUSD,1.1000,1.1045,1.0998,1.1040,900")
        rows.append("2026-03-02 09:50:00,EURUSD,1.1040,1.1045,1.1035,1.1042,120")
        ds = parse_csv_text(head + "\n".join(rows) + "\n")
        self.assertTrue(ds.candles["EURUSD"][-2].gap_before)
        engine = run_engine(ds, helpers.permissive_config())
        self.assertEqual(len(engine.orders), 0, "no order may be created across a data gap")


class TestNoFutureData(unittest.TestCase):
    def test_view_cannot_reach_later_bars(self):
        ds = load_csv_file(helpers.SAMPLE)
        engine = Engine(ds, helpers.permissive_config())
        view = engine.view("EURUSD", 40)
        self.assertEqual(len(view), 41)
        self.assertEqual(view.last().ts, ds.candles["EURUSD"][40].ts)
        self.assertTrue(all(b.ts <= view.last().ts for b in view.bars()))
        with self.assertRaises(IndexError):
            engine.view("EURUSD", len(ds.candles["EURUSD"]))

    def test_truncated_data_gives_identical_earlier_trades(self):
        full = load_csv_file(helpers.SAMPLE)
        cfg = helpers.default_config()
        cut_index = int(len(full.timeline) * 0.6)
        cut_ts = full.timeline[cut_index][0]

        with open(helpers.SAMPLE, encoding="utf-8") as fh:
            truncated = parse_csv_text(fh.read(), "cut.csv")
        for symbol, series in list(truncated.candles.items()):
            truncated.candles[symbol] = [c for c in series if c.ts < cut_ts]
        truncated.timeline = [(c.ts, s, i) for s, series in truncated.candles.items()
                              for i, c in enumerate(series) if c.ts < cut_ts]
        truncated.timeline.sort(key=lambda x: (x[0], x[1]))

        full_engine = run_engine(full, cfg)
        cut_engine = run_engine(truncated, cfg)

        def shape(engine, before_ts):
            return [(t.symbol, t.entry_ts, t.entry_price, t.exit_price, t.net_pnl)
                    for t in engine.trades if t.exit_ts < before_ts]

        cut_last = truncated.timeline[-1][0].isoformat(sep=" ")
        self.assertGreater(len(cut_engine.trades), 0)
        self.assertEqual(shape(cut_engine, cut_last), shape(full_engine, cut_last))


if __name__ == "__main__":
    unittest.main()
