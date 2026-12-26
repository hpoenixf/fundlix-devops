# From a reviewed revision to an observed result

## First run

Use a normal Linux account with Python 3.12+, Node 24 with npm, tar, Git at `/usr/bin/git`, private temporary storage and IPv4 loopback. Use an audited checkout. The exercise runs offline after cloning. It installs only its own synthetic npm package in a disposable directory.

```sh
git clone https://github.com/hpoenixf/fundlix-devops.git
cd fundlix-devops
python3 -I -B demo/upgrade.py
```

While reviewing a PR, check out its exact head before running the last command. Expect nine JSON receipts, nine original notifications, three executor starts including enrollment and `productionQualification: false`. The test queue is a local Git branch. An in-memory API records Issue comments. All processes stop and the temporary directory is removed on exit.

| Result in order | What to inspect |
| --- | --- |
| Receiver A → A → B → B → A | Two `current-verified` results and two `checks-passed` results. Compare the first and fourth deployable digests. |
| Configuration and migration | Independent `policy`, `journal` and `schema` checks. The Web generation stays unchanged. |
| npm tool | `qualified` describes the one inactive CLI slot. The active service stays in place. |
| Web A → B → A | Compare transport and HTML digests. Each selection needs both HTTP bytes and a business result. |

Run `python3 -I -B demo/upgrade.py --reference` to print fields, inclusive policy bounds, check sets and Python signatures from the checkout. Run `python3 -I -B demo/upgrade.py --monitor` for a fresh disposable exercise that prints the Web snapshot taken before rollback. For a **read-only** status query, use [the monitor](host/README.md#monitor-existing-receipts-and-log-sources) with existing redacted input.

## One-time integration

1. Register a [target](protocol/PROTOCOL.md) with the existing operator. Bind the stable repository ID, receiver, authority, environment, permitted operations and checks. Keep the source resolver, admission policy, credential references, launcher, locks, ledger and history outside selectable slots. Only authorized operators can change those bindings.
2. Verify the installed baseline by direct observation. The [executor adapter](host/executor.py) uses a separate enrollment grant for an already running baseline. The caller supplies the approved component profile, compatibility checks, idle check, handoff and independent running observer. Enrollment reads and records A. The disposable [setup](demo/receiver.py) creates A solely for this exercise.
3. Retain the existing registration job, serialized pull receiver and notifier. Use one ledger for the protected scope. A target has one unresolved claim at a time, including configuration and migration. If the target lacks a verified baseline or an approved observer, complete that binding before admitting changes.

## Normal upgrade

1. The protected resolver verifies source repository, exact revision, native build/run/attempt and immutable asset. Bind the independent review digest, transport digest, verified inner identity and current generation into the [planned intent](protocol/PROTOCOL.md#planned-operations). A public Issue cannot grant permission.
2. Persist the exact approved intent and permitted input bytes privately. Put only `reference(intent)` in the existing request packet and exit. Reuse verified inputs by immutable identity. CI has no sleep or status loop.
3. The existing [queue relay](host/receiver_queue.py) fetches the packet. Under the original lock, resolve the protected grant and installed adapter. Call `Delivery.receive(packet, intent, adapter)` once. Only the first claim can perform effects. A release installs to the inactive slot and confirms installation before selection. A same-version request still needs fresh evidence.
4. On the existing observer callback, call `Delivery.collect(request_id, adapter)`. It reopens the frozen plan and can persist observations only. Require the requested identity, new challenge, complete check set and an observed outcome. For an executor change also verify the running process started for that exact request. Terminal calls reuse the durable result.
5. Use `ledger.lookup(request_id)`, `Delivery.history(request_id)` and [planned_target](host/monitor_adapters.py) for protected reads. Pass the latter into `monitor` with trusted source coverage and timestamps. Use short lowercase aliases for the projected names. Notify the authenticated original Issue with `notify` after settlement. Resolve uncertain notifications against existing comments.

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

Review changes before registering the next intent. The optional check adds a requirement. The business threshold compares integer passed/total counts, with a positive denominator. Attempts bound pending observations per collection. Only reads can repeat. Timeouts bound adapter calls alongside existing adapter-specific safety ceilings. Freshness applies to mutable observations. The CLI reports measured receiver milliseconds separately for execution and collection. Estimated cost uses the configured rate in millionths of one operator-selected currency per second. The per-invocation budget is advisory. Actual charges remain null unless an independent billing record is supplied to `usage`. No bill savings are inferred.

## When a step stops

| Evidence | Next safe action |
| --- | --- |
| Rejected before claim | Check the registered source, target, grant, time window and bytes. Resolve any origin conflict against the original intent. |
| Installed, interrupted, conflicting or unknown | Keep the claim. Inspect the original supervisor, selection, exact process and independent response. Resume collection on that request only. A missing supervisor or conflicting state requires operator reconciliation. |
| Health passes, business fails | Inspect the failed check and evidence digest. Only confirmed terminal failure closes the claim. A switched unaccepted candidate blocks another forward release. |
| Safe return requested | Verify compatibility, idle state, previous accepted slot and generation. Obtain a new exact rollback grant. Reselect the preserved slot and collect fresh acceptance. A second reverse switch is ineligible. |
| Stale or missing coverage | Read the original source or refresh just the mutable probe. Historical verification stays distinct. Timeline events never authorize a change. |
| Migration acknowledgement lost | Compare exact ordered journal entries and actual schema. Without both, retain unknown and avoid running DDL again. Post-commit repairs need a separately reviewed recovery plan. |

Use [the candidate checklist](RELEASE.md) before recommending a release.
