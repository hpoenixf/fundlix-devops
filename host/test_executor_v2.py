"""Exercise the installed executor's release and running-identity boundaries."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from demo.receiver import DEFAULT_POLICY, archive, bundle, identity, intent_for, target
from host.delivery import assess, request_id
from host.executor import Executor
from protocol.deploy_protocol import Block, digest


class ExecutorV2Tests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        previous, _ = bundle("a")
        files, self.review = bundle("b")
        self.archive = archive(files)
        self.before, self.after = digest(previous), digest(files)
        self.handoff = Mock()
        self.release = dict(version="2.1.0", tree="c"*40, configSha256=self.review["bindingsSha256"],
                            migrationSha256=digest("migration"), releaseProofSha256=digest("release"))
        registration = target("worker", ["health"])
        asset = identity(self.review["revision"], self.after)
        self.legacy = intent_for(registration, 2, asset, "executor", self.review, self.archive)
        self.target = dict(registration, schema="deploy-target@2", kind="executor", resourceRefs=["worker"],
                           providerRefs=[], authorityKeySha256=digest("key"), operations=["deploy"],
                           capacityRef="local", costScopeRef=None, rollback=False)
        settings = dict(DEFAULT_POLICY, schema="delivery-policy@2", optionalChecks=[],
                        evaluation=dict(mode="off", location="none", providerRef=None,
                                        planSha256=None, expectedTotal=None))
        self.intent = intent_for(self.target, 2, asset, "executor", self.review, self.archive, settings=settings)
        old = identity("a"*40, self.before)
        self.checkpoint = dict(active=old, activationId=digest("initial request"), activation=dict(artifact=old, instanceSha256=digest("first")))
        self.prior = digest(self.checkpoint["activation"])
        self.intent["plan"].update(self.release, schema="delivery-plan@2", rollbackSha256=digest("rollback"),
                                   expectedActivationSha256=self.prior)
        self.adapter = self.executor(self.release)
        self.adapter.slots.install(previous, self.before)
        self.adapter.slots._select(self.before)
        self.adapter.install(self.intent, self.checkpoint)

    def executor(self, release):
        return Executor(self.root, ("receiver.py", "rules.json"), idle=lambda: None,
                        compatible=lambda *_: True, handoff=self.handoff, running=self.running,
                        review=self.review, archive=self.archive, release=release)

    def running(self, question, timeout):
        return dict(question, runningSlot=self.before, activationId=self.checkpoint["activationId"], activationSha256=self.prior,
                    matched=True, terminal=False, checks={"health": "pass"})

    def test_disallow_partial_malformed_or_cross_version_release(self):
        for bad in ({}, dict(self.release, extra="value"), dict(self.release, version=""),
                    dict(self.release, tree="bad"), dict(self.release, configSha256=True),
                    dict(self.release, configSha256=digest("other bindings")),
                    dict(self.release, migrationSha256=""), dict(self.release, releaseProofSha256="0"*63)):
            with self.subTest(bad=bad), self.assertRaisesRegex(Block, "EXECUTOR_RELEASE_INVALID"):
                self.executor(bad)
        legacy = self.executor(None)
        self.assertNotEqual(getattr(legacy, "protocol_version", None), 2)
        self.assertEqual(self.adapter.protocol_version, 2)
        for adapter, wrong in ((legacy, self.intent), (self.adapter, self.legacy)):
            for check in (adapter.verify, adapter.installed):
                with self.assertRaisesRegex(Block, "PROTOCOL_VERSION_MISMATCH"):
                    check(wrong)
        grant = Mock(return_value=True)
        for adapter in (self.adapter, legacy):
            with self.assertRaisesRegex(Block, "ENROLLMENT_REFUSED"):
                adapter.enroll(None, self.target, self.intent, authorize_enrollment=grant, now=150)
        grant.assert_not_called()

    def test_frozen_pins_checked_before_and_after_installation(self):
        self.release["version"] = "changed"
        for check in (self.adapter.verify, self.adapter.installed):
            self.assertTrue(check(self.intent))
            for key in (*self.release, "reviewSha256"):
                value = "changed" if key == "version" else "f" * len(self.intent["plan"][key])
                bad = dict(self.intent, plan={**self.intent["plan"], key: value})
                with self.subTest(key=key, check=check), self.assertRaisesRegex(Block, "EXECUTOR_RELEASE_MISMATCH"):
                    check(bad)

    def test_changed_predecessor_never_selects_or_hands_off(self):
        for drift in ({"activationSha256": "f"*64}, {"activationId": self.prior}, {"runningSlot": self.after},
                      {"challenge": "stale"}, {"matched": 1}, {"terminal": True}, {"checks": None}):
            self.adapter.running = lambda *args: {**self.running(*args), **drift}
            with self.subTest(drift=drift), self.assertRaisesRegex(Block, "PREDECESSOR_DRIFT"):
                self.adapter.activate(self.intent, self.checkpoint, reauthorize=lambda: None)
            self.assertEqual(self.adapter.slots.current(), self.before)
        self.handoff.assert_not_called()

    def test_selection_and_old_observation_cannot_prove_the_new_process(self):
        self.adapter.activate(self.intent, self.checkpoint, reauthorize=lambda: None)
        self.handoff.assert_called_once_with(request_id(self.intent), self.after,
                                             self.intent["plan"]["policy"]["timeoutSeconds"])
        with self.assertRaisesRegex(Block, "RUNNING_IDENTITY_UNPROVEN"):
            self.adapter.inspect(self.intent, "new")
        current = digest("independent activation")
        self.adapter.running = lambda *args: dict(self.running(*args), runningSlot=self.after)
        proof = self.adapter.inspect(self.intent, "new")
        with self.assertRaisesRegex(Block, "RUNNING_ORIGIN_UNPROVEN"):
            assess(self.target, self.intent, proof, "new", activation=self.prior)
        proof["activationId"] = request_id(self.intent)
        with self.assertRaisesRegex(Block, "OBSERVATION_UNBOUND"):
            assess(self.target, self.intent, proof, "new", activation=current)
        self.adapter.running = lambda *args: dict(self.running(*args), runningSlot=self.after,
                                                  activationId=request_id(self.intent), activationSha256=current)
        proof = self.adapter.inspect(self.intent, "new")
        self.assertEqual(assess(self.target, self.intent, proof, "new", activation=current), {"health": "pass"})


class ForwardReadbackTests(unittest.TestCase):
    def test_only_the_original_accepted_second_worker_can_run_the_product_scenario(self):
        from demo.forward import ForwardFixture
        from demo.forward_products import exercise_products

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name).resolve()
        op = ForwardFixture(home)
        self.addCleanup(op.close)
        op.enroll()
        first = op.upgrade(1)
        original = op.ledger.checkpoint(op.target)["activation"]
        with self.assertRaisesRegex(Block, "SELECTED_EXECUTOR_MISMATCH"):
            exercise_products(home, op.target, original, first["requestId"])

        # A fresh approval of the same package proves the same instance, not a new start.
        repeat, adapter = op.candidate(1)
        repeat["origin"]["eventId"] += "-recheck"
        op.issuer.sign(repeat)
        self.assertEqual(op.receive(repeat, adapter)["disposition"], "first-claim")
        self.assertEqual(op.receiver.collect(request_id(repeat), adapter)["phase"], "accepted")
        self.assertEqual(op.starts, 2)
        self.assertEqual(op.ledger.checkpoint(op.target)["activation"], original)

        second = op.upgrade(2)
        running = op.ledger.checkpoint(op.target)["activation"]
        for actual, origin in ((running, first["requestId"]),
                               (dict(running, instanceSha256=digest("other instance")), second["requestId"])):
            with self.assertRaisesRegex(Block, "SELECTED_EXECUTOR_MISMATCH"):
                exercise_products(home, op.target, actual, origin)
        self.assertFalse((home / "site").exists())
