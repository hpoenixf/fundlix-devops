"""Single-unit supervisor fixture. Synthetic protected inputs stay outside the slots."""
from contextlib import closing, contextmanager
from copy import deepcopy
import fcntl
import json
from pathlib import Path
import os
import secrets
import sys
import tempfile

if __package__ in ("", None):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from demo.capsule_source import supervisor_source
from demo.local_delivery import SyntheticAuthority, synthetic_admission
from demo.receiver import Operator, archive, intent_for
from host.delivery import Delivery, reference, request_id
from host.executor import sha
from host.supervisor import Capsule, ENTRY, SupervisorSelector, descriptor
from protocol.deploy_protocol import digest, need


class CapsuleFixture(Operator):
    def __init__(self, home):
        self.issuer = SyntheticAuthority("executor")
        self.issuer.target.update(operations=["deploy"], rollback=False, adapterRef="supervisor-fixture")
        self.approvals, self.archives, self.fetches = {}, {}, []
        self.reviewed = set()
        self.configuration, self.migrations = {"profile": "external-fixture"}, []
        self.series = secrets.randbelow(10000) + 1
        self.root = home / "slots"
        self.root.mkdir(mode=0o700)
        super().__init__(home, self.issuer.target)

    @contextmanager
    def lock(self):
        # The fixture's existing private receiver directory is the lock object.
        fd = os.open(self.home, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally:
            os.close(fd)

    def fetch(self, pin):
        self.fetches.append(pin)
        return self.archives[pin]

    def make_receiver(self):
        receiver = Delivery(self.ledger, self.target, self.issuer.authorize, clock=lambda: 150,
                            admission_reader=synthetic_admission)
        self.selector = SupervisorSelector(receiver, self.root, lock=self.lock, idle=lambda: None,
                                           resolve=self.approvals.__getitem__, fetch=self.fetch,
                                           reviewed=self.reviewed.__contains__, environment=self.environment)
        return receiver

    def environment(self):
        return dict(configSha256=digest(self.configuration), migrationSha256=digest(self.migrations))

    def approve(self, capsule):
        self.issuer.sign(capsule.intent)
        self.approvals[request_id(capsule.intent)] = capsule
        return reference(capsule.intent)

    def build(self, generation, *, same=False, boot_version=None):
        live = self.ledger.checkpoint(self.target) if generation or same else None
        if same:
            original = self.ledger.activation_origin(self.target, live["generation"])
            capsule = deepcopy(self.approvals[original])
            capsule.intent["generation"] = generation
            capsule.intent["origin"]["eventId"] = secrets.token_hex(16)
            capsule.intent["plan"]["expectedActivationSha256"] = digest(live["activation"])
            return capsule
        version = f"{self.series}.0.{generation}"
        text = supervisor_source(version if boot_version is None else boot_version)
        pins = {ENTRY: sha(text.encode())}
        self.reviewed.add(pins[ENTRY])
        files = {ENTRY: text}
        data = archive(files)
        self.archives[sha(data)] = data
        asset = dict(repositoryId=self.target["repositoryId"], revision=secrets.token_hex(20),
                     digest=dict(algorithm="sha256", value=digest(files)))
        intent = intent_for(self.target, secrets.token_hex(16), asset, "executor", pins, data,
                            settings=self.issuer.settings, generation=live["generation"] if live else 0)
        intent["plan"].update(schema="delivery-plan@2", version=version, tree=digest(pins),
                              **self.environment(),
                              rollbackSha256=digest("restore verified predecessor before handoff"),
                              expectedActivationSha256=digest(live["activation"]) if live else None)
        proof = descriptor(intent, generation)
        intent["plan"]["releaseProofSha256"] = digest(proof)
        return Capsule(intent, proof, pins)

    def enroll(self):
        with self.lock():
            need(not list(self.root.iterdir()), "FRESH_CAPSULE_ROOT_REQUIRED")
            packet = self.approve(self.build(0))
            rid = packet["requestId"]
            release = self.selector.approved(rid, recorded=False)
            release.check(0)
            files = release.unpack(self.fetch(release.descriptor["archiveSha256"]))
            self.selector.slots.install(files, release.slot)
            self.selector.slots._select(release.slot)
            loaded = self.selector._load(rid, 0, bootstrap=True)
            self.ledger.enroll_fixture(self.target, release.intent["artifact"], verified_baseline=True,
                                       baseline=release.intent, activation=loaded.activation,
                                       baseline_authorization=self.issuer.authorize(self.target, release.intent, rid))

    def measure(self):
        with self.lock():
            loaded = self.selector.enter()
            generation = loaded.activation["generation"]
            slot = self.selector.slots.current()
            path = self.root / slot / ENTRY
            need(loaded.module.supervise.__code__.co_filename == str(path)
                 and sha(path.read_bytes()) == loaded.source_sha256, "SUPERVISOR_READBACK_FAILED")
            return dict(generation=generation, version=loaded.module.startup(), origin=loaded.origin,
                        slotSha256=slot, sourceSha256=loaded.source_sha256)


def exercise_capsules(home, *, save_state=None):
    from demo.upgrade import snapshot

    need(not list(home.iterdir()), "FRESH_CAPSULE_ROOT_REQUIRED")
    if save_state is not None:
        save_state.mkdir(mode=0o700)
    with closing(CapsuleFixture(home)) as op:
        op.enroll()
        generations = [op.measure()]
        requests = []
        for generation, same in ((1, False), (2, False), (2, True)):
            capsule = op.build(generation, same=same)
            packet = op.approve(capsule)
            rid = packet["requestId"]
            before = op.measure()
            first = op.selector.submit(packet)
            need(first["disposition"] == "first-claim", "SUPERVISOR_CLAIM_REQUIRED")
            final = op.selector.collect(rid)
            need(final["phase"] == "accepted", "SUPERVISOR_UNCONFIRMED")
            op.reopen()  # Next tick enters only the accepted slot, without the old module.
            actual = op.measure()
            need(actual["generation"] == generation and (actual == before if same else actual["origin"] == rid),
                 "SUPERVISOR_ACTIVATION_CHANGED")
            if not same:
                generations.append(actual)
            requests.append(dict(requestId=rid, outcome=final["outcome"], callerSha256=before["sourceSha256"]))
        with op.lock():
            selected = op.selector.enter()
            result = selected.module.products(home, op.target, selected.activation, selected.origin)
        target = result.pop("target")
        # Replaying even the oldest request cannot load the old archive or run products again.
        totals = op.ledger.db.total_changes
        for row in requests:
            packet = reference(op.approvals[row["requestId"]].intent)
            need(op.selector.submit(packet)["disposition"] == "readback-only", "REPEATED_SUPERVISOR_WORK")
        need(op.ledger.db.total_changes == totals and len(op.fetches) == 3 and len(set(op.fetches)) == 3
             and len({g["sourceSha256"] for g in generations}) == 3
             and all(sha(value) == pin for pin, value in op.archives.items())
             and "protocol.acceptance_evidence" not in sys.modules, "CAPSULE_EVIDENCE_CHANGED")
        snapshot(op, save_state)
        snapshot(op, save_state, target=target)
        return dict(schema="supervisor-exercise@1", synthetic=True, releaseEligible=False,
                    productionQualification=False, supervisorId=op.target["target"], applicationId=target["target"],
                    generations=generations, requests=requests, products=result, archiveFetches=len(op.fetches))


if __name__ == "__main__":
    try:
        with tempfile.TemporaryDirectory() as folder:
            print(json.dumps(exercise_capsules(Path(folder).resolve()), indent=2))
    except Exception:
        sys.exit("SUPERVISOR_EXERCISE_UNCONFIRMED")
