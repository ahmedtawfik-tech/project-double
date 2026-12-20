"""Chronological replay engine - the heart of PROJECT DOUBLE.

Guarantees enforced by construction:
  * one pass over the timeline in timestamp order; agents only ever receive a
    MarketView, which cannot reach a bar after the current index;
  * an entry decided on bar i fills at the OPEN of the next available bar of
    the same symbol, never at a price already known when the decision was made;
  * fees and slippage are charged on both sides and reported separately;
  * if a bar touches both the stop and the target, the STOP is assumed;
  * long only, no leverage: notional never exceeds available cash;
  * invalid config, a gap in the data, a duplicate order id, a drawdown breach
    or any runtime error blocks new orders.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from .config import Config
from .data import Candle, Dataset
from .market import MarketView

STARTING_CASH = 10000.0
EXPERIMENTAL_TARGET = 20000.0
BPS = 10000.0


def content_hash(payload: Dict[str, Any]) -> str:
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


@dataclass
class Position:
    symbol: str
    qty: float
    entry_price: float
    entry_ts: str
    stop: float
    target: float
    proposal_id: str
    order_id: str
    setup_type: str
    entry_fee: float
    entry_index: int
    bars_held: int = 0


@dataclass
class Order:
    order_id: str
    proposal_id: str
    symbol: str
    qty: float
    stop: float
    target: float
    status: str
    created_ts: str
    created_index: int
    fill_ts: Optional[str] = None
    fill_price: Optional[float] = None
    fee: float = 0.0
    note: str = ""


@dataclass
class Trade:
    trade_id: str
    symbol: str
    setup_type: str
    qty: float
    entry_ts: str
    entry_price: float
    exit_ts: str
    exit_price: float
    gross_pnl: float
    fees: float
    net_pnl: float
    r_multiple: float
    exit_reason: str
    bars_held: int
    proposal_id: str
    order_id: str
    risk_at_entry: float


@dataclass
class Rejection:
    ts: str
    symbol: str
    stage: str
    reason: str
    proposal_id: str = ""
    detail: str = ""


AGENT_NAMES_AR = {
    "scout": "المستكشف",
    "analyst": "المحلل",
    "risk": "إدارة المخاطر",
    "execute": "التنفيذ",
    "learn": "التعلّم",
    "improve": "التطوير",
}


class Engine:
    """Deterministic replayable simulated desk. One instance = one run."""

    def __init__(self, dataset: Dataset, config: Config, starting_cash: float = STARTING_CASH,
                 modules: Optional[Dict[str, Any]] = None) -> None:
        self.dataset = dataset
        self.config = config
        self.modules = modules or {}
        self.starting_cash = starting_cash
        self.cash = starting_cash
        self.cursor = 0
        self.positions: Dict[str, Position] = {}
        self.orders: List[Order] = []
        self.pending: Dict[str, Order] = {}
        self.trades: List[Trade] = []
        self.rejections: List[Rejection] = []
        self.seen_proposal_ids: set = set()
        self.seen_order_ids: set = set()
        self.order_counter = 0
        self.equity_curve: List[Tuple[str, float]] = []
        self.peak_equity = starting_cash
        self.max_drawdown = 0.0
        self.max_drawdown_pct = 0.0
        self.last_close: Dict[str, float] = {}
        self.running = False
        self.finished = False
        self.errors: List[str] = []
        self.audit: List[Dict[str, Any]] = []
        self.agent_status: Dict[str, Dict[str, Any]] = {}
        self.import_info: Dict[str, Any] = {}
        self._init_agent_status()

    def _init_agent_status(self) -> None:
        for name in ("scout", "analyst", "risk", "execute", "learn", "improve"):
            self.agent_status[name] = {
                "name": name,
                "name_ar": AGENT_NAMES_AR[name],
                "state": "IDLE",
                "message": "لم يبدأ التشغيل بعد.",
                "runs": 0,
                "last_run": None,
                "counters": {},
            }

    def set_agent(self, name: str, state: str, message: str, counter: Optional[str] = None) -> None:
        entry = self.agent_status.setdefault(
            name, {"name": name, "name_ar": AGENT_NAMES_AR.get(name, name), "state": "IDLE",
                   "message": "", "runs": 0, "last_run": None, "counters": {}})
        entry["state"] = state
        entry["message"] = message
        entry["runs"] = int(entry.get("runs", 0)) + 1
        entry["last_run"] = self.now_iso()
        if counter:
            counters = entry.setdefault("counters", {})
            counters[counter] = int(counters.get(counter, 0)) + 1

    def now_iso(self) -> str:
        if self.cursor < len(self.dataset.timeline):
            return self.dataset.timeline[self.cursor][0].isoformat(sep=" ")
        if self.dataset.timeline:
            return self.dataset.timeline[-1][0].isoformat(sep=" ")
        return ""

    def log(self, kind: str, **fields: Any) -> None:
        record = {"ts": self.now_iso(), "kind": kind}
        record.update(fields)
        self.audit.append(record)

    @property
    def equity(self) -> float:
        value = self.cash
        for symbol, pos in self.positions.items():
            value += pos.qty * self.last_close.get(symbol, pos.entry_price)
        return value

    @property
    def exposure(self) -> float:
        return sum(p.qty * self.last_close.get(s, p.entry_price) for s, p in self.positions.items())

    def drawdown_pct(self) -> float:
        if self.peak_equity <= 0:
            return 0.0
        return max(0.0, (self.peak_equity - self.equity) / self.peak_equity * 100.0)

    def gate_reasons(self, symbol: Optional[str] = None) -> List[str]:
        reasons: List[str] = []
        if not self.config.valid:
            reasons.append("إعدادات غير صالحة: " + "; ".join(self.config.errors[:3]))
        if self.finished:
            reasons.append("انتهت بيانات التشغيل.")
        if self.errors:
            reasons.append("خطأ تشغيل سابق يمنع أوامر جديدة: " + self.errors[-1])
        risk = self.config.risk or {}
        if risk:
            limit = float(risk.get("max_drawdown_pct", 0) or 0)
            if self.drawdown_pct() >= limit:
                reasons.append("تم الوصول إلى حد التراجع الأقصى (%.2f%%)." % limit)
            if len(self.positions) >= int(risk.get("max_open_positions", 0) or 0):
                reasons.append("عدد الصفقات المفتوحة بلغ الحد الأقصى.")
            cap = self.equity * float(risk.get("max_total_exposure_pct", 0) or 0) / 100.0
            if self.exposure >= cap:
                reasons.append("التعرض الكلي بلغ الحد الأقصى.")
        if symbol and symbol in self.positions:
            reasons.append("توجد صفقة مفتوحة بالفعل على هذا الرمز.")
        return reasons

    def view(self, symbol: str, index: int) -> MarketView:
        return MarketView(self.dataset.candles[symbol], index, symbol)

    def bar_quality(self, candle: Candle, symbol: str, index: int) -> Dict[str, Any]:
        flags: List[str] = []
        if candle.gap_before:
            flags.append("فجوة في البيانات قبل هذه الشمعة (شمعة أو أكثر مفقودة).")
        series = self.dataset.candles[symbol]
        if index + 1 < len(series) and series[index + 1].gap_before:
            flags.append("الشمعة التالية تسبقها فجوة في البيانات.")
        return {"flags": flags, "blocked": bool(flags)}

    # -------------------------------------------------------------------- step
    def step(self) -> Optional[Dict[str, Any]]:
        """Advance exactly one bar of one symbol through the whole pipeline."""
        if self.cursor >= len(self.dataset.timeline):
            self.finished = True
            self.running = False
            return None
        ts, symbol, idx = self.dataset.timeline[self.cursor]
        candle = self.dataset.candles[symbol][idx]
        self.last_close[symbol] = candle.close
        events: List[Dict[str, Any]] = []
        try:
            events += self._fill_pending(symbol, candle, idx)
            events += self._manage_position(symbol, candle, idx)
            self._mark_equity(ts)
            events += self._decide(symbol, candle, idx)
        except Exception as exc:  # any runtime error blocks new orders
            self.errors.append("%s: %s" % (type(exc).__name__, exc))
            self.log("runtime_error", symbol=symbol, error=str(exc))
            self.set_agent("scout", "ERROR", "توقف بسبب خطأ تشغيل: %s" % exc)
        self.cursor += 1
        if self.cursor >= len(self.dataset.timeline):
            self.finished = True
            self.running = False
            self._finalize()
        return {"ts": ts.isoformat(sep=" "), "symbol": symbol, "events": events}

    def _mark_equity(self, ts: datetime) -> None:
        equity = self.equity
        self.equity_curve.append((ts.isoformat(sep=" "), round(equity, 2)))
        if equity > self.peak_equity:
            self.peak_equity = equity
        dd = self.peak_equity - equity
        if dd > self.max_drawdown:
            self.max_drawdown = dd
            self.max_drawdown_pct = dd / self.peak_equity * 100.0 if self.peak_equity else 0.0

    # ------------------------------------------------------------------- costs
    def _slip(self, price: float, side: str) -> float:
        bps = float(self.config.risk.get("slippage_bps_per_side", 0) or 0)
        return price * (1 + bps / BPS) if side == "buy" else price * (1 - bps / BPS)

    def _fee(self, notional: float) -> float:
        bps = float(self.config.risk.get("fee_bps_per_side", 0) or 0)
        return abs(notional) * bps / BPS

    # ------------------------------------------------------------------- fills
    def _fill_pending(self, symbol: str, candle: Candle, idx: int) -> List[Dict[str, Any]]:
        """Fill a queued order at this bar's open - the next available price."""
        order = self.pending.pop(symbol, None)
        if order is None:
            return []
        if candle.gap_before:
            order.status = "REJECTED"
            order.note = "فجوة بيانات عند التنفيذ"
            self._reject(self.now_iso(), symbol, "execute", "فجوة في البيانات عند لحظة التنفيذ.", order.proposal_id)
            return [{"type": "order_rejected", "order_id": order.order_id}]
        fill_price = self._slip(candle.open, "buy")
        notional = order.qty * fill_price
        fee = self._fee(notional)
        if notional + fee > self.cash + 1e-9:
            order.status = "REJECTED"
            order.note = "النقد غير كافٍ عند التنفيذ"
            self._reject(self.now_iso(), symbol, "execute", "النقد المتاح لا يكفي عند لحظة التنفيذ.", order.proposal_id)
            return [{"type": "order_rejected", "order_id": order.order_id}]
        self.cash -= notional + fee
        order.status = "FILLED"
        order.fill_ts = self.now_iso()
        order.fill_price = round(fill_price, 6)
        order.fee = round(fee, 6)
        self.positions[symbol] = Position(
            symbol=symbol, qty=order.qty, entry_price=fill_price, entry_ts=self.now_iso(),
            stop=order.stop, target=order.target, proposal_id=order.proposal_id,
            order_id=order.order_id, setup_type=order.note or "", entry_fee=fee, entry_index=idx)
        self.log("order_filled", order_id=order.order_id, proposal_id=order.proposal_id,
                 symbol=symbol, qty=order.qty, price=round(fill_price, 6), fee=round(fee, 6))
        self.set_agent("execute", "FILLED", "تم تنفيذ أمر شراء محاكى: %s بسعر %.6f." % (symbol, fill_price))
        return [{"type": "order_filled", "order_id": order.order_id, "symbol": symbol}]

    def _manage_position(self, symbol: str, candle: Candle, idx: int) -> List[Dict[str, Any]]:
        pos = self.positions.get(symbol)
        if pos is None:
            return []
        pos.bars_held += 1
        max_hold = int(self.config.strategy.get("max_hold_bars", 0) or 0)
        stop_hit = candle.low <= pos.stop
        target_hit = candle.high >= pos.target
        exit_ref: Optional[float] = None
        reason = ""
        if stop_hit:
            # conservative: when a bar touches both levels the stop is assumed
            exit_ref = min(candle.open, pos.stop)
            reason = "STOP" if not target_hit else "STOP (شمعة لامست الوقف والهدف معًا)"
        elif target_hit:
            exit_ref = max(candle.open, pos.target)
            reason = "TARGET"
        elif max_hold and pos.bars_held >= max_hold:
            exit_ref = candle.close
            reason = "TIME"
        if exit_ref is None:
            return []
        fill_price = self._slip(exit_ref, "sell")
        notional = pos.qty * fill_price
        fee = self._fee(notional)
        self.cash += notional - fee
        gross = (fill_price - pos.entry_price) * pos.qty
        fees = pos.entry_fee + fee
        net = gross - fees
        risk_at_entry = max(1e-9, (pos.entry_price - pos.stop) * pos.qty)
        trade = Trade(
            trade_id="TRD-%05d" % (len(self.trades) + 1), symbol=symbol, setup_type=pos.setup_type,
            qty=pos.qty, entry_ts=pos.entry_ts, entry_price=round(pos.entry_price, 6),
            exit_ts=self.now_iso(), exit_price=round(fill_price, 6), gross_pnl=round(gross, 4),
            fees=round(fees, 4), net_pnl=round(net, 4), r_multiple=round(net / risk_at_entry, 3),
            exit_reason=reason, bars_held=pos.bars_held, proposal_id=pos.proposal_id,
            order_id=pos.order_id, risk_at_entry=round(risk_at_entry, 4))
        self.trades.append(trade)
        del self.positions[symbol]
        self.log("trade_closed", trade_id=trade.trade_id, symbol=symbol, net_pnl=trade.net_pnl,
                 exit_reason=reason)
        return [{"type": "trade_closed", "trade_id": trade.trade_id, "net_pnl": trade.net_pnl}]

    def _reject(self, ts: str, symbol: str, stage: str, reason: str,
                proposal_id: str = "", detail: str = "") -> None:
        self.rejections.append(Rejection(ts=ts, symbol=symbol, stage=stage, reason=reason,
                                         proposal_id=proposal_id, detail=detail))
        self.log("rejected", stage=stage, symbol=symbol, reason=reason, proposal_id=proposal_id)

    # ------------------------------------------------------------------ agents
    def _decide(self, symbol: str, candle: Candle, idx: int) -> List[Dict[str, Any]]:
        from .agents import analyst as analyst_agent
        from .agents import execute as execute_agent
        from .agents import risk as risk_agent
        from .agents import scout as scout_agent

        events: List[Dict[str, Any]] = []
        view = self.view(symbol, idx)
        quality = self.bar_quality(candle, symbol, idx)

        candidate = scout_agent.scan(view, self.config.strategy, quality)
        if candidate.get("status") != "CANDIDATE":
            self.set_agent("scout", candidate.get("status", "NO_SETUP"),
                           candidate.get("message", ""), counter="no_setup")
            return events
        self.set_agent("scout", "CANDIDATE", candidate.get("message", ""), counter="candidate")

        proposal = analyst_agent.analyse(view, candidate, self.config.strategy,
                                         self.config.risk, self.equity)
        if proposal.get("status") != "PROPOSAL":
            self._reject(self.now_iso(), symbol, "analyst",
                         proposal.get("reason", "رفض المحلل الإعداد."),
                         detail=proposal.get("detail", ""))
            self.set_agent("analyst", "REJECT", proposal.get("reason", ""), counter="reject")
            return events
        self.set_agent("analyst", "PROPOSAL",
                       "اقتراح صفقة: دخول %.6f، وقف %.6f، هدف %.6f." % (
                           proposal["entry_ref"], proposal["stop"], proposal["target"]),
                       counter="proposal")

        state = {
            "equity": self.equity,
            "cash": self.cash,
            "exposure": self.exposure,
            "open_positions": len(self.positions),
            "open_symbols": sorted(self.positions.keys()),
            "pending_symbols": sorted(self.pending.keys()),
            "drawdown_pct": self.drawdown_pct(),
            "now_index": idx,
            "max_age_bars": int(self.config.risk.get("max_bars_approval_age", 2) or 0),
            "seen_proposal_ids": set(self.seen_proposal_ids),
            "seen_order_ids": set(self.seen_order_ids),
            "gate_reasons": self.gate_reasons(symbol),
        }
        verdict = risk_agent.check(proposal, state, self.config.risk)
        if verdict.get("status") != "APPROVED":
            self._reject(self.now_iso(), symbol, "risk", verdict.get("reason", "رفضت إدارة المخاطر."),
                         proposal_id=proposal["proposal_id"], detail=verdict.get("detail", ""))
            self.set_agent("risk", "REJECTED", verdict.get("reason", ""), counter="rejected")
            return events
        self.set_agent("risk", "APPROVED", "تمت الموافقة على الاقتراح %s." % proposal["proposal_id"],
                       counter="approved")

        order, problem = execute_agent.accept(verdict, proposal, state, self._next_order_id)
        if order is None:
            self._reject(self.now_iso(), symbol, "execute", problem,
                         proposal_id=proposal["proposal_id"])
            self.set_agent("execute", "REJECT", problem, counter="rejected")
            return events
        queued = Order(order_id=order["order_id"], proposal_id=order["proposal_id"], symbol=symbol,
                       qty=order["qty"], stop=order["stop"], target=order["target"],
                       status="QUEUED", created_ts=self.now_iso(), created_index=idx,
                       note=proposal.get("setup_type", ""))
        self.pending[symbol] = queued
        self.orders.append(queued)
        self.seen_proposal_ids.add(proposal["proposal_id"])
        self.seen_order_ids.add(queued.order_id)
        self.log("order_queued", order_id=queued.order_id, proposal_id=proposal["proposal_id"],
                 symbol=symbol, qty=queued.qty, stop=queued.stop, target=queued.target)
        self.set_agent("execute", "QUEUED",
                       "أمر محاكى في الانتظار: %s بكمية %s، ينفَّذ عند افتتاح الشمعة التالية."
                       % (symbol, queued.qty), counter="queued")
        events.append({"type": "order_queued", "order_id": queued.order_id})
        return events

    def _next_order_id(self) -> str:
        self.order_counter += 1
        return "ORD-%05d" % self.order_counter

    def _finalize(self) -> None:
        for symbol, pos in list(self.positions.items()):
            price = self.last_close.get(symbol, pos.entry_price)
            self._manage_position(symbol, self.dataset.candles[symbol][-1], len(self.dataset.candles[symbol]) - 1)
        self.log("replay_finished", equity=round(self.equity, 2), trades=len(self.trades))

    # ---------------------------------------------------------------- reporting
    def stats(self) -> Dict[str, Any]:
        wins = [t for t in self.trades if t.net_pnl > 0]
        losses = [t for t in self.trades if t.net_pnl <= 0]
        gross_win = sum(t.net_pnl for t in wins)
        gross_loss = abs(sum(t.net_pnl for t in losses))
        fees = sum(t.fees for t in self.trades) + sum(p.entry_fee for p in self.positions.values())
        equity = self.equity
        return {
            "starting_cash": self.starting_cash,
            "cash": round(self.cash, 2),
            "equity": round(equity, 2),
            "net_pnl": round(equity - self.starting_cash, 4),
            "net_pnl_pct": round((equity - self.starting_cash) / self.starting_cash * 100.0, 3),
            "gross_realized": round(sum(t.gross_pnl for t in self.trades), 4),
            "fees_paid": round(fees, 4),
            "max_drawdown": round(self.max_drawdown, 2),
            "max_drawdown_pct": round(self.max_drawdown_pct, 3),
            "trades": len(self.trades),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": round(len(wins) / len(self.trades) * 100.0, 2) if self.trades else 0.0,
            "avg_win": round(gross_win / len(wins), 4) if wins else 0.0,
            "avg_loss": round(-gross_loss / len(losses), 4) if losses else 0.0,
            "profit_factor": round(gross_win / gross_loss, 3) if gross_loss > 0 else None,
            "rejections": len(self.rejections),
            "open_positions": len(self.positions),
            "exposure": round(self.exposure, 2),
            "target": EXPERIMENTAL_TARGET,
            "target_note": "هدف تجريبي افتراضي، وليس توقعًا أو وعدًا بأي عائد.",
        }

    def snapshot(self, meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Everything the dashboard needs, in one JSON object."""
        from .data import dataset_summary

        stats = self.stats()
        curve = self.equity_curve
        if len(curve) > 240:
            step = max(1, len(curve) // 240)
            curve = curve[::step] + [curve[-1]]
        total = len(self.dataset.timeline) or 1
        payload = {
            "meta": {
                "app": "PROJECT DOUBLE",
                "label": "DEMO · SIMULATED",
                "version": "1.0.0",
                "mode": "offline_rule_based",
                "generated_at": datetime.now().isoformat(timespec="seconds"),
                "generated_at_epoch": int(__import__("time").time() * 1000),
                "warning": "نظام محاكاة تعليمي. كل الأرقام افتراضية ولا يوجد أي اتصال بوسيط حقيقي.",
            },
            "run": {
                "running": self.running,
                "finished": self.finished,
                "progress_pct": round(self.cursor / total * 100.0, 2),
                "cursor": self.cursor,
                "total_bars": total,
                "now": self.now_iso(),
                "errors": self.errors[-5:],
            },
            "data": dataset_summary(self.dataset),
            "config": {"strategy": self.config.strategy, "risk": self.config.risk,
                       "valid": self.config.valid, "errors": self.config.errors},
            "stats": stats,
            "agents": [self.agent_status[k] for k in
                       ("scout", "analyst", "risk", "execute", "learn", "improve")],
            "positions": [
                {"symbol": p.symbol, "qty": p.qty, "entry_price": round(p.entry_price, 6),
                 "stop": round(p.stop, 6), "target": round(p.target, 6), "entry_ts": p.entry_ts,
                 "bars_held": p.bars_held, "mark": self.last_close.get(p.symbol),
                 "unrealized": round((self.last_close.get(p.symbol, p.entry_price) - p.entry_price) * p.qty, 4)}
                for p in self.positions.values()
            ],
            "journal": [t.__dict__ for t in reversed(self.trades[-200:])],
            "rejections": [r.__dict__ for r in reversed(self.rejections[-120:])],
            "orders": [o.__dict__ for o in reversed(self.orders[-40:])],
            "equity_curve": curve[-240:],
            "counts": {"journal_total": len(self.trades), "rejections_total": len(self.rejections)},
        }
        if meta:
            payload["meta"].update(meta)
        return payload

    def journal_csv(self) -> str:
        head = ("trade_id,symbol,setup_type,qty,entry_ts,entry_price,exit_ts,exit_price,"
                "gross_pnl,fees,net_pnl,r_multiple,exit_reason,bars_held,proposal_id,order_id")
        rows = [head]
        for t in self.trades:
            rows.append(",".join(str(x) for x in (
                t.trade_id, t.symbol, t.setup_type, t.qty, t.entry_ts, t.entry_price,
                t.exit_ts, t.exit_price, t.gross_pnl, t.fees, t.net_pnl, t.r_multiple,
                '"%s"' % t.exit_reason, t.bars_held, t.proposal_id, t.order_id)))
        return "\n".join(rows) + "\n"
