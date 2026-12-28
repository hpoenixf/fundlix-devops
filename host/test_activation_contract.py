"""A: isolated native slots, real child readback, signed synthetic intent."""
import base64
import copy
import hashlib
import json
import os
from pathlib import Path
import secrets
import select
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from host.delivery import Delivery, reference, request_id, binding
from host.native_slots import NativeSlots
from host.test_acceptance_evidence import SIGN, VERIFY, node, IndependentProducer
from protocol.deploy_protocol import Block, Ledger, canonical, digest, manifest, need
from protocol.activation_contract import evaluate
from demo.receiver import DEFAULT_POLICY

ROOT = Path(__file__).resolve().parents[1]
KEYPAIR = """
const c=require('node:crypto');
const k=c.generateKeyPairSync('ed25519');
process.stdout.write(JSON.stringify({
  publicKey:k.publicKey.export({type:'spki',format:'pem'}),
  privateKey:k.privateKey.export({type:'pkcs8',format:'pem'})
}));
"""
SIGN_WITH = """
const c=require('node:crypto'),fs=require('node:fs');
const {message,privateKey}=JSON.parse(fs.readFileSync(0,'utf8'));
process.stdout.write(JSON.stringify(c.sign(null,Buffer.from(message),c.createPrivateKey(privateKey)).toString('base64')));
"""
CHILD = """
import hashlib,json,os,secrets,sys
from pathlib import Path
def enc(o): return json.dumps(o,sort_keys=True,separators=(',',':'))
def h(o): return hashlib.sha256(enc(o).encode()).hexdigest()
profile=json.loads(Path(sys.argv[1]).read_text())
package={p.name:p.read_text() for p in Path.cwd().iterdir()}
meta=json.loads(package['package.json'])
actual=dict(profile,artifact=dict(repositoryId=meta['repositoryId'],revision=meta['revision'],
    digest=dict(algorithm='sha256',value=h(package))),version=meta['version'],tree=meta['tree'],
    configSha256=h(json.loads(Path(sys.argv[2]).read_text())),
    migrationSha256=meta['migrationSha256'],
    instanceSha256=h([os.getpid(),secrets.token_hex(24)]))
for line in sys.stdin:
    print(enc(dict(json.loads(line),activation=actual)),flush=True)
"""


def synthetic_admission(target,intent,question,*,now=150,cost=None):
    return dict(question,schema="delivery-admission@1",namespace="synthetic-fixture",
                capacity=dict(profileRef=target["capacityRef"],evidenceSha256=digest("fixture capacity"),
                    sample=dict(at=now,target=target["target"],generation=intent["generation"],
                        activationSha256=intent["plan"]["expectedActivationSha256"],trusted=True,
                        cpuBusyPermille=100,ioBusyPermille=100,availableMemory=1000,availableDisk=1000,
                        availableInodes=1000,activeJobs=0,queueDepth=0),
                    limits=dict(maxAge=20,maxCpuBusyPermille=500,maxIOBusyPermille=500,memoryFloor=100,
                        diskFloor=100,inodeFloor=100,maxJobs=1,maxQueueDepth=0),
                    demand=dict(peakMemory=100,peakDisk=100,peakInodes=100)),
                cost=cost if cost is not None else dict(kind="no-cost",proofSha256=digest("known-zero fixture"),worstMicros=0))


