# Can I use Fundlix DevOps for my project?

**Choose your route in five minutes, not deploy to production in five minutes.**
选择适配器，而不是承诺五分钟生产部署。

The [v0.2.0-rc.3 source-only prerelease](https://github.com/hpoenixf/fundlix-devops/releases/tag/v0.2.0-rc.3) is published. Its public end-to-end evidence is synthetic.
It is not a production installer, an arbitrary build/deploy service, or proof of your host's enrollment.
For a later reviewed checkout, distinguish its new evidence from the RC3 archive.

## Two common projects / 两类接入对象

| If your project is… | Public route | First meaningful evidence | What it cannot prove |
| --- | --- | --- | --- |
| An exported public site: one HTML file or an enrolled flat set of HTML/CSS/MJS files, with no backend or private runtime data | [Static Web](artifacts/adapters/static-web/README.md) | Approved actual bytes installed and selected; independent HTTP body digest, length and type match every enrolled resource. The business/browser check is separate. | A valid HTTP response alone is not an interactive UI pass, live acceptance or an authorization to deploy. |
| A self-contained Node CLI with an explicit deterministic JSON smoke operation | [npm tool](artifacts/adapters/npm-tool/README.md) | The compressed package digest matches the approved artifact; the existing isolated offline install produces the expected JSON facts in an **inactive** slot. | No activation, running production service, release acceptance or automatic promotion. |

**Example A:** A static export from your frontend build with one index page and an approved flat CSS/MJS profile can use Static Web if it fits the adapter's published file constraints. A server-rendered Next.js app, FastAPI service, login-backed site, runtime database or an arbitrary build output does not become supported just by selecting this adapter.

**Example B:** A self-contained JSON-file validator CLI with a fixed version and reviewed fixture command can use the npm-tool checker. A CLI that requires runtime dependency downloads, lifecycle scripts, real credentials, or a paid service does not fit this narrow profile. The project supplies expected facts independently; the program's own "success" label is not enough.

## Who provides what / 职责分工

| Role | Owns | Does not need to own |
| --- | --- | --- |
| Your product repository | Builds the reviewed revision and publishes its immutable artifact; its product tests and public docs | The target host, protected approval data, the operator's private configuration |
| Open-source Fundlix DevOps | Existing [protocol and state machine](protocol/PROTOCOL.md), adapter contracts, synthetic fixtures and reusable readback | Your credentials, private source, protected authority or production evidence |
| Your existing protected control repository / operator | Registered target and approved artifact identity; existing [Issue registration](GITHUB.md), authority, signing where required, and acceptance decision | A duplicate deployment worker, a long-running hosted job while the host works |
| Your enrolled target / existing claimant | Original receiver, trusted adapter, independently scoped configuration, actual execution, selected identity and durable receipt | GitHub signing authority or arbitrary code from an Issue |
| Your independent acceptance observer | Observes the actual target and checks the reviewed business result and its original receipt; optional Eval is a separate producer | Deployment authority, assumed success from a notification or CI badge |

You may use the same delivery engine without Eval. Configured-off (`not_requested`) or absent (`not_configured`) is **not** an evaluation pass and is never a new acceptance credential. If you use an evaluation producer, see the [independent evidence seam](protocol/ACCEPTANCE-EVIDENCE.md); the public implementation there is synthetic-only.

## A cold local first step / 先在本机体验

No GitHub account, real credential, paid service, npm installation, or Eval is needed for the existing **synthetic** static A/B/rollback loop. Use an ordinary non-root POSIX account with Python 3.12+, its SQLite module, a validated Node runtime, writable private temporary storage, and loopback access. The [source archive and trusted digest](RELEASE.md#source-archive-candidate) are checked before extraction. Run the existing documented [cold local example](DELIVERY.md#cold-local-install-no-eval-no-github-account); it reads A, B and A back over HTTP, then exits without leaving workers alive. [Reopen the original request](DELIVERY.md#read-an-existing-request) to inspect it without deploying again.

For the existing npm qualification, read [its adapter guide and offline test](artifacts/adapters/npm-tool/README.md) and use its published runtime prerequisites. The integrated [delivery exercise](DELIVERY.md) includes both adapters and synthetic failure/recovery examples; this is optional for the first reading session. Nothing in these exercises installs a live target, grants a new permission, or proves a real deployment.

## Move from reading to your own target / 接入真实环境

Before interpreting any source or test result as live evidence, use the operator's existing approved enrollment and original [host procedure](host/README.md). Choose the actual first deliverable and its identity, fixed target, independent readback and acceptance evidence. Reuse the existing approved request/receipt route, not a second worker or a new credential. For HTTP, observe the real enrolled public URL and required business/browser behavior; for a CLI, preserve only its inactive qualification result until a separately authorized release operation exists. Inspect [protocol](protocol/PROTOCOL.md), [one-operation Issue contract](GITHUB.md#choose-one-operation-per-issue), and [when a step stops](DELIVERY.md#when-a-step-stops) before making any host change.

**A reader ready to proceed should be able to answer:** which of the two supported paths fits? What exactly is the reviewed artifact? Which existing operator owns the real target? What result is sufficient for the current stage, and what remains unverified? If the project does not fit either, document its required adapter and acceptance contract instead of using the existing synthetic examples as a general deployer.
