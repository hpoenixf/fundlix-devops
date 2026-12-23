// Local, inactive-slot qualification. Source identity and target authorization belong to the controller.
import { constants } from "node:fs";
import {
  mkdir,
  open,
  realpath,
  rename,
  unlink,
  writeFile,
} from "node:fs/promises";
import { spawnSync } from "node:child_process";
import { dirname, join, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { npmVersion, verifyArtifact } from "../../artifact.mjs";

const need = (ok, code) => {
  if (!ok) throw Error(code);
};
const simple = (s) =>
  typeof s === "string" &&
  s.length > 0 &&
  s.length <= 256 &&
  !/[\x00-\x1f\x7f]/.test(s);
const scalar = (v) =>
  v === null || typeof v === "boolean" || Number.isFinite(v) || simple(v);
const npmName = /^(?:@[a-z0-9][a-z0-9._-]*\/)?[a-z0-9][a-z0-9._-]*$/;
const validSha = (s) => typeof s === "string" && /^[a-f0-9]{64}$/.test(s);
const own = (o, k) =>
  o !== null && typeof o === "object" && Object.hasOwn(o, k);
function validate(p) {
  need(
    p?.schema === "npm-tool-check@1" &&
      simple(p.name) &&
      npmName.test(p.name) &&
      simple(p.version) &&
      simple(p.bin) &&
      /^[a-zA-Z0-9][a-zA-Z0-9._-]*$/.test(p.bin) &&
      Array.isArray(p.args) &&
      p.args.length <= 12 &&
      p.args.every(simple) &&
      p.expect &&
      !Array.isArray(p.expect) &&
      typeof p.expect === "object",
    "INVALID_PROFILE",
  );
  const tests = Object.entries(p.expect);
  need(
    tests.length > 0 &&
      tests.length <= 24 &&
      tests.every(
        ([k, v]) =>
          /^[a-zA-Z][a-zA-Z0-9_-]*(?:\.[a-zA-Z][a-zA-Z0-9_-]*){0,7}$/.test(k) &&
          scalar(v),
      ),
    "INVALID_EXPECTATION",
  );
  return tests;
}
function tool(cmd, args, opts, err) {
  const p = spawnSync(cmd, args, {
    ...opts,
    encoding: "utf8",
    timeout: 25000,
    maxBuffer: 1024 * 1024,
    stdio: ["ignore", "pipe", "pipe"],
  });
  need(!p.error && p.status === 0, err);
  return p.stdout;
}
async function smallJson(path) {
  const f = await open(path, constants.O_RDONLY | constants.O_NONBLOCK);
  try {
    const st = await f.stat();
    need(
      st.isFile() && st.size > 0 && st.size <= 1024 * 1024,
      "INVALID_METADATA",
    );
    const b = Buffer.alloc(st.size + 1);
    let n = 0;
    while (n < b.length) {
      const { bytesRead } = await f.read(b, n, b.length - n);
      if (!bytesRead) break;
      n += bytesRead;
    }
    need(n === st.size, "METADATA_CHANGED");
    return JSON.parse(b.subarray(0, n).toString("utf8"));
  } finally {
    await f.close();
  }
}
function manifestOk(p, m) {
  const bin =
    typeof m?.bin === "string" && p.bin === p.name.split("/").at(-1)
      ? m.bin
      : own(m?.bin, p.bin)
        ? m.bin[p.bin]
        : null;
  need(
    m?.name === p.name && m.version === p.version && simple(bin),
    "INSTALLED_MANIFEST_MISMATCH",
  );
  for (const field of [
    "dependencies",
    "optionalDependencies",
    "peerDependencies",
    "bundleDependencies",
    "bundledDependencies",
    "workspaces",
  ])
    need(
      m[field] == null ||
        (typeof m[field] === "object" && Object.keys(m[field]).length === 0),
      "DEPENDENCIES_NOT_SUPPORTED",
    );
  return bin;
}

export async function qualify({
  profile,
  metadata,
  artifact,
  approvedDigest,
  slot,
}) {
  const checks = validate(profile);
  need(validSha(approvedDigest), "INVALID_APPROVED_DIGEST");
  const expectation = npmVersion(metadata, {
    name: profile.name,
    version: profile.version,
  });
  // Exclusively create a *new* slot. Never replace the current tool or touch any live target.
  slot = resolve(slot);
  try {
    await mkdir(slot, { mode: 0o700 });
  } catch (e) {
    if (e.code === "EEXIST") throw Error("SLOT_EXISTS");
    throw e;
  }
  const pending = join(slot, "pending.tgz"),
    snapshot = join(slot, "verified.tgz"),
    home = join(slot, "home"),
    prefix = join(slot, "tool");
  const input = await open(artifact, constants.O_RDONLY | constants.O_NONBLOCK);
  let verified;
  try {
    const st = await input.stat();
    need(st.isFile() && st.size > 0, "REGULAR_FILE_REQUIRED");
    const out = await open(pending, "wx", 0o600);
    try {
      async function* copy() {
        for await (const bytes of input.createReadStream({
          autoClose: false,
        })) {
          // writeFile retries partial writes internally; this is one bounded stream chunk.
          await out.writeFile(bytes);
          yield bytes;
        }
      }
      verified = await verifyArtifact(copy(), expectation);
      need(
        verified.digest.value === approvedDigest,
        "APPROVED_DIGEST_MISMATCH",
      );
    } finally {
      await out.close();
    }
  } catch (error) {
    await unlink(pending).catch(() => {});
    throw error;
  } finally {
    await input.close();
  }
  await rename(pending, snapshot);
  await mkdir(home, { mode: 0o700 });
  const userConfig = join(home, "user.npmrc"),
    globalConfig = join(home, "global.npmrc");
  await writeFile(userConfig, "", { flag: "wx", mode: 0o600 });
  await writeFile(globalConfig, "", { flag: "wx", mode: 0o600 });
  const env = {
    HOME: home,
    // Only the operator's explicit startup flag may be carried through npm's shebang.
    // Never inherit caller-supplied NODE_OPTIONS or package/profile flags.
    ...(process.execArgv.includes("--jitless") ? { NODE_OPTIONS: "--jitless" } : {}),
    PATH: dirname(process.execPath) + ":/usr/bin:/bin",
    LANG: "C",
    LC_ALL: "C",
  };
  const opts = { cwd: slot, env };
  // This adapter supports only already-trusted, self-contained Node CLI packages. No dependency graph acquisition.
  const tarMeta = JSON.parse(
    tool(
      "tar",
      ["-xzOf", snapshot, "--", "package/package.json"],
      opts,
      "ARCHIVE_METADATA_FAILED",
    ),
  );
  const bin = manifestOk(profile, tarMeta);
  tool(
    "npm",
    [
      "--offline",
      "--cache",
      join(slot, "cache"),
      "--prefix",
      prefix,
      "--userconfig",
      userConfig,
      "--globalconfig",
      globalConfig,
      "install",
      "--ignore-scripts",
      "--no-fund",
      "--no-audit",
      "--no-save",
      "--package-lock=false",
      "--omit=dev",
      "--omit=optional",
      "--omit=peer",
      snapshot,
    ],
    opts,
    "COLD_INSTALL_FAILED",
  );
  const pkgRoot = await realpath(join(prefix, "node_modules", profile.name));
  need(pkgRoot.startsWith(prefix + sep), "INSTALL_ESCAPED_SLOT");
  const installed = await smallJson(join(pkgRoot, "package.json"));
  need(manifestOk(profile, installed) === bin, "INSTALLED_BIN_CHANGED");
  const program = await realpath(resolve(pkgRoot, bin));
  need(program.startsWith(pkgRoot + sep), "BIN_OUTSIDE_PACKAGE");
  const result = JSON.parse(
    tool(
      process.execPath,
      [program, ...profile.args],
      opts,
      "SMOKE_COMMAND_FAILED",
    ),
  );
  for (const [key, expected] of checks) {
    let value = result;
    for (const part of key.split(".")) {
      need(own(value, part), "SMOKE_FIELD_MISSING");
      value = value[part];
    }
    need(Object.is(value, expected), "SMOKE_FIELD_MISMATCH");
  }
  const receipt = {
    schema: "local-tool-qualification@1",
    name: profile.name,
    version: profile.version,
    digest: verified.digest,
    byteLength: verified.byteLength,
    checkCount: checks.length,
    status: "qualified-in-isolated-slot",
  };
  await writeFile(
    join(slot, "qualification.json"),
    JSON.stringify(receipt) + "\n",
    { flag: "wx", mode: 0o600 },
  );
  return receipt;
}
if (
  process.argv[1] &&
  resolve(process.argv[1]) === fileURLToPath(import.meta.url)
) {
  try {
    const args = process.argv.slice(2);
    need(args.length === 5, "USAGE");
    const [profilePath, metadataPath, artifact, approvedDigest, slot] = args;
    console.log(
      JSON.stringify(
        await qualify({
          profile: await smallJson(profilePath),
          metadata: await smallJson(metadataPath),
          artifact,
          approvedDigest,
          slot,
        }),
      ),
    );
  } catch (e) {
    console.error(
      /^[A-Z_]+$/.test(e.message) ? e.message : "QUALIFICATION_FAILED",
    );
    process.exitCode = 1;
  }
}
