"""Read-only, synthetic independent acceptance seam. No runner, keys, CLI or network.

The installed coordinator supplies both registration and a reviewed verifier
closure with independently acquired trust. Never select that verifier or its
expected digests from receipt data. No real issuer is admitted by this slice.
"""
from dataclasses import dataclass
import hashlib
import json

from .deploy_protocol import Block, KEY, REV, SHA, artifact, canonical, digest, matches, need, shape
from .readback_progress import delivery_progress

_REGISTRATION = {
    "schema", "requestId", "manifestDigest", "artifact", "binding",
    "envelopeSha256", "validFrom", "validUntil",
}
_BINDING = {
    "namespace", "issuer", "candidate", "environment", "activationSha256",
    "planSha256", "rowsSha256", "ledgerSha256", "statementSha256",
}
_REPORT = {
    "schema", "binding", "observedAt", "signatureVerified", "bindingsVerified",
    "policySatisfied", "providerExecution", "releaseEligible", "counts",
}
_COUNTS = {
    "total", "sent", "originals", "qualified", "unknown", "redline", "unscored",
    "runtimeFaults", "flowFaults", "usageUnknown",
}
_MAX_ENVELOPE_BYTES = 1_000_000


def _timestamp(value):
    return type(value) is int and 0 <= value < 2**53


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _registration(value):
    need(shape(value, _REGISTRATION) and value["schema"] == "deploy-independent-evidence-trust@1"
         and all(matches(SHA, value[k]) for k in ("requestId", "manifestDigest", "envelopeSha256"))
         and all(_timestamp(value[k]) for k in ("validFrom", "validUntil"))
         and value["validFrom"] < value["validUntil"], "EVIDENCE_REGISTRATION_INVALID")
    artifact(value["artifact"])
    binding = value["binding"]
    need(shape(binding, _BINDING) and binding["namespace"] == "synthetic-fixture"
         and shape(binding["issuer"], {"id", "keyId"})
         and all(matches(KEY, v) for v in binding["issuer"].values())
         and matches(KEY, binding["environment"])
         and all(matches(SHA, binding[k]) for k in (
             "activationSha256", "planSha256", "rowsSha256", "ledgerSha256", "statementSha256"))
         and shape(binding["candidate"], {"revision", "tree", "artifactSha256"})
         and matches(REV, binding["candidate"]["revision"])
         and matches(REV, binding["candidate"]["tree"])
         and binding["candidate"]["revision"] == value["artifact"]["revision"]
         and binding["candidate"]["artifactSha256"] == value["artifact"]["digest"]["value"],
         "EVIDENCE_REGISTRATION_INVALID")
    # Snapshot before calling any external verification code.
    return json.loads(canonical(value))


def registered_evidence_reader(provider_ref, registration_sha256, *, read, verify):
    """Bind Delivery.evidence_reader to one independently retained registration.

    Restore the original pin and verifier from protected installation state,
    never from read(). The source supplies data only, including after restart.
    """
    need(matches(KEY, provider_ref) and matches(SHA, registration_sha256)
         and callable(read) and callable(verify), "EVIDENCE_SOURCE_INVALID")

    def reader(ref):
        need(ref == provider_ref, "EVIDENCE_SOURCE_CHANGED")
        raw, registration = read()
        registered = _registration(registration)
        need(digest(registered) == registration_sha256, "EVIDENCE_REGISTRATION_CHANGED")
        return raw, registered, verify

    return reader


@dataclass(frozen=True)
class EvidenceInspection:
    """Immutable diagnostic projection, never a release or dispatch authority."""

    registration_json: str
    counts_json: str
    observed_at: int
    policy_satisfied: bool

    def summary(self):
        expected = json.loads(self.registration_json)
        return {
            "schema": "deploy-independent-evidence-inspection@1",
            "namespace": "synthetic-fixture",
            "receiptSha256": expected["envelopeSha256"],
            "statementSha256": expected["binding"]["statementSha256"],
            "ledgerSha256": expected["binding"]["ledgerSha256"],
            "planSha256": expected["binding"]["planSha256"],
            "observedAt": self.observed_at,
            "counts": json.loads(self.counts_json),
            "signatureVerified": True, "bindingsVerified": True,
            "policySatisfied": self.policy_satisfied,
            "providerExecution": "unverified", "releaseEligible": False,
        }


