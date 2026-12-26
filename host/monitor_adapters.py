"""Adapters for existing native observers, not a log parser or trust provider."""
from collections import deque
from datetime import datetime, timezone

from host.monitor_center import ALIAS, MAX_EVENTS, timestamp
from host.native_stage_receipt import bound_projection, ReceiptError
from protocol.deploy_protocol import Block, SHA, artifact, digest, matches, need, required_checks, shape

ERROR = "MONITOR_ADAPTER_INPUT_INVALID"


def utc_seconds(value):
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        need(parsed.strftime("%Y-%m-%dT%H:%M:%SZ") == value, ERROR)
        return int(parsed.timestamp())
    except (TypeError, ValueError, OverflowError):
        raise Block(ERROR) from None


def native_stage_readbacks(record, *, binding, steps, source, environment, candidate_version, now):
    """Use the original Stage receipt verifier; bind separately registered generic steps.

    The caller is the protected collector, not the receipt producer. `binding`
    is taken from its independently authenticated registration and source mapping.
    A native applied/awaiting-acceptance pair proves matching observed role
    identities, not health, login, mail, or independent evaluation.
    """
    need(shape(binding, {"issue", "tag", "archiveSha256", "registrySha256",
                         "requestId", "manifestDigest", "artifact"})
         and matches(SHA, binding["requestId"]) and matches(SHA, binding["manifestDigest"])
         and environment == "stage" and matches(ALIAS, source) and timestamp(now)
         and type(steps) is list and len(steps) == 3, ERROR)
    asset = artifact(binding["artifact"])
    need(asset["digest"]["value"] == binding["archiveSha256"], ERROR)
    try:
        row = bound_projection(record, issue=binding["issue"], tag=binding["tag"],
                               archive_sha256=binding["archiveSha256"], registry_sha256=binding["registrySha256"])
    except ReceiptError:
        raise Block("MONITOR_NATIVE_RECEIPT_REJECTED") from None
    observed = utc_seconds(row["time"])
    need(candidate_version == row["version"] and utc_seconds(record["created"]) <= observed <= now, ERROR)
    positions, envelopes = set(), {}
    expected = {("web", "observe"), ("worker", "observe"), ("control", "acceptance")}
    for item in steps:
        need(shape(item, {"registration", "component", "phase", "source"})
             and matches(ALIAS, item["component"]) and matches(ALIAS, item["phase"])
             and item["source"] == source, ERROR)
        pair = item["component"], item["phase"]
        reg = item["registration"]
        need(pair in expected and pair not in positions
             and shape(reg, {"name", "requestId", "manifestDigest", "artifact", "maximumAgeSeconds"})
             and matches(ALIAS, reg["name"]) and reg["name"] not in envelopes
             and (pair[1] != "observe" or (type(reg["maximumAgeSeconds"]) is int
                  and reg["maximumAgeSeconds"] > 0))
             and all(reg[k] == binding[k] for k in ("requestId", "manifestDigest", "artifact")), ERROR)
        positions.add(pair)
        # The same observed role receipt may support both exact identity rows.
        # The acceptance row retains its independently reported pending state.
        envelopes[reg["name"]] = {"source": source, "observation": {
            **{k: reg[k] for k in ("requestId", "manifestDigest", "artifact")},
            "receiptSha256": digest(row), "observedAt": observed,
            "outcome": "pending" if pair[1] == "acceptance" and not row["stageAccepted"] else "pass"}}
    return envelopes


# Only the existing Suite JSON status result is used; never read or parse raw
# workflow logs here. These operation phases/outcomes are diagnostic events.
OPS_PHASES = {"start": "start", "check": "health", "refresh": "configure", "migrate": "configure",
              "preflight": "preflight", "release-check": "preflight", "handoff": "switch",
              "rollback-check": "preflight", "rollback": "rollback"}
OPS_OUTCOMES = {"QUEUED": "queued", "CLAIMED": "claimed", "RUNNING": "running", "SUCCEEDED": "pass",
                "BLOCKED": "blocked", "FAILED": "fail", "UNKNOWN": "unknown", "EXPIRED": "expired"}
REQUEST_FIELDS = {"requestId", "issue", "environment", "operation", "history", "status", "claim",
                  "lastConfirmed", "retryAuthorized"}
REQUEST_OPTIONAL = {"code", "claimedAt", "startedAt"}


