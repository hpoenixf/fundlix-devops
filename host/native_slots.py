"""Non-root, inactive receiver-module slots. Import under the native receiver lock.

This is a file-selection primitive, not an authority, service runner, package
installer, or acceptance receipt. All policy arguments come from installation.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

MAX_FILE_BYTES = 24576


def require(ok, code):
    if not ok:
        raise ValueError(code)


def _digest(value):
    return type(value) is str and re.fullmatch('[a-f0-9]{64}', value) is not None


def _sync(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class NativeSlots:
    """Use a dedicated private root; the existing caller serializes every writer."""

    def __init__(self, root, names, inspect_files, verify_idle, *, immutable=False):
        self.root = Path(root)
        self.uid = os.geteuid()
        require(self.uid != 0, 'NONROOT_REQUIRED')
        require(type(immutable) is bool, 'INVALID_SLOT_PROFILE')
        self.immutable = immutable
        require(self.root.is_absolute() and self.root.resolve() == self.root, 'INVALID_SLOT_ROOT')
        self._directory(self.root)
        require(type(names) in (tuple, list) and 1 <= len(names) <= 24 and
                all(type(n) is str and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,95}', n) for n in names)
                and len(set(names)) == len(names), 'INVALID_SLOT_PROFILE')
        require(callable(inspect_files) and callable(verify_idle), 'LOCAL_CHECKS_REQUIRED')
        self.names = tuple(names)
        self.inspect_files, self.verify_idle = inspect_files, verify_idle

    def _directory(self, path):
        st = path.lstat()
        require(stat.S_ISDIR(st.st_mode) and st.st_uid == self.uid and not st.st_mode & 0o077,
                'UNTRUSTED_DIRECTORY')
        if self.immutable:
            require(stat.S_IMODE(st.st_mode) == 0o700 and path.resolve() == path, 'UNTRUSTED_DIRECTORY')

    def _identity(self, files):
        require(type(files) is dict and set(files) == set(self.names), 'UNEXPECTED_FILES')
        for text in files.values():
            require(type(text) is str and 0 < len(text.encode('utf-8')) <= MAX_FILE_BYTES, 'INVALID_SIZE')
        # Same UTF-8 / ASCII-escaped, sorted compact JSON wire identity as the native receiver.
        return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest()

    def read_files(self, digest):
        require(_digest(digest), 'BAD_SLOT')
        if self.immutable:
            self._directory(self.root)
        folder = self.root / digest
        self._directory(folder)
        require({p.name for p in folder.iterdir()} == set(self.names), 'UNEXPECTED_FILES')
        files = {}
        for name in self.names:
            path = folder / name
            if self.immutable:
                require(stat.S_ISREG(path.lstat().st_mode), 'UNTRUSTED_SLOT_FILE')
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
            with os.fdopen(fd, 'rb') as f:
                st = os.fstat(f.fileno())
                require(stat.S_ISREG(st.st_mode) and st.st_uid == self.uid and not st.st_mode & 0o022
                        and 0 < st.st_size <= MAX_FILE_BYTES, 'UNTRUSTED_SLOT_FILE')
                if self.immutable:
                    require(stat.S_IMODE(st.st_mode) == 0o400 and st.st_nlink == 1, 'UNTRUSTED_SLOT_FILE')
                raw = f.read(MAX_FILE_BYTES + 1)
                require(len(raw) == st.st_size, 'SLOT_CORRUPT')
                files[name] = raw.decode('utf-8')
        require(self._identity(files) == digest, 'SLOT_CORRUPT')
        require(self.inspect_files(files) is None, 'INCOMPATIBLE_INTERFACE')
        return files

    def read_slot(self, digest):
        self.read_files(digest)
        return digest

    def install(self, files, target):
        """Install to an inactive sibling; never touches the current selector."""
        require(_digest(target) and self._identity(files) == target, 'BUNDLE_MISMATCH')
        require(self.inspect_files(dict(files)) is None, 'INCOMPATIBLE_INTERFACE')
        if self.immutable:
            self._directory(self.root)
        if not os.path.lexists(self.root / target):
            with tempfile.TemporaryDirectory(dir=self.root) as temp:
                folder = Path(temp)
                for name in self.names:
                    with (folder / name).open('xb') as out:
                        os.fchmod(out.fileno(), 0o400 if self.immutable else 0o600)
                        out.write(files[name].encode('utf-8'))
                        out.flush()
                        os.fsync(out.fileno())
                _sync(folder)
                os.rename(folder, self.root / target)
                _sync(self.root)
        return self.read_slot(target)

    def _select(self, digest):
        with tempfile.TemporaryDirectory(dir=self.root) as temp:
            link = Path(temp) / 'next'
            link.symlink_to(digest)
            os.replace(link, self.root / 'current')
            _sync(self.root)

    def current(self):
        return self.read_slot(os.readlink(self.root / 'current'))

    def switch(self, operation, *, expected_current, previous, target=None, files=None):
        """Use ledger-owned predecessor/current and the already authenticated request.

        The installed checks must raise on refusal; verify_idle rechecks the
        actual authorized target. No restart, shell, database or claim here.
        """
        require(operation in ('check', 'upgrade', 'rollback') and
                (previous is None or _digest(previous)) and _digest(expected_current), 'INVALID_REQUEST')
        require((operation == 'upgrade' and _digest(target) and type(files) is dict)
                or (operation != 'upgrade' and target is None and files is None), 'INVALID_REQUEST')
        before = self.current()
        require(before == expected_current, 'SELECTION_DRIFT')
        require(self.verify_idle() is None, 'UNIT_NOT_IDLE')
        result = dict(unit='inactive', before=before, current=before, previous=previous)
        if operation == 'check':
            if previous:
                self.read_slot(previous)
            return dict(result, result='checked')
        if operation == 'upgrade':
            target = self.install(files, target)
            if target == before:
                return dict(result, result='unchanged')
            result.update(result='upgraded', previous=before)
        else:
            require(previous and previous != before, 'NO_ROLLBACK')
            target = self.read_slot(previous)
            result.update(result='restored', previous=None, rollbackFromSlot=target)
        self._commit_selection(before, target)
        return dict(result, current=target)

    def select_installed(self, expected_current, target, *, reauthorize):
        """Claimant already verified deployment or rollback and recorded install."""
        require(self.current() == expected_current and target != expected_current, 'SELECTION_DRIFT')
        require(callable(reauthorize), 'LOCAL_CHECKS_REQUIRED')
        self._commit_selection(expected_current, target, reauthorize=reauthorize)

    def _commit_selection(self, before, target, *, reauthorize=None):
        require(self.verify_idle() is None, 'UNIT_NOT_IDLE')
        self.read_slot(target)
        if reauthorize is not None:
            require(reauthorize() is None, 'AUTHORIZATION_CHANGED')
        try:
            self._select(target)
            require(self.current() == target, 'READBACK_FAILED')
            require(self.verify_idle() is None, 'UNIT_NOT_IDLE')
            if reauthorize is not None:
                # Still idle. Restore selection on refusal before any handoff.
                require(reauthorize() is None, 'AUTHORIZATION_CHANGED')
        except Exception:
            try:
                self.read_slot(before)
                self._select(before)
                require(self.current() == before, 'READBACK_FAILED')
                require(self.verify_idle() is None, 'UNIT_NOT_IDLE')
            except Exception:
                raise ValueError('RESTORE_UNCONFIRMED') from None
            raise ValueError('PREVIOUS_SLOT_RESTORED') from None
