# Qualify a tool by original request (offline)

Bring a trusted target profile, not a command from an issue. This optional wrapper proves how a private control plane can bind the request to a particular repository, revision, package and acceptance goal while the implementation stays public. All regression fixtures are fictional and generated on demand:

    node --test artifacts/adapters/npm-tool/rehearse.test.mjs

The test starts a clean Node process, builds a self-contained example package, installs the new inactive slot, runs the actual CLI, removes the input archive, and then starts a second process. It must read the original receipt without installing again. Changing the meaning of the request, losing a terminal receipt, or substituting a contradictory observation cannot start another attempt.

For your own **reviewed, fixture-only** package, call:

    node artifacts/adapters/npm-tool/rehearse.mjs TARGET.json ORIGIN.json PUBLISHED_SOURCE.json VERSION.json EXACT.tgz EXISTING_PRIVATE_REHEARSAL_DIR

Use a new directory owned by the local operator. It must not be shared with untrusted writers. The four JSON shapes and a working example are in the test. The target supplies the allowed control repository and owner IDs (decimal strings), exact command tokens, environment, source repository, package name, tag prefix, workflow, successful job names, and CLI smoke assertions. The source record binds the version, full revision, published run/attempt, compressed SHA-256 and registry SHA-512 SRI; the registry metadata must match. The script accepts only an explicitly simulated origin named fixture:N. A private profile may carry operator-only pin/provenance metadata; keep the full file private.

The output and saved receipt are local **qualification evidence**. They cannot attest to GitHub identity, grant live authority, switch active services, authorize promotion, recover a failed release, or prove that a remote server deployed anything. Missing evidence stays unknown. Only your existing authorized transport can authenticate the real original event and the independent host observation. Passing owner IDs as JSON is not authentication.

Run the long synthetic tests in the public engine's own standard-runner workflow. Register private requests, private configuration and final receipts in the private control repository; offload actual installation to the authorized host without keeping a GitHub runner polling. A private workflow calling a public reusable workflow still bills the caller. Server, model and GitHub costs are separate.
