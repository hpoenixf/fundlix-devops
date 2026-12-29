"""Offline budget holds for work outside the receiver. Never runs a job.

The installed coordinator supplies verified projections, not user input.
Deployment continues through Ledger.claim; collection reads the original.
"""
import json

from . import activation_contract, claim_admission as budget
from .deploy_protocol import (KEY, SHA, bound_contract, canonical, digest, manifest,
                              matches, need, shape, validate_request)


def phase_bucket(environment, phase):
    """Separate release allocations in the existing environment bucket map."""
    need(phase in ("ci", "evaluate", "publish") and matches(KEY, environment), "COST_PHASE_INVALID")
    return digest(["delivery-cost-bucket@1", environment, phase])


def _binding(ledger, target, intent, phase):
    validate_request(intent, planned=True)
    need(bound_contract(target, intent) and manifest(target) == intent["manifestDigest"]
         and target["target"] == intent["target"]
         and target["repositoryId"] == intent["artifact"]["repositoryId"], "TARGET_BINDING_CHANGED")
    ledger.checkpoint(target)
    rid = digest(["native-origin@1", intent["origin"]])
    question = budget.admission_binding(target, intent, rid)
    return dict(question, phase=phase, namespace="synthetic-fixture",
                bucket=phase_bucket(target["environment"], phase),
                reservationId=digest(["delivery-phase-cost@1", rid, phase]))


def _existing(db, question):
    row = db.execute("SELECT admission FROM effect_claims WHERE request=?",
                     (question["reservationId"],)).fetchone()
    if row is None:
        return None
    need(json.loads(row[0])["binding"] == question, "ORIGINAL_INTENT_CHANGED")
    return budget.cost_view(db, question["reservationId"])


def phase_status(ledger, target, intent, phase):
    """Read-only, including after a lost response. No reader or approval call."""
    question = _binding(ledger, target, intent, phase)
    return _existing(ledger.db, question)


def reserve_phase(ledger, target, intent, phase, *, clock, read_approved):
    """One synthetic cost reservation. No execution permission or retry.

    read_approved independently checks local preflight, authority, exact
    original, phase prerequisites and current budget/billing before returning
    the binding and paid cost. Call it outside the write transaction.
    """
    target, intent = json.loads(canonical([target, intent]))
    q = _binding(ledger, target, intent, phase)
    db, key = ledger.db, q["reservationId"]
    if _existing(db, q):
        return "readback-only"
    proof = json.loads(canonical(read_approved(json.loads(canonical(q)))))
    need(shape(proof, {"binding", "cost"}) and canonical(proof["binding"]) == canonical(q),
         "PHASE_ADMISSION_UNPROVEN")
    # The approval envelope and a different issue number cannot buy another
    # attempt for the same immutable effect.
    effect = digest(["delivery-phase-effect@1", q["effectKey"], phase])
    with ledger.write():
        if _existing(db, q):
            return "readback-only"
        need(not db.execute("SELECT 1 FROM effect_claims WHERE effect_key=?", (effect,)).fetchone(),
             "EFFECT_ALREADY_CLAIMED")
        now = clock()
        need(budget.uint(now) and intent["issuedAt"] <= now < intent["expiresAt"], "INTENT_EXPIRED")
        current = ledger.checkpoint(target)
        need(not db.execute("""SELECT 1 FROM requests WHERE target=? AND id<>?
                              AND phase NOT IN ('accepted','blocked')""",
                            (target["target"], q["requestId"])).fetchone(), "ACTIVE_REQUEST_REQUIRES_READBACK")
        if phase == "ci":
            need(not ledger.authorization(q["requestId"]) and not ledger._is_activation(q["requestId"]),
                 "ENROLLMENT_ORIGIN_USED")
            need(current["accepted"] and current["generation"] == intent["generation"]
                 and activation_contract.effect(target, intent, current["activation"])
                 and ledger.lookup(q["requestId"]) is None, "PREFLIGHT_OUTDATED")
        else:
            original = ledger.original(target, q["requestId"])
            need(canonical(original["intent"]) == canonical(intent) and original["switched"]
                 and current["generation"] == intent["generation"] + 1
                 and ledger.activation_origin(target, current["generation"]) == q["requestId"],
                 "PHASE_ACTIVATION_REQUIRED")
            if phase == "evaluate":
                need(intent["plan"]["policy"]["evaluation"]["mode"] != "off"
                     and intent["plan"]["policy"]["evaluation"]["location"] != "none"
                     and original["phase"] != "blocked", "EVALUATION_DISABLED")
            else:
                need(original["phase"] == "accepted" and current["accepted"], "PHASE_ACCEPTANCE_REQUIRED")
        # Cost projection only. Never substitute a bucket for the actual
        # environment in an intent, authorization, observation or receipt.
        scope = dict(costScopeRef=target["costScopeRef"], environment=q["bucket"])
        budget.reserve(db, scope, intent, key, proof["cost"], now)
        db.execute("INSERT INTO effect_claims VALUES (?,?,?)", (key, effect, canonical(proof)))
    return "first-reservation"


