"""Disposable local product fixture for the existing Delivery/NativeSlots.

Only generated data-only pages and fixed local worker code. No real issuer,
provider, arbitrary service path, network beyond a local loopback, or live host.
"""
import base64
import copy
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import secrets
import select
import shutil
import subprocess
import sys

from host.delivery import Delivery, reference, request_id, binding
from host.native_slots import NativeSlots
from protocol.deploy_protocol import Ledger, canonical, digest, manifest, need
from demo.receiver import DEFAULT_POLICY

KEYPAIR = """
const c=require('node:crypto');
const k=c.generateKeyPairSync('ed25519');
process.stdout.write(JSON.stringify({
  publicKey:k.publicKey.export({type:'spki',format:'pem'}),
  privateKey:k.privateKey.export({type:'pkcs8',format:'pem'})
}));
"""
SIGN_WITH = """
const c=require('node:crypto'),fs=require('node:fs');
const {message,privateKey}=JSON.parse(fs.readFileSync(0,'utf8'));
process.stdout.write(JSON.stringify(c.sign(null,Buffer.from(message),c.createPrivateKey(privateKey)).toString('base64')));
"""
VERIFY = """
const fs=require('node:fs'), c=require('node:crypto');
const {message,signature,publicKey}=JSON.parse(fs.readFileSync(0,'utf8'));
const key=c.createPublicKey(publicKey), sig=Buffer.from(signature,'base64');
process.stdout.write(JSON.stringify(key.asymmetricKeyType==='ed25519'&&sig.length===64&&
  sig.toString('base64')===signature&&c.verify(null,Buffer.from(message),key,sig)));
"""


def node(script, data):
    runtime = shutil.which("node")
    need(runtime is not None, "FIXTURE_NODE_REQUIRED")
    result = subprocess.run([runtime, "-e", script], input=canonical(data), text=True,
                            capture_output=True, check=True, timeout=10, env={"LANG":"C.UTF-8"})
    return json.loads(result.stdout)


CHILD = """
import hashlib,json,os,secrets,sys,threading
from http.server import BaseHTTPRequestHandler,HTTPServer
from pathlib import Path
def enc(o): return json.dumps(o,sort_keys=True,separators=(',',':'))
def h(o): return hashlib.sha256(enc(o).encode()).hexdigest()
profile=json.loads(Path(sys.argv[1]).read_text())
package={p.name:p.read_text() for p in Path.cwd().iterdir()}
meta=json.loads(package['package.json'])
config=json.loads(Path(sys.argv[2]).read_text())
actual=dict(profile,artifact=dict(repositoryId=meta['repositoryId'],revision=meta['revision'],
    digest=dict(algorithm='sha256',value=h(package))),version=meta['version'],tree=meta['tree'],
    configSha256=h(config),
    migrationSha256=meta['migrationSha256'],
    instanceSha256=h([os.getpid(),secrets.token_hex(24)]))
page=package['page'].encode('utf-8')
class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path!='/':
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type','text/html; charset=utf-8')
        self.send_header('Content-Length',str(len(page)))
        self.send_header('Cache-Control','max-age='+str(config['maxAgeSeconds']))
        self.end_headers()
        self.wfile.write(page)
    def log_message(self,*args): pass
server=HTTPServer(('127.0.0.1',0),Page)
thread=threading.Thread(target=server.serve_forever,args=(.05,),daemon=True)
thread.start()
print(enc(dict(loopbackPort=server.server_port)),flush=True)
try:
    for line in sys.stdin:
        print(enc(dict(json.loads(line),activation=actual)),flush=True)
finally:
    server.shutdown()
    thread.join()
    server.server_close()
"""


def synthetic_admission(target,intent,question,*,now=150,cost=None):
    return dict(question,schema="delivery-admission@1",namespace="synthetic-fixture",
                capacity=dict(profileRef=target["capacityRef"],evidenceSha256=digest("fixture capacity"),
                    sample=dict(at=now,target=target["target"],generation=intent["generation"],
                        activationSha256=intent["plan"]["expectedActivationSha256"],trusted=True,
                        cpuBusyPermille=100,ioBusyPermille=100,availableMemory=1000,availableDisk=1000,
                        availableInodes=1000,activeJobs=0,queueDepth=0),
                    limits=dict(maxAge=20,maxCpuBusyPermille=500,maxIOBusyPermille=500,memoryFloor=100,
                        diskFloor=100,inodeFloor=100,maxJobs=1,maxQueueDepth=0),
                    demand=dict(peakMemory=100,peakDisk=100,peakInodes=100)),
                cost=cost if cost is not None else dict(kind="no-cost",proofSha256=digest("known-zero fixture"),worstMicros=0))


