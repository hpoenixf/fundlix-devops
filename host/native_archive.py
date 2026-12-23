"""Return only pinned regular members of a previously approved gzip tar. No file writes or execution."""
import gzip
import hashlib
import io
import re
import tarfile

MAX_COMPRESSED = 8 * 1024 * 1024
MAX_EXPANDED = 32 * 1024 * 1024
MAX_MEMBER = 2 * 1024 * 1024
MAX_ENTRIES = 4096
MAX_PINS = 64


def require(condition, code):
    if not condition:
        raise ValueError(code)


def project_members(archive, pins):
    """pins maps exact archive member names to independently obtained lowercase SHA-256 values."""
    require(type(pins) is dict and 0 < len(pins) <= MAX_PINS, 'INVALID_MEMBER_PINS')
    for name, digest in pins.items():
        require(isinstance(name, str) and 0 < len(name) <= 256
                and all(re.fullmatch(r'[A-Za-z0-9_@-][A-Za-z0-9_.@-]*', part) for part in name.split('/'))
                and isinstance(digest, str) and re.fullmatch(r'[0-9a-f]{64}', digest),
                'INVALID_MEMBER_PINS')
    require(isinstance(archive, bytes) and 0 < len(archive) <= MAX_COMPRESSED, 'ARCHIVE_BYTES')
    with gzip.GzipFile(fileobj=io.BytesIO(archive)) as z:
        plain = z.read(MAX_EXPANDED + 1)
    require(0 < len(plain) <= MAX_EXPANDED, 'ARCHIVE_SIZE')
    files = {}
    with tarfile.open(fileobj=io.BytesIO(plain), mode='r:') as tar:
        for i, member in enumerate(tar):
            require(i < MAX_ENTRIES, 'ARCHIVE_ENTRIES')
            if member.name not in pins:
                continue
            require(member.name not in files and member.type in (tarfile.REGTYPE, tarfile.AREGTYPE)
                    and not member.issparse() and 0 < member.size <= MAX_MEMBER, 'INVALID_MEMBER')
            value = tar.extractfile(member).read(MAX_MEMBER + 1)
            require(len(value) == member.size and hashlib.sha256(value).hexdigest() == pins[member.name],
                    'MEMBER_DIGEST_MISMATCH')
            files[member.name] = value
    require(files.keys() == pins.keys(), 'MEMBER_MISSING')
    return files
