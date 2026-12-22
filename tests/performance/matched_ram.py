"""Matched product RAM: fresh normal Kadasta (worker standby) vs fresh Ego.

Run only an approved pair plan. Page workload/control is product-neutral. Existing
Ego instances are never connected to, navigated or terminated.
"""
from __future__ import annotations
import argparse
import ctypes
from ctypes import wintypes
import importlib.util
import hashlib
import json
from pathlib import Path
import subprocess
import time
import traceback
import uuid

import psutil

ROOT=Path(__file__).resolve().parents[2]
EGO=Path('C:/Program Files/Citro Labs/ego lite/Application/ego.exe')
NODE=Path('C:/Program Files/nodejs/node.exe')
WIDTH,HEIGHT=800,450


def load(name,relative):
    spec=importlib.util.spec_from_file_location(name,ROOT/relative)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def identity(process):
    return process.pid,process.create_time()


def running(known):
    result=[]
    for pid,created in known:
        try:
            p=psutil.Process(pid)
            if p.create_time()==created and p.is_running(): result.append(p)
        except psutil.NoSuchProcess: pass
    return result


def remember_tree(pid,known):
    try:
        p=psutil.Process(pid)
        for item in [p,*p.children(recursive=True)]:
            try: known[identity(item)]=item
            except psutil.NoSuchProcess: pass
    except psutil.NoSuchProcess: pass


def owned_kill(known):
    targets=running(known)
    for item in reversed(targets):
        try: item.terminate()
        except psutil.NoSuchProcess: pass
    _,left=psutil.wait_procs(targets,timeout=2)
    for item in left:
        try:
            if identity(psutil.Process(item.pid)) in known: item.kill()
        except psutil.NoSuchProcess: pass
    psutil.wait_procs(left,timeout=2)


class Windows:
    def __init__(self):
        self.api=ctypes.WinDLL('user32',use_last_error=True)
        self.callback=ctypes.WINFUNCTYPE(wintypes.BOOL,wintypes.HWND,wintypes.LPARAM)
        self.api.EnumWindows.argtypes=[self.callback,wintypes.LPARAM]
        self.api.GetWindowThreadProcessId.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.DWORD)]
        self.api.GetClassNameW.argtypes=[wintypes.HWND,wintypes.LPWSTR,ctypes.c_int]
        self.api.IsWindowVisible.argtypes=[wintypes.HWND]
        self.api.GetWindowRect.argtypes=[wintypes.HWND,ctypes.POINTER(wintypes.RECT)]
        self.api.SetWindowPos.argtypes=[wintypes.HWND,wintypes.HWND,ctypes.c_int,ctypes.c_int,ctypes.c_int,ctypes.c_int,wintypes.UINT]
        self.api.ShowWindow.argtypes=[wintypes.HWND,ctypes.c_int]
        self.api.SetForegroundWindow.argtypes=[wintypes.HWND]
        self.api.PostMessageW.argtypes=[wintypes.HWND,wintypes.UINT,wintypes.WPARAM,wintypes.LPARAM]
        self.api.IsIconic.argtypes=[wintypes.HWND]
        self.api.GetForegroundWindow.restype=wintypes.HWND
        self.api.SetThreadDpiAwarenessContext.argtypes=[ctypes.c_void_p]
        self.api.SetThreadDpiAwarenessContext.restype=ctypes.c_void_p
        if not self.api.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4)):
            raise RuntimeError('Cannot establish physical-pixel window coordinates')

    def browser_window(self,known):
        pids={p.pid for p in running(known)}
        found=[]
        @self.callback
        def visit(hwnd,_):
            pid=wintypes.DWORD()
            self.api.GetWindowThreadProcessId(hwnd,ctypes.byref(pid))
            if pid.value in pids and self.api.IsWindowVisible(hwnd):
                kind=ctypes.create_unicode_buffer(128)
                self.api.GetClassNameW(hwnd,kind,128)
                if kind.value in ('MozillaWindowClass','Chrome_WidgetWin_1'):found.append((hwnd,pid.value,kind.value))
            return True
        self.api.EnumWindows(visit,0)
        if len(found)!=1:raise RuntimeError(f'Expected one owned visible browser window; got {found}')
        return found[0]

    def fit(self,hwnd,viewport):
        rect=wintypes.RECT()
        self.api.ShowWindow(hwnd,9)
        self.api.SetForegroundWindow(hwnd)
        if not self.api.GetWindowRect(hwnd,ctypes.byref(rect)):raise ctypes.WinError(ctypes.get_last_error())
        dpr=viewport['dpr']
        width=rect.right-rect.left+round((WIDTH-viewport['width'])*dpr)
        height=rect.bottom-rect.top+round((HEIGHT-viewport['height'])*dpr)
        if not self.api.SetWindowPos(hwnd,None,40,40,width,height,0x40):raise ctypes.WinError(ctypes.get_last_error())

    def close(self,hwnd):
        self.api.PostMessageW(hwnd,0x0010,0,0)

    def visible_foreground(self,hwnd):
        value={'visible':bool(self.api.IsWindowVisible(hwnd)),
               'minimized':bool(self.api.IsIconic(hwnd)),
               'foreground':self.api.GetForegroundWindow()==hwnd}
        if not value['visible'] or value['minimized'] or not value['foreground']:
            raise RuntimeError(f'Owned browser visibility changed: {value}')
        return value


