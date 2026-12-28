"""Once-only CD bridge for an existing, administrator-pinned local managed helper.

Install this directory, protocol/ and artifacts/ together in a trusted checkout.
Only a local target operator or an authorized existing control plane can write its
private grants/configuration; a public issue, token string, or archive cannot.
"""
import argparse
from contextlib import closing, contextmanager
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import select
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parent.parent
MAX_BYTES = 128 * 1024 * 1024
HEX = re.compile(r'[0-9a-f]{64}\Z')
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,96}\Z')
HOST_ENV = {'PATH':'/usr/local/bin:/usr/bin:/bin','LANG':'C.UTF-8','TZ':'UTC'}


class Stop(Exception):
    """Whitelisted reason code only."""


def need(ok, code):
    if not ok:
        raise Stop(code)


def shape(data, names):
    return type(data) is dict and set(data) == names


def matches(rule, value):
    return type(value) is str and rule.fullmatch(value) is not None


def decode(raw):
    def unique(pairs):
        row = dict(pairs)
        need(len(row) == len(pairs), 'JSON_KEYS_AMBIGUOUS')
        return row
    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=unique,
            parse_constant=lambda _: need(False, 'JSON_INVALID'))
    except (UnicodeError,ValueError,RecursionError):
        raise Stop('JSON_INVALID') from None


def absolute(value):
    need(type(value) is str and Path(value).is_absolute() and '..' not in Path(value).parts, 'LOCAL_BINDING_PATH_REQUIRED')
    return Path(value)


def private_dir(path):
    info = path.lstat()
    need(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid() and not (info.st_mode & 0o077)
         and path.resolve() == path, 'OWNED_PRIVATE_DIRECTORY_REQUIRED')
    return path


@contextmanager
def protected_file(path, private=True):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as source:
        info = os.fstat(source.fileno())
        owners = {os.geteuid()} if private else {os.geteuid(), 0}
        mask = 0o077 if private else 0o022
        need(stat.S_ISREG(info.st_mode) and info.st_uid in owners and not (info.st_mode & mask), 'PROTECTED_FILE_REQUIRED')
        yield source


def read_record(path):
    with protected_file(path) as source:
        data = source.read(8193)
    need(0 < len(data) <= 8192, 'JSON_SIZE_INVALID')
    return decode(data)


def send_local(command, packet, cwd, timeout=12):
    raw = json.dumps(packet, ensure_ascii=True, allow_nan=False, separators=(',',':')).encode() + b'\n'
    need(len(raw) <= 4096, 'LOCAL_PACKET_TOO_LARGE')
    # A private managed helper uses bounded JSON only. Never promote raw stderr to a receipt.
    with subprocess.Popen(command, cwd=cwd, env=HOST_ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, bufsize=0) as child:
        try:
            child.stdin.write(raw)
            child.stdin.close()
            due = time.monotonic() + timeout
            output = bytearray()
            while True:
                wait = due - time.monotonic()
                need(wait > 0 and select.select([child.stdout], [], [], wait)[0], 'LOCAL_HELPER_UNCONFIRMED')
                part = os.read(child.stdout.fileno(), min(4096, 8193 - len(output)))
                if not part:
                    break
                output.extend(part)
                need(len(output) <= 8192, 'LOCAL_HELPER_OUTPUT_REFUSED')
            code = child.wait(timeout=max(0.01,due-time.monotonic()))
            need(code == 0 and bool(output), 'LOCAL_HELPER_UNCONFIRMED')
            return decode(bytes(output))
        except (OSError,subprocess.TimeoutExpired):
            raise Stop('LOCAL_HELPER_UNCONFIRMED') from None
        finally:
            if child.poll() is None:
                child.kill()


def load_protocol():
    where = ROOT / 'protocol' / 'deploy_protocol.py'
    spec = importlib.util.spec_from_file_location('installed_protocol', where)
    protocol = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(protocol)
    return protocol


