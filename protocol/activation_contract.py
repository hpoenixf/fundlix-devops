"""Strict next-generation delivery identities; no transport, host, or issuer.

Pure validation used by the existing Ledger and Delivery. An observation is
supplied by an independently installed reader, not fabricated from intent.
No live release issuer is enrolled by this source candidate.
"""
if __package__:
    from .deploy_protocol import KEY, REV, SHA, artifact, canonical, digest, matches, need, shape, manifest
else:
    from deploy_protocol import KEY, REV, SHA, artifact, canonical, digest, matches, need, shape, manifest

PRODUCT_OPERATIONS = ("evaluate", "publish-release")
HOST_OPERATIONS = ("deploy", "rollback", "configure", "restart")
TARGET_FIELDS = {"kind", "resourceRefs", "providerRefs", "authorityKeySha256", "operations", "capacityRef", "costScopeRef"}
PLAN_FIELDS = {"version", "tree", "releaseProofSha256", "configSha256",
               "migrationSha256", "rollbackSha256", "expectedActivationSha256"}
ACTIVATION_FIELDS = {"schema", "target", "manifestDigest", "environment", "kind", "generation",
                     "artifact", "version", "tree", "configSha256", "migrationSha256",
                     "instanceSha256"}
AUTHORITY_FIELDS = {"schema", "authorityRef", "intentSha256", "statementSha256",
                    "signatureSha256", "signatureVerified", "namespace", "keySha256"}


def target_v2(target):
    allowed = HOST_OPERATIONS + (PRODUCT_OPERATIONS if target["kind"] == "application" else ())
    need(target["kind"] in ("application", "executor") and matches(SHA, target["authorityKeySha256"])
         and matches(KEY, target["capacityRef"])
         and (target["costScopeRef"] is None or matches(KEY,target["costScopeRef"]))
         and type(target["resourceRefs"]) is list and 0 < len(target["resourceRefs"]) <= 16
         and all(matches(KEY, x) for x in target["resourceRefs"])
         and len(set(target["resourceRefs"])) == len(target["resourceRefs"])
         and type(target["providerRefs"]) is list and len(target["providerRefs"]) <= 16
         and all(matches(KEY, x) for x in target["providerRefs"])
         and len(set(target["providerRefs"])) == len(target["providerRefs"])
         and type(target["operations"]) is list and 0 < len(target["operations"]) <= len(allowed)
         and all(type(x) is str and x in allowed for x in target["operations"])
         and len(set(target["operations"])) == len(target["operations"])
         and ("rollback" in target["operations"]) == target["rollback"]
         and not set(target["acceptanceChecks"]) & {"business", "evaluation", "diagnostics"},
         "TARGET_V2_INVALID")


def evaluation_policy(value):
    keys = {"mode", "location", "providerRef", "planSha256", "expectedTotal"}
    need(shape(value, keys) and value["mode"] in ("off", "advisory", "required")
         and value["location"] in ("none", "local", "server", "external"), "EVALUATION_POLICY_INVALID")
    if value["location"] == "none":
        need(value["mode"] != "required" and all(value[k] is None for k in keys - {"mode", "location"}),
             "EVALUATION_POLICY_INVALID")
    else:
        need(matches(KEY, value["providerRef"]) and matches(SHA, value["planSha256"])
             and type(value["expectedTotal"]) is int and 0 < value["expectedTotal"] <= 100000,
             "EVALUATION_POLICY_INVALID")


def plan_v2(plan):
    need(plan["kind"] in ("application", "executor") and matches(KEY, plan["version"])
         and matches(REV, plan["tree"]) and all(matches(SHA, plan[k]) for k in PLAN_FIELDS -
                   {"version", "tree", "expectedActivationSha256"})
         and (plan["expectedActivationSha256"] is None or matches(SHA, plan["expectedActivationSha256"])),
         "PLAN_V2_INVALID")


def product_plan(intent):
    """Only a signed, independently selected operation can use the non-host path."""
    plan = intent["plan"]
    required, evaluation = plan["requirements"], plan["policy"]["evaluation"]
    need(plan["kind"] == "application" and intent["generation"] == 0
         and plan["expectedActivationSha256"] is None and type(required) is dict
         and set(required) <= {"deploy", "evaluate"}
         and all(shape(v, {"requestId", "sha256"}) and all(matches(SHA, x) for x in v.values())
                 for v in required.values()), "PRODUCT_PLAN_INVALID")
    if intent["operation"] == "evaluate":
        need(not required and evaluation["mode"] != "off" and evaluation["location"] != "none",
             "EVALUATION_DISABLED")
    else:
        need(("evaluate" in required) == (evaluation["mode"] == "required"), "EVALUATION_POLICY_MISMATCH")


def bound(target, intent):
    new = intent.get("plan", {}).get("schema") == "delivery-plan@2"
    need(new == (target["schema"] == "deploy-target@2"), "PROTOCOL_VERSION_MISMATCH")
    if new:
        need(intent["plan"]["kind"] == target["kind"], "TARGET_KIND_CHANGED")
        need(intent["operation"] in target["operations"], "OPERATION_UNREGISTERED")
        provider = intent["plan"]["policy"]["evaluation"]["providerRef"]
        need(provider is None or provider in target["providerRefs"], "EVALUATION_PROVIDER_UNREGISTERED")
    return new