def latest_ready(server,token,page,deadline):
    while time.monotonic()<deadline:
        rows=[r for r in server.rows(token) if r.get('event')=='ready' and r.get('page')==page]
        if rows:return rows[-1]
        time.sleep(.04)
    raise TimeoutError('Page readiness deadline')


def fit_viewport(server,token,page,known,windows,deadline):
    value=latest_ready(server,token,page,deadline)
    window=windows.browser_window(known)
    for _ in range(5):
        windows.fit(window[0],value['viewport'])
        time.sleep(.15)
        value=latest_ready(server,token,page,deadline)
        viewport=value['viewport']
        if viewport['width']==WIDTH and viewport['height']==HEIGHT and viewport['visibility']=='visible':
            return value,window
        until=min(deadline,time.monotonic()+.6)
        while time.monotonic()<until:
            value=latest_ready(server,token,page,deadline)
            if value['viewport']['width']==WIDTH and value['viewport']['height']==HEIGHT and value['viewport']['visibility']=='visible':return value,window
            time.sleep(.05)
    raise RuntimeError(f'Viewport mismatch after bounded resize: {value}')


def ego_roots(profile,started,known):
    roots=[]
    wanted='--user-data-dir='+str(profile)
    for process in psutil.process_iter(['pid','name','create_time']):
        if (process.info['name'] or '').lower()!='ego.exe' or process.info['create_time']<started-1:continue
        try:
            args=process.cmdline()
            if wanted.casefold() not in [a.casefold() for a in args]:continue
            # Child renderer flags may repeat the directory; only a browser root
            # has no --type. Retain all descendants of the verified browser root.
            if any(a.startswith('--type=') for a in args):continue
            executable=Path(process.exe()).resolve()
            if executable!=EGO.resolve():raise RuntimeError('Unexpected Ego browser executable')
            roots.append(process.pid)
            remember_tree(process.pid,known)
        except psutil.NoSuchProcess:continue
    root_set=set(roots)
    return [pid for pid in roots if psutil.Process(pid).ppid() not in root_set]


def job_members(job,known):
    result={}
    for pid in job.pids():
        try:
            process=psutil.Process(pid)
            key=identity(process)
            result[key]=process
            known[key]=process
        except psutil.NoSuchProcess:raise RuntimeError('Owned job member exited during enumeration')
    return result


