"""Disposable trusted receiver component. Measure loaded bytes once, never reread current/."""
import hashlib
import json
from pathlib import Path
import secrets
import sys

names = ("receiver.py", "rules.json", "executor.json", "bindings.json")
if len(sys.argv) > 2:
    names += ("products.py",)
files = {name: Path(name).read_text() for name in names}
slot = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
refs = json.loads(files["bindings.json"])
rules = json.loads(files["rules.json"])
identity = dict(activationId=sys.argv[1])
if "version" in rules:
    # Only the fixed launcher supplies the reviewed source directory and enrolled scope.
    sys.path.insert(0, sys.argv[2])
    from protocol.deploy_protocol import digest, manifest
    spec = json.loads(files["executor.json"])
    target = json.loads(sys.argv[4])
    baseline = json.loads(sys.argv[6]) if len(sys.argv) == 7 else None
    actual = dict(schema="deploy-activation@1", target=target["target"], manifestDigest=manifest(target),
                  environment=target["environment"], kind="executor", generation=int(sys.argv[5]),
                  version=rules["version"], tree=rules["tree"],
                  artifact=dict(repositoryId=spec["repositoryId"], revision=spec["revision"],
                                digest=dict(algorithm="sha256", value=slot)),
                  migrationSha256=rules["migrationSha256"], configSha256=digest(refs),
                  instanceSha256=secrets.token_hex(32))
    identity["activationSha256"] = digest(actual)
    sys.path.insert(0, str(Path.cwd()))
    from products import exercise_products

for line in sys.stdin:
    question = json.loads(line)
    checks = {"health": "pass", "capability": "pass" if rules["handler"] == refs["handlerRef"] else "fail"}
    if "version" in rules:
        if question.pop("readActivation", False):
            print(json.dumps(dict(question, activation=actual)), flush=True)
            continue
        if question == {"exerciseProducts": True}:
            print(json.dumps(exercise_products(Path(sys.argv[3]), target, actual, sys.argv[1],
                                               baseline=baseline)), flush=True)
            continue
    if "diagnostics" in question:
        question.pop("diagnostics")
        checks["diagnostics"] = "pass" if __debug__ else "fail"
    print(json.dumps(dict(question, runningSlot=slot, **identity, matched=True, checks=checks,
                          terminal="fail" in checks.values())), flush=True)