class SyntheticAuthority:
    """One ephemeral local signer per fixture. No operator keys or issuer trust."""

    def __init__(self, kind):
        self.key = node(KEYPAIR, {})
        self.key_pin = hashlib.sha256(self.key["publicKey"].encode()).hexdigest()
        prefix, adapter = ("site", "static-fixture") if kind == "application" else (kind, kind + "-fixture")
        self.target = dict(schema="deploy-target@2", target=prefix + "-" + secrets.token_hex(8),
                           environment="sandbox", repositoryId="repo:" + secrets.token_hex(6),
                           authorityRef="operator-test", authorityKeySha256=self.key_pin, adapterRef=adapter, kind=kind,
                           capacityRef="fixture-capacity", costScopeRef=None,
                           resourceRefs=["resource-" + secrets.token_hex(8)], providerRefs=["fixture-eval"],
                           operations=["deploy", "rollback", "configure", "restart"],
                           acceptanceChecks=["health"], rollback=True)
        self.authority = {}
        self.settings = dict(DEFAULT_POLICY, schema="delivery-policy@2", optionalChecks=[],
                             evaluation=dict(mode="off", location="none", providerRef=None,
                                             planSha256=None, expectedTotal=None))

    def sign(self, intent, *, wrong=False):
        key = node(KEYPAIR, {}) if wrong else self.key
        signature = node(SIGN_WITH, {"message": canonical(intent), "privateKey": key["privateKey"]})
        self.authority[request_id(intent)] = signature

    def authorize(self, target, intent, rid):
        if target != self.target:
            return False
        return self.verify_intent(target, intent, self.authority.get(rid), self.key["publicKey"])

    @staticmethod
    def verify_intent(target, intent, signature, public_key):
        """Read-only verification works after discarding the synthetic private key."""
        pin = hashlib.sha256(public_key.encode()).hexdigest()
        if not signature or pin != target["authorityKeySha256"] or not node(VERIFY, {
                "message": canonical(intent), "signature": signature, "publicKey": public_key}):
            return False
        return dict(schema="deploy-authorization@1", authorityRef=target["authorityRef"],
                    intentSha256=digest(intent), statementSha256=digest(intent),
                    signatureSha256=hashlib.sha256(base64.b64decode(signature)).hexdigest(), keySha256=pin,
                    signatureVerified=True, namespace="synthetic-fixture")


