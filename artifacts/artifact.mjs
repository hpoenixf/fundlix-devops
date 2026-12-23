// Offline byte verification only. The caller must obtain issuer metadata and the
// repository/revision binding from its own trusted resolver. Never install or run an asset.
import { createHash } from 'node:crypto';

const requireValue = (v, code) => { if (!v) throw Error(code); };
const safeLabel = v => typeof v === 'string' && v.length > 0 && v.length <= 256 &&
  !/[\x00-\x1f\x7f]/.test(v);
const hex = (v,n) => typeof v === 'string' && v.length === n && !/[^0-9a-f]/.test(v);
const positiveSize = n => Number.isSafeInteger(n) && n > 0;

export function githubRelease(release, checksums, {tag, asset, manifest = 'SHA256SUMS'}) {
  requireValue(safeLabel(tag) && safeLabel(asset) && safeLabel(manifest) && asset !== manifest &&
    !asset.includes('/') && !asset.includes('\\') && release?.tag_name === tag && Array.isArray(release.assets),
    'RELEASE_BINDING_MISMATCH');
  const one = name => {
    const rows = release.assets.filter(a => a?.name === name);
    requireValue(rows.length === 1 && positiveSize(rows[0].size), 'ASSET_MISSING_OR_AMBIGUOUS');
    return rows[0];
  };
  const binary = one(asset), sums = one(manifest);
  requireValue(Buffer.isBuffer(checksums) && checksums.length === sums.size && checksums.length <= 1024 * 1024,
    'CHECKSUM_MANIFEST_SIZE_MISMATCH');
  if (sums.digest != null) requireValue(sums.digest === 'sha256:'+createHash('sha256').update(checksums).digest('hex'),
    'CHECKSUM_MANIFEST_DIGEST_MISMATCH');
  const matches = checksums.toString('utf8').split(/\r?\n/).map(l => /^([a-f0-9]{64}) [ *](.+)$/.exec(l))
    .filter(row => row?.[2] === asset);
  requireValue(matches.length === 1, 'CHECKSUM_MISSING_OR_AMBIGUOUS');
  const value = matches[0][1];
  if (binary.digest != null) requireValue(binary.digest === 'sha256:'+value, 'ASSET_DIGEST_DISAGREEMENT');
  return {sourceDigest:{algorithm:'sha256',value}, byteLength:binary.size};
}

export function npmVersion(metadata,{name,version}) {
  requireValue(safeLabel(name) && safeLabel(version) && metadata?.name === name && metadata.version === version,
    'PACKAGE_BINDING_MISMATCH');
  const sri = metadata?.dist?.integrity;
  requireValue(typeof sri === 'string' && /^sha512-[A-Za-z0-9+/]{86}==$/.test(sri), 'STRONG_NPM_INTEGRITY_REQUIRED');
  const bytes = Buffer.from(sri.slice(7),'base64');
  requireValue(bytes.length === 64 && 'sha512-'+bytes.toString('base64') === sri, 'STRONG_NPM_INTEGRITY_REQUIRED');
  // npm unpackedSize describes expanded files, not the .tgz bytes.
  return {sourceDigest:{algorithm:'sha512',value:bytes.toString('hex')}, byteLength:null};
}

export async function verifyArtifact(bytes, expected) {
  const {sourceDigest,byteLength} = expected;
  requireValue(sourceDigest && (sourceDigest.algorithm === 'sha256' ? hex(sourceDigest.value,64) :
    sourceDigest.algorithm === 'sha512' && hex(sourceDigest.value,128)) &&
    (byteLength === null || positiveSize(byteLength)), 'INVALID_EXPECTATION');
  const canonical = createHash('sha256');
  const upstream = sourceDigest.algorithm === 'sha256' ? canonical : createHash('sha512');
  let size = 0;
  for await (const chunk of bytes) {
    requireValue(chunk instanceof Uint8Array,'EXPECTED_ARTIFACT_BYTES');
    size += chunk.byteLength;
    requireValue(Number.isSafeInteger(size) && (byteLength === null || size <= byteLength), 'ARTIFACT_SIZE_MISMATCH');
    canonical.update(chunk);
    if (upstream !== canonical) upstream.update(chunk);
  }
  requireValue(size > 0 && (byteLength === null || size === byteLength),'ARTIFACT_SIZE_MISMATCH');
  const value = canonical.digest('hex');
  requireValue((upstream === canonical ? value : upstream.digest('hex')) === sourceDigest.value, 'ARTIFACT_DIGEST_MISMATCH');
  return {schema:'deploy-artifact-verification@1',digest:{algorithm:'sha256',value},
    byteLength:size,sourceDigest:{...sourceDigest}};
}
