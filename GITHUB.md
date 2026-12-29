# Register an approved GitHub Issue and exit

Use the [workflow template](demo/examples/register-issue.yml) in an existing protected control repository. It is inert in this public repository. The [registration step](host/github_registration.py) sends exactly one `delivery-reference@1` to a dedicated Git branch. It has no deployment credentials or service commands. A successful job means **registered**. The existing receiver performs the work and the notifier returns the observed result to the same Issue later.

## Prove the handoff offline

From the checkout root, run as an ordinary Linux user with Python 3.12+ and Git.

```sh
python3 -B -m unittest -v host.test_github_registration
```

The test uses two local checkouts, a disposable bare Git repository and a fictional Issue. The registration process exits with zero claims. A separate relay fetches the one regular blob and a trusted fixture resolves it. The original executor starts B once. After reopening, the same intent gets readback only, independent acceptance succeeds and the fake Issue API sees one comment. Other cases cover competing writers, a lost push acknowledgement, malformed queue contents, changed intent and a stale parent. No GitHub, billing or host access is needed.

## Verify a two-phase handoff without deployment

Run the [control-only test](host/test_protected_handoff.py) with Python 3.12+, Git and Node with standard Ed25519 support.

```sh
python3 -B -m unittest -v host.test_protected_handoff
```

This synthetic test stops at signature verification. It reuses the local Git registration and relay, uses different keys for preflight and signing, and forbids receiver dispatch, claims and slot changes. It exercises both arrival orders, missing and late notifications, changed inputs, concurrent continuations, lost acknowledgement and readback from disk with only the public key. The public v2 verifier accepts only synthetic authority. Live enrollment and protected integration remain unqualified.

Use [continue_handoff](host/protected_handoff.py) in the existing protected control checkout. Keep the signer and its key out of the queue writer, preflight worker and target. During initial qualification use an isolated lane with no deployment consumer. A notification carries only the original `delivery-reference@1`. Either source may arrive first. If a notification is lost, recover that same locator from the protected original.

The operator supplies the enrolled target, trusted clock and four installed callbacks.

| Callback | Required behavior |
| --- | --- |
| `resolve_registration(request_id)` | Authenticate the original registration workflow run ID and attempt. Independently check its successful queue commit and exact blob against the protected record and original Issue (repository ID and number). Recheck current approval. Return the frozen v2 intent, original run ID and attempt, and decision. Return `None` for a missing record. |
| `verified_preflight(request_id)` | Independently verify the enrolled producer, original checks and evidence. Return the verified projection checked by `signing_scope`, or `None` if missing. It binds the exact reference, run and attempt, target, manifest, artifact, generation, predecessor activation, result, observation time and evidence digest. |
| `sign_once(request_id, scope_digest)` | Under the protected signer's existing atomic guard, resolve both originals again, recheck approval and freshness with `signing_scope`, and compare the digest. Reserve durably by request ID before signing only the canonical v2 intent. Retain the scope digest alongside the signature for audit. Keep uncertain attempts reserved. Concurrent calls can produce at most one signature. |
| `read_status(request_id)` | Return `"absent"` only for authoritative proof of no attempt. Return `None` for unavailable, reserved or uncertain state. For a completed issue, reverify the stored signature with the enrolled public key and return the original intent and verification report. |

Missing inputs leave the handoff `pending`. A lost signing reply permits only [read_handoff](host/protected_handoff.py) on the original request until reconciled. A late duplicate can read a historical `signed` result after expiry. This grants no new authority and says nothing about deployment. Keep the existing receiver's own current authorization and admission checks.

## Choose one operation per Issue

Resolve the authenticated origin to one protected product registration and one signed intent. The queue still carries only `reference(intent)`. An Issue title, label or command cannot choose a repository, channel, executable or verifier. Use the same [receiver](host/delivery.py) with the installed adapter for that target. Combined workflows are optional clients and need a separately approved origin for each operation.

| Requested action | Signed operation and kind | Required evidence |
| --- | --- | --- |
| Evaluate | `evaluate`, application | Frozen plan, registered provider and its own readback. No deployment required. |
| Deploy | `deploy`, application | Current predecessor and observed activation. Without Eval the observation is `not_configured`. A disabled configured check is `not_requested`. |
| Publish or release | `publish-release`, application | Artifact and installed product policy, plus only the prior evidence explicitly pinned below. |
| Roll back | `rollback`, application or executor | Existing verified previous generation and rollback proof. |
| Upgrade executor | `deploy`, executor | Existing executor handoff and independent next-start observation. |

Each checkout owns its target, adapter, repository, version, release channel, keys and policy. Bind the channel to the installed target and adapter. Configure only the operations that installation needs. A publication-only product can start with an empty ledger, `operations=["publish-release"]`, `rollback=false`, `providerRefs=[]` and evaluation off at location `none`. This includes an evaluation tool publishing itself. There is no shared version or prescribed product order.

For either independent verb, use the same v2 plan with `generation=0` on the intent, `expectedActivationSha256=null` in the plan and matching preflight values. These mean no host transition. Pin the artifact, version, tree and reviewed policy as usual. Only these verbs accept the additional signed `plan.requirements` map, empty for an independent evaluation or publication with no prior receipt requirement.

