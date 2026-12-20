"""SCOUT - market discovery.

Reads only the candles visible in the MarketView (no future bars) and returns
either NO_SETUP or one CANDIDATE with supporting observations and data-quality
flags. Rule based, deterministic, no AI key needed.
"""
from __future__ import annotations

from typing import Any, Dict, List

from ..market import MarketView


def _ema(values: List[float], period: int) -> float:
    if not values:
        return 0.0
    k = 2.0 / (period + 1.0)
    ema = values[0]
    for value in values[1:]:
        ema = value * k + ema * (1 - k)
    return ema


def _ema_series(values: List[float], period: int) -> List[float]:
    k = 2.0 / (period + 1.0)
    out = [values[0]]
    for value in values[1:]:
        out.append(value * k + out[-1] * (1 - k))
    return out


def scan(view: MarketView, strategy: Dict[str, Any], quality: Dict[str, Any]) -> Dict[str, Any]:
    if quality.get("blocked"):
        return {"status": "NO_SETUP", "message": "بيانات غير مكتملة: " + " ".join(quality.get("flags", [])),
                "data_quality_flags": quality.get("flags", [])}

    min_bars = int(strategy.get("min_bars_required", 30))
    if len(view) < min_bars:
        return {"status": "NO_SETUP",
                "message": "تاريخ غير كافٍ: %d شمعة متاحة والمطلوب %d." % (len(view), min_bars),
                "data_quality_flags": []}

    bars = view.bars()
    last = bars[-1]
    lookback = int(strategy.get("breakout_lookback", 20))
    vol_lookback = int(strategy.get("volume_lookback", 20))
    vol_mult = float(strategy.get("volume_multiplier", 1.5))
    fast = int(strategy.get("trend_fast", 8))
    slow = int(strategy.get("trend_slow", 21))

    if len(bars) < max(lookback, vol_lookback, slow) + 2:
        return {"status": "NO_SETUP", "message": "نافذة التحليل أكبر من البيانات المتاحة.",
                "data_quality_flags": []}

    prior = bars[-(lookback + 1):-1]
    prior_high = max(b.high for b in prior)
    prior_low = min(b.low for b in prior)
    vol_window = [b.volume for b in bars[-(vol_lookback + 1):-1]]
    avg_vol = sum(vol_window) / len(vol_window) if vol_window else 0.0
    vol_ratio = (last.volume / avg_vol) if avg_vol > 0 else 0.0

    closes = [b.close for b in bars]
    fast_now = _ema(closes[-slow - 1:], fast)
    slow_now = _ema(closes[-slow - 1:], slow)
    fast_prev = _ema(closes[-slow - 2:-1], fast)
    slow_prev = _ema(closes[-slow - 2:-1], slow)

    observations: List[str] = []
    setup_type = ""

    if last.close > prior_high:
        setup_type = "BREAKOUT"
        observations.append(
            "الإغلاق %.6f تجاوز أعلى سعر في آخر %d شمعة (%.6f)." % (last.close, lookback, prior_high))
        observations.append("حجم التداول %.2f ضعف متوسط آخر %d شمعة." % (vol_ratio, vol_lookback))
        if vol_ratio < vol_mult:
            observations.append("لكن الحجم أقل من عتبة التأكيد (%.2f)." % vol_mult)
    elif fast_prev <= slow_prev and fast_now > slow_now:
        setup_type = "TREND_CHANGE"
        observations.append(
            "تقاطع صاعد: المتوسط السريع (%d) تجاوز البطيء (%d) عند %.6f." % (fast, slow, fast_now))
        observations.append("الإغلاق الحالي %.6f." % last.close)
    elif vol_ratio >= vol_mult and last.close > bars[-2].close:
        setup_type = "VOLUME_SPIKE"
        observations.append("حجم غير معتاد: %.2f ضعف المتوسط، مع إغلاق أعلى من الشمعة السابقة." % vol_ratio)
    elif last.close < prior_low:
        return {"status": "NO_SETUP",
                "message": "كسر هابط: النظام في الوضع التجريبي لا يبيع على المكشوف.",
                "data_quality_flags": []}

    if not setup_type:
        return {"status": "NO_SETUP", "message": "لا يوجد إعداد واضح على %s." % view.symbol,
                "data_quality_flags": []}

    if vol_ratio < vol_mult and setup_type == "BREAKOUT":
        return {"status": "NO_SETUP",
                "message": "اختراق بلا حجم مؤكد (%.2f < %.2f)." % (vol_ratio, vol_mult),
                "data_quality_flags": []}

    return {
        "status": "CANDIDATE",
        "symbol": view.symbol,
        "index": view.index,
        "ts": last.ts.isoformat(sep=" "),
        "setup_type": setup_type,
        "observations": observations,
        "metrics": {"prior_high": round(prior_high, 6), "prior_low": round(prior_low, 6),
                    "volume_ratio": round(vol_ratio, 3), "close": last.close},
        "data_quality_flags": quality.get("flags", []),
        "message": "إعداد %s على %s." % (setup_type, view.symbol),
    }
