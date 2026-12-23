// Executed only from an isolated fixture directory with the verified sibling module.
import { createReadStream } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { githubRelease, npmVersion, verifyArtifact } from './artifact.mjs';

try {
  const [format, packageFile, metadataFile, checksumFile] = process.argv.slice(2);
  const config = JSON.parse(await readFile(metadataFile, 'utf8'));
  const expected = format === 'github' ? githubRelease(config.metadata, await readFile(checksumFile), config.lookup)
    : format === 'npm' && checksumFile === undefined ? npmVersion(config.metadata, config.lookup) : null;
  if (expected === null) throw Error('FORMAT_INVALID');
  const receipt = await verifyArtifact(createReadStream(packageFile, { highWaterMark: 31 }), expected);
  process.stdout.write(JSON.stringify(receipt) + '\n');
} catch {
  process.stderr.write('BYTE_VERIFICATION_REFUSED\n');
  process.exitCode = 2;
}
