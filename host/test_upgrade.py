import json
import sqlite3
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from demo.adapters import OfflineTool, WebFixture
from demo.receiver import DEFAULT_POLICY
from host.delivery import notify, request_id
from host.monitor_adapters import planned_target
from host.monitor_center import monitor, render
from host.monitor_html import render_html
from protocol.deploy_protocol import Block


class ExerciseTests(unittest.TestCase):
    def test_reference_matches_the_validator_without_exercising_a_receiver(self):
        from protocol.deploy_protocol import CHANGES, LIMITS
        result = subprocess.run([sys.executable, "-I", "-B", str(ROOT/"demo/upgrade.py"), "--reference"],
                                check=True, capture_output=True, timeout=10)
        report = json.loads(result.stdout)
        self.assertEqual(report["inclusivePolicyBounds"], {k: list(v) for k, v in LIMITS.items()})
        self.assertEqual(report["changeChecks"], {k: list(v) for k, v in CHANGES.items()})
        self.assertEqual(report["samplePolicy"], DEFAULT_POLICY)
        self.assertNotIn("receipts", report)

    def test_one_command_config_only_customization_and_existing_adapters(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "policy.json"
            path.write_text(json.dumps(dict(DEFAULT_POLICY, timeoutSeconds=20, optionalChecks=["diagnostics"])))
            snapshots = Path(work) / "saved"
            result = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "demo/upgrade.py"), "--policy", str(path),
                                     "--save-state", str(snapshots)], cwd=work, capture_output=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stderr)
            receipts = json.loads(result.stdout)["receipts"]
            self.check_cold_status(snapshots, receipts)
        report = json.loads(result.stdout)
        self.assertTrue(report["synthetic"])
        self.assertFalse(report["productionQualification"])
        rows = report["receipts"]
        self.assertEqual(report["originalNotifications"], 9)
        self.assertEqual(len({r["requestId"] for r in rows}), 9)
        self.assertEqual(report["executorStarts"], 3)
        self.assertEqual([r["kind"] for r in rows], ["executor"]*4 + [
            "configuration", "migration", "qualification", "application", "application"])
        self.assertEqual([r["outcome"] for r in rows[:4]], ["current-verified", "checks-passed"]*2)
        self.assertEqual(rows[6]["checks"], {"qualified": "pass"})
        self.assertNotEqual(rows[7]["transportSha256"], rows[7]["artifactSha256"])
        self.assertEqual(rows[7]["checks"], {"diagnostics": "pass", "health": "pass", "business": "pass"})
        self.assertTrue(all(r["execution"]["billedMicros"] is None for r in rows))

    def check_cold_status(self, snapshots, receipts):
        before = {f: f.read_bytes() for f in snapshots.rglob("*") if f.is_file()}
        self.assertEqual(len(before), 4)
        for i, receipt in enumerate(receipts):
            state = snapshots / ("fixture-receiver" if i < 4 else "fixture-web")
            # No Git, node, npm, worker, server, configuration file or original transport.
            args = [sys.executable, "-I", "-B", str(ROOT / "host/readback.py"), "--state",
                    str(state), "--request", receipt["requestId"]]
            read = subprocess.run(args, cwd=snapshots, env={"PATH": ""}, capture_output=True, check=True, timeout=5)
            report = json.loads(read.stdout)
            self.assertEqual(report["phase"], "accepted")
            self.assertEqual(report["notification"], "confirmed")
            self.assertEqual(report["latestObservation"]["checks"], receipt["checks"])
            self.assertEqual(report["measuredTotal"]["elapsedMs"],
                             receipt["execution"]["elapsedMs"] + receipt["observation"]["elapsedMs"])
            self.assertEqual(report["measuredStages"]["execution"]["calls"], 1)
            self.assertFalse(report["authorizesMutation"])
            self.assertIsNone(report["measuredTotal"]["billedMicros"])
            if i == 7:
                self.assertNotEqual(report["selectedArtifactSha256"], report["artifactSha256"])
                self.assertEqual(report["selectedGeneration"], 2)
                self.assertEqual(report["selectionState"], "superseded")
        self.assertEqual(before, {f: f.read_bytes() for f in snapshots.rglob("*") if f.is_file()})
        for folder in (snapshots / "missing", snapshots / "fixture-receiver"):
            bad = subprocess.run(args[:5] + [str(folder), "--request", receipts[-1]["requestId"]],
                                 capture_output=True, timeout=5)
            self.assertEqual(bad.returncode, 2)
            self.assertEqual(bad.stderr, b"REQUEST_READBACK_UNAVAILABLE\n")
        self.assertFalse((snapshots / "missing").exists())
        with sqlite3.connect(state / "ledger.sqlite3") as db:
            db.execute("UPDATE observations SET evidence=? WHERE request=?",
                       (json.dumps({"diagnostic": "PRIVATE-TEST"}), receipts[-1]["requestId"]))
        bad = subprocess.run(args, capture_output=True, timeout=5)
        self.assertEqual((bad.returncode, bad.stdout, bad.stderr), (2, b"", b"REQUEST_READBACK_UNAVAILABLE\n"))


