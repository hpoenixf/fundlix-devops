"""Read-only monitor projection for protected, already-redacted native observations."""
import argparse
import datetime
import json
import re
import sys
import time
from pathlib import Path

# The local executable uses the same readback implementation as other hosts.
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from protocol.deploy_protocol import Block, need, shape, matches
from protocol.readback_progress import MAX_READBACKS, delivery_progress

ALIAS = re.compile(r"[a-z][a-z0-9-]{0,63}\Z")
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}\Z")
REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}\Z")
RUN = re.compile(r"[1-9][0-9]{0,19}\Z")
PHASES = {"migration", "qualification", "capability", "register", "verify", "preflight", "configure", "install", "stop", "switch", "start", "restart", "observe",
          "health", "acceptance", "evaluate", "publish", "rollback", "recover", "schedule",
          "model", "generation", "delivery", "monitor", "unknown"}
OUTCOMES = {"queued", "claimed", "running", "pass", "fail", "blocked", "unknown", "pending",
            "no-claim", "skipped", "expired", "not-attempted", "not-dispatched", "attempted-unknown", "relay-accepted"}
FAILURE_CLASSES = {"configuration", "identity", "artifact", "installation", "activation",
                   "runtime", "dependency", "permission", "timeout", "delivery", "unknown"}
SOURCE_KINDS = {"workflow", "host", "scheduler", "monitor", "other"}
AVAILABILITY = {"available", "partial", "unavailable", "unknown"}
MAX_EVENTS = 512
MAX_BYTES = 2 * 1024 * 1024
ERROR = "MONITOR_INPUT_INVALID"


def timestamp(value):
    return type(value) is int and 0 <= value <= 253402300799


def one_of(value, choices):
    return type(value) is str and value in choices


def source_reference(value):
    """No free-form URL, query string, path, command, or credential field."""
    if value is None:
        return None
    if shape(value, {"kind", "id"}) and value["kind"] == "opaque":
        need(matches(IDENTIFIER, value["id"]), ERROR)
        return dict(value)
    need(shape(value, {"kind", "repository", "runId"})
         and value["kind"] == "github-actions"
         and matches(REPOSITORY, value["repository"])
         and value["repository"].split("/")[1] not in (".", "..")
         and matches(RUN, value["runId"]), ERROR)
    return {**value, "link": f"https://github.com/{value['repository']}/actions/runs/{value['runId']}"}


def source_row(value, window, now):
    need(shape(value, {"id", "kind", "owner", "availability", "from", "through", "reference"})
         and matches(ALIAS, value["id"]) and matches(ALIAS, value["owner"])
         and one_of(value["kind"], SOURCE_KINDS)
         and one_of(value["availability"], AVAILABILITY), ERROR)
    first, last = value["from"], value["through"]
    state = value["availability"]
    if state in ("available", "partial"):
        need(timestamp(first) and timestamp(last) and first <= last <= now, ERROR)
        coverage = ("covered" if state == "available" and first <= window["start"]
                    and last >= window["end"] else "partial")
    else:
        need(first is None and last is None, ERROR)
        coverage = state
    return {**value, "reference": source_reference(value["reference"]), "coverage": coverage,
            "eventsInWindow": 0, "conflictingEvents": 0}


