import { copyFile, mkdir } from 'node:fs/promises';
import path from 'node:path';
import { sdkLock, sdkRoot, verifySdkFiles } from './sdk.mjs';

const match = process.argv.length === 3 && /^--from=(.+)$/.exec(process.argv[2]);
if (!match || !path.isAbsolute(match[1])) throw new Error('Use node tooling/ego-compat/stage-sdk.mjs --from=ABSOLUTE_SDK_DIRECTORY');
const source = path.resolve(match[1]);
await verifySdkFiles(source);
await mkdir(sdkRoot, { recursive: true });
if (source !== path.resolve(sdkRoot)) {
  for (const name of Object.keys(sdkLock.files)) await copyFile(path.join(source, name), path.join(sdkRoot, name));
}
await verifySdkFiles();
console.log(JSON.stringify({ staged: sdkRoot, sourceCommit: sdkLock.commit, verifiedFiles: Object.keys(sdkLock.files) }, null, 2));
