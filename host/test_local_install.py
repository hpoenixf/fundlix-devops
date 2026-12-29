"""Run the existing CLI in a fresh process with only the local Node runtime.

No Git/npm, credential files, preloaded ledger, network other than loopback,
Eval imports or model provider. A subsequent status command uses Python alone.
"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]


class ColdLocalTests(unittest.TestCase):
    def cold_environment(self, base):
        binaries, home, temp = base/"bin", base/"home", base/"temp"
        for directory in (binaries, home, temp):
            directory.mkdir()
        node = shutil.which("node")
        self.assertIsNotNone(node)
        (binaries/"node").symlink_to(Path(node).resolve())
        return dict(PATH=str(binaries), HOME=str(home), TMPDIR=str(temp), LANG="C.UTF-8")

    def test_no_eval_static_http_and_original_readback(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            base=Path(folder).resolve()
            env = self.cold_environment(base)
            saved=base/"saved"
            run=subprocess.run([sys.executable,"-I","-B",str(ROOT/"demo/upgrade.py"),
                               "--local-no-eval","--save-state",str(saved)],cwd=base,env=env,
                               capture_output=True,text=True,timeout=30,check=True)
            r=json.loads(run.stdout)
            self.assertTrue(r["synthetic"])
            self.assertFalse(r["productionQualification"] or r["releaseEligible"] or r["evaluationModuleLoaded"])
            self.assertEqual((r["evaluationReaderCalls"],r["liveProcessesAtExit"],r["starts"],r["installedSlots"]), (0,0,3,2))
            self.assertEqual(r["evaluationStates"],["not_configured","not_requested"])
            self.assertNotEqual(r["products"][0],r["products"][1])
            self.assertNotEqual(r["observedHttp"][0]["bodySha256"],r["observedHttp"][1]["bodySha256"])
            self.assertEqual(r["observedHttp"][0],r["observedHttp"][2])
            self.assertTrue(all(x["matched"] and x["status"]==200 for x in r["observedHttp"]))
            target=saved/r["targetId"]
            self.assertEqual({p.name for p in target.iterdir()},{"target.json","ledger.sqlite3"})
            def read(rid):
                cli=subprocess.run([sys.executable,"-I","-B",str(ROOT/"host/readback.py"),
                    "--state",str(target),"--request",rid],cwd=base,env=dict(env,PATH=""),
                    capture_output=True,text=True,timeout=5,check=True)
                return json.loads(cli.stdout)
            first=read(r["forwardRequestId"]);back=read(r["rollbackRequestId"])
            self.assertEqual(first,read(r["forwardRequestId"]))
            self.assertEqual((first["phase"],first["selectionState"],back["phase"],back["selectionState"]),
                             ("accepted","superseded","accepted","current"))
            self.assertFalse(first["authorizesMutation"] or back["authorizesMutation"] or first["releaseEligible"] or back["releaseEligible"])
            self.assertEqual(first["latestObservation"]["evaluation"]["state"],"not_configured")
            self.assertEqual(back["latestObservation"]["evaluation"]["state"],"not_requested")
            repeated=subprocess.run([sys.executable,"-I","-B",str(ROOT/"demo/upgrade.py"),
                                    "--local-no-eval","--save-state",str(saved)],cwd=base,env=env,
                                    capture_output=True,text=True,timeout=5)
            self.assertEqual(repeated.returncode,2)
            self.assertEqual(read(r["forwardRequestId"]),first)

    def test_two_forward_upgrades_and_five_application_operations_on_one_ledger(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            env = self.cold_environment(base)
            saved = base / "saved"
            run = subprocess.run([sys.executable, "-I", "-B", str(ROOT/"demo/upgrade.py"),
                                  "--local-forward", "--save-state", str(saved)], cwd=base, env=env,
                                 capture_output=True, text=True, timeout=75, check=True)
            report = json.loads(run.stdout)
            self.assertTrue(report["synthetic"])
            self.assertFalse(report["releaseEligible"] or report["productionQualification"])
            self.assertEqual((report["executorStarts"], report["liveProcessesAtExit"]), (3, 0))
            one, two = report["upgrades"]
            self.assertEqual(len({report["baselineSha256"], one["artifactSha256"], two["artifactSha256"]}), 3)
            self.assertNotEqual(one["instanceSha256"], two["instanceSha256"])
            self.assertEqual((one["firstPhase"], two["firstPhase"]), ("installed", "observe-only"))
            self.assertTrue(all(row["replay"] == "readback-only" for row in (one, two)))
            site = report["products"]
            self.assertEqual((site["starts"], site["installedSlots"], site["evaluationModuleLoaded"]), (6, 3, False))
            b, c, config, restart, back = site["receipts"]
            self.assertEqual([x["operation"] for x in site["receipts"]],
                             ["deploy", "deploy", "configure", "restart", "rollback"])
            self.assertNotEqual(b["artifactSha256"], c["artifactSha256"])
            self.assertNotEqual(b["version"], c["version"])
            self.assertNotEqual(b["requestId"], c["requestId"])
            self.assertEqual(b["artifactSha256"], back["artifactSha256"])
            self.assertEqual(b["http"], back["http"])
            self.assertNotEqual(c["configSha256"], config["configSha256"])
            self.assertEqual(config["configSha256"], restart["configSha256"])
            self.assertNotEqual(config["instanceSha256"], restart["instanceSha256"])
            for item in site["receipts"]:
                self.assertEqual(item["executorSha256"], report["baselineSha256"])
                self.assertTrue(item["http"]["matched"] and item["http"]["status"] == 200)
            for item in (config, restart):
                self.assertEqual(item["artifactSha256"], c["artifactSha256"])

            # The two exported target views use identical snapshots of the same database.
            worker = saved / report["executorId"]
            product = saved / report["applicationId"]
            self.assertEqual((worker/"ledger.sqlite3").read_bytes(), (product/"ledger.sqlite3").read_bytes())

            def read(path, rid):
                return subprocess.run([sys.executable, "-I", "-B", str(ROOT/"host/readback.py"),
                                       "--state", str(path), "--request", rid], cwd=base, env=dict(env, PATH=""),
                                      capture_output=True, text=True, timeout=5)

            for path, rows in ((worker, report["upgrades"]), (product, site["receipts"])):
                for generation, row in enumerate(rows, 1):
                    result = read(path, row["requestId"])
                    self.assertEqual(result.returncode, 0, result.stderr)
                    status = json.loads(result.stdout)
                    self.assertEqual(status["phase"], "accepted")
                    self.assertEqual(status["selectionState"], "current" if generation == len(rows) else "superseded")
                    self.assertFalse(status["authorizesMutation"] or status["releaseEligible"])
                    self.assertEqual(status["measuredStages"]["execution"]["calls"], 1)
                    self.assertEqual(status["latestObservation"]["evaluation"]["state"], "not_configured")
                    actual = status["latestObservation"]["activation"]
                    self.assertEqual(actual["generation"], generation)
                    self.assertEqual(actual["instanceSha256"], row["instanceSha256"])
                    self.assertEqual(actual["artifact"]["digest"]["value"], row["artifactSha256"])
            self.assertEqual(read(product, two["requestId"]).returncode, 2)
            self.assertEqual(read(worker, back["requestId"]).returncode, 2)

    def test_code_only_supervisor_changes_on_the_next_tick_without_provisioning(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder).resolve()
            env = self.cold_environment(base)
            run = subprocess.run([sys.executable, "-I", "-B", str(ROOT/"demo/capsule.py")],
                                 cwd=base, env=env, text=True, capture_output=True, check=True, timeout=90)
            report = json.loads(run.stdout)
            self.assertTrue(report["synthetic"])
            self.assertFalse(report["productionQualification"] or report["releaseEligible"])
            generations = report["generations"]
            self.assertEqual([x["generation"] for x in generations], [0, 1, 2])
            for key in ("origin", "sourceSha256", "slotSha256", "version"):
                self.assertEqual(len({x[key] for x in generations}), 3)
            self.assertEqual([row["callerSha256"] for row in report["requests"]],
                             [x["sourceSha256"] for x in generations])
            self.assertEqual([row["outcome"] for row in report["requests"]],
                             ["checks-passed", "checks-passed", "current-verified"])
            self.assertEqual(report["archiveFetches"], 3)
            results = report["products"]
            self.assertFalse(results["liveProcessesAtExit"] or results["evaluationModuleLoaded"])
            self.assertEqual([x["operation"] for x in results["receipts"]],
                             ["deploy", "deploy", "configure", "restart", "rollback"])
            self.assertNotEqual(results["receipts"][0]["http"], results["receipts"][1]["http"])
            for row in results["receipts"]:
                self.assertEqual(row["executorSha256"], generations[-1]["slotSha256"])
                self.assertEqual(row["evaluation"], "not_configured")
                self.assertTrue(row["http"]["matched"])
            self.assertFalse(list((base/"temp").iterdir()))


if __name__=="__main__":
    unittest.main()
