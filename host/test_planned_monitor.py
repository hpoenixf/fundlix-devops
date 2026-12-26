"""Exercise actual claims and the bounded operator view across many collections."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from demo.receiver import ReceiverFixture, target, DEFAULT_POLICY, Operator, identity, intent_for
from host.delivery import request_id
from host.monitor_adapters import planned_target
from host.monitor_center import MAX_EVENTS, monitor
from protocol.deploy_protocol import digest


class PlannedMonitor(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.op = ReceiverFixture(Path(tmp.name).resolve())
        self.addCleanup(self.op.close)
        self.op.enroll()
        self.intent, self.adapter = self.op.candidate("b", 2)
        self.rid = request_id(self.intent)
        self.op.submit(self.intent, self.adapter)
        self.source = dict(id="host", owner="fixture", kind="host", availability="available",
                           reference=None, **{"from": 150, "through": 1000})

    def view(self):
        value = planned_target(self.op.receiver, self.rid, application="example", component="receiver",
                               candidate_version="fixture-b", source=self.source)
        return monitor(dict(schema="deploy-monitor-input@1", dataKind="synthetic",
                            window=dict(start=150, end=1000), targets=[value]), now=1000)["targets"][0]

    def test_repeated_timeouts_and_same_second_retries_survive_reopen(self):
        with patch.object(self.adapter, "running", side_effect=TimeoutError):
            for at in (151, 152, 153, 154, 154):
                self.op.receiver.clock = lambda: at
                self.assertEqual(self.op.receiver.collect(self.rid, self.adapter)["phase"], "observe-only")
        before = self.view()
        self.op.reopen()
        self.assertEqual(self.view(), before)
        self.assertEqual([event["at"] for event in before["events"]], [151, 152, 153, 154, 154])
        self.assertEqual(len({event["eventId"] for event in before["events"]}), 5)
        self.assertEqual(before["sources"][0]["coverage"], "covered")
        self.assertEqual(before["sources"][0]["conflictingEvents"], 0)

    def test_legacy_diagnostics_with_reused_digests_are_readable(self):
        for at in (151, 152):
            self.op.receiver._save(self.intent, dict(observedAt=at, unresolvedStep="observe", checks={},
                                                     matched=False, terminal=False, receiptSha256="a"*64))
        self.assertEqual(len(self.view()["events"]), 2)

    def test_pending_history_is_bounded_and_later_acceptance_is_visible(self):
        def pending(*args):
            return dict(self.op.running(*args), checks={"health": "pass", "capability": "pending"})
        receiver = self.op.receiver
        with patch.object(self.adapter, "running", pending):
            for at in range(151, 280):
                receiver.clock = lambda: at
                receiver.collect(self.rid, self.adapter)
        view = self.view()
        self.assertEqual(len(view["events"]), MAX_EVENTS)
        self.assertEqual(view["events"][0]["at"], 152)
        self.assertEqual(view["events"][-1]["at"], 279)
        self.assertEqual(view["sources"][0]["coverage"], "partial")
        self.assertEqual(self.source["availability"], "available")
        self.assertFalse(view["progress"]["allCurrentAndPassing"])
        self.assertEqual(len(receiver.history(self.rid)), 258)
        receiver.clock = lambda: 995
        self.assertEqual(receiver.collect(self.rid, self.adapter)["phase"], "accepted")
        after = self.view()
        self.assertTrue(after["progress"]["allCurrentAndPassing"])
        self.assertEqual({e["step"] for e in after["events"] if e["at"] == 995}, {"health", "capability"})
        self.assertEqual(receiver.history(self.rid, limit=1), receiver.history(self.rid)[-1:])
        status = receiver.status(self.rid)
        self.assertEqual(status["measuredStages"]["observation"]["calls"], 130)
        self.op.reopen()
        self.op.receive(self.intent, self.adapter)
        self.op.receiver.collect(self.rid, self.adapter)
        self.assertEqual(self.op.receiver.status(self.rid), status)
        self.assertEqual(self.op.starts, 2)

    def test_maximum_check_set_and_optional_diagnostics_leave_room_for_receipt(self):
        names = ["original-receipt", "Check:Private", "check-0"] + [f"probe-{n}" for n in range(13)]
        registration = target("fixture-wide", names)
        with tempfile.TemporaryDirectory() as work:
            op = Operator(Path(work), registration)
            try:
                baseline = identity("a"*40, "d"*64)
                op.ledger.enroll_fixture(registration, baseline, verified_baseline=True)
                intent = intent_for(registration, 4, baseline, "application", {}, b"fixture",
                                    settings=dict(DEFAULT_POLICY, optionalChecks=["diagnostics"]))
                op.grants.add(digest(intent))
                rid = op.ledger.claim(registration, intent, now=150, authority_check=op.allowed)["requestId"]
                projection = planned_target(op.receiver, rid, application="example", component="web",
                                            candidate_version="a", source=self.source)
                view = monitor(dict(schema="deploy-monitor-input@1", dataKind="synthetic",
                                    window=dict(start=150, end=1000), targets=[projection]), now=1000)
                steps = view["targets"][0]["progress"]["steps"]
                self.assertEqual(len({r["name"] for r in steps}), 18)
                self.assertTrue(all(r["state"] == "missing" for r in steps))
            finally:
                op.close()
