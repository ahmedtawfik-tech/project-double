"""CSV loading and strict schema validation.

Rules enforced here (see README):
  * the required columns must exist;
  * every value must be present and parse as a finite number;
  * prices must be positive, volume non-negative;
  * open/high/low/close must be internally consistent;
  * timestamps must parse and be strictly increasing per symbol.

Invalid data is REJECTED. Nothing is repaired, interpolated or filled with an
invented price. If one row is invalid the whole import fails and the reasons
are returned so the user can fix the file.
"""
from __future__ import annotations

import csv
import io
import math
import os
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

REQUIRED_COLUMNS = ["timestamp", "symbol", "open", "high", "low", "close", "volume"]
MAX_REPORTED_PROBLEMS = 60

TS_FORMATS = (
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%Y-%m-%d %H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S.%f",
    "%Y-%m-%d %H:%M:%S.%f",
)


class DataError(Exception):
    """Raised when a dataset fails validation. Carries every problem found."""

    def __init__(self, problems: List[str], filename: str = "") -> None:
        self.problems = problems
        self.filename = filename
        head = "CSV rejected (%d problem%s)" % (len(problems), "" if len(problems) == 1 else "s")
        if filename:
            head = "%s: %s" % (filename, head)
        super().__init__(head + ": " + "; ".join(problems[:8]))


@dataclass(frozen=True)
class Candle:
    ts: datetime
    symbol: str
    open: float
    high: float
    low: float
    close: float
    volume: float
    gap_before: bool = False
    gap_multiple: float = 1.0


@dataclass
class Dataset:
    candles: Dict[str, List[Candle]]
    timeline: List[Tuple[datetime, str, int]]
    interval_minutes: Dict[str, float]
    source: str = "sample"
    source_offset: int = 0
    source_total_bars: int = 0

    def symbols(self) -> List[str]:
        return sorted(self.candles.keys())

    def total_bars(self) -> int:
        return sum(len(v) for v in self.candles.values())

    def segments(self) -> Dict[str, Tuple[datetime, datetime]]:
        """Chronological train / validation / sealed test windows by time."""
        if not self.timeline:
            return {}
        start = self.timeline[0][0]
        end = self.timeline[-1][0]
        span = (end - start).total_seconds()
        return {
            "train": (start, start + _td(span * 0.60)),
            "validation": (start + _td(span * 0.60), start + _td(span * 0.80)),
            "test_sealed": (start + _td(span * 0.80), end),
        }


def _td(seconds: float):
    from datetime import timedelta

    return timedelta(seconds=seconds)


def _parse_ts(raw: str) -> Optional[datetime]:
    text = raw.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1]
    offset = None
    if len(text) > 19 and (text[-6] in "+-" and text[-3] == ":"):
        offset = text[-6:]
        text = text[:-6]
    for fmt in TS_FORMATS:
        try:
            dt = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if offset:
            sign = 1 if offset[0] == "+" else -1
            minutes = int(offset[1:3]) * 60 + int(offset[4:6])
            from datetime import timedelta

            dt = dt - sign * timedelta(minutes=minutes)
        return dt
    return None


def _num(raw: str) -> Optional[float]:
    text = raw.strip()
    if text == "" or text.lower() in ("nan", "null", "none", "na", "n/a", "-"):
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    if not math.isfinite(value):
        return None
    return value


