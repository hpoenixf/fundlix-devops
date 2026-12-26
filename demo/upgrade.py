"""One offline registration -> existing receiver -> original notification exercise."""
import argparse
from contextlib import closing
import inspect
import json
import os
import sqlite3
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
if __package__ in ("", None):
    sys.path.insert(0, str(HERE.parent))
from demo.smoke import config_json
from host.changes import Configuration, Migration
from host.delivery import Change, Delivery, Release, notify, reference, request_id
from host.monitor_adapters import planned_target
from host.monitor_center import monitor
from host.receiver_queue import fetch_request
from protocol.deploy_protocol import CHANGES, LIMITS, MANIFEST, REQUEST, canonical, digest, need, policy


class LocalQueue:
    """An existing Git branch plus an in-memory issue API. No network credentials."""
    def __init__(self, root):
        self.repo, self.inbox = root / "queue", root / "inbox"
        self.repo.mkdir()
        self.inbox.mkdir(mode=0o700)
        self.env = dict(PATH=os.defpath, HOME=str(root), GIT_CONFIG_NOSYSTEM="1",
                        GIT_ALLOW_PROTOCOL="file", GIT_TERMINAL_PROMPT="0")
        self.git("init", "-q", "-b", "fixture")
        self.comments = {}

    def git(self, *args):
        subprocess.run(["/usr/bin/git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                        "-C", str(self.repo), *args], env=self.env, capture_output=True, timeout=10, check=True)

    def register(self, intent):
        # No bundle, SQL, grants or environment configuration in the packet.
        (self.repo/"request.json").write_text(canonical(reference(intent)))
        self.git("add", "request.json")
        self.git("commit", "-qm", "Synthetic registration")

    def pull(self):
        fetch_request(self.repo.as_uri(), "refs/heads/fixture", self.inbox, self.env)
        return config_json(self.inbox/"request.json")

    def report(self, receiver, rid, number):
        comments = self.comments.setdefault(number, [])
        issue = dict(issuer="fixture-issue", repositoryId="forge:control", number=number, comments=len(comments))

        def api(n, route, body=None):
            need(n == number, "NOTIFIER_TARGET_MISMATCH")
            if body is None:
                return list(comments)
            comments.append({"user": {"id": 31}, "body": body})
            issue["comments"] = len(comments)
            return comments[-1]

        def send():
            return notify(receiver, rid, issue=issue, notifier_id=31, api=api)

        need(send() == "sent" and send() == "already_sent" and len(comments) == 1, "DUPLICATE_NOTIFICATION")
        return "sent"


def deliver(queue, operator, intent, adapter):
    operator.grants.add(digest(intent))  # Synthetic independent approval, never derived from the inbox.
    queue.register(intent)
    packet = queue.pull()
    rid = request_id(intent)
    first = operator.receive(intent, adapter, packet)
    need(first["disposition"] == "first-claim", "MISSING_CLAIM")
    operator.reopen()
    retry = operator.receive(intent, adapter, packet)
    need(retry["disposition"] == "readback-only", "DUPLICATE_DISPATCH")
    final = operator.receiver.collect(rid, adapter)
    need(final["phase"] == "accepted", "UNSETTLED_" + intent["plan"]["kind"].upper())
    sent = queue.report(operator.receiver, rid, int(intent["origin"]["eventId"]))
    return dict(requestId=rid, operation=intent["operation"], kind=adapter.kind,
                revision=intent["artifact"]["revision"], transportSha256=intent["plan"]["transportSha256"],
                artifactSha256=intent["artifact"]["digest"]["value"], outcome=final["outcome"],
                checks=operator.receiver.history(rid)[-1]["checks"], notification=sent,
                execution=first["usage"], observation=final["usage"])


def change(operator, event, settings, value, adapter):
    from demo.receiver import identity, intent_for
    intent = intent_for(operator.target, event, identity("b"*40, digest(value)), adapter.kind, value,
                        canonical(value).encode(), settings=settings, operation="apply")
    return intent, adapter


def snapshot(operator, folder):
    """Explicit opt-in export of synthetic evidence only. Never copy executable slots."""
    if folder is None:
        return
    state = folder / operator.target["target"]
    state.mkdir(mode=0o700)
    path = state / "target.json"
    with path.open("xb") as file:
        os.fchmod(file.fileno(), 0o600)
        file.write(canonical(operator.target).encode())
    database = state / "ledger.sqlite3"
    database.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(database)) as copy:
        operator.ledger.db.backup(copy)


def exercise(root, settings, *, save_state=None, bundle=False):
    # Fixture modules load their own example JSON. A validation-only run must
    # still work when someone is editing those files or they are unavailable.
    from demo.adapters import OfflineTool, WebFixture
    from demo.migration import PLAN, SyntheticSQLite
    from demo.receiver import ReceiverFixture

    policy(settings)
    if save_state is not None:
        save_state.mkdir(mode=0o700)
    queue = LocalQueue(root)
    results = []
    executor, website = root/"executor", root/"website"
    executor.mkdir(mode=0o700)
    website.mkdir(mode=0o700)
    with closing(ReceiverFixture(executor)) as op:
        op.enroll()
        before = op.ledger.checkpoint(op.target)
        op.diagnostics = bool(settings["optionalChecks"])
        for args in (("a", 2), ("b", 3), ("b", 4, 1), ("a", 5, 1, "rollback")):
            results.append(deliver(queue, op, *op.candidate(*args, settings=settings)))
        need(op.starts == 3 and op.ledger.checkpoint(op.target) == dict(before, generation=2),
             "EXECUTOR_RECOVERY_UNPROVEN")
        starts = op.starts
        snapshot(op, save_state)

    with closing(WebFixture(website, settings, bundle=bundle)) as web, closing(SyntheticSQLite()) as db:
        web.enroll()
        baseline = web.ledger.checkpoint(web.target)
        config = Configuration(website / "settings.json")
        results.append(deliver(queue, web, *change(web, 11, settings, settings, config)))
        web.settings = config.read()
        results.append(deliver(queue, web, *change(web, 12, web.settings, PLAN, Migration(PLAN, db))))
        tool = OfflineTool(website)
        results.append(deliver(queue, web, tool.intent(web.target, 13, web.settings), tool))
        need(web.ledger.checkpoint(web.target) == baseline, "UNEXPECTED_SWITCH")
        results.append(deliver(queue, web, *web.candidate("b", 14)))
        source = dict(id="supervisor", kind="host", owner="fixture", availability="available",
                      **{"from": 100, "through": 150}, reference=dict(kind="opaque", id="fixture-observer"))
        # Capture a point-in-time view before returning to the accepted original.
        target = planned_target(web.receiver, results[-1]["requestId"], application="example", component="web",
                                candidate_version="fixture-b", source=source)
        view = monitor(dict(schema="deploy-monitor-input@1", dataKind="synthetic",
                            window=dict(start=100, end=150), targets=[target]), now=150)
        need(view["targets"][0]["progress"]["allCurrentAndPassing"], "READBACK_UNPROVEN")
        results.append(deliver(queue, web, *web.candidate("a", 15, 1, "rollback")))
        need(web.ledger.checkpoint(web.target) == dict(baseline, generation=2), "WEB_RECOVERY_UNPROVEN")
        snapshot(web, save_state)
    return dict(schema="delivery-exercise@1", synthetic=True, productionQualification=False,
                executorStarts=starts, originalNotifications=len(queue.comments),
                policySha256=policy(settings), receipts=results), view


def reference_view():
    methods = [reference, Delivery.receive, Delivery.collect, Delivery.confirm_no_handoff,
               Delivery.history, Delivery.status, notify, planned_target,
               Release.verify, Release.install, Release.installed, Release.activate, Release.inspect, Change.apply]
    return dict(targetFields=sorted(MANIFEST), plannedIntentFields=sorted(REQUEST | {"plan"}),
                inclusivePolicyBounds=LIMITS, changeChecks=CHANGES,
                samplePolicy=config_json(HERE / "examples/policy.json"),
                api=[fn.__qualname__ + str(inspect.signature(fn)) for fn in methods])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", type=Path, help="policy for the full synthetic exercise")
    parser.add_argument("--bundle", action="store_true", help="use the enrolled HTML, CSS and module fixture")
    parser.add_argument("--save-state", type=Path, help="save synthetic readback snapshots in a new private directory")
    display = parser.add_mutually_exclusive_group()
    display.add_argument("--validate-policy", type=Path, metavar="FILE",
                         help="validate only the given policy and print its canonical digest")
    display.add_argument("--monitor", action="store_true", help="show synthetic Web readback before rollback")
    display.add_argument("--reference", action="store_true", help="print contracts and limits without running a fixture")
    args = parser.parse_args()
    if args.validate_policy is not None:
        if args.save_state is not None or args.policy is not None or args.bundle:
            parser.error("validation cannot run an exercise or save state")
        try:
            pin = policy(config_json(args.validate_policy))
        except (OSError, ValueError, RecursionError):
            print("POLICY_INVALID", file=sys.stderr)
            return 2
        print(json.dumps(dict(valid=True, policySha256=pin, authorizesMutation=False)))
        return 0
    if args.reference:
        print(json.dumps(reference_view(), indent=2))
        return 0
    try:
        with tempfile.TemporaryDirectory() as folder:
            summary, view = exercise(Path(folder).resolve(), config_json(args.policy or HERE / "examples/policy.json"),
                                     save_state=args.save_state, bundle=args.bundle)
        print(json.dumps(view if args.monitor else summary, indent=2))
    except Exception as exc:
        from protocol.deploy_protocol import Block
        print(json.dumps({"synthetic": True, "status": "blocked",
                          "code": str(exc) if isinstance(exc, Block) else "FIXTURE_UNCONFIRMED"}), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
