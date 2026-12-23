import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { execFileSync } from "node:child_process";
import {
  mkdir,
  mkdtemp,
  readFile,
  rm,
  writeFile,
  readdir,
} from "node:fs/promises";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import { bind, rehearse } from "./rehearse.mjs";
const cli = fileURLToPath(new URL("./rehearse.mjs", import.meta.url));
const base = {
  schema: "tool-qualification-target@1",
  liveEnabled: false,
  operation: "qualify-inactive",
  target: "example-tool",
  environment: "sandbox",
  origin: {
    repositoryId: "111111",
    ownerId: "222222",
    command: ["/try", "sample"],
  },
  source: {
    repositoryId: "333333",
    tagPrefix: "rel-",
    package: "@example/fixture-cli",
    workflow: ".github/workflows/package.yml",
    jobs: ["test", "ship"],
  },
  profile: {
    schema: "npm-tool-check@1",
    bin: "sample-cli",
    args: ["example"],
    expect: { schema: "example-smoke@1", "result.count": 3 },
  },
};
const revision = "a".repeat(40),
  version = "1.2.3-beta.1";
const metadata = { name: base.source.package, version };
const origin = {
  kind: "fixture-only",
  eventId: "fixture:1",
  repositoryId: base.origin.repositoryId,
  ownerId: base.origin.ownerId,
  actorId: base.origin.ownerId,
  private: true,
  action: "opened",
  type: "issue",
  body: "",
  labels: [],
  title: "/try sample " + version + " " + revision,
};
const source = {
  repositoryId: base.source.repositoryId,
  package: metadata.name,
  version,
  tag: "rel-" + version,
  revision,
  sha256: "a".repeat(64),
  sri: "sha512-" + "a".repeat(86) + "==",
  workflow: base.source.workflow,
  runId: 1,
  runAttempt: 2,
  conclusion: "success",
  jobs: { test: "success", ship: "success" },
};

test("binding comes from the target profile; another project and command need no code change", () => {
  assert.equal(bind(base, origin, source).target, "example-tool");
  const other = {
    ...base,
    target: "different",
    environment: "test",
    origin: {
      repositoryId: "444444",
      ownerId: "555555",
      command: ["/qualify"],
    },
    source: {
      repositoryId: "666666",
      tagPrefix: "",
      package: "different-tool",
      workflow: ".github/workflows/ship.yml",
      jobs: ["package"],
    },
  };
  const x = bind(
    other,
    {
      ...origin,
      repositoryId: "444444",
      ownerId: "555555",
      actorId: "555555",
      title: "/qualify " + version + " " + revision,
    },
    {
      ...source,
      repositoryId: "666666",
      package: "different-tool",
      workflow: other.source.workflow,
      jobs: { package: "success" },
      tag: version,
    },
  );
  assert.deepEqual(
    [x.target, x.environment, x.artifact.repositoryId, x.origin.repositoryId],
    ["different", "test", "666666", "444444"],
  );
  for (const patch of [
    { kind: "live" },
    { eventId: "300" },
    { title: "/publish " + version },
    { private: false },
    { actorId: "111111" },
    { action: "edited" },
  ])
    assert.throws(() => bind(base, { ...origin, ...patch }, source));
  for (const patch of [
    { repositoryId: "777777" },
    { jobs: { test: "success", ship: "failure" } },
    { tag: "rel-FUTURE" },
  ])
    assert.throws(
      () => bind(base, origin, { ...source, ...patch }),
      /SOURCE_BINDING/,
    );
  assert.throws(
    () => bind({ ...base, liveEnabled: true }, origin, source),
    /INVALID_TARGET/,
  );
});

test("fresh process can qualify a real locally built package once; cold readback cannot install, reactivate or mask uncertainty", async (t) => {
  const root = await mkdtemp(join(process.cwd(), ".qualification-fixture-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const pkg = join(root, "package"),
    ledger = join(root, "state");
  await mkdir(pkg);
  await mkdir(ledger);
  await writeFile(
    join(pkg, "package.json"),
    JSON.stringify({ ...metadata, bin: { "sample-cli": "cli.mjs" } }),
  );
  await writeFile(
    join(pkg, "cli.mjs"),
    "console.log(JSON.stringify({schema:'example-smoke@1',result:{count:3}}))",
  );
  const archive = join(root, "fixture.tgz");
  execFileSync("tar", ["-czf", archive, "-C", root, "package"]);
  const bytes = await readFile(archive);
  const digest = (alg, enc) => createHash(alg).update(bytes).digest(enc);
  const s = {
      ...source,
      sha256: digest("sha256", "hex"),
      sri: "sha512-" + digest("sha512", "base64"),
    },
    d = { ...metadata, dist: { integrity: s.sri } };
  const files = [];
  for (const [name, value] of Object.entries({
    manifest: base,
    origin,
    source: s,
    metadata: d,
  })) {
    const p = join(root, name + ".json");
    await writeFile(p, JSON.stringify(value));
    files.push(p);
  }
  const runCli = () =>
    JSON.parse(
      execFileSync(process.execPath, [cli, ...files, archive, ledger], {
        encoding: "utf8",
      }),
    );
  const one = runCli();
  assert.deepEqual(
    [
      one.disposition,
      one.qualification.checkCount,
      one.liveRequest,
      one.activated,
      one.releaseEligible,
    ],
    ["first-local-qualification", 2, false, false, false],
  );
  await rm(archive);
  const same = runCli();
  assert.equal(same.disposition, "original-readback-only");
  assert.equal(same.requestDigest, one.requestDigest);
  const params = {
    manifest: base,
    origin,
    source: s,
    metadata: d,
    archive,
    ledger,
  };
  await assert.rejects(
    rehearse({ ...params, source: { ...s, runAttempt: 3 } }),
    /ORIGIN_CONFLICT/,
  );
  const [entry] = await readdir(ledger);
  const envelope = join(ledger, entry, "fixture-receipt.json");
  await writeFile(envelope, JSON.stringify({ ...one, activated: true }));
  await assert.rejects(rehearse(params), /RECEIPT_CONFLICT/);
  await rm(envelope);
  await assert.rejects(rehearse(params), /UNKNOWN_OBSERVE_ORIGINAL_ONLY/);
});
