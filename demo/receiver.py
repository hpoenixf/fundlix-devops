"""Local operator, launcher and reviewed materials. Synthetic only."""
import gzip
import io
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tarfile

from host.delivery import Delivery, reference, request_id
from host.executor import Executor, sha
from protocol.deploy_protocol import Ledger, canonical, digest, manifest, need

HERE = Path(__file__).resolve().parent
DEFAULT_POLICY = json.loads((HERE / "examples/policy.json").read_bytes())


def archive(files):
    out = io.BytesIO()
    # Flat Web profiles permit names beyond the 100-byte USTAR field.
    fmt = tarfile.PAX_FORMAT if any(len(name.encode()) > 100 for name in files) else tarfile.USTAR_FORMAT
    with tarfile.open(fileobj=out, mode="w", format=fmt) as bundle:
        for name, text in sorted(files.items()):
            value = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(value)
            bundle.addfile(info, io.BytesIO(value))
    return gzip.compress(out.getvalue(), mtime=0)


def target(name, checks):
    return dict(schema="deploy-target@1", target=name, environment="isolated", repositoryId="forge:example",
                authorityRef="fixture-control", adapterRef=name, acceptanceChecks=checks, rollback=True)


def identity(revision, value):
    return dict(repositoryId="forge:example", revision=revision, digest=dict(algorithm="sha256", value=value))


def intent_for(registration, event, asset, kind, review, transport, *, settings=DEFAULT_POLICY,
               generation=0, operation="deploy"):
    return dict(target=registration["target"], manifestDigest=manifest(registration), artifact=asset,
                operation=operation, generation=generation, issuedAt=100, expiresAt=200,
                origin=dict(issuer="fixture-issue", repositoryId="forge:control", eventId=str(event)),
                plan=dict(schema="delivery-plan@1", kind=kind, reviewSha256=digest(review),
                          transportSha256=sha(transport), policy=dict(settings)))


class Operator:
    def __init__(self, home, registration):
        self.home, self.target = home, registration
        self.grants = set()
        self.ledger = None
        self.reopen()

    def reopen(self):
        if self.ledger:
            self.ledger.close()
        self.ledger = Ledger(self.home / "ledger.sqlite3")
        self.receiver = self.make_receiver()

    def make_receiver(self):
        return Delivery(self.ledger, self.target, self.allowed, clock=lambda: 150)

    def allowed(self, registration, intent, rid):
        return registration == self.target and request_id(intent) == rid and digest(intent) in self.grants

    def receive(self, intent, adapter, packet=None):
        return self.receiver.receive(reference(intent) if packet is None else packet, intent, adapter)

    def submit(self, intent, adapter):
        self.grants.add(digest(intent))
        return self.receive(intent, adapter)

    def finish(self, intent, adapter):
        self.submit(intent, adapter)
        return self.receiver.collect(request_id(intent), adapter)

    def close(self):
        self.ledger.close()


def bundle(mark, *, release=None, repository_id="forge:example"):
    revision = mark * 40 if release is None else mark
    refs = dict(handlerRef="pull-" + mark, profileRef="fixture")
    files = {"receiver.py": (HERE / "executor-worker.py").read_text() + f"\n# component {mark}\n",
             "rules.json": canonical(dict(handler=refs["handlerRef"], **(release or {})))}
    if release is not None:
        files["products.py"] = (HERE / "forward_products.py").read_text()
    parts = {n: dict(revision=revision, sha256=sha(v.encode())) for n, v in files.items()}
    spec = dict(schema="executor@1", interface="pull@1", components=parts,
                repositoryId=repository_id, revision=revision, bindingsSha256=digest(refs))
    files.update({"executor.json": canonical(spec), "bindings.json": canonical(refs)})
    return files, spec


class ReceiverFixture(Operator):
    """Stable supervisor survives closing and reopening the claimant."""
    def __init__(self, home, *, registration=None, approved=None):
        super().__init__(home, registration or target("fixture-receiver", ["health", "capability"]))
        self.root = home / "slots"
        self.root.mkdir(mode=0o700)
        self.starts = 0
        self.child = None
        self.approved = approved or {mark: bundle(mark) for mark in ("a", "b")}
        self.diagnostics = False

    def candidate(self, mark, event, generation=0, operation="deploy", settings=DEFAULT_POLICY):
        files, spec = self.approved[mark]
        data = archive(files)
        asset = identity(spec["revision"], digest(files))
        intent = intent_for(self.target, event, asset, "executor", spec, data,
                            generation=generation, operation=operation, settings=settings)
        adapter = Executor(self.root, ("receiver.py", "rules.json"), idle=lambda: None,
                           compatible=lambda candidate, refs: candidate in [s for _, s in self.approved.values()],
                           handoff=self.start, running=self.running, archive=data, review=spec)
        return intent, adapter

    def start(self, rid, slot, timeout, *, boot=(), path=None):
        # Only execute our own audited fixture, never input from a queue.
        need(slot in {digest(files) for files, _ in self.approved.values()} and
             os.readlink(self.root / "current") == slot, "UNREVIEWED_EXECUTOR")
        self.stop(timeout)
        env = {"LANG": "C.UTF-8"}
        if path is not None:
            env["PATH"] = path
        self.child = subprocess.Popen([sys.executable, "-I", "-B", "receiver.py", rid, *boot], cwd=self.root / slot,
                                      env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, bufsize=0)
        self.starts += 1

    def running(self, question, timeout, *, limit=2048):
        packet = dict(question)
        if self.diagnostics:
            packet["diagnostics"] = True
        self.child.stdin.write(canonical(packet).encode() + b"\n")
        need(select.select([self.child.stdout], [], [], timeout)[0], "NO_RUNNING_EVIDENCE")
        return json.loads(self.child.stdout.readline(limit))

    def enroll(self):
        intent, adapter = self.candidate("a", 1)
        # Separate fixture setup simulates the operator's already installed A.
        asset = intent["artifact"]["digest"]["value"]
        adapter.slots.install(self.approved["a"][0], asset)
        (self.root / "current").symlink_to(asset)
        self.start(request_id(intent), asset, DEFAULT_POLICY["timeoutSeconds"])
        approved = digest(intent)
        adapter.enroll(self.ledger, self.target, intent, now=150,
                       authorize_enrollment=lambda t, i, r: digest(i) == approved and r == request_id(intent))

    def stop(self, timeout):
        if self.child is not None:
            child, self.child = self.child, None
            try:
                child.stdin.close()
                child.wait(timeout=timeout)
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
                child.stdout.close()

    def close(self):
        self.stop(DEFAULT_POLICY["timeoutSeconds"])
        super().close()
