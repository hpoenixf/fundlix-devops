"""Independent readback display over existing trusted delivery receipts."""
import re
from .deploy_protocol import Block, need, shape, matches, SHA, artifact

# These are read-only status rows for an existing trusted adapter, not a new
# authorization, receipt-ingestion, or release-gating protocol. The caller
# must independently authenticate each producer and the original registration.
# Sixteen target checks, optional diagnostics and the original settlement.
MAX_READBACKS = 18
_PROGRESS_STEP = {"name", "requestId", "manifestDigest", "artifact", "maximumAgeSeconds"}
_PROGRESS_OBSERVATION = {"requestId", "manifestDigest", "artifact", "receiptSha256", "observedAt", "outcome"}
_PROGRESS_NAME = re.compile(r"[a-z][a-z0-9-]{0,63}\Z")


def _timestamp(value):
    return type(value) is int and 0 <= value < 2**53


def delivery_progress(registered_steps, readbacks, *, now):
    """Project independently bound original readbacks without performing an effect.

    Each step has its own exact request, target manifest and deployable
    artifact of one source repository/revision. The installed operator supplies the ordered steps and their
    freshness policies (None for immutable results). Readbacks come only from
    already verified native observers; their observedAt is the time of the
    original observation, not the time this summary is rendered. No caller
    assertion, matching digest, or all-pass summary authorizes a transition.

    Preserve every independent result, even when another readback is missing,
    stale or conflicted. The only suggested next action is to inspect the
    exact original evidence. Raw receipt content and private bindings are not
    echoed; this remains a protected operator-side projection by default.
    """
    need(type(registered_steps) is list and 0 < len(registered_steps) <= MAX_READBACKS
         and type(readbacks) is dict and _timestamp(now), "PROGRESS_INPUT_INVALID")
    names, source = [], None
    for expected in registered_steps:
        need(shape(expected, _PROGRESS_STEP) and matches(_PROGRESS_NAME, expected["name"])
             and matches(SHA, expected["requestId"]) and matches(SHA, expected["manifestDigest"])
             and (expected["maximumAgeSeconds"] is None or
                  (_timestamp(expected["maximumAgeSeconds"]) and expected["maximumAgeSeconds"] > 0)),
             "PROGRESS_REGISTRATION_INVALID")
        try:
            artifact(expected["artifact"])
        except Block:
            raise Block("PROGRESS_REGISTRATION_INVALID") from None
        candidate_source = (expected["artifact"]["repositoryId"], expected["artifact"]["revision"])
        if source is None:
            source = candidate_source
        need(source == candidate_source, "PROGRESS_SOURCE_REVISION_MISMATCH")
        names.append(expected["name"])
    need(len(set(names)) == len(names) and set(readbacks) <= set(names), "PROGRESS_BINDING_INVALID")

    rows, next_readback = [], None
    for expected in registered_steps:
        name = expected["name"]
        row = {"name": name, "requestId": expected["requestId"],
               "manifestDigest": expected["manifestDigest"],
               "artifactSha256": expected["artifact"]["digest"]["value"],
               "revision": expected["artifact"]["revision"]}
        observation = readbacks.get(name)
        if observation is None:
            state = "missing"
        elif not (shape(observation, _PROGRESS_OBSERVATION)
                  and all(observation[k] == expected[k] for k in ("requestId", "manifestDigest", "artifact"))
                  and matches(SHA, observation["receiptSha256"])
                  and _timestamp(observation["observedAt"]) and observation["observedAt"] <= now
                  and (observation["outcome"] in ("pass", "fail", "pending", "unknown")
                       or observation["outcome"] == "superseded" and expected["maximumAgeSeconds"] is not None)):
            # Do not echo wrong identities, malformed records or source diagnostics.
            state = "conflict"
        else:
            row.update(observedAt=observation["observedAt"],
                       receiptSha256=observation["receiptSha256"], reportedOutcome=observation["outcome"])
            age = expected["maximumAgeSeconds"]
            state = ("stale" if age is not None and observation["outcome"] != "superseded"
                     and now - observation["observedAt"] > age
                     else observation["outcome"])
        row["state"] = state
        rows.append(row)
        if state != "pass" and next_readback is None:
            next_readback = {"name": name, "action": "inspect-original-failure" if state == "fail"
                             else "inspect-selected-generation" if state == "superseded"
                             else "read-original-evidence"}

    return {"schema": "deploy-readback-progress@1", "steps": rows,
            "allCurrentAndPassing": next_readback is None, "authorizesMutation": False, "nextReadback": next_readback}
