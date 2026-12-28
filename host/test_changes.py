import copy
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from demo.migration import PLAN, SyntheticSQLite
from demo.receiver import DEFAULT_POLICY, Operator, identity, intent_for, target
from host.changes import Configuration, Migration
from host.delivery import request_id
from host.executor import sha
from protocol.deploy_protocol import Block, canonical, digest


class IndependentChanges(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.op = Operator(self.home, target("fixture-web", ["health", "business"]))
        self.addCleanup(self.op.close)
        self.op.ledger.enroll_fixture(self.op.target, identity("a"*40, "d"*64), verified_baseline=True)
        self.checkpoint = self.op.ledger.checkpoint(self.op.target)
        self.db = SyntheticSQLite()
        self.addCleanup(self.db.close)

    def intent(self, event, plan=PLAN, kind="migration"):
        return intent_for(self.op.target, event, identity("b"*40, digest(plan)), kind, plan,
                          canonical(plan).encode(), operation="apply",
                          settings=plan if kind == "configuration" else DEFAULT_POLICY)

    def test_config_only_edit_does_not_switch_or_rewrite_a_claim(self):
        config = Configuration(self.home / "policy.json")
        first = self.intent(1, DEFAULT_POLICY, "configuration")
        self.assertEqual(self.op.finish(first, config)["outcome"], "change-verified")
        updated = dict(DEFAULT_POLICY, timeoutSeconds=17, minimumPassPercent=95, observationAttempts=1)
        second = self.intent(2, updated, "configuration")
        self.assertEqual(self.op.finish(second, config)["phase"], "accepted")
        self.assertEqual(self.op.receive(first, config)["disposition"], "readback-only")
        self.assertEqual(config.read(), updated)
        self.assertEqual(self.op.ledger.checkpoint(self.op.target), self.checkpoint)
        self.assertEqual(self.op.ledger.original(self.op.target, request_id(first))["intent"], first)
        with self.assertRaisesRegex(Block, "ORIGINAL_INTENT_CHANGED"):
            self.op.submit(self.intent(1, updated, "configuration"), config)
        with self.assertRaisesRegex(Block, "CHANGE_DIGEST_MISMATCH"):
            self.op.submit(dict(second, origin=dict(first["origin"], eventId="3"),
                                plan=dict(second["plan"], reviewSha256="a"*64)), config)

    def test_create_and_alter_same_origin_and_new_origin_both_repeat_safely(self):
        adapter = Migration(PLAN, self.db)
        first = self.intent(1)
        self.assertEqual(self.op.finish(first, adapter)["outcome"], "change-verified")
        self.assertEqual(self.op.receive(first, adapter)["disposition"], "readback-only")
        self.assertEqual(self.op.finish(self.intent(2), adapter)["phase"], "accepted")
        self.assertEqual(self.db.db.total_changes, 2)
        self.assertTrue(self.db.schema_matches())
        self.assertFalse(self.db.backup.execute("PRAGMA table_info(sample)").fetchall())
        self.assertEqual(self.op.ledger.checkpoint(self.op.target), self.checkpoint)
        self.assertEqual(self.op.receiver.history(request_id(first))[0]["checks"],
                         {"schema": "pass", "journal": "pass"})

    def test_lost_commit_reply_reconciles_journal_and_schema_without_second_apply(self):
        adapter = Migration(PLAN, self.db)
        original = self.intent(1)
        rid = request_id(original)
        apply = self.db.apply_once
        def interrupted(*args):
            apply(*args)
            raise TimeoutError()
        with patch.object(self.db, "apply_once", interrupted):
            self.assertEqual(self.op.submit(original, adapter)["phase"], "observe-only")
        self.op.reopen()
        with patch.object(self.db, "apply_once", side_effect=AssertionError()) as writes:
            self.assertEqual(self.op.receive(original, adapter)["disposition"], "readback-only")
            with self.assertRaisesRegex(Block, "ACTIVE_REQUEST_REQUIRES_READBACK"):
                self.op.submit(self.intent(2, DEFAULT_POLICY, "configuration"), Configuration(self.home/"policy"))
            with patch.object(self.db, "schema_matches", return_value=False):
                self.assertEqual(self.op.receiver.collect(rid, adapter)["phase"], "observe-only")
            with patch.object(self.db, "journal", return_value=[]):
                self.assertEqual(self.op.receiver.collect(rid, adapter)["phase"], "observe-only")
            self.assertEqual(self.op.receiver.collect(rid, adapter)["phase"], "accepted")
            writes.assert_not_called()

    def test_second_step_error_rolls_back_ddl_and_journal_without_reapplying(self):
        self.db.db.set_authorizer(lambda action, *_: sqlite3.SQLITE_DENY
                                  if action == sqlite3.SQLITE_ALTER_TABLE else sqlite3.SQLITE_OK)
        adapter = Migration(PLAN, self.db)
        original = self.intent(1)
        result = self.op.submit(original, adapter)
        self.assertEqual(result["phase"], "observe-only")
        self.assertEqual(self.db.journal(), [])
        self.assertEqual(self.db.db.execute("PRAGMA table_info(sample)").fetchall(), [])
        self.assertEqual(self.op.receiver.collect(request_id(original), adapter)["phase"], "observe-only")

    def test_unsupported_empty_reordered_or_changed_plan_never_executes(self):
        tampered = copy.deepcopy(PLAN)
        tampered["steps"][0]["sql"] = "DROP TABLE sample"
        changed = copy.deepcopy(tampered)
        changed["steps"][0]["sha256"] = sha(changed["steps"][0]["sql"].encode())
        for plan in (dict(PLAN, dialect="other"), dict(PLAN, recovery="automatic"),
                     dict(PLAN, transaction="none"), dict(PLAN, backup="none"), dict(PLAN, steps=[]),
                     dict(PLAN, steps=PLAN["steps"][::-1]), tampered, changed):
            with self.subTest(plan=plan), self.assertRaises(Block):
                self.op.submit(self.intent(1, plan), Migration(plan, self.db))
        with self.assertRaisesRegex(Block, "MIGRATION_NOT_SUPPORTED"):
            self.op.submit(self.intent(1), Migration(PLAN, None))
        self.assertEqual(self.db.db.total_changes, 0)
        self.assertIsNone(self.op.ledger.lookup(request_id(self.intent(1))))
