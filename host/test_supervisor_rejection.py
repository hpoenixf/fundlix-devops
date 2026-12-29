"""Offline refusal and replay at the enrolled supervisor boundary."""
import os
from pathlib import Path
import tempfile
import unittest

from demo.capsule import CapsuleFixture
from demo.capsule_source import supervisor_source
from demo.receiver import archive
from host.executor import sha
from host.supervisor import ENTRY, descriptor
from protocol.deploy_protocol import digest


class SupervisorRejection(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.op = CapsuleFixture(Path(temp.name).resolve())
        self.addCleanup(self.op.close)
        self.op.enroll()
        self.baseline = self.op.measure()

    def state(self):
        op = self.op
        return (op.ledger.db.total_changes, op.ledger.checkpoint(op.target), os.readlink(op.root / "current"),
                {p.name: p.lstat().st_ino for p in op.root.iterdir()})

    def reject(self, cap, reason, *, wrong=False):
        packet = self.op.approve(cap)
        if wrong:
            self.op.issuer.sign(cap.intent, wrong=True)
        before = self.state()
        with self.assertRaisesRegex(ValueError, reason):
            self.op.selector.submit(packet)
        self.assertIsNone(self.op.ledger.lookup(packet["requestId"]))
        self.assertEqual(self.state(), before)

    def test_signature_manifest_entrypoint_and_predecessor(self):
        op = self.op
        self.reject(op.build(1), "VERIFIED_AUTHORIZATION_REQUIRED", wrong=True)
        cap = op.build(1)
        cap.intent["manifestDigest"] = "0"*64
        self.reject(cap, "CAPSULE_TARGET_CHANGED")
        cap = op.build(1)
        cap.pins[ENTRY] = "0"*64
        self.reject(cap, "CAPSULE_BINDING_INVALID")
        for field, value in (("entrypoint", "other.py"), ("manifestSha256", "0"*64), ("previousGeneration", 5)):
            with self.subTest(field=field):
                cap = op.build(1)
                cap.descriptor[field] = value
                cap.intent["plan"]["releaseProofSha256"] = digest(cap.descriptor)
                self.reject(cap, "CAPSULE_BINDING_INVALID")
        cap = op.build(1)
        cap.intent["generation"] = 1
        cap.descriptor.update(descriptor(cap.intent, 2))
        cap.intent["plan"]["releaseProofSha256"] = digest(cap.descriptor)
        self.reject(cap, "TARGET_BINDING_CHANGED")
        cap = op.build(1)
        cap.intent["plan"]["expectedActivationSha256"] = "0"*64
        self.reject(cap, "PREDECESSOR_ACTIVATION_CHANGED")
        self.assertEqual(op.measure(), self.baseline)

    def test_changed_transport_and_signed_archive_with_unlisted_file(self):
        op = self.op
        cap = op.build(1)
        op.archives[cap.descriptor["archiveSha256"]] = op.archives[op.fetches[0]]
        self.reject(cap, "CAPSULE_ARCHIVE_CHANGED")
        cap = op.build(1)
        source = supervisor_source(cap.intent["plan"]["version"])
        data = archive({ENTRY: source, "extra.py": source})
        op.archives[sha(data)] = data
        cap.intent["plan"]["transportSha256"] = sha(data)
        cap.descriptor.update(descriptor(cap.intent, 1))
        cap.intent["plan"]["releaseProofSha256"] = digest(cap.descriptor)
        self.reject(cap, "UNEXPECTED_MEMBER")
        self.assertEqual(op.measure(), self.baseline)

    def test_writable_baseline_cannot_authorize_next_tick(self):
        (self.op.root / self.baseline["slotSha256"] / ENTRY).chmod(0o600)
        self.reject(self.op.build(1), "UNTRUSTED_SLOT_FILE")

    def test_lock_and_noop_replays_have_no_effects(self):
        op = self.op
        packet = op.approve(op.build(0, same=True))
        before = self.state()
        with op.lock(), self.assertRaises(BlockingIOError):
            op.selector.submit(packet)
        self.assertEqual(self.state(), before)
        self.assertIsNone(op.ledger.lookup(packet["requestId"]))
        self.assertEqual(op.selector.submit(packet)["disposition"], "first-claim")
        self.assertEqual(op.selector.collect(packet["requestId"])["outcome"], "current-verified")
        self.assertEqual(self.state()[1:], before[1:])
        op.reopen()
        settled = self.state()
        for _ in range(2):
            self.assertEqual(op.selector.submit(packet)["disposition"], "readback-only")
        self.assertEqual(self.state(), settled)
        self.assertEqual(len(op.fetches), 1)
        self.assertEqual(op.measure(), self.baseline)

    def test_known_startup_rejection_restores_only_the_verified_predecessor(self):
        op = self.op
        cap = op.build(1, boot_version=f"{op.series}.0.9")
        packet = op.approve(cap)
        original = op.ledger.checkpoint(op.target)
        result = op.selector.submit(packet)
        self.assertEqual((result["phase"], result["outcome"]), ("blocked", "confirmed-no-continuation"))
        op.reopen()
        self.assertEqual(op.ledger.checkpoint(op.target), original)
        self.assertEqual(op.measure(), self.baseline)
        self.assertEqual(op.selector.submit(packet)["disposition"], "readback-only")
        self.assertEqual(len(op.fetches), 2)
        self.assertFalse((op.home/"site").exists())
        valid = op.approve(op.build(1))
        self.assertEqual(op.selector.submit(valid)["phase"], "installed")
        self.assertEqual(op.selector.collect(valid["requestId"])["phase"], "accepted")

    def test_changed_file_instance_cannot_confirm_startup_even_with_identical_bytes(self):
        op = self.op
        cap = op.build(1)
        packet = op.approve(cap)
        self.assertEqual(op.selector.submit(packet)["phase"], "installed")
        path = op.root / cap.slot / ENTRY
        replacement = op.home / "replacement"
        replacement.write_bytes(path.read_bytes())
        replacement.chmod(0o400)
        replacement.replace(path)
        self.assertEqual(op.selector.collect(packet["requestId"])["phase"], "observe-only")
        with self.assertRaisesRegex(ValueError, "SUPERVISOR_ON_HOLD"):
            op.measure()
        self.assertEqual(op.ledger.checkpoint(op.target)["generation"], 0)

    def test_signed_changes_require_independent_review_and_unchanged_environment(self):
        op = self.op
        cap = op.build(1)
        op.reviewed.remove(cap.pins[ENTRY])
        self.reject(cap, "UNREVIEWED_SUPERVISOR")
        for pin in ("configSha256", "migrationSha256"):
            cap = op.build(1)
            cap.intent["plan"][pin] = digest("unapproved change")
            self.reject(cap, "CAPSULE_CODE_ONLY")
        op.configuration["profile"] = "drifted"
        with self.assertRaisesRegex(ValueError, "CAPSULE_CODE_ONLY"):
            op.measure()

    def test_oversize_member_refused_before_claim(self):
        from host.native_slots import MAX_FILE_BYTES

        op = self.op
        cap = op.build(1)
        source = supervisor_source(cap.intent["plan"]["version"]).ljust(MAX_FILE_BYTES + 1)
        cap.pins[ENTRY] = sha(source.encode())
        op.reviewed.add(cap.pins[ENTRY])
        files = {ENTRY: source}
        data = archive(files)
        op.archives[sha(data)] = data
        cap.intent["artifact"]["digest"]["value"] = digest(files)
        cap.intent["plan"].update(transportSha256=sha(data), reviewSha256=digest(cap.pins))
        cap.descriptor.update(descriptor(cap.intent, 1))
        cap.intent["plan"]["releaseProofSha256"] = digest(cap.descriptor)
        self.reject(cap, "CAPSULE_TOO_LARGE")

    def test_next_tick_requires_original_signature_even_if_slot_matches(self):
        op = self.op
        original = op.approvals[self.baseline["origin"]]
        op.issuer.sign(original.intent, wrong=True)
        op.reopen()
        with self.assertRaisesRegex(ValueError, "VERIFIED_AUTHORIZATION_REQUIRED"):
            op.measure()
        self.assertIsNone(op.selector._loaded)

    def test_unconfirmed_startup_cannot_become_a_terminal_refusal(self):
        from unittest.mock import patch

        op = self.op
        packet = op.approve(op.build(1))
        load = op.selector._load

        def interrupted(*args, **kwargs):
            if kwargs.get("staging"):
                raise TimeoutError
            return load(*args, **kwargs)

        with patch.object(op.selector, "_load", side_effect=interrupted):
            self.assertEqual(op.selector.submit(packet)["phase"], "observe-only")
        self.assertEqual(op.selector.slots.current(), self.baseline["slotSha256"])
        self.assertEqual(op.selector.submit(packet)["disposition"], "readback-only")
        with self.assertRaisesRegex(ValueError, "SUPERVISOR_ON_HOLD"):
            op.measure()

    def test_terminal_collect_uses_only_original_ledger_after_source_loss(self):
        from unittest.mock import Mock

        op = self.op
        accepted = op.approve(op.build(1))
        self.assertEqual(op.selector.submit(accepted)["phase"], "installed")
        self.assertEqual(op.selector.collect(accepted["requestId"])["phase"], "accepted")
        blocked = op.approve(op.build(2, boot_version=f"{op.series}.0.9"))
        self.assertEqual(op.selector.submit(blocked)["phase"], "blocked")
        op.reopen()
        before = self.state()
        fetches = list(op.fetches)
        resolver = Mock(side_effect=KeyError("retained source unavailable"))
        previous_authorize = op.receiver.authorize
        authorize = Mock(side_effect=AssertionError("terminal collect cannot reauthorize"))
        op.selector.resolve = resolver
        op.receiver.authorize = authorize
        for packet, phase in ((accepted, "accepted"), (blocked, "blocked")):
            with self.subTest(phase=phase):
                rid = packet["requestId"]
                original = op.ledger.lookup(rid)
                self.assertEqual(original["phase"], phase)
                self.assertEqual(op.selector.collect(rid), original)
        resolver.assert_not_called()
        authorize.assert_not_called()
        # submit is an externally authenticated request and retains the
        # original Ledger.claim authorization contract even on replay.
        op.receiver.authorize = previous_authorize
        for packet in (accepted, blocked):
            self.assertEqual(op.selector.submit(packet)["disposition"], "readback-only")
        resolver.assert_not_called()
        self.assertEqual(self.state(), before)
        self.assertEqual(op.fetches, fetches)
        self.assertIsNone(op.selector._loaded)

    def test_unresolved_collect_does_not_bypass_original_authorization_or_relaunch(self):
        from unittest.mock import Mock

        op = self.op
        packet = op.approve(op.build(1))
        rid = packet["requestId"]
        self.assertEqual(op.selector.submit(packet)["phase"], "installed")
        op.reopen()
        before = self.state()
        fetches = list(op.fetches)
        resolver = Mock(side_effect=KeyError("retained source unavailable"))
        op.selector.resolve = resolver
        with self.assertRaisesRegex(KeyError, "retained source unavailable"):
            op.selector.collect(rid)
        resolver.assert_called_once_with(rid)
        self.assertEqual(op.selector.submit(packet)["disposition"], "readback-only")
        self.assertEqual(self.state(), before)
        self.assertEqual(op.ledger.lookup(rid)["phase"], "installed")
        self.assertIsNone(op.selector._loaded)
        op.selector.resolve = op.approvals.__getitem__
        original = op.approvals[rid]
        op.issuer.sign(original.intent, wrong=True)
        with self.assertRaisesRegex(ValueError, "VERIFIED_AUTHORIZATION_REQUIRED"):
            op.selector.collect(rid)
        self.assertEqual(self.state(), before)
        op.issuer.sign(original.intent)
        self.assertEqual(op.selector.collect(rid)["phase"], "observe-only")
        self.assertEqual(op.selector.submit(packet)["disposition"], "readback-only")
        self.assertIsNone(op.selector._loaded)
        self.assertEqual(op.fetches, fetches)
