"""Independent operations on the same synthetic target as a real local activation."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
import hashlib
from pathlib import Path
import tempfile
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from demo.local_delivery import Fixture, SyntheticAuthority, synthetic_admission
from host.delivery import Delivery, reference, request_id
from host.test_acceptance_evidence import IndependentProducer
from protocol.deploy_protocol import Block, Ledger, digest
from protocol.phase_budget import reserve_phase


class ProductTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        init = SyntheticAuthority.__init__

        def enroll(op, kind):
            init(op, kind)
            op.target["operations"].extend(["publish-release", "evaluate"])

        with patch.object(SyntheticAuthority, "__init__", enroll):
            op = self.op = Fixture(Path(folder).resolve())
        self.addCleanup(op.close)
        self.target, self.db, self.receiver = op.target, op.db, op.receiver
        self.i = op.candidate(51, None)
        self.i["operation"] = "publish-release"
        self.i["plan"]["requirements"] = {}
        self.rid = request_id(self.i)
        self.adapter = SimpleNamespace(ref=self.target["adapterRef"], verify=Mock(return_value=True),
                                       publish_release=Mock(), read=Mock(return_value=None))
        self.receiver.product_evidence_reader = Mock(side_effect=AssertionError)

    def submit(self, intent=None):
        i = intent or self.i
        self.op.sign(i)
        return self.receiver.receive(reference(i), i, self.adapter)

    def receipt(self, **changes):
        return dict(dict(reference=reference(self.i), operation=self.i["operation"],
                         namespace="synthetic-fixture", result="complete", observedAt=151,
                         evidenceSha256=digest("original observation")), **changes)

    def test_lost_reply_reopen_conflicts_and_original_only(self):
        before = self.op.checkpoint()
        self.adapter.publish_release.side_effect = TimeoutError
        self.assertEqual(self.submit()["phase"], "observe-only")
        self.adapter.read.assert_not_called()
        changed = deepcopy(self.i)
        changed["plan"]["version"] = "unapproved"
        with self.assertRaises(Block):
            self.submit(changed)
        with self.assertRaisesRegex(Block, "ACTIVE_REQUEST_REQUIRES_READBACK"):
            self.op.launch(self.op.candidate(53, before))
        with closing(Ledger(self.op.root / "ledger.sqlite3")) as db:
            unexpected = Mock(side_effect=AssertionError)
            receiver = Delivery(db, self.target, unexpected, clock=lambda: 220, admission_reader=unexpected)
            self.assertEqual(receiver.receive(reference(self.i), self.i, self.adapter)["phase"], "observe-only")
            for bad in (dict(operation="evaluate"), dict(observedAt=149), dict(observedAt=221),
                        dict(reference=reference(changed)), dict(namespace="live"), dict(result="pass")):
                self.adapter.read.return_value = self.receipt(**bad)
                with self.assertRaisesRegex(Block, "PRODUCT_RECEIPT_UNPROVEN"):
                    receiver.collect(self.rid, self.adapter)
                self.assertEqual(receiver.status(self.rid)["phase"], "observe-only")
            self.adapter.read.return_value = self.receipt()
            result = receiver.collect(self.rid, self.adapter)
            self.assertEqual([r["event"]["phase"] for r in result["phaseOutbox"]], ["claimed", "accepted"])
            self.adapter.read = unexpected
            self.assertEqual(receiver.collect(self.rid, self.adapter), result)
            unexpected.assert_not_called()
        self.assertEqual(self.op.checkpoint(), before)
        self.adapter.publish_release.assert_called_once()

    def test_failed_effect_is_terminal_and_another_issue_cannot_repeat(self):
        self.adapter.read.return_value = self.receipt(result="failed", observedAt=150)
        self.assertEqual(self.submit()["phase"], "blocked")
        other = deepcopy(self.i)
        other["origin"]["eventId"] = "99"
        other["plan"]["policy"]["budgetMicros"] += 1
        with self.assertRaisesRegex(Block, "EFFECT_ALREADY_CLAIMED"):
            self.submit(other)
        self.adapter.publish_release.assert_called_once()

    def test_competing_issues_for_same_original(self):
        self.op.sign(self.i)
        barrier = Barrier(2)

        def admission(*args):
            barrier.wait(timeout=10)
            return synthetic_admission(*args)

        def run(_):
            with closing(Ledger(self.op.root / "ledger.sqlite3")) as db:
                receiver = Delivery(db, self.target, self.op.authorize, clock=lambda: 150, admission_reader=admission)
                return receiver.receive(reference(self.i), self.i, self.adapter)["phase"]

        with ThreadPoolExecutor(2) as workers:
            self.assertEqual(list(workers.map(run, range(2))), ["observe-only", "observe-only"])
        self.adapter.publish_release.assert_called_once_with(self.i, self.rid)

    def test_host_and_standalone_cannot_share_one_origin(self):
        with self.assertRaises(Block):
            self.db.claim(self.target, self.i, now=150, authority_check=self.op.authorize)
        with self.assertRaises(Block):
            reserve_phase(self.db, self.target, self.i, "publish", clock=lambda: 150,
                          read_approved=Mock(side_effect=AssertionError))
        self.adapter.read.return_value = self.receipt(observedAt=150)
        self.assertEqual(self.submit()["phase"], "accepted")
        with self.assertRaisesRegex(Block, "ORIGINAL_INTENT_CHANGED"):
            self.op.launch(self.op.candidate(51, self.op.checkpoint()))
        self.assertEqual((self.op.starts, self.op.installs), (1, 1))

    def test_reject_changed_policy_unapproved_provider_and_revocation(self):
        self.adapter.verify.return_value = False
        with self.assertRaisesRegex(Block, "PRODUCT_POLICY_UNPROVEN"):
            self.submit()
        self.adapter.verify.return_value = True
        other = deepcopy(self.i)
        other["operation"] = "evaluate"
        with self.assertRaisesRegex(Block, "EVALUATION_DISABLED"):
            self.submit(other)
        other["plan"]["policy"]["evaluation"] = dict(mode="advisory", location="local", providerRef="foreign",
                                                    planSha256=digest("plan"), expectedTotal=1)
        with self.assertRaisesRegex(Block, "EVALUATION_PROVIDER_UNREGISTERED"):
            self.submit(other)

        def revoke(*args):
            self.op.authority.clear()
            return synthetic_admission(*args)

        self.receiver.admission_reader = revoke
        with self.assertRaisesRegex(Block, "VERIFIED_AUTHORIZATION_REQUIRED"):
            self.submit()
        self.assertIsNone(self.db.lookup(self.rid))
        self.adapter.publish_release.assert_not_called()

    def test_optional_deployment_pin_checks_real_current_instance_without_launch(self):
        original = self.op.candidate(52, self.op.checkpoint())
        self.assertEqual(self.op.settle(original)["phase"], "accepted")
        before = self.op.checkpoint()
        self.i = self.op.candidate(51, None, old=original)
        self.i["operation"] = "publish-release"
        self.i["plan"]["requirements"] = dict(deploy=dict(requestId=request_id(original),
                                                           sha256=digest(before["activation"])))
        report = dict(activation=before["activation"], observedAt=1)
        reader = self.receiver.product_evidence_reader = Mock(return_value=report)
        with self.assertRaisesRegex(Block, "DEPLOY_EVIDENCE_UNPROVEN"):
            self.submit()
        report["observedAt"] = 150
        self.adapter.read.return_value = self.receipt(observedAt=150)
        self.assertEqual(self.submit()["phase"], "accepted")
        reader.assert_called_with("deploy", request_id(original))
        self.assertEqual(self.op.checkpoint(), before)
        self.assertEqual((self.op.starts, self.op.installs), (2, 2))

    def test_verified_synthetic_score_cannot_unlock_release(self):
        asset, plan = self.i["artifact"], self.i["plan"]
        scope = dict(candidate=dict(revision=asset["revision"], tree=plan["tree"],
                                    artifactSha256=asset["digest"]["value"]),
                     environment=self.target["environment"], activationSha256=digest("test instance"))
        producer = IndependentProducer(asset, plan=IndependentProducer.casebook(), scope=scope)
        reg = dict(schema="deploy-independent-evidence-trust@1", requestId=digest("earlier evaluation"),
                   manifestDigest=self.i["manifestDigest"], artifact=asset, binding=producer.expected,
                   envelopeSha256=hashlib.sha256(producer.raw).hexdigest(), validFrom=100, validUntil=180)
        plan["policy"].update(minimumPassPercent=60, evaluation=dict(mode="required", location="external",
                              planSha256=producer.expected["planSha256"], providerRef="fixture-eval", expectedTotal=3))
        with self.assertRaisesRegex(Block, "EVALUATION_POLICY_MISMATCH"):
            reference(self.i)
        plan["requirements"]["evaluate"] = dict(requestId=reg["requestId"], sha256=digest(reg))
        reader = self.receiver.product_evidence_reader = Mock(return_value=None)
        with self.assertRaisesRegex(Block, "EVALUATION_EVIDENCE_REQUIRED"):
            self.submit()
        reader.return_value = producer.raw, dict(reg, validUntil=199), producer.verify
        with self.assertRaisesRegex(Block, "EVIDENCE_REGISTRATION_CHANGED"):
            self.submit()
        reader.return_value = producer.raw, reg, producer.verify
        with self.assertRaisesRegex(Block, "INDEPENDENT_ACCEPTANCE_UNPROVEN"):
            self.submit()
        self.assertEqual((producer.productions, producer.verifications), (1, 1))
        self.assertIsNone(self.db.lookup(self.rid))
        self.adapter.publish_release.assert_not_called()
