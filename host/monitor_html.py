"""Static presentation of the existing monitor projection. No parser or collector."""
from collections import Counter
from datetime import datetime, timezone
from html import escape
from host.monitor_center import source_reference
from protocol.deploy_protocol import Block


def e(value):
    return escape(str(value), quote=True)


def utc(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")


def badge(value):
    style = "positive" if value == "pass" else "negative" if value in ("fail", "blocked", "conflict") else "neutral"
    return f'<span class="badge {style}">{e(value)}</span>'


def original_reference(ref):
    if ref is None:
        return "No source reference"
    try:
        # Reuse the same canonical link validator, never use an arbitrary href.
        canonical = source_reference({k: v for k, v in ref.items() if k != "link"})
        if canonical != ref:
            return "Unverified source reference"
    except (AttributeError, Block):
        return "Unverified source reference"
    return (f'<a href="{e(canonical["link"])}" rel="noopener noreferrer">Original Actions run</a>'
            if canonical["kind"] == "github-actions" else f'<code>{e(canonical["id"])}</code>')


def table(caption, headers, rows, empty):
    body = "".join("<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in rows)
    if not body:
        body = f'<tr><td colspan="{len(headers)}">{e(empty)}</td></tr>'
    return (f'<div class="table-wrap" tabindex="0" role="region" aria-label="{e(caption)}"><table>'
            f'<caption>{e(caption)}</caption><thead><tr>' + "".join(f'<th scope="col">{e(h)}</th>' for h in headers)
            + "</tr></thead><tbody>" + body + "</tbody></table></div>")


def target_card(target):
    title = " / ".join(target[k] for k in ("application", "environment", "target"))
    progress = target["progress"]
    summary = "<p>No registered delivery steps; these events are not acceptance.</p>"
    steps = ""
    if progress is not None:
        counts = Counter(row["state"] for row in progress["steps"])
        summary = '<p class="summary">' + " ".join(badge(state) + f" {counts[state]}" for state in sorted(counts)) + "</p>"
        next_read = progress["nextReadback"]
        summary += (f'<p>Next readback: <b>{e(next_read["name"])}</b> · {e(next_read["action"])}</p>' if next_read
                    else "<p>Registered readbacks are currently passing. Not deployment authorization.</p>")
        rows = []
        for row in progress["steps"]:
            state = badge(row["state"])
            if row["state"] == "stale":
                state += f'<small>Last: {e(row["reportedOutcome"])}</small>'
            trace = '<details><summary>Original evidence IDs</summary><dl>' + "".join(
                f'<dt>{e(label)}</dt><dd><code>{e(row[key])}</code></dd>' for label, key in
                (("Request", "requestId"), ("Manifest", "manifestDigest"), ("Artifact", "artifactSha256"), ("Receipt", "receiptSha256")) if key in row) + "</dl></details>"
            if row.get("nextAction"):
                trace += f'<small>{e(row["nextAction"])} · {e(row["coverage"])}</small>'
            rows.append((state, f'<strong>{e(row["component"])} / {e(row["phase"])}</strong><small>{e(row["name"])}</small>',
                         e(row["owner"]) + f'<small>{e(row["source"])}</small>',
                         e(utc(row["observedAt"])) if "observedAt" in row else "Not verified", trace))
        steps = table("Independent readbacks", ("State", "Stage", "Owner / source", "Observed UTC", "Trace"), rows, "No steps")

    sources = []
    for source in target["sources"]:
        original = original_reference(source["reference"])
        interval = (f'{e(utc(source["from"]))}<small>to {e(utc(source["through"]))}</small>'
                    if source["from"] is not None else "Not observed")
        sources.append((e(source["id"]) + f'<small>{e(source["kind"])} · {e(source["owner"])}</small>', badge(source["coverage"]),
                        interval, f'{e(source["eventsInWindow"])} events · {e(source["conflictingEvents"])} conflicts', original))
    events = [(e(utc(event["at"])), e(event["source"]) + f'<small><code>{e(event["eventId"])}</code></small>',
               e(event["component"]) + " / " + e(event["phase"]), badge(event["outcome"]) +
               (f'<small>{e(event["failureClass"])}</small>' if event["failureClass"] else ""),
               e(event["candidateBinding"]) + (f'<small>{e(event["step"])} · <code>{e(event["requestId"])}</code></small>' if "step" in event else "") +
               (f'<small>Correlation: <code>{e(event["correlationId"])}</code></small>' if event["correlationId"] else ""))
              for event in target["events"]]
    revision = ('<p class="revision">Expected source revision: <code>' + e(target["sourceRevision"]) + "</code></p>"
                if target["sourceRevision"] else "")
    return ('<section class="card"><h2>' + e(title) + '</h2><p>Registered candidate: <b>' + e(target["candidateVersion"] or "Unbound")
            + '</b> (not necessarily active)</p>' + revision + summary + steps
            + table("Source coverage", ("Source / owner", "Coverage", "Observed range UTC", "Events", "Original"), sources, "No sources")
            + table("Events in selected window (diagnostic only)", ("UTC", "Source / event", "Phase", "Outcome", "Binding / correlation"), events,
                    "No supplied events in this window; this does not establish health.") + "</section>")


CSS = """*{box-sizing:border-box}body{margin:0;background:#f1f4f8;color:#172a3b;font:15px/1.5 system-ui,sans-serif}main{max-width:1160px;margin:auto;padding:24px}h1{font-size:1.8rem;margin:.3em 0}h2{margin:0;font-size:1.2rem}p{margin:.65em 0}.notice{border-left:4px solid #195c93;padding:10px 14px;background:#e5eef6}.card{background:#fff;border:1px solid #d8e1e9;border-radius:14px;padding:20px;margin:20px 0}.summary{display:flex;flex-wrap:wrap;gap:8px;align-items:center}.badge{display:inline-block;padding:3px 9px;border-radius:14px;font-weight:650;white-space:nowrap}.positive{background:#e0f2e9;color:#174f37}.negative{background:#fce7e7;color:#922b2b}.neutral{background:#fff0d3;color:#664600}.table-wrap{overflow:auto;margin-top:18px}table{width:100%;border-collapse:collapse;min-width:610px;text-align:left}caption{font-size:1.05rem;font-weight:700;text-align:left;margin-bottom:8px}th,td{padding:10px;border-bottom:1px solid #e1e8ed;vertical-align:top}th{color:#314c62;background:#f5f8fa}small{display:block;color:#4a6174}a{color:#0d5b99}code{word-break:break-all;font-size:.82rem}dl{margin:8px 0}dd{margin:0 0 8px;max-width:240px}summary{cursor:pointer}a:focus-visible,summary:focus-visible,.table-wrap:focus-visible{outline:3px solid #235e9b;outline-offset:3px}@media(max-width:600px){main{padding:12px}.card{padding:12px}h1{font-size:1.5rem}}"""


def render_html(view):
    kind = "Synthetic demonstration" if view["dataKind"] == "synthetic" else "Protected operator view"
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">'
            '<title>Delivery monitor</title><style>' + CSS + '</style></head><body><main><header><h1>Delivery monitor</h1><p><strong>' + e(kind) + "</strong></p>"
            '<p>Observation window (UTC): ' + e(utc(view["window"]["start"])) + ' to ' + e(utc(view["window"]["end"])) + '</p><p>Rendered at: '
            + e(utc(view["asOf"])) + '</p><p class="notice">Read only. Source records are caller-supplied redacted observations, not authorization. '
            'An empty timeline or successful operation does not prove current health. No automatic refresh or deployment.</p></header>'
            + "".join(target_card(target) for target in view["targets"]) + "</main></body></html>\n")