- If publication requires a deployment, pin `deploy: {requestId, sha256}` to the accepted original and its observed activation digest. The installed reader returns the current independent `{activation, observedAt}`. The ledger must still select that instance.
- For a required evaluation, pin `evaluate: {requestId, sha256}` to the original and the digest of the independent [trust registration](protocol/ACCEPTANCE-EVIDENCE.md). The reader returns the retained bytes, registration and enrolled verifier. Missing, stale or replaced proof stops publication. Even a passing synthetic score remains ineligible for a required release gate.

Install `product_evidence_reader(operation, request_id)` only for those lookups. It must read previously verified originals without scheduling work. The [product adapter](host/product_operation.py) matches its enrolled `ref`. Its read-only `verify(intent)` must check reviewed bytes, source, current authorization policy and all required pins against independently protected product configuration. Reject an omitted requirement even on a signed request. Supply only the chosen `evaluate(intent, request_id)` or `publish_release(intent, request_id)` and an independent authenticated `read(request_id)`. A paid adapter must honor that preassigned key. Dispatch return values are ignored.

```python
receiver = Delivery(ledger, target, authorize, admission_reader=admit,
                    product_evidence_reader=read_prior)
receiver.receive(packet, intent, adapter)       # one signed action
saved = receiver.status(packet["requestId"])   # no dispatch or proof refresh
```

A lost reply stays `observe-only` with its resource lock and any budget reservation. Call `receiver.collect(request_id, adapter)` to read that job only. A terminal read releases resources. Billing still needs independent final settlement. The same phase allocation and logical effect cannot be purchased again through the deployment-bound budget API. Use the original outbox for notification.

The existing `host/readback.py --state STATE --request ID` also reads standalone requests from protected local state. Its `product-status@1` can be included in [saved usage](demo/usage.py). The report records the reservation or final bill once per request. No host selection or execution duration is inferred.

Run the [five independent product examples](host/test_product_checkout.py) and the fault cases offline with Python 3.12+, Node and Git.

```sh
python3 -B -m unittest -v host.test_product_checkout host.test_product_operation \
  host.test_phase_budget host.test_protected_handoff
```

The examples accept only synthetic authority and provider receipts. An accepted product operation records completion of a fixture action. It never proves a passing score or a real release. No product repository, live publisher, credential, paid runner or actual provider is included.

## Connect the existing router

1. Keep the existing [enrollment and authorization](DELIVERY.md#one-time-integration). Install the reviewed `host/` and `protocol/` together in the control checkout. Copy the example to `.github/workflows/register-issue.yml` there. Use a trusted default branch and the existing router's credentials and access restrictions. Restrict writes to the dedicated queue. Avoid installing this writer beside another writer for the same queue.
2. The template assumes a private control repository with a dedicated, pre-provisioned `refs/heads/delivery-queue` on the checkout's `origin`. The initial parent is an operator-verified empty tree commit. Subsequent commits contain only a regular `request.json`. If the existing feed has another layout, keep its publisher. Never repurpose a source branch. The receiver uses the same installed ref.
3. The existing router handles [opened Issues](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#issues). Authenticate the actor, exact source, target, policy and operation before registration. Map the authenticated repository's numeric ID and Issue number to `{"issuer":"github-issue","repositoryId":"github:42","eventId":"2"}` for the example. Freeze the complete authorized intent in the receiver's protected store. Never use the Issue title, body, labels or user-supplied hashes as a grant.
4. Emit `canonical(reference(intent))` from the trusted resolver and the **previous independently acknowledged queue commit** for that lane. Pin both values to this admission. Advance the acknowledged parent only when the prior original result is durably reconciled. Do not use the latest branch tip as an acknowledgement. A rerun must reuse the original pair.

Add this job under the existing router's `jobs`. The `admit` job is the operator's existing protected resolver. It must fail or withhold its outputs on denial.

```yaml
register:
  needs: admit
  if: needs.admit.outputs.approved_reference != ''
  permissions:
    contents: write
  uses: ./.github/workflows/register-issue.yml
  with:
    approved_reference: ${{ needs.admit.outputs.approved_reference }}
    acknowledged_parent: ${{ needs.admit.outputs.acknowledged_parent }}
```

The [reusable workflow](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows) needs repository contents write access for this short Git push. It does not request Issue write access, dispatch a deployment workflow, forward secrets or wait on a worker. Keep the authenticated checkout restricted to operator-controlled code. The job returns `request_id` and `queue_commit`. Retain them with the original run ID and attempt number. Record actual job duration and private runner usage separately from [receiver measurements](DELIVERY.md#change-policy-without-a-code-edit). Unavailable billing data stays unknown.

## Reconcile the original

- The existing [relay](host/receiver_queue.py) fetches `request.json`. Resolve the frozen intent by its request ID and call [Delivery.receive](host/delivery.py) under the existing lock. The receiver checks the exact reference and its own authority. Observe with `collect` on this same request. Read [protected status](DELIVERY.md#read-an-existing-request) without activating anything.
- After terminal settlement the installed notifier authenticates the Issue again and calls `notify` with that original issuer, repository ID, numeric Issue number, current comment count and installed notifier identity. Use the existing authenticated API. Missing notification evidence requires readback of this Issue.
- A duplicate tip returns `already-registered`. A competing writer cannot fast-forward over another child of the same parent. A push with a lost response gets one readback of the queue. On `REGISTRATION_UNCONFIRMED`, inspect the bound ref and original claim before any further action. Never force push, infer failure from silence or replace a pending packet.
