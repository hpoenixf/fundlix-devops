"""One signed product operation using the receiver ledger. Synthetic adapters only.

The installed product supplies verify (including its release policy), exactly
one method and an independent read by preassigned id. Never trust Issue text,
a dispatch return value or a progress projection as a receipt.
"""
from copy import deepcopy
import json

from host.delivery import reference
from protocol import activation_contract as contract, claim_admission as budget
from protocol.deploy_protocol import SHA, canonical, digest, manifest, matches, need, shape


def _bind(target, packet, intent):
    need(reference(intent) == packet and intent["operation"] in contract.PRODUCT_OPERATIONS
         and intent["target"] == target["target"] and manifest(target) == intent["manifestDigest"]
         and intent["artifact"]["repositoryId"] == target["repositoryId"]
         and contract.bound(target, intent), "PRODUCT_BINDING_CHANGED")


def _evidence(target, intent, read_evidence, now):
    """Use only separately enrolled readers and pins. No implicit producer."""
    plan = intent["plan"]
    pins = plan["requirements"]
    deadline = now + plan["policy"]["freshnessSeconds"]
    if not pins:
        return deadline
    need(callable(read_evidence), "PRODUCT_EVIDENCE_REQUIRED")
    if "deploy" in pins:
        pin = pins["deploy"]
        # An independent reader must observe the actual serving instance.
        report = deepcopy(read_evidence("deploy", pin["requestId"]))
        need(shape(report, {"activation", "observedAt"}) and budget.uint(report["observedAt"])
             and 0 <= now - report["observedAt"] <= plan["policy"]["freshnessSeconds"]
             and type(report["activation"]) is dict and "generation" in report["activation"]
             and digest(report["activation"]) == pin["sha256"], "DEPLOY_EVIDENCE_UNPROVEN")
        contract.activation(target, intent, report["activation"], report["activation"]["generation"])
        deadline = report["observedAt"] + plan["policy"]["freshnessSeconds"]
    if "evaluate" in pins:
        from protocol.acceptance_evidence import inspect_independent_evidence
        pin = pins["evaluate"]
        source = read_evidence("evaluate", pin["requestId"])
        need(type(source) is tuple and len(source) == 3, "EVALUATION_EVIDENCE_REQUIRED")
        raw, registration, verify = source
        registration = deepcopy(registration)
        need(digest(registration) == pin["sha256"], "EVIDENCE_REGISTRATION_CHANGED")
        proof = inspect_independent_evidence(raw, registration, verify=verify, now=now)
        binding = registration["binding"]
        evaluation = plan["policy"]["evaluation"]
        need(registration["requestId"] == pin["requestId"]
             and registration["manifestDigest"] == intent["manifestDigest"]
             and registration["artifact"] == intent["artifact"]
             and binding["candidate"]["tree"] == plan["tree"]
             and binding["environment"] == target["environment"]
             and binding["planSha256"] == evaluation["planSha256"]
             and ("deploy" not in pins or binding["activationSha256"] == pins["deploy"]["sha256"]),
             "EVALUATION_BINDING_CHANGED")
        summary = proof.summary()
        counts = summary["counts"]
        # A satisfactory synthetic score still cannot unlock a required gate.
        need(proof.policy_satisfied and counts["total"] == evaluation["expectedTotal"]
             and 100 * counts["qualified"] >= plan["policy"]["minimumPassPercent"] * counts["total"]
             and summary["releaseEligible"] is True, "INDEPENDENT_ACCEPTANCE_UNPROVEN")
        deadline = min(deadline, registration["validUntil"])
    return deadline


def _claim(ledger, target, intent, rid, authorization, admission, clock, checked_at, deadline):
    db = ledger.db
    with ledger.write():
        if ledger.lookup(rid):
            return False
        now = clock()
        need(budget.uint(now) and intent["issuedAt"] <= checked_at <= now < intent["expiresAt"]
             and now <= deadline, "INTENT_EXPIRED")
        ledger._check_ci_origin(rid, None)
        need(not ledger.authorization(rid) and not ledger._is_activation(rid), "ENROLLMENT_ORIGIN_USED")
        live = db.execute("SELECT manifest FROM targets WHERE id=?", (target["target"],)).fetchone()
        need(not live or live[0] == intent["manifestDigest"], "TARGET_BINDING_CHANGED")
        need(not db.execute("""SELECT 1 FROM requests WHERE target=?
                               AND phase NOT IN ('accepted','blocked')""", (target["target"],)).fetchone(),
             "ACTIVE_REQUEST_REQUIRES_READBACK")
        if "deploy" in intent["plan"]["requirements"]:
            pin = intent["plan"]["requirements"]["deploy"]
            original = ledger.original(target, pin["requestId"])
            current = ledger.checkpoint(target)
            need(original["intent"]["operation"] == "deploy" and original["phase"] == "accepted"
                 and current["accepted"] and digest(current["activation"]) == pin["sha256"]
                 and ledger.activation_origin(target, current["generation"]) == pin["requestId"],
                 "DEPLOY_EVIDENCE_UNPROVEN")
        # A product with no host enrollment starts with an empty ledger.
        budget.init_schema(db)
        budget.first_claim(db, target, intent, rid, admission, now)
        admission = dict(admission, claimedAt=now)
        db.execute("INSERT INTO requests VALUES (?,?,?,'observe-only',0,0,'unconfirmed')",
                   (rid, canonical(intent), target["target"]))
        db.execute("INSERT INTO intake_authorizations VALUES (?,?)", (rid, authorization))
        budget.phase_event(db, target, rid, "claimed",
                           dict(intentSha256=digest(intent), admissionSha256=digest(admission),
                                authorizationSha256=digest(json.loads(authorization))))
    return True


