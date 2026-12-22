import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { NativeBridge } from './native-bridge.mjs';
import { launchOwnedBrowser } from './owned-browser.mjs';
import { loadPinnedSdk, verifySdkFiles } from './sdk.mjs';

const options = Object.fromEntries(process.argv.slice(2).map(value => {
  const match = /^--(browser|work|script)=(.+)$/.exec(value);
  if (!match) throw new Error('Use --browser=ABSOLUTE_PATH --work=ABSOLUTE_PATH --script=ABSOLUTE_PATH');
  return [match[1], match[2]];
}));
if (!options.browser || !options.work || !options.script) throw new Error('All three --browser, --work, and --script arguments are required');
for (const value of Object.values(options)) if (!path.isAbsolute(value)) throw new Error('All input paths must be absolute');
await verifySdkFiles();
const owned = await launchOwnedBrowser({ executable: options.browser, workRoot: options.work });
const bridge = new NativeBridge(owned.client);
globalThis.ego = bridge;
let sdk;
try {
  sdk = await loadPinnedSdk();
  await import(pathToFileURL(options.script).href);
} finally {
  try { if (sdk) await sdk.disposeEgoSdk(); }
  finally {
    try { await bridge.dispose(); }
    finally { await owned.close(); delete globalThis.ego; }
  }
}
