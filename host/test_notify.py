"""A transport acknowledgement may disappear after the original comment was posted."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from demo.receiver import ReceiverFixture
from host.delivery import notify, request_id
from protocol.deploy_protocol import Block


class OriginalNotification(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.op = ReceiverFixture(Path(temp.name).resolve())
        self.addCleanup(self.op.close)
        self.op.enroll()
        intent, adapter = self.op.candidate("b", 2)
        self.rid = request_id(intent)
        self.op.finish(intent, adapter)
        self.issue = dict(issuer="fixture-issue", repositoryId="forge:control", number=2, comments=0)
        self.posts = []

    def api(self, n, route, body=None):
        self.assertEqual(n, 2)
        if body is None:
            return self.posts[:]
        self.posts.append({"body": body, "user": {"id": 31}})
        raise TimeoutError()

    def send(self, notifier=31):
        return notify(self.op.receiver, self.rid, issue=self.issue, notifier_id=notifier, api=self.api)

    def test_lost_ack_and_stale_comment_count_cannot_send_twice(self):
        self.assertEqual(self.op.receiver.notification_status(self.rid), "unrecorded")
        with self.assertRaises(TimeoutError):
            self.send()
        self.op.reopen()
        self.assertEqual(self.op.receiver.notification_status(self.rid), "unknown")
        self.assertEqual(self.send(), "unconfirmed")
        self.issue["comments"] = 1
        self.assertEqual(self.send(), "already_sent")
        self.op.reopen()
        self.issue["comments"] = 0
        self.assertEqual(self.send(), "already_sent")
        self.assertEqual(self.op.receiver.notification_status(self.rid), "confirmed")
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.op.ledger.lookup(self.rid)["phase"], "accepted")
        self.assertEqual(self.op.starts, 2)

    def test_mismatched_notifier_and_conflicting_comment_do_not_confirm(self):
        with self.assertRaises(TimeoutError):
            self.send()
        self.issue["comments"] = 1
        with self.assertRaisesRegex(Block, "NOTIFICATION_BINDING_CHANGED"):
            self.send(32)
        self.posts[0]["body"] += " changed"
        with self.assertRaisesRegex(ValueError, "RESULT_CONFLICT"):
            self.send()
        self.assertEqual(self.op.receiver.notification_status(self.rid), "unknown")
        self.assertEqual(len(self.posts), 1)

    def test_incomplete_read_before_attempt_does_not_consume_the_send(self):
        self.issue["comments"] = 1
        with self.assertRaisesRegex(ValueError, "CHECK_COMMENTS"):
            self.send()
        self.assertEqual(self.op.receiver.notification_status(self.rid), "unrecorded")
        self.assertEqual(self.posts, [])
