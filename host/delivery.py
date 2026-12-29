"""Embed in the installed, serialized receiver. No transport, secrets or polling.

Only the protected resolver supplies an exact intent and its bound adapter.
The inbox is an untrusted reference. A retry never reopens the write path.
"""
import json
import secrets
import sqlite3
import time
from typing import Protocol

from protocol import activation_contract as contract, claim_admission
from protocol.deploy_protocol import (SHA, artifact, canonical, digest, manifest, matches, need, policy,
                                      required_checks, shape, validate_request)


class Adapter(Protocol):
    kind: str
    def verify(self, intent): ...  # exact reviewed source + transport + deployable
    def inspect(self, intent, challenge): ...  # independent, fresh, read only


class Product(Protocol):
    """Installed product policy, independent readback and the one selected method."""
    ref: str
    def verify(self, intent): ...
    def read(self, request_id): ...


class Release(Adapter, Protocol):
    def install(self, intent, checkpoint): ...
    def installed(self, intent): ...
    def activate(self, intent, checkpoint, *, reauthorize): ...


class Change(Adapter, Protocol):
    def apply(self, intent): ...


def request_id(intent):
    return digest(["native-origin@1", intent["origin"]])


def reference(intent):
    """The short registration job can exit after recording this pointer."""
    validate_request(intent, planned=True, product=True)
    need("plan" in intent, "PLAN_REQUIRED")
    return {"schema": "delivery-reference@1", "requestId": request_id(intent), "intentSha256": digest(intent)}


def binding(intent, challenge):
    return {"requestId": request_id(intent), "intentSha256": digest(intent), "challenge": challenge}


def assess(target, intent, proof, challenge, *, activation=None, launch_origin=None):
    """Only the registered observer can supply proof. Discard its raw response."""
    expected = binding(intent, challenge)
    if intent["plan"]["schema"] == "delivery-plan@2":
        need(matches(SHA, activation), "ACTIVATION_OBSERVATION_UNBOUND")
        expected["activationSha256"] = activation
    elif launch_origin is None:
        launch_origin = activation  # v1 supplies the original request ID here.
    if intent["plan"]["kind"] == "executor":
        origin = expected["requestId"] if launch_origin is None else launch_origin
        need(type(proof) is dict and matches(SHA, origin) and proof.get("activationId") == origin,
             "RUNNING_ORIGIN_UNPROVEN")
        expected["activationId"] = origin
    need(shape(proof, set(expected) | {"matched", "checks", "terminal"})
         and all(proof[k] == v for k, v in expected.items())
         and type(proof["terminal"]) is bool and type(proof["matched"]) is bool
         and type(proof["checks"]) is dict, "OBSERVATION_UNBOUND")
    names = required_checks(target, intent)
    need(set(proof["checks"]) <= names, "UNREGISTERED_CHECK")
    checks = {}
    for name, value in proof["checks"].items():
        if name == "business" and value not in ("fail", "pending", "unknown"):
            need(shape(value, {"passed", "total"}) and type(value["passed"]) is int
                 and type(value["total"]) is int and 0 <= value["passed"] <= value["total"]
                 and value["total"] > 0, "INVALID_MEASUREMENT")
            threshold = intent["plan"]["policy"]["minimumPassPercent"]
            value = "pass" if 100 * value["passed"] >= threshold * value["total"] else "fail"
        need(value in ("pass", "fail", "unknown", "pending"), "OBSERVATION_INVALID")
        checks[name] = value
    return checks


def usage(settings, elapsed_ms, *, billed_micros=None):
    """One measured receiver invocation. No billing inference from runtime."""
    policy(settings)
    need(type(elapsed_ms) is int and elapsed_ms >= 0 and
         (billed_micros is None or (type(billed_micros) is int and billed_micros >= 0)), "COST_INVALID")
    estimate = (elapsed_ms * settings["rateMicrosPerSecond"] + 999) // 1000
    return {"elapsedMs": elapsed_ms, "estimatedMicros": estimate, "billedMicros": billed_micros,
            "budgetMicros": settings["budgetMicros"],
            "overBudget": (estimate if billed_micros is None else billed_micros) > settings["budgetMicros"]}


