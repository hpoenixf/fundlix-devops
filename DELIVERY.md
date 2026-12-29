# From a reviewed revision to an observed result

## Cold local install: no Eval, no GitHub account

The current source candidate can be extracted from a standard immutable
source archive and use the existing CLI without a Git working copy, npm,
Docker, private repository, external DB, provider, or user-supplied key.
The example **creates an isolated synthetic target**, not a real host
installation. See [source archive provenance](RELEASE.md#source-archive-candidate).
Use a non-root POSIX account with Python 3.12+ (including its standard SQLite
module), Node 24 or another validated current Node with standard Ed25519
crypto, writable private temporary storage and IPv4 loopback. Node generates
only an in-memory fixture signing key. No real issuer or capacity/charge
authority is enrolled.

After independently verifying the exact reviewed archive checksum and
extracting it into a new private location, from its `fundlix-devops/`
directory:

```sh
work=$(mktemp -d)
python3 -I -B demo/upgrade.py --local-no-eval --save-state "$work/state" > "$work/report.json"
target=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["targetId"])' "$work/report.json")
rid=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["forwardRequestId"])' "$work/report.json")
python3 -I -B host/readback.py --state "$work/state/$target" --request "$rid"
```

Expect two newly generated product identities A/B, two installed slots,
three real temporary worker starts (fresh A, B, original A), independently
read HTTP 200 body digests A/B/A, selected generation 2, no live workers left
after exit, no model/acceptance reader calls and no imported Eval evidence
module. None reports `not_configured`; a configured but off policy reports
`not_requested`. Both are **not PASS** for Eval. The original forward
request remains readable and accepted at its historical generation but
`selectionState=superseded`; rollback is a separate reviewed request.
All results carry `productionQualification=false`, `releaseEligible=false`.
The CLI cannot point at your own production target or infer credentials.
It accepts a new snapshot output path only, and readback can run with
Python alone. The worker serves only its generated page on a temporary
loopback port; no persistent new service. Actual release qualification still
requires protected admission, live adapters and independently observed runtime.

The full RC2 synthetic Git/SQL/npm/notification exercise remains separately
reproducible below; it is not a dependency of this no-Eval local scenario.

## Two forward upgrades in one cold installation

After the same [archive verification](RELEASE.md#source-archive-candidate),
run this separate exercise in a fresh directory. The only external runtime
used by Python is Node for disposable signatures. No Git credentials, Eval
service, npm install, network beyond loopback or existing ledger is needed.

```sh
(
  set -eu
  work=$(mktemp -d)
  python3 -I -B demo/upgrade.py --local-forward --save-state "$work/state" > "$work/report.json"
  python3 -I -B - "$work" <<'PY'
import json, pathlib, subprocess, sys
work = pathlib.Path(sys.argv[1])
report = json.loads((work / "report.json").read_text())
for target, rows in ((report["executorId"], report["upgrades"]),
                     (report["applicationId"], report["products"]["receipts"])):
    for row in rows:
        output = subprocess.check_output([sys.executable, "-I", "-B", "host/readback.py",
                                          "--state", str(work / "state" / target),
                                          "--request", row["requestId"]])
        status = json.loads(output)
        print(status["kind"], status["operation"], status["phase"], status["selectionState"],
              status["latestObservation"]["evaluation"]["state"])
PY
  echo "Synthetic report and readback snapshots in $work"
)
```

The local supervisor enrolls a synthetic running baseline once, then hands
off twice to newly reviewed receiver module sets in native slots. Each set
contains the receiver entry point, product exercise, rules and bindings.
The Python runtime, public libraries and supervisor stay fixed. The second
handoff loses its acknowledgement after launch. Reopening the same SQLite
ledger and replaying the reference must yield `readback-only`. Only fresh
observation of that original process can resolve `observe-only`.

The final worker checks its launch request, accepted generation, measured
instance and selected slot before creating a separate application target in
the same ledger. It starts an initial page, delivers two new packages, changes
the second package's HTTP cache policy, restarts the same bytes and restores
the first delivered package. Loopback reads check the body and Cache-Control.
Expect three executor starts, six site starts, seven accepted requests and
zero workers left. Each target has one current request. The other five are
superseded. All seven report `not_configured` for Eval.

The two target directories contain readback snapshots of the same synthetic
database, never installed slots or signing keys. They are for inspection only.
An unmatched runtime stays unresolved. Do not repeat the handoff or release a
reservation on that basis. The [negative tests](host/test_claim_admission.py)
also exercise a simulated paid reservation with the wrong launch identity.
No bill, protected issuer, real server or deployment is qualified by this run.
Both `productionQualification` and `releaseEligible` remain false.

## First run

Use a normal Linux account with Python 3.12+, Node 24 with npm, tar, Git at `/usr/bin/git`, private temporary storage and IPv4 loopback. Use an audited checkout. The exercise runs offline after cloning. It installs only its own synthetic npm package in a disposable directory.

```sh
git clone https://github.com/hpoenixf/fundlix-devops.git
cd fundlix-devops
# For the open candidate, compare FETCH_HEAD to the reviewed SHA on PR #21.
git fetch origin pull/21/head
git rev-parse FETCH_HEAD
git switch --detach FETCH_HEAD
python3 -I -B demo/upgrade.py
```

After merge, use the reviewed release revision in place of the PR ref. Expect nine JSON receipts, nine original notifications, three executor starts including enrollment and `productionQualification: false`. The test queue is a local Git branch. An in-memory API records Issue comments. All processes stop and the temporary directory is removed on exit.

| Result in order | What to inspect |
| --- | --- |
| Receiver A → A → B → B → A | Two `current-verified` results and two `checks-passed` results. Compare the first and fourth deployable digests. |
| Configuration and migration | Independent `policy`, `journal` and `schema` checks. The Web generation stays unchanged. |
| npm tool | `qualified` describes the one inactive CLI slot. The active service stays in place. |
| Web A → B → A | Compare transport and HTML digests. Each selection needs both HTTP bytes and a business result. |

Run `python3 -I -B demo/upgrade.py --reference` to print fields, inclusive policy bounds, check sets and Python signatures from the checkout. Run `python3 -I -B demo/upgrade.py --monitor` for a fresh disposable exercise that prints the Web snapshot taken before rollback. For a read-only query after all processes stop, keep a synthetic snapshot as shown below.

## Read an existing request

The first command after `mktemp` runs the exercise once. It requires a **new** output directory. Save the request ID for the forward Web release. The final command can be repeated with Python alone.

```sh
work=$(mktemp -d)
python3 -I -B demo/upgrade.py --save-state "$work/state" > "$work/report.json"
rid=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["receipts"][-2]["requestId"])' "$work/report.json")
python3 -I -B host/readback.py --state "$work/state/fixture-web" --request "$rid"
```

Expect `phase=accepted`, `notification=confirmed`, `selectionState=superseded` and `selectedGeneration=2`. The Web release passed before rollback. The selected digest now points to A. For the first four requests use `fixture-receiver`. Each private directory contains only `target.json` and `ledger.sqlite3`. Keep the snapshots outside the checkout and remove the disposable directory after inspection.

[Readback](host/readback.py) opens the original ledger read-only. It reports recorded facts, including the latest observation, without contacting a service or reconstructing a grant. Missing, malformed or wrong-target evidence returns a generic error. Use [the monitor](host/README.md#monitor-existing-receipts-and-log-sources) with authorized source coverage to assess freshness and identify the next safe read.

### A successful read does not establish current acceptance

Exit 0 means the protected request was readable. Check the JSON before interpreting the result. A saved ledger cannot prove current service health or grant permission for another action.

| Exit | Original `phase` and `selectionState` | Evidence and next safe read |
| --- | --- | --- |
| 0 | `accepted` / `current` | The accepted generation matched the selection at snapshot time. Check the independent observer's identity, checks and freshness. |
| 0 | `accepted` / `superseded` | Historical acceptance remains intact. Read the selected generation and its own observations. |
| 0 | `observe-only` or `unconfirmed` selection | An effect may be incomplete. Reconcile the original claim with the supervisor and independent observer. Never redispatch to find out. |
| 0 | `blocked` | A terminal failure is recorded. Inspect the original failed step and evidence before deciding on a separately authorized recovery. |
| 2 | No status, `REQUEST_READBACK_UNAVAILABLE` | Check the ID, protected state directory, access and target binding. No deployment verdict is available. |

To see the **same request** on each side of rollback, run this standalone alternative to the full exercise from the repository root. It creates two disposable snapshots in one local Web lifecycle. After shutdown all three reads use the snapshots alone.

```sh
python3 -B - <<'PY'
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import json, subprocess, sys
from demo.adapters import WebFixture
from demo.receiver import DEFAULT_POLICY
from demo.upgrade import snapshot

with TemporaryDirectory() as folder:
    root = Path(folder).resolve()
    before, after = root / "before", root / "after"
    before.mkdir()
    after.mkdir()
    with closing(WebFixture(root, DEFAULT_POLICY)) as web:
        web.enroll()
        rid = web.finish(*web.candidate("b", 14))["requestId"]
        snapshot(web, before)
        web.finish(*web.candidate("a", 15, 1, "rollback"))
        snapshot(web, after)
    for state, key in [(before, rid), (after, rid), (after, "0"*64)]:
        result = subprocess.run([sys.executable, "-I", "-B", "host/readback.py",
            "--state", str(state / "fixture-web"), "--request", key], capture_output=True)
        if result.returncode:
            print(result.returncode, result.stderr.decode().strip())
        else:
            row = json.loads(result.stdout)
            assert row["requestId"] == rid and not row["authorizesMutation"]
            print(result.returncode, row["phase"], row["selectionState"], row["selectedGeneration"])
PY
```

The first read returned `0 accepted current 1`, the second `0 accepted superseded 2` and the third `2 REQUEST_READBACK_UNAVAILABLE`. The third ID is absent. The forward receipt remains accepted in both snapshots.

## One-time integration

1. Register a [target](protocol/PROTOCOL.md) with the existing operator. Bind the stable repository ID, receiver, authority, environment, permitted operations and checks. Keep the source resolver, admission policy, credential references, launcher, locks, ledger and history outside selectable slots. Only authorized operators can change those bindings.
2. Verify the installed baseline by direct observation. The [executor adapter](host/executor.py) uses a separate enrollment grant for an already running baseline. The caller supplies the approved component profile, compatibility checks, idle check, handoff and independent running observer. Launch the approved A with its original enrollment ID. Enrollment observes that ID and saves the verified source and active checkpoint together. The disposable [setup](demo/receiver.py) creates A solely for this exercise.
3. Retain the existing registration job, serialized pull receiver and notifier. Use one ledger for the protected scope. A target has one unresolved claim at a time, including configuration and migration. If the target lacks a verified baseline or an approved observer, complete that binding before admitting changes.

## Normal upgrade

1. The protected resolver verifies source repository, exact revision, native build/run/attempt and immutable asset. Bind the independent review digest, transport digest, verified inner identity and current generation into the [planned intent](protocol/PROTOCOL.md#planned-operations). A public Issue cannot grant permission.
2. Persist the exact approved intent and permitted input bytes privately. Put only `reference(intent)` in the existing request packet and exit. Reuse verified inputs by immutable identity. CI has no sleep or status loop.
3. The existing [queue relay](host/receiver_queue.py) fetches the packet. Under the original lock, resolve the protected grant and installed adapter. Call `Delivery.receive(packet, intent, adapter)` once. Only the first claim can perform effects. A release installs to the inactive slot and confirms installation before selection. The executor rechecks authorization after the predecessor and idle probes and again before handoff. A same-version request still needs fresh evidence against the recorded activation origin. Exact no-ops and returns may reuse the saved source pins after verifying the preserved slot.
4. On the existing observer callback, call `Delivery.collect(request_id, adapter)`. It reopens the frozen plan and can persist observations only. Require the requested identity, new challenge, complete check set and an observed outcome. For an executor change also verify the running process started for that exact request. Terminal calls reuse the durable result.
5. Use `Delivery.status(request_id)`, `Delivery.history(request_id, limit=50)` and [planned_target](host/monitor_adapters.py) for protected reads. Pass the latter into `monitor` with trusted source coverage and timestamps. Use short lowercase aliases for the projected names. Notify the authenticated original Issue with `notify` after settlement. The receiver reserves the single send before posting. If acknowledgement is lost, reconcile only against the original Issue, notifier, marker and exact comment body. A stale comment count cannot permit a second post.

[Runnable integration](demo/upgrade.py) supplies synthetic grants in place of a real trusted resolver. Keep every adapter, URI, program path and access grant under operator control. Retain the target lock while validating authorization and performing effects. The fixtures provide no general remote execution interface.

## Choose the adapter

| Operation | Scope in this candidate |
| --- | --- |
| [Static Web](artifacts/adapters/static-web/README.md) | The receiver bridge projects exactly one pinned HTML page from a bounded archive. It checks the selected slot and HTTP body. The registered consumer checks business behavior separately. |
| [Inactive npm](artifacts/adapters/npm-tool/README.md) | Existing offline checker for a reviewed self-contained CLI. The integrated example accepts only the included synthetic package. No live selection. |
| [Executor](host/executor.py) | Experimental small UTF-8 component set. The approved `executor@1` manifest pins interface, repository, revision, every component revision and digest, and the digest of `bindings.json`. Only approved handler and profile aliases live there. The stable supervisor owns process handoff. |
| [Configuration](host/changes.py) | Apply one reviewed policy to a private file by atomic replacement. Read it back independently. New plans may adopt it. |
| [Migration](demo/examples/migration.json) | Experimental adapter. The supplied backend accepts only the exact reviewed SQLite CREATE and ALTER in a disposable in-memory database. It snapshots before applying, commits schema and journal together and rolls back transaction errors before commit. Restoring application code never reverses SQL. |

## Change policy without a code edit

Validate just the local document with Python alone, from the repository root.

```sh
python3 -I -B demo/upgrade.py --validate-policy demo/examples/policy.json
```

Exit 0 returns `valid: true`, the existing canonical `policySha256` and `authorizesMutation: false`. An unreadable file, duplicate key, unsupported option or out-of-range value returns exit 2 and `POLICY_INVALID`. Validation checks the document only. It cannot approve a grant, report deployment readiness or confirm a check is installed. Use `--reference` to inspect the bounds. The separate `--policy` command below runs the full synthetic flow.

```sh
work=$(mktemp -d)
python3 - "$work/policy.json" <<'PY'
import json, sys
from pathlib import Path
settings = json.loads(Path("demo/examples/policy.json").read_text())
settings.update(timeoutSeconds=20, minimumPassPercent=95, optionalChecks=["diagnostics"])
Path(sys.argv[1]).write_text(json.dumps(settings))
PY
python3 -I -B demo/upgrade.py --policy "$work/policy.json"
```

Review changes before registering the next intent. The optional check adds a requirement. The business threshold compares integer passed/total counts, with a positive denominator. Attempts bound pending observations per collection. Only reads can repeat. Timeouts bound adapter calls alongside existing adapter-specific safety ceilings. Freshness applies to mutable observations. The CLI reports measured receiver milliseconds separately for execution and collection. Estimated cost uses the configured rate in millionths of one operator-selected currency per second. Compare each invocation and the recorded request total to the advisory budget. The latter sums persisted execution and observation times across collections. It excludes waiting between callbacks, notifications, read-only replays and missing measurements. Actual charges remain null unless an independent billing record is supplied to `usage`. No bill savings are inferred.

## When a step stops

| Evidence | Next safe action |
| --- | --- |
| Rejected before claim | Check the registered source, target, grant, time window and bytes. Resolve any origin conflict against the original intent. |
| Installed, interrupted, conflicting or unknown | Keep the claim. Inspect the original supervisor, selection, exact process and independent response. Resume collection on that request only. A missing supervisor or conflicting state requires operator reconciliation. |
| Executor stopped before handoff | With the original lock held, use `Delivery.confirm_no_handoff` only if the installed supervisor can prove the exact handoff was never dispatched and cannot continue. Recheck A independently. A confirmed block permits a **new** authorized origin. Missing proof keeps the claim. |
| Original notification unknown | Read the original authenticated comment history. An incomplete page or a reservation without a matching post requires operator reconciliation. Keep the accepted result separate. |
| Older release still within freshness window | Inspect the selected generation. A pending replacement can leave current identity unconfirmed. A later generation supersedes the old checks even if identical bytes return. |
| Health passes, business fails | Inspect the failed check and evidence digest. Only confirmed terminal failure closes the claim. A switched unaccepted candidate blocks another forward release. |
| Safe return requested | Verify compatibility, idle state, previous accepted slot and generation. Obtain a new exact rollback grant. Reselect the preserved slot and collect fresh acceptance. A second reverse switch is ineligible. |
| Stale or missing coverage | Read the original source or refresh just the mutable probe. Historical verification stays distinct. Timeline events never authorize a change. |
| Migration acknowledgement lost | Compare exact ordered journal entries and actual schema. Without both, retain unknown and avoid running DDL again. Post-commit repairs need a separately reviewed recovery plan. |

Use [the candidate checklist](RELEASE.md) before recommending a release.
