import copy
from datetime import datetime, timezone
from html.parser import HTMLParser
import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from host.monitor_adapters import native_stage_readbacks, suite_status_events
from host.monitor_center import monitor
from host.monitor_html import render_html
from protocol.deploy_protocol import Block
from test_native_stage_receipt import record, BINDING
from test_monitor_center import example, NOW


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags, self.links, self.text = [], [], []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        attrs = dict(attrs)
        if tag == "a":
            self.links.append(attrs.get("href"))

    def handle_data(self, data):
        self.text.append(data)


class PresentationTests(unittest.TestCase):
    def test_actual_cli_html_is_static_and_uses_same_projection(self):
        result = subprocess.run([sys.executable, "-I", "-B", str(ROOT / "host/monitor_center.py"), "--input",
                                 str(ROOT / "demo/examples/monitor.synthetic.json"), "--html"],
                                capture_output=True, text=True, check=True)
        page = Page()
        page.feed(result.stdout)
        self.assertEqual(page.tags.count("h1"), 1)
        self.assertEqual(page.tags.count("h2"), 2)
        self.assertEqual(page.tags.count("caption"), 6)
        self.assertNotIn("script", page.tags)
        for forbidden in ("iframe", "form", "img", "link"):
            self.assertNotIn(forbidden, page.tags)
        self.assertIn("default-src 'none'", result.stdout)
        self.assertEqual(page.links, ["https://github.com/example/sample-agent/actions/runs/101",
                                      "https://github.com/example/sample-eval/actions/runs/102"])
        data = " ".join(page.text)
        for phrase in ("Synthetic demonstration", "sample-agent / stage / service", "sample-eval / staging / package",
                       "Independent readbacks", "Source coverage", "Original evidence IDs", "Last: unknown", "relay-accepted", "not necessarily active"):
            self.assertIn(phrase, data)
        self.assertIn("No automatic refresh or deployment", data)

    def test_html_escapes_display_text_and_keeps_empty_unknown_visible(self):
        view = monitor(example(), now=NOW)
        # Defensive presentation test, not an alternate input parser.
        view["targets"][0]["application"] = "<script>not markup</script>"
        view["targets"][0]["sources"][0]["reference"]["link"] = "javascript:alert(1)"
        html = render_html(view)
        self.assertIn("&lt;script&gt;not markup&lt;/script&gt;", html)
        self.assertNotIn("javascript:", html)
        self.assertIn("Unverified source reference", html)
        self.assertIn("No supplied events in this window; this does not establish health", html)

    def stage_setup(self):
        native = record(False)
        now = int(datetime.strptime(native["time"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())
        asset = {"repositoryId": "fixture-agent", "revision": "d"*40,
                 "digest": {"algorithm": "sha256", "value": BINDING["archive_sha256"]}}
        binding = {"issue": BINDING["issue"], "tag": BINDING["tag"], "archiveSha256": BINDING["archive_sha256"],
                   "registrySha256": BINDING["registry_sha256"], "requestId": "c"*64, "manifestDigest": "e"*64, "artifact": asset}
        steps = [{"registration": {"name": name, **{k: binding[k] for k in ("requestId", "manifestDigest", "artifact")},
                                    "maximumAgeSeconds": None if phase == "acceptance" else 60}, "source": "native", "component": part, "phase": phase}
                 for name, part, phase in (("web-observed", "web", "observe"), ("worker-observed", "worker", "observe"),
                                            ("stage-accepted", "control", "acceptance"))]
        target = {"application": "fixture-agent", "environment": "stage", "target": "service", "candidateVersion": "2.0.2",
                  "steps": steps, "readbacks": {}, "events": [],
                  "sources": [{"id": "native", "kind": "host", "owner": "role-observer", "availability": "available",
                               "from": now-60, "through": now, "reference": {"kind": "opaque", "id": "native-fixture-27"}}]}
        return native, binding, target, now

    def test_native_real_verifier_pending_and_observed_role_identity_remain_distinct(self):
        native, binding, target, now = self.stage_setup()
        target["readbacks"] = native_stage_readbacks(native, binding=binding, steps=target["steps"],
                                                     source="native", environment=target["environment"], candidate_version="2.0.2", now=now)
        snapshot = {"schema": "deploy-monitor-input@1", "dataKind": "synthetic", "window": {"start": now-60, "end": now}, "targets": [target]}
        pending = monitor(snapshot, now=now)
        steps = pending["targets"][0]["progress"]["steps"]
        self.assertEqual([(s["component"], s["phase"], s["state"]) for s in steps],
                         [("web", "observe", "pass"), ("worker", "observe", "pass"), ("control", "acceptance", "pending")])
        self.assertEqual(steps[0]["receiptSha256"], steps[1]["receiptSha256"])
        self.assertNotIn("private fixture detail", json.dumps(pending))
        self.assertNotIn("private fixture detail", render_html(pending))
        target["readbacks"] = native_stage_readbacks(record(True), binding=binding, steps=target["steps"],
                                                     source="native", environment=target["environment"], candidate_version="2.0.2", now=now)
        done = monitor(snapshot, now=now)
        self.assertEqual(done["targets"][0]["progress"]["steps"][2]["state"], "pass")
        self.assertFalse(done["authorizesMutation"])
        later = monitor(snapshot, now=now+61)["targets"][0]["progress"]["steps"]
        self.assertEqual([step["state"] for step in later], ["stale", "stale", "pass"])

    def test_native_wrong_pair_wrong_registration_and_health_substitution_are_rejected(self):
        for bad in ("role", "registration", "generic", "phase", "version", "future", "environment", "immortal-role"):
            with self.subTest(bad=bad):
                native, binding, target, now = self.stage_setup()
                version = "2.0.2"
                if bad == "role":
                    native["stage"]["actual"]["worker"]["archiveSha256"] = "b"*64
                elif bad == "registration":
                    binding["issue"] += 1
                elif bad == "generic":
                    target["steps"][0]["registration"]["manifestDigest"] = "b"*64
                elif bad == "phase":
                    target["steps"][0]["phase"] = "health"
                elif bad == "version":
                    version = "2.0.3"
                elif bad == "environment":
                    target["environment"] = "production"
                elif bad == "immortal-role":
                    target["steps"][0]["registration"]["maximumAgeSeconds"] = None
                else:
                    now -= 1
                with self.assertRaises(Block):
                    native_stage_readbacks(native, binding=binding, steps=target["steps"], source="native",
                                           environment=target["environment"], candidate_version=version, now=now)

    def test_existing_suite_status_is_diagnostic_only(self):
        report = {"source": "saved-events", "allSucceeded": True, "requests": [{"requestId": "a"*64, "issue": 5,
                   "environment": "stage", "operation": "handoff", "history": [{"status": "QUEUED", "at": "2025-10-09T08:50:00Z"},
                   {"status": "SUCCEEDED", "at": "2025-10-09T08:51:00Z"}], "status": "SUCCEEDED", "claim": "unobserved",
                   "lastConfirmed": "SUCCEEDED", "retryAuthorized": False}]}
        events = suite_status_events(report, source="workflow", environment="stage", now=NOW)
        self.assertEqual([e["outcome"] for e in events], ["queued", "pass"])
        self.assertTrue(all(e["binding"] is None and e["correlationId"] == "a"*64 for e in events))
        value = example()
        value["targets"][0]["events"] += events
        row = monitor(value, now=NOW)["targets"][0]
        self.assertFalse(row["progress"]["allCurrentAndPassing"])
        self.assertEqual([s["state"] for s in row["progress"]["steps"]], ["pass", "pass", "stale", "missing", "unknown"])
        with self.assertRaises(Block):
            suite_status_events(report, source="workflow", environment="production", now=NOW)
        bad = copy.deepcopy(report)
        bad["requests"][0]["retryAuthorized"] = True
        with self.assertRaises(Block):
            suite_status_events(bad, source="workflow", environment="stage", now=NOW)


if __name__ == "__main__":
    unittest.main()
