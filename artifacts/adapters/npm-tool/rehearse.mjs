// Offline qualification of an inactive tool. This utility accepts fixture origins only.
import { createHash } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { qualify } from "./check.mjs";

const need = (ok, err) => {
  if (!ok) throw Error(err);
};
const text = (x, pat) => typeof x === "string" && pat.test(x);
const hex = (x, n) => text(x, /^[0-9a-f]+$/) && x.length === n;
const id = (x) => text(x, /^[1-9][0-9]{0,19}$/);
const label = (x) => text(x, /^[a-zA-Z0-9][a-zA-Z0-9._-]{0,96}$/);
const sha = (s) => createHash("sha256").update(s).digest("hex");
function canonical(v) {
  if (Array.isArray(v)) return "[" + v.map(canonical).join(",") + "]";
  if (v !== null && typeof v === "object")
    return (
      "{" +
      Object.keys(v)
        .sort()
        .map((k) => JSON.stringify(k) + ":" + canonical(v[k]))
        .join(",") +
      "}"
    );
  need(
    v === null ||
      ["boolean", "string"].includes(typeof v) ||
      Number.isFinite(v),
    "INVALID_DOCUMENT",
  );
  return JSON.stringify(v);
}
const equal = (a, b) => canonical(a) === canonical(b);
const read = async (p) => JSON.parse(await readFile(p, "utf8"));

export function bind(m, o, s) {
  need(
    m?.schema === "tool-qualification-target@1" &&
      m.liveEnabled === false &&
      m.operation === "qualify-inactive" &&
      label(m.target) &&
      label(m.environment) &&
      id(m.origin?.repositoryId) &&
      id(m.origin?.ownerId) &&
      Array.isArray(m.origin.command) &&
      m.origin.command.length > 0 &&
      m.origin.command.length <= 8 &&
      text(m.origin.command[0], /^\/[a-z][a-z0-9-]{0,63}$/) &&
      m.origin.command.slice(1).every(label) &&
      id(m.source?.repositoryId) &&
      typeof m.source.tagPrefix === "string" &&
      m.source.tagPrefix.length <= 24 &&
      text(
        m.source.workflow,
        /^\.github\/workflows\/[a-zA-Z0-9_.-]+\.ya?ml$/,
      ) &&
      m.profile?.schema === "npm-tool-check@1" &&
      !("version" in m.profile) &&
      !("name" in m.profile) &&
      Array.isArray(m.source.jobs) &&
      m.source.jobs.length > 0 &&
      m.source.jobs.length <= 24 &&
      m.source.jobs.every(label) &&
      new Set(m.source.jobs).size === m.source.jobs.length,
    "INVALID_TARGET",
  );
  need(
    o?.kind === "fixture-only" && text(o.eventId, /^fixture:[1-9][0-9]{0,17}$/),
    "FIXTURE_ORIGIN_REQUIRED",
  );
  need(
    o.repositoryId === m.origin.repositoryId &&
      o.ownerId === m.origin.ownerId &&
      o.actorId === m.origin.ownerId &&
      o.private === true &&
      o.action === "opened" &&
      o.type === "issue" &&
      o.body === "" &&
      Array.isArray(o.labels) &&
      o.labels.length === 0,
    "ORIGIN_BINDING_MISMATCH",
  );
  need(
    s?.repositoryId === m.source.repositoryId &&
      s.package === m.source.package &&
      text(s.version, /^[a-zA-Z0-9][a-zA-Z0-9.+_-]{0,95}$/) &&
      s.tag === m.source.tagPrefix + s.version &&
      (hex(s.revision, 40) || hex(s.revision, 64)) &&
      hex(s.sha256, 64) &&
      s.workflow === m.source.workflow &&
      Number.isSafeInteger(s.runId) &&
      s.runId > 0 &&
      Number.isSafeInteger(s.runAttempt) &&
      s.runAttempt > 0 &&
      s.conclusion === "success" &&
      m.source.jobs.every(
        (j) => Object.hasOwn(s.jobs ?? {}, j) && s.jobs[j] === "success",
      ) &&
      text(s.sri, /^sha512-[A-Za-z0-9+/]{86}==$/),
    "SOURCE_BINDING_MISMATCH",
  );
  need(
    o.title === [...m.origin.command, s.version, s.revision].join(" "),
    "WRONG_OPERATION",
  );
  return {
    origin: {
      issuer: "github-issue-fixture",
      repositoryId: o.repositoryId,
      eventId: o.eventId,
    },
    target: m.target,
    environment: m.environment,
    operation: m.operation,
    manifestDigest: sha(canonical(m)),
    artifact: {
      repositoryId: s.repositoryId,
      revision: s.revision,
      digest: { algorithm: "sha256", value: s.sha256 },
    },
    package: s.package,
    version: s.version,
    source: {
      publishRun: s.runId,
      publishAttempt: s.runAttempt,
      integrity: s.sri,
    },
  };
}

