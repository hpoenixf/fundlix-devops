"""Validation shares the delivery policy contract and needs no receiver or external programs."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from protocol.deploy_protocol import Block, LIMITS, policy


class ValidatePolicy(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.path = self.folder / "policy.json"
        self.sample = json.loads((ROOT / "demo/examples/policy.json").read_bytes())

    def check(self, *extra):
        result = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "demo/upgrade.py"),
                                 "--validate-policy", str(self.path), *extra],
                                cwd=self.folder, env={"PATH": ""}, capture_output=True, timeout=5)
        self.assertEqual(list(self.folder.iterdir()), [self.path])
        return result

    def test_canonical_identity_at_both_limits_with_no_runtime_or_receiver(self):
        for edge in LIMITS["timeoutSeconds"]:
            settings = dict(self.sample, timeoutSeconds=edge, optionalChecks=["diagnostics"])
            self.path.write_text(json.dumps(settings, indent=4, sort_keys=True))
            result = self.check()
            self.assertEqual((result.returncode, result.stderr), (0, b""))
            self.assertEqual(json.loads(result.stdout),
                             dict(valid=True, policySha256=policy(settings), authorizesMutation=False))
        self.assertEqual(self.check("--save-state", str(self.folder / "state")).returncode, 2)

    def test_bundle_cannot_be_ignored_by_non_web_modes(self):
        for mode in (["--local-no-eval"], ["--local-forward"], ["--reference"],
                     ["--validate-policy", str(self.path)]):
            with self.subTest(mode=mode):
                result = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "demo/upgrade.py"),
                                         "--bundle", *mode], cwd=self.folder, env={"PATH": ""},
                                        capture_output=True, timeout=5)
                self.assertEqual((result.returncode, result.stdout), (2, b""))
                self.assertIn(b"--bundle requires the full exercise", result.stderr)
                self.assertEqual(list(self.folder.iterdir()), [])

    def test_malformed_default_example_has_no_import_traceback(self):
        # Reproduce editing the default file itself, without touching the checkout.
        for name in ("demo", "host", "protocol"):
            (self.folder / name).mkdir()
            for module in (ROOT / name).glob("*.py"):
                shutil.copyfile(module, self.folder / name / module.name)
        path = self.folder / "demo/examples/policy.json"
        path.parent.mkdir()
        path.write_text('{"invalid":')
        result = subprocess.run([sys.executable, "-I", "-B", "demo/upgrade.py", "--validate-policy", str(path)],
                                cwd=self.folder, env={"PATH": ""}, capture_output=True, timeout=5)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (2, b"", b"POLICY_INVALID\n"))

    def test_rejects_invalid_documents_without_echo_or_side_effects(self):
        for settings in (dict(self.sample, timeoutSeconds=LIMITS["timeoutSeconds"][1]+1),
                         dict(self.sample, observationAttempts=True),
                         dict(self.sample, optionalChecks=["private-invalid-option"]),
                         dict(self.sample, unknown="do-not-print"), []):
            with self.assertRaises(Block):
                policy(settings)
            self.path.write_text(json.dumps(settings))
            result = self.check()
            self.assertEqual((result.returncode, result.stdout, result.stderr), (2, b"", b"POLICY_INVALID\n"))
        for raw in ("{", '{"timeoutSeconds":1,' + json.dumps(self.sample)[1:]):
            self.path.write_text(raw)
            result = self.check()
            self.assertEqual((result.returncode, result.stdout, result.stderr), (2, b"", b"POLICY_INVALID\n"))
