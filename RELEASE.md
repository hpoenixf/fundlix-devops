# Fundlix DevOps 0.2.0-rc.2

Review candidate for [#20](https://github.com/hpoenixf/fundlix-devops/issues/20), extending [#1](https://github.com/hpoenixf/fundlix-devops/issues/1). This source candidate has no published package or tag. All new end-to-end evidence is synthetic.

## Compatibility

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