class Delivery:
    """Use one Ledger and the existing receiver lock, including during readback."""

    def __init__(self, ledger, target, authorize, *, clock=time.time, activation_reader=None,
                 evidence_reader=None, admission_reader=None, product_evidence_reader=None):
        self.ledger, self.target, self.authorize, self.clock = ledger, target, authorize, clock
        # Installed readers are independent of the mutator and never selected by intent.
        self.activation_reader, self.evidence_reader = activation_reader, evidence_reader
        self.admission_reader = admission_reader
        self.product_evidence_reader = product_evidence_reader

    def _record(self, intent, phase, outcome, checks=None, *, actual=None, evaluation=None):
        rid = request_id(intent)
        token = phase
        if phase == "observe-only":
            token += "." + self.ledger.lookup(rid)["phase"]
        row = dict(receiptId=rid + "." + token, requestId=rid, manifestDigest=manifest(self.target),
                   artifact=intent["artifact"], phase=phase, outcome=outcome, checks=checks or {})
        if contract.bound(self.target, intent):
            row.update(activation=actual, evaluation=evaluation)
        return self.ledger.observe(self.target, row, receipt_check=lambda t, proof, original:
                                   t == self.target and proof == row and original == intent)

    def _authorized(self, intent):
        need(intent["issuedAt"] <= int(self.clock()) < intent["expiresAt"], "AUTHORIZATION_CHANGED")
        result = self.authorize(self.target, intent, request_id(intent))
        if contract.bound(self.target, intent):
            checked = contract.authority(self.target, intent, result)
            old = self.ledger.authorization(request_id(intent))
            need(old is None or canonical(old) == checked, "AUTHORIZATION_CHANGED")
            if old is not None:
                admitted=self.ledger.admission(self.target,request_id(intent))
                if admitted is not None:
                    now=int(self.clock())
                    need(claim_admission.capacity_ok(admitted["capacity"],now=now,target=self.target,intent=intent),
                         "CAPACITY_UNCONFIRMED")
                    if admitted["cost"]["kind"] == "paid":
                        claim_admission.validate_paid(self.target,intent,admitted["cost"],now)
        else:
            need(result is True, "AUTHORIZATION_CHANGED")

    def _actual(self, intent):
        need(callable(self.activation_reader), "ACTIVATION_READER_REQUIRED")
        question = binding(intent, secrets.token_hex(32))
        answer = self.activation_reader(dict(question))
        need(shape(answer, set(question) | {"activation"}) and all(answer[k] == v for k, v in question.items()),
             "ACTIVATION_OBSERVATION_UNBOUND")
        return json.loads(canonical(answer["activation"]))

    def _predecessor(self, intent, checkpoint):
        actual = self._actual(intent)
        need(canonical(actual) == canonical(checkpoint["activation"]), "PREDECESSOR_ACTIVATION_CHANGED")
        return actual

    def _rollback_proof(self, intent, adapter, checkpoint):
        prior = self.ledger.rollback_activation(self.target, checkpoint, intent)
        expected = dict(rollbackSha256=intent["plan"]["rollbackSha256"],
                        fromActivationSha256=digest(checkpoint["activation"]),
                        toActivationSha256=digest(prior), compatible=True)
        reader = getattr(adapter, "verify_rollback", None)
        need(callable(reader), "ROLLBACK_EVIDENCE_REQUIRED")
        report = reader(intent, checkpoint, prior)
        need(shape(report, set(expected)) and report["compatible"] is True and report == expected,
             "ROLLBACK_EVIDENCE_REQUIRED")

    def _save(self, intent, evidence):
        self.ledger.db.execute("INSERT OR IGNORE INTO observations VALUES (?,?)",
                               (request_id(intent), canonical(evidence)))

    def _unknown(self, intent, step=None):
        current = self.ledger.lookup(request_id(intent))
        if step:
            # This is a local diagnostic, never an acceptance observation.
            at = int(self.clock())
            # Persist an occurrence identity, including when two attempts time out
            # in the same second. Re-rendering never mints a new identity.
            ref = digest([current, step, at, secrets.token_hex(16)])
            self._save(intent, dict(observedAt=at, unresolvedStep=step, checks={},
                                    matched=False, terminal=False, receiptSha256=ref))
        if current["phase"] not in ("observe-only", "accepted", "blocked"):
            return self._record(intent, "observe-only", "unconfirmed")
        return current

    def receive(self, packet, intent, adapter: Release | Change | Product):
        start = time.monotonic_ns()
        need(packet == reference(intent), "ORIGINAL_REFERENCE_MISMATCH")
        if intent["operation"] in contract.PRODUCT_OPERATIONS:
            from host.product_operation import submit
            return submit(self.ledger, self.target, packet, intent, authorize=self.authorize,
                          admission_reader=self.admission_reader, adapter=adapter, clock=lambda: int(self.clock()),
                          read_evidence=self.product_evidence_reader)
        rid = request_id(intent)
        # Work on the exact approved snapshot, never on a mutable caller object.
        intent = json.loads(canonical(intent))
        need(adapter.kind == intent["plan"]["kind"] and intent["manifestDigest"] == manifest(self.target)
             and intent["target"] == self.target["target"]
             and intent["artifact"]["repositoryId"] == self.target["repositoryId"], "TARGET_BINDING_CHANGED")
        new = contract.bound(self.target, intent)
        predecessor = None
        if not self.ledger.lookup(rid):
            self._authorized(intent)
            if new:
                need(getattr(adapter, "protocol_version", None) == 2, "VERSIONED_ADAPTER_REQUIRED")
                checkpoint = self.ledger.checkpoint(self.target)
                contract.effect(self.target, intent, checkpoint["activation"])
                self._predecessor(intent, checkpoint)
                if intent["operation"] == "rollback":
                    self._rollback_proof(intent, adapter, checkpoint)
            # The operation is allowed only on the registered capability.
            methods = ("apply",) if intent["operation"] == "apply" else ("install", "installed", "activate")
            if new and intent["operation"] in ("configure", "restart"):
                methods = ("installed", intent["operation"])
            need(all(callable(getattr(adapter, name, None)) for name in ("verify", "inspect", *methods)),
                 "ADAPTER_CAPABILITY_REQUIRED")
            if self.ledger.reusable(self.target, intent):
                need(adapter.installed(intent) is True, "PRESERVED_SLOT_REQUIRED")
            else:
                need(adapter.verify(intent) is True, "SOURCE_VERIFICATION_REQUIRED")
            if new:
                predecessor = self._predecessor(intent, self.ledger.checkpoint(self.target))
        claim = self.ledger.claim(self.target, intent, now=int(self.clock()), authority_check=self.authorize,
                                  predecessor_observation=predecessor, admission_reader=self.admission_reader,
                                  admission_clock=lambda:int(self.clock()))
        if claim["disposition"] != "first-claim":
            return claim
        step = {"configuration": "configure", "migration": "migration", "qualification": "qualification"}.get(adapter.kind, "install")
        try:
            checkpoint = self.ledger.checkpoint(self.target)
            if new:
                self._predecessor(intent, checkpoint)
            if intent["operation"] == "apply":
                self._authorized(intent)
                adapter.apply(intent)
            elif new and intent["operation"] in ("configure", "restart"):
                need(adapter.installed(intent) is True, "INSTALLATION_UNCONFIRMED")
                self._record(intent, "installed", "install-observed")
                step = intent["operation"]
                self._authorized(intent)
                self._predecessor(intent, checkpoint)
                action = getattr(adapter, step)
                action(intent, checkpoint, reauthorize=lambda: self._authorized(intent))
            elif checkpoint["active"] != intent["artifact"]:
                step = "install"
                self._authorized(intent)
                if intent["operation"] != "rollback":
                    adapter.install(intent, checkpoint)
                need(adapter.installed(intent) is True, "INSTALLATION_UNCONFIRMED")
                self._record(intent, "installed", "install-observed")
                step = "switch"
                self._authorized(intent)
                if new:
                    if intent["operation"] == "rollback":
                        self._rollback_proof(intent, adapter, checkpoint)
                    self._predecessor(intent, checkpoint)
                if adapter.kind == "executor":
                    checkpoint["activationId"] = self._activation(intent)
                adapter.activate(intent, checkpoint, reauthorize=lambda: self._authorized(intent))
            result = self.ledger.lookup(rid)
        except Exception:
            # Never retry an effect on a lost response or leak adapter diagnostics.
            result = dict(self._unknown(intent, step), unresolvedStep=step)
        return dict(result, disposition="first-claim", usage=self._timing(intent, "execution", start))

    def _timing(self, intent, stage, start):
        elapsed = (time.monotonic_ns() - start) // 1_000_000
        measured = usage(intent["plan"]["policy"], elapsed)
        try:
            self.ledger.db.execute("""INSERT INTO receiver_timing VALUES (?,?,1,?)
                ON CONFLICT(request,stage) DO UPDATE SET calls=calls+1, elapsed_ms=elapsed_ms+excluded.elapsed_ms""",
                (request_id(intent), stage, elapsed))
        except sqlite3.Error:
            # A missing metric cannot undo a committed operation.
            measured["recording"] = "unconfirmed"
        return measured

    def selection_state(self, row, checkpoint):
        """An old accepted release cannot describe a later generation, even with identical bytes."""
        intent = row["intent"]
        if intent["operation"] == "apply":
            return "independent"
        expected = intent["generation"] + int(row["switched"])
        if checkpoint["generation"] > expected:
            return "superseded"
        if checkpoint["generation"] != expected or checkpoint["active"] != intent["artifact"]:
            return "unconfirmed"
        # An outstanding switch may already have taken effect outside the ledger.
        for pending in self.ledger.db.execute("""SELECT intent FROM requests WHERE target=? AND id<>?
                AND phase NOT IN ('accepted','blocked')""", (intent["target"], row["requestId"])):
            other = json.loads(pending["intent"])
            if other["operation"] != "apply" and (other["artifact"] != checkpoint["active"]
                    or other["operation"] in ("configure", "restart")):
                return "unconfirmed"
        return "current"

    def status(self, rid):
        """Read original settlement, current ledger selection and measured totals independently."""
        record = self.ledger.original(self.target, rid)
        intent = record["intent"]
        if intent["operation"] in contract.PRODUCT_OPERATIONS:
            from host.product_operation import status
            return status(self.ledger, self.target, dict(reference(intent), requestId=rid))
        need(reference(intent)["requestId"] == rid and intent["target"] == self.target["target"]
             and record["phase"] in ("claimed", "installed", "switched", "observe-only", "accepted", "blocked")
             and record["outcome"] in (None, "install-observed", "active-observed", "unconfirmed",
                                       "change-verified", "current-verified", "checks-passed", "confirmed-no-continuation"),
             "STATUS_BINDING_INVALID")
        plan = intent["plan"]
        selected = self.ledger.checkpoint(self.target)
        artifact(selected["active"])
        stages = {r["stage"]: dict(calls=r["calls"], elapsedMs=r["elapsed_ms"]) for r in self.ledger.db.execute(
            "SELECT stage,calls,elapsed_ms FROM receiver_timing WHERE request=?", (rid,))}
        need(set(stages) <= {"execution", "observation"} and all(type(s["calls"]) is int and s["calls"] > 0
             and type(s["elapsedMs"]) is int and s["elapsedMs"] >= 0 for s in stages.values()), "STATUS_TIMING_INVALID")
        total = sum(r["elapsedMs"] for r in stages.values())
        evidence = self.history(rid, limit=1)
        if evidence:
            latest = evidence[-1]
            fields = {"observedAt", "receiptSha256", "checks", "matched", "terminal"}
            need(type(latest) is dict and fields <= set(latest) <= fields | {"businessSample", "unresolvedStep", "handoff", "activation", "evaluation"}
                 and type(latest["observedAt"]) is int and matches(SHA, latest["receiptSha256"])
                 and all(type(latest[k]) is bool for k in ("matched", "terminal"))
                 and type(latest["checks"]) is dict and set(latest["checks"]) <= required_checks(self.target, intent)
                 and all(v in ("pass", "fail", "pending", "unknown") for v in latest["checks"].values())
                 and latest.get("handoff") in (None, "not-dispatched")
                 and latest.get("unresolvedStep") in (None, "install", "switch", "configure", "migration",
                                                      "qualification", "observe", "restart"), "STATUS_EVIDENCE_INVALID")
            if "businessSample" in latest:
                sample = latest["businessSample"]
                need(shape(sample, {"passed", "total", "minimumPassPercent"})
                     and all(type(x) is int for x in sample.values()), "STATUS_EVIDENCE_INVALID")
        result = dict(schema="delivery-status@1", requestId=rid, kind=plan["kind"], operation=intent["operation"],
                    phase=record["phase"], outcome=record["outcome"], installationObserved=record["installed"],
                    switchObserved=record["switched"], generation=intent["generation"],
                    selectionState=self.selection_state(record, selected),
                    selectedGeneration=selected["generation"], selectedArtifactSha256=selected["active"]["digest"]["value"],
                    artifactSha256=intent["artifact"]["digest"]["value"], policySha256=policy(plan["policy"]),
                    notification=self.notification_status(rid), latestObservation=evidence[-1] if evidence else None,
                    measuredStages=stages, measuredTotal=usage(plan["policy"], total) if stages else None,
                    authorizesMutation=False)
        if contract.bound(self.target, intent):
            result.update(authorization=self.ledger.authorization(rid),
                          recordedActivationSha256=digest(selected["activation"]),
                          costReservation=self.ledger.reservation(self.target,rid),
                          phaseOutbox=self.ledger.outbox(self.target,rid),
                          providerExecution="unverified", releaseEligible=False, productionQualification=False)
        return result

    def history(self, rid, *, limit=None):
        """Read a bounded tail in durable insertion order, including equal timestamps."""
        self.ledger.original(self.target, rid)
        need(limit is None or type(limit) is int and limit > 0, "HISTORY_LIMIT_INVALID")
        rows = self.ledger.db.execute(
            "SELECT evidence FROM observations WHERE request=? ORDER BY rowid DESC LIMIT ?",
            (rid, -1 if limit is None else limit))
        return [json.loads(row[0]) for row in rows][::-1]

    def _activation(self, intent):
        if contract.bound(self.target, intent):
            return self.ledger.activation_origin(self.target, intent["generation"])
        saved = self.ledger.release_binding(self.target, intent["generation"])
        need(saved and saved["kind"] == "executor" and matches(SHA, saved["activation"]),
             "EXECUTOR_ORIGIN_REQUIRED")
        return saved["activation"]

    def notification_status(self, rid):
        self.ledger.original(self.target, rid)
        entry = self.ledger.db.execute("SELECT confirmed FROM notifications WHERE request=?", (rid,)).fetchone()
        return ("confirmed" if entry["confirmed"] else "unknown") if entry else "unrecorded"

    def _inspect(self, intent, adapter, *, current, actual=None):
        challenge = secrets.token_hex(32)
        proof = adapter.inspect(intent, challenge)
        new = contract.bound(self.target, intent)
        origin = self._activation(intent) if current and adapter.kind == "executor" else None
        checks = assess(self.target, intent, proof, challenge, activation=digest(actual) if new else None,
                        launch_origin=origin)
        evidence = dict(observedAt=int(self.clock()), receiptSha256=digest(proof),
                        checks=checks, matched=proof["matched"], terminal=proof["terminal"])
        score = proof["checks"].get("business")
        if type(score) is dict:
            evidence["businessSample"] = dict(score, minimumPassPercent=intent["plan"]["policy"]["minimumPassPercent"])
        self._save(intent, evidence)
        return evidence

    def collect(self, rid, adapter: Release | Change | Product):
        """Observe this original only. May persist evidence, never calls a mutator."""
        start = time.monotonic_ns()
        row = self.ledger.original(self.target, rid)
        intent = row["intent"]
        if intent["operation"] in contract.PRODUCT_OPERATIONS:
            from host.product_operation import collect
            return collect(self.ledger, self.target, dict(reference(intent), requestId=rid),
                           adapter=adapter, clock=lambda: int(self.clock()))
        need("plan" in intent and adapter.kind == intent["plan"]["kind"], "ADAPTER_MISMATCH")
        if row["phase"] in ("accepted", "blocked"):
            return self.ledger.lookup(rid)
        try:
            result = self._reconcile(row, adapter)
        except Exception:
            result = self._unknown(intent, "observe")
        return dict(result, usage=self._timing(intent, "observation", start))

    def confirm_no_handoff(self, rid, adapter):
        """Close an interrupted executor attempt only on definitive supervisor evidence.

        The registered supervisor must attest that this handoff was never
        dispatched and can no longer run. Silence or a live A alone is insufficient.
        """
        row = self.ledger.original(self.target, rid)
        intent = row["intent"]
        checkpoint = self.ledger.checkpoint(self.target)
        versioned = contract.bound(self.target, intent)
        need((not versioned or (row["installed"] and getattr(adapter, "protocol_version", None) == 2))
             and row["phase"] == "observe-only" and not row["switched"] and
             adapter.kind == intent["plan"]["kind"] == "executor" and
             checkpoint["generation"] == intent["generation"] and checkpoint["active"] != intent["artifact"],
             "INTERRUPTED_EXECUTOR_REQUIRED")
        start = time.monotonic_ns()
        try:
            checkpoint["activationId"] = self._activation(intent)
            challenge = secrets.token_hex(32)
            proof = adapter.inspect_no_handoff(intent, checkpoint, challenge)
            expected = dict(binding(intent, challenge), handoff="not-dispatched", closed=True,
                            runningSlot=checkpoint["active"]["digest"]["value"], activationId=checkpoint["activationId"])
            if versioned:
                self._predecessor(intent, checkpoint)
                expected["activationSha256"] = digest(checkpoint["activation"])
            need(type(proof) is dict and proof.get("closed") is True and proof == expected, "HANDOFF_UNCONFIRMED")
            self._save(intent, dict(observedAt=int(self.clock()), receiptSha256=digest(proof), checks={},
                                    matched=False, terminal=True, handoff="not-dispatched"))
            result = self._record(intent, "blocked", "confirmed-no-continuation")
        except Exception:
            result = self._unknown(intent, "observe")
        return dict(result, usage=self._timing(intent, "observation", start))

    def _reconcile(self, row, adapter):
        intent = row["intent"]
        change = intent["operation"] == "apply"
        new = contract.bound(self.target, intent)
        unchanged = not change and not row["switched"] and self.ledger.checkpoint(self.target)["active"] == intent["artifact"]
        if new:
            unchanged = unchanged and intent["operation"] == "deploy"
            need(getattr(adapter, "protocol_version", None) == 2, "VERSIONED_ADAPTER_REQUIRED")
            generation = intent["generation"] + int(not unchanged)
            actual = self._actual(intent)
            contract.activation(self.target, intent, actual, generation)
            checkpoint = self.ledger.checkpoint(self.target)
            if unchanged or row["switched"]:
                need(canonical(actual) == canonical(checkpoint["activation"]), "ACTIVATION_IDENTITY_CHANGED")
        for _ in range(intent["plan"]["policy"]["observationAttempts"]):
            proof = self._inspect(intent, adapter, current=unchanged, actual=actual if new else None)
            checks = proof["checks"]
            states = set(checks.values())
            if proof["terminal"] or not proof["matched"] or states - {"pass", "pending"} or "pending" not in states:
                break
        if not proof["matched"]:
            return self._unknown(intent)
        evaluation = None
        if new:
            need(canonical(self._actual(intent)) == canonical(actual), "ACTIVATION_IDENTITY_CHANGED")
        if not change and not unchanged and not row["switched"]:
            need(row["installed"] and adapter.installed(intent) is True, "INSTALLATION_UNCONFIRMED")
            self._record(intent, "switched", "active-observed", actual=actual if new else None)
        if new:
            evaluation = contract.evaluate(intent, actual, now=int(self.clock()), source=self.evidence_reader)
            # Evidence readers can block or observe a restart independently.
            # Do not settle against a runtime that changed while they were running.
            need(canonical(self._actual(intent)) == canonical(actual), "ACTIVATION_IDENTITY_CHANGED")
            self._save(intent, {**proof, "activation": actual, "evaluation": evaluation})
        if set(checks) != required_checks(self.target, intent) or "unknown" in checks.values():
            return self._unknown(intent)
        if proof["terminal"] and "fail" in checks.values() and "pending" not in checks.values():
            return self._record(intent, "blocked", "confirmed-no-continuation")
        if proof["terminal"] or set(checks.values()) != {"pass"}:
            return self._unknown(intent)
        if new and intent["plan"]["policy"]["evaluation"]["mode"] == "required":
            return self._unknown(intent)
        outcome = "change-verified" if change else "current-verified" if unchanged else "checks-passed"
        return self._record(intent, "accepted", outcome, checks, actual=actual if new else None, evaluation=evaluation)


