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
    def test_no_eval_static_http_and_original_readback(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            base=Path(folder).resolve()
            binaries=base/"bin"; binaries.mkdir()
            home=base/"home";home.mkdir()
            temp=base/"temp";temp.mkdir()
            node=shutil.which("node")
            self.assertIsNotNone(node)
            (binaries/"node").symlink_to(Path(node).resolve())
            env=dict(PATH=str(binaries),HOME=str(home),TMPDIR=str(temp),LANG="C.UTF-8")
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


if __name__=="__main__":
    unittest.main()
