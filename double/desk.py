"""The desk: one engine plus the Learn / Improve readouts the dashboard shows."""
from __future__ import annotations

import json
import os
from typing import Any, Dict, Optional

from .agents import improve as improve_agent
from .agents import learn as learn_agent
from .config import Config
from .data import Dataset
from .engine import STARTING_CASH, Engine
from . import research


class Desk:
    def __init__(self, dataset: Dataset, config: Config, starting_cash: float = STARTING_CASH) -> None:
        self.dataset = dataset
        self.config = config
        self.starting_cash = starting_cash
        self.reset()

    def reset(self) -> None:
        self.engine = Engine(self.dataset, self.config, self.starting_cash)
        self._cache: Dict[str, Any] = {}

    def step(self, count: int = 1) -> None:
        for _ in range(count):
            if self.engine.step() is None:
                break

    def _refresh_readouts(self) -> None:
        key = "%d-%d" % (len(self.engine.trades), self.config.strategy.get("version", 0))
        if self._cache.get("key") == key and self.engine.running:
            return
        stats = self.engine.stats()
        learn = learn_agent.summarise(stats, self.engine.trades, self.engine.rejections)
        proposal = improve_agent.propose(self.config.strategy, stats, self.engine.trades,
                                         self.engine.rejections)
        comparison: Optional[Dict[str, Any]] = None
        if proposal.get("status") == "PROPOSAL" and len(self.engine.trades) >= 5:
            try:
                comparison = research.compare(self.dataset, self.config.strategy,
                                              self.config.risk, proposal)
            except Exception as exc:  # research must never break the desk
                comparison = {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)}
        self._cache = {"key": key, "learn": learn, "improve": proposal, "research": comparison}
        self.engine.set_agent("learn", "OK" if learn["sample_size"] else "IDLE",
                              "قرأ %d صفقة مغلقة و%d إعدادًا مرفوضًا." % (
                                  learn["sample_size"], len(self.engine.rejections)))
        if proposal.get("status") == "PROPOSAL":
            self.engine.set_agent("improve", "PROPOSAL",
                                  "اقتراح واحد للمراجعة اليدوية: %s" % proposal.get("title", ""))
        else:
            self.engine.set_agent("improve", "IDLE", proposal.get("reason", "لا مقترح الآن."))

    def snapshot(self) -> Dict[str, Any]:
        self._refresh_readouts()
        snap = self.engine.snapshot()
        data = snap.get("data") or {}
        snap["window"] = {
            "source": self.dataset.source,
            "start": data.get("first_ts"),
            "end": data.get("last_ts"),
            "bars": data.get("bars"),
            "offset_bars": self.dataset.source_offset,
            "source_total_bars": self.dataset.source_total_bars or data.get("bars"),
        }
        snap["learn"] = self._cache.get("learn") or {}
        snap["improve"] = self._cache.get("improve") or {}
        snap["research"] = self._cache.get("research") or {"ok": False, "error": "لم تُجرَ المقارنة بعد."}
        return snap

    def write_snapshot(self, path: str) -> str:
        snap = self.snapshot()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(snap, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
        return path
