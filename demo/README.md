# Synthetic end-to-end deployment demo

A reproducible **local fixture**, not an operational runner. It installs two tiny data-only archives, starts the included trusted demo worker as a real local process, checks the new service independently after activation, and rolls back exactly once to the observed prior artifact. It does not contact a provider, use credentials, touch production, or execute an archive's contents.

For the full Git queue, executor upgrade, SQL, npm, Web and notification exercise start with [the delivery guide](../DELIVERY.md). The smaller worker fixture below isolates process interruption and exact rollback.

## One command

```sh
python3 -I -B demo/smoke.py
```

Requires a writable isolated checkout on a POSIX host, Python 3.12+ and Node 22.14+ on PATH (verified with Python 3.12.16, Node 24.24.0 on Linux). The command covers the full positive workflow and creates/removes only a unique private child directory inside this checkout. Run from the repository root. The demo uses the exact checked-in protocol and verifier sources in `protocol/` and `artifacts/`. To use audited copies in a different directory:

```sh
python3 -I -B demo/smoke.py \
  --protocol-src /path/to/audited/deploy_protocol.py \
  --verifier-src /path/to/audited/artifact.mjs
```

The supplied sources must match the frozen SHA256 pins inside `smoke.py`; the adapter makes a verified internal copy and will not run replacement Python/JavaScript code. No npm install, network or external fixture asset is required. Do not bring the private deployment notes or a real package into the example. To rerun independent negative tests:

```sh
python3 -B -m unittest discover -s demo -p 'test_smoke.py' -v
```

## Bring your own inputs: three sections

Start with [`examples/managed-host.example.json`](examples/managed-host.example.json) in a private working copy. Replace only known, authorized identifiers; never place secrets, commands, hosts/URLs or real runtime data in Git.

| Section | Supply | Do not assume |
|---|---|---|
| `source` | Repository slug, selector and artifact name | A tag or reported checksum is not authorization, a build run, or immutable identity. |
| `target` | Existing protected binding alias and environment | The CLI does not have access to a server just because you know its name. |
| `acceptance` | Registered check aliases and bounded wait time | A health signal does not substitute for the original functional readback. |

```sh
python3 -I -B demo/smoke.py --config demo/examples/managed-host.example.json
```

**This exits 2 with `MANAGED_ADAPTER_NOT_CONFIGURED` without contacting the server or loading the deployment modules.** The project needs a trusted source resolver, actual authorization for the exact target/action, an existing server execution adapter, and registered acceptance checks. The synthetic config is [`examples/synthetic.json`](examples/synthetic.json); it cannot be pointed at a real target. A configuration with arbitrary commands or endpoints is rejected. The app-side approval/evidence choice is not inferred from the operator's wording.

## Event-driven deployment and cost boundary

The proposed live topology deliberately separates public CI and short registration from private execution. Public build/contract tests and local/simulated CD use no credentials or model calls. The protected operation repository stores only necessary bindings, grants and private evidence. Its native workflow registers the exact immutable intent and **exits**. The existing authorized server claims once, performs the approved execution, and returns a sanitized acceptance receipt asynchronously to the original request over its existing channel. No idle private runner, extra permanent service, periodic job, or model call is required by this fixture. A status lookup is read-only; unknown results stay on the same request and are never used as a trigger for another operation. This is a target architecture, not an installed integration or a measured bill saving.

See [`SKILL.md`](../SKILL.md) for the guided agent handoff.

## What the run proves

