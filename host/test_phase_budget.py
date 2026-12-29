"""A single offline delivery, fictional workflow units and a retained batch."""
import copy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from demo.usage import summarize
from demo.local_delivery import Fixture, SyntheticAuthority, synthetic_admission
from host.delivery import reference, request_id
from protocol import claim_admission as budget
from protocol.deploy_protocol import Block, Ledger, digest
from protocol.phase_budget import (compare_charge, phase_bucket, phase_status,
                                   reserve_phase, settle_phase)

RATES = {"ordinary": 2}  # fictional micros per started minute


class PhaseTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        init = SyntheticAuthority.__init__

        def enroll(op, kind):
            init(op, kind)
            op.target["costScopeRef"] = "demo-billing"
            op.target["operations"].extend(["evaluate", "publish-release"])

        with patch.object(SyntheticAuthority, "__init__", enroll):
            self.op = Fixture(Path(folder.name).resolve())
        self.addCleanup(self.op.close)
        op = self.op
        settings = dict(op.settings, evaluation=dict(mode="advisory", location="external",
                        providerRef="fixture-eval", planSha256=digest("one frozen batch"), expectedTotal=3))
        self.i = op.candidate(91, op.checkpoint(), settings=settings)
        self.t = op.target
        self.rid = request_id(self.i)
        self.initial = digest(self.i)
        op.sign(self.i)
        self.caps = {self.t["environment"]: 3, self.bucket("ci"): 4,
                     self.bucket("evaluate"): 4, self.bucket("publish"): 2}
        self.costs = {key: 0 for key in self.caps}
        self.bills = []
        self.revision = 1
        self.limit = 7
        self.jobs = []
        self.now = 150
        self.op.receiver.admission_reader = lambda t, i, q: synthetic_admission(t, i, q, cost=self.cost(3))

    def bucket(self, phase):
        return phase_bucket(self.t["environment"], phase)

    def cost(self, worst):
        release = budget.release_key(self.i)
        scope = self.t["costScopeRef"]
        # First two UTC calendar months of the Unix epoch.
        rollover = self.now >= 2678400
        period, start, end = ("feb", 2678400, 5097600) if rollover else ("jan", 0, 2678400)
        policy = dict(scope=scope, period=period, periodStart=start, periodEnd=end,
                      currency="unit", revision=self.revision, release=release, accountCap=self.limit,
                      releaseCap=13, bucketCaps=dict(self.caps), billingMaxAge=20)
        billing = dict(scope=scope, period=period, release=release, policyRevision=self.revision,
                       at=self.now, trusted=True, reconciled=True, unknownUnbounded=False,
                       providerHeadroom=50, accountSettledGross=0 if rollover else sum(self.costs.values()),
                       releaseSettledGross=dict(self.costs), accountBillingIds=[] if rollover else list(self.bills),
                       releaseBillingIds=list(self.bills), evidenceSha256=digest(["snapshot", self.costs]))
        return dict(kind="paid", proofSha256=digest(["ceiling", worst]), worstMicros=worst,
                    policy=policy, billing=billing)

    def approve(self, question):
        op = self.op
        self.assertTrue(op.verify(self.i))
        self.assertTrue(op.authorize(self.t, self.i, self.rid))
        self.assertEqual(question["intentSha256"], self.initial)
        return dict(binding=question, cost=self.cost(self.caps[question["bucket"]]))

    def reserve(self, phase, **kwargs):
        args = dict(clock=lambda: self.now, read_approved=self.approve)
        return reserve_phase(self.op.db, self.t, self.i, phase, **{**args, **kwargs})

    def job(self, phase, seconds):
        result = self.reserve(phase)
        self.assertEqual(result, "first-reservation")
        self.jobs.append(phase)
        return dict(workflow=phase, run="sample-" + phase, attempt=1,
                    reservationId=digest(["delivery-phase-cost@1", self.rid, phase]),
                    scope=self.t["costScopeRef"], sku="ordinary", currency="unit",
                    startedAt=10, finishedAt=10 + seconds)

    def reopen(self):
        self.op.db.close()
        self.op.receiver.ledger = self.op.db = Ledger(self.op.root / "ledger.sqlite3")

    def test_same_candidate_after_budget_stop_only_recollects_original(self):
        op = self.op
        with self.assertRaisesRegex(Block, "PHASE_ADMISSION_UNPROVEN"):
            self.reserve("ci", read_approved=lambda _: None)
        self.assertIsNone(phase_status(op.db, self.t, self.i, "ci"))
        ci = self.job("ci", 61)
        bill = dict(ci, billingId="first", billingPeriod="jan", grossMicros=4, netMicros=3, final=True)
        verified = lambda row: row == bill
        self.assertEqual(compare_charge(ci, RATES, bill, verify=verified),
                         dict(estimateMicros=4, grossMicros=4, netMicros=3))
        settled = settle_phase(op.db, self.t, self.i, "ci", job=ci, invoice=bill,
                               verify_terminal_bill=lambda q, row: q["requestId"] == self.rid and verified(row))
        self.assertEqual(settled["billedMicros"], 4)
        self.costs[self.bucket("ci")] = 4
        self.bills.append("first")
        self.assertEqual(op.receiver.receive(reference(self.i), self.i, op)["disposition"], "first-claim")
        self.assertEqual(op.receiver.collect(self.rid, op)["phase"], "accepted")
        self.assertFalse(op.receiver.status(self.rid)["releaseEligible"])
        self.assertEqual(op.db.reservation(self.t, self.rid)["reservedMicros"], 3)
        with self.assertRaisesRegex(Block, "BUDGET_EXHAUSTED"):
            self.reserve("evaluate")
        self.assertIsNone(phase_status(op.db, self.t, self.i, "evaluate"))
        self.assertEqual(self.jobs, ["ci"])

        # Independently authorized policy edit only. The same frozen batch continues.
        self.revision, self.limit = 2, 13
        approved = self.cost(3)
        with op.db.write():
            budget.register_budget(op.db.db, self.t, self.i, approved, self.now,
                                   authorize=lambda t, i, c: (t, i, c) == (self.t, self.i, approved))
        evaluation = self.job("evaluate", 60)
        self.reopen()
        latest = phase_status(op.db, self.t, self.i, "evaluate")
        self.assertEqual((latest["reservedMicros"], latest["billedMicros"]), (4, None))
        self.assertEqual(compare_charge(evaluation, RATES, None, verify=None),
                         dict(estimateMicros=2, grossMicros=None, netMicros=None))
        # Three bounded read retries after a lost answer. No work reader,
        # hosted poll or reassignment, even on a cold connection.
        reader = Mock(side_effect=AssertionError)
        with patch.object(op.receiver, "admission_reader", reader):
            for _ in range(3):
                self.assertEqual(self.reserve("evaluate", read_approved=reader), "readback-only")
                self.assertEqual(phase_status(op.db, self.t, self.i, "evaluate"), latest)
                self.assertEqual(op.receiver.receive(reference(self.i), self.i, op)["disposition"], "readback-only")
                self.assertEqual(op.receiver.collect(self.rid, op)["phase"], "accepted")
        reader.assert_not_called()
        # Only a budget decision for hypothetical publication. No release authority.
        publication = self.job("publish", 5)
        self.assertEqual(self.jobs, ["ci", "evaluate", "publish"])
        self.assertEqual((op.starts, op.installs, digest(self.i)), (2, 2, self.initial))
        self.assertEqual(op.receiver.status(self.rid)["releaseEligible"], False)
        self.now = 2678401
        remaining = budget.preview_budget(op.db.db, self.t, self.i, self.cost(3), self.now)
        self.assertEqual((remaining["accountReservedMicros"], remaining["accountRemainingMicros"],
                          remaining["releaseRemainingMicros"]), (9, 4, 0))
        # Same three synthetic jobs; baseline also scheduled three hosted status reads.
        seconds = [j["finishedAt"] - j["startedAt"] for j in (ci, evaluation, publication)]
        estimate = lambda jobs: sum(budget.estimate_job(s, "ordinary", True, RATES) for s in jobs)
        self.assertEqual((estimate(seconds + [1] * 3), estimate(seconds)), (14, 8))

    def test_original_holds_on_unverified_or_mismatched_bill(self):
        job = self.job("ci", 61)
        invoice = dict(job, billingId="first", billingPeriod="jan", grossMicros=4, netMicros=0, final=True)
        for key, value in (("scope", "other"), ("workflow", "other"), ("run", "other"),
                           ("attempt", 2), ("sku", "other"), ("currency", "other"),
                           ("startedAt", 11), ("finishedAt", 73), ("netMicros", -1), ("final", False)):
            with self.subTest(key=key), self.assertRaisesRegex(Block, "BILLING_SETTLEMENT_UNPROVEN"):
                compare_charge(job, RATES, dict(invoice, **{key: value}), verify=lambda _: True)
        with self.assertRaisesRegex(Block, "BILLING_SETTLEMENT_UNPROVEN"):
            settle_phase(self.op.db, self.t, self.i, "ci", job=job, invoice=invoice,
                         verify_terminal_bill=lambda *_: False)
        self.reopen()
        self.assertEqual(phase_status(self.op.db, self.t, self.i, "ci")["reservedMicros"], 4)
        changed = copy.deepcopy(self.i)
        changed["expiresAt"] += 1
        with self.assertRaisesRegex(Block, "ORIGINAL_INTENT_CHANGED"):
            phase_status(self.op.db, self.t, changed, "ci")
        changed["origin"]["eventId"] = "other"
        with self.assertRaisesRegex(Block, "EFFECT_ALREADY_CLAIMED"):
            reserve_phase(self.op.db, self.t, changed, "ci", clock=lambda: self.now,
                          read_approved=lambda q: dict(binding=q, cost=self.cost(4)))

    def test_wrong_phase_activation_stale_clock_or_over_phase_cap(self):
        for phase in ("evaluate", "publish"):
            with self.assertRaisesRegex(Block, "ORIGINAL_REQUEST_REQUIRED"):
                self.reserve(phase)
        with self.assertRaisesRegex(Block, "INTENT_EXPIRED"):
            self.reserve("ci", clock=lambda: self.i["expiresAt"])
        with self.assertRaisesRegex(Block, "BUDGET_EXHAUSTED"):
            self.reserve("ci", read_approved=lambda q: dict(binding=q, cost=self.cost(5)))
        self.assertIsNone(phase_status(self.op.db, self.t, self.i, "ci"))
        self.assertEqual((self.op.starts, self.op.installs), (1, 1))

    def claim_other(self, event):
        op = self.op
        current = op.checkpoint()
        other = op.candidate(event, current, settings=self.i["plan"]["policy"])
        op.sign(other)
        return op.db.claim(self.t, other, now=self.now, authority_check=op.authorize,
                           predecessor_observation=current["activation"], admission_reader=op.admission)

    def test_ci_pins_original_for_host_claim(self):
        self.assertEqual(self.reserve("ci"), "first-reservation")
        with self.assertRaisesRegex(Block, "ORIGINAL_INTENT_CHANGED"):
            self.claim_other(91)
        self.assertIsNone(self.op.db.lookup(self.rid))
        self.assertEqual(phase_status(self.op.db, self.t, self.i, "ci")["reservedMicros"], 4)

    def test_status_requires_enrolled_target(self):
        empty = Ledger(":memory:")
        self.addCleanup(empty.close)
        with self.assertRaisesRegex(Block, "TARGET_BINDING_CHANGED"):
            phase_status(empty, self.t, self.i, "ci")

    def check_pending_deployment(self, phase):
        def racing_reader(question):
            proof = self.approve(question)
            self.assertEqual(self.claim_other(92)["phase"], "claimed")
            return proof

        with self.assertRaisesRegex(Block, "ACTIVE_REQUEST_REQUIRES_READBACK"):
            self.reserve(phase, read_approved=racing_reader)
        self.assertIsNone(phase_status(self.op.db, self.t, self.i, phase))

    def test_pending_deployment_blocks_ci(self):
        self.check_pending_deployment("ci")

    def test_pending_deployment_blocks_publish(self):
        self.assertEqual(self.op.settle(self.i)["phase"], "accepted")
        self.check_pending_deployment("publish")

    def claim_operation(self, phase, *, paid):
        # Same release and frozen evaluation, different request and configuration.
        intent = self.op.candidate(92 if phase == "evaluate" else 93, None, old=self.i,
                                   configure=True, settings=self.i["plan"]["policy"])
        intent["operation"] = "evaluate" if phase == "evaluate" else "publish-release"
        intent["plan"]["requirements"] = {}
        rid = request_id(intent)
        cost = self.cost(self.caps[self.bucket(phase)]) if paid else None

        def admit(target, request, binding):
            self.assertEqual(binding["phase"], phase)
            return synthetic_admission(target, request, binding, cost=cost)

        def record(request, key):
            # The correct bucket must already be reserved before the paid effect.
            held = self.op.db.reservation(self.t, key)
            self.assertEqual(held["bucket"], self.bucket(phase))
            receipts[key] = dict(reference=reference(request), operation=request["operation"],
                                 namespace="synthetic-fixture", result="complete", observedAt=self.now,
                                 evidenceSha256=digest("provider readback"))

        receipts = {}
        adapter = SimpleNamespace(ref=self.t["adapterRef"], verify=self.op.verify, read=receipts.get,
                                  **{intent["operation"].replace("-", "_"): record})
        self.op.sign(intent)
        with patch.object(self.op.receiver, "admission_reader", admit):
            result = self.op.receiver.receive(reference(intent), intent, adapter)
        self.assertEqual(result["phase"], "accepted")
        return rid

    def check_shared_reservations(self, deployed, independent):
        self.limit = 13
        self.assertEqual(self.op.settle(self.i)["phase"], "accepted")
        self.assertEqual(self.reserve(deployed), "first-reservation")
        self.reopen()
        with self.assertRaisesRegex(Block, "EFFECT_ALREADY_CLAIMED"):
            self.claim_operation(deployed, paid=False)
        rid = self.claim_operation(independent, paid=True)
        self.reopen()
        saved = self.op.receiver.status(rid)
        summary = summarize([saved, saved])
        self.assertEqual((summary["uniqueRequests"], summary["billedRequests"], summary["estimatedRequests"]),
                         (1, 0, 0))
        self.assertEqual(summary["requests"][0]["recordedReservation"]["reservedMicros"], self.caps[self.bucket(independent)])
        held = budget.cost_view(self.op.db.db, rid)
        bucket = self.bucket(independent)
        self.assertEqual((held["bucket"], held["reservedMicros"]), (bucket, self.caps[bucket]))
        with self.assertRaisesRegex(Block, "EFFECT_ALREADY_CLAIMED"):
            self.reserve(independent)
        self.assertIsNone(phase_status(self.op.db, self.t, self.i, independent))
        self.assertEqual(self.reserve(deployed, read_approved=Mock(side_effect=AssertionError)), "readback-only")

    def test_independent_publication_shares_deployment_budget(self):
        self.check_shared_reservations("evaluate", "publish")

    def test_independent_evaluation_shares_deployment_budget(self):
        self.check_shared_reservations("publish", "evaluate")
