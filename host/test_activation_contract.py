"""A: isolated native slots, real child readback, signed synthetic intent."""
import copy
import hashlib
import json
from pathlib import Path
import secrets
import tempfile
import unittest
from unittest.mock import Mock, patch

from host.delivery import Delivery, reference, request_id, binding
from host.test_acceptance_evidence import SIGN, IndependentProducer
from demo.local_delivery import Fixture, node
from protocol.deploy_protocol import Block, Ledger, canonical, digest, manifest, need
from protocol.activation_contract import evaluate

ROOT = Path(__file__).resolve().parents[1]


class ActivationTests(unittest.TestCase):
    def setUp(self):
        owned = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(owned.cleanup)
        self.op = Fixture(Path(owned.name).resolve())
        self.addCleanup(self.op.close)

    def test_two_unseen_releases_config_restart_and_rollback(self):
        op = self.op
        engine = digest([(p, hashlib.sha256((ROOT/p).read_bytes()).hexdigest()) for p in
                         ("protocol/deploy_protocol.py", "protocol/activation_contract.py", "host/delivery.py", "host/native_slots.py")])
        before = op.checkpoint()
        a = op.candidate(11, before)
        self.assertEqual(op.settle(a)["phase"], "accepted")
        first = op.checkpoint()
        b = op.candidate(12, first)
        self.assertEqual(op.settle(b)["phase"], "accepted")
        second = op.checkpoint()
        self.assertNotEqual(first["active"], second["active"])
        self.assertNotEqual(a["plan"]["version"], b["plan"]["version"])
        c = op.candidate(13, second, old=b, configure=True)
        self.assertEqual(op.settle(c)["phase"], "accepted")
        configured = op.checkpoint()
        self.assertEqual(second["active"], configured["active"])
        self.assertNotEqual(second["activation"]["configSha256"], configured["activation"]["configSha256"])
        d = op.candidate(14, configured, old=c, restart=True)
        self.assertEqual(op.settle(d)["phase"], "accepted")
        restarted = op.checkpoint()
        for k in ("artifact", "tree", "version", "configSha256", "migrationSha256"):
            self.assertEqual(configured["activation"][k], restarted["activation"][k])
        self.assertNotEqual(configured["activation"]["instanceSha256"], restarted["activation"]["instanceSha256"])
        self.assertEqual(op.installs, 3)
        self.assertEqual(op.receiver.status(request_id(d))["releaseEligible"], False)
        # Reopen and authorized exact original package rollback after config/restart.
        op.db.close()
        op.db = Ledger(op.root / "ledger.sqlite3")
        op.receiver.ledger = op.db
        restore = op.candidate(15, restarted, old=a)
        restore["operation"] = "rollback"
        op.review_rollback(restore)
        self.assertEqual(op.settle(restore)["phase"], "accepted")
        self.assertEqual(op.checkpoint()["active"], first["active"])
        self.assertEqual(op.installs, 3)
        self.assertEqual(op.receiver.receive(reference(d), d, op)["disposition"], "readback-only")
        self.assertEqual(engine, digest([(p, hashlib.sha256((ROOT/p).read_bytes()).hexdigest()) for p in
                         ("protocol/deploy_protocol.py", "protocol/activation_contract.py", "host/delivery.py", "host/native_slots.py")]))

    def test_rollback_requires_independently_reviewed_current_and_previous(self):
        op = self.op
        a = op.candidate(81, op.checkpoint())
        op.settle(a)
        b = op.candidate(82, op.checkpoint())
        op.settle(b)
        restore = op.candidate(83, op.checkpoint(), old=a)
        restore["operation"] = "rollback"
        restore["plan"]["rollbackSha256"] = "0"*64
        with self.assertRaisesRegex(Block, "ROLLBACK_EVIDENCE_REQUIRED"):
            op.launch(restore)
        self.assertIsNone(op.db.lookup(request_id(restore)))
        op.review_rollback(restore)
        op.sign(restore)
        with patch.object(op, "verify_rollback", return_value=True):
            with self.assertRaisesRegex(Block, "ROLLBACK_EVIDENCE_REQUIRED"):
                op.receiver.receive(reference(restore), restore, op)
        self.assertEqual(op.starts, 3)
        self.assertEqual(op.settle(restore)["phase"], "accepted")
        self.assertEqual(op.starts, 4)

    def test_rollback_review_disappears_after_claim_no_switch(self):
        op = self.op
        a = op.candidate(84, op.checkpoint())
        op.settle(a)
        b = op.candidate(85, op.checkpoint())
        op.settle(b)
        before = op.checkpoint()
        restore = op.candidate(86, before, old=a)
        restore["operation"] = "rollback"
        op.review_rollback(restore)
        report = op.verify_rollback(restore, before, op.db.rollback_activation(op.target, before, restore))
        with patch.object(op, "verify_rollback", side_effect=[report, None]):
            self.assertEqual(op.launch(restore)["phase"], "observe-only")
        self.assertEqual(op.starts, 3)
        self.assertEqual(op.checkpoint(), before)
        self.assertEqual(op.receiver.receive(reference(restore), restore, op)["disposition"], "readback-only")
        self.assertEqual(op.starts, 3)

    def test_before_claim_target_generation_source_and_signature(self):
        op = self.op
        good = op.candidate(21, op.checkpoint())
        for field, value in (("target", "wrong"), ("generation", 9), ("manifestDigest", "0"*64)):
            bad = dict(good, **{field: value})
            with self.assertRaises(Block):
                op.launch(bad)
        for field in ("tree", "transportSha256", "releaseProofSha256", "expectedActivationSha256"):
            bad = copy.deepcopy(good)
            bad["plan"][field] = "0"*len(bad["plan"][field])
            with self.assertRaises(Block):
                op.launch(bad)
        bad = copy.deepcopy(good)
        bad["artifact"]["digest"]["value"] = "0"*64
        with self.assertRaises(Block):
            op.launch(bad)
        op.sign(good, wrong=True)
        with self.assertRaisesRegex(Block, "VERIFIED_AUTHORIZATION_REQUIRED"):
            op.receiver.receive(reference(good), good, op)
        with patch.object(op.receiver, "authorize", return_value=True):
            with self.assertRaisesRegex(Block, "VERIFIED_AUTHORIZATION_REQUIRED"):
                op.receiver.receive(reference(good), good, op)
        self.assertIsNone(op.db.lookup(request_id(good)))
        self.assertEqual((op.starts, op.installs), (1, 1))

    def test_technical_pass_cannot_replace_actual_activation(self):
        op = self.op
        wanted = op.candidate(31, op.checkpoint())
        op.launch(wanted)
        actual_reader = op.read_actual
        for field, value in (("generation", 0), ("environment", "other"), ("tree", "0"*40),
                             ("configSha256", "0"*64), ("artifact", op.checkpoint()["active"])):
            def wrong(q, field=field, value=value):
                report = actual_reader(q)
                report["activation"][field] = value
                return report
            op.receiver.activation_reader = wrong
            self.assertEqual(op.receiver.collect(request_id(wanted), op)["phase"], "observe-only")
            self.assertEqual(op.checkpoint()["generation"], 0)
        op.receiver.activation_reader = actual_reader
        self.assertEqual(op.receiver.collect(request_id(wanted), op)["phase"], "accepted")
        self.assertEqual(op.starts, 2)

    def test_advisory_reader_restart_cannot_accept_stale_activation(self):
        op = self.op
        settings = copy.deepcopy(op.settings)
        settings["evaluation"] = dict(mode="advisory", location="external", providerRef="fixture-eval",
                                      planSha256="a"*64, expectedTotal=30)
        wanted = op.candidate(71, op.checkpoint(), settings=settings)
        op.launch(wanted)
        def restart_during_read(_):
            op._start(wanted, 1)
            raise RuntimeError("synthetic unavailable evidence")
        reader = Mock(side_effect=restart_during_read)
        op.receiver.evidence_reader = reader
        self.assertEqual(op.receiver.collect(request_id(wanted), op)["phase"], "observe-only")
        self.assertFalse(op.checkpoint()["accepted"])
        self.assertNotEqual(digest(op.checkpoint()["activation"]), digest(op.receiver._actual(wanted)))
        reader.assert_called_once_with("fixture-eval")
        self.assertEqual(op.starts, 3)  # no new mutator or provider from the observer

    def test_technical_observation_must_bind_actual_activation(self):
        op = self.op
        wanted = op.candidate(72, op.checkpoint())
        op.launch(wanted)
        original = op.inspect
        for bad in (None, "0"*64):
            def wrong(intent, challenge):
                proof = original(intent, challenge)
                if bad is None:
                    del proof["activationSha256"]
                else:
                    proof["activationSha256"] = bad
                return proof
            with patch.object(op, "inspect", side_effect=wrong):
                self.assertEqual(op.receiver.collect(request_id(wanted), op)["phase"], "observe-only")
                self.assertEqual(op.checkpoint()["generation"], 0)
                self.assertNotEqual(op.checkpoint()["active"], wanted["artifact"])
        self.assertEqual(op.receiver.collect(request_id(wanted), op)["phase"], "accepted")
        self.assertEqual(op.starts, 2)

    def test_none_off_advisory_required_and_signed_fixture(self):
        op = self.op
        reader = Mock(side_effect=AssertionError("must not call optional producer"))
        op.receiver.evidence_reader = reader
        no_eval = op.candidate(41, op.checkpoint())
        self.assertEqual(op.settle(no_eval)["phase"], "accepted")
        self.assertEqual(op.receiver.status(request_id(no_eval))["latestObservation"]["evaluation"]["state"], "not_configured")
        off = dict(op.settings, evaluation=dict(mode="off", location="external", providerRef="fixture-eval",
                 planSha256="a"*64, expectedTotal=30))
        off_intent = op.candidate(42, op.checkpoint(), settings=off)
        self.assertEqual(op.settle(off_intent)["phase"], "accepted")
        self.assertEqual(op.receiver.status(request_id(off_intent))["latestObservation"]["evaluation"]["state"], "not_requested")
        reader.assert_not_called()
        advisory = copy.deepcopy(off)
        advisory["evaluation"]["mode"] = "advisory"
        adv_intent = op.candidate(43, op.checkpoint(), settings=advisory)
        self.assertEqual(op.settle(adv_intent)["phase"], "accepted")
        self.assertEqual(op.receiver.status(request_id(adv_intent))["latestObservation"]["evaluation"]["state"], "unknown")
        required = copy.deepcopy(off)
        required["evaluation"]["mode"] = "required"
        req_intent = op.candidate(44, op.checkpoint(), settings=required)
        self.assertEqual(op.settle(req_intent)["phase"], "observe-only")
        self.assertFalse(op.receiver.status(request_id(req_intent))["releaseEligible"])
        self.assertFalse(op.checkpoint()["accepted"])
        reader.assert_called()

    def test_first_claim_requires_fresh_predecessor_and_registered_policy(self):
        op = self.op
        wanted = op.candidate(61, op.checkpoint())
        op.sign(wanted)
        # Direct Ledger use cannot omit the independent observation supplied
        # by the trusted coordinator; the persisted checkpoint is not a probe.
        with self.assertRaisesRegex(Block, "PREDECESSOR_ACTIVATION_CHANGED"):
            op.db.claim(op.target, wanted, now=150, authority_check=op.authorize)
        actual_reader = op.read_actual
        def bool_generation(question):
            report = actual_reader(question)
            report["activation"]["generation"] = False
            return report
        op.receiver.activation_reader = bool_generation
        with self.assertRaisesRegex(Block, "PREDECESSOR_ACTIVATION_CHANGED"):
            op.launch(wanted)
        op.receiver.activation_reader = actual_reader
        bad = copy.deepcopy(wanted)
        bad["plan"]["policy"]["evaluation"]["mode"] = "required"
        with self.assertRaisesRegex(Block, "EVALUATION_POLICY_INVALID"):
            op.launch(bad)
        bad = copy.deepcopy(wanted)
        bad["plan"]["policy"]["evaluation"] = dict(mode="advisory", location="server", providerRef="other-provider",
                                                     planSha256="a"*64, expectedTotal=30)
        with self.assertRaisesRegex(Block, "EVALUATION_PROVIDER_UNREGISTERED"):
            op.launch(bad)
        self.assertIsNone(op.db.lookup(request_id(wanted)))
        self.assertEqual((op.starts, op.installs), (1, 1))

    def test_denominator_and_binding_mismatch(self):
        op = self.op
        wanted = op.candidate(51, op.checkpoint())
        op.launch(wanted)
        actual = op.read_actual(binding(wanted, secrets.token_hex(32)))["activation"]
        # Synthetic signed #33 reader: sign a valid statement bound to actual identity,
        # but deliberately only one result; independent plan requires 30.
        producer = IndependentProducer(wanted["artifact"])
        statement = json.loads(producer.raw)["statement"]
        statement["plan"].update(candidate=dict(revision=wanted["artifact"]["revision"], tree=wanted["plan"]["tree"],
                     artifactSha256=wanted["artifact"]["digest"]["value"]), environment=actual["environment"],
                     activationSha256=digest(actual))
        statement["plan"]["slots"] = statement["plan"]["slots"][:1]
        statement["plan"]["minimumQualified"] = 1
        statement["rows"] = statement["rows"][:1]
        statement["ledger"]["afterSent"] = statement["ledger"]["beforeSent"] + 1
        producer.expected = producer.binding(statement)
        signed = node(SIGN, {"message": canonical(statement), "wrongSigner": False})
        producer.public_key = signed["publicKey"]
        producer.raw = canonical(dict(statement=statement, signature=signed["signature"])).encode()
        policy = dict(op.settings, evaluation=dict(mode="required", location="local", providerRef="fixture-eval",
                      expectedTotal=30, planSha256=producer.expected["planSha256"]))
        wanted["plan"]["policy"] = policy
        reg = dict(schema="deploy-independent-evidence-trust@1", requestId=request_id(wanted),
                   manifestDigest=wanted["manifestDigest"], artifact=wanted["artifact"], binding=producer.expected,
                   envelopeSha256=hashlib.sha256(producer.raw).hexdigest(), validFrom=110, validUntil=200)
        reader = lambda _: (producer.raw, reg, producer.verify)
        self.assertEqual(evaluate(wanted, actual, now=150, source=reader)["state"], "unknown")
        policy["evaluation"]["expectedTotal"] = 1
        only_synthetic = evaluate(wanted, actual, now=150, source=reader)
        self.assertEqual(only_synthetic["state"], "unverified")
        self.assertFalse(only_synthetic["releaseEligible"])
        self.assertEqual(evaluate(wanted, dict(actual, generation=99), now=150, source=reader)["state"], "unknown")
        self.assertEqual(evaluate(wanted, actual, now=201, source=reader)["state"], "unknown")


if __name__ == "__main__":
    unittest.main()