1. Prepare two deterministic local data-only tarballs. Verify the old GitHub-style release and new npm-style payload with the *same existing verifier* (`githubRelease`/`npmVersion`, then `verifyArtifact`). `digest` is the exact inner SHA256; `sourceDigest` remains upstream proof. A synthetic trusted resolver contributes the repo and commit because the byte verifier deliberately does not prove them. The actual protocol sees `{repositoryId, revision, digest}` and checks the target/operation.
2. Preserve a running old fixture. Forward: claim once, rehash the actual bytes again at installation, hold the one archive member as data, install a separate private slot, start only the bundled trusted worker, then read its actual readiness and atomically observe the active slot. On the rollback, validate the exact preserved installation rather than re-installing; drain only the prior owned worker before starting its replacement. A second `claim` read of the original request is **readback-only**, not another start. The start counts are based on actual process handles.
3. On forward activation, drop the ledger connection **before** recording the switch. Reopen the installed claim after expiry, enter observe-only and require both the independently supervised process binding and a fresh matching challenge response. On rollback, reopen after the switch and before the probe. The separate worker blocks until its post-activation probe. It rechecks its installed descriptor, computes the result, and sends the exact challenge-bound reply over a local pipe; save/read the redacted receipt for the same intent. Only then commit `accepted`. Bootstrap, deployment, and rollback totals are `13 → 28 → 13`; expect 2 installed slots, 3 starts and 3 stopped workers, 3 observed async probes, zero duplicate redispatches, target states `installed → switched → accepted` twice, and `productionQualification:false`. The protocol refuses any recorded switch without a matching installation observation, and an active failed candidate cannot become the next rollback checkpoint.
4. A separate authorized synthetic rollback intent names generation 1 and the exact preserved prior artifact. It repeats the same install/readback/activation/acceptance checks; ordinary retries, mutable tags, arbitrary historical artifacts and automatic production rollback are not part of the fixture.

## Explicit limits

The receipt/authorization closures are trusted in-process fixtures, not production authentication. The archive profile accepts one fixed regular data member, not arbitrary ZIP/tar paths or package install scripts. The active pointer and ledger are separate snapshots. The supervised worker and process handle survive the simulated receiver interruption. Missing/conflicting evidence or a stopped worker leaves the claim unresolved, with no second activation. This cannot recover a lost supervisor or infer health after a machine reboot. The original protocol fixture separately verifies the `observe-only` durability and concurrent lease claim. There is no host provisioning, systemd, webhook/router, cloud policy, DB migration, real model, mail, general artifact executor or external notification in this demo. It leaves no worker running and does not change either existing source prototype.

## Summarize saved receiver costs

Use only explicit, already saved synthetic [delivery status](../DELIVERY.md#read-an-existing-request) documents. No ledger, server, queue or billing service is opened. Run from the checkout root with Python alone.

```sh
python3 -I -B demo/usage.py \
  demo/examples/usage-receiver.synthetic.json \
  demo/examples/usage-web.synthetic.json \
  demo/examples/usage-web.synthetic.json
python3 -B -m unittest -v host.test_saved_usage
```

The example reads three files and counts two distinct requests. The repeated Web record is listed in `duplicateCopies` and contributes once. Execution totaled 191 ms over two calls and observation totaled 240 ms over two calls in this saved sample. These are sums of recorded stage times across requests, which may overlap. Registration has no receiver timing, so its coverage is 0/2 and its duration and calls are null. Inspect the original workflow attempt separately for that duration.

- Give 1–32 regular JSON files up to 8 KiB each. A missing measurement stays null. A measured zero remains zero. Each stage reports covered and missing request counts.
- Choose one snapshot per original ID. Equivalent JSON copies are deduplicated. Any difference between snapshots for the same ID, including a later observation, fails with `USAGE_CONFLICT` and the affected ID. Malformed records or inconsistent elapsed totals fail with `USAGE_INPUT_INVALID`. Both exit 2 without a partial summary.
- Each request keeps its recorded timing and advisory estimate in `recordedUsage`. A v2 host reservation is shown separately in `recordedReservation`, even if timing is absent. Unsettled funds remain reserved with a null bill. A final gross bill of zero counts as recorded. Conflicting amounts are rejected. `billedRequests` counts each original with a known bill once.
- Amounts are millionths in their own units. No monetary values are added across requests. This report reads only the fields in the saved host status. It cannot infer separate workflow charges, discounts, actual savings or release eligibility. The [phase budget example](../protocol/PROTOCOL.md#preflight-and-phase-budgets) explains how a protected coordinator reconciles an independent invoice.