def parse_csv_text(text: str, filename: str = "upload.csv") -> Dataset:
    """Validate and parse a candle CSV. Raises DataError on any problem."""
    problems: List[str] = []
    if text is None or not text.strip():
        raise DataError(["file is empty"], filename)

    # tolerate a UTF-8 BOM that Windows Excel likes to add
    text = text.lstrip("\ufeff")
    reader = csv.reader(io.StringIO(text))
    try:
        header = next(reader)
    except StopIteration:
        raise DataError(["file is empty"], filename)

    header = [h.strip().lower() for h in header]
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        raise DataError(
            ["missing required column(s): %s (required: %s)" % (", ".join(missing), ", ".join(REQUIRED_COLUMNS))],
            filename,
        )
    index = {name: header.index(name) for name in REQUIRED_COLUMNS}

    rows: List[Candle] = []
    seen_ts: Dict[str, set] = {}
    last_ts: Dict[str, datetime] = {}
    row_number = 1  # header is row 1

    for raw_row in reader:
        row_number += 1
        if not raw_row or all(not c.strip() for c in raw_row):
            continue  # blank line, harmless
        if len(raw_row) < len(header):
            problems.append("row %d: expected %d fields, found %d" % (row_number, len(header), len(raw_row)))
            continue

        ts = _parse_ts(raw_row[index["timestamp"]])
        symbol = raw_row[index["symbol"]].strip().upper()
        o = _num(raw_row[index["open"]])
        h = _num(raw_row[index["high"]])
        l = _num(raw_row[index["low"]])
        c = _num(raw_row[index["close"]])
        v = _num(raw_row[index["volume"]])

        if ts is None:
            problems.append("row %d: unreadable timestamp %r" % (row_number, raw_row[index["timestamp"]]))
        if not symbol:
            problems.append("row %d: empty symbol" % row_number)
        for name, value in (("open", o), ("high", h), ("low", l), ("close", c), ("volume", v)):
            if value is None:
                problems.append(
                    "row %d: %s is missing or not a number (%r) - refusing to invent a price"
                    % (row_number, name, raw_row[index[name]])
                )
        if ts is None or not symbol or None in (o, h, l, c, v):
            continue

        if min(o, h, l, c) <= 0:
            problems.append("row %d: prices must be positive" % row_number)
            continue
        if v < 0:
            problems.append("row %d: volume must be zero or positive" % row_number)
            continue
        if h < max(o, c) or l > min(o, c) or h < l:
            problems.append(
                "row %d: inconsistent OHLC (open=%s high=%s low=%s close=%s)" % (row_number, o, h, l, c)
            )
            continue
        if ts in seen_ts.setdefault(symbol, set()):
            problems.append("row %d: duplicate timestamp %s for %s" % (row_number, ts.isoformat(), symbol))
            continue
        if symbol in last_ts and ts <= last_ts[symbol]:
            problems.append(
                "row %d: timestamps out of order for %s (%s after %s)"
                % (row_number, symbol, ts.isoformat(), last_ts[symbol].isoformat())
            )
            continue

        seen_ts[symbol].add(ts)
        last_ts[symbol] = ts
        rows.append(Candle(ts=ts, symbol=symbol, open=o, high=h, low=l, close=c, volume=v))

        if len(problems) > 200:
            problems.append("too many problems, stopped reading at row %d" % row_number)
            break

    if problems:
        raise DataError(problems[:MAX_REPORTED_PROBLEMS], filename)
    if not rows:
        raise DataError(["file contains no data rows"], filename)

    candles: Dict[str, List[Candle]] = {}
    for candle in rows:
        candles.setdefault(candle.symbol, []).append(candle)
    for symbol in candles:
        candles[symbol].sort(key=lambda x: x.ts)

    interval_minutes: Dict[str, float] = {}
    for symbol, series in candles.items():
        if len(series) < 2:
            raise DataError(["%s has fewer than 2 candles; cannot replay" % symbol], filename)
        deltas = [
            (series[i].ts - series[i - 1].ts).total_seconds() / 60.0 for i in range(1, len(series))
        ]
        deltas.sort()
        # the smallest observed spacing is the bar interval; a hole only makes
        # a delta larger, never smaller, so this stays stable when data is missing
        interval_minutes[symbol] = deltas[0]

    timeline = []
    for symbol, series in candles.items():
        for i, candle in enumerate(series):
            timeline.append((candle.ts, symbol, i))
    timeline.sort(key=lambda x: (x[0], x[1]))

    dataset = Dataset(candles=candles, timeline=timeline, interval_minutes=interval_minutes, source=filename)
    dataset = annotate_gaps(dataset)
    return dataset


def annotate_gaps(dataset: Dataset, gap_multiple: float = 2.0) -> Dataset:
    """Flag bars that follow a hole in the series (missing candles).

    A flagged bar is 'stale data' for risk purposes: no new position may be
    opened on it or on the bar immediately after it.
    """
    new_candles: Dict[str, List[Candle]] = {}
    for symbol, series in dataset.candles.items():
        interval = dataset.interval_minutes.get(symbol, 0) or 0
        out: List[Candle] = []
        for i, candle in enumerate(series):
            if i == 0 or interval <= 0:
                out.append(candle)
                continue
            delta = (candle.ts - series[i - 1].ts).total_seconds() / 60.0
            multiple = delta / interval
            # an overnight/weekend session break is not missing data; a hole
            # shorter than 4 hours inside a session is.
            session_break = delta >= 240.0
            out.append(replace(candle, gap_before=(multiple >= gap_multiple and not session_break),
                               gap_multiple=multiple))
        new_candles[symbol] = out
    dataset.candles = new_candles
    return dataset


def load_csv_file(path: str) -> Dataset:
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        return parse_csv_text(fh.read(), os.path.basename(path))


def dataset_summary(dataset: Dataset) -> Dict[str, object]:
    first = dataset.timeline[0][0].isoformat(sep=" ") if dataset.timeline else None
    last = dataset.timeline[-1][0].isoformat(sep=" ") if dataset.timeline else None
    gaps = sum(1 for s in dataset.candles.values() for c in s if c.gap_before)
    return {
        "source": dataset.source,
        "symbols": dataset.symbols(),
        "bars": dataset.total_bars(),
        "first_ts": first,
        "last_ts": last,
        "interval_minutes": dataset.interval_minutes,
        "gaps": gaps,
    }


def slice_by_index(dataset: Dataset, start_index: int, count: int) -> Dataset:
    """Take one chronological window out of a dataset, keeping every symbol.

    Used so each scheduled run replays a different slice of the same sample
    file. The file itself is never modified. The window keeps its own gap
    flags, and records where it came from so the snapshot is attributable.
    """
    total = len(dataset.timeline)
    if total == 0:
        raise ValueError("dataset has no bars")
    start = max(0, min(int(start_index), max(0, total - 1)))
    count = max(2, min(int(count), total - start))
    selected = dataset.timeline[start:start + count]

    per_symbol: Dict[str, List[Candle]] = {}
    for ts, symbol, idx in selected:
        per_symbol.setdefault(symbol, []).append(dataset.candles[symbol][idx])
    for symbol in list(per_symbol):
        if len(per_symbol[symbol]) < 2:
            del per_symbol[symbol]
    if not per_symbol:
        raise ValueError("window holds fewer than 2 bars for every symbol")

    timeline = []
    for symbol, series in per_symbol.items():
        for i, candle in enumerate(series):
            timeline.append((candle.ts, symbol, i))
    timeline.sort(key=lambda x: (x[0], x[1]))

    window = Dataset(candles=per_symbol, timeline=timeline,
                     interval_minutes={s: dataset.interval_minutes.get(s, 0) for s in per_symbol},
                     source=dataset.source, source_offset=start,
                     source_total_bars=dataset.source_total_bars or total)
    return annotate_gaps(window)
