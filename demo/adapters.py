"""One disposable loopback web server and a fixed, offline npm fixture."""
import base64
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import secrets
import shutil
import subprocess
import threading

from demo.receiver import HERE, Operator, archive, identity, intent_for, target
from host.delivery import assess, binding, request_id
from host.executor import sha
from host.static_web import StaticWeb, StaticWebBundle
from protocol.deploy_protocol import canonical, digest, need, required_checks


class WebFixture(Operator):
    BUNDLE = ("app.mjs", "index.html", "style.css")
    TYPES = {"index.html": "text/html", "style.css": "text/css", "app.mjs": "text/javascript"}

    def __init__(self, home, settings, *, bundle=False):
        super().__init__(home, target("fixture-web", ["health", "business"]))
        self.settings = settings
        self.root = home / "site"
        self.root.mkdir(mode=0o700)
        self.bundle = bundle
        if bundle:
            self.target["adapterRef"] = self._profile_ref()
        fixture = self

        class Page(BaseHTTPRequestHandler):
            def do_GET(self):
                status, mime, data = fixture.resource(self.path)
                self.send_response(status)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Page)
        self.thread = threading.Thread(target=self.server.serve_forever, args=(0.05,), daemon=True)
        self.thread.start()

    def resource(self, path):
        routes = {"/": "index.html"}
        if self.bundle:
            routes.update({"/app.mjs": "app.mjs", "/style.css": "style.css"})
        if path not in routes:
            return 404, "text/plain", b""
        name = routes[path]
        try:
            return 200, self.TYPES[name], (self.root / "current" / name).read_bytes()
        except FileNotFoundError:
            return 404, "text/plain", b""

    def assets(self, mark):
        if not self.bundle:
            return {"index.html": f"<!doctype html><title>Fixture {mark}</title>"}
        # The HTML intentionally stays identical across releases.
        return {"index.html": '<!doctype html><title>Fixture</title><link rel="stylesheet" href="style.css">'
                              '<script type="module" src="app.mjs"></script>',
                "style.css": f"body {{ color: #{mark * 6} }}",
                "app.mjs": f'export const version = "{mark}";'}

    def _profile_ref(self):
        return "static-bundle:" + digest(sorted(self.BUNDLE)) if self.bundle else "fixture-web"

    def candidate(self, mark, event, generation=0, operation="deploy"):
        # The resolver must not silently reinterpret even the first package.
        need(self.target["adapterRef"] == self._profile_ref(), "STATIC_PROFILE_CHANGED")
        files = self.assets(mark)
        if self.bundle:
            need(set(files) == set(self.BUNDLE), "STATIC_PROFILE_CHANGED")
        data = archive(files)
        url = f"http://127.0.0.1:{self.server.server_port}/"
        kwargs = dict(root=self.root, runtime=shutil.which("node"), url=url,
                      acceptance=self.acceptance, archive=data)
        if self.bundle:
            pins = [dict(name=n, byteLength=len(files[n].encode()), sha256=sha(files[n].encode()))
                    for n in sorted(self.BUNDLE)]
            asset = identity(mark * 40, digest(pins))
            adapter = StaticWebBundle(profile=self.BUNDLE, manifest=pins, **kwargs)
        else:
            pin = sha(files["index.html"].encode())
            pins = {"index.html": pin}
            asset = identity(mark * 40, pin)
            adapter = StaticWeb(**kwargs)
        review = dict(repositoryId=asset["repositoryId"], revision=asset["revision"], files=pins)
        intent = intent_for(self.target, event, asset, "application", review, data, settings=self.settings,
                            generation=generation, operation=operation)
        return intent, adapter

    def acceptance(self, intent, question):
        # Independent consumer reads the served page, not the adapter's local file.
        timeout = intent["plan"]["policy"]["timeoutSeconds"]
        client = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=timeout)
        try:
            client.request("GET", "/")
            response = client.getresponse()
            content = response.read(1024)
        finally:
            client.close()
        mark = intent["artifact"]["revision"][0]
        if self.bundle:
            passed = response.status == 200 and all(token in content for token in (
                b"<title>Fixture</title>", b'href="style.css"', b'type="module" src="app.mjs"'))
            matched = content == self.assets(mark)["index.html"].encode()
        else:
            passed = response.status == 200 and f"<title>Fixture {mark}</title>".encode() in content
            matched = sha(content) == intent["artifact"]["digest"]["value"]
        checks = {"business": {"passed": int(passed), "total": 1}}
        if intent["plan"]["policy"]["optionalChecks"]:
            checks["diagnostics"] = "pass" if content.startswith(b"<!doctype html>") else "fail"
        return dict(question, matched=matched,
                    checks=checks, terminal=not passed)

    def enroll(self):
        intent, web = self.candidate("a", 10)
        need(web.verify(intent), "BASELINE_SOURCE")
        web.install(intent, None)
        web.call(intent, "select", operation="deploy", expectedCurrent=None,
                 target=intent["artifact"]["digest"]["value"])
        nonce = secrets.token_hex(32)
        report = web.inspect(intent, nonce)
        results = assess(self.target, intent, report, nonce)
        need(report["matched"] and not report["terminal"] and set(results.values()) == {"pass"}
             and set(results) == required_checks(self.target, intent), "BASELINE_REJECTED")
        self.ledger.enroll_fixture(self.target, intent["artifact"], verified_baseline=True, baseline=intent)

    def close(self):
        self.server.shutdown()
        self.thread.join()
        self.server.server_close()
        super().close()


