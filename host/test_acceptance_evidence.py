"""Independent signed synthetic producer/reader; no deployment execution adapter.

Node's standard crypto is used only in this test fixture (already installed by
public CI). The protocol module itself has no Node or external package runtime
dependency. This is not the Eval verifier or an actual provider evaluation.
"""
import copy
import hashlib
import json
import subprocess
import unittest

from protocol.acceptance_evidence import (
    inspect_independent_evidence, independent_progress, synthetic_acceptance_receipt_check,
)
from protocol.deploy_protocol import Block, Ledger, canonical, digest, manifest

SIGN = """
const fs=require('node:fs'), c=require('node:crypto');
const {message,wrongSigner}=JSON.parse(fs.readFileSync(0,'utf8'));
const enrolled=c.generateKeyPairSync('ed25519');
const signer=wrongSigner?c.generateKeyPairSync('ed25519'):enrolled;
process.stdout.write(JSON.stringify({
  publicKey:enrolled.publicKey.export({type:'spki',format:'pem'}),
  signature:c.sign(null,Buffer.from(message),signer.privateKey).toString('base64')
}));
"""
VERIFY = """
const fs=require('node:fs'), c=require('node:crypto');
const {message,signature,publicKey}=JSON.parse(fs.readFileSync(0,'utf8'));
const key=c.createPublicKey(publicKey), sig=Buffer.from(signature,'base64');
process.stdout.write(JSON.stringify(key.asymmetricKeyType==='ed25519'&&sig.length===64&&
  sig.toString('base64')===signature&&c.verify(null,Buffer.from(message),key,sig)));
"""


def node(script, data):
    result = subprocess.run(["node", "-e", script], input=canonical(data), text=True,
                            capture_output=True, check=True, timeout=10)
    return json.loads(result.stdout)


def h(label):
    return hashlib.sha256(label.encode()).hexdigest()


def fixture_artifact(mark):
    return {"repositoryId": "fixture:public", "revision": mark * 40,
            "digest": {"algorithm": "sha256", "value": h(mark)}}


