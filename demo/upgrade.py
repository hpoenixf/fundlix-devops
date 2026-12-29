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


def snapshot(operator, folder, *, target=None):
    """Explicit opt-in export of synthetic evidence only. Never copy executable slots."""
    if folder is None:
        return
    target = operator.target if target is None else target
    state = folder / target["target"]
    state.mkdir(mode=0o700)
    path = state / "target.json"
    with path.open("xb") as file:
        os.fchmod(file.fileno(), 0o600)
        file.write(canonical(target).encode())
    database = state / "ledger.sqlite3"
    database.touch(mode=0o600, exist_ok=False)
    with closing(sqlite3.connect(database)) as copy:
        operator.receiver.ledger.db.backup(copy)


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


def exercise_no_eval(root, *, save_state=None):
    """Cold local A -> B -> A fixture. The existing v2 engine is unchanged."""
    import copy
    from demo.local_delivery import Fixture

    need("protocol.acceptance_evidence" not in sys.modules, "EVAL_MODULE_LOADED")
    if save_state is not None:
        save_state.mkdir(mode=0o700)
    # TemporaryDirectory always supplied an empty private root; no saved
    # ledger, approval, application, credentials, or Git registration input.
    need(not list(root.iterdir()), "FRESH_LOCAL_ROOT_REQUIRED")
    calls = 0
    def forbidden(_):
        nonlocal calls
        calls += 1
        raise AssertionError("no provider in local fixture")
    with closing(Fixture(root)) as op:
        op.receiver.evidence_reader = forbidden
        baseline = op.baseline
        first = op.checkpoint()
        before_http = op.http_readback(baseline)
        need(before_http["matched"], "BASELINE_HTTP_UNCONFIRMED")
        forward = op.candidate(1, first)
        need(op.settle(forward)["phase"] == "accepted", "FORWARD_UNCONFIRMED")
        forward_id = request_id(forward)
        active = op.checkpoint()
        forward_http = op.http_readback(forward)
        need(forward_http["matched"] and active["active"] != first["active"], "FORWARD_HTTP_UNCONFIRMED")
        forward_status = op.receiver.status(forward_id)
        need(forward_status["latestObservation"]["evaluation"]["state"] == "not_configured", "EVAL_POLICY_CHANGED")
        off = copy.deepcopy(op.settings)
        off["evaluation"] = dict(mode="off", location="external", providerRef="fixture-eval",
                                  planSha256=digest("never requested fixture"), expectedTotal=3)
        back = op.candidate(2, active, old=baseline, settings=off)
        back["operation"] = "rollback"
        op.review_rollback(back)
        need(op.settle(back)["phase"] == "accepted", "RETURN_UNCONFIRMED")
        back_id = request_id(back)
        after = op.checkpoint()
        after_http = op.http_readback(back)
        historical = op.receiver.status(forward_id)
        restored = op.receiver.status(back_id)
        need(after["active"] == first["active"] and after_http == before_http
             and op.starts == 3 and op.installs == 2 and after["generation"] == 2
             and historical["phase"] == "accepted" and historical["selectionState"] == "superseded"
             and restored["latestObservation"]["evaluation"]["state"] == "not_requested"
             and all(r["releaseEligible"] is False and r["costReservation"] is None
                     for r in (historical,restored)), "EXACT_RETURN_UNPROVEN")
        snapshot(op, save_state)
        result = dict(schema="delivery-local-exercise@1", synthetic=True,
                      productionQualification=False, releaseEligible=False,
                      targetId=op.target["target"], enrollmentGeneration=first["generation"],
                      products=[dict(version=i["plan"]["version"],artifactSha256=i["artifact"]["digest"]["value"])
                                for i in (baseline,forward)],
                      forwardRequestId=forward_id, rollbackRequestId=back_id,
                      forwardSelection=historical["selectionState"], rollbackSelection=restored["selectionState"],
                      observedHttp=[before_http,forward_http,after_http],
                      evaluationStates=["not_configured","not_requested"],
                      starts=op.starts, installedSlots=op.installs, selectedGeneration=after["generation"])
    need(op.child is None and calls == 0 and "protocol.acceptance_evidence" not in sys.modules,
         "FIXTURE_SHUTDOWN_OR_EVAL_UNCONFIRMED")
    return dict(result, liveProcessesAtExit=0, evaluationReaderCalls=calls, evaluationModuleLoaded=False)


