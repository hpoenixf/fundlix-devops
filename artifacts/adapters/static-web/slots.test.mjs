import test from "node:test";
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { createServer } from "node:http";
import { once } from "node:events";
import { mkdtemp, mkdir, readFile, writeFile, rm, symlink, readlink } from "node:fs/promises";
import { join } from "node:path";
import { StaticWebSlots } from "./slots.mjs";

const sha = bytes => createHash("sha256").update(bytes).digest("hex");
test("public Web HTML uses independently read HTTP bytes and exact previous slots", async () => {
  // Fixture-only once; do not change any existing server configuration.
  const work = await mkdtemp(join(process.cwd(), ".web-slots-"));
  const root = join(work, "site");
  await mkdir(root, { mode: 0o755 });
  const slots = new StaticWebSlots(root);
  const first = Buffer.from("<!doctype html><title>one</title>" + "a".repeat(72000));
  const second = Buffer.from("<!doctype html><title>two</title>" + "b".repeat(72000));
  const a = sha(first), b = sha(second);
  const fileA = join(work, "a.html"), fileB = join(work, "b.html");
  await writeFile(fileA, first);
  await writeFile(fileB, second);
  let bodyOverride, contentType = "text/html; charset=utf-8", status = 200, duringRead;
  let reqs = 0;
  const server = createServer(async (req, res) => {
    reqs++;
    try {
      assert.equal(req.url, "/eval/");
      assert.equal(req.method, "GET");
      const bytes = bodyOverride ?? await readFile(join(root, "current", "index.html"));
      await duringRead?.();
      res.writeHead(status, {"Content-Type": contentType});
      res.end(bytes);
    } catch { res.writeHead(404); res.end(); }
  });
  server.listen(0,"127.0.0.1");
  await once(server, "listening");
  const url = "http://127.0.0.1:" + server.address().port + "/eval/";
  try {
    assert.equal(await slots.current(), null);
    assert.equal((await slots.install({artifact:fileA,digest:a,byteLength:first.length})).digest.value,a);
    assert.equal(await slots.current(), null);
    assert.equal(reqs,0);
    await assert.rejects(slots.install({artifact:fileB,digest:a,byteLength:second.length}), /ARTIFACT_DIGEST_MISMATCH/);
    assert.equal((await slots.select({operation:"deploy",expectedCurrent:null,target:a})).changed,true);
    assert.equal(reqs,0);
    const before = await slots.observe({target:a,url});
    assert.equal(before.htmlDigest.value,a);
    assert.equal(before.byteLength,first.length);
    const link = await readlink(join(root,"current"));
    assert.equal((await slots.select({operation:"deploy",expectedCurrent:a,target:a})).changed,false);
    assert.equal(await readlink(join(root,"current")),link);
    await slots.install({artifact:fileB,digest:b,byteLength:second.length});
    assert.equal(await slots.current(),a);
    const moved=await slots.select({operation:"deploy",expectedCurrent:a,target:b});
    assert.deepEqual(moved,{before:a,current:b,changed:true});
    await assert.rejects(slots.select({operation:"deploy",expectedCurrent:a,target:b}), /SELECTION_DRIFT/);
    assert.equal((await slots.observe({target:b,url})).htmlDigest.value,b);
    bodyOverride=first;
    await assert.rejects(slots.observe({target:b,url}), /ARTIFACT_DIGEST_MISMATCH/);
    bodyOverride=Buffer.alloc(second.length+1);
    await assert.rejects(slots.observe({target:b,url}), /ARTIFACT_SIZE_MISMATCH/);
    bodyOverride=undefined;
    contentType="application/octet-stream";
    await assert.rejects(slots.observe({target:b,url}), /WEB_RESPONSE_MISMATCH/);
    contentType="text/html";
    status=503;
    await assert.rejects(slots.observe({target:b,url}), /WEB_RESPONSE_MISMATCH/);
    status=200;
    await assert.rejects(slots.select({operation:"rollback",expectedCurrent:b,target:a,previous:b}),/INVALID_SWITCH/);
    assert.equal(await slots.current(),b);
    // An observation that raced an independently authorized switch is never
    // evidence of the no-longer-active target.
    duringRead=async()=>{duringRead=undefined;await slots.select({operation:"rollback",expectedCurrent:b,target:a,previous:a});};
    await assert.rejects(slots.observe({target:b,url}),/SELECTION_DRIFT/);
    assert.equal((await slots.observe({target:a,url})).htmlDigest.value,a);
    assert.deepEqual(await readFile(join(root,a,"index.html")),first);
    assert.deepEqual(await readFile(join(root,b,"index.html")),second);
    const tampered=join(root,a,"index.html");
    await writeFile(tampered,second);
    await assert.rejects(slots.install({artifact:fileA,digest:a,byteLength:first.length}), /ARTIFACT_DIGEST_MISMATCH/);
    await assert.rejects(slots.current(), /ARTIFACT_DIGEST_MISMATCH/);
    const deceptive=join(work,"symlink.html");
    await symlink(fileB,deceptive);
    await assert.rejects(slots.install({artifact:deceptive,digest:b,byteLength:second.length}), {code:"ELOOP"});
  } finally {
    server.close();
    await once(server,"close");
    await rm(work,{recursive:true,force:true});
  }
});
