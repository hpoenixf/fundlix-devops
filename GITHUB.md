# Register an approved GitHub Issue and exit

Use the [workflow template](demo/examples/register-issue.yml) in an existing protected control repository. It is inert in this public repository. The [registration step](host/github_registration.py) sends exactly one `delivery-reference@1` to a dedicated Git branch. It has no deployment credentials or service commands. A successful job means **registered**. The existing receiver performs the work and the notifier returns the observed result to the same Issue later.

## Prove the handoff offline

From the checkout root, run as an ordinary Linux user with Python 3.12+ and Git.

```sh
python3 -B -m unittest -v host.test_github_registration
```

The test uses two local checkouts, a disposable bare Git repository and a fictional Issue. The registration process exits with zero claims. A separate relay fetches the one regular blob and a trusted fixture resolves it. The original executor starts B once. After reopening, the same intent gets readback only, independent acceptance succeeds and the fake Issue API sees one comment. Other cases cover competing writers, a lost push acknowledgement, malformed queue contents, changed intent and a stale parent. No GitHub, billing or host access is needed.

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
