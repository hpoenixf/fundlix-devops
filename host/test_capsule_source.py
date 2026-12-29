"""Check the local build inputs and upgrade rules without running an unsigned capsule."""
from pathlib import Path
import unittest

from demo.capsule_source import _check_upgrade, supervisor_source
from protocol.deploy_protocol import Block


class CapsuleSourceTests(unittest.TestCase):
    def test_build_is_deterministic_and_preserves_product_code(self):
        products = Path(__file__).resolve().parents[1] / "demo" / "forward_products.py"
        source = supervisor_source("10.0.0")
        self.assertTrue(source.startswith(products.read_text(encoding="utf-8")))
        self.assertEqual(source, supervisor_source("10.0.0"))
        self.assertNotEqual(source, supervisor_source("10.0.1"))
        compile(source, "supervisor.py", "exec")

    def test_only_canonical_numeric_releases_can_enter_source_or_plan(self):
        for bad in (None, True, "", "1.0", "1.0.1.2", "01.0.0", "1.０.0", "1.2.-1",
                    "1.2.3-rc", "1.2.3\n", "1.2.3' #", "1" * 125 + ".0.0"):
            with self.subTest(version=bad):
                with self.assertRaisesRegex(Block, "SUPERVISOR_VERSION_INVALID"):
                    supervisor_source(bad)
                with self.assertRaisesRegex(Block, "SUPERVISOR_VERSION_INVALID"):
                    self.check("1.2.3", bad)

    def check(self, current, proposed, revision="new"):
        checkpoint = dict(activation=dict(version=current), active=dict(revision="old"))
        plan = dict(schema="delivery-plan@2", kind="executor", version=proposed)
        intent = dict(operation="deploy", plan=plan, artifact=dict(revision=revision))
        _check_upgrade(current, checkpoint, intent)

    def test_numeric_order_and_identical_release(self):
        for older, newer in (("9.9.9", "10.0.0"), ("2.9.99", "2.10.0"), ("1.0.9", "1.0.10")):
            self.check(older, newer)
            with self.assertRaisesRegex(Block, "SUPERVISOR_DOWNGRADE"):
                self.check(newer, older)
        self.check("1.0.1", "1.0.1", revision="old")
        with self.assertRaisesRegex(Block, "SUPERVISOR_ARTIFACT_CHANGED"):
            self.check("1.0.1", "1.0.1")
