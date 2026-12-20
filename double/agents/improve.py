"""IMPROVE - proposes ONE change and tests it. Never deploys.

The proposal is written down with its evidence and saved for manual review.
A human has to accept it, and the comparison happens on validation data only.
"""
from __future__ import annotations

from typing import Any, Dict, List


def propose(strategy: Dict[str, Any], stats: Dict[str, Any], trades: List[Any],
            rejections: List[Any]) -> Dict[str, Any]:
    vol = float(strategy.get("volume_multiplier", 1.5))
    pf = stats.get("profit_factor")
    stops = sum(1 for t in trades if str(t.exit_reason).startswith("STOP"))
    total = max(1, len(trades))

    if total < 5:
        return {
            "status": "NO_PROPOSAL",
            "reason": "حجم العينة صغير (%d صفقة). لا تعديل بلا دليل." % total,
            "set": {},
        }
    if pf is not None and pf < 1.0:
        target = round(min(4.0, vol + 0.5), 2)
        return {
            "status": "PROPOSAL",
            "title": "رفع عتبة الحجم في إعداد الاختراق",
            "set": {"volume_multiplier": target},
            "from": vol,
            "to": target,
            "rationale": "معامل الربح أقل من 1، أي أن الدخولات الحالية كثيرة أكثر من اللازم. رفع عتبة الحجم يقلل عدد الدخولات الضعيفة.",
            "evidence": "معامل الربح %s على %d صفقة مغلقة." % (pf, total),
        }
    if stops / total > 0.6:
        target = round(min(4.0, vol + 0.25), 2)
        return {
            "status": "PROPOSAL",
            "title": "تضييق الدخول عند الاختراق",
            "set": {"volume_multiplier": target},
            "from": vol,
            "to": target,
            "rationale": "أكثر من 60%% من الصفقات تُغلق على الوقف، ما يشير إلى دخول متأخر أو إشارات ضعيفة.",
            "evidence": "%d من %d صفقة أُغلقت على الوقف." % (stops, total),
        }
    rr = float(strategy.get("reward_risk", 2.0))
    if rr < 4.0:
        target_rr = round(min(4.0, rr + 0.5), 2)
        return {
            "status": "PROPOSAL",
            "title": "رفع نسبة الهدف إلى المخاطرة",
            "set": {"reward_risk": target_rr},
            "from": rr,
            "to": target_rr,
            "rationale": "لم يظهر خطأ موثّق في السجل، فالاقتراح فرضية للاختبار: هدف أكبر لكل صفقة مع نفس الوقف.",
            "evidence": "معامل الربح الحالي %s على %d صفقة؛ الفرضية تحتاج مقارنة على بيانات التحقق قبل أي قبول." % (pf, total),
        }
    lookback = int(strategy.get("breakout_lookback", 20))
    target_lb = min(120, lookback + 10)
    return {
        "status": "PROPOSAL",
        "title": "توسيع نافذة الاختراق",
        "set": {"breakout_lookback": target_lb},
        "from": lookback,
        "to": target_lb,
        "rationale": "فرضية للاختبار: نافذة أطول تعني اختراقًا أقل تكرارًا وأقوى معنويًا.",
        "evidence": "%d صفقة مغلقة، ومعامل الربح %s." % (total, pf),
    }
