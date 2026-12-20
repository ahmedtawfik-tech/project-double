"""Shared helpers for the test suite."""
from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from double.config import Config  # noqa: E402
from double.data import parse_csv_text  # noqa: E402
from double.research import RunConfig  # noqa: E402

SAMPLE = os.path.join(ROOT, "data", "sample_candles.csv")

PERMISSIVE_STRATEGY = {
    "version": 1, "breakout_lookback": 3, "volume_multiplier": 1.0, "volume_lookback": 3,
    "trend_fast": 2, "trend_slow": 3, "atr_period": 2, "stop_buffer_atr": 0.0,
    "swing_lookback": 2, "reward_risk": 1.0, "min_bars_required": 5, "max_hold_bars": 50,
}

PERMISSIVE_RISK = {
    "version": 1, "max_position_pct_equity": 90.0, "max_total_exposure_pct": 95.0,
    "max_open_positions": 5, "risk_per_trade_pct": 10.0, "max_drawdown_pct": 90.0,
    "max_bars_approval_age": 2, "min_stop_distance_pct": 0.0001,
    "max_stop_distance_pct": 50.0, "fee_bps_per_side": 10.0,
    "slippage_bps_per_side": 10.0, "max_gap_multiple": 2.0,
}


def csv_from_rows(rows) -> str:
    head = "timestamp,symbol,open,high,low,close,volume"
    body = "\n".join(",".join(str(x) for x in r) for r in rows)
    return head + "\n" + body + "\n"


def dataset_from_bars(bars, symbol="EURUSD", start=datetime(2026, 3, 2, 9, 0), step_minutes=5):
    """bars: list of (open, high, low, close, volume)."""
    rows = []
    ts = start
    for o, h, l, c, v in bars:
        rows.append([ts.strftime("%Y-%m-%d %H:%M:%S"), symbol, o, h, l, c, v])
        ts += timedelta(minutes=step_minutes)
    return parse_csv_text(csv_from_rows(rows), "test.csv")


def permissive_config(strategy=None, risk=None) -> RunConfig:
    s = dict(PERMISSIVE_STRATEGY)
    r = dict(PERMISSIVE_RISK)
    if strategy:
        s.update(strategy)
    if risk:
        r.update(risk)
    return RunConfig(s, r)


def default_config() -> Config:
    return Config()


def breakout_series(n_before=8, n_after=40, base=1.1000):
    """A flat market, one strong breakout bar with volume, then a drift up."""
    bars = []
    for i in range(n_before):
        bars.append((base, base + 0.0002, base - 0.0002, base, 100))
    breakout_open = base
    breakout_close = base + 0.0040
    bars.append((breakout_open, breakout_close + 0.0005, breakout_open - 0.0002,
                 breakout_close, 900))
    price = breakout_close
    for i in range(n_after):
        price += 0.0002
        bars.append((price, price + 0.0003, price - 0.0003, price, 120))
    return bars


def make_proposal(cfg=None, index=8):
    """Run Scout and Analyst on a crafted breakout so a real proposal exists."""
    from double.agents import analyst, scout
    from double.market import MarketView

    cfg = cfg or permissive_config()
    ds = dataset_from_bars(breakout_series())
    series = ds.candles["EURUSD"]
    view = MarketView(series, index, "EURUSD")
    candidate = scout.scan(view, cfg.strategy, {"flags": [], "blocked": False})
    proposal = analyst.analyse(view, candidate, cfg.strategy, cfg.risk, 10000.0)
    return ds, cfg, view, candidate, proposal


def base_state(proposal, **overrides):
    state = {
        "equity": 10000.0, "cash": 10000.0, "exposure": 0.0, "open_positions": 0,
        "open_symbols": [], "pending_symbols": [], "drawdown_pct": 0.0,
        "now_index": proposal.get("created_index", 8), "max_age_bars": 2,
        "seen_proposal_ids": set(), "seen_order_ids": set(), "gate_reasons": [],
    }
    state.update(overrides)
    return state
