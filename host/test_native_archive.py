"""Pure, bounded in-memory artifact projection. No cloud or dependency install."""
import hashlib
import io
import tarfile
import unittest
from unittest.mock import patch
import native_archive as m


def packed(*entries):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w:gz') as archive:
        for name, data, kind in entries:
            item = tarfile.TarInfo(name)
            item.type, item.size = kind, len(data)
            archive.addfile(item, io.BytesIO(data))
    return out.getvalue()


class Project(unittest.TestCase):
    one = ('package/src/main.mjs', b'export default 1;', tarfile.REGTYPE)
    two = ('package/license.txt', b'example', tarfile.REGTYPE)

    def setUp(self):
        self.digest = hashlib.sha256(self.one[1]).hexdigest()
        self.pins = {self.one[0]: self.digest}

    def test_exact_subset(self):
        self.assertEqual(m.project_members(packed(self.two, self.one), self.pins), {self.one[0]: self.one[1]})

    def test_missing_repeated_nonregular_changed(self):
        for entries, error in [([self.two], 'MEMBER_MISSING'), ([self.one, self.one], 'INVALID_MEMBER'),
                               ([(self.one[0], b'', tarfile.SYMTYPE)], 'INVALID_MEMBER'),
                               ([(self.one[0], b'second version', tarfile.REGTYPE)], 'MEMBER_DIGEST_MISMATCH')]:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                m.project_members(packed(*entries), self.pins)

    def test_only_explicit_canonical_pins(self):
        for bad in [{}, {'../outside': self.digest}, {'/abs': self.digest}, {'a//b': self.digest},
                    {'a': 'not a digest'}, {str(i): self.digest for i in range(m.MAX_PINS + 1)}]:
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, 'INVALID_MEMBER_PINS'):
                m.project_members(b'not opened', bad)

    def test_limits_apply_to_entire_input(self):
        for name, n, error in [('MAX_COMPRESSED', 1, 'ARCHIVE_BYTES'), ('MAX_EXPANDED', 100, 'ARCHIVE_SIZE'),
                               ('MAX_ENTRIES', 1, 'ARCHIVE_ENTRIES'), ('MAX_MEMBER', 1, 'INVALID_MEMBER')]:
            with self.subTest(name=name), patch.object(m, name, n), self.assertRaisesRegex(ValueError, error):
                m.project_members(packed(self.two, self.one), self.pins)
