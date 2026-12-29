"""Return only pinned regular members of a previously approved gzip tar. No file writes or execution."""
import gzip
import hashlib
import io
import re
import tarfile
import zlib

MAX_COMPRESSED = 8 * 1024 * 1024
MAX_EXPANDED = 32 * 1024 * 1024
MAX_MEMBER = 2 * 1024 * 1024
MAX_ENTRIES = 4096
MAX_PINS = 64


def require(condition, code):
    if not condition:
        raise ValueError(code)


def project_members(archive, pins, *, exact=False):
    """Project reviewed SHA-256 pins. Exact mode accepts only a flat Python code archive."""
    require(type(exact) is bool, 'INVALID_ARCHIVE_PROFILE')
    require(type(pins) is dict and 0 < len(pins) <= MAX_PINS, 'INVALID_MEMBER_PINS')
    for name, digest in pins.items():
        require(isinstance(name, str) and 0 < len(name) <= 256
                and all(re.fullmatch(r'[A-Za-z0-9_@-][A-Za-z0-9_.@-]*', part) for part in name.split('/'))
                and (not exact or re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,92}\.py', name))
                and isinstance(digest, str) and re.fullmatch(r'[0-9a-f]{64}', digest),
                'INVALID_MEMBER_PINS')
    require(isinstance(archive, bytes) and 0 < len(archive) <= MAX_COMPRESSED, 'ARCHIVE_BYTES')
    if exact:
        # gzip.GzipFile silently concatenates streams. Require a single complete one.
        stream = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            plain = stream.decompress(archive, MAX_EXPANDED + 1)
        except zlib.error:
            raise ValueError('INVALID_ARCHIVE_STREAM') from None
    else:
        with gzip.GzipFile(fileobj=io.BytesIO(archive)) as z:
            plain = z.read(MAX_EXPANDED + 1)
    require(0 < len(plain) <= MAX_EXPANDED, 'ARCHIVE_SIZE')
    if exact:
        require(stream.eof and not stream.unused_data, 'INVALID_ARCHIVE_STREAM')
    files = {}
    offset = 0
    with tarfile.open(fileobj=io.BytesIO(plain), mode='r:') as tar:
        for i, member in enumerate(tar):
            require(i < MAX_ENTRIES, 'ARCHIVE_ENTRIES')
            if member.name not in pins:
                require(not exact, 'UNEXPECTED_MEMBER')
                continue
            require(member.name not in files and member.type in (tarfile.REGTYPE, tarfile.AREGTYPE)
                    and not member.issparse() and 0 < member.size <= MAX_MEMBER, 'INVALID_MEMBER')
            if exact:
                # tarfile can hide extension records and trailing members after end-of-archive.
                require(member.offset_data == offset + tarfile.BLOCKSIZE and not member.pax_headers
                        and not member.linkname and member.mode & 0o400 and not member.mode & ~0o644,
                        'INVALID_MEMBER')
                end = member.offset_data + member.size
                offset = end + (-end % tarfile.BLOCKSIZE)
                require(not any(plain[end:offset]), 'INVALID_ARCHIVE_PADDING')
            value = tar.extractfile(member).read(MAX_MEMBER + 1)
            require(len(value) == member.size and hashlib.sha256(value).hexdigest() == pins[member.name],
                    'MEMBER_DIGEST_MISMATCH')
            files[member.name] = value
    require(files.keys() == pins.keys(), 'MEMBER_MISSING')
    if exact:
        require(len(plain) % tarfile.BLOCKSIZE == 0 and len(plain) - offset >= 2 * tarfile.BLOCKSIZE
                and not any(memoryview(plain)[offset:]), 'INVALID_ARCHIVE_PADDING')
    return files
