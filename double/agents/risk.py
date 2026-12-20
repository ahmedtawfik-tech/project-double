"""RISK - the independent, deterministic veto.

Plain code only. No AI confidence, no model opinion, no override. Every limit
is a configurable research setting; if a limit is missing or invalid the
answer is REJECTED, never "assume a default".
"""
from __future__ import annotations

from typing import Any, Dict, List

from ..config import validate_risk
from ..engine import content_hash


def _fail(reason: str, checks: List[Dict[str, Any]], detail: str = "") -> Dict[str, Any]:
    checks.append({"check": "final", "ok": False, "detail": reason})
    return {"status": "REJECTED", "reason": reason, "checks": checks, "detail": detail}


def check(proposal: Dict[str, Any], state: Dict[str, Any], limits: Dict[str, Any]) -> Dict[str, Any]:
    checks: List[Dict[str, Any]] = []

    problems = validate_risk(limits)
    if problems:
        return _fail("إعدادات المخاطر غير صالحة؛ يُرفض كل اقتراح.", checks,
                     "; ".join(problems[:3]))
    checks.append({"check": "limits_valid", "ok": True})

    required = ("proposal_id", "symbol", "entry_ref", "stop", "target", "qty",
                "risk_per_unit", "content_hash")
    for key in required:
        if key not in proposal:
            return _fail("الاقتراح ناقص: الحقل '%s' مفقود." % key, checks)
    if not isinstance(proposal.get("qty"), int) or proposal["qty"] <= 0:
        return _fail("حجم المركز غير صالح.", checks)

    body = {k: v for k, v in proposal.items()
            if k not in ("content_hash", "proposal_id", "status")}
    if content_hash(body) != proposal["content_hash"]:
        return _fail("تم تعديل الاقتراح بعد إنشائه؛ بصمة المحتوى لا تطابق.", checks)
    checks.append({"check": "proposal_unchanged", "ok": True})

    if proposal["proposal_id"] in state.get("seen_proposal_ids", set()):
        return _fail("اقتراح مكرر: تم تمرير هذا المعرّف من قبل.", checks)
    checks.append({"check": "not_duplicate", "ok": True})

    gate = state.get("gate_reasons") or []
    if gate:
        return _fail("بوابة الأوامر مغلقة: " + " | ".join(gate), checks)
    checks.append({"check": "order_gate_open", "ok": True})

    if proposal["stop"] >= proposal["entry_ref"]:
        return _fail("الوقف ليس أسفل سعر الدخول.", checks)
    if proposal["target"] <= proposal["entry_ref"]:
        return _fail("الهدف ليس أعلى من سعر الدخول.", checks)
    checks.append({"check": "invalidation_rules", "ok": True})

    stop_pct = (proposal["entry_ref"] - proposal["stop"]) / proposal["entry_ref"] * 100.0
    if stop_pct < float(limits["min_stop_distance_pct"]) or stop_pct > float(limits["max_stop_distance_pct"]):
        return _fail("مسافة الوقف %.3f%% خارج الحدود المسموحة." % stop_pct, checks)
    checks.append({"check": "stop_distance", "ok": True})

    equity = float(state["equity"])
    risk_amount = proposal["qty"] * proposal["risk_per_unit"]
    if risk_amount > equity * float(limits["risk_per_trade_pct"]) / 100.0 + 1e-6:
        return _fail("المخاطرة على الصفقة تتجاوز نسبة رأس المال المسموحة.", checks)
    checks.append({"check": "risk_per_trade", "ok": True})

    notional = proposal["qty"] * proposal["entry_ref"]
    if notional > equity * float(limits["max_position_pct_equity"]) / 100.0 + 1e-6:
        return _fail("حجم المركز يتجاوز نسبة رأس المال المسموحة للمركز الواحد.", checks)
    checks.append({"check": "position_size", "ok": True})

    exposure_cap = equity * float(limits["max_total_exposure_pct"]) / 100.0
    if float(state["exposure"]) + notional > exposure_cap + 1e-6:
        return _fail("التعرض الكلي بعد الصفقة سيتجاوز الحد المسموح.", checks)
    checks.append({"check": "total_exposure", "ok": True})

    fee_estimate = notional * float(limits["fee_bps_per_side"]) / 10000.0
    if notional + fee_estimate > float(state["cash"]) + 1e-6:
        return _fail("النقد المتاح لا يكفي لفتح المركز مع التكاليف.", checks)
    checks.append({"check": "cash_available", "ok": True})

    if int(state["open_positions"]) >= int(limits["max_open_positions"]):
        return _fail("عدد الصفقات المفتوحة بلغ الحد الأقصى.", checks)
    checks.append({"check": "max_open_positions", "ok": True})

    if proposal["symbol"] in state.get("open_symbols", []) or proposal["symbol"] in state.get("pending_symbols", []):
        return _fail("توجد صفقة أو أمر قائم بالفعل على هذا الرمز.", checks)
    checks.append({"check": "one_position_per_symbol", "ok": True})

    if float(state.get("drawdown_pct", 0.0)) >= float(limits["max_drawdown_pct"]):
        return _fail("التراجع الحالي بلغ الحد الأقصى؛ توقف فتح صفقات جديدة.", checks)
    checks.append({"check": "drawdown_limit", "ok": True})

    if proposal.get("data_quality_flags"):
        return _fail("بيانات غير مكتملة أو قديمة: " + "; ".join(proposal["data_quality_flags"]), checks)
    checks.append({"check": "data_quality", "ok": True})

    return {
        "status": "APPROVED",
        "proposal_id": proposal["proposal_id"],
        "content_hash": proposal["content_hash"],
        "approved_index": proposal.get("created_index"),
        "approved_ts": proposal.get("created_ts"),
        "limits_version": limits.get("version"),
        "checks": checks,
        "reason": "",
    }
