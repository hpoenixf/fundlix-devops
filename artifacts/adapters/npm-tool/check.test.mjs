import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import {
  mkdtemp,
  mkdir,
  writeFile,
  readFile,
  rm,
  stat,
} from "node:fs/promises";
import { join } from "node:path";
import { execFileSync } from "node:child_process";
import { test } from "node:test";
import { qualify } from "./check.mjs";

async function fixture(t, overrides = {}) {
  const root = await mkdtemp(join(process.cwd(), ".npm-tool-fixture-"));
  t.after(() => rm(root, { recursive: true, force: true }));
  const dir = join(root, "package");
  await mkdir(dir);
  const name = "example-local-tool",
    version = "1.7.4";
  const manifest = {
    name,
    version,
    bin: "cli.mjs",
    scripts: { postinstall: "node hook.mjs" },
    ...overrides,
  };
  await writeFile(join(dir, "package.json"), JSON.stringify(manifest));
  await writeFile(
    join(dir, "hook.mjs"),
    "import {writeFileSync} from 'node:fs';writeFileSync('unexpected-hook','ran');",
  );
  await writeFile(
    join(dir, "cli.mjs"),
    "console.log(JSON.stringify({kind:'demo',result:{ok:true},arg:process.argv[2]}));",
  );
  const artifact = join(root, "tool.tgz");
  execFileSync("tar", ["-czf", artifact, "-C", root, "package"]);
  const bytes = await readFile(artifact);
  const metadata = {
    name,
    version,
    dist: {
      integrity:
        "sha512-" + createHash("sha512").update(bytes).digest("base64"),
    },
  };
  const approvedDigest = createHash("sha256").update(bytes).digest("hex");
  const profile = {
    schema: "npm-tool-check@1",
    name,
    version,
    bin: name,
    args: ["sample"],
    expect: { "result.ok": true, arg: "sample" },
  };
  return {
    root,
    profile,
    metadata,
    artifact,
    approvedDigest,
    slot: join(root, "slot"),
  };
}
const missing = (p) => assert.rejects(stat(p), { code: "ENOENT" });

test("cold-install a real, self-contained package; compare nested smoke assertions and keep the slot immutable", async (t) => {
  const f = await fixture(t);
  const receipt = await qualify(f);
  assert.deepEqual(receipt, {
    schema: "local-tool-qualification@1",
    name: f.profile.name,
    version: f.profile.version,
    digest: { algorithm: "sha256", value: f.approvedDigest },
    byteLength: (await stat(f.artifact)).size,
    checkCount: 2,
    status: "qualified-in-isolated-slot",
  });
  assert.deepEqual(
    JSON.parse(await readFile(join(f.slot, "qualification.json"), "utf8")),
    receipt,
  );
  await missing(
    join(f.slot, "tool", "node_modules", f.profile.name, "unexpected-hook"),
  );
  await assert.rejects(qualify(f), /SLOT_EXISTS/);
  assert.deepEqual(
    JSON.parse(await readFile(join(f.slot, "qualification.json"), "utf8")),
    receipt,
  );
});
test("a valid registry digest without this target’s approved bytes cannot install or produce a receipt", async (t) => {
  const f = await fixture(t);
  await assert.rejects(
    qualify({ ...f, approvedDigest: "0".repeat(64) }),
    /APPROVED_DIGEST_MISMATCH/,
  );
  for (const n of ["tool", "verified.tgz", "qualification.json"])
    await missing(join(f.slot, n));
});
test("no dependency graph, second slot activation, or positive receipt on incorrect output", async (t) => {
  const f = await fixture(t, {
    dependencies: { "unavailable-example": "1.0.0" },
  });
  await assert.rejects(qualify(f), /DEPENDENCIES_NOT_SUPPORTED/);
  await missing(join(f.slot, "tool"));
  await missing(join(f.slot, "qualification.json"));
  const g = await fixture(t);
  const profile = { ...g.profile, expect: { "result.ok": false } };
  await assert.rejects(qualify({ ...g, profile }), /SMOKE_FIELD_MISMATCH/);
  await missing(join(g.slot, "qualification.json"));
});
