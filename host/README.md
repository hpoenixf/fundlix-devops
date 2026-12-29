# Integrating an existing pull-based receiver

Keep its existing Issue router, authorized host poll, single claim and original-Issue notification. **Do not add a second `apply` or another timer.** The existing receiver can import `receiver_queue.fetch_request(repository, full_queue_ref, inbox_directory, clean_git_environment)` to relay the regular Git blob `request.json` byte-for-byte and atomically replace the existing private inbox file. It takes only the installed operator binding and the already restricted Git environment, never fields from the Issue. A pull is *not* a claim or an authorization: the original consumer must still verify and deduplicate the packet before doing work.

The notifier checks the original Issue and the bound host result under its existing policy, then calls `receipt.send_receipt(issue, marker, body, notifier_id, api)` on the same Issue. Its comment is a notification, not independent evidence of acceptance. For an npm tool the existing consumer can invoke [the inactive-slot check](../artifacts/adapters/npm-tool/README.md); only the package is qualified, no live service is activated. The local fixture in `host/test_receiver_queue.py` exercises these three existing pieces with a local Git repository, an actual offline npm install and an in-memory Issue API. It neither reaches GitHub nor qualifies a real server.

## Planned delivery on this receiver

[Follow a planned request from registration to acceptance](../DELIVERY.md#normal-upgrade). The [delivery bridge](delivery.py) composes the same ledger, original receiver and notifier. Its [executor adapter](executor.py) adds exact component and binding verification, pre-switch running identity and post-switch observation to the native slot primitive below. Configuration and migrations share the original target claim. Use [planned_target](monitor_adapters.py) to bind observer history to the existing monitor. Its readbacks include source coverage, related event IDs, original receipt and per-step recovery action.

[Query a protected snapshot](../DELIVERY.md#read-an-existing-request) with the standard library after the receiver has exited. `Delivery.status` returns the original phase, last redacted observation, ledger selection, notification status and recorded usage. `planned_target` keeps the newest 512 events, marks truncated source coverage partial and preserves the latest independent checks. Historical events stay visible when a newer generation supersedes a release. Alias collisions are mapped to unused `check-N` names.

For a release adapter, `activate(intent, checkpoint, *, reauthorize)` must call the trusted grant check immediately before selection. The native executor checks again while still idle before handing off. A refusal there restores and rereads the previous selector. After any attempted handoff, use independent observation only. For a confirmed pre-handoff cancellation, the optional installed `handoff_status(question, timeout)` must return the exact request ID, intent digest and challenge from the question, plus `handoff="not-dispatched"`, `closed=true`, previous `runningSlot` and `activationId`. The supervisor must authoritatively rule out queued or future continuation. The adapter also probes the running predecessor and checks its selection. Never infer this response from absence in a log.

### V2 executor handoff

For [the synthetic forward path](../DELIVERY.md#two-forward-upgrades-in-one-cold-installation),
construct `Executor(..., release=reviewed_release)` from the installed resolver.
The five fields are `version`, `tree`, `configSha256` (the reviewed bindings digest),
`migrationSha256` and `releaseProofSha256`. Supply the original component review
and transport separately. A request cannot supply its own trusted pins.
Omitting `release` keeps the v1 adapter. Keep the v1 enrollment helper separate. For a v2 pre-handoff refusal,
`confirm_no_handoff` requires an installed original, an independently
reread predecessor activation and its exact digest in the closure proof.
See [signed supervisor recovery](../DELIVERY.md#signed-supervisor-capsules).

The protected running probe echoes the challenge, request ID and intent digest.
It also reports `runningSlot`, `activationId` (the request that actually launched
this process), `activationSha256` (digest of the observed v2 activation),
`matched`, `checks` and `terminal`. A predecessor or unchanged-release probe must
prove the original launch identity even when the probing request is new.
Use the separately installed activation reader for the full observation.
On uncertain handoff preserve the original claim and collect evidence only.
The fixture demonstrates synthetic enrollment and forward deploys. Live
enrollment, provider trust and executor rollback approval remain separate.

## Existing non-root receiver: install or roll back its inactive module set

Use `native_slots.NativeSlots` **only** when the enrolled consumer already owns a private directory, its existing lock serializes all writers, and it can independently inspect the idle target. The installed profile supplies the exact module filenames and two local callbacks: `inspect_files(files)` checks compatibility **without executing the module**, and `verify_idle()` checks that the actual service is idle and bound to this selector. Both return None on success and raise on rejection; other return values are refused. Never derive these functions, the directory, or the accepted predecessor from a request. For a root-only or unbound target, stop; this library does not enroll a user or change service permissions.

Under the original native claim and lock, after authenticating and authorizing that exact request:

```python
slots = NativeSlots(installed.private_slot_directory, installed.module_names,
                    installed.inspect_files, installed.verify_idle)
result = slots.switch("upgrade", expected_current=ledger.selected, previous=ledger.previous,
                      target=approved.module_digest, files=verified_packet.files)
# For a separately authorized rollback, use the original ledger, not a request-supplied digest:
# result = slots.switch("rollback", expected_current=ledger.selected, previous=ledger.previous)
```

This is the original receiver's atomic install/select/read-back algorithm for **small UTF-8 module bundles**, not an arbitrary binary/npm or database installer. The digest is SHA-256 of the same sorted compact ASCII-escaped JSON filename→text map used by the native issuer (not the archive digest). Installation writes and fsyncs an inactive sibling, never executes it, then rechecks the bytes. Switching atomically replaces `current`. If verification then fails, it reselects and rechecks the old slot: `PREVIOUS_SLOT_RESTORED` is still a failed upgrade; `RESTORE_UNCONFIRMED` means reconcile the original claim, not retry. A successful `upgraded` or `restored` confirms selection **while idle** only, not service activation, acceptance, production release or Eval enrollment. Keep existing authorization, issue notification, lock, crash reconciliation and receipt publication unchanged.

Run `python3 -B -m unittest discover -s host -p 'test_native_slots.py' -v` as a normal Linux user. It uses real file writes, atomic rename and read-back, an injected idle observation, and no network, models, cloud host or paid private CI.

## Optional local supervision example (`once.py`)

The sections below describe the standalone local example for testing a supervisor and its rollback behavior. They are not the integration instructions for an existing receiver; do not enroll a second authority, start a second claimant or run this example against an active target.

### Fixture setup

1. Install this trusted checkout on the target host (`host/`, `protocol/`, `artifacts/` together). Reuse the service's **already authorized** local execution identity and approved supervision interface. Scope one private config and scoped grants/state/assets directories to that account (directories 0700, protected JSON/input files 0600 or stricter). Use canonical absolute paths. No shared runner workspace or repository with write-only manifests counts as authority.
2. Choose the existing local administrator-controlled helper or a narrow wrapper around an already authorized manager (for example the target-specific maintained systemd unit / deployment command). Record its exact bytes SHA256; bridge verifies and runs an isolated executable snapshot with no CLI arguments. The helper uses existing native service management/credential injection on this host. It must use its installed target policy and persistent runtime record, not infer a path, user, executable, service unit, or command from the request. No public Issue or runtime YAML can name commands, servers, URLs or credentials. If none is already authorized, stop until the target administrator enrolls one; the program cannot install it or grant privileges.
3. Fill a private config for the target with these fields (placeholders below are not credentials or a shortcut to an authorization):

```json
{
  "schema": "managed-local-target@1",
  "target": {
    "schema": "deploy-target@1", "target": "service-staging", "environment": "staging",
    "repositoryId": "forge:approved-repository", "authorityRef": "private-operator",
    "adapterRef": "managed-exec:<helper-sha256>", "acceptanceChecks": ["liveness", "functional-readback"], "rollback": true
  },
  "helper": {"file": "/path/to/admin-managed-exec-helper", "sha256": "<helper-sha256>"},
  "nodeRuntime": "/path/to/already-installed/node", "helperTimeoutSeconds": 15,
  "stateDirectory": "/path/to/private-state", "grantsDirectory": "/path/to/private-grants",
  "assetsDirectory": "/path/to/private-assets",
  "baseline": {"repositoryId": "forge:approved-repository", "revision": "<exact source revision>",
    "digest": {"algorithm": "sha256", "value": "<exact installed artifact sha256>"}}
}
```

The runtime path is the canonical executable, owned by the operator or root and not group/world writable. The target `adapterRef` pins that same helper digest, so changing helper bytes requires re-registering and reauthorizing the target manifest. Private placement, grants, runtime identity and any required platform protection remain administrator duties. The bridge never sees a raw secret. `PATH` is bounded for the command; helper code uses its own protected local binding for systemd or its existing manager, not relative paths from the temporary executable snapshot.

4. From the repository root, `python3 -I -B host/once.py --config /path/to/private-target.json initialize`. Only after the bound helper verifies the currently active, previously accepted exact artifact does this initialize the local ledger. It issues one `inspect`, zero service writes, and does **not** initialize a different existing state or migrate an older ledger. A missing baseline needs an explicitly authorized bootstrap on the actual host, not a fabricated health receipt. Running this command in an unauthenticated context does not supply that authorization.

### Example operation and separate readback

The protected issuer (target administrator or current authorized control plane) writes `<grant-id>.json` to the enrolled grants directory. It contains exactly `schema: "managed-local-grant@1"`, the matching `grantId`, one [`deploy-target@1`-bound intent](../protocol/PROTOCOL.md), and `bundle: { file, sourceDigest, byteLength }`. `file` is one basename in the owned assets directory, `sourceDigest` and `byteLength` come from trusted native provenance, and the intent contains the canonical deployable SHA256/revision/repository ID, strict operation, stable original event, target manifest, current generation and short validity window. Resolve the approved source/run/asset before creating the grant; data under plausible filenames is not trusted provenance. An ordinary GitHub Issue, unsigned downloaded manifest, arbitrary URI or user data file is never such a grant. The exact verified snapshot of the package is the only install input.

```sh
python3 -I -B host/once.py --config /path/to/private-target.json apply <grant-id>
python3 -I -B host/once.py --config /path/to/private-target.json status <request-id>
python3 -I -B host/once.py --config /path/to/private-target.json observe <request-id>
```

- `apply` can dispatch exactly one install and one activation only from a first persisted claim. It checks present authorization immediately before both effects. It must see the helper's independently verified exact installation before activation. This call **cannot** mark the new deployment accepted even if its immediate readiness already looks good. A second apply of the exact grant is readback-only and never resubmits.
- `status` reads only the original SQLite record (`mode=ro`), no helper/CI/server requests and no file writes. `observe` requests `inspect` on the same target/artifact/intent, can append only a verified local observation, and never dispatches an effect. Inspect unavailability keeps the previously known phase and returns `readback: unconfirmed`; late results are used only from a fresh, exact, read-only observer. No acceptance action occurs until all configured checks independently pass for that specific deployment.
- **Rollback uses `apply` with a distinct explicitly approved `operation: "rollback"` grant**, and exact previous accepted artifact at the current generation. The helper also independently verifies actual expected previous/current artifact and generation before changing its own state. No arbitrary history, automatic recovery, database rollback, retry on timeout, or assumed application-level compatibility. A lost command, nonzero exit or failed receipt after first claim is uncertain, never a retry suggestion. An authorized operator may use an already-approved recovery path only after reviewing the exact original result.
- Exit `0`: the returned phase was read/verified, potentially only `installed` or `switched`. It means deployment acceptance **only** when `phase=accepted`. Exit `1`: invalid/unavailable input, authority, registered state, or failed pre-dispatch validation; use the reason code, not a forced retry. After observing an effect, a missing result remains under the original claim. Exit `2`: `blocked`, `observe-only`, or unconfirmed readback; no second dispatch. A replay/status with the existing unknown state also exits 2. `attemptedWriteRequests` is the bridge's local effect-command attempt count, not proof that a command took effect.

### Fixed helper contract

The bridge writes bounded JSON to stdin and expects one bounded JSON object on stdout; stderr/raw errors are discarded. All response envelopes echo `{target, manifestDigest, requestId, artifact, generation, challenge}`. Write verbs also echo `expectedActive`. The wire carries no secret, shell arguments, URLs or public Issue contents. The helper is a trusted installed unit, not code supplied by an artifact or independently executed by an agent.

| Verb | Existing host action and bounded reply |
|---|---|
| `install` | Check envelope and current `expectedActive` / generation against real host state, recheck the exact snapshot, install side-by-side only into the approved target slot without activation. Reply `managed-helper-ack@1` (`ack: true`) only for accepted request. `assetFile` is a bridge-controlled local immutable snapshot and exists only during that command; store the installed artifacts and any claim metadata securely and recheck bytes on the host. |
| `activate` | Verify the same operation's prepared installation/current predecessor and perform the configured bounded switch using existing service supervision and locking. Reply `managed-helper-ack@1`, not a readiness or business receipt. Never run an arbitrary script or request-supplied unit name. |
| `inspect` | No changes to service/remote state. `managed-helper-observation@1` returns actual `installed`, actual `active`, check map (`pass`/`fail`/`pending`) and `terminal` (`none` or `proved-no-continuation` only for trusted evidence of terminal blocked). Require same request/artifact and reject stale receipts. `checks` must come from independent result evidence and be bound to the exact active generation; they are not derived from start status, default booleans or the request. The one initialize inspection uses generation 0 with its own baseline challenge. |

If a child times out the bridge stops its own invocation where feasible, but makes no claim about the real service or downstream effect. The target's helper still owns operational fencing/readback. It must not allow a second side effect simply because a return pipe closed. Protocol/schema/config or native auth changes should be reviewed before enabling existing hosts; this bridge is not a deployment control-plane or protected transport server.

## CI, costs and what was actually tested

Public no-secret regression from repo root:

```sh
python3 -B -m unittest discover -s host -p test_once.py -v
```

Use a POSIX runner with Python 3.12 and Node 24; the test requires no package installation, sockets, external network, credentials, provider calls or systemd. It verifies actual filesystem install, separate process control, no second dispatch on a timed-out but applied switch, exact readback and rollback, stale live predecessor, private grant permission, changed bytes and wrong challenge. Public CI should run these alongside the existing protocol and artifact checks on their changed paths. A protected native workflow only registers the exact grant and exits; an existing authorized server claims and returns a redacted asynchronous receipt to the original request. No continuously waiting private runner, newly resident server or dependency on a client computer. No actual savings or production readiness has been measured. Real service units, private admission and credential transport are intentionally not tested here.

## Read an existing Stage receipt without deploying

For hosts that already emit `fundlix-stage-trigger@1`, use the original protected readback and the **independently recorded** registration values. This command only reads stdin and prints selected fields; it does not log in, contact the host or post a comment.

```sh
python3 -I -B host/native_stage_receipt.py \
  --issue "$STAGE_ISSUE" --tag "$REGISTERED_TAG" \
  --archive-sha256 "$REGISTERED_ARCHIVE_SHA256" --registry-sha256 "$REGISTRATION_SHA256" \
  < "$AUTHORIZED_NATIVE_RECEIPT"
```

Exit **0**: both Web and Worker report the pinned version and archive, and this native record says Stage was accepted. **3**: the pair matches, but Stage acceptance is explicitly pending; do not promote. **2**: missing, malformed, mixed or differently registered evidence; obtain a readback for the original request, not a second deployment. All four comparison values must come from the existing authorized registration, never from the document being checked. Never post the source document. The original notifier may send the redacted, bound projection subject to existing visibility rules.

This checks the consistency of existing evidence. It does not establish who produced it, authenticate its age, read a current health endpoint, or authorize production. Use the target's existing protected producer and freshness policy. Other project adapters with the same version/archive identity format can call `observed_release(expected, actual, configured_roles)` for their own required roles. That check alone is never functional acceptance.

## Read delivery progress without dispatching another request

When deployment, capability checks, a functional evaluation and publication arrive independently,
a single status label is not enough. A current runtime observation might match while capability
evidence is stale or acceptance is pending. An unrelated new observation must not erase an
immutable evaluation already bound to the original artifact.

Use the pure `protocol.readback_progress.delivery_progress(registered_steps, readbacks, now=...)`
from the existing trusted receipt collector. It reuses the original [artifact identity and request
binding](../protocol/PROTOCOL.md). No second ledger, executable, collector job or production gate is
added. The existing source and authorization checks still own any operation.

For one registered source repository/revision, operator configuration supplies an ordered list
of named steps; each has `name`, exact `requestId`, `manifestDigest`, `artifact`, and
`maximumAgeSeconds` (positive integer, or `None` only for a durable historical fact).
Artifact digests may differ (e.g. a deployed archive and separately published package from that
same source revision). A different source revision is a different report. Use the existing
canonical source/target registration, not values copied from a returned receipt.

Each already authenticated, bound native observer contributes one exact row keyed by its step name:
`requestId`, `manifestDigest`, `artifact`, `receiptSha256`, `observedAt` (original observation
UTC Unix seconds, **not** when this display is read), and `outcome` (pass/fail/pending/unknown).
The digest identifies the original sanitized receipt; neither the digest nor this row establishes
its authenticity by itself. Missing is absent or null. The caller must use its existing verified
observer, reconcile conflicting source receipts and protect read access. No browser or Issue JSON can
authorize a step. The existing native Stage adapter first verifies the independently registered
Issue/tag/archive/registry and both roles via `bound_projection`. A matching role pair can provide
runtime evidence even when `stageAccepted` is false. It is not proof of functional, capability,
Eval or publication results. The operator must have independently bound that native registration
to the source revision and generic step; never infer it from a version label.

```python
from protocol.readback_progress import delivery_progress

# The original collector supplies registered_steps and verified_readbacks.
# Now is the collector's trusted clock, not the browser's clock.
progress = delivery_progress(registered_steps, verified_readbacks, now=now_seconds)
# Reads only; no decision to install, deploy, test, send or publish.
```

The summary retains each step's pass/fail/pending/unknown/missing/stale/conflict/superseded and only
the exact registered request/revision/artifact digest, known evidence digest, original observation
time and result. The first unresolved item names a readback or failure to inspect, not an
instruction to replay. Refresh only the stale independent mutable observation. A historical
completion (e.g. a verified evaluation) need not expire when Web health is refreshed; an assertion
of **current** availability still needs an appropriate freshness policy. All-current-and-passing
is a display summary, never permission or a substitute for the original eligibility checks;
`authorizesMutation` is always false. Keep the summary private unless its IDs and digests are
approved for disclosure. Malformed, mixed, future or ambiguous evidence cannot pass.

The existing public test suite runs the original native Stage adapter against synthetic exact
receipts, then checks separate runtime/acceptance and durable evaluation/publication readbacks;
it also covers stale capability refresh, mixed source/revision/digest, missing or unknown results,
and a future timestamp. This is neither actual deployment nor real Eval or npm publication.

```sh
python3 -B -m unittest discover -s host -p test_readback_progress.py -v
```

## Monitor existing receipts and log sources

The protected operator can read several applications, targets and log sources from one local view. The monitor is a **projection**, not a collector, deployment receiver, alerting service or release gate. It uses the exact readback projection above and adds an independent window of sanitized events. Existing collectors keep authentication, credentials, raw log contents and operation-specific acceptance in their original locations. No source is polled or connected by this command.

```sh
python3 -I -B host/monitor_center.py --input demo/examples/monitor.synthetic.json
python3 -I -B host/monitor_center.py --input demo/examples/monitor.synthetic.json --json
python3 -I -B host/monitor_center.py --input demo/examples/monitor.synthetic.json --html > monitor.synthetic.html
```

These examples run from the repository root, without keys or network. The file is fictional historical data, with an independently passing package qualification, missing schedule execution, unknown delivery, and a host observation that becomes stale. The displayed clock is real; this is not a current host measurement. Text, JSON and the static HTML console use the same projection. Open the HTML as a local file; it includes no JavaScript, remote resources, polling or new service. Do not publish an operator snapshot to a public website. Clicking an original Actions link is an explicit navigation under the reader's existing access.

Supply `deploy-monitor-input@1` using an existing, authorized collector, not browser- or Issue-supplied claims. See the complete [synthetic input](../demo/examples/monitor.synthetic.json) for all fields. Its boundaries are:

| Field | Meaning and owner |
| --- | --- |
| `dataKind` | `synthetic` for fictional demonstration or `operator` for operator-provided records; the label is not source authentication. |
| `window.start/end` | UTC Unix seconds, inclusive, no future end and at most 31 days; events are filtered to this window. Receipt freshness is evaluated at the actual read time, not by a window filter. |
| `targets[]` | Operator-approved application, environment and target aliases. A group refers to one target manifest scope and one registered source revision. `candidateVersion` is a registered label, not proof of the active version. A role's actual selected artifact is verified by its own existing observer, not this display. |
| `steps[]` / `readbacks` | Original `delivery_progress` registrations with component, phase and expected source alias; each readback envelope supplies that source and its actual existing observation. A wrong source or identity is `conflict`. Health and acceptance remain independent. A target with no registered steps may display log metadata only, without claiming qualification. |
| `sources[]` | Locally approved source alias, kind (`workflow`, `host`, `scheduler`, `monitor`, `other`), responsible owner alias, availability, original observed time range (`from`/`through`), and optional stable native reference. `covered` only describes the supplied observation window, not health or absence of failures. Partial, unavailable, unknown and conflicting observations remain visible. |
| `events[]` | Bounded, sanitized native event identifier, optional anonymous `correlationId`, UTC observation time, component, phase, outcome, optional coarse failure class, source alias, and either an exact registration binding or `null`. Each event ID uniquely identifies the original observation; a correlation ID can instead group several phases of one occurrence, without granting identity or permission. An unbound event is not promoted to the candidate because times, names or versions coincide. Conflicting duplicate IDs or wrong bindings are excluded and counted at that source. Exact repeat observations are displayed once. |

Use generic aliases and only reviewed identifiers; they cannot by themselves prove authorization. The input and output are private operator material by default. The output recognizes only a canonical GitHub Actions reference (repository slug and numeric run ID, no URL parameters) or an opaque existing native reference. The former yields an ordinary GitHub link whose access remains controlled by GitHub; an opaque handle is resolved using the operator's existing authorized source. No free-form URL, raw error, message body, command, log excerpt, local path, account, secret or token belongs in this contract. Do not copy the source files, journal dumps, provider payloads or this protected report into a public repository or website. Invalid input emits a fixed error and never prints its content or path. `sourceTrust` and `authorizesMutation: false` make the boundary explicit; syntactically valid caller JSON is still not authenticated evidence.

Map each source in the already trusted observer. For example, a native workflow's existing structured queued/claimed/running/terminal rows can supply event phase, timestamp and request identity; a verified service observation supplies the exact Web or Worker readback; a scheduler or mail observer supplies its own distinct occurrence/result receipt. A scheduler `no-claim` check cannot prove a scheduled occurrence did not execute; separate anonymous occurrence IDs can correlate model, generation and delivery observations. `relay-accepted` cannot establish mailbox receipt. A workflow's terminal success only attests that operation, not runtime availability, real scheduled execution, or delivery. A generic monitoring adapter may supply independent metadata and coverage without a release binding. Keep unknown outcomes and old accepted receipts, and inspect the original failure/unknown source rather than resubmitting. Existing native readback implementations remain the owners of verification. The monitor does not parse arbitrary log platforms, connect a new platform, infer an actual active version from a conflicting candidate, or replace any existing access controls.

### Reuse two existing native observations

`host.monitor_adapters.native_stage_readbacks` calls the existing `bound_projection` verifier. Its independently supplied `binding` has `issue`, `tag`, `archiveSha256`, `registrySha256`, generic `requestId`, `manifestDigest`, and exact `artifact`. The collector must already have authenticated that native registration and bound it to the generic installation target. Choose the three existing registered steps for the `web/observe`, `worker/observe` and `control/acceptance` components; all must share that exact native request, source, manifest and artifact. This is a Stage adapter only. Do not use its observed role identity as a generic `health`, login, Eval or mail check.

```python
from host.monitor_adapters import native_stage_readbacks, suite_status_events

# Existing trusted collector supplies the original native record and scope.
target['readbacks'].update(native_stage_readbacks(
    native_record, binding=verified_registration, steps=registered_stage_steps,
    source=registered_source, environment=target['environment'],
    candidate_version=target['candidateVersion'], now=now_seconds))

# Existing Suite ops status/doctor JSON, selected for this environment.
# No original log file is parsed by this adapter.
target['events'].extend(suite_status_events(
    original_status_json, source=workflow_source,
    environment=target['environment'], now=now_seconds))
```

The first adapter returns the two exact observed role identities and independent stage acceptance (which may be pending), using the original sanitized receipt digest and observation time. Both role steps require a positive, independently selected freshness duration: an observed running identity cannot be treated as an immutable historical fact. The second accepts the result of Suite's existing `ops status`/`doctor`, retaining the structured request history as unbound diagnostic events. It deliberately does not correlate the report to a candidate artifact it did not independently verify. Neither connects to a host, runs a provider, consumes raw logs, or changes the existing collector. An invalid original receipt or different environment is rejected; leave an explicit missing/conflict state for the original observer to resolve rather than inventing a result. Other platforms need an operator-authorized adapter to this same bounded projection; none are implicitly connected.

When an existing, separately authorized Stage rehearsal is available, a monitor input can be assembled from its original registration, exact candidate artifact/revision and observation times, the existing workflow's request history, the native role readback, and the independently observed acceptance. Include source coverage for that rehearsal window. A matching native Stage receipt awaiting acceptance must show fresh observed role identities and pending acceptance; a missing, stale, crossed-role or wrong candidate receipt cannot establish current identity. An immutable accepted result may remain valid while mutable role observations become stale. Keep health, schedule execution and delivery separate if they were actually included in the rehearsal. If a candidate uses a different native receipt schema (for example, a branch rather than a tagged Stage release), use its existing verified observer or mark that evidence missing; do not adapt it by guessing tag or digest. This is a readback specification, not an instruction to start a rehearsal or dispatch another request.

The existing public host-test discovery runs the monitor's offline tests; there is no extra monitor job. For a targeted run:

```sh
python3 -B -m unittest discover -s host -p test_monitor_center.py -v
```

### Project specific files from an approved artifact

After the controller authenticates the **entire** compressed archive against its approved source,
an offline adapter can call `native_archive.project_members(archive_bytes, pins)` to obtain only the
independently pinned regular files it needs. Keys are literal archive names (including any package
prefix); values are SHA-256 from the reviewed source tree, not from the input tarball. The function
does not unpack to disk, execute code, select a version, accept a network location or return a
deployment receipt. Missing/changed/repeated selected members and oversized archives fail as a unit.
Use the target's existing slot/ownership and guarded selection path separately; never run this to
establish source authorization. Tests use only the Python standard library.