def exercise_forward(home, *, save_state=None):
    from demo.forward import ForwardFixture

    need(not list(home.iterdir()), "FRESH_LOCAL_ROOT_REQUIRED")
    if save_state is not None:
        save_state.mkdir(mode=0o700)
    with closing(ForwardFixture(home)) as op:
        enrolled = op.enroll()
        baseline = op.ledger.checkpoint(op.target)["activation"]
        # Exercise the already running worker before any maintenance handoff.
        result = op.running({"exerciseProducts": True}, 45, limit=16384)
        target = result.pop("target")
        site = op.ledger.checkpoint(target)
        need(op.starts == 1 and op.receiver._actual(enrolled) == baseline
             and site["accepted"] and site["generation"] == 5
             and all(row["executorSha256"] == baseline["artifact"]["digest"]["value"]
                     for row in result["receipts"]), "PRODUCT_EXECUTOR_CHANGED")

        # Independent maintenance exercise on the same ledger.
        upgrades = [op.upgrade(1), op.upgrade(2, lose_ack=True)]
        active = op.ledger.checkpoint(op.target)["activation"]
        original = op.ledger.original(op.target, upgrades[-1]["requestId"])
        latest = op.receiver._actual(original["intent"])
        need(active == latest and op.starts == 3 and op.ledger.checkpoint(target) == site
             and op.ledger.db.execute("SELECT count(*) FROM requests").fetchone()[0] == 7
             and not result["evaluationModuleLoaded"] and "protocol.acceptance_evidence" not in sys.modules,
             "FORWARD_EXERCISE_UNCONFIRMED")
        snapshot(op, save_state)
        snapshot(op, save_state, target=target)
    need(op.child is None and result["liveProcessesAtExit"] == 0, "FIXTURE_SHUTDOWN_UNCONFIRMED")
    return dict(schema="delivery-local-forward@1", synthetic=True, productionQualification=False,
                releaseEligible=False, executorId=op.target["target"], applicationId=target["target"],
                baselineSha256=baseline["artifact"]["digest"]["value"], upgrades=upgrades, products=result,
                executorStarts=op.starts, liveProcessesAtExit=0)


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
    parser.add_argument("--save-state", type=Path, help="save synthetic readback snapshots in a new private directory")
    display = parser.add_mutually_exclusive_group()
    display.add_argument("--validate-policy", type=Path, metavar="FILE",
                         help="validate only the given policy and print its canonical digest")
    parser.add_argument("--bundle", action="store_true", help="use the enrolled HTML, CSS and module fixture")
    display.add_argument("--monitor", action="store_true", help="show synthetic Web readback before rollback")
    display.add_argument("--reference", action="store_true", help="print contracts and limits without running a fixture")
    display.add_argument("--local-no-eval", action="store_true", help="fresh synthetic local static A/B/rollback, no Git queue or Eval")
    display.add_argument("--local-forward", action="store_true", help="fixed-worker product delivery, then two local executor upgrades")
    args = parser.parse_args()
    if args.bundle and (args.local_no_eval or args.local_forward or args.reference or args.validate_policy is not None):
        parser.error("--bundle requires the full exercise")
    if (args.local_no_eval or args.local_forward) and args.policy is not None:
        parser.error("local no-Eval fixture does not load an external policy")
    if args.validate_policy is not None:
        if args.save_state is not None or args.policy is not None:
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
            if args.local_forward:
                summary = exercise_forward(Path(folder).resolve(), save_state=args.save_state)
                view = None
            elif args.local_no_eval:
                summary = exercise_no_eval(Path(folder).resolve(),save_state=args.save_state)
                view = None
            else:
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
