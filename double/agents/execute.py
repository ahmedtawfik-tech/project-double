"""EXECUTE - simulation only.

Accepts nothing but a valid approval for the exact, unchanged proposal.
It never creates a real order and never talks to a broker: it only returns the
order the replay engine will fill at the next available price.
"""
from __future__ import annotations

from typing import Any, Callable, Dict, Optional, Tuple

from ..engine import content_hash


def accept(approval: Dict[str, Any], proposal: Dict[str, Any], state: Dict[str, Any],
           next_order_id: Callable[[], str]) -> Tuple[Optional[Dict[str, Any]], str]:
    if approval.get("status") != "APPROVED":
        return None, "لا توجد موافقة صالحة من إدارة المخاطر."
    if approval.get("proposal_id") != proposal.get("proposal_id"):
        return None, "الموافقة تخص اقتراحًا آخر."

    body = {k: v for k, v in proposal.items()
            if k not in ("content_hash", "proposal_id", "status")}
    if content_hash(body) != proposal.get("content_hash") or \
            approval.get("content_hash") != proposal.get("content_hash"):
        return None, "الاقتراح تغيّر بعد الموافقة؛ يُرفض التنفيذ."

    if proposal.get("proposal_id") in state.get("seen_proposal_ids", set()):
        return None, "معرّف اقتراح مكرر؛ يُرفض التنفيذ."

    age = int(state.get("now_index", 0)) - int(approval.get("approved_index") or 0)
    if age < 0:
        return None, "موافقة من المستقبل؛ بيانات غير متسقة."
    max_age = int(state.get("max_age_bars", 2))
    if age > max_age:
        return None, "الموافقة قديمة (أكثر من %d شمعة)." % max_age

    if proposal.get("qty", 0) <= 0:
        return None, "حجم غير صالح."
    if proposal.get("stop", 0) >= proposal.get("entry_ref", 0):
        return None, "وقف غير صالح."
    if proposal.get("target", 0) <= proposal.get("entry_ref", 0):
        return None, "هدف غير صالح."

    order_id = next_order_id()
    if order_id in state.get("seen_order_ids", set()):
        return None, "معرّف أمر مكرر."

    return {
        "order_id": order_id,
        "proposal_id": proposal["proposal_id"],
        "symbol": proposal["symbol"],
        "qty": proposal["qty"],
        "stop": proposal["stop"],
        "target": proposal["target"],
        "mode": "SIMULATED",
    }, ""