def ego_snapshot(profile,started,known,probe,job):
    roots=ego_roots(profile,started,known)
    if len(roots)!=1:raise RuntimeError(f'Ego isolated root count={len(roots)}')
    first=job_members(job,known)
    if roots[0] not in {pid for pid,_ in first}:raise RuntimeError('Ego browser root outside owned kernel job')
    snapshot=probe.account(list(first.values()))
    second=set(job_members(job,known))
    if set(first)!=second:
        snapshot['errors'].append({'error':'Owned Ego PID/create-time population changed while sampling'})
    snapshot['complete']=snapshot['complete'] and set(first)==second
    if not snapshot['complete']:
        for key in ('privateResidentMiB','privateCommitMiB','summedWorkingSetMiB'):snapshot[key]=None
    snapshot['rootPids']=roots
    snapshot['ownership']='Windows kernel job, assigned before first instruction; descendants cannot break away'
    return snapshot


def check_done(row,expected):
    if row.get('actionCount')!=200 or row.get('checksum')!=expected['checksum']:raise RuntimeError('Action/checksum mismatch')
    if row.get('retainedArrayLen')!=expected['retained']:raise RuntimeError('Retained array length mismatch')
    if row.get('nodes')!={k:v for k,v in expected.items() if k not in ('actionCount','checksum')}:raise RuntimeError(f'Page structure mismatch: {row}')
    v=row.get('viewport',{})
    if (v.get('width'),v.get('height'),v.get('visibility'))!=(WIDTH,HEIGHT,'visible'):raise RuntimeError('Done viewport/visibility mismatch')