def project_target(value, window, now):
    need(shape(value, {"application", "environment", "target", "candidateVersion",
                       "steps", "readbacks", "sources", "events"})
         and all(matches(ALIAS, value[k]) for k in ("application", "environment", "target"))
         and (value["candidateVersion"] is None or matches(VERSION, value["candidateVersion"]))
         and type(value["sources"]) is list and 0 < len(value["sources"]) <= 32
         and type(value["steps"]) is list and len(value["steps"]) <= MAX_READBACKS
         and type(value["readbacks"]) is dict and type(value["events"]) is list
         and len(value["events"]) <= MAX_EVENTS, ERROR)
    sources = {}
    for source in value["sources"]:
        row = source_row(source, window, now)
        need(row["id"] not in sources, ERROR)
        sources[row["id"]] = row
    registrations, steps = [], {}
    for step in value["steps"]:
        need(shape(step, {"registration", "component", "phase", "source"})
             and matches(ALIAS, step["component"]) and one_of(step["phase"], PHASES)
             and matches(ALIAS, step["source"]) and step["source"] in sources
             and type(step["registration"]) is dict
             and matches(ALIAS, step["registration"].get("name")), ERROR)
        name = step["registration"]["name"]
        need(name not in steps, ERROR)
        registrations.append(step["registration"])
        steps[name] = step
    need(set(value["readbacks"]) <= set(steps), ERROR)
    observations = {}
    for name, envelope in value["readbacks"].items():
        if envelope is None:
            continue
        # A receipt from a different or unknown source cannot prove this step.
        observations[name] = (envelope["observation"] if shape(envelope, {"source", "observation"})
                              and envelope["source"] == steps[name]["source"]
                              and envelope["observation"] is not None else {})
    progress = None
    if registrations:
        need(value["candidateVersion"] is not None, ERROR)
        progress = delivery_progress(registrations, observations, now=now)
        for row in progress["steps"]:
            step = steps[row["name"]]
            source = sources[step["source"]]
            row.update(component=step["component"], phase=step["phase"], source=source["id"], owner=source["owner"])

    # Timeline events are independent diagnostic evidence; even a `pass` event
    # cannot settle an acceptance row. Exact duplicate deliveries are harmless.
    unique = {}
    conflicts = set()
    for event in value["events"]:
        need(shape(event, {"source", "eventId", "correlationId", "at", "component", "phase", "outcome", "failureClass", "binding"})
             and matches(ALIAS, event["source"]) and event["source"] in sources
             and matches(IDENTIFIER, event["eventId"]) and timestamp(event["at"])
             and (event["correlationId"] is None or matches(IDENTIFIER, event["correlationId"]))
             and matches(ALIAS, event["component"]) and one_of(event["phase"], PHASES)
             and one_of(event["outcome"], OUTCOMES)
             and (event["failureClass"] is None or (event["outcome"] in ("fail", "blocked", "unknown", "attempted-unknown")
                  and one_of(event["failureClass"], FAILURE_CLASSES))), ERROR)
        key = event["source"], event["eventId"]
        binding = event["binding"]
        bound = binding is not None
        if bound:
            need(shape(binding, {"step", "requestId", "manifestDigest", "artifact"})
                 and matches(ALIAS, binding["step"]), ERROR)
            registration = steps.get(binding["step"])
            if not (registration and registration["source"] == event["source"]
                    and registration["component"] == event["component"] and registration["phase"] == event["phase"]
                    and all(binding[k] == registration["registration"][k]
                            for k in ("requestId", "manifestDigest", "artifact"))):
                conflicts.add(key)
        if event["at"] > now or (key in unique and unique[key] != event):
            conflicts.add(key)
        unique[key] = event
    events = []
    for key, event in unique.items():
        source = sources[key[0]]
        if key in conflicts:
            source["conflictingEvents"] += 1
            continue
        if not window["start"] <= event["at"] <= window["end"]:
            continue
        binding = event["binding"]
        row = {k: v for k, v in event.items() if k != "binding"}
        row["candidateBinding"] = "exact" if binding is not None else "unbound"
        if binding is not None:
            row.update(step=binding["step"], requestId=binding["requestId"])
        row["owner"] = source["owner"]
        events.append(row)
        source["eventsInWindow"] += 1
    for source in sources.values():
        if source["conflictingEvents"] and source["coverage"] == "covered":
            source["coverage"] = "conflict"
    events.sort(key=lambda e: (e["at"], e["source"], e["eventId"]))
    # Never let a diagnostic event fill a missing or stale acceptance check.
    for row in progress["steps"] if progress else ():
        source = sources[row["source"]]
        row["coverage"] = source["coverage"]
        row["nextAction"] = {
            "missing": "locate-original-receipt", "pending": "read-original-evidence",
            "unknown": "reconcile-original-only", "stale": "refresh-observation-only",
            "conflict": "verify-source-and-binding", "fail": "inspect-original-failure",
            "superseded": "inspect-selected-generation",
        }.get(row["state"])
        row["relatedEventIds"] = [event["eventId"] for event in events if event.get("step") == row["name"]]

    return {**{k: value[k] for k in ("application", "environment", "target", "candidateVersion")},
            "sourceRevision": registrations[0]["artifact"]["revision"] if registrations else None,
            "progress": progress, "sources": list(sources.values()), "events": events}