def authority(target, intent, report):
    # Only the installed authority reader can derive this from a verified
    # signature and independently enrolled key. A boolean/CLI exit is not it.
    # This candidate intentionally recognizes synthetic authority only.
    need(shape(report, AUTHORITY_FIELDS) and report["schema"] == "deploy-authorization@1"
         and report["authorityRef"] == target["authorityRef"] and report["keySha256"] == target["authorityKeySha256"]
         and report["intentSha256"] == report["statementSha256"] == digest(intent)
         and all(matches(SHA, report[k]) for k in ("statementSha256", "signatureSha256"))
         and report["signatureVerified"] is True and report["namespace"] == "synthetic-fixture",
         "VERIFIED_AUTHORIZATION_REQUIRED")
    return canonical(report)


def activation(target, intent, actual, generation):
    plan = intent["plan"]
    need(shape(actual, ACTIVATION_FIELDS) and actual["schema"] == "deploy-activation@1"
         and actual["target"] == target["target"] and actual["manifestDigest"] == manifest(target)
         and actual["environment"] == target["environment"] and actual["kind"] == plan["kind"]
         and type(actual["generation"]) is int and actual["generation"] == generation
         and actual["artifact"] == intent["artifact"]
         and all(actual[k] == plan[k] for k in ("version", "tree", "configSha256", "migrationSha256"))
         and matches(SHA, actual["instanceSha256"]), "ACTIVATION_IDENTITY_UNPROVEN")
    artifact(actual["artifact"])
    return digest(actual)


def effect(target, intent, current):
    """Before a claim, distinguish byte, configuration and process operations."""
    plan = intent["plan"]
    need(plan["expectedActivationSha256"] == digest(current), "PREDECESSOR_ACTIVATION_CHANGED")
    same = current["artifact"] == intent["artifact"]
    same_source = all(current[k] == plan[k] for k in ("version", "tree", "migrationSha256"))
    same_config = current["configSha256"] == plan["configSha256"]
    op = intent["operation"]
    if op == "configure":
        need(same and same_source and not same_config, "CONFIGURATION_EFFECT_INVALID")
    elif op == "restart":
        need(same and same_source and same_config, "RESTART_EFFECT_INVALID")
    elif same:
        need(op == "deploy" and same_source and same_config, "EXPLICIT_CHANGE_REQUIRED")
    return op not in ("deploy",) or not same


def evaluation_receipt(settings, report):
    need(shape(report, {"state", "evidenceSha256", "observedAt", "releaseEligible"})
         and report["releaseEligible"] is False, "EVALUATION_RECEIPT_INVALID")
    mode, location = settings["mode"], settings["location"]
    if location == "none":
        allowed = {"not_configured"}
    elif mode == "off":
        allowed = {"not_requested"}
    else:
        allowed = {"pending", "unknown", "fail", "unverified"}
    need(type(report["state"]) is str and report["state"] in allowed, "EVALUATION_RECEIPT_INVALID")
    if report["evidenceSha256"] is None:
        need(report["observedAt"] is None and report["state"] not in ("fail", "unverified"), "EVALUATION_RECEIPT_INVALID")
    else:
        need(matches(SHA, report["evidenceSha256"]) and type(report["observedAt"]) is int
             and report["observedAt"] >= 0 and report["state"] in ("fail", "unverified"), "EVALUATION_RECEIPT_INVALID")


def evaluate(intent, actual, *, now, source=None):
    """Registered independent reader only. No producer/admission/dispatch.

    A synthetic verified statement is evidence, not permission. Its counts
    must match the independently fixed denominator as well as policy. No real
    issuer is registered here, so even passing synthetic evidence is unverified
    for release, and a required policy remains unresolved.
    """
    settings = intent["plan"]["policy"]["evaluation"]
    mode, location = settings["mode"], settings["location"]
    def result(state, evidence=None, observed=None):
        return dict(state=state, evidenceSha256=evidence, observedAt=observed, releaseEligible=False)
    if location == "none":
        return result("not_configured")
    if mode == "off":
        return result("not_requested")
    if source is None:
        return result("pending")
    from .acceptance_evidence import inspect_independent_evidence
    try:
        raw, registration, verifier = source(settings["providerRef"])
        expected = registration["binding"]
        target_candidate = dict(revision=intent["artifact"]["revision"], tree=intent["plan"]["tree"],
                                artifactSha256=intent["artifact"]["digest"]["value"])
        need(registration["requestId"] == digest(["native-origin@1", intent["origin"]])
             and registration["manifestDigest"] == intent["manifestDigest"]
             and registration["artifact"] == intent["artifact"]
             and expected["candidate"] == target_candidate and expected["environment"] == actual["environment"]
             and expected["activationSha256"] == digest(actual)
             and expected["planSha256"] == settings["planSha256"], "EVALUATION_BINDING_CHANGED")
        verified = inspect_independent_evidence(raw, registration, verify=verifier, now=now)
        summary = verified.summary()
        counts = summary["counts"]
        need(counts["total"] == settings["expectedTotal"], "EVALUATION_DENOMINATOR_CHANGED")
        passing = (verified.policy_satisfied and
                   100 * counts["qualified"] >= intent["plan"]["policy"]["minimumPassPercent"] * counts["total"])
        return result("unverified" if passing else "fail", summary["receiptSha256"], verified.observed_at)
    except Exception:
        return result("unknown")
