import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

export const repositoryRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
export const sdkRoot = path.join(repositoryRoot, '.upstream', 'ego-sdk');
export const sdkLock = JSON.parse(await readFile(path.join(repositoryRoot, 'upstream', 'ego-sdk.lock.json'), 'utf8'));

export async function verifySdkFiles(directory = sdkRoot) {
  for (const [name, expected] of Object.entries(sdkLock.files)) {
    let bytes;
    try { bytes = await readFile(path.join(directory, name)); }
    catch (error) { throw new Error(`Missing pinned SDK file ${name}. Run tooling/ego-compat/stage-sdk.mjs with the prepared SDK directory.`, { cause: error }); }
    const hash = createHash('sha256').update(bytes).digest('hex');
    if (bytes.length !== expected.bytes || hash !== expected.sha256) throw new Error(`Pinned SDK integrity mismatch: ${name}`);
  }
  return path.join(directory, 'ego-sdk.mjs');
}

export async function loadPinnedSdk() {
  const file = await verifySdkFiles();
  return import(pathToFileURL(file).href);
}
