"""Native-synthetic records. Never contact a target or submit an Issue."""
import json
import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path

import native_stage_receipt as native
from receipt import send_receipt

MODULE = Path(native.__file__)
A, B = "a" * 64, "b" * 64
BINDING = dict(issue=27, tag="v2.0.2", archive_sha256=A, registry_sha256=B)
ARGS = ["--issue", "27", "--tag", "v2.0.2", "--archive-sha256", A, "--registry-sha256", B]


def record(accepted=True):
    identity = dict(version="2.0.2", archiveSha256=A)
    state = "applied" if accepted else "awaiting-acceptance"
    code = "HOSTED_ALREADY_APPLIED" if accepted else "HOSTED_STAGE_ACCEPTANCE_REQUIRED"
    return dict(schema="fundlix-stage-trigger@1", tag="v2.0.2", issue=27, registrySha256=B,
                created="2026-12-20T00:00:00Z", phase="readback", code=code,
                stage=dict(state=state, code=code, next="private fixture detail", expected=identity,
                           actual={"web": deepcopy(identity), "worker": deepcopy(identity)}),
                stageAccepted=accepted, time="2026-12-20T00:01:00Z")


class NativeStageReadback(unittest.TestCase):
    def cli(self, payload, *args):
        return subprocess.run([sys.executable, "-I", "-B", str(MODULE), *(args or ARGS)],
                              input=payload, capture_output=True, timeout=8)

    def test_native_states_are_distinct_in_both_exit_code_and_sanitized_body(self):
        for accepted, expected in ((True, 0), (False, 3)):
            for phase in ("readback", "no-apply"):
                row = record(accepted)
                row["phase"] = phase
                done = self.cli(json.dumps(row).encode())
                self.assertEqual((done.returncode, done.stderr), (expected, b""))
                value = json.loads(done.stdout)
                self.assertIs(value["stageAccepted"], accepted)
                self.assertEqual(value, native.bound_projection(row, **BINDING))
                self.assertNotIn(b"private fixture detail", done.stdout)
                self.assertEqual(set(value), {"schema","issue","tag","version","archiveSha256",
                    "registrySha256","phase","stageState","stageAccepted","code","time"})

    def test_registration_is_from_a_different_input(self):
        for key, other in (("issue", 40), ("issue", True), ("tag", "v2.0.3"),
                           ("archive_sha256", B), ("registry_sha256", A)):
            with self.subTest(key=key):
                with self.assertRaisesRegex(native.ReceiptError, "REGISTRATION_MISMATCH"):
                    native.bound_projection(record(), **dict(BINDING, **{key: other}))

    def test_crossed_roles_absent_unknown_or_unobserved_results_are_rejected(self):
        for mutate in (
            lambda x: x["stage"]["actual"]["worker"].update(archiveSha256=B),
            lambda x: x["stage"]["actual"]["web"].update(version="2.0.1"),
            lambda x: x["stage"]["actual"].pop("worker"),
            lambda x: x["stage"]["actual"].update(extra=x["stage"]["expected"]),
            lambda x: x["stage"]["actual"]["worker"].update(private=1),
            lambda x: x["stage"].update(state="ready"),
            lambda x: x.update(phase="observe-only"),
            lambda x: x.update(stageAccepted=False),
            lambda x: x.update(stageAccepted=1),
            lambda x: x.update(issue=True),
            lambda x: x.update(code="private fixture detail"),
            lambda x: x.update(time="2026-02-30T00:00:00Z"),
        ):
            value = record()
            mutate(value)
            with self.assertRaises(native.ReceiptError):
                native.bound_projection(value, **BINDING)

    def test_raw_json_never_echoed_and_input_is_bounded(self):
        for raw in (b'{"tag":"v1.0.0","tag":"private fixture detail"}', b"x"*16385,
                    b'{"invalid":"\xff"}', b'{"unexpected":"private fixture detail"}'):
            done = self.cli(raw)
            self.assertEqual((done.returncode,done.stderr), (2,b""))
            self.assertEqual(json.loads(done.stdout), {"code":"RECEIPT_REJECTED",
                             "schema":"fundlix-public-stage-receipt-error@1"})

    def test_other_targets_can_pin_different_components_not_just_any_one_role(self):
        ident = dict(version="4.3.1",archiveSha256=B)
        roles = ("api", "jobs", "indexer")
        actual = dict.fromkeys(roles, ident)
        self.assertTrue(native.observed_release(ident, actual, roles))
        for bad in (("api",), ("api","api","jobs","indexer"), (), ["api","jobs","indexer"]):
            self.assertFalse(native.observed_release(ident, actual, bad))
        self.assertFalse(native.observed_release(ident, dict(actual, jobs=dict(ident, archiveSha256=A)), roles))

    def test_original_notifier_takes_only_sanitized_bound_body(self):
        row = native.bound_projection(record(False), **BINDING)
        marker = "<!-- readback:27:synthetic -->"
        notice = marker + "\n" + json.dumps(row, sort_keys=True)
        calls = []
        def original_issue_api(n, path, body=None):
            self.assertEqual(n, BINDING["issue"])
            if body is None:
                self.assertEqual(path, "/comments?per_page=100")
                return [dict(user=dict(id=1), body=notice)]
            self.assertEqual(path, "/comments")
            self.assertNotIn("private fixture detail", body)
            self.assertIs(json.loads(body.split("\n", 1)[1])["stageAccepted"], False)
            calls.append(n)
            return dict(user=dict(id=1), body=body)
        self.assertEqual(send_receipt(dict(number=27, comments=0), marker, notice, 1, original_issue_api), "sent")
        self.assertEqual(send_receipt(dict(number=27, comments=1), marker, notice, 1, original_issue_api), "already_sent")
        self.assertEqual(calls, [27])
