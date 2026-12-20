"""Deterministic risk veto and execution integrity."""
from __future__ import annotations

import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers

from double.agents import execute, risk


class TestRiskVeto(unittest.TestCase):
    def setUp(self):
        self.ds, self.cfg, self.view, self.cand, self.proposal = helpers.make_proposal()
        self.state = helpers.base_state(self.proposal)

    def test_valid_proposal_is_approved(self):
        verdict = risk.check(self.proposal, self.state, self.cfg.risk)
        self.assertEqual(verdict["status"], "APPROVED")
        self.assertTrue(all(c["ok"] for c in verdict["checks"]))

    def test_missing_limit_setting_rejects_everything(self):
        broken = dict(self.cfg.risk)
        del broken["max_drawdown_pct"]
        verdict = risk.check(self.proposal, self.state, broken)
        self.assertEqual(verdict["status"], "REJECTED")
        self.assertIn("إعدادات المخاطر غير صالحة", verdict["reason"])

    def test_invalid_limit_value_rejects(self):
        broken = dict(self.cfg.risk)
        broken["risk_per_trade_pct"] = 500
        verdict = risk.check(self.proposal, self.state, broken)
        self.assertEqual(verdict["status"], "REJECTED")

    def test_oversized_position_rejected(self):
        big = copy.deepcopy(self.proposal)
        big["qty"] = 999999
        from double.engine import content_hash
        body = {k: v for k, v in big.items() if k not in ("content_hash", "proposal_id", "status")}
        big["content_hash"] = content_hash(body)
        verdict = risk.check(big, self.state, self.cfg.risk)
        self.assertEqual(verdict["status"], "REJECTED")
        self.assertTrue("حجم المركز" in verdict["reason"] or "المخاطرة" in verdict["reason"])

    def test_tampered_proposal_rejected(self):
        tampered = copy.deepcopy(self.proposal)
        tampered["target"] = tampered["target"] * 3
        verdict = risk.check(tampered, self.state, self.cfg.risk)
        self.assertEqual(verdict["status"], "REJECTED")
        self.assertIn("بصمة المحتوى", verdict["reason"])

    def test_drawdown_breach_blocks_new_trades(self):
        verdict = risk.check(self.proposal, helpers.base_state(self.proposal, drawdown_pct=95.0),
                             self.cfg.risk)
        self.assertEqual(verdict["status"], "REJECTED")
        self.assertIn("التراجع", verdict["reason"])

    def test_stop_above_entry_rejected(self):
        bad = copy.deepcopy(self.proposal)
        bad["stop"] = bad["entry_ref"] + 1
        from double.engine import content_hash
        body = {k: v for k, v in bad.items() if k not in ("content_hash", "proposal_id", "status")}
        bad["content_hash"] = content_hash(body)
        verdict = risk.check(bad, self.state, self.cfg.risk)
        self.assertEqual(verdict["status"], "REJECTED")

    def test_duplicate_proposal_rejected(self):
        seen = helpers.base_state(self.proposal)
        seen["seen_proposal_ids"] = {self.proposal["proposal_id"]}
        verdict = risk.check(self.proposal, seen, self.cfg.risk)
        self.assertEqual(verdict["status"], "REJECTED")
        self.assertIn("مكرر", verdict["reason"])


class TestExecuteIntegrity(unittest.TestCase):
    def setUp(self):
        self.ds, self.cfg, self.view, self.cand, self.proposal = helpers.make_proposal()
        self.state = helpers.base_state(self.proposal)
        self.approval = risk.check(self.proposal, self.state, self.cfg.risk)
        self.counter = 0

    def _next_id(self):
        self.counter += 1
        return "ORD-%05d" % self.counter

    def test_approved_order_is_accepted_once(self):
        order, problem = execute.accept(self.approval, self.proposal, self.state, self._next_id)
        self.assertIsNotNone(order, problem)
        self.assertEqual(order["order_id"], "ORD-00001")

    def test_duplicate_order_rejected(self):
        order, _ = execute.accept(self.approval, self.proposal, self.state, self._next_id)
        self.assertIsNotNone(order)
        after = helpers.base_state(self.proposal)
        after["seen_proposal_ids"] = {self.proposal["proposal_id"]}
        dup, problem = execute.accept(self.approval, self.proposal, after, self._next_id)
        self.assertIsNone(dup)
        self.assertIn("مكرر", problem)

    def test_changed_proposal_after_approval_rejected(self):
        changed = copy.deepcopy(self.proposal)
        changed["target"] = changed["target"] * 2
        order, problem = execute.accept(self.approval, changed, self.state, self._next_id)
        self.assertIsNone(order)
        self.assertIn("تغيّر", problem)

    def test_stale_approval_rejected(self):
        stale = helpers.base_state(self.proposal, now_index=self.proposal["created_index"] + 9)
        order, problem = execute.accept(self.approval, self.proposal, stale, self._next_id)
        self.assertIsNone(order)
        self.assertIn("قديمة", problem)

    def test_approval_for_another_proposal_rejected(self):
        other = copy.deepcopy(self.approval)
        other["proposal_id"] = "PROP-OTHER"
        order, problem = execute.accept(other, self.proposal, self.state, self._next_id)
        self.assertIsNone(order)
        self.assertIn("آخر", problem)


if __name__ == "__main__":
    unittest.main()