class Operator:
    def __init__(self, config_file, proto):
        self.proto = proto
        private_dir(config_file.parent)
        cfg = read_record(config_file)
        need(shape(cfg, {'schema','target','helper','stateDirectory','grantsDirectory','assetsDirectory','baseline','helperTimeoutSeconds','nodeRuntime'})
             and cfg['schema'] == 'managed-local-target@1', 'TARGET_CONFIG_INVALID')
        self.target = cfg['target']
        self.manifest = proto.manifest(self.target)
        self.baseline = proto.artifact(cfg['baseline'])
        need(self.baseline['repositoryId'] == self.target['repositoryId'], 'BASELINE_SOURCE_MISMATCH')
        need(shape(cfg['helper'],{'file','sha256'}) and matches(HEX,cfg['helper']['sha256']), 'HELPER_PIN_REQUIRED')
        self.helper = (absolute(cfg['helper']['file']), cfg['helper']['sha256'])
        need(self.target['adapterRef'] == 'managed-exec:' + self.helper[1], 'HELPER_TARGET_BINDING_MISMATCH')
        self.runtime = absolute(cfg['nodeRuntime'])
        self.timeout = cfg['helperTimeoutSeconds']
        need(type(self.timeout) is int and 1 <= self.timeout <= 30, 'HELPER_TIMEOUT_INVALID')
        self.state = private_dir(absolute(cfg['stateDirectory']))
        self.grants = private_dir(absolute(cfg['grantsDirectory']))
        self.assets = private_dir(absolute(cfg['assetsDirectory']))
        need(len({self.state,self.grants,self.assets}) == 3, 'PRIVATE_ROLES_MUST_BE_SEPARATE')
        self.database = self.state / 'ledger.sqlite3'

    def grant(self, key):
        need(matches(NAME,key), 'GRANT_ID_INVALID')
        record = read_record(self.grants / (key + '.json'))
        need(shape(record,{'schema','grantId','intent','bundle'}) and record['schema']=='managed-local-grant@1'
             and record['grantId'] == key, 'GRANT_INVALID')
        intent, bundle = record['intent'], record['bundle']
        self.proto.validate_request(intent)
        need(intent['target'] == self.target['target'] and intent['manifestDigest'] == self.manifest
             and intent['artifact']['repositoryId'] == self.target['repositoryId'], 'GRANT_TARGET_MISMATCH')
        need(shape(bundle,{'file','sourceDigest','byteLength'}) and matches(NAME,bundle['file'])
             and type(bundle['byteLength']) is int and 0 < bundle['byteLength'] <= MAX_BYTES
             and shape(bundle['sourceDigest'],{'algorithm','value'}), 'ARTIFACT_EXPECTATION_INVALID')
        return intent, bundle

    def peek(self, rid, required=True):
        need(matches(HEX,rid), 'REQUEST_ID_INVALID')
        try:
            with protected_file(self.database):
                pass
        except FileNotFoundError:
            if not required:
                return None
            raise Stop('ORIGINAL_REQUEST_REQUIRED') from None
        with closing(sqlite3.connect(self.database.as_uri()+'?mode=ro', uri=True, timeout=2)) as db:
            row = db.execute('SELECT target,phase,outcome,intent,installed,switched FROM requests WHERE id=?', (rid,)).fetchone()
        if row is None and not required:
            return None
        need(row and row[0] == self.target['target'], 'ORIGINAL_REQUEST_REQUIRED')
        intent = decode(row[3].encode())
        self.proto.validate_request(intent)  # Legacy helpers cannot consume planned operations.
        need(intent['manifestDigest'] == self.manifest, 'ORIGINAL_TARGET_CHANGED')
        return {'requestId':rid,'phase':row[1],'outcome':row[2],'intent':intent,'installed':bool(row[4]),'switched':bool(row[5])}

    def expected_active(self, generation):
        with closing(sqlite3.connect(self.database.as_uri()+'?mode=ro',uri=True,timeout=2)) as db:
            row = db.execute('SELECT manifest,generation,active FROM targets WHERE id=?',(self.target['target'],)).fetchone()
        need(row and row[0]==self.manifest and row[1]==generation,'TARGET_GENERATION_CHANGED')
        return self.proto.artifact(decode(row[2].encode()))

    @staticmethod
    def project(row):
        return {key:row[key] for key in ('requestId','phase','outcome')}

    def pinned_helper(self, home):
        with protected_file(self.helper[0], private=False) as source:
            data = source.read(4194305)
        need(0 < len(data) <= 4194304 and hashlib.sha256(data).hexdigest() == self.helper[1], 'HELPER_PIN_MISMATCH')
        executable = home / 'managed-helper'
        with executable.open('xb') as out:
            out.write(data)
        executable.chmod(0o500)
        return executable

    def bytes_for(self, home, bundle, identity):
        local = home / 'verified-package'
        with protected_file(self.assets / bundle['file']) as source, local.open('xb') as output:
            expected = bundle['byteLength']
            need(os.fstat(source.fileno()).st_size == expected, 'ARTIFACT_SIZE_MISMATCH')
            count = 0
            while chunk := source.read(min(65536, expected-count+1)):
                count += len(chunk)
                need(count <= expected, 'ARTIFACT_SIZE_MISMATCH')
                output.write(chunk)
            need(count == expected, 'ARTIFACT_SIZE_MISMATCH')
        local.chmod(0o400)
        with protected_file(self.runtime, private=False):
            need(os.access(self.runtime,os.X_OK), 'NODE_RUNTIME_REQUIRED')
        node = str(self.runtime)
        try:
            proof = send_local([node,str(ROOT / 'host' / 'verify-file.mjs')], {'file':str(local),
                'expectation':{'sourceDigest':bundle['sourceDigest'],'byteLength':expected}}, home)
        except Stop:
            raise Stop('ARTIFACT_VERIFICATION_REFUSED') from None
        need(proof == {'schema':'deploy-artifact-verification@1','sourceDigest':bundle['sourceDigest'],
                       'byteLength':expected,'digest':identity['digest']}, 'ARTIFACT_BINDING_MISMATCH')
        return local

    def query(self, helper, verb, rid, identity, generation, asset=None, expected_active=None):
        need(verb in ('install','activate','inspect') and (asset is None)==(verb!='install')
             and (expected_active is None)==(verb=='inspect'),'HELPER_OPERATION_INVALID')
        packet = {'schema':'managed-helper-request@1','verb':verb,'target':self.target['target'],
                  'manifestDigest':self.manifest,'requestId':rid,'artifact':identity,'generation':generation,
                  'challenge':secrets.token_hex(32)}
        if asset is not None:
            packet['assetFile'] = str(asset)
        if expected_active is not None:
            packet['expectedActive'] = expected_active
        response = send_local([str(helper)],packet,helper.parent,self.timeout)
        binding = {k:packet[k] for k in ('target','manifestDigest','requestId','artifact','generation','challenge','expectedActive') if k in packet}
        need(type(response) is dict and all(response.get(k) == value for k,value in binding.items()), 'HELPER_RECEIPT_MISMATCH')
        if verb != 'inspect':
            need(set(response) == set(binding) | {'schema','ack'} and response['schema']=='managed-helper-ack@1'
                 and response['ack'] is True, 'HELPER_ACK_UNCONFIRMED')
        else:
            need(set(response) == set(binding) | {'schema','installed','active','checks','terminal'}
                 and response['schema']=='managed-helper-observation@1' and type(response['installed']) is bool
                 and type(response['active']) is bool and not (response['active'] and not response['installed'])
                 and type(response['checks']) is dict and set(response['checks']) <= set(self.target['acceptanceChecks'])
                 and all(value in ('pass','fail','pending') for value in response['checks'].values())
                 and response['terminal'] in ('none','proved-no-continuation'), 'HELPER_OBSERVATION_INVALID')
        return response

    def initialize(self):
        need(not self.database.exists(), 'LEDGER_ALREADY_INITIALIZED')
        # One explicitly authorized local bootstrap. It verifies the existing service, never installs or starts it.
        with tempfile.TemporaryDirectory(dir=self.state,prefix='verify-') as directory:
            home = Path(directory)
            helper = self.pinned_helper(home)
            rid = self.proto.digest(['baseline@1',self.target['target'],self.manifest,self.baseline])
            snapshot = self.query(helper,'inspect',rid,self.baseline,0)
            need(snapshot['active'] and snapshot['terminal']=='none' and snapshot['checks']==self.acceptance(), 'BASELINE_ACCEPTANCE_REQUIRED')
            ledger = self.proto.Ledger(self.database)
            try:
                ledger.enroll_fixture(self.target,self.baseline,verified_baseline=True)
            finally:
                ledger.close()
        return {'phase':'initialized','writeRequests':0}

    def acceptance(self):
        return {key:'pass' for key in self.target['acceptanceChecks']}

    def record(self, ledger, rid, intent, phase, outcome, checks=None):
        row = {'receiptId':rid+'.'+phase,'requestId':rid,'manifestDigest':self.manifest,'artifact':intent['artifact'],
               'phase':phase,'outcome':outcome,'checks':checks or {}}
        # Only the verified local helper/bridge observations can reach this method, no receipt-file import.
        return ledger.observe(self.target,row,receipt_check=lambda policy, evidence, request:
                             policy==self.target and evidence==row and request==intent)

    def reflect(self, ledger, rid, intent, impression, *, acceptance):
        old = self.peek(rid)
        if old['phase'] in ('accepted','blocked'):
            return self.project(old)
        if impression['installed'] and not old['installed']:
            self.record(ledger,rid,intent,'installed','install-observed')
        if impression['active'] and not old['switched']:
            self.record(ledger,rid,intent,'switched','active-observed')
        if acceptance and impression['active'] and impression['checks']==self.acceptance() and impression['terminal']=='none':
            return self.record(ledger,rid,intent,'accepted','checks-passed',self.acceptance())
        if impression['terminal']=='proved-no-continuation':
            return self.record(ledger,rid,intent,'blocked','confirmed-no-continuation')
        return self.project(self.peek(rid))

    def accept_no_replay(self, ledger, rid, intent, exc, attempts):
        try:
            snapshot = self.peek(rid)
            if snapshot['phase'] not in ('observe-only','accepted','blocked'):
                self.record(ledger,rid,intent,'observe-only','unconfirmed')
            result = self.project(self.peek(rid))
        except (Stop, self.proto.Block, sqlite3.Error, OSError):
            result = {'requestId':rid,'phase':'observe-only','outcome':'unconfirmed'}
            exc = 'RECEIPT_PERSISTENCE_UNCONFIRMED'
        return {**result, 'recovery':'read-original-only', 'attemptedWriteRequests':attempts,
                'code':exc if matches(NAME,exc) else 'UNCONFIRMED'}

    def apply(self, grant_id):
        intent,bundle = self.grant(grant_id)
        rid = self.proto.digest(['native-origin@1',intent['origin']])
        with protected_file(self.database):
            pass
        known = self.peek(rid,required=False)
        if known is not None:
            need(known['intent']==intent,'ORIGINAL_INTENT_CHANGED')
            return {**self.project(known),'disposition':'readback-only','writeRequests':0}
        with tempfile.TemporaryDirectory(dir=self.state,prefix='once-') as directory:
            home = Path(directory)
            need(intent['issuedAt'] <= int(time.time()) < intent['expiresAt'], 'INTENT_EXPIRED')
            helper = self.pinned_helper(home)
            bytes_path = self.bytes_for(home,bundle,intent['artifact'])
            ledger = self.proto.Ledger(self.database)
            try:
                claimed = ledger.claim(self.target,intent,now=int(time.time()),authority_check=lambda target, row, request_id:
                    target == self.target and row == intent and request_id == rid and self.grant(grant_id) == (intent,bundle))
                if claimed['disposition'] != 'first-claim':
                    return {**self.project(self.peek(rid)), 'disposition':'readback-only','writeRequests':0}
                attempts = 0
                try:
                    prior = self.expected_active(intent['generation'])
                    # Approval must still be present immediately before each effect; a lost effect is read-only afterward.
                    need(self.grant(grant_id)==(intent,bundle) and int(time.time())<intent['expiresAt'],'AUTHORIZATION_CHANGED')
                    attempts += 1
                    self.query(helper,'install',rid,intent['artifact'],intent['generation'],bytes_path,expected_active=prior)
                    first = self.query(helper,'inspect',rid,intent['artifact'],intent['generation'])
                    need(first['installed'] and not first['active'] and first['terminal']=='none', 'INSTALLATION_UNCONFIRMED')
                    self.record(ledger,rid,intent,'installed','install-observed')
                    need(self.grant(grant_id)==(intent,bundle) and int(time.time())<intent['expiresAt'],'AUTHORIZATION_CHANGED')
                    attempts += 1
                    self.query(helper,'activate',rid,intent['artifact'],intent['generation'],expected_active=prior)
                    second = self.query(helper,'inspect',rid,intent['artifact'],intent['generation'])
                    need(second['installed'] and second['active'], 'ACTIVATION_UNCONFIRMED')
                    status = self.reflect(ledger,rid,intent,second,acceptance=False)
                    return {**status,'disposition':'first-claim','attemptedWriteRequests':attempts}
                except (Stop,self.proto.Block,OSError,ValueError,TypeError,KeyError,sqlite3.Error) as exc:
                    code = str(exc) if isinstance(exc,(Stop,self.proto.Block)) else 'LOCAL_RESULT_UNCONFIRMED'
                    return self.accept_no_replay(ledger,rid,intent,code,attempts)
            finally:
                ledger.close()

    def observe(self, rid):
        original = self.peek(rid)
        if original['phase'] in ('accepted','blocked'):
            return {**self.project(original),'writeRequests':0}
        intent = original['intent']
        with tempfile.TemporaryDirectory(dir=self.state,prefix='inspect-') as directory:
            try:
                helper = self.pinned_helper(Path(directory))
                snapshot = self.query(helper,'inspect',rid,intent['artifact'],intent['generation'])
                changed = ((snapshot['installed'] and not original['installed'])
                           or (snapshot['active'] and (not original['switched'] or snapshot['checks']==self.acceptance()))
                           or snapshot['terminal']=='proved-no-continuation')
                if not changed:
                    return {**self.project(original),'writeRequests':0}
                ledger = self.proto.Ledger(self.database)
                try:
                    return {**self.reflect(ledger,rid,intent,snapshot,acceptance=True),'writeRequests':0}
                finally:
                    ledger.close()
            except (Stop,self.proto.Block,OSError,ValueError,TypeError,KeyError,sqlite3.Error) as exc:
                code = str(exc) if isinstance(exc,(Stop,self.proto.Block)) else 'LOCAL_RESULT_UNCONFIRMED'
                return {**self.project(original),'readback':'unconfirmed','code':code,'writeRequests':0}


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,required=True)
    commands = parser.add_subparsers(dest='command',required=True)
    commands.add_parser('initialize')
    commands.add_parser('apply').add_argument('grant')
    for name in ('status','observe'):
        commands.add_parser(name).add_argument('request_id')
    args = parser.parse_args()
    protocol = load_protocol()
    try:
        op = Operator(absolute(str(args.config)),protocol)
        if args.command=='initialize':
            row = op.initialize()
        elif args.command=='apply':
            row = op.apply(args.grant)
        elif args.command=='observe':
            row = op.observe(args.request_id)
        else:
            row = {**op.project(op.peek(args.request_id)), 'writeRequests':0}
        print(json.dumps({'schema':'managed-local-result@1',**row}, separators=(',',':'), sort_keys=True))
        return 2 if row['phase'] in ('observe-only','blocked') or row.get('readback')=='unconfirmed' else 0
    except (Stop,protocol.Block) as exc:
        code = str(exc) if matches(NAME,str(exc)) else 'LOCAL_OPERATION_REFUSED'
    except (OSError,ValueError,TypeError,KeyError,sqlite3.Error):
        code = 'LOCAL_INPUT_OR_STATE_UNCONFIRMED'
    print(json.dumps({'schema':'managed-local-result@1','phase':'refused','code':code}, separators=(',',':')))
    return 1


if __name__ == '__main__':
    sys.exit(main())
