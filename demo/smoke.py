"""One-command synthetic CD integration, not a general deployer or dispatcher."""
import argparse
import base64
import gzip
import hashlib
import importlib.util
import io
import json
import os
import re
from pathlib import Path
import secrets
import select
import shutil
import subprocess
import stat
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
PROTOCOL_PIN = '2fb7c02a32ff9884db2f1b2569bbc1b8c0d77461724dbaee5382b4b5cafc3ca4'
VERIFIER_PIN = 'b8e9f135a6baaa140f00c554a2b68e409f89c890d6c92bd5492c5f01877a98a1'
REPO = 'forge:synthetic-app'
VALUES = {'first': [6, 7], 'second': [9, 19]}
FIXTURE_ENV = {'LANG': 'C.UTF-8', 'TZ': 'UTC'}
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,80}\Z')
SLUG = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,80}/[A-Za-z0-9][A-Za-z0-9_.-]{0,80}\Z')
FIXTURE_CHECKS = {'liveness': 'fixture-ready', 'functional-readback': 'fixture-calculation'}



class Fault(ValueError):
    pass


def require(condition, code):
    if not condition:
        raise Fault(code)


def shaped(value, keys):
    return type(value) is dict and set(value) == keys


def config_json(path):
    def distinct(pairs):
        row = dict(pairs)
        require(len(row) == len(pairs), 'CONFIG_DUPLICATE_KEY')
        return row
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as file:
        require(stat.S_ISREG(os.fstat(file.fileno()).st_mode), 'CONFIG_REGULAR_FILE_REQUIRED')
        raw = file.read(8193)
    require(0 < len(raw) <= 8192, 'CONFIG_SIZE_INVALID')
    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=distinct)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise Fault('CONFIG_JSON_INVALID') from None


def load_configuration(path):
    config = config_json(path)
    require(shaped(config, {'schema', 'source', 'target', 'acceptance'}) and config['schema'] == 'fundlix-devops-config@1', 'CONFIG_INVALID')
    source, target, acceptance = config['source'], config['target'], config['acceptance']
    require(shaped(source, {'repository', 'kind', 'selector', 'asset'}), 'SOURCE_CONFIG_INVALID')
    require(type(source['repository']) is str and SLUG.fullmatch(source['repository']) and source['kind'] in ('fixture-pair', 'github-release')
            and all(type(source[key]) is str and NAME.fullmatch(source[key]) for key in ('selector', 'asset')), 'SOURCE_CONFIG_INVALID')
    require(shaped(target, {'bindingRef', 'environment', 'adapter'}) and target['adapter'] in ('local-data-fixture', 'managed-host')
            and all(type(target[key]) is str and NAME.fullmatch(target[key]) for key in ('bindingRef', 'environment')), 'TARGET_CONFIG_INVALID')
    require(shaped(acceptance, {'checks','timeoutSeconds'}) and type(acceptance['timeoutSeconds']) is int
            and 1 <= acceptance['timeoutSeconds'] <= 60, 'ACCEPTANCE_CONFIG_INVALID')
    checks = acceptance['checks']
    require(type(checks) is dict and 1 <= len(checks) <= 8 and all(NAME.fullmatch(k) and type(v) is str and NAME.fullmatch(v)
            for k, v in checks.items()), 'ACCEPTANCE_CONFIG_INVALID')
    if source['kind'] == 'fixture-pair' or target['adapter'] == 'local-data-fixture':
        require(source == {'repository':'example/sample-app','kind':'fixture-pair','selector':'installed-pair','asset':'fixture.tgz'}
                and target == {'bindingRef':'local-fixture','environment':'isolated','adapter':'local-data-fixture'}
                and checks == FIXTURE_CHECKS, 'FIXTURE_REQUIRES_EXACT_EXAMPLE')
    return config


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(data):
    return json.dumps(data, sort_keys=True, separators=(',', ':')).encode()


def exact_source(original, target, pin):
    data = original.read_bytes()
    require(sha(data) == pin, 'INPUT_PROTOTYPE_HASH_MISMATCH')
    target.write_bytes(data)