class IndependentProducer:
    """Test-only independent frozen fixture; no DevOps calls or model execution."""

    def __init__(self, wanted, scenario="passing"):
        self.plan = {
            "candidate": {"revision": wanted["revision"], "tree": "c" * 40,
                          "artifactSha256": wanted["digest"]["value"]},
            "environment": "stage", "activationSha256": h("activation"),
            "slots": [{"case": "q" + str(i), "rubric": h("rubric" + str(i))} for i in range(3)],
            "minimumQualified": 2, "requestCap": 8,
        }
        self.rows = [{"case": slot["case"], "rubric": slot["rubric"], "attempt": h("attempt" + str(i)),
                      "answer": h("answer" + str(i)), "usage": h("usage" + str(i)),
                      "score": "pass" if i < 2 else "fail", "runtime": True, "flow": True}
                     for i, slot in enumerate(self.plan["slots"])]
        self.ledger = {"beforeSent": 3, "priorUnknown": 1, "afterSent": 6, "complete": True}
        if scenario == "missing-slot":
            self.rows.pop()
        elif scenario == "duplicate-slot":
            self.rows[1] = copy.deepcopy(self.rows[0])
        elif scenario == "redline":
            self.rows[0]["score"] = "blocked"
        elif scenario == "runtime":
            self.rows[0]["runtime"] = False
        elif scenario == "flow":
            self.rows[0]["flow"] = False
        elif scenario == "threshold":
            self.rows[0]["score"] = "fail"
        elif scenario == "unknown-usage":
            self.rows[0]["usage"] = None
        elif scenario == "unknown-budget":
            self.ledger["complete"] = False
        elif scenario == "exceeded-budget":
            self.ledger["priorUnknown"] = 3
        original = {"namespace": "synthetic-fixture", "issuer": {"id": "fixture-issuer", "keyId": "key-a"},
                    "plan": self.plan, "rows": self.rows, "ledger": self.ledger, "observedAt": 120}
        # Independently frozen original inputs; do not derive expected hashes
        # or key identity from the received envelope.
        self.expected = self.binding(original)
        actual = copy.deepcopy(original)
        if scenario == "wrong-candidate":
            actual["plan"]["candidate"]["revision"] = "d" * 40
        elif scenario == "wrong-plan":
            actual["plan"]["slots"][0]["rubric"] = h("different rubric")
        elif scenario == "wrong-environment":
            actual["plan"]["environment"] = "production"
        elif scenario == "wrong-activation":
            actual["plan"]["activationSha256"] = h("different activation")
        elif scenario == "changed-original":
            actual["rows"][0]["answer"] = h("changed answer")
        elif scenario == "changed-result":
            actual["rows"][0]["score"] = "fail"
        elif scenario == "changed-usage":
            actual["rows"][0]["usage"] = h("changed usage")
        elif scenario == "changed-ledger":
            actual["ledger"]["priorUnknown"] += 1
        signed = node(SIGN, {"message": canonical(actual), "wrongSigner": scenario == "wrong-signer"})
        self.public_key = signed["publicKey"]
        self.raw = canonical({"statement": actual, "signature": signed["signature"]}).encode("ascii")
        self.productions, self.verifications = 1, 0

    @staticmethod
    def binding(statement):
        plan = statement["plan"]
        return {"namespace": statement["namespace"], "issuer": statement["issuer"],
                "candidate": plan["candidate"], "environment": plan["environment"],
                "activationSha256": plan["activationSha256"], "planSha256": digest(plan),
                "rowsSha256": digest(statement["rows"]), "ledgerSha256": digest(statement["ledger"]),
                "statementSha256": digest(statement)}

    def verify(self, raw):
        """An external read-only verifier, constructed with its own trust."""
        self.verifications += 1
        record = json.loads(raw)
        statement = record["statement"]
        if not node(VERIFY, {"message": canonical(statement), "signature": record["signature"],
                             "publicKey": self.public_key}):
            raise ValueError("untrusted signature")
        binding = self.binding(statement)
        if binding != self.expected:
            raise ValueError("independent evidence mismatch")
        plan, rows, ledger = statement["plan"], statement["rows"], statement["ledger"]
        slots = [(s["case"], s["rubric"]) for s in plan["slots"]]
        if [(r["case"], r["rubric"]) for r in rows] != slots:
            raise ValueError("slot binding")
        if len({r["attempt"] for r in rows}) != len(rows):
            raise ValueError("duplicate attempt")
        counts = {
            "total": len(slots), "sent": len(rows), "originals": sum(r["answer"] is not None for r in rows),
            "qualified": sum(r["score"] == "pass" for r in rows), "unknown": 0,
            "redline": sum(r["score"] == "blocked" for r in rows),
            "unscored": sum(r["score"] is None for r in rows),
            "runtimeFaults": sum(not r["runtime"] for r in rows),
            "flowFaults": sum(not r["flow"] for r in rows),
            "usageUnknown": sum(r["usage"] is None for r in rows),
        }
        policy = (counts["qualified"] >= plan["minimumQualified"]
                  and not any(counts[k] for k in ("unknown", "redline", "unscored", "runtimeFaults",
                                                  "flowFaults", "usageUnknown"))
                  and ledger["complete"] and ledger["afterSent"] == ledger["beforeSent"] + len(rows)
                  and ledger["afterSent"] + ledger["priorUnknown"] <= plan["requestCap"])
        return {"schema": "deploy-evidence-verification@1", "binding": binding,
                "observedAt": statement["observedAt"], "signatureVerified": True, "bindingsVerified": True,
                "policySatisfied": policy, "providerExecution": "unverified", "releaseEligible": False,
                "counts": counts}


class AcceptanceEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.target = {"schema": "deploy-target@1", "target": "sample", "environment": "stage",
                       "repositoryId": "fixture:public", "authorityRef": "authorized", "adapterRef": "native",
                       "acceptanceChecks": ["capability", "evaluation"], "rollback": True}
        self.wanted = fixture_artifact("b")
        self.intent = {"target": "sample", "manifestDigest": manifest(self.target), "operation": "deploy",
                       "origin": {"issuer": "fixture-forge", "repositoryId": "fixture:ops", "eventId": "one"},
                       "artifact": self.wanted, "generation": 0, "issuedAt": 100, "expiresAt": 150}
        self.rid = digest(["native-origin@1", self.intent["origin"]])

    def registration(self, producer):
        return {"schema": "deploy-independent-evidence-trust@1", "requestId": self.rid,
                "manifestDigest": self.intent["manifestDigest"], "artifact": self.wanted,
                "binding": copy.deepcopy(producer.expected),
                "envelopeSha256": hashlib.sha256(producer.raw).hexdigest(), "validFrom": 110, "validUntil": 200}

    def inspect(self, producer, **kwargs):
        inputs = {"envelope": producer.raw, "registration": self.registration(producer),
                  "verify": producer.verify, "now": 130}
        return inspect_independent_evidence(**{**inputs, **kwargs})

    def step(self, name, age):
        return {"name": name, "requestId": self.rid, "manifestDigest": self.intent["manifestDigest"],
                "artifact": self.wanted, "maximumAgeSeconds": age}

    def observation(self, at):
        return {"requestId": self.rid, "manifestDigest": self.intent["manifestDigest"], "artifact": self.wanted,
                "receiptSha256": h("independent-capability-" + str(at)), "observedAt": at, "outcome": "pass"}

    def test_independent_signed_fixture_no_runtime_adapter_and_no_release_at_existing_boundary(self):
        external = IndependentProducer(self.wanted)
        initial = external.raw
        inspection = self.inspect(external)
        summary = inspection.summary()
        self.assertEqual((summary["signatureVerified"], summary["policySatisfied"],
                          summary["providerExecution"], summary["releaseEligible"]),
                         (True, True, "unverified", False))
        self.assertEqual((summary["counts"]["total"], summary["counts"]["qualified"]), (3, 2))
        # Even a success/exit-zero projection cannot settle the existing
        # deployment's acceptance phase using this new evidence source.
        ledger = Ledger(":memory:")
        self.addCleanup(ledger.close)
        ledger.enroll_fixture(self.target, fixture_artifact("a"), verified_baseline=True)
        first = ledger.claim(self.target, self.intent, now=120, authority_check=lambda *_: True)
        self.assertEqual(first["disposition"], "first-claim")
        for phase, outcome in (("installed", "install-observed"), ("switched", "active-observed")):
            row = dict(receiptId=phase, requestId=self.rid, manifestDigest=self.intent["manifestDigest"],
                       artifact=self.wanted, phase=phase, outcome=outcome, checks={})
            ledger.observe(self.target, row, receipt_check=lambda *_: True)
        accepted = dict(row, receiptId="acceptance", phase="accepted", outcome="checks-passed",
                        checks={"capability": "pass", "evaluation": "pass"})
        with self.assertRaisesRegex(Block, "TRUSTED_OBSERVATION_REQUIRED"):
            ledger.observe(self.target, accepted, receipt_check=synthetic_acceptance_receipt_check)
        self.assertEqual(ledger.lookup(self.rid)["phase"], "switched")
        # Lost acknowledgement is readback-only, not a second fixture dispatch.
        repeated = ledger.claim(self.target, self.intent, now=170, authority_check=lambda *_: True)
        self.assertEqual(repeated["disposition"], "readback-only")
        self.assertEqual((external.productions, external.verifications, external.raw), (1, 1, initial))

    def test_independent_binding_and_wrong_signer_reject_even_with_registered_transport(self):
        for scenario in ("wrong-signer", "wrong-candidate", "wrong-plan", "wrong-environment",
                         "wrong-activation", "changed-original", "changed-result", "changed-usage",
                         "changed-ledger", "missing-slot", "duplicate-slot"):
            with self.subTest(scenario=scenario), self.assertRaisesRegex(Block, "EVIDENCE_VERIFICATION_UNCONFIRMED"):
                self.inspect(IndependentProducer(self.wanted, scenario))

    def test_valid_signature_with_policy_faults_is_not_eligible(self):
        for scenario in ("redline", "runtime", "flow", "threshold", "unknown-usage",
                         "unknown-budget", "exceeded-budget"):
            with self.subTest(scenario=scenario):
                producer = IndependentProducer(self.wanted, scenario)
                summary = self.inspect(producer).summary()
                self.assertTrue(summary["signatureVerified"])
                self.assertFalse(summary["policySatisfied"])
                self.assertFalse(summary["releaseEligible"])

    def test_expired_capability_refreshes_only_own_readback_preserving_original_eval(self):
        producer = IndependentProducer(self.wanted)
        inspection = self.inspect(producer)
        steps = [self.step("capability", 10), self.step("evaluation", None)]
        # Independently observed current selected candidate, environment,
        # activation and frozen plan, not reconstructed from the receipt.
        current = {"candidate": copy.deepcopy(producer.plan["candidate"]),
                   "environment": producer.plan["environment"],
                   "activationSha256": producer.plan["activationSha256"],
                   "planSha256": digest(producer.plan)}
        before = {"capability": self.observation(115)}
        stale = independent_progress(inspection, steps, before, now=130, evaluation_step="evaluation",
                                     current_binding=current)
        self.assertEqual([s["state"] for s in stale["progress"]["steps"]], ["stale", "pass"])
        self.assertEqual(stale["progress"]["nextReadback"]["name"], "capability")
        refreshed = independent_progress(inspection, steps, {"capability": self.observation(129)},
                                         now=130, evaluation_step="evaluation", current_binding=current)
        self.assertTrue(refreshed["progress"]["allCurrentAndPassing"])
        self.assertFalse(refreshed["progress"]["authorizesMutation"])
        self.assertFalse(refreshed["releaseEligible"])
        self.assertEqual(refreshed["evidence"], stale["evidence"])
        self.assertEqual(refreshed["progress"]["steps"][1], stale["progress"]["steps"][1])
        self.assertEqual((producer.productions, producer.verifications, before["capability"]["observedAt"]),
                         (1, 1, 115))
        with self.assertRaisesRegex(Block, "EVIDENCE_PROGRESS_BINDING_CHANGED"):
            independent_progress(inspection, steps, {**before, "evaluation": self.observation(129)},
                                 now=130, evaluation_step="evaluation", current_binding=current)
        with self.assertRaisesRegex(Block, "EVIDENCE_STALE"):
            independent_progress(inspection, steps, before, now=201, evaluation_step="evaluation",
                                 current_binding=current)
        for change in ({"candidate": {**current["candidate"], "artifactSha256": h("other artifact")}},
                       {"environment": "production"}, {"activationSha256": h("different activation")},
                       {"planSha256": h("different frozen plan")}):
            with self.subTest(change=change), self.assertRaisesRegex(Block, "EVIDENCE_CURRENT_BINDING_CHANGED"):
                independent_progress(inspection, steps, before, now=130, evaluation_step="evaluation",
                                     current_binding={**current, **change})

    def test_fail_closed_before_or_after_verifier_and_no_report_self_admission(self):
        producer = IndependentProducer(self.wanted)
        with self.assertRaisesRegex(Block, "EVIDENCE_BYTES_CHANGED"):
            self.inspect(producer, envelope=producer.raw + b"\n")
        with self.assertRaisesRegex(Block, "EVIDENCE_STALE"):
            self.inspect(producer, now=201)
        self.assertEqual(producer.verifications, 0)
        with self.assertRaisesRegex(Block, "EVIDENCE_VERIFICATION_UNCONFIRMED"):
            self.inspect(producer, verify=lambda _: 0)  # CLI success is not a verifier report.
        report = producer.verify(producer.raw)
        for patch in ({"binding": {**report["binding"], "namespace": "operator-capture"}},
                      {"releaseEligible": True}, {"providerExecution": "verified"}, {"signatureVerified": False},
                      {"bindingsVerified": False}, {"counts": {**report["counts"], "redline": 1}}):
            with self.subTest(patch=patch), self.assertRaises(Block):
                self.inspect(producer, verify=lambda _: {**report, **patch})
        for field, value in (("statementSha256", h("other receipt")), ("planSha256", h("other plan")),
                             ("ledgerSha256", h("other ledger")), ("rowsSha256", h("other original"))):
            registration = self.registration(producer)
            registration["binding"][field] = value
            with self.subTest(field=field), self.assertRaises(Block):
                self.inspect(producer, registration=registration)


if __name__ == "__main__":
    unittest.main()