def compare_charge(job, rates, invoice, *, verify):
    """Compare one independently observed job against one original net bill."""
    job, invoice = json.loads(canonical([job, invoice]))
    identity = {"reservationId", "workflow", "run", "attempt", "sku", "scope",
                "currency", "startedAt", "finishedAt"}
    need(shape(job, identity) and matches(SHA, job["reservationId"])
         and all(matches(KEY, job[k]) for k in ("workflow", "run", "sku", "scope", "currency"))
         and all(budget.uint(job[k]) for k in ("attempt", "startedAt", "finishedAt"))
         and job["attempt"] > 0 and job["finishedAt"] >= job["startedAt"], "JOB_USAGE_INVALID")
    estimate = budget.estimate_job(job["finishedAt"] - job["startedAt"], job["sku"], True, rates)
    if invoice is None:
        return dict(estimateMicros=estimate, grossMicros=None, netMicros=None)
    need(shape(invoice, identity | {"billingId", "billingPeriod", "grossMicros", "netMicros", "final"})
         and canonical({k: invoice[k] for k in identity}) == canonical(job)
         and all(matches(KEY, invoice[k]) for k in ("billingId", "billingPeriod"))
         and budget.uint(invoice["grossMicros"]) and budget.uint(invoice["netMicros"])
         and invoice["netMicros"] <= invoice["grossMicros"] and invoice["final"] is True
         and verify(json.loads(canonical(invoice))) is True, "BILLING_SETTLEMENT_UNPROVEN")
    return dict(estimateMicros=estimate, grossMicros=invoice["grossMicros"], netMicros=invoice["netMicros"])


def settle_phase(ledger, target, intent, phase, *, job, invoice, verify_terminal_bill):
    """Require independent final outcome AND bill verification, even for zero net."""
    q = _binding(ledger, target, intent, phase)
    key = q["reservationId"]
    job, invoice = json.loads(canonical([job, invoice]))
    need(invoice is not None and type(job) is dict and job.get("reservationId") == key,
         "BILLING_SETTLEMENT_UNPROVEN")
    result = compare_charge(job, {}, invoice, verify=lambda bill: verify_terminal_bill(
        json.loads(canonical(q)), bill))
    # Keep the conservative gross amount in the existing admission aggregate.
    receipt = dict(schema="delivery-cost-settlement@1", namespace=q["namespace"], requestId=key,
                   scope=job["scope"], billingId=invoice["billingId"], billingPeriod=invoice["billingPeriod"],
                   currency=job["currency"], billedMicros=result["grossMicros"],
                   evidenceSha256=digest(invoice), final=True)
    with ledger.write():
        need(_existing(ledger.db, q) is not None, "PHASE_RESERVATION_REQUIRED")
        return budget.settle_cost(ledger.db, key, receipt)
