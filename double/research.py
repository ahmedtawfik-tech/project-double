"""Research view: compare the running baseline with one proposed change.

The comparison runs on the VALIDATION slice only. The last 20% of the data is
sealed: nothing in this module reads it, so the test set can never be optimised
against. Accepting a change is a human action (the dashboard's review button),
never automatic.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from .data import Dataset, annotate_gaps
from .engine import Engine


class RunConfig:
    """Minimal config object so a backtest never touches the files on disk."""

    def __init__(self, strategy: Dict[str, Any], risk: Dict[str, Any]) -> None:
        self.strategy = dict(strategy)
        self.risk = dict(risk)
        self.agents: Dict[str, Any] = {}
        self.errors: List[str] = []
        self.valid = True

    def snapshot(self) -> Dict[str, Any]:
        return {"strategy": self.strategy, "risk": self.risk, "valid": True, "errors": []}


def slice_dataset(dataset: Dataset, start: datetime, end: datetime) -> Dataset:
    candles: Dict[str, List[Any]] = {}
    for symbol, series in dataset.candles.items():
        kept = [c for c in series if start <= c.ts < end]
        if len(kept) >= 2:
            candles[symbol] = kept
    timeline = []
    for symbol, series in candles.items():
        for i, candle in enumerate(series):
            timeline.append((candle.ts, symbol, i))
    timeline.sort(key=lambda x: (x[0], x[1]))
    interval = {s: dataset.interval_minutes.get(s, 0) for s in candles}
    sliced = Dataset(candles=candles, timeline=timeline, interval_minutes=interval,
                     source=dataset.source)
    return annotate_gaps(sliced)


def run_window(dataset: Dataset, strategy: Dict[str, Any], risk: Dict[str, Any],
               start: datetime, end: datetime, max_bars: Optional[int] = None) -> Dict[str, Any]:
    sliced = slice_dataset(dataset, start, end)
    if not sliced.timeline:
        return {"bars": 0, "stats": None, "note": "لا توجد بيانات في هذه النافذة."}
    engine = Engine(sliced, RunConfig(strategy, risk))
    guard = 0
    limit = max_bars or len(sliced.timeline)
    while engine.step() is not None and guard < limit:
        guard += 1
    stats = engine.stats()
    stats["bars"] = len(sliced.timeline)
    stats["rejection_reasons"] = _reason_counts(engine.rejections)
    return {"bars": len(sliced.timeline), "stats": stats, "note": ""}


def _reason_counts(rejections: List[Any]) -> List[Dict[str, Any]]:
    counts: Dict[str, int] = {}
    for r in rejections:
        counts[r.reason] = counts.get(r.reason, 0) + 1
    return [{"reason": k, "count": v} for k, v in sorted(counts.items(), key=lambda x: -x[1])[:5]]


def compare(dataset: Dataset, strategy: Dict[str, Any], risk: Dict[str, Any],
            change: Dict[str, Any]) -> Dict[str, Any]:
    segments = dataset.segments()
    if not segments:
        return {"ok": False, "error": "لا توجد بيانات كافية للتقسيم الزمني."}
    v_start, v_end = segments["validation"]
    t_start, t_end = segments["test_sealed"]

    baseline = run_window(dataset, strategy, risk, v_start, v_end)
    candidate_strategy = dict(strategy)
    candidate_strategy.update(change.get("set", {}))
    candidate = run_window(dataset, candidate_strategy, risk, v_start, v_end)

    base_stats = baseline["stats"] or {}
    cand_stats = candidate["stats"] or {}
    verdict, evidence = _verdict(base_stats, cand_stats)
    sealed_bars = sum(1 for ts, _, _ in dataset.timeline if t_start <= ts < t_end)

    return {
        "ok": True,
        "segment": {"name": "validation", "start": v_start.isoformat(sep=" "),
                    "end": v_end.isoformat(sep=" "), "bars": baseline["bars"]},
        "change": change,
        "baseline": base_stats,
        "candidate": cand_stats,
        "delta_net_pnl": round(cand_stats.get("net_pnl", 0) - base_stats.get("net_pnl", 0), 4),
        "verdict": verdict,
        "evidence": evidence,
        "sealed_test": {"bars": sealed_bars,
                        "note": "آخر 20%% من البيانات مختومة ولا تُستخدم في أي مقارنة أو تحسين."},
    }


def _verdict(base: Dict[str, Any], cand: Dict[str, Any]) -> Tuple[str, str]:
    if not base or not cand:
        return "لا يوجد دليل كافٍ", "إحدى النافذتين بلا بيانات."
    if cand.get("trades", 0) < 3 or base.get("trades", 0) < 3:
        return "لا يوجد دليل كافٍ", "حجم العينة أقل من 3 صفقات في إحدى الحالتين."
    if cand.get("net_pnl", 0) > base.get("net_pnl", 0):
        return "النسخة المقترحة أفضل على بيانات التحقق", "صافي النتيجة أعلى بعد التكاليف."
    if cand.get("net_pnl", 0) == base.get("net_pnl", 0):
        return "لا فرق", "النتيجة متطابقة على بيانات التحقق."
    return "النسخة الأساسية أفضل", "النسخة المقترحة أسوأ بعد التكاليف؛ يُبقى الإعداد الحالي."
