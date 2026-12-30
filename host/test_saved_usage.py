"""Costs consume saved status, including missing measurements, without a running receiver."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from demo.usage import Conflict, LIMIT, summarize
from host import test_claim_admission as claims
from host.delivery import Delivery, request_id, usage
from protocol.deploy_protocol import Block, Ledger, digest


def sample(name):
    return json.loads((ROOT / "demo/examples" / name).read_text())


class SavedUsage(unittest.TestCase):
    def setUp(self):
        self.web = sample("usage-web.synthetic.json")
        self.receiver = sample("usage-receiver.synthetic.json")

    def test_saved_reports_reordered_and_duplicated_are_not_inflated(self):
        a, b = self.web, self.receiver
        duplicate = dict(reversed(list(a.items())))
        report = summarize([a, b, duplicate])
        self.assertEqual(report, summarize([duplicate, a, b]))
        self.assertEqual(report["duplicateCopies"], {a["requestId"]: 1})
        self.assertEqual(report["uniqueRequests"], 2)
        self.assertEqual(report["recordedStageSubtotals"]["execution"],
                         dict(measuredRequests=2, missingRequests=0, calls=2, elapsedMs=191))
        self.assertEqual(report["recordedStageSubtotals"]["observation"]["elapsedMs"], 240)
        self.assertEqual(report["recordedStageSubtotals"]["registration"],
                         dict(measuredRequests=0, missingRequests=2, calls=None, elapsedMs=None))
        self.assertEqual((report["estimatedRequests"], report["billedRequests"]), (2, 0))
        self.assertFalse(report["authorizesMutation"])

    def test_partial_measurement_keeps_observe_only_and_actual_zero_distinct(self):
        pending = dict(self.web, phase="observe-only", outcome="unconfirmed", selectionState="unconfirmed",
                       measuredStages={}, measuredTotal=None)
        settings = dict(sample("policy.json"), rateMicrosPerSecond=500, budgetMicros=0)
        other = dict(self.receiver, policySha256=digest(settings),
                     measuredStages={"observation": {"calls": 3, "elapsedMs": 0}},
                     measuredTotal=usage(settings, 0, billed_micros=0))
        third = dict(self.receiver, requestId="e"*64)
        report = summarize([pending, other, third])
        self.assertEqual((report["estimatedRequests"], report["billedRequests"]), (2, 1))
        self.assertEqual(report["recordedStageSubtotals"]["execution"]["missingRequests"], 2)
        self.assertEqual(report["recordedStageSubtotals"]["observation"]["calls"], 4)
        rows = {r["requestId"]: r for r in report["requests"]}
        self.assertEqual(rows[pending["requestId"]]["recordedPhase"], "observe-only")
        self.assertIsNone(rows[pending["requestId"]]["recordedUsage"])
        self.assertEqual(rows[other["requestId"]]["recordedUsage"]["billedMicros"], 0)
        self.assertNotIn("billedMicros", report)
        self.assertNotIn("estimatedMicros", report)

    def test_different_policies_and_bill_are_preserved_per_request_only(self):
        settings = dict(sample("policy.json"), rateMicrosPerSecond=1000, budgetMicros=5)
        other = dict(self.receiver, policySha256=digest(settings),
                     measuredTotal=usage(settings, 32, billed_micros=3))
        result = summarize([other, self.web])
        self.assertEqual(result["billedRequests"], 1)
        self.assertEqual(result["estimatedRequests"], 2)
        by_id = {r["requestId"]: r for r in result["requests"]}
        self.assertEqual(by_id[other["requestId"]]["recordedUsage"], other["measuredTotal"])
        self.assertEqual(by_id[self.web["requestId"]]["recordedUsage"], self.web["measuredTotal"])
        self.assertFalse(any("Micros" in key for key in result))

    def test_over_budget_must_match_the_recorded_amount_and_threshold(self):
        # When a bill is recorded (including zero), it supersedes the estimate.
        # Equality with the threshold is not an overrun.
        cases = (
            (2, None, 1, False, False),
            (2, None, 1, True, True),
            (2, None, 2, False, True),
            (2, None, 2, True, False),
            (2, 0, 1, False, True),
            (2, 0, 1, True, False),
            (2, 3, 2, False, False),
            (2, 3, 2, True, True),
            (2, 3, 3, False, True),
            (2, 3, 3, True, False),
        )
        for estimate, bill, budget, flag, valid in cases:
            with self.subTest(estimate=estimate, bill=bill, budget=budget, flag=flag):
                changed = dict(self.receiver, measuredTotal=dict(
                    self.receiver["measuredTotal"], estimatedMicros=estimate,
                    billedMicros=bill, budgetMicros=budget, overBudget=flag))
                if not valid:
                    with self.assertRaisesRegex(Block, "USAGE_INPUT_INVALID"):
                        summarize([changed])
                else:
                    result = summarize([changed])
                    self.assertIs(result["requests"][0]["recordedUsage"]["overBudget"], flag)

    def test_any_conflicting_original_is_reported_even_when_totals_agree(self):
        for field in ("artifactSha256", "policySha256", "selectedArtifactSha256"):
            with self.subTest(field=field), self.assertRaisesRegex(Conflict, self.web["requestId"]):
                summarize([self.web, dict(self.web, **{field: "0"*64})])
        changed = deepcopy(self.web)
        changed["latestObservation"]["receiptSha256"] = "f"*64
        with self.assertRaises(Conflict):
            summarize([self.web, changed])

    def test_bad_timings_and_unbounded_input_are_rejected(self):
        for bad in ({"calls": True}, {"calls": 0}, {"elapsedMs": 1}, {"elapsedMs": -1}):
            changed = deepcopy(self.web)
            changed["measuredStages"]["execution"].update(bad)
            with self.assertRaises(Block):
                summarize([changed])
        for records in ([], [self.web]*(LIMIT+1), [dict(self.web, measuredTotal=None)],
                        [dict(self.web, authorizesMutation=True)]):
            with self.assertRaises(Block):
                summarize(records)

    def test_cli_reads_only_saved_files_and_never_emits_raw_diagnostics(self):
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            a, b = home/"a", home/"b"
            def read(*paths):
                return subprocess.run([sys.executable, "-I", "-B", str(ROOT/"demo/usage.py"), *paths],
                                      cwd=home, capture_output=True, timeout=5, env={"PATH": ""})
            a.write_text(json.dumps(self.web))
            b.write_text(json.dumps(self.receiver))
            original = {f: f.read_bytes() for f in home.iterdir()}
            ok = read(a, b, a)
            self.assertEqual(ok.returncode, 0)
            self.assertEqual(json.loads(ok.stdout), summarize([self.web, self.receiver, self.web]))
            self.assertEqual({f: f.read_bytes() for f in home.iterdir()}, original)
            b.write_text(json.dumps(dict(self.web, latestObservation={"private": "PRIVATE-TEST"})))
            conflict = read(a, b)
            self.assertEqual((conflict.returncode, conflict.stdout), (2, b""))
            self.assertEqual(conflict.stderr.decode().strip(), "USAGE_CONFLICT " + self.web["requestId"])
            changed = dict(self.receiver, measuredTotal=dict(
                self.receiver["measuredTotal"], budgetMicros=1, overBudget=False))
            b.write_text(json.dumps(changed))
            failed = read(b)
            self.assertEqual((failed.returncode, failed.stdout, failed.stderr),
                             (2, b"", b"USAGE_INPUT_INVALID\n"))
            for bad in ("{}", "PRIVATE-TEST", '{"x":1,"x":2}', "a"*8193):
                b.write_text(bad)
                failed = read(a, b)
                self.assertEqual((failed.returncode, failed.stdout, failed.stderr), (2, b"", b"USAGE_INPUT_INVALID\n"))

    def paid_snapshots(self, amount):
        op = claims.ClaimTests()
        self.addCleanup(op.doCleanups)
        op.setUp()
        target = op.target("site")
        intent = op.wanted(target, "paid")
        rid = request_id(intent)
        op.claim(target, intent, cost=op.cost(target, intent))
        op.finish(target, intent)
        before = Delivery(op.db, target, None).status(rid)
        bill = dict(schema="delivery-cost-settlement@1", namespace="synthetic-fixture", requestId=rid,
                    scope=target["costScopeRef"], billingId="bill-one", billingPeriod="period-one",
                    currency="unit", billedMicros=amount, evidenceSha256=digest("final bill"), final=True)
        op.db.settle_reservation(target, rid, bill, receipt_check=lambda t, r, b: (t, r, b) == (target, rid, bill))
        op.db.close()
        op.db = Ledger(op.path, read_only=True)
        return before, Delivery(op.db, target, None).status(rid)

    def test_cold_settlement_without_timing_is_counted_once(self):
        before, after = self.paid_snapshots(4)
        result = summarize([after, deepcopy(after), self.web])
        self.assertEqual((result["uniqueRequests"], result["estimatedRequests"], result["billedRequests"]), (2, 1, 1))
        rows = {r["requestId"]: r for r in result["requests"]}
        self.assertIsNone(rows[self.web["requestId"]]["recordedReservation"])
        paid = rows[after["requestId"]]
        self.assertIsNone(paid["recordedUsage"])
        self.assertEqual(paid["recordedReservation"],
                         dict(state="settled", reservedMicros=0, billedMicros=4, currency="unit"))
        self.assertNotIn(after["costReservation"]["scope"], json.dumps(result))
        held = summarize([before])
        self.assertEqual(held["billedRequests"], 0)
        self.assertEqual(held["requests"][0]["recordedReservation"],
                         dict(state="unsettled", reservedMicros=10, billedMicros=None, currency="unit"))
        with self.assertRaises(Conflict):
            summarize([before, after])

    def test_zero_bill_and_conflicting_saved_amounts(self):
        _, after = self.paid_snapshots(0)
        self.assertEqual(summarize([after])["billedRequests"], 1)
        timed = dict(after, measuredStages=self.web["measuredStages"], measuredTotal=self.web["measuredTotal"])
        same = dict(timed, measuredTotal=dict(timed["measuredTotal"], billedMicros=0))
        self.assertEqual(summarize([same])["billedRequests"], 1)
        with self.assertRaises(Block):
            summarize([dict(timed, measuredTotal=dict(timed["measuredTotal"], billedMicros=1))])
        for key, value in (("state", "unsettled"), ("reservedMicros", 1), ("billedMicros", False),
                           ("billedMicros", -1), ("originalReservationMicros", 2**53),
                           ("billedMicros", None), ("overReservation", True)):
            with self.subTest(key=key, value=value), self.assertRaises(Block):
                summarize([dict(after, costReservation=dict(after["costReservation"], **{key: value}))])
