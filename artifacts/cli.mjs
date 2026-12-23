// Verify explicitly supplied local files. No network, shell, extraction, or deployment.
import {constants} from 'node:fs';
import {open} from 'node:fs/promises';
import {githubRelease,npmVersion,verifyArtifact} from './artifact.mjs';
async function bounded(path){
  const f=await open(path,constants.O_RDONLY|constants.O_NONBLOCK); try {
    const st=await f.stat();
    if(!st.isFile()||st.size>1024*1024) throw Error('METADATA_LIMIT');
    const b=Buffer.alloc(st.size+1); let n=0;
    while(n<b.length){const r=await f.read(b,n,b.length-n); if(!r.bytesRead) break;n+=r.bytesRead;}
    if(n!==st.size) throw Error('METADATA_CHANGED');
    return b.subarray(0,n);
  } finally {await f.close();}
}
const [kind,...args]=process.argv.slice(2);
try {
  let expected,path;
  if(kind==='github-release' && args.length===5){
    const [release,sums,tag,asset,local]=args;path=local;
    expected=githubRelease(JSON.parse(await bounded(release)),await bounded(sums),{tag,asset});
  } else if(kind==='npm' && args.length===4){
    const [metadata,name,version,local]=args;path=local;
    expected=npmVersion(JSON.parse(await bounded(metadata)),{name,version});
  } else throw Error('USAGE');
  const f=await open(path,constants.O_RDONLY|constants.O_NONBLOCK);
  try {
    if(!(await f.stat()).isFile()) throw Error('REGULAR_FILE_REQUIRED');
    console.log(JSON.stringify(await verifyArtifact(f.createReadStream({autoClose:false}),expected)));
  } finally {await f.close();}
} catch(e){console.error(/^[A-Z_]+$/.test(e.message)?e.message:'INPUT_UNREADABLE');process.exitCode=1;}
