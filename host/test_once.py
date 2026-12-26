import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = Path(__file__).resolve().parent
PYTHON = sys.executable


def canonical(obj):
    return json.dumps(obj,sort_keys=True,ensure_ascii=True,separators=(',',':')).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def owned(path, data):
    fd = os.open(path,os.O_WRONLY | os.O_CREAT | os.O_TRUNC,0o600)
    with os.fdopen(fd,'wb') as out:
        out.write(data)
    return path


WORKER = """from pathlib import Path
import json,sys
value=json.loads(Path('data').read_bytes())
print('ready',flush=True)
for line in sys.stdin:
 if line=='probe\\n': print(value['x']+value['y'],flush=True)
 elif line=='stop\\n': break
"""


class ExistingTestSupervisor:
    """An existing isolated supervisor double; performs actual bounded process/filesystem operations."""
    def __init__(self, root, baseline, asset):
        self.root = root
        self.data = root / 'supervisor-storage'
        self.data.mkdir(mode=0o700)
        self.child = None
        self.active = None
        self.binding = None
        self.total = None
        self.calls = []
        self.fail_inspect = False
        self.lose_activation_ack = False
        self.started = 0
        self.stopped = 0
        self.mailbox = self.root / 'private-fixture-inbox'
        self.mailbox.mkdir(mode=0o700)
        self.closed = threading.Event()
        self.handled = threading.Event()
        self.make_slot(baseline,asset)
        try:
            self.start(baseline,'baseline')
            self.probe(13)
        except BaseException:
            self.stop()
            raise
        self.thread = threading.Thread(target=self.serve,daemon=True)
        self.thread.start()

    def serve(self):
        while not self.closed.is_set():
            for path in sorted(self.mailbox.glob('*.request')):
                claimed = path.with_suffix('.working')
                path.replace(claimed)
                response = self.handle(json.loads(claimed.read_bytes()))
                temporary = owned(path.with_suffix('.prepare'),canonical(response)+b'\n')
                temporary.replace(path.with_suffix('.response'))
                self.handled.set()
            self.closed.wait(0.005)

    def helper(self):
        program = f'''#!{PYTHON}
from pathlib import Path
import json,sys,time
root=Path({str(self.mailbox)!r})
raw=sys.stdin.buffer.readline(8192)
wire=json.loads(raw)
name=wire['challenge']
assert len(name)==64 and all(ch in '0123456789abcdef' for ch in name)
temp=root/(name+'.input')
with temp.open('xb') as out: out.write(raw)
temp.replace(root/(name+'.request'))
reply=root/(name+'.response')
due=time.monotonic()+8
while time.monotonic()<due:
 if reply.is_file():
  sys.stdout.buffer.write(reply.read_bytes())
  break
 time.sleep(0.005)
else: sys.exit(1)
'''
        path = owned(self.root / 'admin-helper',program.encode())
        path.chmod(0o700)
        return path,sha(program.encode())

    def slot(self, identity):
        return self.data / identity['digest']['value']

    def make_slot(self, identity, data):
        if sha(data) != identity['digest']['value']:
            raise ValueError('identity mismatch')
        slot=self.slot(identity)
        if not slot.exists():
            slot.mkdir(mode=0o700)
            owned(slot/'data',data)
        if (slot/'data').read_bytes() != data:
            raise ValueError('different installed bytes')

    def start(self, identity, binding):
        self.stop()
        self.child=subprocess.Popen([PYTHON,'-I','-B','-c',WORKER],cwd=self.slot(identity),
            stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True)
        if self.child.stdout.readline()!='ready\n':
            raise ValueError('no readiness')
        self.active,self.binding,self.total=identity,binding,None
        self.started+=1

    def stop(self):
        if self.child is not None:
            child,self.child=self.child,None
            try:
                if child.poll() is None:
                    child.stdin.write('stop\n');child.stdin.flush();child.wait(timeout=3)
                self.stopped+=1
            finally:
                if child.poll() is None:
                    child.kill();child.wait(timeout=3)
                child.stdin.close();child.stdout.close()

    def probe(self, expected):
        self.child.stdin.write('probe\n');self.child.stdin.flush()
        self.total=int(self.child.stdout.readline())
        if self.total!=expected:
            raise ValueError('unexpected worker answer')

    def handle(self, wire):
        verb,identity,rid=wire['verb'],wire['artifact'],wire['requestId']
        self.calls.append((verb,rid))
        binding={k:wire[k] for k in ('target','manifestDigest','requestId','artifact','generation','challenge','expectedActive') if k in wire}
        if verb in ('install','activate') and wire.get('expectedActive')!=self.active:
            return {**binding,'schema':'managed-helper-ack@1','ack':False}
        if verb=='install':
            self.make_slot(identity,Path(wire['assetFile']).read_bytes())
        if verb=='activate':
            self.start(identity,rid)
            if self.lose_activation_ack:
                self.lose_activation_ack=False
                self.handled.clear()
                time.sleep(1.3)
        if verb in ('install','activate'):
            return {**binding,'schema':'managed-helper-ack@1','ack':True}
        active=self.child.poll() is None and self.active==identity and (self.binding==rid or self.binding=='baseline')
        if self.fail_inspect:
            binding['challenge']='0'*64
        return {**binding,'schema':'managed-helper-observation@1','installed':(self.slot(identity)/'data').is_file(),
                'active':active,'checks':{'live':'pass','functional':'pass'} if active and self.total is not None else {},'terminal':'none'}

    def close(self):
        self.closed.set();self.thread.join(timeout=3)
        self.stop()


class HostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = Path(shutil.which('node')).resolve()
        info = source.stat()
        if info.st_uid in (0, os.geteuid()) and not (info.st_mode & 0o022):
            cls.runtime = source
            return
        # Shared tool caches can be group-writable; container runtimes can have a mapped owner.
        # Use a private owned copy instead of changing the cache or relaxing operator policy.
        folder = tempfile.TemporaryDirectory(prefix='fixture-runtime-',dir=HERE)
        cls.addClassCleanup(folder.cleanup)
        cls.runtime = Path(folder.name) / 'node'
        shutil.copyfile(source,cls.runtime)
        cls.runtime.chmod(0o500)

    def setUp(self):
        folder=tempfile.TemporaryDirectory(prefix='managed-check-',dir=HERE)
        self.addCleanup(folder.cleanup)
        self.home=Path(folder.name)
        for name in ('assets','state','grants'):
            (self.home/name).mkdir(mode=0o700)
        self.target={'schema':'deploy-target@1','target':'test-target','environment':'local-fixture','repositoryId':'forge:example',
                     'authorityRef':'private-local-admin','adapterRef':'pending-pin','acceptanceChecks':['live','functional'],'rollback':True}
        self.baseline=self.asset('baseline',b'{"x":6,"y":7}','a')
        self.candidate=self.asset('candidate',b'{"x":9,"y":19}','b')
        self.supervisor=ExistingTestSupervisor(self.home,self.baseline,(self.home/'assets/baseline').read_bytes())
        self.addCleanup(self.supervisor.close)
        executable,pin=self.supervisor.helper()
        self.target['adapterRef']='managed-exec:'+pin
        config={'schema':'managed-local-target@1','target':self.target,'helper':{'file':str(executable),'sha256':pin},
                'stateDirectory':str(self.home/'state'),'grantsDirectory':str(self.home/'grants'),
                'assetsDirectory':str(self.home/'assets'),'baseline':self.baseline,'helperTimeoutSeconds':1,'nodeRuntime':str(self.runtime)}
        self.cfg=owned(self.home/'target.json',canonical(config))
        self.assertEqual(self.cli('initialize')['phase'],'initialized')

    def asset(self,name,data,revision):
        owned(self.home/'assets'/name,data)
        return {'repositoryId':'forge:example','revision':revision*40,'digest':{'algorithm':'sha256','value':sha(data)}}

    def grant(self,key,identity=None,asset='candidate',operation='deploy',generation=0):
        row={'schema':'managed-local-grant@1','grantId':key,
             'intent':{'target':self.target['target'],'manifestDigest':sha(canonical(self.target)),'operation':operation,
                'origin':{'issuer':'synthetic-local','repositoryId':'forge:control','eventId':key},'artifact':identity or self.candidate,
                'generation':generation,'issuedAt':int(time.time())-1,'expiresAt':int(time.time())+120},
             'bundle':{'file':asset,'byteLength':(self.home/'assets'/asset).stat().st_size,
                       'sourceDigest':{'algorithm':'sha256','value':sha((self.home/'assets'/asset).read_bytes())}}}
        return owned(self.home/'grants'/(key+'.json'),canonical(row))

    def cli(self, *argv, expected=0):
        out=subprocess.run([PYTHON,'-I','-B',str(HERE/'once.py'),'--config',str(self.cfg),*argv],
            timeout=8,capture_output=True,check=False)
        self.assertEqual(out.returncode,expected,(out.stdout,out.stderr))
        self.assertEqual(out.stderr,b'')
        return json.loads(out.stdout)

    def test_install_switch_separate_acceptance_then_exact_existing_rollback(self):
        self.grant('forward')
        first=self.cli('apply','forward')
        rid=first['requestId']
        self.assertEqual((first['phase'],first['attemptedWriteRequests']),('switched',2))
        before=list(self.supervisor.calls)
        ledger=self.home/'state/ledger.sqlite3'
        ledger_before=ledger.read_bytes()
        self.assertEqual(self.cli('status',rid)['phase'],'switched')
        self.assertEqual(ledger.read_bytes(),ledger_before)
        self.assertEqual(self.cli('apply','forward')['disposition'],'readback-only')
        self.assertEqual(self.supervisor.calls,before)
        self.supervisor.fail_inspect=True
        no_evidence=self.cli('observe',rid,expected=2)
        self.assertEqual((no_evidence['phase'],no_evidence['readback'],no_evidence['writeRequests']),('switched','unconfirmed',0))
        self.assertEqual(ledger.read_bytes(),ledger_before)
        self.supervisor.fail_inspect=False
        self.assertEqual(self.cli('observe',rid)['phase'],'switched')
        self.supervisor.probe(28)
        self.assertEqual(self.cli('observe',rid)['phase'],'accepted')
        self.grant('wrong-rollback',self.candidate,operation='rollback',generation=1)
        self.assertEqual(self.cli('apply','wrong-rollback',expected=1)['code'],'ALREADY_CURRENT_NO_DISPATCH')
        self.grant('authorized-rollback',self.baseline,'baseline','rollback',1)
        back=self.cli('apply','authorized-rollback')
        self.assertEqual(back['phase'],'switched')
        self.supervisor.probe(13)
        self.assertEqual(self.cli('observe',back['requestId'])['phase'],'accepted')
        self.assertEqual(self.supervisor.started,3)
        self.assertEqual(self.supervisor.stopped,2)
        self.assertEqual(self.supervisor.active,self.baseline)

    def test_process_exits_between_activation_and_ledger_commit(self):
        self.grant("interrupted")
        # A real claimant process dies after receiving the activation response.
        # Its existing supervisor remains live and is the only owner of the child.
        program = """
import os, sys
sys.path.insert(0, sys.argv.pop(1))
import once
record = once.Operator.record
def interrupt(self, ledger, rid, intent, phase, *rest):
    if phase == "switched":
        os._exit(75)
    return record(self, ledger, rid, intent, phase, *rest)
once.Operator.record = interrupt
sys.exit(once.main())
"""
        result = subprocess.run([PYTHON, "-I", "-B", "-c", program, str(HERE), "--config",
                                 str(self.cfg), "apply", "interrupted"], timeout=8, capture_output=True)
        self.assertEqual(result.returncode, 75, result.stderr)
        rid = self.supervisor.binding
        self.assertEqual(self.cli("status", rid)["phase"], "installed")
        self.assertEqual(self.cli("apply", "interrupted")["disposition"], "readback-only")
        self.supervisor.fail_inspect = True
        self.assertEqual(self.cli("observe", rid, expected=2)["readback"], "unconfirmed")
        self.grant("competing")
        self.assertEqual(self.cli("apply", "competing", expected=1)["code"], "ACTIVE_REQUEST_REQUIRES_READBACK")
        self.supervisor.fail_inspect = False
        self.supervisor.probe(28)
        self.assertEqual(self.cli("observe", rid)["phase"], "accepted")
        self.assertEqual([v for v, _ in self.supervisor.calls if v != "inspect"], ["install", "activate"])

    def test_activate_timeout_keeps_original_and_later_read_only_observation_recovers(self):
        self.grant('delayed')
        self.supervisor.lose_activation_ack=True
        result=self.cli('apply','delayed',expected=2)
        rid=result['requestId']
        self.assertEqual((result['phase'],result['recovery'],result['attemptedWriteRequests']),('observe-only','read-original-only',2))
        self.assertEqual(self.cli('status',rid,expected=2)['phase'],'observe-only')
        self.assertEqual(self.cli('apply','delayed',expected=2)['disposition'],'readback-only')
        self.assertTrue(self.supervisor.handled.wait(timeout=2))
        self.supervisor.probe(28)
        status=self.cli('observe',rid)
        self.assertEqual((status['phase'],status['writeRequests']),('accepted',0))
        verbs=[verb for verb,request in self.supervisor.calls if request==rid and verb!='inspect']
        self.assertEqual(verbs, ['install','activate'])

    def test_wrong_approval_permissions_and_changed_bytes_refuse_before_effect(self):
        first=self.grant('not-approved')
        first.chmod(0o644)
        self.assertEqual(self.cli('apply','not-approved',expected=1)['code'],'PROTECTED_FILE_REQUIRED')
        self.grant('changed-asset')
        old=(self.home/'assets/candidate').read_bytes()
        owned(self.home/'assets/candidate',b'X'+old[1:])
        self.assertEqual(self.cli('apply','changed-asset',expected=1)['code'],'ARTIFACT_VERIFICATION_REFUSED')
        self.assertEqual(self.supervisor.started,1)
        self.assertFalse(any(verb in ('install','activate') for verb,_ in self.supervisor.calls))

    def test_actual_other_active_service_cannot_be_replaced_using_old_binding(self):
        self.grant('stale-active')
        other = self.asset('separately-managed', b'{"x":16,"y":4}', 'c')
        self.supervisor.make_slot(other,(self.home/'assets/separately-managed').read_bytes())
        self.supervisor.start(other,'separate-approved-operation')
        starts = self.supervisor.started
        result=self.cli('apply','stale-active',expected=2)
        self.assertEqual((result['phase'],result['code']),('observe-only','HELPER_ACK_UNCONFIRMED'))
        self.assertEqual(self.supervisor.started,starts)
        self.assertFalse(any(verb=='activate' for verb,_ in self.supervisor.calls))
        self.assertEqual(self.supervisor.active,other)

    def test_wrong_helper_challenge_cannot_promote_install_or_send_activate(self):
        self.grant('invalid-observation')
        self.supervisor.fail_inspect=True
        result=self.cli('apply','invalid-observation',expected=2)
        self.assertEqual((result['phase'],result['code']),('observe-only','HELPER_RECEIPT_MISMATCH'))
        self.assertEqual(self.supervisor.started,1)
        self.assertFalse(any(verb=='activate' for verb,_ in self.supervisor.calls))


if __name__=='__main__':
    unittest.main()