def status(ledger, target, packet):
    """Immutable original readback. No signer, producer or live host required."""
    need(shape(packet, {"schema", "requestId", "intentSha256"}) and matches(SHA, packet["requestId"]),
         "REFERENCE_INVALID")
    rid = packet["requestId"]
    row = ledger.original(target, rid)
    intent = row["intent"]
    _bind(target, packet, intent)
    receipt = None
    if row["phase"] in ("accepted", "blocked"):
        record = ledger.db.execute("SELECT row FROM receipts WHERE id=?", ("product/" + rid,)).fetchone()
        need(record is not None, "PRODUCT_RECEIPT_REQUIRED")
        receipt = json.loads(record[0])
        need(receipt["reference"] == packet and receipt["operation"] == intent["operation"]
             and receipt["result"] == row["outcome"], "PRODUCT_RECEIPT_UNPROVEN")
    return dict(schema="product-status@1", requestId=rid, intentSha256=packet["intentSha256"],
                kind="application", operation=intent["operation"], phase=row["phase"], receipt=receipt,
                selectionState="independent", policySha256=digest(intent["plan"]["policy"]),
                measuredStages={}, measuredTotal=None,
                artifactSha256=intent["artifact"]["digest"]["value"], version=intent["plan"]["version"],
                costReservation=ledger.reservation(target, rid), phaseOutbox=ledger.outbox(target, rid),
                authorizesMutation=False, releaseEligible=False, providerExecution="unverified")


def collect(ledger, target, packet, *, adapter, clock):
    """Reconcile only this original operation after a crash or lost acknowledgment."""
    target, packet = deepcopy((target, packet))
    prior = status(ledger, target, packet)
    if prior["phase"] != "observe-only":
        return prior
    rid = packet["requestId"]
    intent = ledger.original(target, rid)["intent"]
    need(getattr(adapter, "ref", None) == target["adapterRef"] and callable(getattr(adapter, "read", None)),
         "ADAPTER_MISMATCH")
    try:
        receipt = deepcopy(adapter.read(rid))
    except OSError:
        return prior
    if receipt is None:
        return prior
    need(shape(receipt, {"reference", "operation", "namespace", "result", "observedAt", "evidenceSha256"})
         and receipt["namespace"] == "synthetic-fixture" and receipt["reference"] == packet
         and receipt["operation"] == intent["operation"] and receipt["result"] in ("complete", "failed")
         and matches(SHA, receipt["evidenceSha256"]) and budget.uint(receipt["observedAt"])
         and ledger.admission(target, rid)["claimedAt"] <= receipt["observedAt"] <= clock(), "PRODUCT_RECEIPT_UNPROVEN")
    phase = "accepted" if receipt["result"] == "complete" else "blocked"
    with ledger.write():
        if ledger.lookup(rid)["phase"] == "observe-only":
            ledger.db.execute("INSERT INTO receipts VALUES (?,?)", ("product/" + rid, canonical(receipt)))
            ledger.db.execute("UPDATE requests SET phase=?,outcome=? WHERE id=?",
                              (phase, receipt["result"], rid))
            budget.settle_resources(ledger.db, rid)
            budget.phase_event(ledger.db, target, rid, phase, receipt)
    return status(ledger, target, packet)


def submit(ledger, target, packet, intent, *, authorize, admission_reader, adapter, clock, read_evidence=None):
    """One approved operation. A duplicate reads durable state without invoking any adapter."""
    target, packet, intent = deepcopy((target, packet, intent))
    _bind(target, packet, intent)
    rid = packet["requestId"]
    if ledger.lookup(rid):
        return status(ledger, target, packet)
    checked_at = clock()
    need(budget.uint(checked_at) and intent["issuedAt"] <= checked_at < intent["expiresAt"], "INTENT_EXPIRED")

    def verify_authority():
        report = authorize(deepcopy(target), deepcopy(intent), rid)
        return contract.authority(target, intent, report)

    authorization = verify_authority()
    method = "evaluate" if intent["operation"] == "evaluate" else "publish_release"
    dispatch = getattr(adapter, method, None)
    need(getattr(adapter, "ref", None) == target["adapterRef"] and callable(dispatch)
         and callable(getattr(adapter, "read", None)) and callable(getattr(adapter, "verify", None))
         and adapter.verify(deepcopy(intent)) is True, "PRODUCT_POLICY_UNPROVEN")
    deadline = _evidence(target, intent, read_evidence, checked_at)
    need(callable(admission_reader), "CURRENT_ADMISSION_REQUIRED")
    admission = deepcopy(admission_reader(deepcopy(target), deepcopy(intent),
                                          budget.admission_binding(target, intent, rid)))
    need(verify_authority() == authorization, "AUTHORIZATION_CHANGED")
    if not _claim(ledger, target, intent, rid, authorization, admission, clock, checked_at, deadline):
        return status(ledger, target, packet)
    # The claim is durable. A late rejection cannot turn it into a retry.
    need(verify_authority() == authorization, "AUTHORIZATION_CHANGED")
    now = clock()
    need(budget.uint(now) and ledger.admission(target, rid)["claimedAt"] <= now < intent["expiresAt"]
         and now <= deadline, "INTENT_EXPIRED")
    need(budget.capacity_ok(admission["capacity"], now=now, target=target, intent=intent), "CAPACITY_UNCONFIRMED")
    if admission["cost"]["kind"] == "paid":
        budget.validate_paid(target, intent, admission["cost"], now)
    try:
        dispatch(deepcopy(intent), rid)
    except Exception:
        return status(ledger, target, packet)  # Unknown. Only explicit collection can reconcile it.
    return collect(ledger, target, packet, adapter=adapter, clock=clock)
