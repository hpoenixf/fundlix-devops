"""Select an approved receiver bundle while its existing claimant owns the lock.

The operator owns the stable launcher, authority, state, credentials and probes.
Only component bytes and non-secret effective binding aliases change together.
"""
import hashlib
import json
import secrets

from host.delivery import assess, binding, request_id
from host.native_archive import project_members
from host.native_slots import NativeSlots
from protocol.deploy_protocol import (KEY, REV, SHA, artifact, canonical, digest, manifest,
                                      matches, need, required_checks, shape, validate_request)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def document(text):
    value = json.loads(text)
    need(canonical(value) == text, "NONCANONICAL_EXECUTOR_DOCUMENT")
    return value


class Executor:
    kind = "executor"

    def __init__(self, root, components, *, idle, compatible, handoff, running, review, archive,
                 handoff_status=None, release=None):
        self.components = tuple(components)
        need(self.components and all(callable(f) for f in (idle, compatible, handoff, running)),
             "EXECUTOR_BINDINGS_REQUIRED")
        self.compatible, self.handoff, self.running = compatible, handoff, running
        self.review = json.loads(canonical(review))
        # Only the installed resolver supplies these pins, independently of the request.
        self._release = None
        if release is not None:
            hashes = {"configSha256", "migrationSha256", "releaseProofSha256"}
            need(shape(release, hashes | {"version", "tree"}) and matches(KEY, release["version"])
                 and release["configSha256"] == self.review["bindingsSha256"]
                 and matches(REV, release["tree"]) and all(matches(SHA, release[k]) for k in hashes),
                 "EXECUTOR_RELEASE_INVALID")
            self._release = dict(release)
            self.protocol_version = 2
        self.archive = archive
        self.handoff_status = handoff_status
        self.slots = NativeSlots(root, (*self.components, "executor.json", "bindings.json"),
                                 self._validate, idle)

    def _validate(self, files):
        spec = document(files["executor.json"])
        refs = document(files["bindings.json"])
        need(shape(spec, {"schema", "interface", "repositoryId", "revision", "components", "bindingsSha256"})
             and spec["schema"] == "executor@1" and spec["interface"] == "pull@1"
             and matches(KEY, spec["repositoryId"]) and matches(REV, spec["revision"])
             and shape(spec["components"], set(self.components)), "EXECUTOR_PROFILE_INVALID")
        for name in self.components:
            part = spec["components"][name]
            need(shape(part, {"revision", "sha256"}) and matches(REV, part["revision"])
                 and part["sha256"] == sha(files[name].encode()), "EXECUTOR_COMPONENT_INVALID")
        need(shape(refs, {"handlerRef", "profileRef"}) and all(matches(KEY, v) for v in refs.values())
             and digest(refs) == spec["bindingsSha256"] and self.compatible(spec, refs) is True,
             "INCOMPATIBLE_BINDINGS")

    def _check_release(self, plan):
        schema = "delivery-plan@1" if self._release is None else "delivery-plan@2"
        need(plan.get("schema") == schema, "PROTOCOL_VERSION_MISMATCH")
        if self._release is not None:
            need(plan.get("kind") == self.kind and plan.get("reviewSha256") == digest(self.review)
                 and all(plan.get(k) == v for k, v in self._release.items()), "EXECUTOR_RELEASE_MISMATCH")

    def _material(self, intent):
        plan, asset = intent["plan"], intent["artifact"]
        self._check_release(plan)
        need(plan["kind"] == self.kind and digest(self.review) == plan["reviewSha256"]
             and self.review["repositoryId"] == asset["repositoryId"] and self.review["revision"] == asset["revision"]
             and sha(self.archive) == plan["transportSha256"], "EXECUTOR_SOURCE_MISMATCH")
        pins = {"executor.json": plan["reviewSha256"], "bindings.json": self.review["bindingsSha256"],
                **{name: self.review["components"][name]["sha256"] for name in self.components}}
        files = {k: v.decode("utf-8") for k, v in project_members(self.archive, pins).items()}
        self._validate(files)
        need(digest(files) == asset["digest"]["value"], "EXECUTOR_BUNDLE_MISMATCH")
        return files

    def verify(self, intent):
        self._material(intent)
        return True

    def install(self, intent, checkpoint):
        need(self.slots.current() == checkpoint["active"]["digest"]["value"], "SELECTION_DRIFT")
        self.slots.install(self._material(intent), intent["artifact"]["digest"]["value"])

    def installed(self, intent):
        self._check_release(intent["plan"])
        asset = artifact(intent["artifact"])
        files = self.slots.read_files(asset["digest"]["value"])
        spec = document(files["executor.json"])
        return (digest(spec) == intent["plan"]["reviewSha256"] and spec["revision"] == asset["revision"]
                and spec["repositoryId"] == asset["repositoryId"])

    def activate(self, intent, checkpoint, *, reauthorize):
        if intent["operation"] == "rollback":
            need(checkpoint["previous"] == intent["artifact"], "PREVIOUS_RELEASE_UNVERIFIED")
        before, after = (a["digest"]["value"] for a in (checkpoint["active"], intent["artifact"]))
        need(self.installed(intent), "EXECUTOR_NOT_INSTALLED")
        self._predecessor(intent, checkpoint)
        self.slots.select_installed(before, after, reauthorize=reauthorize)
        # The stable launcher remains outside the selected slot. Lost acknowledgement
        # means readback only, never call it again or infer a safe reverse switch.
        self.handoff(request_id(intent), after, intent["plan"]["policy"]["timeoutSeconds"])

    def _predecessor(self, intent, checkpoint):
        before = checkpoint["active"]["digest"]["value"]
        # Never assume an old accepted receipt still describes the running unit.
        question = binding(intent, secrets.token_hex(32))
        live = self.running(dict(question), intent["plan"]["policy"]["timeoutSeconds"])
        need(type(live) is dict and live.get("runningSlot") == before and live.get("matched") is True
             and all(live.get(k) == v for k, v in question.items()), "PREDECESSOR_DRIFT")
        need(matches(SHA, checkpoint.get("activationId")) and live.get("activationId") == checkpoint["activationId"],
             "PREDECESSOR_DRIFT")
        if self._release is not None:
            need(shape(live, set(question) | {"runningSlot", "activationSha256", "activationId", "matched", "checks", "terminal"})
                 and live["terminal"] is False and type(live["checks"]) is dict
                 and type(checkpoint.get("activation")) is dict
                 and live["activationSha256"] == digest(checkpoint["activation"]) == intent["plan"]["expectedActivationSha256"],
                 "PREDECESSOR_DRIFT")
        need(self.slots.current() == before, "SELECTION_DRIFT")

    def inspect_no_handoff(self, intent, checkpoint, challenge):
        """Two reads under the receiver lock. No execution, selection or restart."""
        need(callable(self.handoff_status), "SUPERVISOR_EVIDENCE_REQUIRED")
        question = binding(intent, challenge)
        proof = self.handoff_status(dict(question), intent["plan"]["policy"]["timeoutSeconds"])
        self._predecessor(intent, checkpoint)
        return proof

    def inspect(self, intent, challenge):
        expected = intent["artifact"]["digest"]["value"]
        need(self.slots.current() == expected and self.installed(intent), "SELECTION_DRIFT")
        report = self.running(binding(intent, challenge), intent["plan"]["policy"]["timeoutSeconds"])
        need(type(report) is dict and report.get("runningSlot") == expected and self.slots.current() == expected,
             "RUNNING_IDENTITY_UNPROVEN")
        return {k: v for k, v in report.items() if k != "runningSlot"}

    def enroll(self, ledger, target, intent, *, authorize_enrollment, now):
        """Separate one-time operation. Observe an already running authorized baseline."""
        validate_request(intent, planned=True)
        need(self._release is None and target["schema"] == "deploy-target@1"
             and intent.get("plan", {}).get("schema") == "delivery-plan@1"
             and intent["operation"] == "deploy" and intent["generation"] == 0
             and intent["target"] == target["target"] and intent["manifestDigest"] == manifest(target)
             and intent["issuedAt"] <= now < intent["expiresAt"]
             and authorize_enrollment(target, intent, request_id(intent)) is True, "ENROLLMENT_REFUSED")
        self.verify(intent)
        challenge = secrets.token_hex(32)
        report = self.inspect(intent, challenge)
        checks = assess(target, intent, report, challenge)
        need(report["matched"] and not report["terminal"] and set(checks) == required_checks(target, intent)
             and set(checks.values()) == {"pass"}, "BASELINE_ACCEPTANCE_REQUIRED")
        return ledger.enroll_fixture(target, intent["artifact"], verified_baseline=True, baseline=intent)
