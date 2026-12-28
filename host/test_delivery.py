import copy
import json
import os
import sqlite3
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from demo.receiver import DEFAULT_POLICY, ReceiverFixture, archive
from host.delivery import reference, request_id, usage
from host.executor import sha
from protocol.deploy_protocol import Block, digest


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.op = ReceiverFixture(Path(temp.name).resolve())
        self.addCleanup(self.op.close)
        self.op.enroll()
        self.intent, self.adapter = self.op.candidate("b", 2)
        self.rid = request_id(self.intent)
        self.initial = self.op.ledger.checkpoint(self.op.target)

    def test_enrollment_requires_distinct_authority_and_live_observation(self):
        op = self.op
        baseline, adapter = op.candidate("a", 1)
        with self.assertRaisesRegex(Block, "ENROLLMENT_REFUSED"):
            adapter.enroll(op.ledger, op.target, baseline, authorize_enrollment=op.allowed, now=150)
        with patch.object(adapter, "running", return_value={"runningSlot": "0"*64}):
            with self.assertRaisesRegex(Block, "RUNNING_IDENTITY_UNPROVEN"):
                adapter.enroll(op.ledger, op.target, baseline, authorize_enrollment=lambda *_: True, now=150)
        self.assertEqual(op.starts, 1)

    def test_exact_pair_noops_and_restore_preserve_outside_state(self):
        op = self.op
        private = op.home / "operator-state"
        private.write_bytes(b"fixture")
        link = op.root / "current"
        before = link.lstat().st_ino
        same = op.finish(*op.candidate("a", 3))
        self.assertEqual((same["outcome"], link.lstat().st_ino), ("current-verified", before))
        self.assertEqual(op.finish(self.intent, self.adapter)["phase"], "accepted")
        self.assertEqual(op.finish(*op.candidate("b", 4, 1))["outcome"], "current-verified")
        self.assertEqual(op.starts, 2)
        back, adapter = op.candidate("a", 5, 1, "rollback")
        with self.assertRaisesRegex(Block, "AUTHORIZATION_CHANGED"):
            op.receive(back, adapter)
        with patch.object(adapter, "install", side_effect=AssertionError()):
            self.assertEqual(op.finish(back, adapter)["phase"], "accepted")
        self.assertEqual(op.starts, 3)
        self.assertEqual(private.read_bytes(), b"fixture")
        self.assertEqual(op.ledger.checkpoint(op.target), dict(self.initial, generation=2))
        with self.assertRaisesRegex(Block, "PREVIOUS_RELEASE_UNVERIFIED"):
            op.submit(*op.candidate("b", 6, 2, "rollback"))

    def test_authority_wrong_target_archive_and_component_refused_before_claim(self):
        op = self.op
        with self.assertRaisesRegex(Block, "AUTHORIZATION_CHANGED"):
            op.receive(self.intent, self.adapter)
        with self.assertRaisesRegex(Block, "TARGET_BINDING_CHANGED"):
            op.submit(dict(self.intent, target="different"), self.adapter)
        with self.assertRaisesRegex(Block, "ORIGINAL_REFERENCE_MISMATCH"):
            op.receive(self.intent, self.adapter, dict(reference(self.intent), requestId="0"*64))
        with self.assertRaisesRegex(Block, "EXECUTOR_SOURCE_MISMATCH"):
            op.submit(dict(self.intent, plan=dict(self.intent["plan"], transportSha256="1"*64)), self.adapter)
        for name in ("rules.json", "bindings.json", "receiver.py"):
            with self.subTest(name=name):
                files = dict(op.approved["b"][0])
                files[name] += " "
                self.adapter.archive = archive(files)
                bad = copy.deepcopy(self.intent)
                bad["plan"]["transportSha256"] = sha(self.adapter.archive)
                bad["artifact"]["digest"]["value"] = digest(files)
                with self.assertRaisesRegex(ValueError, "MEMBER_DIGEST_MISMATCH"):
                    op.submit(bad, self.adapter)
        self.assertIsNone(op.ledger.lookup(self.rid))
        self.assertEqual(os.readlink(op.root / "current"), self.initial["active"]["digest"]["value"])
        self.assertEqual(op.starts, 1)

    def test_lost_handoff_reply_and_missing_conflicting_running_proof(self):
        op, intent, adapter = self.op, self.intent, self.adapter
        def interrupted(*args):
            op.start(*args)
            raise TimeoutError("never-print-this")
        adapter.handoff = interrupted
        reply = op.submit(intent, adapter)
        self.assertNotIn("never-print-this", json.dumps(reply))
        self.assertEqual((reply["phase"], reply["unresolvedStep"]), ("observe-only", "switch"))
        op.reopen()
        with patch.object(adapter, "verify", side_effect=AssertionError()):
            self.assertEqual(op.receive(intent, adapter)["disposition"], "readback-only")
        with self.assertRaisesRegex(Block, "ACTIVE_REQUEST_REQUIRES_READBACK"):
            op.submit(*op.candidate("b", 3))
        for wrong in (None, {"runningSlot": "0"*64}, {"challenge": "old"}, {"requestId": "f"*64}, {"activationId": "a"*64}):
            def faulty(question, timeout):
                return None if wrong is None else {**op.running(question, timeout), **wrong}
            with patch.object(adapter, "running", faulty):
                self.assertEqual(op.receiver.collect(self.rid, adapter)["phase"], "observe-only")
        adapter.handoff_status = self.stopped
        self.assertEqual(op.receiver.confirm_no_handoff(self.rid, adapter)["phase"], "observe-only")
        self.assertFalse(op.ledger.original(op.target, self.rid)["switched"])
        self.assertEqual(op.receiver.collect(self.rid, adapter)["phase"], "accepted")
        self.assertEqual(op.starts, 2)

    def test_grant_expiring_during_running_probe_never_selects_or_starts(self):
        op = self.op
        link = op.root / "current"
        before = link.lstat().st_ino

        def delayed(*args):
            live = op.running(*args)
            op.receiver.clock = lambda: self.intent["expiresAt"]
            return live

        with patch.object(self.adapter, "running", delayed):
            reply = op.submit(self.intent, self.adapter)
        self.assertEqual((reply["phase"], reply["unresolvedStep"]), ("observe-only", "switch"))
        self.assertEqual((op.starts, link.lstat().st_ino), (1, before))
        op.reopen()
        self.assertEqual(op.receive(self.intent, self.adapter)["disposition"], "readback-only")
        self.assertEqual(op.receiver.collect(self.rid, self.adapter)["phase"], "observe-only")
        self.assertEqual(op.starts, 1)

    def test_revoked_during_idle_check_keeps_selection_and_running_unit(self):
        self.adapter.slots.verify_idle = self.op.grants.clear
        with patch.object(self.adapter.slots, "_select") as switch:
            self.assertEqual(self.op.submit(self.intent, self.adapter)["phase"], "observe-only")
            switch.assert_not_called()
        self.assertEqual(self.op.starts, 1)

    def test_revoked_after_selection_restores_while_still_idle_before_handoff(self):
        op = self.op
        old = self.initial["active"]["digest"]["value"]
        seen = []

        def check():
            seen.append(os.readlink(op.root / "current"))
            if seen[-1] != old:
                op.grants.clear()

        self.adapter.slots.verify_idle = check
        self.assertEqual(op.submit(self.intent, self.adapter)["phase"], "observe-only")
        self.assertEqual(seen, [old, self.intent["artifact"]["digest"]["value"], old])
        self.assertEqual((self.adapter.slots.current(), op.starts), (old, 1))
        self.assertEqual(op.ledger.checkpoint(op.target), self.initial)

    def test_loss_of_timing_evidence_cannot_undo_settlement(self):
        op = self.op
        def fail_timing(action, table, *_):
            if action == sqlite3.SQLITE_INSERT and table == "receiver_timing":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        op.ledger.db.set_authorizer(fail_timing)
        result = op.finish(self.intent, self.adapter)
        self.assertEqual((result["phase"], result["usage"]["recording"]), ("accepted", "unconfirmed"))
        op.reopen()
        self.assertIsNone(op.receiver.status(self.rid)["measuredTotal"])
        self.assertEqual(op.receive(self.intent, self.adapter)["disposition"], "readback-only")
        self.assertEqual(op.starts, 2)

    def stopped(self, question, timeout):
        return dict(question, handoff="not-dispatched", closed=True,
                    runningSlot=self.initial["active"]["digest"]["value"],
                    activationId=self.op.ledger.release_binding(self.op.target, 0)["activation"])

    def test_no_handoff_requires_supervisor_and_independent_live_predecessor(self):
        op, adapter = self.op, self.adapter
        with patch.object(adapter, "running", side_effect=TimeoutError):
            self.assertEqual(op.submit(self.intent, adapter)["phase"], "observe-only")
        op.reopen()
        def confirm():
            return op.receiver.confirm_no_handoff(self.rid, adapter)["phase"]

        self.assertEqual(confirm(), "observe-only")
        for bad in ({"challenge": "stale"}, {"requestId": "f"*64}, {"handoff": "queued"},
                    {"activationId": "e"*64}, {"closed": False}, {"closed": 1}):
            adapter.handoff_status = lambda *args: {**self.stopped(*args), **bad}
            self.assertEqual(confirm(), "observe-only")
        adapter.handoff_status = self.stopped
        with patch.object(adapter, "running", return_value={"matched": False}):
            self.assertEqual(confirm(), "observe-only")
        with self.assertRaisesRegex(Block, "ACTIVE_REQUEST_REQUIRES_READBACK"):
            op.submit(*op.candidate("b", 3))
        with patch.object(adapter, "activate") as activate, patch.object(adapter, "install") as install:
            self.assertEqual(confirm(), "blocked")
            activate.assert_not_called()
            install.assert_not_called()
        self.assertEqual(op.ledger.checkpoint(op.target), self.initial)
        self.assertEqual(op.starts, 1)
        op.reopen()
        summary = op.receiver.status(self.rid)
        self.assertEqual(summary["latestObservation"]["handoff"], "not-dispatched")
        self.assertEqual(summary["outcome"], "confirmed-no-continuation")
        self.assertEqual(op.receive(self.intent, adapter)["disposition"], "readback-only")
        self.assertEqual(op.finish(*op.candidate("b", 3))["phase"], "accepted")
        self.assertEqual(op.starts, 2)

    def test_supervisor_cannot_close_wrong_selection_or_running_upgrade(self):
        op, adapter = self.op, self.adapter
        adapter.handoff_status = self.stopped
        with patch.object(adapter, "handoff", side_effect=TimeoutError):
            op.submit(self.intent, adapter)
        self.assertEqual(op.receiver.confirm_no_handoff(self.rid, adapter)["phase"], "observe-only")
        self.assertEqual(op.starts, 1)
        self.assertEqual(op.ledger.checkpoint(op.target), self.initial)

    def test_no_handoff_cannot_retire_a_noop(self):
        op = self.op
        intent, adapter = op.candidate("a", 4)
        op.submit(intent, adapter)
        with patch.object(adapter, "running", side_effect=TimeoutError):
            op.receiver.collect(request_id(intent), adapter)
        adapter.handoff_status = self.stopped
        with self.assertRaisesRegex(Block, "INTERRUPTED_EXECUTOR_REQUIRED"):
            op.receiver.confirm_no_handoff(request_id(intent), adapter)
        self.assertEqual(op.receiver.collect(request_id(intent), adapter)["outcome"], "current-verified")

    def test_drift_before_switch_preserves_the_previous_selection(self):
        op = self.op
        before = os.readlink(op.root / "current")
        def drift(*args):
            return dict(op.running(*args), runningSlot="f"*64)
        with patch.object(self.adapter, "running", drift):
            reply = op.submit(self.intent, self.adapter)
        self.assertEqual(reply["phase"], "observe-only")
        self.assertEqual(os.readlink(op.root / "current"), before)
        self.assertEqual(op.starts, 1)

    def test_selection_alone_cannot_prove_running_identity(self):
        op = self.op
        self.adapter.handoff = lambda *_: None
        op.submit(self.intent, self.adapter)
        self.assertEqual(self.adapter.slots.current(), self.intent["artifact"]["digest"]["value"])
        self.assertEqual(op.receiver.collect(self.rid, self.adapter)["phase"], "observe-only")
        self.assertEqual(op.ledger.checkpoint(op.target), self.initial)
        self.assertEqual(op.starts, 1)

    def test_enrollment_event_cannot_be_reused_for_an_upgrade(self):
        with self.assertRaisesRegex(Block, "ENROLLMENT_ORIGIN_USED"):
            self.op.submit(*self.op.candidate("b", 1))
        self.assertEqual(self.op.starts, 1)

    def test_same_bytes_wrong_running_origin_cannot_pass_a_noop_after_reopen(self):
        op = self.op
        self.assertEqual(op.finish(self.intent, self.adapter)["phase"], "accepted")
        op.reopen()
        intent, adapter = op.candidate("b", 3, 1)
        op.submit(intent, adapter)
        def drift(*args):
            return dict(op.running(*args), activationId="f"*64)
        with patch.object(adapter, "running", drift):
            self.assertEqual(op.receiver.collect(request_id(intent), adapter)["phase"], "observe-only")
        self.assertEqual(op.receiver.collect(request_id(intent), adapter)["outcome"], "current-verified")
        self.assertEqual(op.starts, 2)

    def test_same_bytes_wrong_origin_blocks_switch_and_keeps_a_running(self):
        op = self.op
        def drift(*args):
            return dict(op.running(*args), activationId="e"*64)
        with patch.object(self.adapter, "running", drift):
            result = op.submit(self.intent, self.adapter)
        self.assertEqual(result["phase"], "observe-only")
        self.assertEqual(self.adapter.slots.current(), self.initial["active"]["digest"]["value"])
        self.assertEqual(op.starts, 1)

    def test_rollback_checks_retained_source_and_never_requires_another_upload(self):
        op = self.op
        self.assertEqual(op.finish(self.intent, self.adapter)["phase"], "accepted")
        op.reopen()
        back, adapter = op.candidate("a", 3, 1, "rollback")
        adapter.archive = None
        for key in ("reviewSha256", "transportSha256"):
            altered = copy.deepcopy(back)
            altered["plan"][key] = "f"*64
            with self.assertRaisesRegex(Block, "RELEASE_PROVENANCE_CHANGED"):
                op.submit(altered, adapter)
        self.assertIsNone(op.ledger.lookup(request_id(back)))
        with patch.object(adapter, "verify") as verify, patch.object(adapter, "install") as install:
            self.assertEqual(op.finish(back, adapter)["phase"], "accepted")
            verify.assert_not_called()
            install.assert_not_called()
        self.assertEqual(op.ledger.release_binding(op.target, 2)["activation"], request_id(back))
        self.assertEqual(op.ledger.release_binding(op.target, 2)["source"],
                         op.ledger.release_binding(op.target, 0)["source"])

    def test_missing_preserved_slot_does_not_trigger_install_or_switch(self):
        op = self.op
        op.finish(self.intent, self.adapter)
        intent, adapter = op.candidate("a", 3, 1, "rollback")
        old = op.root / intent["artifact"]["digest"]["value"]
        (old / "rules.json").write_text("changed")
        with self.assertRaisesRegex(ValueError, "SLOT_CORRUPT"):
            op.submit(intent, adapter)
        self.assertEqual(op.starts, 2)
        self.assertIsNone(op.ledger.lookup(request_id(intent)))

    def test_terminal_health_failure_allows_only_approved_return(self):
        op = self.op
        op.submit(self.intent, self.adapter)
        def failure(*args):
            return dict(op.running(*args), checks={"health": "fail", "capability": "pass"}, terminal=True)
        with patch.object(self.adapter, "running", failure):
            self.assertEqual(op.receiver.collect(self.rid, self.adapter)["phase"], "blocked")
        self.assertFalse(op.ledger.checkpoint(op.target)["accepted"])
        with self.assertRaisesRegex(Block, "ACTIVE_ACCEPTANCE_UNPROVEN"):
            op.submit(*op.candidate("b", 3, 1))
        self.assertEqual(op.finish(*op.candidate("a", 4, 1, "rollback"))["phase"], "accepted")

    def test_frozen_intent_numeric_limits_and_observation_budget(self):
        op = self.op
        for field, value in (("timeoutSeconds", 0), ("minimumPassPercent", 101), ("observationAttempts", True),
                             ("rateMicrosPerSecond", -1), ("freshnessSeconds", 0), ("budgetMicros", 1.5),
                             ("optionalChecks", ["health"]), ("token", "secret")):
            with self.subTest(field=field), self.assertRaisesRegex(Block, "POLICY_INVALID"):
                op.submit(*op.candidate("b", 2, settings={**DEFAULT_POLICY, field: value}))
        intent, adapter = op.candidate("b", 2, settings=dict(DEFAULT_POLICY, observationAttempts=3,
                                                           optionalChecks=["diagnostics"]))
        op.submit(intent, adapter)
        intent["plan"]["policy"]["timeoutSeconds"] += 1
        op.reopen()
        with self.assertRaisesRegex(Block, "ORIGINAL_INTENT_CHANGED"):
            op.submit(intent, adapter)
        self.assertEqual(op.ledger.original(op.target, self.rid)["intent"]["plan"]["policy"]["timeoutSeconds"],
                         DEFAULT_POLICY["timeoutSeconds"])
        def pending(*args):
            return dict(op.running(*args), checks={"health": "pass", "capability": "pending"})
        with patch.object(adapter, "running", pending):
            self.assertEqual(op.receiver.collect(self.rid, adapter)["phase"], "observe-only")
        self.assertEqual(len(op.receiver.history(self.rid)), 3)
        self.assertEqual(op.receiver.collect(self.rid, adapter)["phase"], "observe-only")
        op.diagnostics = True
        self.assertEqual(op.receiver.collect(self.rid, adapter)["phase"], "accepted")
        self.assertEqual(op.starts, 2)

    def test_estimate_is_never_a_bill(self):
        config = dict(DEFAULT_POLICY, budgetMicros=49, rateMicrosPerSecond=50)
        self.assertEqual(usage(config, 999), dict(elapsedMs=999, estimatedMicros=50,
                                                 budgetMicros=49, billedMicros=None, overBudget=True))
        self.assertFalse(usage(config, 999, billed_micros=0)["overBudget"])
