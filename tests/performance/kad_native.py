"""Disposable Actions checkout only. Native Gecko desktop tests."""
import sys, os, time, random, shutil, tempfile, json, uuid, csv, threading, subprocess, importlib.util
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import psutil
KIT=Path(__file__).resolve().parent
def module(name,file):
    spec=importlib.util.spec_from_file_location(name,file)
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m
class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.send_header("Content-Type","text/html"); self.end_headers()
        self.wfile.write(b"<title>Reading test</title><main>Reading test</main><script>window.bodyData=new Uint8Array(4*1024*1024).fill(7)</script>")
    def log_message(self,*args): pass

def metrics(pid):
    parent=psutil.Process(pid)
    out={}
    for p in [parent]+parent.children(recursive=True):
        try:
            m=p.memory_info(); t=p.cpu_times()
            out[(p.pid,p.create_time())]=(m.rss,m.private,t.user+t.system)
        except psutil.NoSuchProcess: pass
    return out

def sample(pid,name,fn):
    a=metrics(pid);start=time.perf_counter()
    fn()
    b=metrics(pid);end=time.perf_counter()
    cpu=sum(v[2]-a.get(k,(0,0,0))[2] for k,v in b.items())
    return dict(phase=name,wall_s=end-start,cpu_s=cpu,private_MiB=sum(v[1] for v in b.values())/2**20,
                rss_sum_MiB=sum(v[0] for v in b.values())/2**20,exited=len(a.keys()-b.keys()),processes=len(b))

def bench(root,mask,origin):
    rm=module('rooms',root/'tests/rooms/smoke_windows.py')
    rt=module('runtime',root/'tests/runtime/smoke_windows.py')
    session=root/'work'/str(uuid.uuid4())
    started=time.perf_counter()
    proc=rt.launcher.launch(session,user_url=origin,seconds=90)
    try:
        status=rt.wait_for(lambda:rt.report(session),lambda r:(r.get('user') or {}).get('state')=='ready')
        pid=status['user']['hostPid']
        stats=metrics(proc.pid)
        yield dict(phase="startup", wall_s=time.perf_counter()-started, cpu_s=sum(v[2] for v in stats.values()),private_MiB=sum(v[1] for v in stats.values())/2**20)
        time.sleep(3)
        yield sample(proc.pid,"stage1_agent_off_idle",lambda:time.sleep(6))
    finally:
        if 'pid' in locals(): rt.close_browser(pid)
        proc.wait(timeout=100)
    binary=rm.launcher.host_executable(rm.launcher.verify_runtime())
    profile=root/'work'/'rooms-tests'/str(uuid.uuid4());port=rm.free_port()
    proc=rm.start_host(binary,binary.parent/'browser/application.ini',profile,port)
    client=None; host=None
    try:
        client=rm.connect(profile,port);rm.chrome(client,rm.ATTACH)
        # connect() already checked moz:profile against the unique test profile.
        # Gecko can use a transient Windows launcher before the real browser.
        host=psutil.Process(int(client.session_capabilities["moz:processID"]))
        if not Path(host.exe()).samefile(binary): raise RuntimeError("unexpected host executable")
        print("Owned launcher and browser",proc.pid,host.pid,flush=True)
        def js(code,*args):
            return rm.chrome(client,"""
              const w=Services.wm.getMostRecentWindow("navigator:browser"),b=w.gBrowser;
              const c=ChromeUtils.importESModule('resource://kadasta/Rooms.sys.mjs').getRooms(w);
              const shell=ChromeUtils.importESModule('resource://kadasta/ChromeShell.sys.mjs').getChromeShell(w);
            """+code,list(args))
        rm.wait_for(lambda:js('return !!shell;'))
        ids=[]
        js("w.resizeTo(1280, 900);")
        for i in range(8):
            ids.append(rm.controller(client,'createRoom',['Fixture '+str(i)])['id'])
            js('const t=b.addTab(arguments[0],{triggeringPrincipal:Services.scriptSecurityManager.getSystemPrincipal()}); b.selectedTab=t;',origin+'/'+str(i))
            rm.wait_for(lambda:js('return b.selectedBrowser.currentURI.spec===arguments[0] && !b.selectedBrowser.webProgress.isLoadingDocument;',origin+'/'+str(i)))
        def switches():
            for i in range(80):rm.controller(client,'switchRoom',[ids[i%8]])
        yield sample(host.pid,"stage0_switch",switches)
        counts=[]
        def previews():
            for _ in range(5):
                js('shell.openOverview();');time.sleep(.45); counts.append(js('return shell.snapshot().previewCount;')); js('shell.closeOverview();')
        yield dict(sample(host.pid,'stage0_preview',previews),previews=counts)
        if min(counts)<1: print("::warning::Preview incomplete",counts)
        for room in ids:
            rm.controller(client,'switchRoom',[room])
            permitted=js('if(!b.selectedBrowser.currentURI.spec.startsWith(arguments[0])) throw Error("wrong fixture"); if(c.allowSleep) {try { c.allowSleep(b.selectedTab); } catch(e) {return String(e);} } return true;',origin+'/')
            if permitted is not True: print('::warning::',permitted)
        js('b.selectedTab=b.addTab("about:blank",{triggeringPrincipal:Services.scriptSecurityManager.getSystemPrincipal()});')
        yield sample(host.pid,'stage0_before_sleep',lambda:time.sleep(2))
        after=sample(host.pid,'stage0_after_sleep',lambda:time.sleep(12))
        pending=js('return Array.from(b.tabs).filter(t=>t.hasAttribute("pending")).length;')
        yield dict(after,pending=pending)
        if '3' in mask and pending<8: print(f'::warning::Only {pending} pending tabs on {mask}; flag as incomplete')
    finally:
        rm.native_quit(client)
        if client is None and proc.poll() is None: proc.terminate()
        if host is not None and host.is_running(): host.wait(timeout=40)
        proc.wait(timeout=45)


