"""Generate the synthetic demo dataset.

Deterministic (fixed seed) so the demo is reproducible. This is clearly
labelled synthetic data for a simulation, not market history.
"""
from __future__ import annotations

import csv
import os
import random
from datetime import datetime, timedelta

SYMBOLS = {
    "EURUSD": {"start": 1.0850, "vol": 0.00022, "tick": 0.00001},
    "XAUUSD": {"start": 2050.0, "vol": 0.42, "tick": 0.01},
}
SESSIONS = 10
BARS_PER_SESSION = 78  # 5-minute bars, 09:00 -> 15:25
START = datetime(2026, 11, 2, 9, 0)


def gen_symbol(symbol: str, cfg: dict, rng: random.Random):
    price = cfg["start"]
    tick = cfg["tick"]
    rows = []
    day = START
    session = 0
    while session < SESSIONS:
        if day.weekday() >= 5:  # skip weekends
            day += timedelta(days=1)
            continue
        drift = rng.uniform(-0.6, 0.9) * cfg["vol"]
        regime_left = rng.randint(20, 45)
        for i in range(BARS_PER_SESSION):
            ts = day + timedelta(minutes=5 * i)
            if regime_left <= 0:
                drift = rng.uniform(-0.6, 0.9) * cfg["vol"]
                regime_left = rng.randint(20, 45)
            regime_left -= 1
            shock = rng.gauss(0, 1) * cfg["vol"]
            step = drift + shock
            open_price = price
            close_price = max(tick * 10, open_price + step)
            wick_up = abs(rng.gauss(0, 0.7)) * cfg["vol"]
            wick_dn = abs(rng.gauss(0, 0.7)) * cfg["vol"]
            high = max(open_price, close_price) + wick_up
            low = min(open_price, close_price) - wick_dn
            base_vol = 1200 + rng.randint(0, 400)
            spike = rng.random() < 0.12
            volume = base_vol * (rng.uniform(1.8, 3.2) if spike else rng.uniform(0.6, 1.3))
            rows.append([
                ts.strftime("%Y-%m-%d %H:%M:%S"), symbol,
                round(open_price, 5), round(high, 5), round(low, 5), round(close_price, 5),
                int(volume),
            ])
            price = close_price
        session += 1
        day += timedelta(days=1)
    return rows


def main() -> None:
    out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "data", "sample_candles.csv")
    rng = random.Random(20261220)
    rows = []
    for symbol, cfg in SYMBOLS.items():
        rows.extend(gen_symbol(symbol, cfg, rng))
    rows.sort(key=lambda r: (r[0], r[1]))
    with open(out, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["timestamp", "symbol", "open", "high", "low", "close", "volume"])
        writer.writerows(rows)
    print("wrote %d rows to %s" % (len(rows), out))


if __name__ == "__main__":
    main()
