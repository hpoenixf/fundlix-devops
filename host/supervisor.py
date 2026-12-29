"""One locked, enrolled selector for a reviewed Python supervisor.

Only the installation supplies the lock, approved material resolver, source
reader and signature verifier. A registration is just an original reference.
"""
from dataclasses import dataclass
import json
from types import ModuleType

from host.delivery import binding, reference, request_id
from host.executor import sha
from host.native_archive import project_members
from host.native_slots import MAX_FILE_BYTES, NativeSlots
from protocol import activation_contract as contract
from protocol.deploy_protocol import SHA, canonical, digest, manifest, matches, need, release_source, shape

ENTRY = "supervisor.py"


def descriptor(intent, generation):
    """The signed plan pins this descriptor through releaseProofSha256."""
    plan, asset = intent["plan"], intent["artifact"]
    return dict(schema="supervisor-capsule@1", previousGeneration=generation-1 if generation else None,
                targetGeneration=generation, repositoryId=asset["repositoryId"], revision=asset["revision"],
                tree=plan["tree"], version=plan["version"], archiveSha256=plan["transportSha256"],
                manifestSha256=plan["reviewSha256"], entrypoint=ENTRY)


@dataclass(frozen=True)
class Capsule:
    intent: dict
    descriptor: dict
    pins: dict

    @property
    def slot(self):
        return self.intent["artifact"]["digest"]["value"]

    def check(self, generation):
        plan = self.intent["plan"]
        need(type(generation) is int and generation >= 0 and self.intent["operation"] == "deploy"
             and plan["schema"] == "delivery-plan@2" and plan["kind"] == "executor"
             and canonical(self.descriptor) == canonical(descriptor(self.intent, generation))
             and digest(self.descriptor) == plan["releaseProofSha256"]
             and shape(self.pins, {ENTRY}) and matches(SHA, self.pins[ENTRY])
             and digest(self.pins) == plan["reviewSha256"], "CAPSULE_BINDING_INVALID")

    def unpack(self, archive):
        need(sha(archive) == self.descriptor["archiveSha256"], "CAPSULE_ARCHIVE_CHANGED")
        raw = project_members(archive, self.pins, exact=True)
        need(len(raw[ENTRY]) <= MAX_FILE_BYTES, "CAPSULE_TOO_LARGE")
        files = {ENTRY: raw[ENTRY].decode("utf-8")}
        need(digest(files) == self.slot, "CAPSULE_SLOT_MISMATCH")
        return files


@dataclass(frozen=True)
class Loaded:
    module: ModuleType
    activation: dict
    origin: str
    source_sha256: str


class StartupRejected(ValueError):
    """The passive readiness check explicitly refused this supervisor."""


def instance(path, origin, slot):
    stat = path.stat()
    return digest([origin, slot, stat.st_dev, stat.st_ino, stat.st_ctime_ns])


