import test from "node:test";
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {createServer} from "node:http";
import {once} from "node:events";
import {mkdtemp,mkdir,readFile,writeFile,rm} from "node:fs/promises";
import {join} from "node:path";
import {StaticWebBundleSlots} from "./slots.mjs";
const hash=b=>createHash("sha256").update(b).digest("hex");
const names=["app.mjs","browser-plan.mjs","comparison.html","evaluate.mjs","index.html","packets.mjs","scored-plan.mjs","selection-plan.mjs","style.css"];
const mime={html:"text/html; charset=utf-8",css:"text/css",mjs:"application/javascript"};
test("same enrolled static target installs/readbacks every approved asset; exact rollback",async()=>{
 const work=await mkdtemp(join(process.cwd(),".web-bundle-"));
 const root=join(work,"site");await mkdir(root,{mode:0o755});
 const slots=new StaticWebBundleSlots(root,names);
 async function bundle(label,actual=false) {
  const dir=join(work,label);await mkdir(dir);
  const files={},manifest=[];
  for(const name of names){
   const bytes=actual?await readFile(join(process.env.EVAL_WORKBENCH_DIR,name)):
     Buffer.from(name.endsWith(".html")?"<!doctype html><title>"+label+"</title>":label+" "+name);
   files[name]=join(dir,name);await writeFile(files[name],bytes);
   manifest.push({byteLength:bytes.length,name,sha256:hash(bytes)});
  }
  return {files,manifest,digest:hash(Buffer.from(JSON.stringify(manifest)))};
 }
 const before=await bundle("fixture-a"),after=await bundle("fixture-b",Boolean(process.env.EVAL_WORKBENCH_DIR));
 let fault=null, requests=[];
 const server=createServer(async(req,res)=>{
  const name=req.url==="/eval/"?"index.html":req.url.slice("/eval/".length);
  requests.push(name);
  if(!names.includes(name)){res.writeHead(404);return res.end();}
  const bytes=await readFile(join(root,"current",name)).catch(()=>null);
  if(!bytes){res.writeHead(404);return res.end();}
  if(fault?.name===name){
   res.writeHead(fault.status??200,{"Content-Type":fault.mime??mime[name.split(".").at(-1)]});
   return res.end(fault.body??bytes);
  }
  res.writeHead(200,{"Content-Type":mime[name.split(".").at(-1)]});res.end(bytes);
 });
 server.listen(0,"127.0.0.1");await once(server,"listening");
 const url="http://127.0.0.1:"+server.address().port+"/eval/";
 try{
  await assert.rejects(slots.install({...after,files:{...after.files,"unexpected.json":after.files["app.mjs"]}}),/INVALID_BUNDLE/);
  await assert.rejects(slots.install({...after,manifest:after.manifest.map((r,i)=>i===0?{...r,sha256:"0".repeat(64)}:r)}),/INVALID_BUNDLE_MANIFEST/);
  await slots.install(before);
  assert.equal(await slots.current(),null);
  await slots.select({operation:"deploy",expectedCurrent:null,target:before.digest});
  const previous=await slots.observe({target:before.digest,url});
  assert.equal(previous.fileCount,names.length);
  await slots.install(after);
  assert.equal(await slots.current(),before.digest);
  await slots.select({operation:"deploy",expectedCurrent:before.digest,target:after.digest});
  requests=[];
  const observed=await slots.observe({target:after.digest,url});
  assert.equal(observed.manifestDigest.value,after.digest);assert.equal(observed.fileCount,names.length);
  assert.deepEqual([...requests].sort(),names);
  for(const failure of [
   {name:"app.mjs",mime:"text/html"},
   {name:"style.css",status:404},
   {name:"packets.mjs",body:Buffer.from("wrong")},
  ]){
   fault=failure;await assert.rejects(slots.observe({target:after.digest,url}));
  }
  fault=null;
  await slots.select({operation:"rollback",expectedCurrent:after.digest,target:before.digest,previous:before.digest});
  assert.deepEqual(await slots.observe({target:before.digest,url}),previous);
  assert.equal((await slots.select({operation:"deploy",expectedCurrent:before.digest,target:before.digest})).changed,false);
  await writeFile(join(root,before.digest,"private.json"),"not part of root");
  await assert.rejects(slots.current(),/UNEXPECTED_SLOT_FILES/);
  assert.throws(()=>new StaticWebBundleSlots(root,["index.html","../private.html"]),/INVALID_STATIC_PROFILE/);
  console.log(JSON.stringify({fileCount:observed.fileCount,totalBytes:observed.byteLength,manifest:observed.manifestDigest.value,actualEval:!!process.env.EVAL_WORKBENCH_DIR,rollback:previous.manifestDigest.value,httpStatus:200,modelCalls:0}));
 }finally{server.close();await once(server,"close");await rm(work,{recursive:true,force:true});}
});