class OfflineTool:
    """Qualify only our self-contained synthetic npm CLI in a new inactive slot."""
    kind = "qualification"

    def __init__(self, home):
        self.home = home
        name, version = "example-offline-tool", "1.0.0"
        self.profile = dict(schema="npm-tool-check@1", name=name, version=version,
                            bin=name, args=["smoke"], expect={"checks": 1})
        self.data = archive({"package/package.json": canonical(dict(name=name, version=version,
                                                                   bin={name: "tool.mjs"})),
                             "package/tool.mjs": "console.log(JSON.stringify({checks: 1}))"})
        sri = "sha512-" + base64.b64encode(hashlib.sha512(self.data).digest()).decode()
        self.metadata = dict(name=name, version=version, dist=dict(integrity=sri))

    def intent(self, target, event, settings):
        review = dict(profile=self.profile, metadata=self.metadata)
        return intent_for(target, event, identity("b"*40, sha(self.data)), self.kind, review, self.data,
                          settings=settings, operation="apply")

    def verify(self, intent):
        return (intent["artifact"]["digest"]["value"] == sha(self.data) == intent["plan"]["transportSha256"]
                and intent["plan"]["reviewSha256"] == digest(dict(profile=self.profile, metadata=self.metadata)))

    def apply(self, intent):
        need(self.verify(intent), "NPM_ARTIFACT_MISMATCH")
        folder = self.home / request_id(intent)
        folder.mkdir(mode=0o700)
        (folder / "profile").write_text(canonical(self.profile))
        (folder / "metadata").write_text(canonical(self.metadata))
        (folder / "package.tgz").write_bytes(self.data)
        driver = HERE.parent / "artifacts/adapters/npm-tool/check.mjs"
        result = subprocess.run([shutil.which("node"), str(driver), "profile", "metadata", "package.tgz",
                                 sha(self.data), "inactive"], cwd=folder, env={"LANG": "C.UTF-8"},
                                timeout=intent["plan"]["policy"]["timeoutSeconds"], capture_output=True, check=True)
        need(json.loads(result.stdout) == self.receipt(intent), "QUALIFICATION_MISMATCH")

    def receipt(self, intent):
        return dict(schema="local-tool-qualification@1", status="qualified-in-isolated-slot",
                    name=self.profile["name"], version=self.profile["version"], byteLength=len(self.data),
                    digest=intent["artifact"]["digest"], checkCount=len(self.profile["expect"]))

    def inspect(self, intent, challenge):
        slot = self.home / request_id(intent) / "inactive"
        need(self.verify(intent) and json.loads((slot/"qualification.json").read_bytes()) == self.receipt(intent)
             and sha((slot/"verified.tgz").read_bytes()) == intent["artifact"]["digest"]["value"],
             "QUALIFICATION_UNCONFIRMED")
        return dict(binding(intent, challenge), matched=True, checks={"qualified": "pass"}, terminal=False)
