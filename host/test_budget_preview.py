"""Read-only projections and independently approved revisions on the original ledger."""
from contextlib import closing
from copy import deepcopy
import unittest

from host import test_claim_admission as claims
from host.delivery import request_id
from protocol import claim_admission as budget
from protocol.deploy_protocol import Block, Ledger, digest


class BudgetPreviewTests(unittest.TestCase):
    def setUp(self):
        # Reuse the signed synthetic claims and two-connection fixture.
        self.op = claims.ClaimTests()
        self.addCleanup(self.op.doCleanups)
        self.op.setUp()
        self.target = self.op.target("site")
        self.intent = self.op.wanted(self.target, "delivery")

    def cost(self, **options):
        return self.op.cost(self.target, self.intent, **options)

    def preview(self, cost, now=150):
        return budget.preview_budget(self.op.db.db, self.target, self.intent, cost, now)

    def register(self, cost, now=150):
        approved = digest([self.target, self.intent, cost])
        with self.op.db.write():
            return budget.register_budget(self.op.db.db, self.target, self.intent, cost, now,
                                          authorize=lambda t, i, c: digest([t, i, c]) == approved)

    def test_provider_and_bucket_headroom_on_a_read_only_connection(self):
        cost = self.cost(worst=4, cap=20, settled=7, release_settled=3)
        cost["policy"]["bucketCaps"] = {"example": 8, "ci": 12}
        cost["billing"].update(providerHeadroom=4, releaseSettledGross={"example": 3, "ci": 2})
        target = dict(costScopeRef=self.target["costScopeRef"], environment="ci")
        with closing(Ledger(self.op.path, read_only=True)) as reader:
            view = budget.preview_budget(reader.db, target, self.intent, cost, 150)
            self.assertTrue(reader.db.in_transaction)
            self.assertEqual(reader.db.total_changes, 0)
        self.assertEqual((view["providerRemainingMicros"], view["accountRemainingMicros"],
                          view["releaseRemainingMicros"], view["bucketRemainingMicros"]), (4, 13, 15, 10))
        self.assertEqual((view["remainingMicros"], view["eligible"], view["authorizesMutation"]), (4, True, False))
        cost["billing"]["providerHeadroom"] = 3
        self.assertFalse(self.preview(cost)["eligible"])
        with self.assertRaisesRegex(Block, "BUDGET_EXHAUSTED"):
            self.op.claim(self.target, self.intent, cost=cost)
        self.assertIsNone(self.op.db.lookup(request_id(self.intent)))

    def test_claim_rechecks_after_another_connection_consumes_the_budget(self):
        other = self.op.target("other")
        request = self.op.wanted(other, "previous")
        cost = self.cost(worst=7)
        self.assertTrue(self.preview(cost)["eligible"])
        with closing(Ledger(self.op.path)) as writer:
            self.op.claim(other, request, engine=writer, cost=self.op.cost(other, request, worst=4))
        with self.assertRaisesRegex(Block, "BUDGET_EXHAUSTED"):
            self.op.claim(self.target, self.intent, cost=cost)
        view = self.preview(cost)
        self.assertEqual((view["remainingMicros"], view["eligible"]), (6, False))
        self.assertEqual((view["accountReservedMicros"], view["releaseReservedMicros"],
                          view["bucketReservedMicros"]), (4, 4, 4))
        self.assertIsNone(self.op.db.lookup(request_id(self.intent)))

    def test_only_explicit_registration_persists_a_rejected_cap_cut(self):
        other = self.op.target("other")
        request = self.op.wanted(other, "previous")
        self.op.claim(other, request, cost=self.op.cost(other, request, cap=12, worst=4))
        before = digest(self.intent)
        original = self.cost(cap=12, worst=2)
        lower = self.cost(cap=3, worst=2, revision=2)
        changes = self.op.db.db.total_changes
        view = self.preview(lower)
        self.assertEqual((view["remainingMicros"], view["eligible"]), (-1, False))
        with self.assertRaisesRegex(Block, "BUDGET_EXHAUSTED"):
            self.op.claim(self.target, self.intent, cost=lower)
        self.assertEqual(self.op.db.db.total_changes, changes)
        self.assertTrue(self.preview(original)["eligible"])

        self.assertEqual(self.register(lower), view)
        self.op.reopen()
        with self.assertRaisesRegex(Block, "ACCOUNT_POLICY_OR_BILLING_REGRESSED"):
            self.op.claim(self.target, self.intent, cost=original)
        with self.assertRaisesRegex(Block, "ACCOUNT_POLICY_OR_BILLING_REGRESSED"):
            self.register(self.cost(cap=12, worst=2, revision=2))
        self.assertIsNone(self.op.db.lookup(request_id(self.intent)))
        self.assertEqual(self.op.db.reservation(other, request_id(request))["reservedMicros"], 4)
        higher = self.cost(cap=6, worst=2, revision=3)
        self.assertTrue(self.register(higher)["eligible"])
        self.assertEqual(digest(self.intent), before)
        self.assertEqual(self.op.claim(self.target, self.intent, cost=higher)["disposition"], "first-claim")

    def test_unapproved_stale_and_unknown_snapshots_never_advance_revision(self):
        original = self.cost()
        self.register(original)
        changed = self.cost(cap=1, revision=2)
        db = self.op.db.db
        changes = db.total_changes
        with self.assertRaisesRegex(Block, "ADMISSION_TRANSACTION_REQUIRED"):
            budget.register_budget(db, self.target, self.intent, changed, 150, authorize=lambda *_: True)
        with self.assertRaisesRegex(Block, "BUDGET_APPROVAL_REQUIRED"), self.op.db.write():
            budget.register_budget(db, self.target, self.intent, changed, 150, authorize=lambda *_: False)
        for field, value in (("at", 129), ("unknownUnbounded", True), ("trusted", False), ("reconciled", False)):
            bad = deepcopy(changed)
            bad["billing"][field] = value
            for check in (self.preview, self.register):
                with self.subTest(field=field, check=check.__name__), self.assertRaisesRegex(Block, "BILLING_UNKNOWN"):
                    check(bad)
                self.assertFalse(db.in_transaction)
        self.assertEqual(db.total_changes, changes)
        self.assertTrue(self.preview(original)["eligible"])

    def test_new_cycle_keeps_unresolved_reservations_and_release_policy(self):
        cost = self.cost(worst=4)
        self.op.claim(self.target, self.intent, cost=cost)
        self.op.observe(self.target, self.intent, "observe-only")
        self.op.reopen()
        next_cost = self.cost(worst=7, now=210, period="period-two", start=200, end=300)
        view = self.register(next_cost, now=210)
        self.assertEqual((view["accountRemainingMicros"], view["releaseRemainingMicros"]), (6, 6))
        self.assertFalse(view["eligible"])
        self.assertEqual(self.op.claim(self.target, self.intent, now=210)["disposition"], "readback-only")
        self.assertEqual(self.preview(next_cost, now=210), view)
