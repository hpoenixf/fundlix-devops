"""Offline deploy protocol experiment. No network, commands, keys, or adapters.

Only the embedding trusted operation plane may supply `authority_check` and
`receipt_check`. This module does not authenticate user JSON, GitHub, or a host.
"""
import hashlib
import json
import re
import sqlite3
from pathlib import Path
from contextlib import contextmanager

KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
SHA = re.compile(r"[0-9a-f]{64}\Z")
REV = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})\Z")
MANIFEST = {"schema", "target", "environment", "repositoryId", "authorityRef", "adapterRef", "acceptanceChecks", "rollback"}
REQUEST = {"target", "manifestDigest", "operation", "origin", "artifact", "generation", "issuedAt", "expiresAt"}
ORIGIN = {"issuer", "repositoryId", "eventId"}
EVIDENCE = {"receiptId", "requestId", "manifestDigest", "artifact", "phase", "outcome", "checks"}
PHASES = {
    "claimed": {"installed", "observe-only", "blocked"},
    "installed": {"switched", "observe-only", "blocked"},
    "switched": {"accepted", "observe-only", "blocked"},
    "observe-only": {"installed", "switched", "accepted", "blocked"},
    "accepted": set(), "blocked": set(),
}


class Block(ValueError):
    """Stable reason code only; no source payload."""


def need(ok, code):
    if not ok:
        raise Block(code)


def shape(item, keys):
    return type(item) is dict and set(item) == keys


def matches(rule, value):
    return type(value) is str and rule.fullmatch(value) is not None


def canonical(value):
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":"), sort_keys=True)


def digest(value):
    return hashlib.sha256(canonical(value).encode("ascii")).hexdigest()


def artifact(value):
    need(shape(value, {"repositoryId", "revision", "digest"}) and matches(KEY, value["repositoryId"])
         and matches(REV, value["revision"]) and shape(value["digest"], {"algorithm", "value"})
         and value["digest"]["algorithm"] == "sha256" and matches(SHA, value["digest"]["value"]), "ARTIFACT_INVALID")
    return value


def contract():
    if __package__:
        from . import activation_contract
    else:
        import activation_contract
    return activation_contract


def bound_contract(target, intent):
    # Unplanned RC2 helpers load this file in isolation; they never accept the new schema.
    if target["schema"] == "deploy-target@2" or intent.get("plan", {}).get("schema") == "delivery-plan@2":
        return contract().bound(target, intent)
    return False


def manifest(value):
    new = type(value) is dict and value.get("schema") == "deploy-target@2"
    need(shape(value, MANIFEST | (contract().TARGET_FIELDS if new else set())) and value["schema"] in ("deploy-target@1", "deploy-target@2") and all(
        matches(KEY, value[k]) for k in ("target", "environment", "repositoryId", "authorityRef", "adapterRef"))
        and type(value["rollback"]) is bool, "MANIFEST_INVALID")
    checks = value["acceptanceChecks"]
    need(type(checks) is list and 0 < len(checks) <= 16 and all(matches(KEY, s) for s in checks)
         and len(set(checks)) == len(checks), "MANIFEST_INVALID")
    if new:
        contract().target_v2(value)
    return digest(value)


# These are validation bounds, not the operational settings. Those travel in
# the exact reviewed intent and survive a receiver restart with its claim.
LIMITS = {
    "timeoutSeconds": (1, 60), "observationAttempts": (1, 5),
    "minimumPassPercent": (1, 100), "freshnessSeconds": (1, 86400),
    "budgetMicros": (0, 10**12), "rateMicrosPerSecond": (0, 10**8),
}
CHANGES = {"configuration": ("policy",), "migration": ("schema", "journal"), "qualification": ("qualified",)}


def required_checks(target, intent):
    plan = intent.get("plan")
    if plan is None:
        return set(target["acceptanceChecks"])
    if plan["schema"] == "delivery-plan@2":
        return set(target["acceptanceChecks"])
    if plan["kind"] in CHANGES:
        return set(CHANGES[plan["kind"]])
    return set(target["acceptanceChecks"]) | set(plan["policy"]["optionalChecks"])


