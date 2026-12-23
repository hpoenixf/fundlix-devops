// Trusted installed runner: checks local immutable bytes only, never fetches or runs a bundle.
import { createReadStream } from 'node:fs';
import { verifyArtifact } from '../artifacts/artifact.mjs';

try {
  let size = 0;
  const chunks = [];
  for await (const chunk of process.stdin) {
    size += chunk.byteLength;
    if (size > 4096) throw Error('LIMIT');
    chunks.push(chunk);
  }
  const options = JSON.parse(Buffer.concat(chunks).toString('utf8'));
  const result = await verifyArtifact(createReadStream(options.file), options.expectation);
  process.stdout.write(JSON.stringify(result) + '\n');
} catch {
  process.exitCode = 1;
}
