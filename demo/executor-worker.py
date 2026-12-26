"""Disposable trusted receiver component. Measure loaded bytes once, never reread current/."""
import hashlib
import json
from pathlib import Path
import sys

files = {name: Path(name).read_text() for name in ("receiver.py", "rules.json", "executor.json", "bindings.json")}
slot = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
refs = json.loads(files["bindings.json"])
rules = json.loads(files["rules.json"])
for line in sys.stdin:
    question = json.loads(line)
    checks = {"health": "pass", "capability": "pass" if rules["handler"] == refs["handlerRef"] else "fail"}
    if "diagnostics" in question:
        question.pop("diagnostics")
        checks["diagnostics"] = "pass" if __debug__ else "fail"
    print(json.dumps(dict(question, runningSlot=slot, activationId=sys.argv[1], matched=True, checks=checks,
                          terminal="fail" in checks.values())), flush=True)