function receipt(intent, requestDigest, q) {
  need(
    q?.schema === "local-tool-qualification@1" &&
      q.status === "qualified-in-isolated-slot" &&
      q.name === intent.package &&
      q.version === intent.version &&
      equal(q.digest, intent.artifact.digest) &&
      Number.isSafeInteger(q.byteLength) &&
      q.byteLength > 0 &&
      Number.isSafeInteger(q.checkCount) &&
      q.checkCount > 0,
    "QUALIFICATION_MISMATCH",
  );
  return {
    schema: "tool-qualification-rehearsal@1",
    requestDigest,
    origin: intent.origin,
    target: intent.target,
    artifact: intent.artifact,
    qualification: q,
    syntheticOrigin: true,
    liveRequest: false,
    activated: false,
    releaseEligible: false,
  };
}
const create = (path, data) =>
  writeFile(path, canonical(data) + "\n", { flag: "wx", mode: 0o600 });

export async function rehearse({
  manifest,
  origin,
  source,
  metadata,
  archive,
  ledger,
}) {
  const intent = bind(manifest, origin, source);
  need(
    metadata?.name === intent.package &&
      metadata.version === intent.version &&
      metadata.dist?.integrity === source.sri,
    "REGISTRY_MISMATCH",
  );
  const key = sha(canonical(intent)),
    dir = join(ledger, sha(canonical(intent.origin)));
  const file = (n) => join(dir, n);
  // Unique original event claims before effect. An interrupted attempt stays observe-only.
  try {
    await mkdir(dir, { mode: 0o700 });
  } catch (e) {
    if (e.code !== "EEXIST") throw e;
    let saved;
    try {
      saved = await read(file("intent.json"));
    } catch {
      throw Error("UNKNOWN_OBSERVE_ORIGINAL_ONLY");
    }
    need(equal(saved, { requestDigest: key, intent }), "ORIGIN_CONFLICT");
    let seen, q;
    try {
      seen = await read(file("fixture-receipt.json"));
      q = await read(join(dir, "inactive", "qualification.json"));
    } catch {
      throw Error("UNKNOWN_OBSERVE_ORIGINAL_ONLY");
    }
    need(
      q.checkCount === Object.keys(manifest.profile.expect).length &&
        equal(seen, receipt(intent, key, q)),
      "RECEIPT_CONFLICT",
    );
    return { ...seen, disposition: "original-readback-only" };
  }
  await create(file("intent.json"), { requestDigest: key, intent });
  const profile = {
    ...manifest.profile,
    name: intent.package,
    version: intent.version,
  };
  const q = await qualify({
    profile,
    metadata,
    artifact: archive,
    approvedDigest: source.sha256,
    slot: file("inactive"),
  });
  need(
    q.checkCount === Object.keys(profile.expect).length,
    "QUALIFICATION_MISMATCH",
  );
  const result = receipt(intent, key, q);
  await create(file("fixture-receipt.json"), result);
  return { ...result, disposition: "first-local-qualification" };
}

if (
  process.argv[1] &&
  resolve(process.argv[1]) === fileURLToPath(import.meta.url)
) {
  try {
    const args = process.argv.slice(2);
    need(args.length === 6, "USAGE");
    const [m, o, s, d, archive, ledger] = args;
    const [manifest, origin, source, metadata] = await Promise.all(
      [m, o, s, d].map(read),
    );
    console.log(
      JSON.stringify(
        await rehearse({ manifest, origin, source, metadata, archive, ledger }),
      ),
    );
  } catch (e) {
    console.error(/^[A-Z_]+$/.test(e.message) ? e.message : "REHEARSAL_FAILED");
    process.exitCode = 1;
  }
}
