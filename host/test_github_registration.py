"""Run the registration process and existing receiver separately against local Git."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import chdir
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from demo.receiver import ReceiverFixture
from host import github_registration as registration
from host.delivery import notify, reference, request_id
from host.receiver_queue import fetch_request
from protocol.deploy_protocol import Block, canonical, digest


class ControlCheckout(unittest.TestCase):
    """Only the disposable control checkout and its Git transport."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.clean = dict(PATH=os.defpath, HOME=str(self.home), GIT_CONFIG_NOSYSTEM="1",
                          GIT_ALLOW_PROTOCOL="file", GIT_TERMINAL_PROMPT="0")
        self.remote = self.home / "queue.git"
        self.run_git(self.home, "init", "--bare", "-b", "delivery-queue", str(self.remote))
        self.checkout = self.home / "control"
        self.run_git(self.home, "clone", self.remote.as_uri(), str(self.checkout))
        self.run_git(self.checkout, "commit", "--allow-empty", "-m", "Provision queue")
        self.run_git(self.checkout, "push", "origin", registration.QUEUE)
        self.parent = self.tip()
        self.output = self.home / "outputs"

    def run_git(self, cwd, *args):
        return subprocess.run(["/usr/bin/git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                               *args], cwd=cwd, env=self.clean, check=True, timeout=10,
                              capture_output=True).stdout.decode().strip()

    def tip(self):
        return self.run_git(self.remote, "rev-parse", registration.QUEUE)

    def launch(self, cwd=None, output=None, **env):
        routing = dict(GITHUB_EVENT_NAME="issues", GITHUB_REF="refs/heads/main", GITHUB_REPOSITORY_ID="42",
                       PRIVATE_CONTROL="true", ISSUE_ACTION="opened", ISSUE_NUMBER="2",
                       APPROVED_REFERENCE=canonical(self.packet), ACKNOWLEDGED_PARENT=self.parent)
        return subprocess.run([sys.executable, "-I", "-B", str(ROOT / "host/github_registration.py")],
                              env={**self.clean, **routing, "GITHUB_OUTPUT": str(output or self.output), **env},
                              cwd=cwd or self.checkout, capture_output=True, timeout=15)


class Registration(ControlCheckout):
    def setUp(self):
        super().setUp()
        self.op = ReceiverFixture(self.home)
        self.addCleanup(self.op.close)
        self.op.enroll()
        self.intent, self.adapter = self.op.candidate("b", 2)
        self.intent["origin"] = dict(issuer="github-issue", repositoryId="github:42", eventId="2")
        self.packet = reference(self.intent)

    def test_short_registration_exits_before_claim_and_independent_callback(self):
        self.op.grants.add(digest(self.intent))
        result = self.launch()
        self.assertEqual(result.returncode, 0, result.stderr)
        rid = request_id(self.intent)
        self.assertEqual(json.loads(result.stdout), dict(status="registered", requestId=rid, queueCommit=self.tip()))
        self.assertEqual(self.output.read_text().splitlines(),
                         ["status=registered", "requestId=" + rid, "queueCommit=" + self.tip()])
        self.assertIsNone(self.op.ledger.lookup(rid))
        self.assertEqual(self.op.starts, 1)
        self.assertEqual(self.run_git(self.remote, "ls-tree", "--name-only", self.tip()), "request.json")
        fetch_request(self.remote.as_uri(), registration.QUEUE, self.home, self.clean)
        raw = (self.home / "request.json").read_text()
        self.assertEqual(raw, canonical(self.packet))
        packet = json.loads(raw)
        self.assertEqual(self.op.receive(self.intent, self.adapter, packet)["disposition"], "first-claim")
        self.op.reopen()
        self.assertEqual(self.op.receive(self.intent, self.adapter, packet)["disposition"], "readback-only")
        self.assertEqual(self.op.receiver.collect(rid, self.adapter)["phase"], "accepted")
        issue = dict(issuer="github-issue", repositoryId="github:42", number=2, comments=0)
        sent = []

        def api(n, path, body):
            sent.append((n, path))
            return {"user": {"id": 7}, "body": body}

        for outcome in ("sent", "already_sent"):
            self.assertEqual(notify(self.op.receiver, rid, issue=issue, notifier_id=7, api=api), outcome)
        self.assertEqual(sent, [(2, "/comments")])
        self.assertEqual(self.op.starts, 2)

    def test_wrong_event_or_bad_packet_never_writes_or_echoes_input(self):
        for values in (dict(PRIVATE_CONTROL="false"), dict(ISSUE_ACTION="edited"), dict(ISSUE_NUMBER="3"),
                       dict(GITHUB_EVENT_NAME="pull_request"), dict(GITHUB_REPOSITORY_ID="43"),
                       dict(GITHUB_REF=registration.QUEUE), dict(ISSUE_NUMBER="2\nextra=value"),
                       dict(ACKNOWLEDGED_PARENT="0"*40), dict(ACKNOWLEDGED_PARENT="refs/heads/main"),
                       dict(APPROVED_REFERENCE=canonical(dict(self.packet, private="DO_NOT_PRINT"))),
                       dict(APPROVED_REFERENCE='{"requestId":"DO_NOT_PRINT",' + canonical(self.packet)[1:])):
            with self.subTest(fields=list(values)):
                result = self.launch(**values)
                self.assertEqual((result.returncode, result.stdout, result.stderr),
                                 (2, b"", b"REGISTRATION_UNCONFIRMED\n"))
        self.assertFalse(self.output.exists() and self.output.stat().st_size)
        self.assertEqual(self.tip(), self.parent)

    def test_replay_conflict_and_stale_parent_cannot_replace_unacknowledged_request(self):
        self.assertEqual(self.launch().returncode, 0)
        first = self.tip()
        self.assertEqual(json.loads(self.launch().stdout)["status"], "already-registered")
        changed = dict(self.packet, intentSha256="e"*64)
        self.assertEqual(self.launch(APPROVED_REFERENCE=canonical(changed), ACKNOWLEDGED_PARENT=first).returncode, 2)
        other = dict(self.intent, origin=dict(self.intent["origin"], eventId="3"))
        fields = dict(APPROVED_REFERENCE=canonical(reference(other)), ISSUE_NUMBER="3")
        self.assertEqual(self.launch(**fields).returncode, 2)
        self.assertEqual(self.tip(), first)
        self.assertEqual(self.launch(ACKNOWLEDGED_PARENT=first, **fields).returncode, 0)
        second = self.tip()
        self.assertEqual(self.run_git(self.remote, "rev-parse", second+"^"), first)
        self.assertEqual(self.launch().returncode, 2)
        self.assertEqual(self.tip(), second)

    def test_unexpected_branch_tree_is_never_replaced(self):
        (self.checkout / "unrelated").write_text("retain")
        self.run_git(self.checkout, "add", "unrelated")
        self.run_git(self.checkout, "commit", "-m", "Wrong queue layout")
        self.run_git(self.checkout, "push", "origin", registration.QUEUE)
        prior = self.tip()
        self.assertEqual(self.launch(ACKNOWLEDGED_PARENT=prior).returncode, 2)
        self.assertEqual(self.tip(), prior)

    def test_two_registrars_one_acknowledged_parent_never_overwrite(self):
        second = self.home / "other"
        self.run_git(self.home, "clone", self.remote.as_uri(), str(second))
        other = dict(self.intent, origin=dict(self.intent["origin"], eventId="3"))
        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(self.launch)
            b = pool.submit(self.launch, second, self.home/"other-output", ISSUE_NUMBER="3",
                            APPROVED_REFERENCE=canonical(reference(other)))
            rows = [a.result(), b.result()]
        self.assertEqual(sorted(row.returncode for row in rows), [0, 2])
        winner = next(json.loads(r.stdout) for r in rows if r.returncode == 0)
        self.assertEqual(self.tip(), winner["queueCommit"])
        self.assertEqual(self.run_git(self.remote, "rev-parse", self.tip()+"^"), self.parent)

    def test_lost_push_reply_is_reconciled_without_a_second_push(self):
        original = registration.git
        for applied in (False, True):
            attempts = []
            def uncertain(*args, **kwargs):
                if args[0] != "push":
                    return original(*args, **kwargs)
                attempts.append(args)
                if applied:
                    original(*args, **kwargs)
                raise subprocess.TimeoutExpired("git", 20)

            with patch.dict(os.environ, self.clean, clear=True), chdir(self.checkout), \
                    patch.object(registration, "git", uncertain):
                if not applied:
                    with self.assertRaisesRegex(Block, "REGISTRATION_UNCONFIRMED"):
                        registration.register(self.packet, self.parent)
                    self.assertEqual(self.tip(), self.parent)
                else:
                    self.assertEqual(registration.register(self.packet, self.parent), ("registered", self.tip()))
                self.assertEqual(len(attempts), 1)
