"""Pure, bounded in-memory artifact projection. No cloud or dependency install."""
import gzip
import hashlib
import io
import tarfile
import unittest
from unittest.mock import patch
import native_archive as m


def packed(*entries, mode=0o644, pax=None):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w:gz') as archive:
        for name, data, kind in entries:
            item = tarfile.TarInfo(name)
            item.mode = mode
            item.pax_headers = pax or {}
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


class ExactCodeArchive(unittest.TestCase):
    main = ('worker.py', b'value = 1\n', tarfile.REGTYPE)
    helper = ('helper.py', b'value = 2\n', tarfile.REGTYPE)

    def setUp(self):
        self.pins = {name: hashlib.sha256(data).hexdigest() for name, data, _ in (self.main, self.helper)}

    def project(self, raw):
        return m.project_members(raw, self.pins, exact=True)

    def test_flat_complete_manifest_only(self):
        expected = {name: data for name, data, _ in (self.main, self.helper)}
        self.assertEqual(self.project(packed(self.main, self.helper)), expected)
        for name in ('nested/worker.py', '../worker.py', '/worker.py', 'rules.json', 'worker.pyc', '.hidden.py'):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, 'INVALID_MEMBER_PINS'):
                m.project_members(b'not opened', {name: self.pins['worker.py']}, exact=True)
        for extra in (('extra.py', b'pass', tarfile.REGTYPE), ('path', b'', tarfile.DIRTYPE),
                      ('link', b'', tarfile.SYMTYPE), ('../escape', b'', tarfile.LNKTYPE)):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, 'UNEXPECTED_MEMBER'):
                self.project(packed(self.main, self.helper, extra))
        with self.assertRaisesRegex(ValueError, 'MEMBER_MISSING'):
            self.project(packed(self.main))
        with self.assertRaisesRegex(ValueError, 'INVALID_MEMBER'):
            self.project(packed(self.main, self.helper, self.main))

    def test_permissions_links_and_extended_headers(self):
        for mode in (0o664, 0o646, 0o755, 0o4644, 0o2644, 0o1644):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, 'INVALID_MEMBER'):
                self.project(packed(self.main, self.helper, mode=mode))
        for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE, tarfile.FIFOTYPE, tarfile.CHRTYPE):
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, 'INVALID_MEMBER'):
                self.project(packed(self.main, ('helper.py', b'', kind)))
        with self.assertRaisesRegex(ValueError, 'INVALID_MEMBER'):
            self.project(packed(self.main, self.helper, pax={'comment': 'extra'}))

    def test_unreviewed_data_cannot_hide_after_a_complete_archive(self):
        raw = packed(self.main, self.helper)
        plain = gzip.decompress(raw)
        for invalid in (b'not gzip', raw[:-1], raw + gzip.compress(b'')):
            with self.assertRaisesRegex(ValueError, 'INVALID_ARCHIVE_STREAM'):
                self.project(invalid)
        with self.assertRaisesRegex(ValueError, 'INVALID_ARCHIVE_PADDING'):
            self.project(gzip.compress(plain + plain))
        end = tarfile.BLOCKSIZE + len(self.main[1])
        with self.assertRaisesRegex(ValueError, 'INVALID_ARCHIVE_PADDING'):
            self.project(gzip.compress(plain[:end] + b'x' + plain[end + 1:]))