def inspect_independent_evidence(envelope, registration, *, verify, now):
    """Verify opaque bytes outside the deployment write transaction.

    verify(bytes) is an installed read-only verifier closure, not an execution
    adapter. It must validate signature, independently enrolled key, frozen
    plan and original per-slot/ledger/usage evidence and policy. Its typed
    projection must be derived from the exact verified statement, not a CLI
    exit code, user JSON, or expected fields simply copied into its output.
    """
    expected = _registration(registration)
    need(_timestamp(now) and expected["validFrom"] <= now <= expected["validUntil"],
         "EVIDENCE_STALE")
    need(type(envelope) is bytes and 0 < len(envelope) <= _MAX_ENVELOPE_BYTES
         and _sha(envelope) == expected["envelopeSha256"], "EVIDENCE_BYTES_CHANGED")
    need(callable(verify), "EVIDENCE_VERIFIER_REQUIRED")
    try:
        report = verify(envelope)
    except Exception:
        # Never return upstream error text or private input.
        raise Block("EVIDENCE_VERIFICATION_UNCONFIRMED") from None
    need(shape(report, _REPORT) and report["schema"] == "deploy-evidence-verification@1"
         and report["binding"] == expected["binding"]
         and report["signatureVerified"] is True and report["bindingsVerified"] is True
         and _timestamp(report["observedAt"])
         and expected["validFrom"] <= report["observedAt"] <= now
         and type(report["policySatisfied"]) is bool
         and report["providerExecution"] == "unverified" and report["releaseEligible"] is False,
         "EVIDENCE_VERIFICATION_UNCONFIRMED")
    counts = report["counts"]
    need(shape(counts, _COUNTS) and type(counts["total"]) is int and counts["total"] > 0
         and all(_timestamp(v) and v <= counts["total"] for v in counts.values())
         and counts["qualified"] <= counts["originals"] <= counts["sent"] <= counts["total"],
         "EVIDENCE_COUNTS_INVALID")
    # The verifier owns policy evaluation. A contradictory supposedly passing
    # projection must still fail closed; do not reproduce its rubric or cap.
    need(not report["policySatisfied"] or (
         counts["sent"] == counts["originals"] == counts["total"]
         and all(counts[k] == 0 for k in ("unknown", "redline", "unscored",
                                        "runtimeFaults", "flowFaults", "usageUnknown"))),
         "EVIDENCE_COUNTS_INVALID")
    return EvidenceInspection(canonical(expected), canonical(counts), report["observedAt"],
                              report["policySatisfied"])


def independent_progress(inspection, registered_steps, readbacks, *, now, evaluation_step, current_binding):
    """Reuse immutable evaluation evidence when only a different phase expires.

    The operator supplies independently verified other readbacks. The
    evaluation display row is derived here: no caller-provided replacement,
    no freshness based on time of rendering, and no dispatch or writes.
    current_binding comes from the independently observed selected candidate,
    environment, activation and frozen plan, never from the old receipt.
    """
    need(type(inspection) is EvidenceInspection and type(readbacks) is dict
         and type(registered_steps) is list and matches(KEY, evaluation_step)
         and _timestamp(inspection.observed_at) and type(inspection.policy_satisfied) is bool,
         "EVIDENCE_PROGRESS_INVALID")
    expected = _registration(json.loads(inspection.registration_json))
    current_keys = {"candidate", "environment", "activationSha256", "planSha256"}
    need(shape(current_binding, current_keys)
         and all(current_binding[k] == expected["binding"][k] for k in current_keys),
         "EVIDENCE_CURRENT_BINDING_CHANGED")
    need(_timestamp(now) and expected["validFrom"] <= inspection.observed_at <= now <= expected["validUntil"],
         "EVIDENCE_STALE")
    steps = [s for s in registered_steps if type(s) is dict and s.get("name") == evaluation_step]
    keys = ("requestId", "manifestDigest", "artifact")
    need(len(steps) == 1 and evaluation_step not in readbacks
         and steps[0].get("maximumAgeSeconds", 0) is None
         and all(steps[0].get(k) == expected[k] for k in keys), "EVIDENCE_PROGRESS_BINDING_CHANGED")
    evaluation = {k: expected[k] for k in keys}
    evaluation.update(receiptSha256=expected["envelopeSha256"], observedAt=inspection.observed_at,
                      outcome="pass" if inspection.policy_satisfied else "fail")
    progress = delivery_progress(registered_steps, {**readbacks, evaluation_step: evaluation}, now=now)
    return {"schema": "deploy-independent-progress@1", "progress": progress,
            "evidence": inspection.summary(), "releaseEligible": False}


def synthetic_acceptance_receipt_check(target, receipt, intent):
    """Existing Ledger.observe receipt_check seam: no synthetic release path.

    This deliberately refuses every transition. It is an acceptance-boundary
    guard for the new evidence source, not a replacement for native install,
    switch or historic receipt checks, nor proof that a live caller uses it.
    Enrolling a real issuer and wiring its independently verified observations
    into the existing protected release decision require separate review.
    """
    return False
