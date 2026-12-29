# Deploy protocol experiment (offline, not a deployer)

One exact intent has one deployment claim. Request admission, installation, observed runtime identity and acceptance are distinct. A missing or delayed result is not a new request. This fixture never executes a command, opens an endpoint, reads a credential or manages a service.

## Three interfaces

- **Target manifest** (`deploy-target@1`): `{target, environment, repositoryId, authorityRef, adapterRef, acceptanceChecks, rollback}` plus schema. Private environment owner registers it before use. Repositories are allowed by a trusted stable ID, not suffix matching or repository names in core code. Authority/adapter refs are names looked up from local audited registry, not scripts, URLs, IPs, paths or caller-supplied settings. Production-like manifests should add a protected source/approved selector, per-operation authorization constraints, identity/target scope and bounded rollback compatibility policy in the authoritative layer, not into arbitrary request arguments. Secret handles and environment-specific bindings remain private.
- **Exact request**: `{target, manifestDigest, operation, origin:{issuer,repositoryId,eventId}, artifact:{repositoryId,revision,digest:{algorithm:'sha256',value}}, generation, issuedAt, expiresAt}`. The control plane supplies the canonical origin and issuance/approval. Repo, workflow run/attempt, exact built revision, release/tag & asset identity, content digests and provenance are validated by separately trusted source/byte adapters. The SHA-256 here represents deployable bytes, not transport ZIP or a mutable tag name. An unsigned manifest or user-supplied `true` cannot establish authority. Prototype timestamp and digest values are strictly syntactic; a production adapter must supply authenticated provenance and scope.
- **Read-only observation**: `{receiptId, requestId, manifestDigest, artifact, phase, outcome, checks}`. Trusted runtime/check observers vouch for the exact data; caller JSON is not proof. Stable id/revision/digest bind each result. A notification is transport metadata, not the deployment receipt, and not proof of business acceptance. Integration should check before admitting a new effect, then separately on read-back; these hooks are fixture seams, not a deployed security mechanism. The protected read API must separately check access scope and redact private receipt evidence.

## Planned operations

[Delivery](../host/delivery.py) freezes a `delivery-plan@1` inside the original intent. A plan carries `kind`, `reviewSha256`, `transportSha256` and the complete reviewed `delivery-policy@1`. The [validation source](deploy_protocol.py) defines numeric bounds, supported fields and the check sets. Run `python3 -I -B demo/upgrade.py --reference` from the repository root. Registration uses `delivery-reference@1` with the canonical origin-derived request ID and SHA-256 of the entire intent. An altered plan conflicts even if the package is unchanged.

Application and executor kinds support deploy and rollback. A planned deploy matching the current accepted identity requires independent checks and yields `current-verified` without a generation change. Configuration, migration and inactive qualification use `apply` and `change-verified` with their own checks. They cannot record an installation or switch. All kinds share the original unique claim index. The legacy local helper accepts only the original unplanned request shape.

