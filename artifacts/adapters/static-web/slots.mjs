// A single static public HTML file, under the existing target claim and lock.
// Target paths, byte identity, operation, and HTTP URL are controller-owned;
// no request parsing, web server, privilege change, or deployment authority.
import { constants } from "node:fs";
import {
  chmod, lstat, mkdtemp, open, readlink, readdir, realpath, rename,
  rm, symlink,
} from "node:fs/promises";
import { isAbsolute, join, resolve } from "node:path";
import { verifyArtifact } from "../../artifact.mjs";

const MAX_BYTES = 2 * 1024 * 1024;
const need = (ok, code) => { if (!ok) throw Error(code); };
const validSha = s => typeof s === "string" && /^[a-f0-9]{64}$/.test(s);
const expectation = (digest, byteLength) => {
  need(validSha(digest) && Number.isSafeInteger(byteLength) &&
    byteLength > 0 && byteLength <= MAX_BYTES, "INVALID_ARTIFACT");
  return { sourceDigest: { algorithm: "sha256", value: digest }, byteLength };
};

async function regular(file, owned = false) {
  const f = await open(file, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const st = await f.stat();
    need(st.isFile() && st.size > 0 && st.size <= MAX_BYTES &&
      (!owned || (st.uid === process.getuid() && !(st.mode & 0o022))),
    "UNTRUSTED_HTML");
    const data = Buffer.alloc(st.size + 1);
    let n = 0;
    while (n < data.length) {
      const { bytesRead } = await f.read(data, n, data.length - n);
      if (!bytesRead) break;
      n += bytesRead;
    }
    need(n === st.size, "HTML_SIZE_CHANGED");
    return data.subarray(0, n);
  } finally { await f.close(); }
}
async function directory(path) {
  const s = await lstat(path);
  need(s.isDirectory() && s.uid === process.getuid() &&
    !(s.mode & 0o022) && await realpath(path) === path, "UNTRUSTED_STATIC_ROOT");
}
async function syncDirectory(path) {
  const fd = await open(path, constants.O_DIRECTORY | constants.O_NOFOLLOW);
  try { await fd.sync(); } finally { await fd.close(); }
}

export class StaticWebSlots {
  constructor(root) {
    need(typeof process.getuid === "function" && process.getuid() !== 0,
      "NONROOT_REQUIRED");
    need(typeof root === "string" && isAbsolute(root) && resolve(root) === root,
      "INVALID_STATIC_ROOT");
    this.root = root;
  }

  async current() {
    await directory(this.root);
    const path = join(this.root, "current");
    let target;
    try { target = await readlink(path); }
    catch (e) { if (e.code === "ENOENT") return null; throw e; }
    need(validSha(target), "INVALID_SELECTION");
    await this.readSlot(target);
    return target;
  }

  async readSlot(digest) {
    need(validSha(digest), "INVALID_SLOT");
    await directory(this.root);
    const slot = join(this.root, digest);
    await directory(slot);
    const files = await readdir(slot);
    need(files.length === 1 && files[0] === "index.html", "UNEXPECTED_SLOT_FILES");
    const data = await regular(join(slot, "index.html"), true);
    return verifyArtifact([data], expectation(digest, data.length));
  }

  async install({ artifact, digest, byteLength }) {
    await directory(this.root);
    const expected = expectation(digest, byteLength);
    const data = await regular(artifact);
    const verified = await verifyArtifact([data], expected);
    const target = join(this.root, digest);
    // The caller holds the existing native target lock. Never overwrite a slot.
    try {
      await lstat(target);
    } catch (e) {
      if (e.code !== "ENOENT") throw e;
      const pending = await mkdtemp(join(this.root, ".html-"));
      try {
        const file = await open(join(pending, "index.html"), "wx", 0o644);
        try { await file.writeFile(data); await file.chmod(0o644); await file.sync(); }
        finally { await file.close(); }
        await chmod(pending, 0o755); // Dedicated public static document root only.
        await syncDirectory(pending);
        await rename(pending, target);
        await syncDirectory(this.root);
      } finally { await rm(pending, { recursive: true, force: true }); }
    }
    const observed = await this.readSlot(digest);
    need(observed.byteLength === verified.byteLength, "INSTALL_READBACK_MISMATCH");
    return observed;
  }

  async select({ operation, expectedCurrent, target, previous = null }) {
    need(["deploy", "rollback"].includes(operation) &&
      (expectedCurrent === null || validSha(expectedCurrent)) && validSha(target) &&
      (operation !== "rollback" || (validSha(previous) && target === previous &&
        expectedCurrent !== null && target !== expectedCurrent)), "INVALID_SWITCH");
    const before = await this.current();
    need(before === expectedCurrent, "SELECTION_DRIFT");
    await this.readSlot(target);
    if (before === target) return { before, current: target, changed: false };
    const pending = await mkdtemp(join(this.root, ".selector-"));
    try {
      await symlink(target, join(pending, "next"));
      await rename(join(pending, "next"), join(this.root, "current"));
      await syncDirectory(this.root);
      // A failure after the switch is an uncertain effect; do not auto-retry.
      need(await this.current() === target, "SELECTION_READBACK_FAILED");
    } finally { await rm(pending, { recursive: true, force: true }); }
    return { before, current: target, changed: true };
  }

  async observe({ target, url }) {
    const parsed = new URL(url);
    need(["http:", "https:"].includes(parsed.protocol) && !parsed.username &&
      !parsed.password && !parsed.hash && !parsed.search, "INVALID_READBACK_URL");
    need(await this.current() === target, "SELECTION_DRIFT");
    const local = await this.readSlot(target);
    // The installed operator supplies the existing public/authorized endpoint,
    // never an Issue or artifact. No redirect and no auth headers.
    const response = await fetch(parsed, {
      redirect: "error", cache: "no-store", signal: AbortSignal.timeout(5000),
      headers: { "cache-control": "no-cache", accept: "text/html" },
    });
    try {
      need(response.status === 200 &&
        /^text\/html(?:\s*;|$)/i.test(response.headers.get("content-type") ?? "") &&
        response.body, "WEB_RESPONSE_MISMATCH");
      // Known local file length bounds response; verification is over decoded
      // HTML bytes (compression is not a different document).
      const observed = await verifyArtifact(response.body, expectation(target, local.byteLength));
      need(await this.current() === target, "SELECTION_DRIFT");
      return { schema: "static-web-observation@1", current: target,
        byteLength: observed.byteLength, httpStatus: 200, htmlDigest: observed.digest };
    } finally { await response.body?.cancel().catch(() => {}); }
  }
}