class SupervisorSelector:
    """Call under one existing receiver lock. Never resolve a path from an event."""

    def __init__(self, receiver, root, *, lock, idle, resolve, fetch, reviewed, environment):
        self.receiver = receiver
        target = receiver.target
        need(target["schema"] == "deploy-target@2" and target["kind"] == "executor"
             and target["operations"] == ["deploy"] and target["acceptanceChecks"] == ["health"],
             "SUPERVISOR_PROFILE_REQUIRED")
        self.lock, self.resolve, self.fetch = lock, resolve, fetch
        self.reviewed, self.environment = reviewed, environment
        self.slots = NativeSlots(root, (ENTRY,), lambda _: None, idle, immutable=True)
        self._loaded = None
        receiver.activation_reader = self.actual

    def approved(self, rid, *, recorded=True):
        # The resolver returns the original independently retained, signed release.
        # Baselines have no request row. Their authorization is in the same ledger.
        source = self.resolve(rid)
        capsule = Capsule(**json.loads(canonical(vars(source))))
        intent = capsule.intent
        receiver = self.receiver
        target = receiver.target
        need(reference(intent)["requestId"] == rid and contract.bound(target, intent)
             and intent["manifestDigest"] == manifest(target) and intent["target"] == target["target"]
             and intent["artifact"]["repositoryId"] == target["repositoryId"], "CAPSULE_TARGET_CHANGED")
        checked = contract.authority(target, intent, receiver.authorize(target, intent, rid))
        if recorded:
            need(checked == canonical(receiver.ledger.authorization(rid)), "CAPSULE_AUTHORIZATION_CHANGED")
        return capsule

    def environment_pins(self, expected):
        pins = self.environment()
        need(shape(pins, {"configSha256", "migrationSha256"})
             and all(matches(SHA, v) and v == expected[k] for k, v in pins.items()), "CAPSULE_CODE_ONLY")
        return dict(pins)

    def _source(self, capsule):
        need(self.slots.current() == capsule.slot, "SELECTION_DRIFT")
        text = self.slots.read_files(capsule.slot)[ENTRY]
        need(sha(text.encode()) == capsule.pins[ENTRY], "CAPSULE_SOURCE_CHANGED")
        return text

    def _load(self, origin, generation, *, bootstrap=False, staging=False):
        """Reverify the retained original before importing any supervisor code."""
        db, target = self.receiver.ledger, self.receiver.target
        capsule = self.approved(origin, recorded=not bootstrap)
        capsule.check(generation)
        intent = capsule.intent
        if bootstrap:
            need(generation == intent["generation"] == 0 and not staging
                 and intent["plan"]["expectedActivationSha256"] is None
                 and not db.db.execute("SELECT 1 FROM targets WHERE id=?", (target["target"],)).fetchone(),
                 "SUPERVISOR_ALREADY_ENROLLED")
            self.receiver._authorized(intent)
        else:
            live = db.checkpoint(target)
            need(live["accepted"], "SUPERVISOR_ON_HOLD")
            if staging:
                row = db.original(target, origin)
                need(row["phase"] == "installed" and row["intent"] == intent
                     and live["generation"] == intent["generation"] == generation - 1
                     and digest(live["activation"]) == intent["plan"]["expectedActivationSha256"],
                     "CAPSULE_BINDING_INVALID")
                self.receiver._authorized(intent)
            else:
                saved = db.release_binding(target, generation)
                need(generation == live["generation"] and db.activation_origin(target, generation) == origin
                     and saved and saved["source"] == release_source(intent)
                     and saved["activation"] == digest(live["activation"]) and intent["artifact"] == live["active"],
                     "CAPSULE_BINDING_INVALID")
                if generation:
                    row = db.original(target, origin)
                    need(row["phase"] == "accepted" and row["intent"] == intent, "SUPERVISOR_ON_HOLD")
        text = self._source(capsule)
        need(self.reviewed(capsule.pins[ENTRY]) is True, "UNREVIEWED_SUPERVISOR")
        pins = self.environment_pins(intent["plan"])
        path = self.slots.root / capsule.slot / ENTRY
        measured = instance(path, origin, capsule.slot)
        if not (bootstrap or staging):
            need(measured == live["activation"]["instanceSha256"], "SUPERVISOR_DRIFT")
        module = ModuleType("enrolled_supervisor")
        module.__file__ = str(path)
        # Execute exactly the verified bytes without reopening current, importing
        # from the slot directory or trusting a previously compiled cache file.
        exec(compile(text, str(path), "exec", dont_inherit=True), module.__dict__)
        version = module.startup()
        if version != capsule.descriptor["version"]:
            raise StartupRejected("CAPSULE_STARTUP_FAILED")
        need(module.__file__ == str(path) and module.supervise.__code__.co_filename == str(path)
             and measured == instance(path, origin, capsule.slot), "CAPSULE_STARTUP_FAILED")
        # A timer has no persistent process. Identity belongs to the installed
        # code instance and launch origin, never a transient PID or current link.
        actual = dict(schema="deploy-activation@1", target=target["target"], manifestDigest=manifest(target),
                      environment=target["environment"], kind="executor", generation=generation,
                      artifact=intent["artifact"], version=version, tree=capsule.descriptor["tree"],
                      **pins,
                      instanceSha256=measured)
        contract.activation(target, intent, actual, generation)
        return Loaded(module, actual, origin, sha(text.encode()))

    def actual(self, question):
        loaded = self._loaded
        need(loaded is not None, "SUPERVISOR_NOT_LOADED")
        slot = self.slots.current()
        self.environment_pins(loaded.activation)
        need(self.reviewed(loaded.source_sha256) is True, "UNREVIEWED_SUPERVISOR")
        need(loaded.activation["artifact"]["digest"]["value"] == slot
             and loaded.source_sha256 == sha(self.slots.read_files(slot)[ENTRY].encode())
             and loaded.module.__file__ == str(self.slots.root / slot / ENTRY)
             and loaded.activation["instanceSha256"] == instance(self.slots.root / slot / ENTRY, loaded.origin, slot)
             and loaded.module.startup() == loaded.activation["version"], "SUPERVISOR_DRIFT")
        return dict(question, activation=loaded.activation)

    def enter(self):
        """On every new tick verify the selection against the original accepted binding."""
        db, target = self.receiver.ledger, self.receiver.target
        live = db.checkpoint(target)
        need(live["accepted"] and not db.db.execute(
            "SELECT 1 FROM requests WHERE target=? AND phase NOT IN ('accepted','blocked')",
            (target["target"],)).fetchone(), "SUPERVISOR_ON_HOLD")
        generation = live["generation"]
        origin = db.activation_origin(target, generation)
        loaded = self._load(origin, generation)
        need(loaded.activation == live["activation"], "SUPERVISOR_DRIFT")
        self._loaded = loaded
        return loaded

    def submit(self, packet):
        """One tick. A known original goes straight to ledger readback, even during HOLD."""
        with self.lock():
            receiver = self.receiver
            rid = packet["requestId"]
            need(matches(SHA, rid), "REQUEST_ID_INVALID")
            if receiver.ledger.lookup(rid):
                original = receiver.ledger.original(receiver.target, rid)
                return receiver.receive(packet, original["intent"], _Upgrade(self))
            capsule = self.approved(rid, recorded=False)
            need(reference(capsule.intent) == packet, "ORIGINAL_REFERENCE_MISMATCH")
            loaded = self.enter()
            adapter = _Upgrade(self, capsule)
            result = loaded.module.supervise(receiver, packet, capsule.intent, adapter)
            if adapter.restored:
                return dict(result, **receiver.confirm_no_handoff(rid, adapter))
            return result

    def collect(self, rid):
        with self.lock():
            receiver = self.receiver
            original = receiver.ledger.original(receiver.target, rid)
            # A recorded terminal needs neither an available original source
            # nor fresh authorization. Nonterminal observations still do.
            if original["phase"] in ("accepted", "blocked"):
                return receiver.collect(rid, _Upgrade(self))
            return receiver.collect(rid, _Upgrade(self, self.approved(rid)))


