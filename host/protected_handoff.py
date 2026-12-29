"""Control checkout only. Join approved registration and independent preflight.

Every callback is installed by the protected operator. No signing key, request
store, runner, receiver call or deployment permission belongs in this module.
"""
from copy import deepcopy
from subprocess import TimeoutExpired

from host.delivery import reference
from host.github_registration import check_packet
from protocol import activation_contract as contract
from protocol.deploy_protocol import SHA, canonical, digest, manifest, matches, need, shape


def _bind(target, packet, intent):
    need(reference(intent) == packet and intent["target"] == target["target"]
         and intent["manifestDigest"] == manifest(target) and contract.bound(target, intent)
         and intent["artifact"]["repositoryId"] == target["repositoryId"]
         and (intent["operation"] in contract.PRODUCT_OPERATIONS
              or matches(SHA, intent["plan"]["expectedActivationSha256"])), "HANDOFF_BINDING_CHANGED")


def signing_scope(target, packet, registration, preflight, now):
    """Recheck these authenticated records inside the signer's atomic issue-once operation."""
    need(shape(registration, {"intent", "runId", "runAttempt", "approved"})
         and registration["approved"] is True
         and all(type(registration[k]) is int and registration[k] > 0 for k in ("runId", "runAttempt")),
         "HANDOFF_APPROVAL_REQUIRED")
    intent = registration["intent"]
    _bind(target, packet, intent)
    expected = dict(reference=packet, runId=registration["runId"], runAttempt=registration["runAttempt"],
                    target=intent["target"], manifestDigest=intent["manifestDigest"], artifact=intent["artifact"],
                    generation=intent["generation"], activationSha256=intent["plan"]["expectedActivationSha256"],
                    result="pass")
    need(shape(preflight, set(expected) | {"observedAt", "evidenceSha256"})
         and canonical({k: preflight[k] for k in expected}) == canonical(expected)
         and matches(SHA, preflight["evidenceSha256"]), "HANDOFF_PREFLIGHT_UNPROVEN")
    observed = preflight["observedAt"]
    need(type(now) is int and type(observed) is int and intent["issuedAt"] <= observed <= now < intent["expiresAt"]
         and now - observed <= intent["plan"]["policy"]["freshnessSeconds"], "HANDOFF_EVIDENCE_STALE")
    return digest([registration, preflight])


def read_handoff(packet, *, target, read_status):
    """Read the original signing result. Only an authoritative 'absent' can allow a first issue."""
    check_packet(packet)
    try:
        result = read_status(packet["requestId"])
    except (OSError, TimeoutExpired):
        return "unknown"
    if result is None:
        return "unknown"  # reserved, interrupted or unavailable
    if result == "absent":
        return "absent"
    need(shape(result, {"intent", "verification"}), "HANDOFF_RECEIPT_INVALID")
    _bind(target, packet, result["intent"])
    contract.authority(target, result["intent"], result["verification"])
    return "signed"


def continue_handoff(packet, *, target, resolve_registration, verified_preflight, sign_once, read_status, clock):
    """A notification supplies only the existing reference. A missed event uses the same entry point."""
    packet = deepcopy(packet)
    prior = read_handoff(packet, target=target, read_status=read_status)
    if prior != "absent":
        return prior
    rid = packet["requestId"]
    registration = deepcopy(resolve_registration(rid))
    preflight = deepcopy(verified_preflight(rid))
    if registration is None or preflight is None:
        return "pending"
    scope = signing_scope(target, packet, registration, preflight, clock())
    try:
        # The owner re-resolves and compares the scope under its existing
        # one-per-request guard. The callback cannot be asked to sign arbitrary bytes.
        sign_once(rid, scope)
    except (OSError, TimeoutExpired):
        pass  # A lost acknowledgement can only be resolved by independent readback.
    outcome = read_handoff(packet, target=target, read_status=read_status)
    return "unknown" if outcome == "absent" else outcome
