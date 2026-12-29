"""Real unprivileged directory/selector operations; no deployment or service."""
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import Mock, patch

from native_slots import NativeSlots


def pin(material):
    return hashlib.sha256(json.dumps(material, separators=(',', ':'), sort_keys=True).encode('utf-8')).hexdigest()


class NativeSlotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.names = ('rules.json', 'readme.txt')
        self.one = {self.names[0]: '{"schema":1}', self.names[1]: '第一版\n'}
        self.two = {self.names[0]: '{"schema":1}', self.names[1]: 'second\n'}
        self.a, self.b = map(pin, (self.one, self.two))
        self.probes = []
        self.fail_on = set()

        def idle():
            self.probes.append(os.readlink(self.root / 'current'))
            if len(self.probes) in self.fail_on:
                raise ValueError('UNIT_NOT_IDLE')

        def inspect(files):
            if json.loads(files['rules.json']) != {"schema": 1}:
                raise ValueError('INCOMPATIBLE_INTERFACE')

        self.slots = NativeSlots(self.root, self.names, inspect, idle)
        self.slots.install(self.one, self.a)
        # The library does not bootstrap a previously accepted selection.
        (self.root / 'current').symlink_to(self.a)

    def upgrade(self, **changes):
        options = dict(expected_current=self.a, previous=None, target=self.b, files=self.two)
        return self.slots.switch('upgrade', **dict(options, **changes))

    def test_real_inactive_install_upgrade_check_rollback(self):
        self.assertNotEqual(os.geteuid(), 0)
        self.assertEqual(self.slots.install(self.two, self.b), self.b)
        self.assertEqual(self.slots.current(), self.a)
        self.assertEqual(self.probes, [])
        result = self.upgrade()
        self.assertEqual(result, dict(result='upgraded', unit='inactive', before=self.a, current=self.b, previous=self.a))
        self.assertEqual(self.probes, [self.a, self.a, self.b])
        self.assertEqual((self.root / 'current' / 'readme.txt').read_text(), 'second\n')
        self.assertEqual(self.slots.switch('check', expected_current=self.b, previous=self.a)['result'], 'checked')
        rollback = self.slots.switch('rollback', expected_current=self.b, previous=self.a)
        self.assertEqual(rollback, dict(result='restored', unit='inactive', before=self.b, current=self.a,
                                        previous=None, rollbackFromSlot=self.a))
        self.assertEqual((self.root / 'current' / 'readme.txt').read_text(), '第一版\n')

    def test_noop_does_not_change_selector_and_drift_refuses(self):
        before = (self.root / 'current').lstat()
        self.assertEqual(self.upgrade(target=self.a, files=self.one)['result'], 'unchanged')
        self.assertEqual((self.root / 'current').lstat().st_ino, before.st_ino)
        with self.assertRaisesRegex(ValueError, 'SELECTION_DRIFT'):
            self.upgrade(expected_current=self.b)
        with self.assertRaisesRegex(ValueError, 'NO_ROLLBACK'):
            self.slots.switch('rollback', expected_current=self.a, previous=None)
        self.assertFalse((self.root / self.b).exists())

    def test_contract_validation_before_install_and_existing_bytes_reread(self):
        bad = dict(self.two, **{'rules.json': '{"schema":2}'})
        with self.assertRaisesRegex(ValueError, 'INCOMPATIBLE_INTERFACE'):
            self.upgrade(target=pin(bad), files=bad)
        self.assertFalse((self.root / pin(bad)).exists())
        with self.assertRaisesRegex(ValueError, 'BUNDLE_MISMATCH'):
            self.upgrade(files=self.one)
        with self.assertRaisesRegex(ValueError, 'UNEXPECTED_FILES'):
            self.upgrade(files=dict(self.two, extra='not in local profile'))
        self.slots.install(self.two, self.b)
        (self.root / self.b / 'readme.txt').write_text('different')
        with self.assertRaisesRegex(ValueError, 'SLOT_CORRUPT'):
            self.upgrade()
        self.assertEqual(self.slots.current(), self.a)

    def test_nonroot_private_root_and_no_archive_supplied_policy(self):
        with patch('native_slots.os.geteuid', return_value=0):
            with self.assertRaisesRegex(ValueError, 'NONROOT_REQUIRED'):
                NativeSlots(self.root, self.names, Mock(), Mock())
        self.root.chmod(0o755)
        try:
            with self.assertRaisesRegex(ValueError, 'UNTRUSTED_DIRECTORY'):
                NativeSlots(self.root, self.names, Mock(), Mock())
        finally:
            self.root.chmod(0o700)
        with self.assertRaisesRegex(ValueError, 'LOCAL_CHECKS_REQUIRED'):
            NativeSlots(self.root, self.names, None, Mock())
        with self.assertRaisesRegex(ValueError, 'INVALID_REQUEST'):
            self.slots.switch('rollback', expected_current=self.a, previous=self.a, target=self.b)
        self.assertEqual(self.probes, [])

    def test_false_callback_is_not_considered_success(self):
        with patch.object(self.slots, 'inspect_files', return_value=False):
            with self.assertRaisesRegex(ValueError, 'INCOMPATIBLE_INTERFACE'):
                self.upgrade()
        with patch.object(self.slots, 'verify_idle', return_value=False):
            with self.assertRaisesRegex(ValueError, 'UNIT_NOT_IDLE'):
                self.upgrade()
        self.assertFalse((self.root / self.b).exists())

    def test_idle_refusal_before_selection_keeps_previous(self):
        self.fail_on.add(2)
        with self.assertRaisesRegex(ValueError, 'UNIT_NOT_IDLE'):
            self.upgrade()
        self.assertEqual(self.slots.current(), self.a)
        self.assertTrue((self.root / self.b).is_dir())

    def test_failed_post_select_is_restored_and_reread(self):
        self.fail_on.add(3)
        with self.assertRaisesRegex(ValueError, 'PREVIOUS_SLOT_RESTORED'):
            self.upgrade()
        self.assertEqual(self.probes, [self.a, self.a, self.b, self.a])
        self.assertEqual(self.slots.current(), self.a)

    def test_unverified_restoration_stays_uncertain(self):
        self.fail_on.update((3, 4))
        with self.assertRaisesRegex(ValueError, 'RESTORE_UNCONFIRMED'):
            self.upgrade()
        # Link state alone must not turn uncertain unit readback into success.
        self.assertEqual(self.probes, [self.a, self.a, self.b, self.a])

    def test_rollback_rechecks_prior_bytes_before_select(self):
        self.upgrade()
        (self.root / self.a / 'readme.txt').write_text('changed previous')
        with self.assertRaisesRegex(ValueError, 'SLOT_CORRUPT'):
            self.slots.switch('rollback', expected_current=self.b, previous=self.a)
        self.assertEqual(self.slots.current(), self.b)


class ImmutableSlotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.files = {'worker.py': 'value = 1\n'}
        self.digest = pin(self.files)
        self.slots = NativeSlots(self.root, tuple(self.files), lambda _: None, lambda: None, immutable=True)
        self.slots.install(self.files, self.digest)
        self.slot = self.root / self.digest
        self.code = self.slot / 'worker.py'
        (self.root / 'current').symlink_to(self.digest)

    def test_read_only_files_and_private_directories_rechecked(self):
        self.assertEqual(self.slots.current(), self.digest)
        self.assertEqual(stat.S_IMODE(self.code.stat().st_mode), 0o400)
        self.assertEqual(stat.S_IMODE(self.slot.stat().st_mode), 0o700)
        with self.assertRaises(PermissionError):
            self.code.write_text('changed')
        for folder in (self.root, self.slot):
            folder.chmod(0o750)
            with self.assertRaisesRegex(ValueError, 'UNTRUSTED_DIRECTORY'):
                self.slots.current()
            folder.chmod(0o700)
        for mode in (0o600, 0o420, 0o402, 0o444, 0o500, 0o4400):
            self.code.chmod(mode)
            # Some filesystems silently strip setuid on non-executable files.
            # Exercise a real special bit there, leaving the Linux check intact.
            if mode == 0o4400 and stat.S_IMODE(self.code.stat().st_mode) == 0o400:
                self.code.chmod(0o1400)
                self.assertEqual(stat.S_IMODE(self.code.stat().st_mode), 0o1400)
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, 'UNTRUSTED_SLOT_FILE'):
                self.slots.install(self.files, self.digest)
        self.code.chmod(0o400)
        self.assertEqual(self.slots.current(), self.digest)

    def test_links_or_nonregular_files_cannot_stand_in_for_reviewed_bytes(self):
        alias = self.root / 'alias'
        alias.hardlink_to(self.code)
        with self.assertRaisesRegex(ValueError, 'UNTRUSTED_SLOT_FILE'):
            self.slots.current()
        self.code.unlink()
        self.code.symlink_to(alias)
        with self.assertRaisesRegex(ValueError, 'UNTRUSTED_SLOT_FILE'):
            self.slots.current()
        self.code.unlink()
        os.mkfifo(self.code, 0o400)
        with self.assertRaisesRegex(ValueError, 'UNTRUSTED_SLOT_FILE'):
            self.slots.current()

    def test_modified_inactive_slot_cannot_be_selected(self):
        replacement = {'worker.py': 'value = 2\n'}
        after = self.slots.install(replacement, pin(replacement))
        path = self.root / after / 'worker.py'
        path.chmod(0o600)
        path.write_text('changed')
        path.chmod(0o400)
        with self.assertRaisesRegex(ValueError, 'SLOT_CORRUPT'):
            self.slots.select_installed(self.digest, after, reauthorize=lambda: None)
        self.assertEqual(self.slots.current(), self.digest)
