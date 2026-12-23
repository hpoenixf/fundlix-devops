// A single static public HTML file, under the existing target claim and lock.
// Target paths, byte identity, operation, and HTTP URL are controller-owned;
// no request parsing, web server, privilege change, or deployment authority.
import { constants } from "node:fs";
import { createHash } from "node:crypto";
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

// All names come from the installed profile, not an archive extraction path.
const MIME = {html:"text/html", css:"text/css", mjs:"(?:text|application)/javascript"};
const validName = name => typeof name === "string" &&
  /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.(?:html|css|mjs)$/.test(name);
const sha = bytes => createHash("sha256").update(bytes).digest("hex");
const sorted = names => [...names].sort();
const same = (left,right) => JSON.stringify(left)===JSON.stringify(right);

async function installFiles(root,digest,files) {
  const names=Object.keys(files);
  need(validSha(digest) && names.length>0 && names.length<=16 && names.every(validName) &&
    names.includes("index.html") && names.reduce((n,p)=>n+files[p].length,0)<=MAX_BYTES,
    "INVALID_BUNDLE");
  const target = join(root,digest);
  // Original target lock serializes all writers. Existing slots are read-only.
  try { await lstat(target); }
  catch(e) {
    if (e.code!=="ENOENT") throw e;
    const pending=await mkdtemp(join(root,".html-"));
    try {
      for(const name of names) {
        const file=await open(join(pending,name),"wx",0o644);
        try { await file.writeFile(files[name]);await file.chmod(0o644);await file.sync(); }
        finally { await file.close(); }
      }
      await chmod(pending,0o755);
      await syncDirectory(pending);
      await rename(pending,target);
      await syncDirectory(root);
    } finally { await rm(pending,{recursive:true,force:true}); }
  }
}

function siteUrl(url) {
  const parsed=new URL(url);
  need(["http:","https:"].includes(parsed.protocol) && !parsed.username &&
    !parsed.password && !parsed.hash && !parsed.search,"INVALID_READBACK_URL");
  return parsed;
}

async function readHttp(url,record,signal) {
  const mime=MIME[record.name.split(".").at(-1)];
  const response=await fetch(url,{redirect:"error",cache:"no-store",signal,
    headers:{"cache-control":"no-cache",accept:"*/*"}});
  try {
    need(response.status===200 && new RegExp("^"+mime+"(?:\\s*;|$)","i").test(response.headers.get("content-type")??"") &&
      response.body,"WEB_RESPONSE_MISMATCH");
    return await verifyArtifact(response.body,expectation(record.sha256,record.byteLength));
  } finally { await response.body?.cancel().catch(()=>{}); }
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
    await installFiles(this.root,digest,{"index.html":data});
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
    const parsed=siteUrl(url);
    need(await this.current()===target,"SELECTION_DRIFT");
    const local=await this.readSlot(target);
    const observed=await readHttp(parsed,{name:"index.html",sha256:target,byteLength:local.byteLength},AbortSignal.timeout(5000));
    need(await this.current()===target,"SELECTION_DRIFT");
    return {schema:"static-web-observation@1",current:target,byteLength:observed.byteLength,
      httpStatus:200,htmlDigest:observed.digest};
  }
}

// The target profile is explicit at enrollment. A future bundle cannot silently
// widen its public file set. The digest identifies canonical content, not a ZIP
// or a mutable server path. No manifest is exposed in the document root.
function records(profile, files) {
  need(files && same(sorted(Object.keys(files)),profile),"UNEXPECTED_SLOT_FILES");
  return profile.map(name=>({byteLength:files[name].length,name,sha256:sha(files[name])}));
}
function identity(profile, files) {
  const manifest=records(profile,files);
  need(manifest.every(row=>row.byteLength>0&&row.byteLength<=MAX_BYTES) &&
    manifest.reduce((n,row)=>n+row.byteLength,0)<=MAX_BYTES,"INVALID_BUNDLE");
  return {manifest,digest:sha(Buffer.from(JSON.stringify(manifest)))};
}

export class StaticWebBundleSlots extends StaticWebSlots {
  constructor(root, names) {
    super(root);
    need(Array.isArray(names)&&names.length>1&&names.length<=16&&names.every(validName)&&
      new Set(names).size===names.length&&names.includes("index.html"),"INVALID_STATIC_PROFILE");
    this.profile=Object.freeze(sorted(names));
  }
  async readSlot(digest) {
    need(validSha(digest),"INVALID_SLOT");
    await directory(this.root);
    const slot=join(this.root,digest);
    await directory(slot);
    need(same(sorted(await readdir(slot)),this.profile),"UNEXPECTED_SLOT_FILES");
    const files=Object.fromEntries(await Promise.all(this.profile.map(async name=>
      [name,await regular(join(slot,name),true)])));
    const result=identity(this.profile,files);
    need(result.digest===digest,"ARTIFACT_DIGEST_MISMATCH");
    return result;
  }
  async install({files,manifest,digest}) {
    await directory(this.root);
    need(validSha(digest)&&Array.isArray(manifest)&&manifest.length===this.profile.length &&
      same(sorted(Object.keys(files??{})),this.profile),"INVALID_BUNDLE");
    // Verify the operator-provided canonical, flat allowlist before any write.
    need(manifest.every((row,i)=>row&&same(sorted(Object.keys(row)),["byteLength","name","sha256"])&&
      row.name===this.profile[i]&&validSha(row.sha256)&&Number.isSafeInteger(row.byteLength)&&row.byteLength>0) &&
      manifest.reduce((n,row)=>n+row.byteLength,0)<=MAX_BYTES &&
      sha(Buffer.from(JSON.stringify(manifest.map(({byteLength,name,sha256})=>({byteLength,name,sha256})))))===digest,
      "INVALID_BUNDLE_MANIFEST");
    const approved=Object.fromEntries(manifest.map(row=>[row.name,row]));
    const content=Object.fromEntries(await Promise.all(this.profile.map(async name=>{
      const bytes=await regular(files[name]);
      const row=approved[name];
      await verifyArtifact([bytes],expectation(row.sha256,row.byteLength));
      return [name,bytes];
    })));
    need(identity(this.profile,content).digest===digest,"ARTIFACT_DIGEST_MISMATCH");
    await installFiles(this.root,digest,content);
    return this.readSlot(digest);
  }
  async observe({target,url}) {
    const parsed=siteUrl(url);
    need(parsed.pathname.endsWith("/"),"STATIC_ROOT_URL_REQUIRED");
    need(await this.current()===target,"SELECTION_DRIFT");
    const local=await this.readSlot(target);
    const signal=AbortSignal.timeout(10000);
    for(const row of local.manifest) {
      const resource=row.name==="index.html"?parsed:new URL(encodeURIComponent(row.name),parsed);
      await readHttp(resource,row,signal);
    }
    need(await this.current()===target,"SELECTION_DRIFT");
    return {schema:"static-web-bundle-observation@1",current:target,httpStatus:200,
      manifestDigest:{algorithm:"sha256",value:target},fileCount:local.manifest.length,
      byteLength:local.manifest.reduce((n,row)=>n+row.byteLength,0)};
  }
}