class IndependentReadbacks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.web = WebFixture(Path(tmp.name).resolve(), dict(DEFAULT_POLICY, minimumPassPercent=95))
        self.addCleanup(self.web.close)
        self.web.enroll()
        self.intent, self.adapter = self.web.candidate("b", 14)
        self.rid = request_id(self.intent)

    def view(self, now=150):
        source = {"id": "host", "owner": "release", "kind": "host", "reference": {"kind": "opaque", "id": "safe"},
                  "availability": "partial", "from": 130, "through": 150}
        value = planned_target(self.web.receiver, self.rid, application="example", component="web",
                               candidate_version="fixture-b", source=source)
        return monitor(dict(schema="deploy-monitor-input@1", dataKind="synthetic", window=dict(start=100, end=150),
                            targets=[value]), now=now)

    def test_failure_has_exact_reference_coverage_and_no_cross_check_acceptance(self):
        web = self.web
        web.submit(self.intent, self.adapter)
        def score(intent, binding):
            proof = web.acceptance(intent, binding)
            return dict(proof, checks={"business": {"passed": 9, "total": 10}}, terminal=True)
        self.adapter.acceptance = score
        self.assertEqual(web.receiver.collect(self.rid, self.adapter)["phase"], "blocked")
        before = web.ledger.db.total_changes
        view = self.view()
        rows = {r["name"]: r for r in view["targets"][0]["progress"]["steps"]}
        self.assertEqual(rows["health"]["state"], "pass")
        self.assertEqual(rows["business"]["state"], "fail")
        self.assertEqual(rows["business"]["coverage"], "partial")
        self.assertEqual(rows["business"]["nextAction"], "inspect-original-failure")
        self.assertEqual(len(rows["business"]["relatedEventIds"]), 1)
        self.assertIn(rows["business"]["receiptSha256"], render(view))
        self.assertIn("inspect-original-failure", render_html(view))
        self.assertEqual(web.ledger.db.total_changes, before)
        self.assertEqual(web.finish(*web.candidate("a", 15, 1, "rollback"))["phase"], "accepted")

    def test_original_receipt_stays_valid_but_not_current_during_or_after_rollback(self):
        web = self.web
        web.finish(self.intent, self.adapter)
        self.assertTrue(self.view()["targets"][0]["progress"]["allCurrentAndPassing"])
        back, adapter = web.candidate("a", 15, 1, "rollback")
        web.submit(back, adapter)
        self.assertEqual(web.receiver.status(self.rid)["selectionState"], "unconfirmed")
        self.assertFalse(self.view()["targets"][0]["progress"]["allCurrentAndPassing"])
        web.receiver.collect(request_id(back), adapter)
        web.reopen()
        for now in (150, 350):
            view = self.view(now)
            progress = view["targets"][0]["progress"]
            self.assertFalse(progress["allCurrentAndPassing"])
            self.assertEqual({s["name"]: s["state"] for s in progress["steps"]},
                             {"business": "superseded", "health": "superseded", "original-receipt": "pass"})
            self.assertEqual(progress["nextReadback"]["action"], "inspect-selected-generation")
            self.assertIn("superseded", render_html(view))
        # Returning to identical B bytes in another generation cannot revive B's old probe.
        web.finish(*web.candidate("b", 16, 2))
        self.assertEqual(web.receiver.status(self.rid)["selectionState"], "superseded")
        self.assertFalse(self.view()["targets"][0]["progress"]["allCurrentAndPassing"])

    def test_missing_unknown_and_stale_stay_distinct_from_durable_receipt(self):
        web = self.web
        web.submit(self.intent, self.adapter)
        self.assertTrue(all(row["state"] == "missing" for row in self.view()["targets"][0]["progress"]["steps"]))
        def partial(intent, binding):
            return dict(binding, matched=True, checks={"business": "unknown"}, terminal=False)
        with patch.object(self.adapter, "acceptance", partial):
            self.assertEqual(web.receiver.collect(self.rid, self.adapter)["phase"], "observe-only")
        steps = self.view()["targets"][0]["progress"]["steps"]
        self.assertEqual({r["name"]: r["state"] for r in steps},
                         {"business": "unknown", "health": "pass", "original-receipt": "unknown"})
        self.assertEqual(web.receiver.collect(self.rid, self.adapter)["phase"], "accepted")
        later = self.view(now=150 + DEFAULT_POLICY["freshnessSeconds"] + 1)
        states = {r["name"]: r["state"] for r in later["targets"][0]["progress"]["steps"]}
        self.assertEqual(states, {"business": "stale", "health": "stale", "original-receipt": "pass"})
        self.assertFalse(later["authorizesMutation"])

    def test_unconfirmed_read_is_a_redacted_event_and_never_an_acceptance(self):
        self.web.submit(self.intent, self.adapter)
        with patch.object(self.adapter, "inspect", side_effect=TimeoutError("private-diagnostic")):
            self.assertEqual(self.web.receiver.collect(self.rid, self.adapter)["phase"], "observe-only")
        self.web.reopen()
        view = self.view()
        self.assertNotIn("private-diagnostic", json.dumps(view))
        target = view["targets"][0]
        self.assertEqual(target["events"][0]["correlationId"], self.rid)
        self.assertEqual(target["events"][0]["phase"], "observe")
        self.assertEqual(target["progress"]["steps"][-1]["state"], "unknown")
        self.assertFalse(target["progress"]["allCurrentAndPassing"])

    def test_missing_tool_receipt_does_not_repeat_install_or_notify(self):
        tool = OfflineTool(self.web.home)
        intent = tool.intent(self.web.target, 13, self.web.settings)
        rid = request_id(intent)
        before = self.web.ledger.checkpoint(self.web.target)
        self.web.submit(intent, tool)
        path = self.web.home / rid / "inactive/qualification.json"
        original = path.read_bytes()
        path.unlink()
        self.web.reopen()
        self.assertEqual(self.web.receiver.collect(rid, tool)["phase"], "observe-only")
        with patch.object(tool, "apply") as install:
            self.assertEqual(self.web.receive(intent, tool)["disposition"], "readback-only")
            install.assert_not_called()
        api = Mock()
        issue = dict(number=13, issuer="fixture-issue", repositoryId="forge:control", comments=0)
        with self.assertRaisesRegex(Block, "ORIGINAL_TERMINAL_REQUIRED"):
            notify(self.web.receiver, rid, issue=issue, notifier_id=31, api=api)
        path.write_bytes(original)
        self.assertEqual(self.web.receiver.collect(rid, tool)["outcome"], "change-verified")
        with self.assertRaisesRegex(Block, "ORIGINAL_TERMINAL_REQUIRED"):
            notify(self.web.receiver, rid, issue=dict(issue, number=14), notifier_id=31, api=api)
        api.assert_not_called()
        self.assertEqual(self.web.ledger.checkpoint(self.web.target), before)