def policy(value):
    new = type(value) is dict and value.get("schema") == "delivery-policy@2"
    need(shape(value, set(LIMITS) | {"schema", "optionalChecks"} | ({"evaluation"} if new else set())) and value["schema"] in ("delivery-policy@1", "delivery-policy@2")
         and all(type(value[k]) is int and lo <= value[k] <= hi for k, (lo, hi) in LIMITS.items())
         and value["optionalChecks"] in ([], ["diagnostics"]), "POLICY_INVALID")
    if new:
        need(value["optionalChecks"] == [], "POLICY_V2_INVALID")
        contract().evaluation_policy(value["evaluation"])
    return digest(value)


def validate_request(request, *, planned=False):
    if planned and type(request) is dict and "plan" in request:
        plan = request["plan"]
        new = type(plan) is dict and plan.get("schema") == "delivery-plan@2"
        need(shape(plan, {"schema", "kind", "reviewSha256", "transportSha256", "policy"} | (contract().PLAN_FIELDS if new else set()))
             and plan["schema"] in ("delivery-plan@1", "delivery-plan@2") and plan["kind"] in ("application", "executor", *CHANGES)
             and matches(SHA, plan["reviewSha256"]) and matches(SHA, plan["transportSha256"]), "PLAN_INVALID")
        policy(plan["policy"])
        need((plan["policy"]["schema"] == "delivery-policy@2") == new, "PROTOCOL_VERSION_MISMATCH")
        if new:
            contract().plan_v2(plan)
        operations = ("deploy", "rollback", "configure", "restart") if new else (("apply",) if plan["kind"] in CHANGES else ("deploy", "rollback"))
        keys = REQUEST | {"plan"}
    else:
        operations = ("deploy", "rollback")
        keys = REQUEST
    need(shape(request, keys) and matches(KEY, request["target"]) and matches(SHA, request["manifestDigest"])
         and request["operation"] in operations and shape(request["origin"], ORIGIN)
         and all(matches(KEY, v) for v in request["origin"].values()), "INTENT_INVALID")
    need(all(type(request[k]) is int and request[k] >= 0 for k in ("generation", "issuedAt", "expiresAt"))
         and 0 < request["expiresAt"] - request["issuedAt"] <= 900, "INTENT_INVALID")
    artifact(request["artifact"])


def release_source(intent):
    """Policy can evolve independently of the pinned source and effective bytes."""
    plan = intent["plan"]
    source = [plan["kind"], intent["artifact"], plan["reviewSha256"], plan["transportSha256"]]
    if plan["schema"] == "delivery-plan@2":
        source += [plan[k] for k in ("version", "tree", "releaseProofSha256")]
    return digest(source)


