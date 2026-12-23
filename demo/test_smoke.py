import gzip
import hashlib
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import json

from smoke import Fault, PROTOCOL_PIN, VERIFIER_PIN, exact_source, make_release, verify, LocalFixture, package_bytes, read_descriptor_package


HERE = Path(__file__).resolve().parent
VERIFIER = HERE.parent / 'artifacts' / 'artifact.mjs'
PROTOCOL = HERE.parent / 'protocol' / 'deploy_protocol.py'


class SmokeTests(unittest.TestCase):
    def setUp(self):
        owned = tempfile.TemporaryDirectory(prefix='synthetic-test-', dir=HERE)
        self.addCleanup(owned.cleanup)
        self.home = Path(owned.name)

    def node_verifier(self):
        exact_source(VERIFIER, self.home / 'artifact.mjs', VERIFIER_PIN)
        shutil.copyfile(HERE / 'verify-driver.mjs', self.home / 'verify-driver.mjs')
        node = shutil.which('node')
        self.assertIsNotNone(node)
        return node

    def test_real_one_command_first_deploy_and_rollback(self):
        args = [sys.executable, '-I','-B',str(HERE / 'smoke.py')]
        before = set(HERE.glob('synthetic-run-*'))
        run = subprocess.run(args, cwd=self.home, capture_output=True, timeout=10, check=False)
        self.assertEqual(run.returncode, 0, run.stderr)
        result = json.loads(run.stdout)
        self.assertEqual(result['status'], 'passed')
        self.assertEqual(result['preflightSources'], ['github:sha256','npm:sha512'])
        self.assertEqual(result['deployedTotals'], [13,28,13])
        self.assertEqual(result['observedPhases'], ['installed','switched','accepted'] * 2)
        self.assertEqual(result['workerStarts'], result['workerStops'])
        self.assertEqual(result['workerStarts'], 3)
        self.assertEqual(result['duplicatesRedispatched'], 0)
        self.assertFalse(result['productionQualification'])
        self.assertEqual(set(HERE.glob('synthetic-run-*')), before)

    def test_public_checkout_cold_copy_has_the_same_one_command(self):
        demo = self.home / 'demo'
        (demo / 'examples').mkdir(parents=True)
        (self.home / 'protocol').mkdir()
        (self.home / 'artifacts').mkdir()
        for name in ('smoke.py','fixture-worker.py','verify-driver.mjs','examples/synthetic.json'):
            shutil.copyfile(HERE / name, demo / name)
        shutil.copyfile(PROTOCOL, self.home / 'protocol/deploy_protocol.py')
        shutil.copyfile(VERIFIER, self.home / 'artifacts/artifact.mjs')
        result = subprocess.run([sys.executable,'-I','-B',str(demo / 'smoke.py')], cwd=self.home,
                                capture_output=True, timeout=10, check=False)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout)['deployedTotals'], [13,28,13])
        self.assertEqual(list(demo.glob('synthetic-run-*')), [])

    def test_managed_config_names_exact_dependencies_without_loading_prototypes(self):
        before = set(HERE.glob('synthetic-run-*'))
        missing = self.home / 'does-not-exist'
        result = subprocess.run([sys.executable,'-I','-B',str(HERE / 'smoke.py'),'--config',
                   str(HERE / 'examples/managed-host.example.json'),'--protocol-src',str(missing),
                   '--verifier-src',str(missing)], cwd=self.home, capture_output=True, timeout=10, check=False)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stderr, b'')
        report = json.loads(result.stdout)
        self.assertEqual(report['code'], 'MANAGED_ADAPTER_NOT_CONFIGURED')
        self.assertEqual(len(report['requiredBindings']), 4)
        self.assertFalse(report['productionQualification'])
        self.assertFalse(report['synthetic'])
        self.assertEqual(set(HERE.glob('synthetic-run-*')), before)

    def test_private_parameters_and_mixed_real_fixture_scope_are_rejected(self):
        synthetic = json.loads((HERE / 'examples/synthetic.json').read_bytes())
        managed = json.loads((HERE / 'examples/managed-host.example.json').read_bytes())
        inputs = [({**managed, 'target':{**managed['target'],'shell':'private-marker'}}, 'TARGET_CONFIG_INVALID'),
                  ({**managed, 'target':synthetic['target']}, 'FIXTURE_REQUIRES_EXACT_EXAMPLE'),
                  ({**managed, 'acceptance':{**managed['acceptance'],'timeoutSeconds':0}}, 'ACCEPTANCE_CONFIG_INVALID')]
        for config, code in inputs:
            file = self.home / 'another.json'
            file.write_text(json.dumps(config))
            run = subprocess.run([sys.executable,'-I','-B',str(HERE / 'smoke.py'),'--config',str(file)],
                                 cwd=self.home, capture_output=True, timeout=10, check=False)
            self.assertEqual(run.returncode,1)
            self.assertEqual(json.loads(run.stderr)['code'],code)
            self.assertNotIn(b'private-marker',run.stderr)
            self.assertEqual(run.stdout,b'')

    def test_wrong_prototype_never_runs_even_though_supplied_as_file(self):
        altered = self.home / 'fake-prototype.py'
        altered.write_text('raise RuntimeError("MUST_NOT_RUN")\n')
        args = [sys.executable, '-I','-B',str(HERE / 'smoke.py'),'--protocol-src',str(altered)]
        run = subprocess.run(args, cwd=self.home, capture_output=True, timeout=10, check=False)
        self.assertEqual(run.returncode, 1)
        self.assertEqual(json.loads(run.stderr)['code'], 'INPUT_PROTOTYPE_HASH_MISMATCH')
        self.assertEqual(run.stdout,b'')
        self.assertNotIn(b'MUST_NOT_RUN', run.stderr)
        self.assertEqual(hashlib.sha256(PROTOCOL.read_bytes()).hexdigest(), PROTOCOL_PIN)

    def test_native_verification_and_install_recheck_are_separate(self):
        node = self.node_verifier()
        paths = make_release(self.home, 'second', 'npm')
        proof = verify(node, self.home, 'npm', paths)
        original = paths[0].read_bytes()
        changed = bytes([original[0] ^ 1]) + original[1:]
        paths[0].write_bytes(changed)
        with self.assertRaisesRegex(Fault,'BYTE_VERIFICATION_REFUSED'):
            verify(node, self.home, 'npm', paths)
        adapter = LocalFixture(self.home)
        identity = {'repositoryId':'forge:synthetic-app','revision':'b'*40,'digest':proof['digest']}
        with self.assertRaisesRegex(Fault,'INSTALL_BYTES_MISMATCH'):
            adapter.install(changed, proof, identity)
        wrong_scope = {**identity,'digest':{'algorithm':'sha256','value':'a'*64}}
        with self.assertRaisesRegex(Fault,'ARTIFACT_PROVENANCE_MISMATCH'):
            adapter.install(original, proof, wrong_scope)
        self.assertEqual((adapter.installs,adapter.starts), (0,0))
        self.assertEqual(list(self.home.glob('slot-*')), [])

    def test_verified_archive_profile_does_not_install_extra_data(self):
        raw = io.BytesIO()
        with tarfile.open(fileobj=raw, mode='w', format=tarfile.USTAR_FORMAT) as archive:
            for name in ('descriptor.json','optional-data.txt'):
                info = tarfile.TarInfo(name)
                info.size = 2
                archive.addfile(info, io.BytesIO(b'{}'))
        packed = gzip.compress(raw.getvalue(), mtime=0)
        proof = {'byteLength':len(packed),'digest':{'algorithm':'sha256','value':hashlib.sha256(packed).hexdigest()}}
        with self.assertRaisesRegex(Fault,'FIXTURE_ARCHIVE_REFUSED'):
            read_descriptor_package(packed, proof)
        self.assertLessEqual(len(package_bytes('first')), 4096)


if __name__ == '__main__':
    unittest.main()
