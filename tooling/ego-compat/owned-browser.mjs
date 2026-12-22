import { spawn } from 'node:child_process';
import { mkdir, mkdtemp, readFile, writeFile } from 'node:fs/promises';
import { resolve, join } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { CdpConnection } from './cdp.mjs';

export async function launchOwnedBrowser({ executable, workRoot }) {
  if (!executable || !workRoot) throw new TypeError('Explicit browser executable and workRoot are required');
  await mkdir(resolve(workRoot), { recursive: true, mode: 0o700 });
  const profile = await mkdtemp(join(resolve(workRoot), 'owned-chromium-'));
  await writeFile(join(profile, 'fixture-owner.json'), JSON.stringify({ kind: 'ego-native-bridge-fixture/1', ownerPid: process.pid }), { mode: 0o600 });
  const child = spawn(resolve(executable), [
    '--headless=new', '--remote-debugging-address=127.0.0.1', '--remote-debugging-port=0',
    `--user-data-dir=${profile}`, '--no-first-run', '--no-default-browser-check',
    '--disable-background-networking', '--disable-component-update', '--disable-sync',
    '--disable-extensions', '--disable-default-apps', '--metrics-recording-only', 'about:blank',
  ], { windowsHide: true, stdio: ['ignore', 'ignore', 'pipe'], detached: process.platform !== 'win32' });
  let stderr = '';
  child.stderr.on('data', value => { stderr = (stderr + value).slice(-4096); });
  let launchError;
  child.on('error', error => { launchError = error; });
  let exited = false;
  const exit = new Promise(resolveExit => child.once('exit', () => { exited = true; resolveExit(); }));
  let client;
  const close = async () => {
    if (!exited && client) await client.request('Browser.close', {}, undefined, 2000).catch(() => {});
    await Promise.race([exit, delay(3000)]);
    if (!exited && child.pid) {
      if (process.platform === 'win32') {
        await new Promise(resolveKill => {
          const killer = spawn('taskkill.exe', ['/PID', String(child.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' });
          killer.once('exit', resolveKill); killer.once('error', resolveKill);
        });
      } else {
        try { process.kill(-child.pid, 'SIGKILL'); } catch (error) { if (error.code !== 'ESRCH') throw error; }
      }
      await Promise.race([exit, delay(2000)]);
    }
    client?.close();
    if (!exited && !launchError) throw new Error(`Owned browser PID ${child.pid} did not exit`);
  };
  try {
    let endpoint;
    const deadline = Date.now() + 12000;
    while (Date.now() < deadline) {
      if (launchError) throw launchError;
      if (exited) throw new Error(`Owned browser exited before readiness: ${stderr}`);
      try {
        const [portText, browserPath] = (await readFile(join(profile, 'DevToolsActivePort'), 'utf8')).trim().split(/\r?\n/);
        const port = Number(portText);
        if (!Number.isInteger(port) || port < 1 || port > 65535 || !/^\/devtools\/browser\/[a-zA-Z0-9-]+$/.test(browserPath)) throw new Error('Malformed owned browser endpoint');
        endpoint = `ws://127.0.0.1:${port}${browserPath}`;
        break;
      } catch (error) { if (error.code !== 'ENOENT') throw error; }
      await delay(50);
    }
    if (!endpoint) throw new Error(`Owned browser startup timed out: ${stderr}`);
    client = await CdpConnection.connect(endpoint);
    const processInfo = await client.request('SystemInfo.getProcessInfo');
    const roots = processInfo.processInfo.filter(row => row.type === 'browser');
    if (roots.length !== 1 || Number(roots[0].id) !== child.pid) throw new Error('CDP browser PID does not match the freshly spawned process');
    const version = await client.request('Browser.getVersion');
    return { client, profile, pid: child.pid, version, close };
  } catch (error) { await close(); throw error; }
}