BASE="5a74d4a7b0ac738a0bd5a35d4a76fab220242168"
def variant(path,mask,base,full,edits):
    feature={'Rooms.sys.mjs':'3','ChromeShell.sys.mjs':'2','RuntimeHost.sys.mjs':'4'}[path]
    if feature=='4':return full if '4' in mask else base
    active=feature in mask
    if active==('1' in mask):return full if active else base
    a=(full if active else base).splitlines(True)
    for i,j,lines in reversed(edits[path+('remove' if active else 'add')]):a[i:j]=[lines]
    return ''.join(a)

def main():
    assert sys.platform=="win32" and os.getenv('GITHUB_ACTIONS')=='true'
    root=KIT.parents[1]
    block=int(sys.argv[1])
    out=root/'artifacts/native'
    out.mkdir(parents=True,exist_ok=True)
    server=ThreadingHTTPServer(('127.0.0.1',0),Site)
    threading.Thread(target=server.serve_forever,daemon=True).start()
    files=[root/'browser/kadasta/modules'/(n+'.sys.mjs') for n in ['ChromeShell','Rooms','RuntimeHost']]
    orig={p:p.read_text(encoding='utf8') for p in files}
    base={p:subprocess.check_output(['git','show',BASE+':'+p.relative_to(root).as_posix()],cwd=root).decode().replace('\r\n','\n') for p in files}
    edits=json.loads((KIT/'kad001.json').read_text())
    masks=['0','1','2','3','4','1234','234','134','124','123']
    random.Random(421+block).shuffle(masks)
    try:
        with (out/f'block-{block}.jsonl').open('w',encoding='utf8') as f:
            for mask in masks:
                print('Variant',mask,flush=True)
                for p in files:
                    code=variant(p.name,mask,base[p],orig[p],edits)
                    p.write_text(code.replace('15 * 60_000','8_000'),encoding='utf8')
                subprocess.run([sys.executable,'tooling/stage0/prepare_windows.py','--refresh-overlay'],check=True,cwd=root)
                for row in bench(root,mask,f'http://127.0.0.1:{server.server_port}'):
                    line=json.dumps(dict(block=block,mask=mask,**row))
                    print('KAD_RESULT '+line,flush=True)
                    f.write(line+'\n');f.flush()
    finally:
        for p in files:p.write_text(orig[p],encoding='utf8')
        server.shutdown()
if __name__=='__main__':main()
