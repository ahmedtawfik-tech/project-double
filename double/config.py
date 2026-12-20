"""Configuration loading, validation and versioning.

All limits are research settings. If a required setting is missing, is not a
number, or falls outside a sane range, the config is rejected and the system
refuses to open new positions (fail closed).
"""
from __future__ import annotations

import json
import os
import shutil
import time
from typing import Any, Dict, List, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_DIR = os.path.join(ROOT, "config")
VERSIONS_DIR = os.path.join(CONFIG_DIR, "versions")

STRATEGY_FILE = os.path.join(CONFIG_DIR, "strategy.json")
RISK_FILE = os.path.join(CONFIG_DIR, "risk_limits.json")
AGENTS_FILE = os.path.join(CONFIG_DIR, "agents.json")

# key -> (min, max) allowed range for each risk limit
RISK_SCHEMA = {
    "max_position_pct_equity": (0.1, 100.0),
    "max_total_exposure_pct": (0.1, 100.0),
    "max_open_positions": (1, 20),
    "risk_per_trade_pct": (0.01, 10.0),
    "max_drawdown_pct": (0.1, 90.0),
    "max_bars_approval_age": (0, 100),
    "min_stop_distance_pct": (0.0001, 20.0),
    "max_stop_distance_pct": (0.001, 50.0),
    "fee_bps_per_side": (0.0, 200.0),
    "slippage_bps_per_side": (0.0, 200.0),
    "max_gap_multiple": (1.0, 50.0),
}

STRATEGY_SCHEMA = {
    "breakout_lookback": (2, 500),
    "volume_multiplier": (0.1, 20.0),
    "volume_lookback": (2, 500),
    "trend_fast": (2, 200),
    "trend_slow": (3, 400),
    "atr_period": (2, 200),
    "stop_buffer_atr": (0.0, 5.0),
    "swing_lookback": (2, 200),
    "reward_risk": (0.2, 10.0),
    "min_bars_required": (5, 1000),
    "max_hold_bars": (1, 5000),
}


class ConfigError(Exception):
    """Raised when a configuration file is missing or invalid."""


def _read_json(path: str) -> Dict[str, Any]:
    if not os.path.exists(path):
        raise ConfigError("missing config file: %s" % os.path.basename(path))
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except ValueError as exc:
        raise ConfigError("invalid JSON in %s: %s" % (os.path.basename(path), exc))
    if not isinstance(data, dict):
        raise ConfigError("%s must contain a JSON object" % os.path.basename(path))
    return data


def validate_limits(data: Dict[str, Any], schema: Dict[str, Tuple[float, float]], label: str) -> List[str]:
    """Return a list of human readable problems. Empty list means valid."""
    problems: List[str] = []
    for key, (low, high) in schema.items():
        if key not in data:
            problems.append("%s: missing required setting '%s'" % (label, key))
            continue
        value = data[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            problems.append("%s: '%s' must be a number (got %r)" % (label, key, value))
            continue
        if value != value:  # NaN
            problems.append("%s: '%s' is NaN" % (label, key))
            continue
        if value < low or value > high:
            problems.append(
                "%s: '%s' = %s is outside the allowed range %s..%s" % (label, key, value, low, high)
            )
    if not problems:
        # cross-field checks, applied only to the schema that owns the pair
        if "max_stop_distance_pct" in schema and "min_stop_distance_pct" in schema:
            if data["max_stop_distance_pct"] <= data["min_stop_distance_pct"]:
                problems.append(
                    "%s: max_stop_distance_pct must be greater than min_stop_distance_pct" % label
                )
        if "trend_fast" in schema and "trend_slow" in schema:
            if data["trend_fast"] >= data["trend_slow"]:
                problems.append("%s: trend_fast must be smaller than trend_slow" % label)
    return problems


def validate_strategy(data: Dict[str, Any]) -> List[str]:
    return validate_limits(data, STRATEGY_SCHEMA, "strategy")


def validate_risk(data: Dict[str, Any]) -> List[str]:
    return validate_limits(data, RISK_SCHEMA, "risk_limits")


class Config:
    """Holds the running configuration and its version history."""

    def __init__(self) -> None:
        self.strategy: Dict[str, Any] = {}
        self.risk: Dict[str, Any] = {}
        self.agents: Dict[str, Any] = {}
        self.errors: List[str] = []
        self.load()

    def load(self) -> None:
        self.errors = []
        try:
            self.strategy = _read_json(STRATEGY_FILE)
            self.errors += validate_strategy(self.strategy)
        except ConfigError as exc:
            self.strategy = {}
            self.errors.append(str(exc))
        try:
            self.risk = _read_json(RISK_FILE)
            self.errors += validate_risk(self.risk)
        except ConfigError as exc:
            self.risk = {}
            self.errors.append(str(exc))
        try:
            self.agents = _read_json(AGENTS_FILE)
        except ConfigError as exc:
            self.agents = {}
            self.errors.append(str(exc))

    @property
    def valid(self) -> bool:
        return not self.errors

    def snapshot(self) -> Dict[str, Any]:
        return {
            "strategy": dict(self.strategy),
            "risk": dict(self.risk),
            "agents": dict(self.agents),
            "errors": list(self.errors),
            "valid": self.valid,
        }

    def write_version(self, name: str) -> str:
        """Persist the current config as a numbered, immutable version file."""
        os.makedirs(VERSIONS_DIR, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = os.path.join(VERSIONS_DIR, "%s-%s.json" % (name, stamp))
        payload = self.snapshot()
        payload["saved_at"] = stamp
        with open(target, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        return target

    def apply_strategy(self, new_strategy: Dict[str, Any]) -> Tuple[bool, List[str]]:
        """Apply a reviewed strategy change after validating it."""
        merged = dict(self.strategy)
        merged.update(new_strategy)
        problems = validate_strategy(merged)
        if problems:
            return False, problems
        if os.path.exists(STRATEGY_FILE):
            os.makedirs(VERSIONS_DIR, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S")
            shutil.copyfile(STRATEGY_FILE, os.path.join(VERSIONS_DIR, "strategy-before-%s.json" % stamp))
        merged["version"] = int(merged.get("version", 1)) + 1
        with open(STRATEGY_FILE, "w", encoding="utf-8") as fh:
            json.dump(merged, fh, ensure_ascii=False, indent=2)
        self.strategy = merged
        self.write_version("strategy")
        return True, []
