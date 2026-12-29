# Qualify an npm tool in an inactive slot

Use this adapter when your release is a **self-contained Node CLI** that already has a small deterministic smoke command with JSON output. Preparation is local. It never starts a daemon, switches a live target or changes a global npm installation. Web applications that need a database, and packages that fetch runtime dependencies, require a different adapter.

The [integrated fixture](../../../demo/adapters.py) invokes this same checker in a request-specific inactive directory. Reopening verifies the original qualification and stored package. A missing receipt holds the claim and leaves the service generation unchanged. [Run the full exercise](../../../DELIVERY.md).

## Tell your AI three things

1. **What will be installed?** Supply your authorized source repository, exact revision and npm package version. The upstream resolver must verify this association and pin a SHA-256 of the actual .tgz, not its expanded directory. Do not take the approved digest from the untrusted job that hands you a file.
2. **Where may it run?** Give the host operator an existing private parent directory for new, inactive slots. Use a least-privileged user, Node 24+, npm, and POSIX tar. The empty slot name must not already exist. No cloud credential belongs in the public profile.
3. **What proves it works?** Choose the package's declared bin, explicit arguments and a few stable facts from its JSON output. Pick an operation that works on fixtures, not one that calls real users, models or billable services. Do not outsource the expected answers to the program being tested.

Keep the profile in the trusted configuration, separate from the issue or request that asks for a deployment:

    {
      "schema": "npm-tool-check@1",
      "name": "@example/validator",
      "version": "1.2.0",
      "bin": "example-validate",
      "args": ["sample", "--json"],
      "expect": {"schema": "example-report@1", "totals.failed": 0}
    }

These names stand for your package; for an executable no-key example, run the test below from the repository root. The adapter accepts exactly five positional arguments. VERSION_JSON contains the registry record for one version (name, version, dist.integrity); ARCHIVE is the compressed file obtained by your trusted transport. APPROVED_SHA256 is a 64-character lower-case hex digest bound to the request by the controller.

    node artifacts/adapters/npm-tool/check.mjs PROFILE.json VERSION_JSON ARCHIVE.tgz APPROVED_SHA256 NEW_SLOT
    node --test artifacts/adapters/npm-tool/check.test.mjs

The tarball is copied while hashing; **only those verified bytes** are passed to npm. The adapter declines dependency graphs, doesn't inherit caller environment credentials, starts npm with a fresh cache and no user configuration, and runs npm install offline with lifecycle scripts disabled. It resolves the declared JS binary inside the resulting package; it does not execute arbitrary shell strings from a deployment issue. Only the pass/fail and number of matched fields enter the receipt. Dotted paths compare scalar facts using exact types.

A passing command emits a JSON receipt to stdout and writes the same value to NEW_SLOT/qualification.json. It means “installed and passed these checks in this inactive slot.” It does **not** mean “deployed”, “live”, “accepted by production”, or “ready to promote automatically”. On failure the command exits nonzero with no success receipt. A failed new directory may remain for investigation; never retry by overwriting an existing slot or assume failure stopped another attempt. Use a fresh attempt slot after reconciling the first.

## One-time host setup and daily operation

Bootstrap once, through the operator's existing authorized host-update path: pin the reviewed adapter/engine revision, assign a dedicated local user and writable parent, allow the source/target pair privately, and configure the existing worker to call this adapter when that target's request arrives. Protect the profile and resolver settings from request authors; store secret values outside git. For tools other than trusted no-network fixtures, enforce no egress, file permissions and runtime limits in an **OS-level sandbox**. npm's offline switch limits npm, not arbitrary Node programs.

Day to day, a GitHub Issue or Action can register the immutable target request and return immediately. The existing approved worker can fetch and qualify it and post the digest-qualified receipt back to the original request; that controller is a separate component, and this command does **not** install that event transport. Activation, live health, previous-slot retention and rollback require their own target-specific operation and receipt. There is no need for each release to SSH into a machine or for GitHub to hold a paid runner open during the smoke.

## Put work where it belongs

| Location | Run here | Never send here |
| --- | --- | --- |
| Public engine repository | Public contract, pure verification, synthetic integration fixtures and public package checks on standard hosted runners. Trigger these jobs in the public repository itself. | Host identity, private test input, target configuration or raw private receipts. Never connect a public PR job to your production worker. |
| Private instance repository | Keep authorized target/profile references, private acceptance files and original request/final receipt. Register the request and exit. | Polling loops, idle runners, long installs or long acceptance jobs. No plaintext secrets. |
| Existing target worker | Asynchronously perform the real authorized install and target-specific checks; return only the required result to the original private request. | Treating a public fixture result as a live installation, or putting a private result into public artifacts. |

Public code is not automatically free execution: GitHub bills reusable workflows to the **calling** workflow. Standard GitHub-hosted runners used by public repositories have no compute charge; larger runners can be billed even for a public repository, and artifacts and cache have their own rules. See [GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions) and [billing for reusable workflows](https://docs.github.com/en/actions/concepts/billing-and-usage#billing-for-reusable-workflows).

For each release record the actual repository, workflow/run ID, runner class, run attempts, billed minutes and available official charge. Keep host duration separate; keep model and server expenses separate from Actions. Missing billing data is unknown, not zero. Verify the billing export before describing savings as realized.

### Hosts that deny writable/executable memory

For an already enrolled non-root **qualification of a fixture-only CLI**, start the same adapter with `node --jitless artifacts/adapters/npm-tool/check.mjs …`. This explicitly keeps V8 JIT off in the npm installer and installed CLI too. It never copies arbitrary `NODE_OPTIONS` or derives flags from the submitted package. Ordinary invocations are unchanged. Expect lower CPU performance and possible incompatibility with tools requiring WebAssembly/JIT; report qualification failure rather than relaxing the host's memory policy. This does not configure a live host, grant access, start the evaluator, or authorize model traffic.

## If an inactive check fails

From the repository root run `node --test artifacts/adapters/npm-tool/check.test.mjs`. These tests create disposable local packages. The negative tests **pass** when the adapter rejects the package or check as expected. Run only these synthetic fixtures for reproduction.

The following results were observed with the fictional CLI returning `{"result":{"ok":true}}`. The first row uses an empty expectation in a disposable copy of the profile. The other failures are covered by the [checked-in fixtures](check.test.mjs).

| Input change | First failed stage and CLI code | What remained in the new slot |
| --- | --- | --- |
| `expect: {}` | Profile, `INVALID_EXPECTATION` | No slot created |
| Correct registry integrity, wrong approved SHA-256 | Archive, `APPROVED_DIGEST_MISMATCH` | No verified archive or install |
| Declare a runtime dependency | Package shape, `DEPENDENCIES_NOT_SUPPORTED` | `verified.tgz`, no tool |
| Require `"result.ok": false` | Installed smoke result, `SMOKE_FIELD_MISMATCH` | Verified archive and installed tool |

Each failed CLI run exited 1 with empty stdout and no `qualification.json`. Check the approved digest, package manifest or declared scalar against the **original** request at the indicated stage. Keep the slot intact. If the result or response is missing, read back that request and its evidence before considering a separately authorized new attempt. Never overwrite the slot, weaken an expectation to make it pass or switch a service to troubleshoot. Even a successful receipt applies only to the inactive tool.
