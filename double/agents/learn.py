"""LEARN - the trade journal reader.

Reads closed simulated trades only. Reports facts separately from hypotheses
and never modifies a strategy setting.
"""
from __future__ import annotations

from typing import Any, Dict, List


def summarise(stats: Dict[str, Any], trades: List[Any], rejections: List[Any]) -> Dict[str, Any]:
    observations: List[str] = []
    hypotheses: List[str] = []

    observations.append(
        "عدد الصفقات المغلقة: %d، صافي النتيجة %.2f بعد التكاليف (%.2f%% من رأس المال الافتراضي)."
        % (stats["trades"], stats["net_pnl"], stats["net_pnl_pct"]))
    observations.append(
        "إجمالي التكاليف المدفوعة (عمولات وانزلاق محتسب في أسعار التنفيذ): %.2f." % stats["fees_paid"])
    if stats["trades"]:
        observations.append(
            "نسبة الصفقات الرابحة %.1f%%، ومتوسط الربح %.2f مقابل متوسط الخسارة %.2f."
            % (stats["win_rate"], stats["avg_win"], stats["avg_loss"]))
        observations.append(
            "معامل الربح: %s (فوق 1.5 جيد، وفوق 2 قوي، وأقل من 1 يعني خسارة صافية)."
            % ("غير محدد" if stats["profit_factor"] is None else stats["profit_factor"]))
    observations.append("أقصى تراجع: %.2f (%.2f%%)." % (stats["max_drawdown"], stats["max_drawdown_pct"]))
    observations.append("عدد الإعدادات المرفوضة: %d." % len(rejections))

    if rejections:
        counts: Dict[str, int] = {}
        for r in rejections:
            key = (r.stage if hasattr(r, "stage") else r.get("stage", "?"))
            counts[key] = counts.get(key, 0) + 1
        top = sorted(counts.items(), key=lambda x: -x[1])[:3]
        observations.append("أكثر مراحل الرفض: " + "، ".join("%s (%d)" % (k, v) for k, v in top))

    if trades:
        exits: Dict[str, int] = {}
        for t in trades:
            exits[t.exit_reason] = exits.get(t.exit_reason, 0) + 1
        observations.append("أسباب الإغلاق: " + "، ".join("%s (%d)" % (k, v) for k, v in exits.items()))
        streak = worst = 0
        for t in trades:
            streak = streak + 1 if t.net_pnl <= 0 else 0
            worst = max(worst, streak)
        observations.append("أطول سلسلة خسائر متتالية: %d." % worst)
        stops = exits.get("STOP", 0) + exits.get("STOP (شمعة لامست الوقف والهدف معًا)", 0)
        if trades and stops / max(1, len(trades)) > 0.5:
            hypotheses.append(
                "فرضية: أغلب الصفقات تُغلق على الوقف، وقد يكون الوقف قريبًا من السعر أو الدخول متأخرًا بعد الاختراق. تحتاج هذه الفرضية إلى اختبار قبل أي تعديل.")
        if stats["trades"] < 10:
            hypotheses.append(
                "فرضية: حجم العينة صغير (%d صفقة)، وأي استنتاج عن الأداء سابق لأوانه." % stats["trades"])
        if stats["fees_paid"] > abs(stats["gross_realized"]) * 0.2 and stats["gross_realized"] != 0:
            hypotheses.append(
                "فرضية: التكاليف تستهلك نسبة كبيرة من النتيجة الإجمالية؛ تقليل عدد الصفقات قد يفيد.")

    return {
        "observations": observations,
        "hypotheses": hypotheses,
        "sample_size": stats["trades"],
        "note": "ما سبق ملاحظات وفرضيات، وليس نصيحة استثمارية ولا وعدًا بنتيجة.",
    }
