# Independent acceptance evidence (synthetic adapter seam)

[DevOps #32](https://github.com/hpoenixf/fundlix-devops/issues/32) separates deployment, evaluation execution, receipt verification, and the release decision. The first slice is a read-only, generic consumer contract over the existing protocol. It does not launch tests, execute a runner, install an Eval dependency, add a service, enroll an issuer or alter existing receipt formats or the actual protected release publisher.

An independent producer may execute its frozen plan elsewhere (including an existing supported producer). Its receipt and separately acquired trust are inputs to the coordinator's already reviewed verifier, not to the deployment executor. There is no dependency on the producer's executable, job ID, filesystem, provider, or CLI exit status. The installed coordinator chooses one verifier closure from its audited source configuration; never choose code or authoritative data from an untrusted receipt.

## Input and output contracts

**Independent registration**, supplied by the trusted coordinator rather than by the envelope:

- schema `deploy-independent-evidence-trust@1`;
- local deployment `requestId`, `manifestDigest`, and existing protocol `artifact` (repository, revision and SHA-256 deployable bytes); these bind the readback to the original deployment, not the independent producer;
- `binding`: `namespace` (first slice only `synthetic-fixture`), enrolled `issuer:{id,keyId}`, `candidate:{revision,tree,artifactSha256}`, `environment`, and independently obtained `activationSha256`, `planSha256`, `rowsSha256`, `ledgerSha256`, `statementSha256`;
- `envelopeSha256` of the exact independently retained signed receipt bytes, plus inclusive integer Unix seconds `validFrom` and `validUntil`. Replacing the original bytes, statement, original-score rows or ledger requires independent qualification, not a refresh or retry. Do not compute expected digests merely by parsing the untrusted envelope.

**Verifier closure**: `verify(envelope_bytes)` is an installed read-only verifier with the independently enrolled public key and frozen trust (including the exact candidate, environment/activation, questions, rubric, slots and independently recovered original-answer, usage and ledger evidence). It must verify the actual signature and bindings and apply the producer's reviewed complete-count, hard-failure, threshold and cumulative-budget rules. No re-scoring or execution engine is provided by DevOps. It may normalize a verified producer report; the mapping must come from the actual signed, independently verified statement, not fill in expected fields from the registration. A provider's signed digest alone is not proof of a genuine original answer.

Its exact normalized schema is `deploy-evidence-verification@1`: `binding` as above; original `observedAt`; `signatureVerified`, `bindingsVerified`, `policySatisfied`; `providerExecution`, `releaseEligible`; `counts` of `total,sent,originals,qualified,unknown,redline,unscored,runtimeFaults,flowFaults,usageUnknown`. In the synthetic-only slice even a verified signature and satisfied fixture policy **must** report `providerExecution: unverified`, `releaseEligible: false`. An external SDK's successful CLI exit is not this verified report. Errors are bounded and do not echo receipt contents. No real issuer or future namespace is accepted here.

`inspect_independent_evidence` checks the independently registered original envelope, binding and observation window, calls that verifier outside any write transaction and returns a small immutable diagnostic projection; it does not access keys, files, network or any dispatch adapter. It does not claim to prove that the embedding callback itself acquired real trusted evidence.

`independent_progress` uses the existing `delivery_progress` projection. Register one evaluation step with `maximumAgeSeconds: null` and the exact deployment binding; provide other independently verified readbacks separately and the independently observed current candidate, environment, activation and frozen plan as `current_binding` (do not derive it from the old receipt). A changed current binding must refuse reuse, even when deployable bytes still match. Preserve the evaluation receipt/time/score/plan/ledger (it must remain within its independently registered validity window). A stale capability row calls only for its own readback; refreshing it never mints or replaces evaluation evidence, extends original expiry, or dispatches tests. Both render and inspection remain read-only; even an all-passing synthetic progress view authorizes no mutation.

The new synthetic source's `synthetic_acceptance_receipt_check` deliberately returns false at the existing `Ledger.observe(receipt_check=...)` acceptance seam. This is exercised against the existing ledger decision in isolation: even a synthetically successful report cannot transition to accepted. Existing install/switch/native historic checks and previously admitted formats stay as they are; the seam is **not** claimed to be wired into any live publisher. A real issuer admission/verifier and protected release-decision integration are separate reviewed work. Do not route the new synthetic source through the historical native observer as a fallback.

## Reopen a v2 evidence reader

1. Before authorizing delivery, freeze the questions, rubrics, threshold, request budget and expected slot count. Pin the evaluation plan digest and count in the signed policy. After launch, bind the independently observed activation, candidate and environment to the signed statement separately. The frozen plan stays unchanged.
2. Keep the enrolled public key, original score and usage records, budget history and the canonical digest of the original trust registration in protected coordinator storage. Key this material by the original request and provider. On restart restore the same pin and verifier from that storage. Recomputing the pin from the latest transport would let a replacement receipt extend its own validity.
3. Select the read-only adapter for that request under the existing receiver lock. The installed `read()` returns only `(envelope_bytes, registration)`. A different provider or registration is rejected before verification.

```python
receiver.evidence_reader = registered_evidence_reader(
    provider_ref, original_registration_sha256, read=read, verify=verify)
result = receiver.collect(request_id, application_adapter)
```

The existing producer can continue supplying its original format through its reviewed verifier. The adapter adds no execution path or storage. If protected trust is unavailable, keep required acceptance unresolved. Never enroll a replacement from the supplied bytes. Real issuer admission and live release decisions require separate review.

The v2 regression launches a disposable loopback site and keeps it running while reopening the receiver and SQLite ledger. It removes the synthetic signer and disables the test producer before collection. Health passes and the original two-slot policy passes, yet required acceptance stays `observe-only` with `unverified` evidence and `releaseEligible: false`. A changed score signed with the same key, a replaced registration or an extended validity window yields `unknown`. Restoring the original bytes reproduces the first observation without another dispatch.

## Reproduce

```sh
python3 -B -m unittest -v host.test_acceptance_evidence \
  host.test_activation_contract.ActivationTests.test_frozen_external_evidence_survives_receiver_restart_without_redispatch
(cd protocol && python3 -B -m unittest -v test_deploy_protocol.py)
```

The test-only independent producer uses Node's standard Ed25519 crypto (already supplied by public CI) and synthetic slots, an in-memory disposable key and independently retained trust. No execution adapter, provider/runner dependency, real authority, secret or host is used by the deployment module. It checks signature and exact independent binding failures, missing/duplicate slot, changed answer/usage/score/ledger, hard failures, below threshold, unknown usage/budget and over-cap, unchanged original evaluation during capability refresh, and the ledger's readback-only lost-acknowledgement behavior. It is a generic fixture, not a claim to have executed Eval or validated a real provider response.

An independently reviewed Eval producer (for example the synthetic [Eval #283](https://github.com/hpoenixf/fundlix-eval/pull/283) contract) can be normalized through the same seam without adding a dependency: its signed statement and already independently established trust must be verified by its own reviewed verifier outside the DevOps write path. Do not upgrade its `policySatisfied: true` or CLI zero to release eligibility, invent missing original or ledger proof, or enroll it for live use from this source-only example. The frozen release gate and protected operator approvals are unchanged.
