# fundlix-devops: verify a deployable archive, without deploying it

This small dependency-free Node.js component compares the **bytes that will be installed** with expected metadata from a trusted source. An Actions wrapper zip is not a substitute for the contained install archive. It reads local files only and never extracts or executes them.

## Try it

Run with Node.js 24 or later (tested on 24). No installation, account, API key or cloud service is required for the tests. Run these commands from the repository root:

    node --test artifacts/artifact.test.mjs

In your existing retrieval step, save the metadata and archive for one exact release. The first command takes GitHub Release JSON and a GNU-format checksum manifest; the second takes the npm registry JSON for **one version**, not the whole package history. Supply the expected tag/filename or package/version yourself rather than inferring them from a fetched file.

    node artifacts/cli.mjs github-release release.json SHA256SUMS v1.2.0 example-linux.tar.gz ./example-linux.tar.gz
    node artifacts/cli.mjs npm version.json @example/tool 1.2.0 ./example-tool.tgz

For GitHub, a unique named file and checksum entry must agree; asset size and the provider's asset digests, if present, are cross-checked. For npm, the exact package name and version must match and sha512 SRI is required. npm unpackedSize is not the compressed archive's length. Both forms return a common SHA-256 of the actual archive bytes and retain the original digest for comparison.

On success, stdout contains a single JSON object with schema, digest, byteLength and sourceDigest. On failure the exit status is nonzero; there is no success receipt. No URLs, local paths, repository names or configuration are echoed in that object.

## Trust and scope

Do not trust metadata supplied by the same unauthenticated party as an archive. Your trusted resolver must independently pin the authorized source repository's stable ID, exact revision and publisher/release identity. Fetch upstream metadata using the appropriate existing trust policy. Neither a digest match nor an output of this tool grants permission to install, marks an environment healthy, proves a tag was signed or permits promotion.

Use the digest and byte count as *inputs* to the deployment controller's identity (repository, revision, target and content digest). Read back a separate install/health receipt after activation; do not infer it from byte verification. The API can also take a bounded byte stream from your own transport; set transfer size and timeouts in that transport. No service or infrastructure is included.