class Fixture:
    """Installed synthetic adapter plus separate running-process reader.

    All package parameters chosen after engine bytes are read. Actual version,
    source and config come from child-opened bytes, not desired intent.
    """
    protocol_version = 2
    kind = "application"

    def __init__(self, root):
        self.root = root
        self.key = node(KEYPAIR, {})
        self.key_pin = hashlib.sha256(self.key["publicKey"].encode()).hexdigest()
        self.target = dict(schema="deploy-target@2", target="site-" + secrets.token_hex(8),
                           environment="sandbox", repositoryId="repo:" + secrets.token_hex(6),
                           authorityRef="operator-test", authorityKeySha256=self.key_pin, adapterRef="static-fixture", kind=self.kind,
                           capacityRef="fixture-capacity", costScopeRef=None,
                           resourceRefs=["resource-" + secrets.token_hex(8)], providerRefs=["fixture-eval"],
                           operations=["deploy", "rollback", "configure", "restart"],
                           acceptanceChecks=["health"], rollback=True)
        self.slots_root = root / "slots"
        self.slots_root.mkdir(mode=0o700)
        self.slots = NativeSlots(self.slots_root, ("package.json", "page"), lambda files: None, lambda: None)
        self.config = root / "config.json"
        self.scope = root / "scope.json"
        self.child = None
        self.starts = 0
        self.installs = 0
        self.material = {}
        self.authority = {}
        self.rollback_reviews = {}
        self.settings = dict(DEFAULT_POLICY, schema="delivery-policy@2", optionalChecks=[],
                             evaluation=dict(mode="off", location="none", providerRef=None,
                                             planSha256=None, expectedTotal=None))
        self.db = Ledger(root / "ledger.sqlite3")
        self.receiver = Delivery(self.db, self.target, self.authorize, clock=lambda: 150,
                                 activation_reader=self.read_actual, admission_reader=self.admission)
        baseline = self.candidate(0, None)
        self.install(baseline, None)
        self.slots._select(baseline["artifact"]["digest"]["value"])
        self._start(baseline, 0)
        self.sign(baseline)
        actual = self.read_actual(binding(baseline, secrets.token_hex(32)))["activation"]
        self.db.enroll_fixture(self.target, baseline["artifact"], verified_baseline=True, baseline=baseline,
                               activation=actual, baseline_authorization=self.authorize(self.target, baseline, request_id(baseline)))

    def admission(self,target,intent,question):
        return synthetic_admission(target,intent,question)

    def candidate(self, event, checkpoint, *, old=None, configure=False, restart=False, settings=None):
        if old is None:
            meta = dict(repositoryId=self.target["repositoryId"], revision=secrets.token_hex(20),
                        tree=secrets.token_hex(20), version=f"{secrets.randbelow(1000)+10}.{secrets.randbelow(1000)}.1",
                        migrationSha256=digest("no migration"))
            package = {"package.json": canonical(meta), "page": "artifact-" + secrets.token_hex(24)}
            package_digest = digest(package)
            cfg = dict(port=1024 + secrets.randbelow(64000), path="site-" + secrets.token_hex(8))
            source = dict(reviewSha256=digest(meta), transportSha256=digest(["transport", package]),
                          releaseProofSha256=digest(["release-proof", meta["revision"]]))
            self.material[package_digest] = package
        else:
            plan = old["plan"]
            package_digest = old["artifact"]["digest"]["value"]
            meta = json.loads(self.material[package_digest]["package.json"])
            cfg = self.material_config[plan["configSha256"]]
            if configure:
                cfg = dict(cfg, port=1024 + (cfg["port"] + 47) % 64000)
                need(digest(cfg) != plan["configSha256"], "FIXTURE_CONFIG")
            source = {k: plan[k] for k in ("reviewSha256", "transportSha256", "releaseProofSha256")}
        self.material_config = getattr(self, "material_config", {})
        self.material_config[digest(cfg)] = cfg
        asset = dict(repositoryId=meta["repositoryId"], revision=meta["revision"],
                     digest=dict(algorithm="sha256", value=package_digest))
        return dict(target=self.target["target"], manifestDigest=manifest(self.target),
                    operation="configure" if configure else "restart" if restart else "deploy",
                    origin=dict(issuer="fixture", repositoryId="control:example", eventId=str(event)),
                    generation=checkpoint["generation"] if checkpoint else 0, issuedAt=100, expiresAt=200,
                    artifact=asset, plan=dict(schema="delivery-plan@2", kind=self.kind, version=meta["version"],
                        tree=meta["tree"], configSha256=digest(cfg), migrationSha256=meta["migrationSha256"],
                        rollbackSha256=digest("reviewed rollback"), expectedActivationSha256=(
                            digest(checkpoint["activation"]) if checkpoint else None),
                        policy=copy.deepcopy(settings or self.settings), **source))

    def sign(self, intent, *, wrong=False):
        key = node(KEYPAIR, {}) if wrong else self.key
        signature = node(SIGN_WITH, {"message": canonical(intent), "privateKey": key["privateKey"]})
        self.authority[request_id(intent)] = signature

    def authorize(self, target, intent, rid):
        signature = self.authority.get(rid)
        if not signature or target != self.target or not node(VERIFY, {"message": canonical(intent),
                        "signature":signature,"publicKey":self.key["publicKey"]}):
            return False
        return dict(schema="deploy-authorization@1", authorityRef=target["authorityRef"],
                    intentSha256=digest(intent), statementSha256=digest(intent),
                    signatureSha256=hashlib.sha256(base64.b64decode(signature)).hexdigest(), keySha256=self.key_pin,
                    signatureVerified=True, namespace="synthetic-fixture")

    def verify(self, intent):
        package = self.material.get(intent["artifact"]["digest"]["value"])
        if package is None:
            return False
        meta = json.loads(package["package.json"])
        p = intent["plan"]
        return (digest(package) == intent["artifact"]["digest"]["value"] and
                digest(meta) == p["reviewSha256"] and digest(["transport", package]) == p["transportSha256"]
                and all(p[k] == meta[k] for k in ("version", "tree", "migrationSha256"))
                and intent["artifact"]["revision"] == meta["revision"]
                and digest(["release-proof", meta["revision"]]) == p["releaseProofSha256"])

    def review_rollback(self, intent):
        checkpoint = self.checkpoint()
        prior = self.db.rollback_activation(self.target, checkpoint, intent)
        evidence = dict(fromActivationSha256=digest(checkpoint["activation"]),
                        toActivationSha256=digest(prior), compatible=True)
        key = digest(evidence)
        self.rollback_reviews[key] = canonical(evidence)
        intent["plan"]["rollbackSha256"] = key

    def verify_rollback(self, intent, checkpoint, prior):
        key = intent["plan"]["rollbackSha256"]
        raw = self.rollback_reviews.get(key)
        if raw is None:
            return None
        report = json.loads(raw)
        if (digest(report) != key or report["fromActivationSha256"] != digest(checkpoint["activation"]) or
                report["toActivationSha256"] != digest(prior)):
            return None
        return dict(report, rollbackSha256=key)

    def install(self, intent, checkpoint):
        need(self.verify(intent), "WRONG_PACKAGE")
        self.slots.install(self.material[intent["artifact"]["digest"]["value"]], intent["artifact"]["digest"]["value"])
        self.installs += 1

    def installed(self, intent):
        return self.verify(intent) and digest(self.slots.read_files(intent["artifact"]["digest"]["value"])) == intent["artifact"]["digest"]["value"]

    def _start(self, intent, generation):
        self.stop()
        self.config.write_text(canonical(self.material_config[intent["plan"]["configSha256"]]))
        self.scope.write_text(canonical(dict(schema="deploy-activation@1", target=self.target["target"],
                        manifestDigest=manifest(self.target), environment=self.target["environment"],
                        kind=self.kind, generation=generation)))
        self.child = subprocess.Popen([sys.executable, "-I", "-B", "-c", CHILD, str(self.scope), str(self.config)],
                        cwd=self.slots_root / self.slots.current(), text=True, stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={"LANG": "C.UTF-8"})
        self.starts += 1

    def stop(self):
        if self.child:
            self.child.stdin.close()
            try:
                self.child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait()
            self.child.stdout.close()
            self.child = None

    def activate(self, intent, checkpoint, *, reauthorize):
        self.slots.select_installed(checkpoint["active"]["digest"]["value"],
                                    intent["artifact"]["digest"]["value"], reauthorize=reauthorize)
        self._start(intent, checkpoint["generation"] + 1)

    def configure(self, intent, checkpoint, *, reauthorize):
        reauthorize()
        self._start(intent, checkpoint["generation"] + 1)

    restart = configure

    def read_actual(self, question):
        self.child.stdin.write(canonical(question) + "\n")
        self.child.stdin.flush()
        need(select.select([self.child.stdout], [], [], 2)[0], "NO_CHILD_RESPONSE")
        return json.loads(self.child.stdout.readline())

    def inspect(self, intent, challenge):
        actual = self.read_actual(binding(intent, challenge))["activation"]
        return dict(binding(intent, challenge), activationSha256=digest(actual),
                    matched=self.child.poll() is None, checks={"health": "pass"}, terminal=False)

    def checkpoint(self):
        return self.db.checkpoint(self.target)

    def launch(self, intent):
        self.sign(intent)
        return self.receiver.receive(reference(intent), intent, self)

    def settle(self, intent):
        self.launch(intent)
        return self.receiver.collect(request_id(intent), self)

    def close(self):
        self.stop()
        self.db.close()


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
