"""ANALYST - setup review.

Turns a Scout candidate into a structured proposal: entry reference, stop
(invalidation), target, size, assumptions and uncertainty. It never sends an
order and never claims certainty. If the structure is incomplete it returns
REJECT.
"""
from __future__ import annotations

from typing import Any, Dict, List

from ..engine import content_hash
from ..market import MarketView


def _atr(bars: List[Any], period: int) -> float:
    window = bars[-period:]
    if not window:
        return 0.0
    return sum(b.high - b.low for b in window) / len(window)


def analyse(view: MarketView, candidate: Dict[str, Any], strategy: Dict[str, Any],
            risk_limits: Dict[str, Any], equity: float) -> Dict[str, Any]:
    bars = view.bars()
    swing = int(strategy.get("swing_lookback", 10))
    atr_period = int(strategy.get("atr_period", 14))
    buffer_atr = float(strategy.get("stop_buffer_atr", 0.25))
    reward_risk = float(strategy.get("reward_risk", 2.0))
    if len(bars) < max(swing, atr_period) + 1:
        return {"status": "REJECT", "reason": "البنية السعرية غير مكتملة لبناء خطة."}

    last = bars[-1]
    entry_ref = last.close
    swing_low = min(b.low for b in bars[-swing:])
    atr = _atr(bars, atr_period)
    if atr <= 0:
        return {"status": "REJECT", "reason": "مدى السعر (ATR) صفر؛ لا يمكن تقدير الوقف."}

    stop = swing_low - buffer_atr * atr
    risk_per_unit = entry_ref - stop
    if risk_per_unit <= 0:
        return {"status": "REJECT", "reason": "الوقف أعلى من سعر الدخول؛ الإعداد غير صالح."}

    stop_distance_pct = risk_per_unit / entry_ref * 100.0
    min_stop = float(risk_limits.get("min_stop_distance_pct", 0) or 0)
    max_stop = float(risk_limits.get("max_stop_distance_pct", 0) or 0)
    if stop_distance_pct < min_stop:
        return {"status": "REJECT",
                "reason": "مسافة الوقف %.3f%% أقل من الحد الأدنى %.3f%%." % (stop_distance_pct, min_stop)}
    if stop_distance_pct > max_stop:
        return {"status": "REJECT",
                "reason": "مسافة الوقف %.3f%% أكبر من الحد الأقصى %.3f%%." % (stop_distance_pct, max_stop)}

    target = entry_ref + reward_risk * risk_per_unit
    if target <= entry_ref:
        return {"status": "REJECT", "reason": "الهدف ليس أعلى من الدخول."}

    risk_amount = equity * float(risk_limits.get("risk_per_trade_pct", 0) or 0) / 100.0
    size_cap = equity * float(risk_limits.get("max_position_pct_equity", 0) or 0) / 100.0
    qty_by_risk = int(risk_amount // risk_per_unit)
    qty_by_cap = int(size_cap // entry_ref)
    qty = min(qty_by_risk, qty_by_cap)
    if qty < 1:
        return {"status": "REJECT",
                "reason": "حجم المركز يقرّب إلى صفر بعد حدود المخاطر؛ لا صفقة.",
                "detail": "risk_amount=%.2f risk_per_unit=%.6f cap=%.2f" % (risk_amount, risk_per_unit, size_cap)}

    body = {
        "symbol": view.symbol,
        "created_ts": last.ts.isoformat(sep=" "),
        "created_index": view.index,
        "setup_type": candidate.get("setup_type", ""),
        "entry_ref": round(entry_ref, 6),
        "stop": round(stop, 6),
        "target": round(target, 6),
        "qty": qty,
        "risk_per_unit": round(risk_per_unit, 6),
        "stop_distance_pct": round(stop_distance_pct, 4),
        "reward_risk": reward_risk,
        "notional": round(qty * entry_ref, 2),
        "atr": round(atr, 6),
        "swing_low": round(swing_low, 6),
        "data_quality_flags": candidate.get("data_quality_flags", []),
        "assumptions": [
            "التنفيذ سيكون عند افتتاح الشمعة التالية، وقد يختلف عن السعر المرجعي.",
            "الوقف مستند إلى أدنى سعر في آخر %d شمعة مع هامش %s من المدى." % (swing, buffer_atr),
            "الهدف يعادل %s ضعف المخاطرة." % reward_risk,
            "التكاليف: %s نقطة أساس لكل جهة + انزلاق %s نقطة أساس لكل جهة." % (
                risk_limits.get("fee_bps_per_side"), risk_limits.get("slippage_bps_per_side")),
        ],
        "uncertainty": [
            "قد تكون شمعة واحدة قد لمست الوقف والهدف معًا؛ وسيُفترض الأسوأ (الوقف).",
            "لا يوجد ضمان لاستمرار الاتجاه بعد الاختراق.",
            "البيانات اصطناعية للعرض وليست أسعارًا حقيقية.",
        ],
        "observations": candidate.get("observations", []),
    }
    body["content_hash"] = content_hash(body)
    body["proposal_id"] = "PROP-" + body["content_hash"][:10].upper()
    body["status"] = "PROPOSAL"
    return body
