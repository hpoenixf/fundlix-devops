# Fundlix DevOps

**Repeatable, evidence-backed continuous delivery for humans and AI agents.**

Give an AI agent your repository, an authorized deployment target, and an acceptance goal. It should be able to reproduce a documented delivery process instead of improvising commands from chat history.

> The public receiver components have been exercised together with a local Git queue, an offline npm install and an in-memory Issue API. This is not a live host qualification.

[Developer docs](https://fundlix.net/developers/devops/) · [开发者文档](https://fundlix.net/zh-CN/developers/devops/) · [Five-minute adapter selection / 外部项目接入速查](INTEGRATION.md)

**中文速读 · 新版本上线后，怎么确认用户看到的就是这一版？**

下面的第一个示例会在本机启动一个临时网站，先展示 A 版，换成 B 版，再回退到 A 版。每一步都会发起 HTTP 请求，核对网站实际返回的内容。你可以对照本地记录，看看每次切换是否生效。

请用普通用户账号，在 POSIX 系统上准备 Python 3.12 及以上版本和 Node，使用已独立核验的源码归档或审查过的源码。这个演练无需真实凭据，也不会部署到生产服务器。当前提供的是候选源码，演练结果只说明本机的运行情况。

## Try the no-Eval local source candidate

From an independently verified [source archive](RELEASE.md#source-archive-candidate)
or reviewed checkout, use a non-root POSIX account with Python 3.12+ and Node.
No GitHub account, npm, real credential, Eval, Docker or provider is needed.

```sh
python3 -I -B demo/upgrade.py --local-no-eval
```

It runs a fresh synthetic static A/B/rollback with actual HTTP readback,
one local ledger and no lingering workers. Use [cold install and original
request readback](DELIVERY.md#cold-local-install-no-eval-no-github-account).
For five application operations on the initially enrolled worker, followed by
two receiver upgrades and lost-acknowledgement recovery, run [the forward exercise](DELIVERY.md#two-forward-upgrades-in-one-cold-installation)
with `python3 -I -B demo/upgrade.py --local-forward`.
To replace the outer supervisor on the next run of the same unit, try the
[signed code-only capsule exercise](DELIVERY.md#signed-supervisor-capsules)
with `python3 -I -B demo/capsule.py`.
The [v0.2.0-rc.3 source-only prerelease](https://github.com/hpoenixf/fundlix-devops/releases/tag/v0.2.0-rc.3) is published; it is not a production installer or evidence of real host qualification. Later reviewed source changes are not in that archive.

## Try the complete delivery flow

From a reviewed checkout on Linux, use a non-root account with Python 3.12+, Node 24, npm, tar, Git and loopback access.

```sh
python3 -I -B demo/upgrade.py
```

Follow [installation, normal upgrades and recovery](DELIVERY.md) to trace nine synthetic requests through the Git inbox, durable claim, independent checks and original notification. The exercise covers executor replacement, a configuration change, disposable SQL, inactive npm qualification and a static Web release with exact rollback. To inspect a result after shutdown, [save and reopen a receipt](DELIVERY.md#read-an-existing-request) without starting another exercise. See [candidate scope](RELEASE.md) and [#20](https://github.com/hpoenixf/fundlix-devops/issues/20).

For a site with separate CSS and JavaScript, run the [flat bundle exercise](artifacts/adapters/static-web/README.md#planned-receiver-for-an-enrolled-bundle). Use the [saved cost summary](demo/README.md#summarize-saved-receiver-costs) to compare recorded requests without running delivery again.

## Optional: try the local example

Requires Python 3.12+ and Node.js 22.14+ on a POSIX host. No keys, cloud account, dependencies to install, paid models, or real server are needed for the synthetic demo.

```sh
python3 -I -B demo/smoke.py --config demo/examples/synthetic.json
```

The demo verifies two data-only artifacts, installs and switches local slots, reads a separate acceptance result, and rolls back to the exact previous artifact. It creates temporary isolated state and leaves no service running. The demo's receipts are **synthetic**, not production qualification.

## Choose a single operation

[Use one approved request](GITHUB.md#choose-one-operation-per-issue) to evaluate, deploy, publish, roll back or upgrade the executor. Each product has its own artifact and release policy. The following stages describe the deployment example only.

## A simple mental model

| Stage | Evidence |
| --- | --- |
| Build and identify | Immutable revision, artifact and digest |
| Verify and install | Checked bytes; isolated installation slot |
| Switch and observe | Actual active artifact identity |
| Accept | Independent checks and final receipt |
| Recover | Exact previous **accepted** artifact; unknown outcomes are read back, not blindly retried |

The delivery engine is independent of the project being delivered. A project-specific adapter owns how to install, start, check and recover that project. The operator owns the authorized target and permitted source. The open-source code neither stores deployment secrets nor treats an arbitrary request as authorization.

## For AI agents

Use [SKILL.md](SKILL.md) to identify the authorized source, target and acceptance goal. For an existing target, start with its real request and receiver, not the demo.

## Connect an authorized host

Keep the operator’s existing Issue router, single claimant and notifier. The router [registers one approved Issue and exits](GITHUB.md). The server [fetches the queued packet](host/README.md), checks authorization and claims it using the existing deployment process. It sends the observed result back to the original Issue. A queue record or comment is not evidence that a service changed. [Summarize the existing independent delivery readbacks](host/README.md#read-delivery-progress-without-dispatching-another-request) to see a missing or stale check without losing a completed evaluation or triggering another request.

For several projects or environments, the [local delivery monitor](host/README.md#monitor-existing-receipts-and-log-sources) shows the same bound readbacks beside independently observed, redacted event metadata and source coverage. It does not collect raw logs, contact a server or authorize an operation.

For a self-contained npm CLI, the claimant may [qualify the verified package in an inactive slot](artifacts/adapters/npm-tool/README.md). Record the artifact digest and observed checks. Do not switch the active service or report a production release.

For an already authorized public static Web target, the claimant can [install a verified HTML page in an inactive slot, select it and independently observe its HTTP bytes](artifacts/adapters/static-web/README.md). Reuse the existing Web server and original receiver/receipt path; no new application daemon is needed. The static adapter does not decide authorization or run a private application.

The optional `host/once.py` and `demo/smoke.py` examples exercise local supervision and rollback in isolation. They are not prerequisites, additional host services, or a second claimant for an existing target.

## Keep CI cost and operational overhead small

- Put platform-independent build verification, deterministic tests, and synthetic workflows in public repositories when their inputs and output can safely be public.
- Keep private configuration, authorization, protected inputs and private receipts in their protected locations. Do not copy private repository history into an open project.
- Register an authorized deployment request, let the existing target server execute and test it, and return a receipt asynchronously. Do not pay for a hosted runner to wait on the server. Avoid introducing another always-on control plane when an existing runner and durable state suffice.
- Run public CI in the public repository itself. Reusing a public workflow from a private caller does not move the billing account; see [GitHub Actions billing](https://docs.github.com/en/actions/concepts/billing-and-usage#billing-for-reusable-workflows).
- Measure actual runner usage, including retries and failure paths. Estimates are not billing evidence.

## Roadmap

See [the first milestone](https://github.com/hpoenixf/fundlix-devops/issues/1). First establish repeatable offline behavior and a real staging adapter; then extend the same route only where a real target needs it. The aim is a small continuous-delivery engine, not a replacement for GitHub Actions or a general-purpose cloud platform.

MIT licensed.
