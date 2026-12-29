# Fundlix DevOps 0.2.0-rc.2

Review candidate for [#20](https://github.com/hpoenixf/fundlix-devops/issues/20), extending [#1](https://github.com/hpoenixf/fundlix-devops/issues/1). This source candidate has no published package or tag. All new end-to-end evidence is synthetic.

## Source archive candidate

The current A/C/D integration is an unpublished **source** candidate built
on reviewed RC2 changes. It uses the v2 target/plan contract and version-4
ledger, and refuses earlier ledger files. The RC2 configuration below
describes the historical candidate, not an implicit live migration.
Do not use an unreviewed PR ref or mutable latest branch as an install pin.

A standard Git source archive is the distribution; no new package protocol,
installer, bundled runtime or dependency download is needed. The existing
public Verify workflow remains offline. In the trusted release checkout,
substitute the independently reviewed full source commit:

```sh
(
  set -eu
  reviewed='<full-reviewed-commit-sha>'
  test "$(git rev-parse "$reviewed^{commit}")" = "$reviewed"
  git rev-parse "$reviewed^{tree}"
  archive="fundlix-devops-$reviewed.tar.gz"
  git archive --format=tar.gz --prefix=fundlix-devops/ "$reviewed" > "$archive"
  python3 -I -c 'import hashlib, sys
with open(sys.argv[1], "rb") as f:
    print(hashlib.file_digest(f, "sha256").hexdigest(), sys.argv[1])' "$archive"
)
```

Record the exact revision, tree, archive size and SHA-256 in the independently
trusted protected release record. A future official release may give this
same reviewed artifact a version tag. No new official tag or anonymous
Internet download of A/C/D is claimed by the current local source candidate.
Only attach the audited tracked tree, not a working directory containing
credentials, state, caches or logs.

An anonymous consumer downloads the exact reviewed artifact without credentials
using its approved HTTPS URL, obtains the **expected SHA-256 through a trusted
release record** (not arbitrary self-described download metadata), and
checks it before extracting into a new private directory:

```sh
(
  set -eu
  : "${APPROVED_RELEASE_URL:?set the approved HTTPS archive URL}"
  : "${EXPECTED_SHA256:?set the SHA-256 from the trusted release record}"
  work=$(mktemp -d)
  curl --fail --location --proto '=https' "$APPROVED_RELEASE_URL" -o "$work/devops.tar.gz"
  python3 -I - "$work/devops.tar.gz" "$EXPECTED_SHA256" <<'PYTHON'
import hashlib, sys
with open(sys.argv[1], "rb") as archive:
    actual = hashlib.file_digest(archive, "sha256").hexdigest()
if actual != sys.argv[2].lower():
    sys.exit("Release checksum mismatch; stopping before extraction")
PYTHON
  tar -xzf "$work/devops.tar.gz" -C "$work"
  cd "$work/fundlix-devops"
  python3 -I -B demo/upgrade.py --local-no-eval
)
```

Run the whole block in a POSIX-compatible shell (including macOS zsh). It uses the
already-required Python standard library on both Linux and macOS; no separate
checksum utility is needed. The subshell stops on error without exiting your
interactive shell. Do not extract an unverified archive. The ordinary local scenario needs
Python 3.12+ and an installed Node runtime with standard crypto, with no Git,
npm, provider or supplied credential at execution time. See
[the cold local CLI and readback](DELIVERY.md#cold-local-install-no-eval-no-github-account).
A local loopback anonymous source download and cold extraction exercise does
not establish official Internet publication, live issuer trust or production
transfer permission. The separate protected release, external-host
enrollment, and independent live qualification remain mandatory.

## Historical RC2 compatibility

These are the original RC2 notes. They do not describe adoption of the new ledger.

- Keep the original `deploy-target@1`, exact origins, legacy unplanned requests and existing version-2 ledger. Opening it for writes adds observation history, release bindings, notification reservations and measured stage totals. Read-only queries never create tables. The existing unique target claim and accepted checkpoint remain authoritative. Preserve private state and use a consistent reader/writer version while planned operations are open.
- RC2 requires the original activation ID and verified source pins for planned executor generations. RC1 cannot establish that missing history retroactively. Start a fresh isolated fixture or reconcile prior state under operator authority before adopting this contract. Never reset a live claim. Planned release adapters must implement the new `reauthorize` keyword.
- Upgrade the installed receiver and its trusted resolver together before sending planned intents. The original standalone `once.py` helper rejects these intents. The native slot switch and single-page and bundle APIs remain available. At the RC2 checkpoint only the one-page Web adapter had an integrated Python bridge. The [follow-up bundle adapter](artifacts/adapters/static-web/README.md#planned-receiver-for-an-enrolled-bundle) requires separate profile enrollment.
- The new guide assumes non-root Linux with Python 3.12+, Node 24, npm, tar, Git and loopback. The stable launcher, idle check, policy approval, original notifier and independent observers remain operator responsibilities. Keep incompatible components and unsupported database dialects out of the selection.

## Reproduce from a clean checkout

Check out the exact reviewed revision. Run the [public verification workflow](.github/workflows/verify.yml) commands from the root.

```sh
node --test artifacts/artifact.test.mjs artifacts/adapters/npm-tool/*.test.mjs artifacts/adapters/static-web/*.test.mjs
(cd protocol && python3 -B -m unittest -v test_deploy_protocol.py)
(cd demo && python3 -B -m unittest -v test_smoke.py && python3 -I -B smoke.py --config examples/synthetic.json)
python3 -B -m unittest discover -s host -p 'test_*.py' -v
python3 -I -B demo/upgrade.py
python3 -I -B demo/upgrade.py --reference
git status --short
```

The existing host discovery step includes the integrated CLI and adverse cases. The additional CLI invocation above is for an independent cold-checkout review. Follow [the snapshot example](DELIVERY.md#read-an-existing-request) to repeat a query after shutdown.

## Review checklist

- [ ] Verify the exact head and public CI conclusion. Review the source resolver, frozen grant, archive and inner digest boundaries.
- [ ] Check the [nine receipts](DELIVERY.md#first-run), two verified no-ops, exact previous selections, independent schema and policy checks, and single notification per origin.
- [ ] Check process exit after activation, stale or conflicting proof, competing claims, lost SQL acknowledgement, failed business acceptance and authorized rollback. Confirm no unrequested retry.
- [ ] Revoke a grant during the predecessor probe or idle transition. Verify A remains running. Confirm a lost notification cannot be sent twice. Check the last 512 events, event IDs on repeated timeouts and superseded observations after rollback.
- [ ] Check that no private data, credentials, host settings, external side effects or untracked fixture state entered the candidate.
- [ ] Before any live support claim, obtain separate operator authorization and observe a real staging receiver, source, handoff, rollback compatibility, service checks and notification. Obtain real billing evidence separately.

Recommend source review and isolated trials only. Live staging qualification from #1 remains open.
