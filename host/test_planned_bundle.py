"""One planned receiver, real flat slots and loopback traffic for every enrolled file."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from demo.adapters import WebFixture
from demo.receiver import DEFAULT_POLICY, archive
from host.delivery import request_id
from host.executor import sha
from host.once import Stop
from protocol.deploy_protocol import Block, digest


class PlannedBundle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.web = WebFixture(Path(tmp.name).resolve(), DEFAULT_POLICY, bundle=True)
        self.addCleanup(self.web.close)
        self.web.enroll()
        self.before = self.web.ledger.checkpoint(self.web.target)
        self.intent, self.adapter = self.web.candidate("b", 14)
        self.rid = request_id(self.intent)

    def test_complete_profile_replay_and_preserved_exact_return(self):
        web, adapter = self.web, self.adapter
        self.assertEqual(web.assets("a")["index.html"], web.assets("b")["index.html"])
        self.assertNotEqual(self.before["active"]["digest"], self.intent["artifact"]["digest"])
        with patch.object(web, "resource", wraps=web.resource) as request:
            self.assertEqual(web.finish(self.intent, adapter)["phase"], "accepted")
            paths = [args.args[0] for args in request.call_args_list]
            self.assertCountEqual(paths, ["/app.mjs", "/", "/style.css", "/"])
        web.reopen()
        self.assertEqual(web.receiver.status(self.rid)["latestObservation"]["checks"],
                         {"business": "pass", "health": "pass"})
        with patch.object(adapter, "call", side_effect=AssertionError) as call:
            self.assertEqual(web.receive(self.intent, adapter)["disposition"], "readback-only")
            self.assertEqual(web.receiver.collect(self.rid, adapter)["phase"], "accepted")
            call.assert_not_called()
        back, prior = web.candidate("a", 15, 1, "rollback")
        prior.archive = None
        with patch.object(prior, "install") as install:
            self.assertEqual(web.finish(back, prior)["phase"], "accepted")
            install.assert_not_called()
        self.assertEqual(web.ledger.checkpoint(web.target), dict(self.before, generation=2))
        self.assertEqual(web.receiver.status(self.rid)["selectionState"], "superseded")

    def test_wrong_missing_and_stale_http_assets_hold_same_claim_until_exact_readback(self):
        web, adapter = self.web, self.adapter
        web.submit(self.intent, adapter)
        web.reopen()
        original = web.resource
        wrong = [("/style.css", (404, "text/css", b"")),
                 ("/app.mjs", (200, "text/javascript", web.assets("a")["app.mjs"].encode())),
                 ("/style.css", (200, "text/css", b"truncated")),
                 ("/app.mjs", (200, "text/html", web.assets("b")["app.mjs"].encode()))]
        with patch.object(adapter, "install") as install, patch.object(adapter, "activate") as activate:
            for path, response in wrong:
                def resource(name):
                    return response if name == path else original(name)

                with self.subTest(path=path), patch.object(web, "resource", resource), \
                        patch.object(adapter, "acceptance") as business:
                    self.assertEqual(web.receiver.collect(self.rid, adapter)["phase"], "observe-only")
                    self.assertEqual(web.receive(self.intent, adapter)["disposition"], "readback-only")
                    business.assert_not_called()
            with self.assertRaisesRegex(Block, "ACTIVE_REQUEST_REQUIRES_READBACK"):
                web.submit(*web.candidate("b", 16))
            self.assertEqual(web.receiver.collect(self.rid, adapter)["phase"], "accepted")
            install.assert_not_called()
            activate.assert_not_called()

    def test_selector_drift_during_business_check_requires_original_readback(self):
        web, adapter = self.web, self.adapter
        web.submit(self.intent, adapter)

        def select(slot):
            link = web.root / "next"
            link.symlink_to(slot)
            link.replace(web.root / "current")

        def drift(intent, question):
            # A and B serve identical HTML, so the independent page check still passes.
            select(self.before["active"]["digest"]["value"])
            return web.acceptance(intent, question)

        with patch.object(adapter, "install") as install, patch.object(adapter, "activate") as activate:
            with patch.object(adapter, "acceptance", side_effect=drift) as business:
                self.assertEqual(web.receiver.collect(self.rid, adapter)["phase"], "observe-only")
                business.assert_called_once()
            self.assertEqual(web.ledger.checkpoint(web.target), self.before)
            web.reopen()
            self.assertEqual(web.receive(self.intent, adapter)["disposition"], "readback-only")
            select(self.intent["artifact"]["digest"]["value"])
            self.assertEqual(web.receiver.collect(self.rid, adapter)["phase"], "accepted")
            install.assert_not_called()
            activate.assert_not_called()

    def test_partial_native_evidence_or_failed_business_probe_cannot_pass(self):
        web, adapter = self.web, self.adapter
        web.submit(self.intent, adapter)
        pin = self.intent["artifact"]["digest"]
        partial = dict(schema="static-web-bundle-observation@1", current=pin["value"], httpStatus=200,
                       manifestDigest=pin, fileCount=2, byteLength=sum(r["byteLength"] for r in adapter.manifest))
        with patch.object(adapter, "call", return_value=partial):
            self.assertEqual(web.receiver.collect(self.rid, adapter)["phase"], "observe-only")

        def fail(intent, question):
            return dict(question, matched=True, terminal=True, checks={"business": {"passed": 0, "total": 1}})

        adapter.acceptance = fail
        self.assertEqual(web.receiver.collect(self.rid, adapter)["phase"], "blocked")
        self.assertEqual(web.receiver.status(self.rid)["latestObservation"]["checks"],
                         {"business": "fail", "health": "pass"})
        self.assertFalse(web.ledger.checkpoint(web.target)["accepted"])
        self.assertEqual(web.finish(*web.candidate("a", 16, 1, "rollback"))["phase"], "accepted")

    def test_bad_archive_review_and_incompatible_enrolled_profile_fail_before_claim(self):
        web, adapter = self.web, self.adapter
        files = web.assets("b")
        for payload in (dict(files, **{"style.css": "other"}), {"index.html": files["index.html"]}):
            adapter.archive = archive(payload)
            changed = dict(self.intent, plan=dict(self.intent["plan"], transportSha256=sha(adapter.archive)))
            with self.assertRaisesRegex(ValueError, "MEMBER_DIGEST_MISMATCH|MEMBER_MISSING"):
                web.submit(changed, adapter)
        fresh, bridge = web.candidate("b", 14)
        with self.assertRaisesRegex(Block, "STATIC_SOURCE_MISMATCH"):
            web.submit(dict(fresh, plan=dict(fresh["plan"], reviewSha256="e"*64)), bridge)
        shorter = ("app.mjs", "index.html")
        for field, value in (("BUNDLE", shorter), ("bundle", False)):
            with self.subTest(field=field), patch.object(web, field, value), \
                    self.assertRaisesRegex(Block, "STATIC_PROFILE_CHANGED"):
                web.candidate("b", 14)
        # The JS reader independently rejects a profile incompatible with the active slot.
        with patch.object(bridge, "profile", shorter), self.assertRaises(Stop):
            bridge.call(fresh, "current")
        self.assertEqual(web.ledger.checkpoint(web.target), self.before)
        self.assertIsNone(web.ledger.lookup(self.rid))
        self.assertEqual((web.root / "current").resolve().name, self.before["active"]["digest"]["value"])

    def test_maximum_profile_fits_existing_control_channel(self):
        # Exercise the large profile against a fresh target, never change an enrolled target.
        with tempfile.TemporaryDirectory() as tmp:
            op = WebFixture(Path(tmp).resolve(), DEFAULT_POLICY, bundle=True)
            try:
                assets = op.assets
                extras = {str(i) + "x"*124 + ".css": "a{}" for i in range(13)}
                op.BUNDLE = tuple(sorted((*op.BUNDLE, *extras)))
                op.target["adapterRef"] = "static-bundle:" + digest(op.BUNDLE)
                op.assets = lambda mark: {**assets(mark), **extras}
                intent, adapter = op.candidate("a", 11)
                self.assertTrue(adapter.verify(intent))
                adapter.install(intent, None)
                self.assertTrue(adapter.installed(intent))
            finally:
                op.close()
