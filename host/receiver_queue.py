"""Relay the original queue's request.json to its existing local consumer.

The service operator supplies the bound repository, full queue ref, existing
private inbox directory and clean Git environment. Never take those from a
request. The non-root relay does not interpret or authorize the request.
"""

import os
import subprocess
import tempfile


def fetch_request(repository, ref, folder, clean):
    """Replace folder/request.json only after reading the bound regular blob."""
    if not isinstance(ref, str) or not ref.startswith('refs/heads/'):
        raise ValueError('expected a bound branch ref')
    with tempfile.TemporaryDirectory() as work:
        def git(*args):
            return subprocess.run(['/usr/bin/git', '-C', work, *args], env=clean, capture_output=True,
                                  check=True, timeout=25).stdout
        git('init', '-q')
        git('check-ref-format', ref)  # This parameter is one branch, not a fetch refspec.
        git('fetch', '--quiet', '--no-tags', '--depth=1', '--', repository, ref)
        obj = 'FETCH_HEAD:request.json'
        if not git('ls-tree', 'FETCH_HEAD', 'request.json').startswith(b'100644 blob '):
            raise ValueError()
        if not 0 < int(git('cat-file', '-s', obj)) <= 65536:
            raise ValueError()
        data = git('cat-file', 'blob', obj)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, folder / 'request.json')