def suite_status_events(report, *, source, environment, now):
    """Project Suite ops status/doctor output from the existing authenticated scope.

    The report has no artifact/manifest identity, so events stay unbound. Its
    `allSucceeded` cannot settle a monitor readback. No source code/error text,
    original commands, or raw log contents are copied into the projection.
    """
    need(shape(report, {"requests", "allSucceeded", "source"}) and report["source"] == "saved-events"
         and type(report["allSucceeded"]) is bool and type(report["requests"]) is list
         and 0 < len(report["requests"]) <= 512 and matches(ALIAS, source)
         and environment in ("stage", "production") and timestamp(now), ERROR)
    events, requests = [], set()
    for r in report["requests"]:
        need(type(r) is dict and REQUEST_FIELDS <= set(r) <= REQUEST_FIELDS | REQUEST_OPTIONAL
             and matches(SHA, r["requestId"]) and r["requestId"] not in requests
             and type(r["issue"]) is int and r["issue"] > 0 and r["environment"] == environment
             and type(r["operation"]) is str and r["operation"] in OPS_PHASES
             and type(r["history"]) is list and 0 < len(r["history"]) <= MAX_EVENTS
             and r["retryAuthorized"] is False, ERROR)
        requests.add(r["requestId"])
        for row in r["history"]:
            need(type(row) is dict and set(row) in ({"status", "at"}, {"status", "at", "code"})
                 and type(row["status"]) is str and row["status"] in OPS_OUTCOMES, ERROR)
            at = utc_seconds(row["at"])
            need(0 <= at <= now and (row["status"] != "EXPIRED" or row.get("code") == "UNCLAIMED_CONFIRMED"), ERROR)
            outcome = OPS_OUTCOMES[row["status"]]
            events.append({"source": source, "eventId": digest(["ops-observation@1", r["requestId"], r["issue"], row["status"], row["at"]]),
                           "correlationId": r["requestId"], "at": at, "component": "control", "phase": OPS_PHASES[r["operation"]],
                           "outcome": outcome, "failureClass": "unknown" if outcome in ("fail", "blocked", "unknown") else None,
                           "binding": None})
            need(len(events) <= MAX_EVENTS, ERROR)
        need(r["status"] == r["history"][-1]["status"], ERROR)
    return events


def planned_target(receiver, rid, *, application, component, candidate_version, source):
    """Bind ONE original planned operation to an operator-supplied source.

    Return monitor input, not authority. Keep the original observer timestamps.
    The caller supplies independently verified source coverage and access scope.
    """
    target = receiver.target
    row = receiver.ledger.original(target, rid)
    intent = row["intent"]
    need("plan" in intent and matches(ALIAS, component) and matches(ALIAS, application), ERROR)
    plan = intent["plan"]
    kind = plan["kind"]
    stage = {"configuration": "configure", "qualification": "qualification", "migration": "migration"}
    mutable = kind != "qualification"
    identity = dict(requestId=rid, manifestDigest=intent["manifestDigest"], artifact=intent["artifact"])
    names = sorted(required_checks(target, intent))
    # Preserve the monitor's restricted alias grammar even for legacy check IDs.
    aliases = {n: n for n in names if matches(ALIAS, n) and n != "original-receipt"}
    for name in names:
        if name not in aliases:
            aliases[name] = next(f"check-{i}" for i in range(len(names)+1) if f"check-{i}" not in aliases.values())
    phases = {n: stage.get(kind, n if n in {"health", "capability"} else "acceptance") for n in names}
    age = plan["policy"]["freshnessSeconds"] if mutable else None
    steps = [dict(registration=dict(identity, name=aliases[n], maximumAgeSeconds=age),
                  component=component, phase=phases[n], source=source["id"]) for n in names]
    steps.append(dict(registration=dict(identity, name="original-receipt", maximumAgeSeconds=None),
                      component=component, phase="delivery", source=source["id"]))

    # Bound the SQLite read and the fan-out independently. Iterating by observation
    # keeps the newest evidence for every check even when one check is very busy.
    selection = receiver.selection_state(row, receiver.ledger.checkpoint(target))
    history = receiver.history(rid, limit=MAX_EVENTS + 1)
    events = deque(maxlen=MAX_EVENTS + 1)
    readbacks = {}
    for proof in history:
        at, ref = proof["observedAt"], proof["receiptSha256"]
        if proof.get("handoff") == "not-dispatched":
            events.append(dict(source=source["id"], eventId=ref, correlationId=rid, at=at,
                               component=component, phase="switch", outcome="not-dispatched",
                               failureClass=None, binding=None))
        if "unresolvedStep" in proof:
            # Older ledgers reused the diagnostic digest across different seconds.
            event_id = digest([rid, ref, at, proof["unresolvedStep"]])
            events.append(dict(source=source["id"], eventId=event_id, correlationId=rid, at=at,
                               component=component, phase=proof["unresolvedStep"],
                               outcome="unknown", failureClass="unknown", binding=None))
        for name, outcome in proof["checks"].items():
            alias = aliases[name]
            status = outcome if proof["matched"] else "unknown"
            events.append(dict(source=source["id"], eventId=digest([ref, alias]), correlationId=rid, at=at,
                               component=component, phase=phases[name], outcome=status,
                               failureClass="unknown" if status in ("unknown", "fail") else None,
                               binding=dict(identity, step=alias)))
            if proof is history[-1]:
                # Keep the event and immutable settlement. A subsequent release
                # invalidates the mutable "current" interpretation immediately.
                if status == "pass" and selection in ("superseded", "unconfirmed"):
                    status = "superseded" if selection == "superseded" else "unknown"
                readbacks[alias] = dict(source=source["id"], observation=dict(
                    identity, receiptSha256=ref, observedAt=at, outcome=status))
    if len(history) > MAX_EVENTS or len(events) > MAX_EVENTS:
        if source["availability"] == "available":
            source = dict(source, availability="partial")
    # A passing probe alone cannot settle an interrupted operation.
    if history:
        outcome = {"accepted": "pass", "blocked": "fail", "observe-only": "unknown"}.get(row["phase"], "pending")
        saved = {k: row[k] for k in ("requestId", "phase", "outcome")}
        readbacks["original-receipt"] = dict(source=source["id"], observation=dict(
            identity, receiptSha256=digest(saved), observedAt=history[-1]["observedAt"], outcome=outcome))
    return dict(application=application, environment=target["environment"], target=target["target"],
                candidateVersion=candidate_version, steps=steps, readbacks=readbacks, sources=[source],
                events=list(events)[-MAX_EVENTS:])
