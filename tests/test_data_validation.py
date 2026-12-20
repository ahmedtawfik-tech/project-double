"""CSV schema validation: invalid data is rejected, never filled in."""
from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers  # noqa: F401  (adds the project root to sys.path)
from double.data import DataError, parse_csv_text


HEAD = "timestamp,symbol,open,high,low,close,volume\n"
GOOD = "2026-03-02 09:00:00,EURUSD,1.1000,1.1010,1.0990,1.1005,120\n"


class TestSchemaValidation(unittest.TestCase):
    def test_valid_row_accepted(self):
        ds = parse_csv_text(HEAD + GOOD + "2026-03-02 09:05:00,EURUSD,1.1005,1.1015,1.0995,1.1010,110\n")
        self.assertEqual(ds.total_bars(), 2)
        self.assertEqual(ds.symbols(), ["EURUSD"])

    def test_missing_price_rejected_not_filled(self):
        bad = "2026-03-02 09:00:00,EURUSD,1.1000,,1.0990,1.1005,120\n"
        with self.assertRaises(DataError) as ctx:
            parse_csv_text(HEAD + bad)
        text = str(ctx.exception)
        self.assertIn("missing or not a number", text)
        self.assertIn("refusing to invent a price", text)

    def test_inconsistent_ohlc_rejected(self):
        bad = "2026-03-02 09:00:00,EURUSD,1.1000,1.0990,1.0995,1.1005,120\n"
        with self.assertRaises(DataError) as ctx:
            parse_csv_text(HEAD + bad)
        self.assertIn("inconsistent OHLC", str(ctx.exception))

    def test_missing_column_rejected(self):
        with self.assertRaises(DataError) as ctx:
            parse_csv_text("timestamp,symbol,open,high,low,close\n" +
                           "2026-03-02 09:00:00,EURUSD,1.1,1.2,1.0,1.15\n")
        self.assertIn("missing required column", str(ctx.exception))

    def test_out_of_order_rejected(self):
        rows = GOOD + "2026-03-02 08:55:00,EURUSD,1.1000,1.1010,1.0990,1.1005,120\n"
        with self.assertRaises(DataError) as ctx:
            parse_csv_text(HEAD + rows)
        self.assertIn("out of order", str(ctx.exception))

    def test_duplicate_timestamp_rejected(self):
        with self.assertRaises(DataError) as ctx:
            parse_csv_text(HEAD + GOOD + GOOD)
        self.assertIn("duplicate timestamp", str(ctx.exception))

    def test_missing_candle_inside_session_flagged(self):
        rows = (HEAD + GOOD +
                "2026-03-02 09:05:00,EURUSD,1.1005,1.1015,1.0995,1.1010,110\n" +
                "2026-03-02 09:15:00,EURUSD,1.1010,1.1020,1.1000,1.1015,130\n")  # 09:10 skipped
        ds = parse_csv_text(rows)
        flags = [c.gap_before for c in ds.candles["EURUSD"]]
        self.assertEqual(flags, [False, False, True], "the bar after the hole must be flagged")

    def test_overnight_break_is_not_a_gap(self):
        rows = (HEAD + GOOD +
                "2026-03-03 09:00:00,EURUSD,1.1010,1.1020,1.1000,1.1015,130\n")
        ds = parse_csv_text(rows)
        self.assertFalse(ds.candles["EURUSD"][1].gap_before)


if __name__ == "__main__":
    unittest.main()