def package_bytes(name):
    descriptor = encode({'schema': 'fixture-service@1', 'label': name, 'numbers': VALUES[name]})
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w', format=tarfile.USTAR_FORMAT) as archive:
        member = tarfile.TarInfo('descriptor.json')
        member.mode, member.size = 0o400, len(descriptor)
        archive.addfile(member, io.BytesIO(descriptor))
    return gzip.compress(out.getvalue(), mtime=0)


def make_release(home, label, format):
    raw = package_bytes(label)
    asset_file = home / f'{label}.tgz'
    config_file = home / f'{label}.json'
    sums_file = home / f'{label}.sums'
    asset_file.write_bytes(raw)
    asset_sha = sha(raw)
    if format == 'github':
        tag = 'release-1'
        checksums = f'{asset_sha}  fixture.tgz\n'.encode()
        sums_file.write_bytes(checksums)
        config = {'metadata': {'tag_name': tag, 'assets': [
            {'name': 'fixture.tgz', 'size': len(raw), 'digest': 'sha256:' + asset_sha},
            {'name': 'SHA256SUMS', 'size': len(checksums), 'digest': 'sha256:' + sha(checksums)}]},
            'lookup': {'tag': tag, 'asset': 'fixture.tgz'}}
        paths = [asset_file, config_file, sums_file]
    else:
        name, version = '@example/offline-fixture', '2.0.0'
        integrity = 'sha512-' + base64.b64encode(hashlib.sha512(raw).digest()).decode()
        config = {'metadata': {'name': name, 'version': version, 'dist': {'integrity': integrity}},
                  'lookup': {'name': name, 'version': version}}
        paths = [asset_file, config_file]
    config_file.write_bytes(encode(config))
    return paths


def verify(node, home, format, files):
    run = subprocess.run([node, str(home / 'verify-driver.mjs'), format, *map(str, files)],
                         env=FIXTURE_ENV, cwd=home, stdin=subprocess.DEVNULL, capture_output=True, timeout=5, check=False)
    require(run.returncode == 0 and not run.stderr and len(run.stdout) < 1024, 'BYTE_VERIFICATION_REFUSED')
    proof = json.loads(run.stdout)
    require(set(proof) == {'schema', 'digest', 'sourceDigest', 'byteLength'} and proof['schema'] == 'deploy-artifact-verification@1'
            and proof['digest'].get('algorithm') == 'sha256' and type(proof['byteLength']) is int
            and 0 < proof['byteLength'] <= 4096
            and proof['sourceDigest'].get('algorithm') == ('sha256' if format == 'github' else 'sha512'), 'VERIFIER_CONTRACT_INVALID')
    return proof


def read_descriptor_package(raw, proof):
    require(0 < len(raw) <= 4096 and len(raw) == proof['byteLength'] and sha(raw) == proof['digest']['value'],
            'INSTALL_BYTES_MISMATCH')
    # The demo doesn't extract archives. It reads one exact bounded regular member, then writes one fixed filename.
    with gzip.GzipFile(fileobj=io.BytesIO(raw)) as zip_file:
        uncompressed = zip_file.read(16385)
    require(len(uncompressed) <= 16384, 'FIXTURE_ARCHIVE_TOO_LARGE')
    with tarfile.open(fileobj=io.BytesIO(uncompressed), mode='r:') as archive:
        members = archive.getmembers()
        require(len(members) == 1 and members[0].name == 'descriptor.json' and members[0].type == tarfile.REGTYPE
                and 0 < members[0].size <= 256, 'FIXTURE_ARCHIVE_REFUSED')
        descriptor = archive.extractfile(members[0]).read(257)
    require(len(descriptor) == members[0].size, 'FIXTURE_ARCHIVE_REFUSED')
    data = json.loads(descriptor)
    require(type(data) is dict and set(data) == {'schema', 'label', 'numbers'} and data['schema'] == 'fixture-service@1'
            and data['label'] in ('first', 'second') and data['numbers'] == VALUES[data['label']], 'FIXTURE_DESCRIPTOR_REFUSED')
    return descriptor


def atomic_snapshot(path, value):
    temporary = path.with_suffix('.new')
    with temporary.open('xb') as out:
        out.write(encode(value))
        out.flush()
        os.fsync(out.fileno())
    temporary.replace(path)