class Fixture(SyntheticAuthority):
    """Installed synthetic adapter plus separate running-process reader.

    All package parameters chosen after engine bytes are read. Actual version,
    source and config come from child-opened bytes, not desired intent.
    """
    protocol_version = 2
    kind = "application"

    def __init__(self, root, *, ledger_path=None):
        super().__init__(self.kind)
        self.root = root
        self.slots_root = root / "slots"
        self.slots_root.mkdir(mode=0o700)
        self.slots = NativeSlots(self.slots_root, ("package.json", "page"), lambda files: None, lambda: None)
        self.config = root / "config.json"
        self.scope = root / "scope.json"
        self.child = None
        self.loopback_port = None
        self.starts = 0
        self.installs = 0
        self.material = {}
        self.material_config = {}
        self.rollback_reviews = {}
        self.db = Ledger(ledger_path or root / "ledger.sqlite3")
        self.receiver = Delivery(self.db, self.target, self.authorize, clock=lambda: 150,
                                 activation_reader=self.read_actual, admission_reader=self.admission)
        try:
            baseline = self.candidate(0, None)
            self.baseline = baseline
            self.install(baseline, None)
            self.slots._select(baseline["artifact"]["digest"]["value"])
            self._start(baseline, 0)
            self.sign(baseline)
            actual = self.read_actual(binding(baseline, secrets.token_hex(32)))["activation"]
            need(self.http_readback(baseline)["matched"], "BASELINE_HTTP_UNCONFIRMED")
            self.db.enroll_fixture(self.target, baseline["artifact"], verified_baseline=True, baseline=baseline,
                                   activation=actual, baseline_authorization=self.authorize(self.target, baseline, request_id(baseline)))
        except BaseException:
            self.close()
            raise

    def admission(self,target,intent,question):
        return synthetic_admission(target,intent,question)

    def candidate(self, event, checkpoint, *, old=None, configure=False, restart=False, settings=None):
        if old is None:
            meta = dict(repositoryId=self.target["repositoryId"], revision=secrets.token_hex(20),
                        tree=secrets.token_hex(20), version=f"{secrets.randbelow(1000)+10}.{secrets.randbelow(1000)}.{event}",
                        migrationSha256=digest("no migration"))
            package = {"package.json": canonical(meta), "page": "<!doctype html><title>fixture-" + secrets.token_hex(24) + "</title>"}
            package_digest = digest(package)
            cfg = dict(maxAgeSeconds=secrets.randbelow(3600))
            source = dict(reviewSha256=digest(meta), transportSha256=digest(["transport", package]),
                          releaseProofSha256=digest(["release-proof", meta["revision"]]))
            self.material[package_digest] = package
        else:
            plan = old["plan"]
            package_digest = old["artifact"]["digest"]["value"]
            meta = json.loads(self.material[package_digest]["package.json"])
            cfg = self._config(old)
            need(cfg is not None, "FIXTURE_CONFIG")
            if configure:
                cfg = dict(maxAgeSeconds=(cfg["maxAgeSeconds"] + 47) % 3600)
                need(digest(cfg) != plan["configSha256"], "FIXTURE_CONFIG")
            source = {k: plan[k] for k in ("reviewSha256", "transportSha256", "releaseProofSha256")}
        self.material_config[digest(cfg)] = cfg
        asset = dict(repositoryId=meta["repositoryId"], revision=meta["revision"],
                     digest=dict(algorithm="sha256", value=package_digest))
        return dict(target=self.target["target"], manifestDigest=manifest(self.target),
                    operation="configure" if configure else "restart" if restart else "deploy",
                    origin=dict(issuer="fixture", repositoryId="control:example", eventId=str(event)),
                    generation=checkpoint["generation"] if checkpoint else 0, issuedAt=100, expiresAt=200,
                    artifact=asset, plan=dict(schema="delivery-plan@2", kind=self.kind, version=meta["version"],
                        tree=meta["tree"], configSha256=digest(cfg), migrationSha256=meta["migrationSha256"],
                        rollbackSha256=digest("reviewed rollback"), expectedActivationSha256=(
                            digest(checkpoint["activation"]) if checkpoint else None),
                        policy=copy.deepcopy(settings or self.settings), **source))

    def _config(self, intent):
        """Snapshot the sole HTTP setting before checking the signed digest."""
        pin = intent["plan"]["configSha256"]
        source = self.material_config.get(pin)
        if type(source) is not dict or set(source) != {"maxAgeSeconds"}:
            return None
        cfg = source.copy()
        seconds = cfg["maxAgeSeconds"]
        if type(seconds) is int and 0 <= seconds < 3600 and digest(cfg) == pin:
            return cfg
        return None

    def verify(self, intent):
        package = self.material.get(intent["artifact"]["digest"]["value"])
        if package is None or self._config(intent) is None:
            return False
        meta = json.loads(package["package.json"])
        p = intent["plan"]
        return (digest(package) == intent["artifact"]["digest"]["value"] and
                digest(meta) == p["reviewSha256"] and digest(["transport", package]) == p["transportSha256"]
                and all(p[k] == meta[k] for k in ("version", "tree", "migrationSha256"))
                and meta["repositoryId"] == intent["artifact"]["repositoryId"] == self.target["repositoryId"]
                and intent["artifact"]["revision"] == meta["revision"]
                and digest(["release-proof", meta["revision"]]) == p["releaseProofSha256"])

    def review_rollback(self, intent):
        checkpoint = self.checkpoint()
        prior = self.db.rollback_activation(self.target, checkpoint, intent)
        evidence = dict(fromActivationSha256=digest(checkpoint["activation"]),
                        toActivationSha256=digest(prior), compatible=True)
        key = digest(evidence)
        self.rollback_reviews[key] = canonical(evidence)
        intent["plan"]["rollbackSha256"] = key

    def verify_rollback(self, intent, checkpoint, prior):
        key = intent["plan"]["rollbackSha256"]
        raw = self.rollback_reviews.get(key)
        if raw is None:
            return None
        report = json.loads(raw)
        if (digest(report) != key or report["fromActivationSha256"] != digest(checkpoint["activation"]) or
                report["toActivationSha256"] != digest(prior)):
            return None
        return dict(report, rollbackSha256=key)

    def install(self, intent, checkpoint):
        need(self.verify(intent), "WRONG_PACKAGE")
        self.slots.install(self.material[intent["artifact"]["digest"]["value"]], intent["artifact"]["digest"]["value"])
        self.installs += 1

    def installed(self, intent):
        return self.verify(intent) and digest(self.slots.read_files(intent["artifact"]["digest"]["value"])) == intent["artifact"]["digest"]["value"]

    def _start(self, intent, generation, *, frozen=None):
        cfg = self._config(intent) if frozen is None else frozen
        need(cfg is not None and digest(cfg) == intent["plan"]["configSha256"], "FIXTURE_CONFIG")
        self.config.write_text(canonical(cfg))
        self.scope.write_text(canonical(dict(schema="deploy-activation@1", target=self.target["target"],
                        manifestDigest=manifest(self.target), environment=self.target["environment"],
                        kind=self.kind, generation=generation)))
        self.stop()
        self.child = subprocess.Popen([sys.executable, "-I", "-B", "-c", CHILD, str(self.scope), str(self.config)],
                        cwd=self.slots_root / self.slots.current(), text=True, stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={"LANG": "C.UTF-8"})
        self.starts += 1
        need(select.select([self.child.stdout],[],[],2)[0],"NO_HTTP_START")
        announced=json.loads(self.child.stdout.readline())
        need(type(announced) is dict and set(announced)=={"loopbackPort"}
             and type(announced["loopbackPort"]) is int and 1<=announced["loopbackPort"]<=65535,
             "NO_HTTP_START")
        self.loopback_port=announced["loopbackPort"]

    def stop(self):
        if self.child:
            self.child.stdin.close()
            try:
                self.child.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.child.kill()
                self.child.wait()
            self.child.stdout.close()
            self.child = None
            self.loopback_port = None

    def activate(self, intent, checkpoint, *, reauthorize):
        frozen = self._config(intent)
        need(frozen is not None, "FIXTURE_CONFIG")

        def recheck():
            need(reauthorize() is None, "AUTHORIZATION_CHANGED")
            need(self._config(intent) == frozen, "FIXTURE_CONFIG")

        self.slots.select_installed(checkpoint["active"]["digest"]["value"],
                                    intent["artifact"]["digest"]["value"], reauthorize=recheck)
        self._start(intent, checkpoint["generation"] + 1, frozen=frozen)

    def configure(self, intent, checkpoint, *, reauthorize):
        reauthorize()
        self._start(intent, checkpoint["generation"] + 1)

    restart = configure

    def read_actual(self, question):
        self.child.stdin.write(canonical(question) + "\n")
        self.child.stdin.flush()
        need(select.select([self.child.stdout], [], [], 2)[0], "NO_CHILD_RESPONSE")
        return json.loads(self.child.stdout.readline())

    def http_readback(self, intent):
        page=self.material[intent["artifact"]["digest"]["value"]]["page"].encode("utf-8")
        cfg = self._config(intent)
        connection=HTTPConnection("127.0.0.1",self.loopback_port,timeout=2)
        try:
            connection.request("GET","/")
            reply=connection.getresponse()
            raw=reply.read(24577)
            matched=(reply.status==200 and reply.getheader("Content-Length")==str(len(page)) and raw==page
                     and cfg is not None and reply.getheader("Cache-Control") == f"max-age={cfg['maxAgeSeconds']}")
            return dict(status=reply.status,bodySha256=hashlib.sha256(raw).hexdigest(),matched=matched)
        finally:
            connection.close()

    def inspect(self, intent, challenge):
        actual = self.read_actual(binding(intent, challenge))["activation"]
        observed=self.http_readback(intent)
        return dict(binding(intent, challenge), activationSha256=digest(actual),
                    matched=self.child.poll() is None and observed["matched"],
                    checks={"health": "pass" if observed["matched"] else "fail"}, terminal=False)

    def checkpoint(self):
        return self.db.checkpoint(self.target)

    def launch(self, intent):
        self.sign(intent)
        return self.receiver.receive(reference(intent), intent, self)

    def settle(self, intent):
        self.launch(intent)
        return self.receiver.collect(request_id(intent), self)

    def close(self):
        self.stop()
        self.db.close()
