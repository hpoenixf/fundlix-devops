"""Each synthetic product starts with only its own signer, adapter and empty ledger."""
from contextlib import closing
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from demo.local_delivery import SyntheticAuthority, synthetic_admission
from demo.receiver import intent_for
from host.delivery import Delivery, reference
from protocol.deploy_protocol import Ledger, canonical, digest


class ProductCheckout(unittest.TestCase):
    def exercise(self, name, version, operation):
        issuer = SyntheticAuthority("application")
        target = issuer.target
        target.update(target=name, adapterRef=name + "-adapter", operations=[operation], rollback=False)
        if operation == "evaluate":
            issuer.settings["evaluation"] = dict(mode="required", location="local",
                providerRef=target["providerRefs"][0], planSha256=digest([name, "questions"]), expectedTotal=2)
        else:
            target["providerRefs"] = []
        package = dict(name=name, version=version)
        artifact = dict(repositoryId=target["repositoryId"], revision=digest(["revision", package])[:40],
                        digest=dict(algorithm="sha256", value=digest(package)))
        intent = intent_for(target, name + "-" + operation, artifact, "application", package,
                            canonical(package).encode(), settings=issuer.settings, operation=operation)
        intent["plan"].update(schema="delivery-plan@2", version=version, tree=digest(["tree", package])[:40],
                              releaseProofSha256=digest(["release", package]), configSha256=digest("config"),
                              migrationSha256=digest("none"), rollbackSha256=digest("none"),
                              expectedActivationSha256=None, requirements={})
        issuer.sign(intent)
        packet = reference(intent)
        rid = packet["requestId"]
        receipts = {}

        def verify(request):
            return (request["artifact"]["digest"]["value"] == digest(package)
                    and request["plan"]["version"] == version and request["plan"]["policy"] == issuer.settings)

        def record(request, key):
            receipts[key] = dict(reference=reference(request), operation=request["operation"],
                                 namespace="synthetic-fixture", result="complete", observedAt=150,
                                 evidenceSha256=digest([key, package]))

        dispatch = Mock(side_effect=record)
        adapter = SimpleNamespace(ref=target["adapterRef"], verify=verify, read=receipts.get,
                                  **{operation.replace("-", "_"): dispatch})
        unexpected = Mock(side_effect=AssertionError("no prerequisite or additional operation"))
        with TemporaryDirectory() as folder:
            state = Path(folder).resolve()
            path = state / "ledger.sqlite3"
            path.touch(mode=0o600, exist_ok=False)
            with closing(Ledger(path)) as ledger:
                receiver = Delivery(ledger, target, issuer.authorize, admission_reader=synthetic_admission,
                                    clock=lambda: 150, product_evidence_reader=unexpected)
                result = receiver.receive(packet, intent, adapter)
                self.assertEqual((result["requestId"], result["operation"], result["phase"]),
                                 (rid, operation, "accepted"))
                self.assertIs(result["releaseEligible"], False)
                self.assertEqual(result["receipt"], receipts[rid])
                adapter.verify = adapter.read = unexpected
                receiver.authorize = receiver.admission_reader = unexpected
                self.assertEqual(receiver.receive(packet, intent, adapter), result)
            with closing(Ledger(path, read_only=True)) as ledger:
                self.assertEqual(Delivery(ledger, target, unexpected).status(rid), result)
                self.assertEqual(ledger.db.execute("SELECT count(*) FROM targets").fetchone()[0], 0)
            # A fresh Python process gets only the protected target and original ledger.
            registration = state / "target.json"
            registration.touch(mode=0o600, exist_ok=False)
            registration.write_text(canonical(target), encoding="ascii")
            saved = {p: p.read_bytes() for p in (registration, path)}
            cli = subprocess.run([sys.executable, "-I", "-B", str(Path(__file__).with_name("readback.py").resolve()),
                                  "--state", str(state), "--request", rid], cwd=state, env={"PATH": ""},
                                 capture_output=True, check=True, timeout=5)
            self.assertEqual(json.loads(cli.stdout), result)
            self.assertIs(result["authorizesMutation"], False)
            self.assertEqual({p: p.read_bytes() for p in state.iterdir()}, saved)
        dispatch.assert_called_once_with(intent, rid)
        unexpected.assert_not_called()

    def test_each_product_publishes_alone(self):
        for n, name in enumerate(("agent", "data", "eval", "pass", "suite"), 1):
            with self.subTest(product=name):
                self.exercise("fixture-" + name, f"{n}.0.1", "publish-release")

    def test_evaluation_alone(self):
        self.exercise("fixture-agent", "1.0.2", "evaluate")
