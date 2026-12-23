import assert from 'node:assert/strict';
import {test} from 'node:test';
import {createHash} from 'node:crypto';
import {githubRelease,npmVersion,verifyArtifact} from './artifact.mjs';
const byte=Buffer.from('release payload'), digest=(alg,buf,enc='hex')=>createHash(alg).update(buf).digest(enc);
const name='example-artifact.bin', version='release-2027-a', sha=digest('sha256',byte);
const checksum=Buffer.from(sha+'  '+name+'\n'), sri='sha512-'+digest('sha512',byte,'base64');
const release={tag_name:version,assets:[{name,size:byte.length,digest:'sha256:'+sha},{name:'SHA256SUMS',size:checksum.length,digest:'sha256:'+digest('sha256',checksum)}]};
const pkg={name:'@example/tool',version:'2.7.4',dist:{integrity:sri,unpackedSize:99999}};
const git=(rel=release,sum=checksum,tag=version)=>githubRelease(rel,sum,{tag,asset:name});
const npm=(p=pkg)=>npmVersion(p,{name:pkg.name,version:pkg.version});
test('both issuer formats normalize the exact streamed install bytes; a receipt grants no actions',async()=>{
 const g=await verifyArtifact([byte.subarray(0,2),byte.subarray(2)],git()), n=await verifyArtifact([byte],npm());
 assert.deepEqual(g.digest,{algorithm:'sha256',value:sha});assert.deepEqual(n.digest,g.digest);
 assert.equal(n.sourceDigest.value,digest('sha512',byte));assert.equal(g.byteLength,n.byteLength);
 assert.deepEqual(Object.keys(n).sort(),['byteLength','digest','schema','sourceDigest']);
});
test('reject wrong issuer identity, absent or duplicated asset, ambiguous manifest, and digest conflict',()=>{
 assert.throws(()=>git(release,checksum,'another'),/RELEASE_BINDING/);
 assert.throws(()=>git({...release,assets:release.assets.slice(1)}),/ASSET_MISSING/);
 assert.throws(()=>git({...release,assets:[...release.assets,release.assets[0]]}),/ASSET_MISSING/);
 const doubled=Buffer.concat([checksum,checksum]);
 assert.throws(()=>git({...release,assets:[release.assets[0],{name:'SHA256SUMS',size:doubled.length}]},doubled),/AMBIGUOUS/);
 assert.throws(()=>git({...release,assets:[{...release.assets[0],digest:'sha256:'+'0'.repeat(64)},release.assets[1]]}),/DISAGREEMENT/);
 assert.throws(()=>git(release,Buffer.alloc(checksum.length)),/MANIFEST_DIGEST/);
 assert.throws(()=>npm({...pkg,version:'2.7.3'}),/PACKAGE_BINDING/);
 assert.throws(()=>npm({...pkg,dist:{integrity:'sha1-legacy'}}),/STRONG_NPM/);
});
test('mismatch, truncation, and empty input never yield a verified receipt',async()=>{
 for(const expect of [git(),npm()]) await assert.rejects(verifyArtifact([Buffer.alloc(byte.length)],expect),/DIGEST_MISMATCH/);
 await assert.rejects(verifyArtifact([byte.subarray(1)],git()),/SIZE_MISMATCH/);
 await assert.rejects(verifyArtifact([],npm()),/SIZE_MISMATCH/);
});
