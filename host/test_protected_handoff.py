"""Two synthetic control-plane identities. No enrollment, receiver or deployment."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import os
from subprocess import TimeoutExpired
from threading import Barrier, Lock
from unittest.mock import Mock, patch

from demo.local_delivery import KEYPAIR, SIGN_WITH, VERIFY, SyntheticAuthority, node
from demo.receiver import intent_for
from host.delivery import Delivery, reference
from host.github_registration import QUEUE
from host.native_slots import NativeSlots
from host.protected_handoff import continue_handoff, read_handoff, signing_scope
from host.receiver_queue import fetch_request
from host.test_github_registration import ControlCheckout
from protocol.deploy_protocol import Block, Ledger, canonical, digest, manifest, need, shape


class ProtectedHandoff(ControlCheckout):
    def setUp(self):
        super().setUp()
        for owner, name in ((Ledger, "claim"), (Delivery, "receive"), (NativeSlots, "install"),
                            (NativeSlots, "select_installed")):
            forbidden = self.enterContext(patch.object(owner, name, side_effect=AssertionError(name)))
            self.addCleanup(forbidden.assert_not_called)
        self.issuer = SyntheticAuthority("application")
        self.target, self.public_key = self.issuer.target, self.issuer.key["publicKey"]
        self.sign = Mock(wraps=self.issuer.sign)
        self.observer = node(KEYPAIR, {})
        self.lock = Lock()
        self.now = 150
        asset = dict(repositoryId=self.target["repositoryId"], revision="a"*40,
                     digest=dict(algorithm="sha256", value=digest("example")))
        intent = intent_for(self.target, 2, asset, "application", "review", b"archive", generation=3,
                            settings=dict(self.issuer.settings, freshnessSeconds=20))
        intent["origin"] = dict(issuer="github-issue", repositoryId="github:42", eventId="2")
        intent["plan"].update(schema="delivery-plan@2", version="4.0", tree="b"*40,
                              expectedActivationSha256=digest("active"), releaseProofSha256=digest("source"),
                              configSha256=digest("config"), migrationSha256=digest("db"), rollbackSha256=digest("prior"))
        self.packet = reference(intent)
        self.rid = self.packet["requestId"]
        self.registration = dict(intent=intent, runId=21, runAttempt=2, approved=True)
        self.proof = dict(reference=deepcopy(self.packet), runId=21, runAttempt=2, target=self.target["target"],
                          manifestDigest=intent["manifestDigest"], artifact=deepcopy(asset), generation=3,
                          activationSha256=digest("active"), result="pass", observedAt=145,
                          evidenceSha256=digest("independent checks"))
        self.attest()

    def attest(self):
        self.signature = node(SIGN_WITH, dict(privateKey=self.observer["privateKey"], message=canonical(self.proof)))

    def verified_preflight(self, rid):
        self.assertEqual(rid, self.rid)
        if self.signature is None:
            return None
        need(node(VERIFY, dict(publicKey=self.observer["publicKey"], signature=self.signature,
                               message=canonical(self.proof))), "UNTRUSTED_PREFLIGHT")
        return self.proof

    def sign_once(self, rid, scope):
        # Model the existing protected signer's single output. Exclusive creation
        # reserves the original before signing. An empty output remains uncertain.
        with self.lock:
            if (self.home / rid).exists():
                return
            current = signing_scope(self.target, self.packet, self.registration, self.verified_preflight(rid), self.now)
            need(current == scope, "SIGNING_SCOPE_CHANGED")
            with (self.home / rid).open("xb") as receipt:
                os.fsync(receipt.fileno())
                directory = os.open(self.home, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
                intent = self.registration["intent"]
                self.sign(intent)
                row = dict(intent=intent, signature=self.issuer.authority[rid], scopeSha256=scope)
                receipt.write(canonical(row).encode())
                receipt.flush()
                os.fsync(receipt.fileno())

    def read_status(self, rid):
        try:
            raw = (self.home / rid).read_bytes()
        except FileNotFoundError:
            return "absent"
        try:
            row = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            # The writer can still be active, or have stopped after a partial write.
            return None
        if not shape(row, {"intent", "signature", "scopeSha256"}):
            return None
        report = SyntheticAuthority.verify_intent(self.target, row["intent"], row["signature"], self.public_key)
        return dict(intent=row["intent"], verification=report)

    def advance(self, packet=None, **overrides):
        options = dict(target=self.target, resolve_registration=lambda rid: self.registration if rid == self.rid else None,
                       verified_preflight=self.verified_preflight, read_status=self.read_status,
                       sign_once=self.sign_once, clock=lambda: self.now)
        return continue_handoff(self.packet if packet is None else packet, **{**options, **overrides})

    def register(self):
        completed = self.launch()
        self.assertEqual(completed.returncode, 0)
        receipt = json.loads(completed.stdout)
        self.assertEqual((receipt["requestId"], receipt["queueCommit"]), (self.rid, self.tip()))
        self.assertEqual(self.run_git(self.remote, "show", receipt["queueCommit"] + ":request.json"),
                         canonical(self.packet))
        fetch_request(self.remote.as_uri(), QUEUE, self.home, self.clean)
        packet = json.loads((self.home / "request.json").read_bytes())
        self.assertEqual(packet, self.packet)
        return packet

    def independent_operation(self, operation):
        self.target["operations"].extend(["evaluate", "publish-release"])
        intent = self.registration["intent"]
        intent.update(operation=operation, generation=0, manifestDigest=manifest(self.target))
        intent["plan"].update(expectedActivationSha256=None, requirements={})
        if operation == "evaluate":
            intent["plan"]["policy"]["evaluation"] = dict(mode="required", location="external",
                providerRef="fixture-eval", planSha256=digest("reviewed plan"), expectedTotal=3)
        self.packet = reference(intent)
        packet = self.register()
        # The old deploy preflight is authentic but belongs to a different operation.
        with self.assertRaisesRegex(Block, "HANDOFF_PREFLIGHT_UNPROVEN"):
            self.advance(packet)
        self.sign.assert_not_called()
        self.proof.update(reference=packet, manifestDigest=intent["manifestDigest"], generation=0, activationSha256=None)
        self.attest()
        self.assertEqual(self.advance(packet), "signed")
        self.issuer.key.clear()
        self.assertEqual(read_handoff(packet, target=self.target, read_status=self.read_status), "signed")
        other = dict(intent, operation="publish-release" if operation == "evaluate" else "evaluate")
        receipt = self.home / self.rid
        row = json.loads(receipt.read_bytes())
        self.assertFalse(SyntheticAuthority.verify_intent(self.target, other, row["signature"], self.public_key))
        with self.assertRaisesRegex(Block, "HANDOFF_BINDING_CHANGED"):
            self.advance(dict(packet, intentSha256=digest(other)))
        receipt.write_text(canonical(dict(row, signature=self.signature)))
        with self.assertRaisesRegex(Block, "VERIFIED_AUTHORIZATION_REQUIRED"):
            self.advance(packet)
        self.sign.assert_called_once_with(intent)

    def test_independent_evaluation_handoff(self):
        self.independent_operation("evaluate")

    def test_independent_publication_handoff_without_eval(self):
        self.independent_operation("publish-release")

    def test_registration_first_missing_event_then_late_duplicate(self):
        packet = self.register()
        self.signature = None
        self.assertEqual(self.advance(packet), "pending")
        self.sign.assert_not_called()
        self.attest()
        self.assertEqual(self.advance(packet), "signed")  # original read, no second notification
        receipt = json.loads((self.home / self.rid).read_bytes())
        self.assertEqual(receipt["scopeSha256"], digest([self.registration, self.proof]))
        self.now = 201
        self.assertEqual(self.advance(self.register()), "signed")
        self.sign.assert_called_once()

    def test_preflight_first_loss_of_signing_ack_and_reopen_without_key(self):
        self.assertEqual(self.advance(resolve_registration=lambda _: None), "pending")
        self.sign.assert_not_called()
        def lost(rid, scope):
            self.sign_once(rid, scope)
            raise TimeoutError
        self.assertEqual(self.advance(self.register(), sign_once=lost), "signed")
        self.issuer.key.clear()
        self.issuer.authority.clear()
        self.assertEqual(read_handoff(self.packet, target=self.target, read_status=self.read_status), "signed")
        self.assertEqual(self.advance(sign_once=None, resolve_registration=None, verified_preflight=None), "signed")
        self.public_key = self.observer["publicKey"]
        with self.assertRaisesRegex(Block, "VERIFIED_AUTHORIZATION_REQUIRED"):
            self.advance()
        self.sign.assert_called_once()

    def test_competing_callbacks_and_changed_original(self):
        barrier = Barrier(2, timeout=10)
        def race(rid, scope):
            barrier.wait()
            self.sign_once(rid, scope)
        with ThreadPoolExecutor(max_workers=2) as pool:
            outcomes = list(pool.map(lambda _: self.advance(sign_once=race), range(2)))
        self.assertEqual(outcomes, ["signed", "signed"])
        self.sign.assert_called_once()
        with self.assertRaisesRegex(Block, "HANDOFF_BINDING_CHANGED"):
            self.advance(dict(self.packet, intentSha256="c"*64))

    def test_reservation_survives_unknown_effect(self):
        self.sign.side_effect = TimeoutError
        self.assertEqual(self.advance(), "unknown")
        self.assertEqual(self.advance(sign_once=None), "unknown")
        self.sign.assert_called_once()

    def test_torn_receipt_and_unavailable_status_never_repeat_signing(self):
        path = self.home / self.rid
        def interrupted(intent):
            self.assertEqual(path.read_bytes(), b"")
            self.issuer.sign(intent)
            path.write_bytes(canonical(dict(intent=intent)).encode()[:24])
            raise TimeoutExpired("synthetic signer", 1)
        self.sign.side_effect = interrupted
        self.assertEqual(self.advance(), "unknown")
        self.assertEqual(self.advance(sign_once=None), "unknown")
        self.assertEqual(self.advance(read_status=Mock(side_effect=PermissionError), sign_once=None), "unknown")
        self.assertEqual(path.stat().st_size, 24)
        self.sign.assert_called_once()

    def test_event_is_only_a_locator(self):
        with self.assertRaisesRegex(Block, "REFERENCE_INVALID"):
            self.advance(dict(self.packet, approved=True))
        with self.assertRaisesRegex(Block, "HANDOFF_BINDING_CHANGED"):
            self.advance(dict(self.packet, intentSha256="f"*64))
        self.registration["approved"] = False
        with self.assertRaisesRegex(Block, "HANDOFF_APPROVAL_REQUIRED"):
            self.advance()
        self.sign.assert_not_called()

    def test_expiry_and_revocation_at_signing_boundary(self):
        def expired(rid, scope):
            self.now = self.registration["intent"]["expiresAt"]
            self.sign_once(rid, scope)
        with self.assertRaisesRegex(Block, "HANDOFF_EVIDENCE_STALE"):
            self.advance(sign_once=expired)
        self.now = 150
        def revoked(rid, scope):
            self.registration["approved"] = False
            self.sign_once(rid, scope)
        with self.assertRaisesRegex(Block, "HANDOFF_APPROVAL_REQUIRED"):
            self.advance(sign_once=revoked)
        self.sign.assert_not_called()

    def test_reject_untrusted_stale_crossed_and_changed_evidence(self):
        self.proof["observedAt"] = 144
        with self.assertRaisesRegex(Block, "UNTRUSTED_PREFLIGHT"):
            self.advance()
        original = self.proof
        for key, value in (("observedAt", 129), ("observedAt", 151), ("result", "fail"), ("generation", 4),
                           ("runAttempt", 1), ("runId", 42), ("activationSha256", digest("other")),
                           ("target", "other"), ("artifact", dict(original["artifact"], revision="b"*40))):
            self.proof = {**original, key: value}
            self.attest()
            with self.subTest(key=key), self.assertRaisesRegex(Block, "HANDOFF_(EVIDENCE_STALE|PREFLIGHT_UNPROVEN)"):
                self.advance()
        self.proof = original
        self.attest()
        def changed(rid, scope):
            self.proof["evidenceSha256"] = digest("substituted")
            self.attest()
            self.sign_once(rid, scope)
        with self.assertRaisesRegex(Block, "SIGNING_SCOPE_CHANGED"):
            self.advance(sign_once=changed)
        self.sign.assert_not_called()