def notify(receiver, rid, *, issue, notifier_id, api):
    """Caller authenticates the original issue and reads its current comment count."""
    from host.receipt import send_receipt

    row = receiver.ledger.original(receiver.target, rid)
    origin = row["intent"]["origin"]
    need(not contract.bound(receiver.target,row["intent"]), "VERSIONED_OUTBOX_REQUIRED")
    need("plan" in row["intent"] and type(notifier_id) is int and notifier_id > 0
         and type(issue.get("number")) is int and issue["number"] > 0
         and row["phase"] in ("accepted", "blocked") and origin["repositoryId"] == issue["repositoryId"]
         and origin["issuer"] == issue["issuer"] and origin["eventId"] == str(issue["number"]),
         "ORIGINAL_TERMINAL_REQUIRED")
    marker = f"<!-- delivery:{rid} -->"
    body = f'{marker}\n{row["intent"]["plan"]["kind"]} {row["phase"]} ({row["outcome"]})'
    key = digest([origin, notifier_id, body])
    db = receiver.ledger.db
    prior = db.execute("SELECT fingerprint, confirmed FROM notifications WHERE request=?", (rid,)).fetchone()
    if prior:
        need(prior["fingerprint"] == key, "NOTIFICATION_BINDING_CHANGED")
        if prior["confirmed"]:
            return "already_sent"

    def guarded_api(number, route, *payload):
        if payload:
            # In autocommit mode reserve immediately before POST, never around a GET.
            # Even a crash before the response then permits only reconciliation.
            need(not db.in_transaction, "NOTIFICATION_TRANSACTION_OPEN")
            reservation = db.execute("INSERT OR IGNORE INTO notifications VALUES (?,?,0)", (rid, key))
            need(reservation.rowcount == 1, "ORIGINAL_NOTIFICATION_REQUIRED")
        return api(number, route, *payload)

    result = send_receipt(issue, marker, body, notifier_id, guarded_api, observe_only=prior is not None)
    if result in ("sent", "already_sent"):
        saved = db.execute("""INSERT INTO notifications VALUES (?,?,1)
                              ON CONFLICT(request) DO UPDATE SET confirmed=1
                              WHERE fingerprint=excluded.fingerprint""", (rid, key))
        need(saved.rowcount == 1, "NOTIFICATION_BINDING_CHANGED")
    return result
