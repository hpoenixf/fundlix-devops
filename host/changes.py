"""Independent plan adapters under the existing Delivery claim. No SQL endpoint."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Protocol

from host.delivery import binding
from host.once import private_dir, read_record
from protocol.deploy_protocol import (KEY, canonical, digest, matches, need, policy, shape)


def exact_document(intent, value):
    # For these small JSON records the transport is the canonical document itself.
    expected = digest(value)
    plan = intent["plan"]
    need(plan["reviewSha256"] == plan["transportSha256"] == intent["artifact"]["digest"]["value"] == expected,
         "CHANGE_DIGEST_MISMATCH")


class Configuration:
    kind = "configuration"

    def __init__(self, path):
        self.path = Path(path)
        private_dir(self.path.parent)

    def read(self):
        value = read_record(self.path)
        policy(value)
        return value

    def verify(self, intent):
        settings = intent["plan"]["policy"]
        policy(settings)
        exact_document(intent, settings)
        return True

    def apply(self, intent):
        self.verify(intent)
        settings = intent["plan"]["policy"]
        if self.path.exists() and self.read() == settings:
            return
        with tempfile.TemporaryDirectory(dir=self.path.parent) as folder:
            path = Path(folder) / "policy"
            with path.open("xb") as out:
                os.fchmod(out.fileno(), 0o600)
                out.write(canonical(settings).encode())
                out.flush()
                os.fsync(out.fileno())
            os.replace(path, self.path)
            fd = os.open(self.path.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def inspect(self, intent, challenge):
        self.verify(intent)
        exact_document(intent, self.read())
        return dict(binding(intent, challenge), matched=True, checks={"policy": "pass"}, terminal=False)


class MigrationBackend(Protocol):
    """Installed capability. It must validate the exact dialect, steps and safety profile."""
    def supports(self, plan): ...
    def apply_once(self, plan, plan_digest): ...
    def inspect(self, plan, plan_digest, question): ...


class Migration:
    kind = "migration"

    def __init__(self, reviewed, backend: MigrationBackend):
        self.plan = json.loads(canonical(reviewed))
        self.backend = backend

    def verify(self, intent):
        plan = self.plan
        exact_document(intent, plan)
        keys = {"schema", "dialect", "transaction", "backup", "recovery", "steps"}
        need(shape(plan, keys) and plan["schema"] == "migration@1"
             and all(matches(KEY, plan[k]) for k in ("dialect", "transaction", "backup", "recovery"))
             and type(plan["steps"]) is list and 0 < len(plan["steps"]) <= 64, "MIGRATION_PLAN_INVALID")
        for i, step in enumerate(plan["steps"], 1):
            need(shape(step, {"id", "sql", "sha256"}) and type(step["id"]) is int and step["id"] == i
                 and type(step["sql"]) is str and 0 < len(step["sql"].encode()) <= 16384
                 and hashlib.sha256(step["sql"].encode()).hexdigest() == step["sha256"], "MIGRATION_STEP_INVALID")
        need(all(callable(getattr(self.backend, name, None)) for name in ("supports", "apply_once", "inspect"))
             and self.backend.supports(plan) is True, "MIGRATION_NOT_SUPPORTED")
        return True

    def apply(self, intent):
        self.verify(intent)
        self.backend.apply_once(self.plan, digest(self.plan))

    def inspect(self, intent, challenge):
        self.verify(intent)
        return self.backend.inspect(self.plan, digest(self.plan), binding(intent, challenge))
