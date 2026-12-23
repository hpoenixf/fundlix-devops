import base64
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

from receiver_queue import fetch_request
from receipt import send_receipt


class BoundQueue(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / 'repo'
        self.inbox = self.root / 'inbox'
        self.repo.mkdir()
        self.inbox.mkdir(mode=0o700)
        self.env = dict(PATH=os.defpath, HOME=str(self.root), GIT_CONFIG_NOSYSTEM='1',
                        GIT_ALLOW_PROTOCOL='file', GIT_TERMINAL_PROMPT='0')
        self.ref = 'refs/heads/queue/blue'
        self.git('init', '-q', '-b', 'queue/blue')
        self.file = self.repo / 'request.json'
        self.result = self.inbox / 'request.json'

    def git(self, *args):
        subprocess.run(['/usr/bin/git', '-c', 'user.name=Fixture',
                        '-c', 'user.email=fixture@example.invalid', '-C', str(self.repo),
                        *args], env=self.env, check=True, capture_output=True)

    def commit(self):
        self.git('add', '--', 'request.json')
        self.git('commit', '-qm', 'local queue fixture')

    def fetch(self):
        fetch_request(self.repo.as_uri(), self.ref, self.inbox, self.env)

    def test_original_bytes_and_private_mode_from_exact_branch(self):
        data = b'{"state":"fixture"}\n'
        self.file.write_bytes(data)
        self.commit()
        self.git('switch', '-qc', 'queue/other')
        self.file.write_bytes(b'other branch')
        self.commit()
        self.result.write_bytes(b'prior')
        self.fetch()
        self.assertEqual(self.result.read_bytes(), data)
        self.assertEqual(self.result.stat().st_mode & 0o777, 0o600)
        # Fetch is repeatable delivery, not a deduplicating claim or a deploy.
        self.fetch()
        self.assertEqual(self.result.read_bytes(), data)

    def test_non_regular_and_out_of_range_leave_prior_inbox_intact(self):
        self.result.write_bytes(b'prior')
        for kind in ('empty', 'oversize', 'executable', 'symlink'):
            with self.subTest(kind=kind):
                self.file.unlink(missing_ok=True)
                if kind == 'symlink':
                    self.file.symlink_to('somewhere')
                else:
                    self.file.write_bytes({'empty': b'', 'oversize': b'x' * 65537,
                                           'executable': b'x'}[kind])
                    self.file.chmod(0o755 if kind == 'executable' else 0o600)
                self.commit()
                with self.assertRaises(ValueError):
                    self.fetch()
                self.assertEqual(self.result.read_bytes(), b'prior')

    def test_refspec_is_not_a_bound_branch(self):
        self.file.write_bytes(b'fixture')
        self.commit()
        self.result.write_bytes(b'prior')
        for ref in ('refs/heads/queue/*', 'refs/heads/queue/blue:refs/heads/new'):
            with self.subTest(ref=ref):
                self.ref = ref
                with self.assertRaises(subprocess.CalledProcessError):
                    self.fetch()
                self.assertEqual(self.result.read_bytes(), b'prior')

    def test_missing_branch_cannot_displace_inbox(self):
        self.file.write_bytes(b'fixture')
        self.commit()
        self.result.write_bytes(b'prior')
        self.ref = 'refs/heads/queue/missing'
        with self.assertRaises(subprocess.CalledProcessError):
            self.fetch()
        self.assertEqual(self.result.read_bytes(), b'prior')

    def test_queued_original_and_offline_tool_result_reach_the_same_issue(self):
        # Local, operator-authored fixture. No GitHub identity, target permission or live deploy.
        package = self.root / 'package'
        package.mkdir()
        name, version = 'example-offline-tool', '1.0.0'
        (package / 'package.json').write_text(json.dumps({'name': name, 'version': version,
                                                         'bin': {name: 'tool.mjs'}}))
        (package / 'tool.mjs').write_text('console.log(JSON.stringify({checks: 1}))')
        archive = self.root / 'tool.tgz'
        with tarfile.open(archive, 'w:gz') as bundle:
            bundle.add(package, arcname='package')
        data = archive.read_bytes()
        expected = hashlib.sha256(data).hexdigest()
        meta = {'name': name, 'version': version, 'dist': {'integrity': 'sha512-' +
                base64.b64encode(hashlib.sha512(data).digest()).decode()}}
        plan = {'schema': 'npm-tool-check@1', 'name': name, 'version': version,
                'bin': name, 'args': ['smoke'], 'expect': {'checks': 1}}
        for key, value in [('metadata', meta), ('plan', plan)]:
            (self.root / key).write_text(json.dumps(value))
        self.file.write_text(json.dumps({'issue': 17, 'digest': expected}))
        self.commit()
        self.fetch()
        row = json.loads(self.result.read_bytes())
        self.assertEqual(row, {'issue': 17, 'digest': expected})
        # The archive, profile, digest and notifier belong to the existing trusted caller, not Issue text.
        tool = Path(__file__).resolve().parents[1] / 'artifacts/adapters/npm-tool/check.mjs'
        out = subprocess.run(['node', str(tool), str(self.root/'plan'), str(self.root/'metadata'),
                              str(archive), expected, str(self.root/'new-slot')], check=True,
                             capture_output=True, text=True, timeout=40)
        proof = json.loads(out.stdout)
        self.assertEqual((proof['status'], proof['digest']['value'], proof['checkCount']),
                         ('qualified-in-isolated-slot', row['digest'], 1))
        issue = {'number': row['issue'], 'comments': 0}
        marker = '<!-- local-qualification-17 -->'
        body = marker + '\n' + proof['status'] + ' ' + expected
        comments = []
        def api(n, suffix, message=None):
            self.assertEqual(n, 17)
            if message is None:
                self.assertEqual(suffix, '/comments?per_page=100')
                return list(comments)
            self.assertEqual(suffix, '/comments')
            comments.append({'user': {'id': 31}, 'body': message})
            issue['comments'] = len(comments)
            return comments[-1]
        self.assertEqual(send_receipt(issue, marker, body, 31, api), 'sent')
        self.assertEqual(send_receipt(issue, marker, body, 31, api), 'already_sent')
        self.assertEqual(len(comments), 1)
