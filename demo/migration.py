"""Disposable SQLite only. The installed capability allows exactly two DDL statements."""
import json
from pathlib import Path
import sqlite3

from protocol.deploy_protocol import need

PLAN = json.loads((Path(__file__).parent / "examples/migration.json").read_bytes())
SQL = ("CREATE TABLE sample (id INTEGER PRIMARY KEY)", "ALTER TABLE sample ADD COLUMN label TEXT")


class SyntheticSQLite:
    def __init__(self):
        self.db = sqlite3.connect(":memory:", isolation_level=None)
        self.backup = sqlite3.connect(":memory:")
        self.db.execute("CREATE TABLE changes (id INTEGER PRIMARY KEY, plan TEXT, sha TEXT)")

    def close(self):
        self.backup.close()
        self.db.close()

    def supports(self, plan):
        return (plan["dialect"] == "sqlite" and plan["transaction"] == "single"
                and plan["backup"] == "memory-snapshot" and plan["recovery"] == "rollback-before-commit"
                and tuple(s["sql"] for s in plan["steps"]) == SQL)

    def journal(self):
        return self.db.execute("SELECT id, plan, sha FROM changes ORDER BY id").fetchall()

    @staticmethod
    def expected(plan, pin):
        return [(s["id"], pin, s["sha256"]) for s in plan["steps"]]

    def schema_matches(self):
        return self.db.execute("PRAGMA table_info(sample)").fetchall() == [
            (0, "id", "INTEGER", 0, None, 1), (1, "label", "TEXT", 0, None, 0)]

    def apply_once(self, plan, plan_digest):
        need(self.supports(plan), "UNSUPPORTED_SQL")
        if self.journal():
            need(self.journal() == self.expected(plan, plan_digest) and self.schema_matches(), "MIGRATION_DRIFT")
            return
        self.db.backup(self.backup)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            for step in plan["steps"]:
                self.db.execute(step["sql"])
                self.db.execute("INSERT INTO changes VALUES (?,?,?)", (step["id"], plan_digest, step["sha256"]))
            need(self.schema_matches(), "SCHEMA_MISMATCH")
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def inspect(self, plan, plan_digest, question):
        exact = self.journal() == self.expected(plan, plan_digest)
        checks = {"journal": "pass" if exact else "unknown",
                  "schema": "pass" if self.schema_matches() else "unknown"}
        return dict(question, matched=exact, checks=checks, terminal=False)
