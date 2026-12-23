# Fundlix DevOps

**Repeatable, evidence-backed continuous delivery for humans and AI agents.**

Give an AI agent your repository, an authorized deployment target, and an acceptance goal. It should be able to reproduce a documented delivery process instead of improvising commands from chat history.

> Early development: the offline local deployment demonstration and the managed local execution bridge are executable. A real server integration is not yet qualified; do not use this prototype for production deployments.

## Try the local workflow

Requires Python 3.12+ and Node.js 22.14+ on a POSIX host. No keys, cloud account, dependencies to install, paid models, or real server are needed for the synthetic demo.

```sh
python3 -I -B demo/smoke.py --config demo/examples/synthetic.json
```

The demo verifies two data-only artifacts, installs and switches local slots, reads a separate acceptance result, and rolls back to the exact previous artifact. It creates temporary isolated state and leaves no service running. The demo's receipts are **synthetic**, not production qualification.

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

Read [SKILL.md](SKILL.md) before configuring a project. Gather the three inputs (`source`, `target`, `acceptance`); validate them locally; run the synthetic demo; then establish a real, authorized adapter and verify a staging deployment. Never claim that a passing dry run means a server or production release is healthy.

## Connect an authorized host

The [managed host bridge](host/README.md) provides a single `initialize / apply / status / observe` interface around the target administrator’s existing protected service manager. It verifies bytes and exact predecessor identity, dispatches each original intent once, and accepts only separately observed checks. Test the interface on a disposable staging target first. No real systemd deployment is demonstrated yet.

For an npm CLI, [qualify an inactive slot](artifacts/adapters/npm-tool/REHEARSAL.md) without activating it. This is intentionally a separate state from a completed deployment.

## Keep CI cost and operational overhead small

- Put platform-independent build verification, deterministic tests, and synthetic workflows in public repositories when their inputs and output can safely be public.
- Keep private configuration, authorization, protected inputs and private receipts in their protected locations. Do not copy private repository history into an open project.
- Register an authorized deployment request, let the existing target server execute and test it, and return a receipt asynchronously. Do not pay for a hosted runner to wait on the server. Avoid introducing another always-on control plane when an existing runner and durable state suffice.
- Run public CI in the public repository itself. Reusing a public workflow from a private caller does not move the billing account; see [GitHub Actions billing](https://docs.github.com/en/actions/concepts/billing-and-usage#billing-for-reusable-workflows).
- Measure actual runner usage, including retries and failure paths. Estimates are not billing evidence.

## Roadmap

See [the first milestone](https://github.com/hpoenixf/fundlix-devops/issues/1). First establish repeatable offline behavior and a real staging adapter; then extend with reusable GitHub triggers and additional application types. The aim is a small continuous-delivery engine, not a replacement for GitHub Actions or a general-purpose cloud platform.

MIT licensed.