class _Upgrade:
    """V2 release adapter. The original Delivery owns admission, claim and receipt."""
    kind = "executor"
    protocol_version = 2

    def __init__(self, selector, capsule=None):
        self.selector, self.capsule = selector, capsule
        self.restored = False

    def _check(self, intent, generation):
        need(canonical(intent) == canonical(self.capsule.intent), "ORIGINAL_INTENT_CHANGED")
        self.capsule.check(generation)

    def verify(self, intent):
        self._check(intent, intent["generation"] + 1)
        need(intent["generation"] == self.selector._loaded.activation["generation"], "TARGET_BINDING_CHANGED")
        self.selector.environment_pins(intent["plan"])
        need(self.selector.reviewed(self.capsule.pins[ENTRY]) is True, "UNREVIEWED_SUPERVISOR")
        self.files = self.capsule.unpack(self.selector.fetch(self.capsule.descriptor["archiveSha256"]))
        compile(self.files[ENTRY], ENTRY, "exec", dont_inherit=True)
        return True

    def install(self, intent, checkpoint):
        need(self.selector.slots.current() == checkpoint["active"]["digest"]["value"], "SELECTION_DRIFT")
        self.selector.slots.install(self.files, self.capsule.slot)

    def installed(self, intent):
        live = self.selector._loaded.activation
        same = live["generation"] == intent["generation"] and live["artifact"] == intent["artifact"]
        self._check(intent, intent["generation"] + int(not same))
        text = self.selector.slots.read_files(self.capsule.slot)[ENTRY]
        return sha(text.encode()) == self.capsule.pins[ENTRY]

    def activate(self, intent, checkpoint, *, reauthorize):
        selector = self.selector
        prior = selector._loaded
        before = checkpoint["active"]["digest"]["value"]
        need(checkpoint["accepted"] and checkpoint["activationId"] == prior.origin
             and checkpoint["activation"] == prior.activation, "PREDECESSOR_DRIFT")
        ready = None
        rejected = False

        def guard():
            nonlocal ready, rejected
            reauthorize()
            if selector.slots.current() == before:
                need(ready is None, "SELECTION_DRIFT")
                return
            # NativeSlots restores and verifies the previous selection on any
            # refusal here. This runs before a new supervisor may accept work.
            try:
                ready = selector._load(request_id(intent), checkpoint["generation"] + 1, staging=True)
            except StartupRejected:
                rejected = True
                raise
            reauthorize()

        try:
            selector.slots.select_installed(before, self.capsule.slot, reauthorize=guard)
        except ValueError as exc:
            if rejected and str(exc) == "PREVIOUS_SLOT_RESTORED":
                self.restored = selector.actual({})["activation"] == checkpoint["activation"]
            raise
        need(ready is not None, "SUPERVISOR_NOT_LOADED")
        selector._loaded = ready

    def inspect_no_handoff(self, intent, checkpoint, challenge):
        self._check(intent, checkpoint["generation"] + 1)
        loaded = self.selector._loaded
        need(self.restored and loaded.origin == checkpoint["activationId"]
             and self.selector.actual({})["activation"] == checkpoint["activation"], "HANDOFF_UNCONFIRMED")
        return dict(binding(intent, challenge), handoff="not-dispatched", closed=True,
                    runningSlot=self.selector.slots.current(), activationId=loaded.origin,
                    activationSha256=digest(loaded.activation))

    def inspect(self, intent, challenge):
        actual = self.selector.actual({})["activation"]
        need(self.installed(intent) and actual["artifact"] == intent["artifact"], "SUPERVISOR_DRIFT")
        return dict(binding(intent, challenge), activationId=self.selector._loaded.origin,
                    activationSha256=digest(actual), matched=True, terminal=False, checks={"health": "pass"})