Observers receive a fresh challenge bound to request ID and intent digest. They report exact identity match, individual checks and whether a failure is conclusively terminal. An executor handoff must also prove the original activation ID. Keep observations and diagnostic history in protected storage. Only exact passing evidence can settle success. See [recovery and compatibility](../DELIVERY.md#when-a-step-stops).

A planned release binds the accepted source identity (kind, artifact, review and transport pins) and activation origin to its target generation. Baseline enrollment reserves its origin. A switch appends its new binding in the same transaction as the generation change. A verified no-op keeps the previous activation ID. An authorized rollback reuses the preserved source and assigns the return request's own activation ID. An old receipt alone cannot supply missing bindings.

The protected `delivery-status@1` readback keeps the original outcome separate from ledger selection. `current` refers to a matching selected generation, `superseded` to a later generation, `unconfirmed` to an unproven selection and `independent` to an apply-only change. Check freshness and actual running identity independently. Notification state is `unrecorded`, `unknown` or `confirmed`. None of these fields grants permission for another effect.

## State and safe retries

- Persist first claim and target exclusivity atomically before external dispatch. Use one authority, one state lane per target. Native event namespace includes the controlling repository. Identical original intent returns a **readback-only** disposition even after its admission deadline. Same origin with altered meaning blocks. Revocation gates are resolved from trusted evidence. Missing/unknown outcome holds the target claim, survives restart and never redispatches; an independent, exact observation can settle it. A native workflow concurrency group is useful but is not the authority across manual/recovery paths.
- Installation is side-by-side and observed before activation; a protected adapter must prove readiness and safe owned scope. Even after recovering a lost claim response, an exact installation observation is mandatory before marking active. Activated runtime identity must be observed before the required asynchronous checks can accept. The active artifact is eligible to become a later rollback checkpoint only after exact trusted acceptance. A switched-but-unaccepted or failed candidate blocks the next forward deployment; the separately authorized return to the exact last accepted checkpoint may still proceed. Source `revision` or version label alone is insufficient. Same bytes/new revision cannot create a new deploy effect without an explicit separate identity policy. A successful build, notification, process health, SMTP relay or one result cannot stand in for the required acceptance profile.
- Rollback is a new narrowly authorized request, tied to the currently observed generation and exact previous trusted forward switch. This prototype rejects arbitrary history and automatic re-roll of a prior rollback. Actual authorization must additionally verify that the rollback artifact still exists, database/runtime/secrets are compatible, outstanding work is known and safe, the old/new process and lease are known, and the stable target has not changed. Unknown is observe-only; no automatic rollback, startup, resend, release, or retry. No database rollback is implemented or implied.

## Reproduce

```sh
python3 -B -m unittest -v test_deploy_protocol.py
```

The standard-library fixture uses a disposable SQLite file under the checkout, real competing SQLite connections, and a cold reopen. Verification hooks consult pre-populated fixture evidence only, never network; a real integration should acquire/verify proof via its existing controls outside the write transaction. No private code from a deployment adapter, complete history, real identities, real artifact bytes, account settings, role state or actual infra locations are included. The updated SQLite fixture refuses a database from the first prototype rather than inventing acceptance from installation or activation history; start a new isolated fixture state directory. This is not release- or production-ready.

## A integration candidate: stable target, exact intent, actual activation

The existing Ledger/Delivery state machine is shared, not duplicated. The
new opt-in **source candidate** uses `deploy-target@2`, `delivery-plan@2` and
`delivery-policy@2` together; an old unplanned/fixture adapter cannot be selected
for it. Existing @1 examples are synthetic regression fixtures, not a supported
live migration path. The isolated ledger reports version 4 and refuses older
ledger files: a controlled enrollment/one-authority migration is a later cutover
task, not an implicit schema bootstrap.

- A stable target adds kind, fixed resource refs, allowed operations, enrolled
  authority key digest and permitted independent provider refs. It contains no
  version, package, config payload, command, URL or secret. Installed authority
  and adapter registries resolve these protected references. No per-version
  target rewrite is required.
- The exact plan adds version, tree, release-proof digest (which can bind the
  independently reviewed source/tag relation), effective configuration and
  migration digests, reviewed rollback digest and expected **previous actual**
  activation digest. The existing origin-derived request ID and full intent
  digest are unchanged. New receipt acceptance requires an independent reader
  of exact signed bytes and enrolled key, not a naked `True` or CLI success;
  retain original signed bytes in that trusted source. The current recognizer
  accepts only synthetic-fixture authorization projections. This is not a
  production signer or trust enrollment.
- Independently observed `deploy-activation@1` binds target/environment,
  generation, revision, artifact, version, tree, actual effective configuration,
  actual migration history and a runtime invocation digest. The installed
  read-only observer answers a fresh challenge; it must read actual selected
  and executing state, **not** derive facts from the requested values. The
  coordinator compares the exact predecessor before claim and again before
  effect, and actual identity before/after technical observations. A v2 technical
  observation independently binds the actual activation digest to its challenge.
  Re-read the activation again after optional evidence collection, before
  settlement; a process restart during a slow evidence read remains unresolved. Actual
  generation and receipt are persisted in the original ledger. Configuration
  changes use explicit `configure`, same-package service restart uses explicit
  `restart`, exact same-content deploy is read-only. A config/restart does not
  reinstall the package or overwrite the eligible previous package; return to
  it requires exact observed prior source/config/history. The registered
  v2 rollback verifier reads independently reviewed compatibility evidence
  for the exact current and prior activation, verifies its digest, and returns
  a typed projection; a signed intent with an arbitrary proof digest or a
  naked boolean is insufficient. Unknown effects remain
  observe-only, without automatic retry or rollback.
- Evaluation location (none/local/server/external) and policy
  (off/advisory/required) are declared independently in the approved intent.
  None never invokes an evidence reader and reports `not_configured`; off with
  a configured provider reports `not_requested`. Required+none is invalid.
  Named providers are resolved only from the enrolled registry; advisory may
  retain pending/unknown/fail/unverified without blocking passing technical
  checks. Required remains unresolved without real verified acceptance.
  Optional diagnostics are not silently promoted to technical requirements.
  Reuse #33's read-only verifier seam; compare exact current candidate,
  environment, activation, frozen plan and independently approved total,
  rather than evaluating an arbitrary 1/1 sample against 90%. Even valid
  signed synthetic evidence is `unverified` for release. No provider or
  admission call is implemented here; this candidate emits
  `productionQualification=false` and `releaseEligible=false` on every v2
  status, including locally settled technical acceptance.
- Separate authorized claim, independent installed, actual switched and
  technical/acceptance settled phases remain explicit; protected preflight and
  signing notification handoff (B), durable resource conflict/reservation,
  outbox and broader phase recovery (C), cold install/package (D) and real
  product adapters/issuer (E) remain independent implementation/qualification
  work.

Run `python3 -B -m unittest -v host.test_activation_contract` from a private
local test checkout. The fixture signs exact synthetic intent bytes with
an ephemeral fixed Ed25519 public key and verifies them separately, exercises
native slots and independent child-process readback of new random package
identities, source metadata and configurations, and rejects invalid bindings.
No production data, credentials, cloud/GitHub interaction, model calls, real
release or platform changes. A settled test receipt is not production evidence.

## C integration slice: one claim, worst-case reserve, original phase outbox

The same SQLite Ledger transaction owns the first claim, effect identity,
registered resource locks, budget reservation, and claimed-phase outbox
record. A different issue, expiry, authorization envelope, or cap does not
create a different physical effect: the effect key includes target, expected
generation and previous activation, operation and actual package / effective
configuration / migration identity. A rejected or unknown first claim has no
implicit redispatch path. A duplicate authorized original returns readback-only
without acquiring another capacity or billing projection. Same-content checks
do not reserve effects or money.

The v2 stable target adds a protected `capacityRef` and nullable
`costScopeRef`. Resource refs identify actual mutually exclusive resources
within this authoritative ledger, including across logical app/executor
targets. Keep an unresolved claim and all its resource locks until independent
terminal settlement; do not use different target IDs to evade them. The
existing installed host lock is still required. Neither table nor optional
provider creates a second receiver or cross-host scheduler.

The installed, read-only admission reader supplies a `delivery-admission@1`
projection bound to exact target, request, intent digest, expected generation,
and effect key. Independently verified capacity must be current and include
CPU, IO, memory, disk, inodes, running jobs and queue depth, including explicit
peak demand and headroom policy. Missing/stale/unknown evidence stops before
first claim. Recheck the bounded original evidence's lifetime before effects.
The current synthetic namespace is **not** real host capacity authority.

A known-zero charge requires explicit independently authenticated cost
evidence, not a missing price. A paid host effect needs a worst-case amount
within the signed intent cap and dynamic enrolled financial policy. No price,
budget, period, exchange unit or capacity floor is defaulted. Reconcile the
authenticated provider gross account-period and whole-release bucket totals;
check exact current scope, release and nonoverlapping period; reject stale,
unreconciled and unbounded exposure. Reserve against the tightest account,
provider headroom, release and environment bucket cap, subtracting pending
reservations from this scope across **all** periods. Keep an unresolved or
even successfully executed request's reservation until an independent final
actual settlement, using one unique provider billing ID, currency and actual
billing period. Replays are read-only; no estimate substitutes for a bill.
A subsequent authenticated billing snapshot must include the matching local
actual bill IDs and amounts, rather than add them twice. An unknown result,
clock rollover or missing bill does not release budget. If separate environment
ledgers share one external account, non-overlapping protected suballocations
or a common authoritative reservation point are mandatory before integration.

Each committed claim/phase appends its stable redacted evidence reference to
the same transactional outbox. `outbox` is read-only; `reserve_outbox` marks
an original event before a possible send, and any lost response permits only
readback. `confirm_outbox` accepts an authenticated exact acknowledgement
of that same event, not a regenerated comment or an exit code. The original
v1 notification fixture is not a second v2 notification path. These are
local phase references, not automatically delivered or signed production
receipts. Real protected two-stage continuation, authenticated provider and
host readers, actual source/lease/DB settlement, external notification adapter,
and controlled old-ledger enrollment are still unqualified. This slice
does not run SQL migration, schedule another attempt, perform provider/model
calls or trigger CI. The original no-Eval path consumes no model allowance.

Run the public offline suite and
`python3 -B -m unittest -v host.test_claim_admission`. The latter uses
ephemeral synthetic signatures, actual competing SQLite connections, durable
reopens, a forced pre-commit transaction failure, exact readback of lost
acknowledgements, retained unknown cross-period reservations, and explicit
final billing fixtures. No commercial rate, actual bill, service address,
credential, or private deployment metadata is included.

## Preflight and phase budgets

Use [claim_admission.py](claim_admission.py) with the original v2 ledger.
Only the protected owner supplies the reviewed limits and an independently
reconciled synthetic usage snapshot. A request cannot choose its reader,
billing scope, currency, SKU rates, clock or period. Keep the signed
effect ceiling fixed. Never infer a free job from an absent bill.

1. Allocate one nonoverlapping account period per billing month, with
   inclusive start and exclusive end from the provider calendar. Set
   `accountCap`, `releaseCap`, `bucketCaps`, currency, revision and
   `billingMaxAge` in the independent budget policy. Reserve the environment
   key for deployment. For each paid external phase, allocate a distinct
   `phase_bucket(environment, phase)` for `ci`, `evaluate` or `publish`.
   Reject collisions during enrollment. The existing release total covers
   the sum of **all** buckets. Do not count a job in multiple buckets.
2. On **every** approved policy change, including a cut below current
   commitments, call `register_budget` in its own transaction before
   admitting more work. The installed verifier authenticates the exact
   policy and billing snapshot from independently obtained local material.
   If registration fails, stop new work until the current policy is
   independently confirmed. A denied claim rolls back all its writes and
   cannot persist a lower limit by itself. Registering a limit neither
   changes the signed request nor authorizes execution.
3. Read `preview_budget` with that same paid projection. The view gives
   remaining account, provider, release and bucket micros after unsettled
   reservations. A negative balance shows exposure above the revised cap.
   A false `eligible` stops new work. Unknown billing, expired evidence or
   a stale revision raises `Block`. Another writer may consume available
   budget before admission. The write transaction checks again.
4. Run deterministic local checks first. The original host effect still
   reserves in `Ledger.claim`. For an independently approved paid phase use
   [phase_budget.py](phase_budget.py) with the same ledger. The installed
   `read_approved(question)` must independently authorize that phase and
   verify preflight, candidate, frozen batch and job identity before returning
   the exact binding and fresh cost. It must check every required prior
   outcome. Retain the reservation ID as the provider idempotency key.
   Only the first reservation budgets a new attempt. No function here
   launches a workflow, runs Eval or grants release eligibility.
5. On a timeout or lost reply, use `phase_status` and a bounded read of
   that original job. For a collection failure, resume only collection.
   Missing evidence leaves the reservation in place across restarts and
   billing periods. Reusing a changed request or issuing another approval
   for an already reserved effect cannot create a second reservation.
   A prior CI reservation also pins the intent for a later host claim under
   the same origin. A competing unresolved deployment blocks new paid phases.
   A missing provider idempotency key or status reader precludes integration.
6. Use `compare_charge` with independently recorded workflow, run, attempt,
   scope, SKU, currency and time range. Estimate each job by rounding up
   started minutes at an explicitly supplied rate. Missing rates give
   unknown estimates. Missing invoices give unknown gross and net charges.
   Keep gross exposure for admission even when discounts reduce net.
   `settle_phase` requires the installed verifier to confirm the terminal
   outcome **and** the exact final invoice for this reservation. Retain the
   original invoice independently. Repeat settlement must match the first.
   Host effects retain their existing `Ledger.settle_reservation` path.

```python
from protocol.claim_admission import preview_budget, register_budget
from protocol.phase_budget import phase_bucket, phase_status, reserve_phase

# At policy enrollment or revision, with a verified local projection.
with ledger.write():
    register_budget(ledger.db, target, intent, cost, clock(), authorize=verify_policy)
ci_scope = dict(costScopeRef=target["costScopeRef"],
                environment=phase_bucket(target["environment"], "ci"))
view = preview_budget(ledger.db, ci_scope, intent, ci_cost, clock())
# For an external CI budget, read_approved resolves a fresh phase projection.
if view["eligible"]:
    reservation = reserve_phase(ledger, target, intent, "ci",
                                clock=clock, read_approved=read_approved)
original = phase_status(ledger, target, intent, "ci")
```

For a phase preview pass the cost scope and the phase bucket as the projection's
`environment`. Keep the enrolled target unchanged for actual work. When previewing
deployment use the original target. Protect the staging and production boundaries
independently. The examples do not install a live provider or change any workflow.

### Offline comparison

```sh
python3 -B -m unittest -v host.test_phase_budget host.test_budget_preview host.test_claim_admission
```

One loopback deployment uses an unchanged candidate and frozen batch. At the
first limit of 7 fictional micros, CI gross 4 and deployment hold 3 exhaust
the account. An independently approved revision raises the limit to 13.
The same evaluation reserves 4 once. Three bounded collection retries issue
no further job. The last 2 are a hypothetical publication hold only.
The next UTC month resets account spend and retains 9 in open reservations.
The release has no remaining headroom. No product was published.

The test counts three synthetic external job reservations, one deployment
and three local reads. The comparison baseline adds three hypothetical
one-second hosted reads. For identical 61, 60 and 5 second jobs at 2
fictional micros per started minute, the estimates are 14 for six jobs
and 8 for three. Only the CI fixture supplies an invoice (4 gross, 3 net).
These are test inputs. Actual hosted job duration, provider charges and
savings remain unknown.
