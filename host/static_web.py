"""Installed Web bindings for one page or an exact flat profile. Source review and business probes are external."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile

from host.delivery import binding
from host.native_archive import project_members
from host.once import send_local
from protocol.deploy_protocol import SHA, canonical, digest, matches, need, shape

DRIVER = Path(__file__).resolve().parents[1] / "artifacts/adapters/static-web/receiver.mjs"


class StaticWeb:
    kind = "application"
    profile = None

    def __init__(self, *, root, runtime, url, acceptance, archive):
        self.root, self.runtime, self.url = root, runtime, url
        self.acceptance, self.archive = acceptance, archive

    def call(self, intent, verb, **args):
        packet = dict(root=str(self.root), operation=verb, args=args)
        if self.profile is not None:
            packet["profile"] = self.profile
        return send_local([str(self.runtime), str(DRIVER)], packet, self.root,
                          timeout=intent["plan"]["policy"]["timeoutSeconds"])

    def page(self, intent):
        plan, asset = intent["plan"], intent["artifact"]
        pins = {"index.html": asset["digest"]["value"]}
        review = dict(repositoryId=asset["repositoryId"], revision=asset["revision"], files=pins)
        need(digest(review) == plan["reviewSha256"] and sha256(self.archive).hexdigest() == plan["transportSha256"],
             "STATIC_SOURCE_MISMATCH")
        return project_members(self.archive, pins)["index.html"]

    def verify(self, intent):
        return bool(self.page(intent)) and callable(self.acceptance)

    def install(self, intent, checkpoint):
        page = self.page(intent)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "index.html"
            path.write_bytes(page)
            self.call(intent, "install", artifact=str(path), byteLength=len(page),
                      digest=intent["artifact"]["digest"]["value"])

    def installed(self, intent):
        pin = intent["artifact"]["digest"]
        return self.call(intent, "read", target=pin["value"])["digest"] == pin

    def activate(self, intent, checkpoint, *, reauthorize):
        previous = checkpoint["previous"]
        reauthorize()
        self.call(intent, "select", operation=intent["operation"],
                  target=intent["artifact"]["digest"]["value"], expectedCurrent=checkpoint["active"]["digest"]["value"],
                  previous=previous["digest"]["value"] if previous else None)

    def inspect(self, intent, challenge):
        pin = intent["artifact"]["digest"]
        observed = self.call(intent, "observe", target=pin["value"], url=self.url)
        self._check_http(intent, observed)
        proof = self.acceptance(intent, binding(intent, challenge))
        if self.profile is not None:
            # The same HTML can pass on a different selection during the
            # business check. Re-read the selected slot and all of its files.
            need(self.call(intent, "current") == pin["value"], "SELECTION_DRIFT")
        need("health" not in proof["checks"], "DUPLICATE_HEALTH_OBSERVER")
        return dict(proof, checks={**proof["checks"], "health": "pass"})

    def _check_http(self, intent, observed):
        pin = intent["artifact"]["digest"]
        need(observed["schema"] == "static-web-observation@1" and observed["httpStatus"] == 200
             and observed["htmlDigest"] == pin and observed["current"] == pin["value"], "WEB_NOT_OBSERVED")


class StaticWebBundle(StaticWeb):
    """The installed operator owns the profile, URL and independently reviewed manifest."""

    def __init__(self, *, profile, manifest, **kwargs):
        super().__init__(**kwargs)
        need(type(profile) in (list, tuple) and 2 <= len(profile) <= 16
             and all(type(n) is str for n in profile) and len(set(profile)) == len(profile)
             and "index.html" in profile, "INVALID_STATIC_PROFILE")
        self.profile = tuple(sorted(profile))
        self.manifest = json.loads(canonical(manifest))

    def _checked_manifest(self, intent):
        asset, rows = intent["artifact"], self.manifest
        need(type(rows) is list and len(rows) == len(self.profile)
             and all(shape(r, {"byteLength", "name", "sha256"}) and r["name"] == name
                     and type(r["byteLength"]) is int and r["byteLength"] > 0 and matches(SHA, r["sha256"])
                     for name, r in zip(self.profile, rows))
             and sum(r["byteLength"] for r in rows) <= 2 * 1024 * 1024, "INVALID_BUNDLE_MANIFEST")
        review = dict(repositoryId=asset["repositoryId"], revision=asset["revision"], files=rows)
        need(digest(review) == intent["plan"]["reviewSha256"]
             and digest(rows) == asset["digest"]["value"], "STATIC_SOURCE_MISMATCH")
        return rows

    def _members(self, intent):
        rows = self._checked_manifest(intent)
        need(sha256(self.archive).hexdigest() == intent["plan"]["transportSha256"], "STATIC_SOURCE_MISMATCH")
        files = project_members(self.archive, {r["name"]: r["sha256"] for r in rows})
        need(all(len(files[r["name"]]) == r["byteLength"] for r in rows), "BUNDLE_LENGTH_CHANGED")
        return files

    def verify(self, intent):
        # The same JS constructor checks the installed profile and the active
        # directory before admission, including on a file-profile change.
        self.call(intent, "current")
        return bool(self._members(intent)) and callable(self.acceptance)

    def install(self, intent, checkpoint):
        files = self._members(intent)
        if checkpoint is not None:
            need(self.call(intent, "current") == checkpoint["active"]["digest"]["value"], "SELECTION_DRIFT")
        with tempfile.TemporaryDirectory() as temp:
            for index, name in enumerate(self.profile):
                (Path(temp) / str(index)).write_bytes(files[name])
            (Path(temp) / "manifest.json").write_text(canonical(self.manifest), encoding="ascii")
            self.call(intent, "install", directory=temp, digest=intent["artifact"]["digest"]["value"])

    def installed(self, intent):
        rows = self._checked_manifest(intent)
        pin = intent["artifact"]["digest"]["value"]
        return self.call(intent, "read", target=pin) == dict(digest=pin, manifest=rows)

    def _check_http(self, intent, observed):
        pin = intent["artifact"]["digest"]
        rows = self._checked_manifest(intent)
        expected = dict(schema="static-web-bundle-observation@1", current=pin["value"], httpStatus=200,
                        manifestDigest=pin, fileCount=len(rows), byteLength=sum(r["byteLength"] for r in rows))
        need(canonical(observed) == canonical(expected), "WEB_BUNDLE_NOT_OBSERVED")