def trial(product,pair,server,fixture,base,deadline,windows):
    token=uuid.uuid4().hex
    server.new_trial(token)
    root=base/product
    root.mkdir(parents=True,exist_ok=False)
    report={'product':product,'pair':pair,'token':token,'root':str(root),'success':False,'phases':[],'errors':[]}
    known={}
    process=None
    job=None
    window=None
    probe=load('matched_ram_accounting','tests/performance/ram_probe.py')
    launcher=load('matched_runtime','tooling/runtime/launch_windows.py')
    started=time.time()
    start_clock=time.monotonic()
    try:
        if deadline-time.monotonic()<16:raise TimeoutError('Insufficient pair time to start another browser')
        if product=='kadasta':
            session=root/'session'
            process=launcher.launch(session,user_url=server.url(token,'article'),seconds=55)
            remember_tree(process.pid,known)
            status=probe.wait_status(session,process,lambda s:s['user']['state']=='ready' and s['worker']['state']=='standby' and s['workerJobProcesses']==0,seconds=min(22,deadline-time.monotonic()-9))
            report['statusAtReady']=status
            remember_tree(process.pid,known)
            def capture():
                value=probe.read_status(session)
                if value['user']['state']!='ready' or value['worker']['state']!='standby' or value['workerJobProcesses']!=0 or value['worker']['hostPid'] is not None:raise RuntimeError('Kadasta primary mode changed from user+standby')
                snap=probe.owned_memory(value)
                for row in snap['processes']:known[(row['pid'],row['created'])]=None
                return snap
        else:
            # The separate approved metadata probe is reviewed before this pair.
            manifest=json.loads((ROOT/'docs/research/matched-ram/external-large-inputs-v1.json').read_text(encoding='utf-8'))
            for item in manifest['files']:
                file=Path(item['path'])
                if file.stat().st_size!=item['size']:raise RuntimeError('Large runtime input size changed')
                with file.open('rb') as stream:
                    if hashlib.file_digest(stream,'sha256').hexdigest()!=item['sha256']:raise RuntimeError('Large runtime input bytes changed')
            report['largeInputsVerified']=manifest
            profile=root/'user-data'
            profile.mkdir()
            (profile/'matched-owner.json').write_text(json.dumps({'kind':'kadasta-ego-matched/1','token':token}),encoding='utf-8')
            jobs=load('matched_owned_job','tests/performance/owned_windows_job.py')
            job=jobs.OwnedJob([str(EGO),'--user-data-dir='+str(profile),'--remote-debugging-port=0','--no-first-run','--no-default-browser-check','--new-window','about:blank'],root)
            process=job
            report['egoKernelJob']=True
            remember_tree(process.pid,known)
            until=min(deadline-12,time.monotonic()+18)
            while time.monotonic()<until:
                roots=ego_roots(profile,started,known)
                initialized=any(p.is_dir() and (p/'Preferences').is_file() for p in profile.iterdir())
                members=job_members(job,known)
                if len(roots)==1 and roots[0] in {pid for pid,_ in members} and initialized and (profile/'DevToolsActivePort').is_file() and (profile/'Local State').is_file():break
                time.sleep(.1)
            else:raise TimeoutError('Ego did not establish a separately owned profile/debugger; no workload URL was sent')
            owned=subprocess.run([str(NODE),str(ROOT/'tooling/performance/ego_owned_navigate.mjs'),str(profile),server.url(token,'article'),json.dumps([pid for pid,_ in job_members(job,known)])],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=min(10,deadline-time.monotonic()-8),creationflags=subprocess.CREATE_NO_WINDOW)
            (root/'navigation.stdout.json').write_bytes(owned.stdout)
            (root/'navigation.stderr.log').write_bytes(owned.stderr)
            if owned.returncode:raise RuntimeError('Isolated Ego profile/navigation proof failed: '+owned.stderr.decode('utf-8','replace')[-1500:])
            report['egoProfileProof']=json.loads(owned.stdout)
            def capture():return ego_snapshot(profile,started,known,probe,job)
        report['launchedToProductReadySeconds']=time.monotonic()-start_clock
        for page in fixture.PAGES:
            latest_ready(server,token,page,min(deadline-8,time.monotonic()+8))
            remember_tree(process.pid,known)
            ready,window=fit_viewport(server,token,page,known,windows,min(deadline-8,time.monotonic()+4))
            if ready.get('counts')!={k:v for k,v in fixture.EXPECTED[page].items() if k not in ('actionCount','checksum')}:raise RuntimeError('Initial page structure mismatch')
            server.go(token,page)
            done=server.wait(token,'done',page,min(deadline-8,time.monotonic()+5))
            check_done(done,fixture.EXPECTED[page])
            phase={'page':page,'ready':ready,'done':done,'samples':[],'rejectedSamples':[]}
            report['phases'].append(phase)
            while time.monotonic()<done['serverMonotonic']+2:
                if time.monotonic()>deadline-7:raise TimeoutError('Settle deadline')
                windows.visible_foreground(window[0])
                time.sleep(.05)
            next_sample=0
            while len(phase['samples'])<3:
                if time.monotonic()>deadline-6:raise TimeoutError('Memory sample deadline')
                if time.monotonic()<next_sample:time.sleep(.03);continue
                before_visibility=windows.visible_foreground(window[0])
                snap=capture()
                snap['windowBefore']=before_visibility
                snap['windowAfter']=windows.visible_foreground(window[0])
                snap['sampledMonotonic']=time.monotonic()
                if snap['complete']:
                    phase['samples'].append(snap)
                    next_sample=time.monotonic()+.5
                else:
                    phase['rejectedSamples'].append(snap)
                    time.sleep(.1)
            if page=='article':server.advance(token,page,'app')
        report['success']=len(report['phases'])==2
    except Exception as error:
        report['errors'].append(f'{type(error).__name__}: {error}')
        report['traceback']=traceback.format_exc(limit=5)
    finally:
        server.finish(token)
        if process:remember_tree(process.pid,known)
        if job:
            try:job_members(job,known)
            except Exception as error:report['errors'].append('cleanup-enumeration:'+str(error))
        if window:
            try:windows.close(window[0])
            except Exception as error:report['normalCloseError']=str(error)
        end=min(deadline-1,time.monotonic()+3)
        def current_owned():return job.pids() if job else [p.pid for p in running(known)]
        while time.monotonic()<end and current_owned():
            if process:remember_tree(process.pid,known)
            time.sleep(.1)
        report['cleanupMode']='normal-close'
        if current_owned():
            report['cleanupFallback']=True
            report['cleanupMode']='owned-job-termination' if job else 'owned-tree-termination'
            try:
                if job:
                    job_members(job,known)
                    job.terminate_all()
                    until=time.monotonic()+2
                    while job.pids() and time.monotonic()<until:time.sleep(.05)
                else:
                    if process:remember_tree(process.pid,known)
                    owned_kill(known)
            except Exception as error:report['errors'].append('cleanup:'+str(error))
        report['remainingOwnedPids']=current_owned()
        if job:job.close()
        report['observedOwnership']=[{'pid':pid,'created':created} for pid,created in known]
        report['pageBeacons']=server.rows(token)
        report['elapsedSeconds']=time.monotonic()-start_clock
        report['success']=report['success'] and not report['errors'] and not report['remainingOwnedPids']
    return report


