import copy
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from host.monitor_center import monitor, render
from protocol.deploy_protocol import Block

NOW = 1_760_000_000
FIXTURE = ROOT / "demo/examples/monitor.synthetic.json"


def example():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def target(view, name="sample-agent"):
    return next(t for t in view["targets"] if t["application"] == name)


def states(view):
    return {s["name"]: s["state"] for s in target(view)["progress"]["steps"]}


class MonitorTest(unittest.TestCase):
    def test_independent_targets_and_current_vs_historical_observations(self):
        view = monitor(example(), now=NOW)
        self.assertFalse(view["authorizesMutation"])
        self.assertEqual(states(view), {"verify-artifact": "pass", "web-health": "pass",
                                        "worker-health": "stale", "schedule-run": "missing",
                                        "mail-receipt": "unknown"})
        agent = target(view)
        self.assertEqual(agent["progress"]["nextReadback"]["name"], "worker-health")
        tool = target(view, "sample-eval")
        self.assertEqual(tool["progress"]["steps"][0]["state"], "pass")
        self.assertTrue(tool["progress"]["allCurrentAndPassing"])
        self.assertFalse(tool["progress"]["authorizesMutation"])
        self.assertNotEqual(agent["sourceRevision"], tool["sourceRevision"])
        later = monitor(example(), now=NOW + 100)
        self.assertEqual(states(later)["web-health"], "stale")
        self.assertIn("stale    (last unknown) mail/delivery", render(later))
        self.assertEqual(target(later, "sample-eval")["progress"]["steps"][0]["state"], "pass")

    def test_stop_start_and_rollback_remain_separate(self):
        value = example()
        group = copy.deepcopy(value["targets"][1])
        group["application"], group["environment"] = "sample-other", "production"
        template = group["steps"][0]
        original = group["readbacks"]["qualify-eval"]["observation"]
        group["steps"], group["readbacks"] = [], {}
        for i, phase, outcome in [(1, "stop", "pass"), (2, "start", "unknown"), (3, "rollback", "fail")]:
            step = copy.deepcopy(template)
            step["phase"], step["component"] = phase, "service"
            step["registration"].update(name=phase, requestId=str(i)*64, manifestDigest="9"*64)
            group["steps"].append(step)
            obs = copy.deepcopy(original)
            obs.update(requestId=str(i)*64, manifestDigest="9"*64, receiptSha256=str(i+4)*64, outcome=outcome)
            group["readbacks"][phase] = {"source": "workflow", "observation": obs}
        value["targets"].append(group)
        view = monitor(value, now=NOW)
        row = target(view, "sample-other")
        self.assertEqual([(s["phase"], s["state"]) for s in row["progress"]["steps"]],
                         [("stop", "pass"), ("start", "unknown"), ("rollback", "fail")])
        self.assertFalse(row["progress"]["allCurrentAndPassing"])
        self.assertFalse(view["authorizesMutation"])

    def test_window_source_coverage_and_event_binding(self):
        view = monitor(example(), now=NOW)
        agent = target(view)
        sources = {s["id"]: s for s in agent["sources"]}
        self.assertEqual(sources["workflow"]["coverage"], "covered")
        self.assertEqual(sources["external-monitor"]["coverage"], "unknown")
        self.assertEqual(sources["scheduler"]["coverage"], "partial")
        self.assertEqual(sources["workflow"]["reference"]["link"],
                         "https://github.com/example/sample-agent/actions/runs/101")
        self.assertEqual([e["eventId"] for e in agent["events"]], ["install-1", "worker-7", "due-1", "relay-1"])
        self.assertEqual(agent["events"][0]["candidateBinding"], "exact")
        self.assertEqual(agent["events"][1]["outcome"], "fail")
        self.assertEqual(agent["events"][1]["failureClass"], "runtime")
        self.assertEqual(agent["events"][2]["candidateBinding"], "unbound")
        self.assertNotIn("requestId", agent["events"][2])
        self.assertEqual(states(view)["schedule-run"], "missing")
        self.assertEqual(agent["events"][2]["correlationId"], agent["events"][3]["correlationId"])
        self.assertEqual(agent["events"][3]["outcome"], "relay-accepted")
        self.assertEqual(states(view)["mail-receipt"], "unknown")
        self.assertIn("request=", render(view))
        self.assertIn("external-monitor", render(view))

    def test_wrong_source_queried_and_mismatching_receipt_are_not_pass(self):
        value = example()
        agent = value["targets"][0]
        agent["readbacks"]["web-health"]["source"] = "scheduler"
        agent["readbacks"]["verify-artifact"]["observation"]["artifact"]["revision"] = "f" * 40
        agent["readbacks"]["mail-receipt"]["observation"]["diagnostic"] = "NEVER_ECHO_RAW_MAIL"
        view = monitor(value, now=NOW)
        self.assertEqual(states(view)["web-health"], "conflict")
        self.assertEqual(states(view)["verify-artifact"], "conflict")
        self.assertEqual(states(view)["mail-receipt"], "conflict")
        self.assertNotIn("NEVER_ECHO_RAW_MAIL", json.dumps(view))
        self.assertEqual(target(view, "sample-eval")["progress"]["steps"][0]["state"], "pass")

    def test_cross_target_reuse_is_rejected(self):
        value = example()
        duplicate = copy.deepcopy(value["targets"][0])
        duplicate["environment"] = "production"
        value["targets"].append(duplicate)
        with self.assertRaises(Block):
            monitor(value, now=NOW)
        duplicate["environment"] = "stage"
        with self.assertRaises(Block):
            monitor(value, now=NOW)

    def test_wrong_binding_and_duplicate_conflict_never_settle_progress(self):
        value = example()
        agent = value["targets"][0]
        original = agent["events"][0]
        agent["events"].append(copy.deepcopy(original))
        view = monitor(value, now=NOW)
        self.assertEqual([e["eventId"] for e in target(view)["events"]].count(original["eventId"]), 1)
        conflict = copy.deepcopy(original)
        conflict["outcome"] = "unknown"
        agent["events"].append(conflict)
        mismatched = copy.deepcopy(original)
        mismatched["eventId"] = "wrong-binding"
        mismatched["binding"]["requestId"] = "e" * 64
        agent["events"].append(mismatched)
        view = monitor(value, now=NOW)
        current = target(view)
        self.assertNotIn(original["eventId"], [e["eventId"] for e in current["events"]])
        self.assertNotIn("wrong-binding", [e["eventId"] for e in current["events"]])
        source = next(s for s in current["sources"] if s["id"] == "workflow")
        self.assertEqual(source["conflictingEvents"], 2)
        self.assertEqual(source["coverage"], "conflict")
        self.assertEqual(states(view)["verify-artifact"], "pass")

    def test_log_only_target_is_not_acceptance(self):
        value = example()
        value["targets"] = [{"application": "sample-log", "environment": "test", "target": "service",
                             "candidateVersion": None, "steps": [], "readbacks": {},
                             "sources": [copy.deepcopy(value["targets"][0]["sources"][-1])], "events": []}]
        row = target(monitor(value, now=NOW), "sample-log")
        self.assertIsNone(row["progress"])
        self.assertEqual(row["sources"][0]["coverage"], "unknown")
        self.assertEqual(row["sources"][0]["eventsInWindow"], 0)

    def test_future_invalid_windows_and_raw_diagnostics_are_rejected(self):
        for bad in ("window", "source", "event", "link"):
            value = example()
            agent = value["targets"][0]
            if bad == "window":
                value["window"]["end"] = NOW + 1
            elif bad == "source":
                agent["sources"][0]["rawLog"] = "NEVER_ECHO_SECRET"
            elif bad == "event":
                agent["events"][0]["message"] = "NEVER_ECHO_SECRET"
            else:
                agent["sources"][0]["reference"] = {"url": "https://example.invalid/?secret=NEVER_ECHO_SECRET"}
            with self.subTest(bad=bad), self.assertRaises(Block):
                monitor(value, now=NOW)

    def test_actual_cli_text_json_and_no_mutation_or_raw_error(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            path = Path(directory) / "input.json"
            path.write_bytes(FIXTURE.read_bytes())
            before = path.read_bytes()
            cmd = [sys.executable, "-I", "-B", str(ROOT / "host/monitor_center.py"), "--input", str(path)]
            text = subprocess.run(cmd, capture_output=True, text=True, check=True)
            machine = subprocess.run(cmd + ["--json"], capture_output=True, text=True, check=True)
            parsed = json.loads(machine.stdout)
            self.assertFalse(parsed["authorizesMutation"])
            self.assertEqual(parsed["schema"], "deploy-monitor-view@1")
            self.assertEqual(parsed["dataKind"], "synthetic")
            self.assertIn("synthetic demonstration", text.stdout)
            self.assertLessEqual(abs(parsed["asOf"] - int(time.time())), 5)
            self.assertIn("sample-agent / stage", text.stdout)
            self.assertIn("sample-eval", text.stdout)
            self.assertEqual(path.read_bytes(), before)
            path.write_text('{"schema":"NEVER_ECHO_SECRET","schema":"different"}', encoding="utf-8")
            invalid = subprocess.run(cmd, capture_output=True, text=True)
            self.assertEqual(invalid.returncode, 2)
            self.assertEqual(invalid.stdout, "")
            self.assertEqual(invalid.stderr, "MONITOR_INPUT_INVALID\n")


if __name__ == "__main__":
    unittest.main()