class LocalFixture:
    def __init__(self, home, timeout=4):
        self.home = home
        self.timeout = timeout
        self.registry = {}
        self.installs = self.starts = self.stops = self.probes = 0
        self.process = self.binding = None

    def install(self, raw, proof, identity):
        require(identity['digest'] == proof['digest'], 'ARTIFACT_PROVENANCE_MISMATCH')
        descriptor = read_descriptor_package(raw, proof)
        key = proof['digest']['value']
        path = self.home / ('slot-' + key)
        if key in self.registry:
            require(self.installed(identity), 'INSTALLED_SLOT_MISMATCH')
            return
        path.mkdir(mode=0o700)
        with (path / 'descriptor.json').open('xb') as out:
            out.write(descriptor)
            out.flush()
            os.fsync(out.fileno())
        self.registry[key] = {'path': path, 'descriptor': sha(descriptor), 'identity': identity}
        self.installs += 1

    def installed(self, identity):
        slot = self.registry.get(identity['digest']['value'])
        return (slot is not None and slot['identity'] == identity
                and sha((slot['path'] / 'descriptor.json').read_bytes()) == slot['descriptor'])

    def read_event(self):
        require(self.process is not None and select.select([self.process.stdout], [], [], self.timeout)[0], 'FIXTURE_WORKER_TIMEOUT')
        result = self.process.stdout.readline(512)
        require(0 < len(result) < 512 and result.endswith(b'\n'), 'WORKER_RESULT_INVALID')
        return json.loads(result)

    def stop(self):
        if self.process is None:
            return
        try:
            require(self.process.poll() is None, 'FIXTURE_WORKER_NOT_ACTIVE')
            self.process.stdin.write(b'stop\n')
            self.process.stdin.flush()
            self.process.wait(timeout=self.timeout)
            require(self.process.returncode == 0, 'FIXTURE_WORKER_STOP_UNKNOWN')
            self.stops += 1
        finally:
            self.cleanup()

    def cleanup(self):
        child, self.process = self.process, None
        self.binding = None
        if child is None:
            return
        if child.poll() is None:
            child.kill()
            child.wait(timeout=4)
        child.stdin.close()
        child.stdout.close()

    def activate(self, identity, request_id):
        require(self.installed(identity), 'INSTALLATION_REQUIRED')
        self.stop()  # One owned process; wait for terminal before replacement.
        slot = self.registry[identity['digest']['value']]
        self.process = subprocess.Popen([sys.executable, '-I', '-B', str(HERE / 'fixture-worker.py'), slot['descriptor']],
              cwd=slot['path'], env=FIXTURE_ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        self.starts += 1
        event = self.read_event()
        require(event.get('phase') == 'ready' and event.get('descriptorSha256') == slot['descriptor'], 'WORKER_START_UNPROVEN')
        self.binding = {'requestId': request_id, 'artifact': identity, 'workerLabel': event['label'],
                        'pid': self.process.pid, 'descriptorSha256': slot['descriptor']}
        atomic_snapshot(self.home / 'active.json', self.binding)

    def observed_active(self, identity, request_id):
        active = config_json(self.home / 'active.json')
        return (self.process is not None and self.process.poll() is None and active == self.binding
                and active['pid'] == self.process.pid
                and active['requestId'] == request_id and active['artifact'] == identity and self.installed(identity))

    def pending_probe(self):
        return not select.select([self.process.stdout], [], [], 0)[0]

    def async_probe(self, identity, request_id, expected_total):
        require(self.observed_active(identity, request_id) and self.pending_probe(), 'ACTIVE_READBACK_REQUIRED')
        nonce = secrets.token_hex(32)
        self.process.stdin.write(f'probe {nonce}\n'.encode())
        self.process.stdin.flush()
        event = self.read_event()
        slot = self.registry[identity['digest']['value']]
        require(event == {'phase': 'probe', 'challenge': nonce, 'descriptorSha256': slot['descriptor'], 'total': expected_total}
                and self.observed_active(identity, request_id), 'ASYNC_PROBE_MISMATCH')
        # The probe came from a separate process only after activation. Forget the raw challenge/child details.
        self.probes += 1
        atomic_snapshot(self.home / ('probe-' + request_id + '.json'), {'artifact': identity, 'requestId': request_id, 'total': event['total']})
        return event['total']


def load_protocol(source):
    spec = importlib.util.spec_from_file_location('pinned_protocol', source)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def run(home, protocol_source, verifier_source, node, config):
    exact_source(protocol_source, home / 'protocol.py', PROTOCOL_PIN)
    exact_source(verifier_source, home / 'artifact.mjs', VERIFIER_PIN)
    shutil.copyfile(HERE / 'verify-driver.mjs', home / 'verify-driver.mjs')
    proto = load_protocol(home / 'protocol.py')
    paths = [make_release(home, 'first', 'github'), make_release(home, 'second', 'npm')]
    proofs = [verify(node, home, format, files) for format, files in zip(('github', 'npm'), paths)]
    identities = [{'repositoryId': REPO, 'revision': mark * 40, 'digest': proof['digest']}
                  for mark, proof in zip(('a','b'), proofs)]
    # Repo/revision is trusted fixture configuration; it is not asserted by the byte verifier.
    baseline, candidate = identities
    target = {'schema':'deploy-target@1','target':config['target']['bindingRef'],'environment':config['target']['environment'],'repositoryId':REPO,
              'authorityRef':'private-fixture-operator','adapterRef':config['target']['adapter'],
              'acceptanceChecks':sorted(config['acceptance']['checks']),'rollback':True}
    adapter = LocalFixture(home, config['acceptance']['timeoutSeconds'])
    ledger_path = home / 'ledger.sqlite3'
    ledger = proto.Ledger(ledger_path)
    allowed, observed = [], []
    stages, results = [], []
    try:
        # Bootstrap an already running prior release through the exact registered bytes; no production enrollment implied.
        adapter.install(paths[0][0].read_bytes(), proofs[0], baseline)
        adapter.activate(baseline, 'fixture-baseline')
        results.append(adapter.async_probe(baseline, 'fixture-baseline', 13))
        manifest = ledger.enroll_fixture(target, baseline, verified_baseline=True)

        def exact_approval(policy, request, _request_id):
            return policy == target and encode(request) in allowed

        def observe(phase, reason, artifact, rid, checks=None):
            row = {'receiptId':rid + '.' + phase, 'requestId':rid, 'manifestDigest':manifest, 'artifact':artifact,
                   'phase':phase,'outcome':reason,'checks':checks or {}}
            observed.append(encode(row))
            state = ledger.observe(target, row, receipt_check=lambda policy, receipt, _intent:
                                   policy == target and encode(receipt) in observed)
            if phase != 'observe-only':
                stages.append(state['phase'])

        def transition(operation, event, idx, generation, expected):
            nonlocal ledger
            identity = identities[idx]
            request = {'target':target['target'],'manifestDigest':manifest,'operation':operation,
                       'origin':{'issuer':'fixture-control','repositoryId':'forge:operations','eventId':event},
                       'artifact':identity,'generation':generation,'issuedAt':100,'expiresAt':200}
            allowed.append(encode(request))
            claimed = ledger.claim(target, request, now=150, authority_check=exact_approval)
            require(claimed['disposition'] == 'first-claim', 'FIRST_CLAIM_REQUIRED')
            rid = claimed['requestId']
            adapter.install(paths[idx][0].read_bytes(), proofs[idx], identity)
            require(adapter.installed(identity), 'INSTALLATION_READBACK_REQUIRED')
            observe('installed', 'install-observed', identity, rid)
            adapter.activate(identity, rid)
            if operation == 'deploy':
                # Lose the receiver before it persists the switch. The independent
                # supervisor still owns the worker. Never infer success from a PID file.
                ledger.close()
                ledger = proto.Ledger(ledger_path)
                retry = ledger.claim(target, request, now=205, authority_check=exact_approval)
                require(retry['disposition'] == 'readback-only' and retry['phase'] == 'installed',
                        'COLD_CLAIM_REQUIRED')
                observe('observe-only', 'unconfirmed', identity, rid)
                total = adapter.async_probe(identity, rid, expected)
                proof = config_json(home / ('probe-' + rid + '.json'))
                require(proof == {'artifact':identity,'requestId':rid,'total':expected},
                        'ASYNC_RECEIPT_REOPEN_MISMATCH')
            require(adapter.observed_active(identity, rid), 'ACTIVE_READBACK_REQUIRED')
            observe('switched', 'active-observed', identity, rid)
            # A switch alone never commits acceptance.
            ledger.close()
            ledger = proto.Ledger(ledger_path)
            starts_before = adapter.starts
            require(ledger.lookup(rid)['phase'] == 'switched' and adapter.pending_probe(), 'ASYNC_CHECK_MUST_REMAIN_PENDING')
            again = ledger.claim(target, request, now=205, authority_check=exact_approval)
            require(again['disposition'] == 'readback-only' and again['phase'] == 'switched'
                    and adapter.starts == starts_before, 'DUPLICATE_DISPATCH')
            if operation == 'rollback':
                total = adapter.async_probe(identity, rid, expected)
            cold_probe = config_json(home / ('probe-' + rid + '.json'))
            require(cold_probe == {'artifact':identity,'requestId':rid,'total':expected}
                    and adapter.observed_active(identity, rid), 'ASYNC_RECEIPT_REOPEN_MISMATCH')
            observe('accepted', 'checks-passed', identity, rid, {'liveness':'pass','functional-readback':'pass'})
            results.append(total)
            return rid

        deploy_id = transition('deploy','approved-forward',1,0,28)
        rollback_id = transition('rollback','approved-reverse',0,1,13)
        adapter.stop()
        require(adapter.installs == 2 and adapter.starts == adapter.stops == adapter.probes == 3
                and adapter.process is None and ledger.lookup(deploy_id)['phase'] == ledger.lookup(rollback_id)['phase'] == 'accepted'
                and stages == ['installed','switched','accepted'] * 2 and results == [13,28,13], 'SMOKE_EVIDENCE_INVALID')
        return {'schema':'deploy-fixture-smoke@1','status':'passed','synthetic':True,'preflightSources':['github:sha256','npm:sha512'],
                'canonicalDigests':[a['digest']['value'] for a in identities], 'observedPhases':stages,
                'deployedTotals':results,'installs':adapter.installs,'workerStarts':adapter.starts,'workerStops':adapter.stops,
                'asyncProbes':adapter.probes,'recoveredAfterActivation':True,'duplicatesRedispatched':0,'productionQualification':False}
    finally:
        adapter.cleanup()
        ledger.close()


def main():
    argv = argparse.ArgumentParser(description=__doc__)
    argv.add_argument('--config', type=Path, default=HERE / 'examples' / 'synthetic.json')
    argv.add_argument('--protocol-src', type=Path, default=HERE.parent / 'protocol' / 'deploy_protocol.py')
    argv.add_argument('--verifier-src', type=Path, default=HERE.parent / 'artifacts' / 'artifact.mjs')
    args = argv.parse_args()
    try:
        config = load_configuration(args.config)
        if config['target']['adapter'] == 'managed-host':
            print(json.dumps({'schema':'deploy-fixture-smoke@1','status':'blocked','synthetic':False,
                'code':'MANAGED_ADAPTER_NOT_CONFIGURED','requiredBindings':['trusted-source-and-exact-artifact',
                    'authorized-target-and-operation','existing-server-executor','registered-acceptance-probes'],
                'productionQualification':False}, sort_keys=True))
            return 2  # Deliberately before loading prototypes, spawning a worker, or preparing files.
        node = shutil.which('node')
        require(node is not None, 'NODE_REQUIRED')
        with tempfile.TemporaryDirectory(prefix='synthetic-run-', dir=HERE) as own:
            summary = run(Path(own), args.protocol_src, args.verifier_src, node, config)
        print(json.dumps(summary, separators=(',', ':'), sort_keys=True))
    except Fault as failure:
        print(json.dumps({'schema':'deploy-fixture-smoke@1','status':'blocked','code':str(failure)}), file=sys.stderr)
        return 1
    except Exception:
        print(json.dumps({'schema':'deploy-fixture-smoke@1','status':'blocked','code':'FIXTURE_IO_OR_PROTOCOL_FAILED'}), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