def monitor(value, *, now):
    """No network, writes, source credentials, dispatch, or implied acceptance."""
    need(shape(value, {"schema", "dataKind", "window", "targets"}) and value["schema"] == "deploy-monitor-input@1"
         and one_of(value["dataKind"], {"synthetic", "operator"})
         and shape(value["window"], {"start", "end"}) and timestamp(now)
         and timestamp(value["window"]["start"]) and timestamp(value["window"]["end"])
         and value["window"]["start"] <= value["window"]["end"] <= now
         and value["window"]["end"] - value["window"]["start"] <= 31 * 86400
         and type(value["targets"]) is list and 0 < len(value["targets"]) <= 32, ERROR)
    targets, identities, request_owners, manifest_owners = [], set(), {}, {}
    for item in value["targets"]:
        target = project_target(item, value["window"], now)
        key = tuple(target[k] for k in ("application", "environment", "target"))
        need(key not in identities, ERROR)
        identities.add(key)
        for row in target["progress"]["steps"] if target["progress"] else []:
            # A manifest binds a target; a request cannot be reused as evidence
            # that another target or environment was observed.
            for owners, identity in ((request_owners, row["requestId"]), (manifest_owners, row["manifestDigest"])):
                need(owners.setdefault(identity, key) == key, ERROR)
        targets.append(target)
    return {"schema": "deploy-monitor-view@1", "dataKind": value["dataKind"], "asOf": now, "window": value["window"],
            "scope": "protected-operator-view", "sourceTrust": "caller-supplied-redacted-observations",
            "authorizesMutation": False, "targets": targets}


def render(view):
    def utc(value):
        return datetime.datetime.fromtimestamp(value, datetime.timezone.utc).isoformat().replace("+00:00", "Z")

    lines = ["Delivery monitor — " + ("synthetic demonstration" if view["dataKind"] == "synthetic" else "protected operator view"),
             f"UTC window {utc(view['window']['start'])}..{utc(view['window']['end'])}; read at {utc(view['asOf'])}",
             "No event or summary authorizes a mutation. Empty coverage is not health."]
    for target in view["targets"]:
        lines.append(f"\n{target['application']} / {target['environment']} / {target['target']} — registered candidate {target['candidateVersion'] or 'unbound'} (not necessarily active)")
        progress = target["progress"]
        if progress is None:
            lines.append("  No registered delivery steps; events only (not acceptance).")
        else:
            lines.append(f"  Expected source revision: {target['sourceRevision']}")
            for row in progress["steps"]:
                observed = utc(row["observedAt"]) if "observedAt" in row else "not verified"
                last = f" (last {row['reportedOutcome']})" if row["state"] == "stale" else ""
                lines.append(f"  {row['state']:8}{last} {row['component']}/{row['phase']} {row['name']}  owner={row['owner']} source={row['source']} observed={observed}\n"
                             f"           request={row['requestId']} artifact={row['artifactSha256']}")
                if row["nextAction"]:
                    lines.append(f"           next={row['nextAction']} coverage={row['coverage']} "
                                 f"receipt={row.get('receiptSha256', 'missing')}")
            next_read = progress["nextReadback"]
            if next_read is not None:
                lines.append(f"  Next readback: {next_read['name']} ({next_read['action']})")
        for source in target["sources"]:
            reference = source["reference"]
            label = (reference.get("link", reference.get("id", "")) if reference else "unavailable")
            interval = f"{utc(source['from'])}..{utc(source['through'])}" if source["from"] is not None else "not observed"
            lines.append(f"  source {source['id']} ({source['kind']}/{source['owner']}): {source['coverage']} [{interval}], events={source['eventsInWindow']}, conflicts={source['conflictingEvents']}; original={label}")
        for event in target["events"]:
            correlation = f" correlation={event['correlationId']}" if event["correlationId"] is not None else ""
            lines.append(f"  {utc(event['at'])} {event['source']}/{event['eventId']} {event['component']}/{event['phase']} {event['outcome']} {event['failureClass'] or ''} ({event['candidateBinding']}){correlation}")
    return "\n".join(lines) + "\n"


def unique_object(pairs):
    out = {}
    for key, value in pairs:
        need(key not in out, ERROR)
        out[key] = value
    return out


def reject_constant(_):
    raise Block(ERROR)


def main():
    parser = argparse.ArgumentParser(description="Display already-redacted local delivery observations; no operation is dispatched.")
    parser.add_argument("--input", required=True, type=Path, help="protected sanitized JSON, not a raw log")
    formats = parser.add_mutually_exclusive_group()
    formats.add_argument("--json", action="store_true", help="emit the same projection as machine-readable JSON")
    formats.add_argument("--html", action="store_true", help="emit a self-contained protected HTML view (no scripts or remote resources)")
    args = parser.parse_args()
    try:
        with args.input.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
        need(len(raw) <= MAX_BYTES, ERROR)
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=reject_constant)
        view = monitor(value, now=int(time.time()))
        if args.html:
            from host.monitor_html import render_html
            print(render_html(view), end="")
        else:
            print(json.dumps(view, ensure_ascii=True, indent=2) if args.json else render(view), end="\n" if args.json else "")
    except (OSError, ValueError, RecursionError, TypeError):
        # Never echo file names, raw observations, or provider diagnostics.
        print(ERROR, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
