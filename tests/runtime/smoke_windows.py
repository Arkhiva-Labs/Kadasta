"""Native owned-process fixtures, synthetic login only; no personal accounts.

The monitor fixture calls the real XUL button's doCommand from trusted product
code. It verifies event wiring, not an OS mouse click or a visual screenshot.
"""
from __future__ import annotations
import ctypes
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import platform
import threading
import time
import urllib.parse
import uuid

ROOT = Path(__file__).resolve().parents[2]
def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    value = importlib.util.module_from_spec(spec); spec.loader.exec_module(value)
    return value
launcher = module('runtime_launcher', ROOT/'tooling/runtime/launch_windows.py')
stage0 = module('native_helpers', ROOT/'tests/stage0/smoke_windows.py')
user32 = ctypes.WinDLL('user32', use_last_error=True)
enum_callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [enum_callback, wintypes.LPARAM]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


def visible_windows(pid):
    result = []
    @enum_callback
    def visit(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            result.append(hwnd)
        return True
    user32.EnumWindows(visit, 0)
    return result


def close_browser(pid):
    windows = visible_windows(pid)
    assert windows, f'No owned visible window for {pid}'
    for hwnd in windows:
        assert user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE, owned windows only


def wait_for(function, predicate=lambda value: bool(value), timeout=45):
    end = time.monotonic()+timeout
    last = None
    while time.monotonic() < end:
        try:
            last = function()
            if predicate(last): return last
        except (OSError, ValueError, KeyError): pass
        time.sleep(0.1)
    raise AssertionError(f'Deadline; last={last!r}')


def report(root): return json.loads((root/'runtime-status.json').read_text())
def host_report(root, role): return json.loads((root/f'{role}-profile/kadasta-runtime-host.json').read_text())
def both_ready(value): return value['state']=='running' and value['user']['state']=='ready' and value['worker']['state']=='ready'
def pids(value):
    return [host[key] for host in [value.get('user'),value['worker']] if host for key in ['launcherPid','hostPid','linkPid'] if host.get(key)]


class Fixture(BaseHTTPRequestHandler):
    observations = []
    lock = threading.Lock()
    def log_message(self, *_): pass
    def do_GET(self):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        role = query.get('role',['worker'])[0]
        if role not in ['login','user','worker']:
            self.send_error(400); return
        self.send_response(200)
        self.send_header('Content-Type','text/html; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        if role in ['login','user']:
            identity = 'worker-persistent' if role=='login' else 'user-persistent'
            self.send_header('Set-Cookie',f'kadasta_test_login={identity}; Max-Age=3600; Path=/; HttpOnly; SameSite=Lax')
        self.end_headers()
        body = '''<!doctype html><meta charset="utf-8"><title>Kadasta native fixture</title>
<h1>Kadasta owned fixture</h1><input autofocus placeholder="Native input fixture"><p id="state"></p>
<script>
const role=ROLE;
const before=localStorage.getItem('kadasta_test_identity');
if(role==='login')localStorage.setItem('kadasta_test_identity','worker-login');
if(role==='user')localStorage.setItem('kadasta_test_identity','user-login');
let tick=0;
function report(){const data={role,before,stored:localStorage.getItem('kadasta_test_identity'),tick:++tick};
document.getElementById('state').textContent=JSON.stringify(data);fetch('/observation',{method:'POST',body:JSON.stringify(data)});}
report();setInterval(report,500);
</script>'''.replace('ROLE',json.dumps(role))
        self.wfile.write(body.encode())
    def do_POST(self):
        size = int(self.headers.get('Content-Length','0'))
        if size>2048: self.send_error(413);return
        data = json.loads(self.rfile.read(size))
        data['cookie'] = self.headers.get('Cookie','')
        with self.lock: self.observations.append(data)
        self.send_response(204);self.end_headers()


def observations(role):
    with Fixture.lock: return [dict(item) for item in Fixture.observations if item['role']==role]


def main():
    if platform.system()!='Windows': raise RuntimeError('Native Windows only')
    server = ThreadingHTTPServer(('127.0.0.1',0),Fixture)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    origin=f'http://127.0.0.1:{server.server_port}'
    root=ROOT/'work/runtime-tests'/f'native-{uuid.uuid4()}'
    results=[]; processes=[]; seen_pids=set()
    try:
        login=launcher.launch(root,login=True,worker_url=origin+'/?role=login',seconds=120)
        processes.append(login)
        first=wait_for(lambda:report(root),lambda r:r['mode']=='worker-login' and r['worker']['state']=='ready')
        seen_pids.update(pids(first))
        wait_for(lambda:observations('login'))
        assert first['user'] is None and first['worker']['headless'] is False
        close_browser(first['worker']['hostPid'])
        assert login.wait(timeout=40)==0
        assert report(root)['workerJobProcesses']==0
        results.append({'scenario':'explicit-worker-login','passed':True,'syntheticIdentityOnly':True,'gracefulClose':True})

        process=launcher.launch(root,isolated=True,user_url=origin+'/?role=user',worker_url=origin+'/?role=worker',seconds=120)
        processes.append(process)
        current=wait_for(lambda:report(root),both_ready)
        seen_pids.update(pids(current))
        assert current['user']['profile']!=current['worker']['profile']
        assert current['user']['hostPid']!=current['worker']['hostPid']
        assert visible_windows(current['user']['hostPid'])
        assert not visible_windows(current['worker']['hostPid'])
        assert current['user']['monitorPresent'] and not current['worker']['monitorPresent']
        for role in ['user', 'worker']:
            policy=wait_for(lambda:host_report(root,role),lambda r:'resourcePolicy' in r)['resourcePolicy']
            assert policy['prelaunchEnabled'] is False,policy
            assert policy['fissionEnabled'] is True and policy['contentSandboxLevel']>0,policy
            assert policy['isolatedProcessLimit']==(1 if role=='worker' else 4),policy
        worker=wait_for(lambda:observations('worker'))[-1]
        human=wait_for(lambda:observations('user'))[-1]
        assert worker['stored']=='worker-login' and 'worker-persistent' in worker['cookie'],worker
        assert human['before'] is None and human['stored']=='user-login' and 'user-persistent' in human['cookie'],human
        assert 'worker-persistent' not in human['cookie'] and 'user-persistent' not in worker['cookie']
        monitor=wait_for(lambda:host_report(root,'user'),lambda r:r['task'] and r['task']['state']=='ready')
        assert 'headless' in monitor['monitorText'] and monitor['agentDispatchEnabled'] is False
        results.append({'scenario':'visible-user-independent-headless-worker','passed':True,'runtimePid':process.pid,'userPid':current['user']['hostPid'],'workerPid':current['worker']['hostPid'],'visibleUserWindow':True,'visibleWorkerWindows':0,'separateProfiles':True,'persistedWorkerCookieAndLocalStorage':True,'humanStateSeparated':True,'monitorText':monitor['monitorText']})

        collision=launcher.launch(root,login=True,seconds=2)
        processes.append(collision)
        assert collision.wait(timeout=8)!=0
        assert report(root)['sessionId']==current['sessionId']
        results.append({'scenario':'concurrent-profile-lease-refused','passed':True})

        previous_ticks=len(observations('user'))
        stage0.terminate_owned(current['worker']['hostPid'],launcher.stage0.host_executable())
        fault=wait_for(lambda:report(root),lambda r:r['worker']['state']=='disconnected' and r['workerJobProcesses']==0)
        assert process.poll() is None and fault['user']['state']=='ready'
        wait_for(lambda:len(observations('user')),lambda n:n>previous_ticks+2)
        assert visible_windows(fault['user']['hostPid'])
        results.append({'scenario':'worker-crash-preserves-user','passed':True,'workerJobProcesses':0,'humanFixtureContinues':True})
        close_browser(fault['user']['hostPid'])
        assert process.wait(timeout=40)==0
        stopped=report(root)
        assert stopped['userJobProcesses']==stopped['workerJobProcesses']==0

        process=launcher.launch(root,isolated=True,user_url=origin+'/?role=user',worker_url=origin+'/?role=worker',monitor_smoke=True,seconds=120)
        processes.append(process)
        stop=wait_for(lambda:report(root),lambda r:r['worker']['state']=='stopped_by_user' and r['workerJobProcesses']==0 and r['user']['state']=='ready')
        seen_pids.update(pids(stop))
        rendered=wait_for(lambda:host_report(root,'user'),lambda r:r['smokeStopInvoked'] and r['task']['state']=='stopped_by_user' and 'Worker off' in (r['monitorText'] or ''))
        results.append({'scenario':'monitor-stop-button-event','passed':True,'method':'Trusted fixture invokes the real XUL doCommand handler; not an OS mouse click','monitorText':rendered['monitorText'],'userRemainsReady':True})
        close_browser(stop['user']['hostPid'])
        assert process.wait(timeout=40)==0

        process=launcher.launch(root,isolated=True,user_url=origin+'/?role=user',worker_url=origin+'/?role=worker',seconds=120)
        processes.append(process)
        crash=wait_for(lambda:report(root),both_ready)
        owned=pids(crash);seen_pids.update(owned)
        process.terminate();process.wait(timeout=8)
        for pid in owned: stage0.wait_dead(pid,timeout=10)
        results.append({'scenario':'runtime-crash-kills-owned-jobs','passed':True,'registeredAndLauncherPidsExited':owned})

        for pid in seen_pids: stage0.wait_dead(pid,timeout=10)
        evidence={'passed':True,'platform':platform.platform(),'runtimeVersion':json.loads((launcher.stage0.runtime_directory()/'kadasta/runtime.json').read_text())['runtimeVersion'],'scope':'Native Windows pinned Firefox binary overlay + Rust runtime; synthetic persistent worker login, separate profiles, monitor wiring and owned job cleanup. No real account login, arbitrary agent actions, OS sandbox or Linux qualification.','results':results}
        output=ROOT/'artifacts/runtime/windows-smoke.json';output.parent.mkdir(parents=True,exist_ok=True)
        output.write_text(json.dumps(evidence,indent=2)+'\n')
        print(json.dumps({'passed':True,'scenarios':len(results),'evidence':str(output)},indent=2),flush=True)
    finally:
        for process in processes:
            if process.poll() is None: process.terminate();process.wait(timeout=10)
        server.shutdown();server.server_close()


if __name__=='__main__': main()
