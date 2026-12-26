"""Adapters for existing native observers, not a log parser or trust provider."""
from datetime import datetime, timezone

from host.monitor_center import ALIAS, timestamp
from host.native_stage_receipt import bound_projection, ReceiptError
from protocol.deploy_protocol import Block, SHA, artifact, digest, matches, need, shape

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
             and type(r["history"]) is list and 0 < len(r["history"]) <= 512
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
            need(len(events) <= 512, ERROR)
        need(r["status"] == r["history"][-1]["status"], ERROR)
    return events
