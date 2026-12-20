"""The single, narrow door through which agents may look at market data.

A MarketView is built for one symbol at one replay index and exposes only
candles 0..index inclusive. There is no method that can reach a later bar, so
"no future data" is a property of the object, not a promise in a comment.
"""
from __future__ import annotations

from typing import Dict, List, Sequence

from .data import Candle


class MarketView:
    __slots__ = ("_series", "_index", "symbol")

    def __init__(self, series: Sequence[Candle], index: int, symbol: str) -> None:
        if index < 0 or index >= len(series):
            raise IndexError("index %d outside series of %d bars" % (index, len(series)))
        self._series = series
        self._index = index
        self.symbol = symbol

    @property
    def index(self) -> int:
        return self._index

    def bars(self) -> List[Candle]:
        """Candles visible now, oldest first. Never includes the next bar."""
        return list(self._series[: self._index + 1])

    def window(self, count: int) -> List[Candle]:
        start = max(0, self._index + 1 - count)
        return list(self._series[start : self._index + 1])

    def last(self) -> Candle:
        return self._series[self._index]

    def closes(self, count: int) -> List[float]:
        return [c.close for c in self.window(count)]

    def highs(self, count: int) -> List[float]:
        return [c.high for c in self.window(count)]

    def lows(self, count: int) -> List[float]:
        return [c.low for c in self.window(count)]

    def volumes(self, count: int) -> List[float]:
        return [c.volume for c in self.window(count)]

    def __len__(self) -> int:
        return self._index + 1

    def describe(self) -> Dict[str, object]:
        return {"symbol": self.symbol, "index": self._index, "bars_visible": self._index + 1}
