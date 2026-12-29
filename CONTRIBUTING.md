# Your first contribution

Start with an [unassigned good first issue](https://github.com/hpoenixf/fundlix-devops/issues?q=is%3Aissue+is%3Aopen+no%3Aassignee+label%3A%22good+first+issue%22).
Check the discussion, assignees and linked changes, then search open pull
requests for the issue number and topic. If someone is already working on
it, coordinate there before starting. Otherwise fork the repository, clone
your fork and create a branch from the latest `main` (for example,
`git switch -c docs/first-fix`).

## Check only what you changed

- For documentation, check the links and commands against the checkout
  and run `git diff --check` after using `git add -N` for
  any new files.
- For a deterministic fixture, use synthetic inputs and run the closest
  check in the [public Verify workflow](.github/workflows/verify.yml).
  For example, from the repository root, run
  `(cd protocol && python3 -B -m unittest -v test_deploy_protocol.py)`
  for protocol fixtures. The workflow lists the full set of checks.

For a local walkthrough from a reviewed checkout, follow the
[no-Eval guide](DELIVERY.md#cold-local-install-no-eval-no-github-account).
Use a non-root POSIX account, Python 3.12+ with SQLite, Node 24, private
writable temporary storage and IPv4 loopback. Run
`python3 -I -B demo/upgrade.py --local-no-eval` from the root. It creates
an isolated synthetic target. No deployment host, credentials, private
data or paid services are needed.

Push your branch to your fork and open a pull request against `main`.
Link the issue, describe the change and the synthetic inputs you used,
and list each command with its actual result. Mention skipped checks
and why. An offline pass does not establish live acceptance.