def run(pair,order):
    if pair not in ('a','b','repair-a','repair-b') or order not in ('ego,kadasta','kadasta,ego'):raise ValueError('Unknown frozen pair/order')
    output=ROOT/'artifacts/performance/matched-ram'/f'pair-{pair}.json'
    if output.exists():raise FileExistsError('Refusing to overwrite a trial')
    base=ROOT/'work/matched-ram'/f'{pair}-{uuid.uuid4().hex}'
    base.mkdir(parents=True)
    started=time.monotonic()
    deadline=started+(49 if pair.startswith('repair-') else 54)
    report={'schema':'kadasta-ego-matched/1','pair':pair,'order':order.split(','),'success':False,'trials':[],
            'viewportCSS':[WIDTH,HEIGHT],'settleSeconds':2,'samplesPerPage':3,'sampleGapSeconds':.5,'errors':[],
            'limits':'Fresh visible user browser; Kadasta worker standby; two deterministic pages and200actions perpage; no existing Ego connection; profiler/controller processes excluded equally.'}
    server=None
    try:
        fixture=load('matched_fixture','tests/performance/matched_fixture.py')
        server=fixture.FixtureServer().start()
        windows=Windows()
        for product in report['order']:
            value=trial(product,pair,server,fixture,base,deadline,windows)
            report['trials'].append(value)
            output.parent.mkdir(parents=True,exist_ok=True)
            output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
            if not value['success']:raise RuntimeError('Stop pair after failed owned trial')
        for page in fixture.PAGES:
            first=next(p for p in report['trials'][0]['phases'] if p['page']==page)['done']
            second=next(p for p in report['trials'][1]['phases'] if p['page']==page)['done']
            for key in ('actionCount','checksum','retainedArrayLen','viewport','nodes'):
                if first[key]!=second[key]:raise RuntimeError(f'Unmatched page behavior: {page}/{key}')
        report['success']=True
    except Exception as error:
        report['errors'].append(f'{type(error).__name__}: {error}')
        report['traceback']=traceback.format_exc(limit=5)
    finally:
        if server:server.close()
        report['elapsedSeconds']=time.monotonic()-started
        report['success']=report['success'] and report['elapsedSeconds']<60
        output.parent.mkdir(parents=True,exist_ok=True)
        output.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--pair',required=True)
    parser.add_argument('--order',required=True)
    args=parser.parse_args()
    result=run(args.pair,args.order)
    print(json.dumps({'success':result['success'],'pair':args.pair,'errors':result['errors'],'report':str(ROOT/'artifacts/performance/matched-ram'/f'pair-{args.pair}.json')}))
    raise SystemExit(0 if result['success'] else 1)