class Ledger:
    def __init__(self, path, *, read_only=False):
        # Caller provides a private local state path. SDK/remote adapters are deliberately out of scope.
        name = Path(path).as_uri() + "?mode=ro" if read_only else path
        self.db = sqlite3.connect(name, uri=read_only, timeout=2, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        try:
            if read_only:
                self.db.execute("PRAGMA query_only=ON")
                self.db.execute("BEGIN")  # One coherent snapshot, no bootstrap or schema changes.
                need(self.db.execute("PRAGMA user_version").fetchone()[0] == 3, "VERSIONED_LEDGER_REQUIRED")
                return
            with self.write():
                version = self.db.execute('PRAGMA user_version').fetchone()[0]
                existing = self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone()
                # Do not assign acceptance to an older fixture that never recorded it.
                need(version in (0, 3) and not (version == 0 and existing), 'FRESH_OR_VERSIONED_FIXTURE_LEDGER_REQUIRED')
                self.db.execute("""CREATE TABLE IF NOT EXISTS targets (id TEXT PRIMARY KEY, manifest TEXT NOT NULL,
                    generation INTEGER NOT NULL, active TEXT NOT NULL, active_accepted INTEGER NOT NULL,
                    previous TEXT, previous_eligible INTEGER NOT NULL)""")
                self.db.execute("""CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, intent TEXT NOT NULL,
                    target TEXT NOT NULL, phase TEXT NOT NULL, installed INTEGER NOT NULL, switched INTEGER NOT NULL, outcome TEXT)""")
                self.db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_active_target ON requests(target)
                    WHERE phase NOT IN ('accepted','blocked')""")
                self.db.execute('CREATE TABLE IF NOT EXISTS receipts (id TEXT PRIMARY KEY, row TEXT NOT NULL)')
                self.db.execute('''CREATE TABLE IF NOT EXISTS observations (
                    request TEXT NOT NULL, evidence TEXT NOT NULL, PRIMARY KEY (request, evidence))''')
                self.db.execute("CREATE INDEX IF NOT EXISTS observation_tail ON observations(request)")
                self.db.execute("""CREATE TABLE IF NOT EXISTS release_bindings (
                    target TEXT NOT NULL, generation INTEGER NOT NULL, kind TEXT NOT NULL,
                    activation TEXT NOT NULL, source TEXT NOT NULL, PRIMARY KEY(target, generation))""")
                self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS activation_origin ON release_bindings(activation)")
                self.db.execute("""CREATE TABLE IF NOT EXISTS notifications (
                    request TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, confirmed INTEGER NOT NULL)""")
                self.db.execute("""CREATE TABLE IF NOT EXISTS receiver_timing (
                    request TEXT NOT NULL, stage TEXT NOT NULL, calls INTEGER NOT NULL, elapsed_ms INTEGER NOT NULL,
                    PRIMARY KEY(request, stage))""")
                self.db.execute("""CREATE TABLE IF NOT EXISTS actual_activations (
                    target TEXT NOT NULL,generation INTEGER NOT NULL,observation TEXT NOT NULL,origin TEXT NOT NULL UNIQUE,
                    PRIMARY KEY(target,generation))""")
                self.db.execute("""CREATE TABLE IF NOT EXISTS intake_authorizations (
                    request TEXT PRIMARY KEY, verification TEXT NOT NULL)""")
                self.db.execute('PRAGMA user_version=3')
        except BaseException:
            self.db.close()
            raise

    def close(self):
        self.db.close()

    @contextmanager
    def write(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.rollback()
            raise
        else:
            self.db.commit()

    def enroll_fixture(self, target, active, *, verified_baseline=False, baseline=None, activation=None, baseline_authorization=None):
        # Synthetic bootstrap only, not an enrollment API or policy migration.
        target_hash = manifest(target)
        need(artifact(active)["repositoryId"] == target["repositoryId"], "SOURCE_UNAUTHORIZED")
        need(verified_baseline is True, "BASELINE_ACCEPTANCE_REQUIRED")
        with self.write():
            self.db.execute("INSERT INTO targets VALUES (?,?,0,?,1,NULL,0)", (target["target"], target_hash, canonical(active)))
            if baseline is not None:
                validate_request(baseline, planned=True)
                need("plan" in baseline and baseline["operation"] == "deploy" and baseline["generation"] == 0
                     and baseline["manifestDigest"] == target_hash and baseline["target"] == target["target"]
                     and baseline["artifact"] == active, "BASELINE_BINDING_MISMATCH")
                if bound_contract(target, baseline):
                    need(baseline["plan"]["expectedActivationSha256"] is None
                         and baseline["plan"]["policy"]["evaluation"]["mode"] != "required", "BASELINE_BINDING_MISMATCH")
                    checked = contract().authority(target, baseline, baseline_authorization)
                    self.db.execute("INSERT INTO intake_authorizations VALUES (?,?)",
                                    (digest(["native-origin@1", baseline["origin"]]), checked))
                    observed = contract().activation(target, baseline, activation, 0)
                    self.db.execute("INSERT INTO actual_activations VALUES (?,?,?,?)", (target["target"], 0, canonical(activation), digest(["native-origin@1", baseline["origin"]])))
                else:
                    observed = None
                self._bind_release(baseline, 0, observed)
            else:
                need(target["schema"] != "deploy-target@2", "BASELINE_BINDING_MISMATCH")
        return target_hash

    def _bind_release(self, intent, generation, observed=None):
        activation = observed or digest(["native-origin@1", intent["origin"]])
        if generation == 0:
            need(self.lookup(activation) is None and not self._is_activation(activation), "ENROLLMENT_ORIGIN_USED")
        self.db.execute("INSERT INTO release_bindings VALUES (?,?,?,?,?)",
                        (intent["target"], generation, intent["plan"]["kind"], activation, release_source(intent)))

    def _is_activation(self, rid):
        return self.db.execute("SELECT 1 FROM release_bindings WHERE activation=?", (rid,)).fetchone() is not None

    def release_binding(self, target, generation):
        row = self.db.execute("""SELECT kind, activation, source FROM release_bindings
                                 WHERE target=? AND generation=?""", (target["target"], generation)).fetchone()
        return dict(row) if row else None

    def reusable(self, target, intent):
        """Only the current or one rollback-eligible previous generation can reuse its source."""
        if intent["operation"] == "apply":
            return False
        live = self.checkpoint(target)
        rollback = intent["operation"] == "rollback"
        if live["generation"] != intent["generation"] or live["previous" if rollback else "active"] != intent["artifact"]:
            return False
        generation = live["generation"] - int(rollback)
        if rollback and target["schema"] == "deploy-target@2":
            prior = self.rollback_activation(target, live, intent)
            generation = prior["generation"]
        saved = self.release_binding(target, generation)
        if saved is None:  # A legacy fixture never recorded provenance. Require full verification.
            return False
        need(saved["source"] == release_source(intent), "RELEASE_PROVENANCE_CHANGED")
        return True

    def lookup(self, request_id):
        # A state read does not authorize read access; the embedding operator is responsible for access scope.
        row = self.db.execute("SELECT id,phase,outcome FROM requests WHERE id=?", (request_id,)).fetchone()
        return None if row is None else dict(requestId=row["id"], phase=row["phase"], outcome=row["outcome"])

    def original(self, target, request_id):
        """Protected receiver readback. Never reconstruct an intent from current policy."""
        row = self.db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
        need(row and row["target"] == target["target"], "ORIGINAL_REQUEST_REQUIRED")
        intent = json.loads(row["intent"])
        need(intent["manifestDigest"] == manifest(target), "TARGET_BINDING_CHANGED")
        return dict(intent=intent, installed=bool(row["installed"]), switched=bool(row["switched"]),
                    **self.lookup(request_id))

    def rollback_activation(self, target, live, intent):
        need(live["previous"] == intent["artifact"], "PREVIOUS_RELEASE_UNVERIFIED")
        for row in self.db.execute("SELECT observation FROM actual_activations WHERE target=? AND generation<? ORDER BY generation DESC",
                                   (target["target"], live["generation"])):
            prior = json.loads(row[0])
            if prior["artifact"] == live["previous"]:
                need(all(prior[k] == intent["plan"][k] for k in ("version", "tree", "configSha256", "migrationSha256")),
                     "ROLLBACK_ACTIVATION_CHANGED")
                return prior
        raise Block("PREVIOUS_RELEASE_UNVERIFIED")

    def current_activation(self, target, generation):
        row = self.db.execute("SELECT observation FROM actual_activations WHERE target=? AND generation=?",
                              (target["target"], generation)).fetchone()
        need(row is not None, "ACTIVATION_OBSERVATION_REQUIRED")
        return json.loads(row[0])

    def authorization(self, rid):
        row = self.db.execute("SELECT verification FROM intake_authorizations WHERE request=?", (rid,)).fetchone()
        return json.loads(row[0]) if row else None

    def checkpoint(self, target):
        row = self.db.execute("SELECT * FROM targets WHERE id=?", (target["target"],)).fetchone()
        need(row and row["manifest"] == manifest(target), "TARGET_BINDING_CHANGED")
        checkpoint = dict(generation=row["generation"], active=json.loads(row["active"]),
                    accepted=bool(row["active_accepted"]),
                    previous=json.loads(row["previous"]) if row["previous_eligible"] else None)
        if target["schema"] == "deploy-target@2":
            checkpoint["activation"] = self.current_activation(target, row["generation"])
        return checkpoint

    def claim(self, target, request, *, now, authority_check, predecessor_observation=None):
        target_hash = manifest(target)
        validate_request(request, planned=True)
        need(request["target"] == target["target"] and request["manifestDigest"] == target_hash, "TARGET_BINDING_CHANGED")
        need(request["artifact"]["repositoryId"] == target["repositoryId"], "SOURCE_UNAUTHORIZED")
        new = bound_contract(target, request)
        request_id = digest(["native-origin@1", request["origin"]])
        serialized = canonical(request)
        # This callback consults trusted, already acquired evidence only; never network inside a SQLite transaction.
        report = authority_check(target, request, request_id)
        if new:
            verification = contract().authority(target, request, report)
        else:
            need(report is True, "TRUSTED_APPROVAL_REQUIRED")
        with self.write():
            existing = self.db.execute("SELECT intent FROM requests WHERE id=?", (request_id,)).fetchone()
            if existing:
                need(existing["intent"] == serialized, "ORIGINAL_INTENT_CHANGED")
                if new:
                    need(canonical(self.authorization(request_id)) == verification, "AUTHORIZATION_EVIDENCE_CHANGED")
                return {**self.lookup(request_id), "disposition": "readback-only"}
            need(not self._is_activation(request_id) and not self.db.execute("SELECT 1 FROM actual_activations WHERE origin=?", (request_id,)).fetchone(), "ENROLLMENT_ORIGIN_USED")
            live = self.db.execute("SELECT * FROM targets WHERE id=?", (target["target"],)).fetchone()
            need(live and live["manifest"] == target_hash and live["generation"] == request["generation"], "TARGET_BINDING_CHANGED")
            need(type(now) is int and request["issuedAt"] <= now < request["expiresAt"], "INTENT_EXPIRED")
            need(not self.db.execute("SELECT 1 FROM requests WHERE target=? AND phase NOT IN ('accepted','blocked')", (target["target"],)).fetchone(), "ACTIVE_REQUEST_REQUIRES_READBACK")
            if new:
                current = self.current_activation(target, live["generation"])
                need(type(predecessor_observation) is dict and canonical(predecessor_observation) == canonical(current),
                     "PREDECESSOR_ACTIVATION_CHANGED")
                contract().effect(target, request, current)
            if request["operation"] != "apply":
                active_binding = self.release_binding(target, request["generation"])
                kind = request.get("plan", {}).get("kind", "application")
                need(kind == (active_binding["kind"] if active_binding else "application"), "RELEASE_KIND_CHANGED")
                if "plan" in request:
                    self.reusable(target, request)
            wanted = canonical(request["artifact"])
            unchanged = "plan" in request and request["operation"] == "deploy" and wanted == live["active"]
            if not unchanged and request["operation"] != "apply" and request["operation"] not in ("configure", "restart"):
                need(wanted != live["active"], "ALREADY_CURRENT_NO_DISPATCH")
                need(request["artifact"]["digest"] != json.loads(live["active"])["digest"], "SAME_BYTES_DIFFERENT_REVISION")
            if request["operation"] == "rollback":
                need(target["rollback"] and live["previous_eligible"] and live["previous"] == wanted,
                     "PREVIOUS_RELEASE_UNVERIFIED")
            else:
                need(live["active_accepted"], "ACTIVE_ACCEPTANCE_UNPROVEN")
            self.db.execute("INSERT INTO requests VALUES (?,?,?,'claimed',0,0,NULL)", (request_id, serialized, target["target"]))
            if new:
                self.db.execute("INSERT INTO intake_authorizations VALUES (?,?)", (request_id, verification))
        # A caller may dispatch only from this first claim. A lost response to claim is observe-only, not an instruction to retry.
        return {**self.lookup(request_id), "disposition": "first-claim"}

    def observe(self, target, receipt, *, receipt_check):
        target_hash = manifest(target)
        new = target["schema"] == "deploy-target@2"
        need(shape(receipt, EVIDENCE | ({"activation", "evaluation"} if new else set())) and matches(KEY, receipt["receiptId"]) and matches(SHA, receipt["requestId"])
             and receipt["manifestDigest"] == target_hash and type(receipt["phase"]) is str and receipt["phase"] in PHASES
             and type(receipt["outcome"]) is str and type(receipt["checks"]) is dict, "RECEIPT_INVALID")
        need((receipt["phase"], receipt["outcome"]) in {
            ("installed", "install-observed"), ("switched", "active-observed"), ("accepted", "checks-passed"),
            ("accepted", "change-verified"), ("accepted", "current-verified"),
            ("observe-only", "unconfirmed"), ("blocked", "confirmed-no-continuation"),
        }, "RECEIPT_INVALID")
        artifact(receipt["artifact"])
        need(all(type(v) is str and v == "pass" for v in receipt["checks"].values()), "RECEIPT_INVALID")
        evidence = canonical(receipt)
        with self.write():
            original = self.db.execute("SELECT * FROM requests WHERE id=?", (receipt["requestId"],)).fetchone()
            need(original and original["target"] == target["target"], "ORIGINAL_REQUEST_REQUIRED")
            intent = json.loads(original["intent"])
            need(intent["artifact"] == receipt["artifact"] and intent["manifestDigest"] == target_hash,
                 "RECEIPT_IDENTITY_CHANGED")
            need(receipt_check(target, receipt, intent) is True, "TRUSTED_OBSERVATION_REQUIRED")
            seen = self.db.execute("SELECT row FROM receipts WHERE id=?", (receipt["receiptId"],)).fetchone()
            if seen:
                need(seen["row"] == evidence, "CONFLICTING_RECEIPT")
                return self.lookup(original["id"])
            phase = receipt["phase"]
            actual = receipt.get("activation")
            if new:
                need((phase in ("switched", "accepted")) == (actual is not None), "ACTIVATION_OBSERVATION_REQUIRED")
                expected_evaluation = intent["plan"]["policy"]["evaluation"]
                if phase == "accepted":
                    contract().evaluation_receipt(expected_evaluation, receipt["evaluation"])
                    need(expected_evaluation["mode"] != "required", "INDEPENDENT_ACCEPTANCE_UNPROVEN")
                else:
                    need(receipt["evaluation"] is None, "RECEIPT_INVALID")
            independent = intent["operation"] == "apply"
            current_only = ("plan" in intent and intent["operation"] == "deploy" and not original["switched"]
                            and canonical(intent["artifact"]) == self.db.execute(
                                "SELECT active FROM targets WHERE id=?", (original["target"],)).fetchone()[0])
            direct = independent or current_only
            if direct:
                need(original["phase"] in ("claimed", "observe-only") and
                     phase in ("accepted", "observe-only", "blocked"), "RECEIPT_OUT_OF_ORDER")
            else:
                need(phase in PHASES[original["phase"]], "RECEIPT_OUT_OF_ORDER")
            checks = receipt["checks"]
            installed = original["installed"]
            switched = original["switched"]
            need(not installed or phase != "installed", "RECEIPT_OUT_OF_ORDER")
            if phase == "installed":
                installed = 1
            if phase == "accepted":
                if new:
                    generation = intent["generation"] + int(bool(switched))
                    contract().activation(target, intent, actual, generation)
                    need(canonical(actual) == canonical(self.current_activation(target, generation)), "ACTIVATION_IDENTITY_CHANGED")
                outcome = "change-verified" if independent else "current-verified" if current_only else "checks-passed"
                need((direct or switched) and receipt["outcome"] == outcome
                     and set(checks) == required_checks(target, intent), "ACCEPTANCE_UNPROVEN")
            if phase == "accepted" and not direct:
                accepted = self.db.execute("""UPDATE targets SET active_accepted=1
                    WHERE id=? AND manifest=? AND generation=? AND active=?""", (target["target"], target_hash,
                    intent["generation"] + 1, canonical(intent["artifact"])))
                need(accepted.rowcount == 1, "TARGET_BINDING_CHANGED")
            elif phase != "accepted":
                need(not checks, "RECEIPT_INVALID")
            if phase == "switched":
                need(installed, "EXACT_INSTALLATION_OBSERVATION_REQUIRED")
                need(not switched, "RECEIPT_OUT_OF_ORDER")
                if new and intent["operation"] in ("configure", "restart"):
                    changed = self.db.execute("""UPDATE targets SET generation=generation+1,active_accepted=0
                      WHERE id=? AND manifest=? AND generation=? AND active=?""",
                      (target["target"], target_hash, intent["generation"], canonical(intent["artifact"])))
                else:
                    changed = self.db.execute('''UPDATE targets SET previous=active,active=?,generation=generation+1,
                      previous_eligible=(active_accepted AND ?),active_accepted=0
                      WHERE id=? AND manifest=? AND generation=?''', (canonical(intent["artifact"]), int(intent["operation"] == "deploy"),
                        target["target"], target_hash, intent["generation"]))
                need(changed.rowcount == 1, "TARGET_BINDING_CHANGED")
                if "plan" in intent:
                    observed = None
                    if new:
                        generation = intent["generation"] + 1
                        observed = contract().activation(target, intent, actual, generation)
                        prior = self.current_activation(target, intent["generation"])
                        if not (intent["operation"] == "configure" and actual["instanceSha256"] == prior["instanceSha256"]):
                            need(all(json.loads(row[0])["instanceSha256"] != actual["instanceSha256"] for row in
                                     self.db.execute("SELECT observation FROM actual_activations WHERE target=?", (target["target"],))),
                                 "STALE_ACTIVATION_INSTANCE")
                        self.db.execute("INSERT INTO actual_activations VALUES (?,?,?,?)", (target["target"], generation, canonical(actual), original["id"]))
                    self._bind_release(intent, intent["generation"] + 1, observed)
                switched = 1
            self.db.execute("INSERT INTO receipts VALUES (?,?)", (receipt["receiptId"], evidence))
            self.db.execute("UPDATE requests SET phase=?,outcome=?,installed=?,switched=? WHERE id=?",
                            (phase, receipt["outcome"], installed, switched, original["id"]))
        return self.lookup(original["id"])
