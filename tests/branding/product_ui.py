"""Inspect real Kadasta UI in an isolated, explicitly owned automation profile."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parents[2]
PAGES = ("about:home", "about:newtab", "about:preferences", "about:preferences#about", "about:privatebrowsing", "about:addons", "about:support", "about:about")
TECHNICAL = {"about:support", "about:about"}


def run_ui_smoke(binary: Path, output: Path, timeout: float = 30, app_ini: Path | None = None, pages=PAGES, expected_name="Kadasta", use_app=True) -> dict:
    from marionette_driver.marionette import Marionette
    binary = binary.resolve()
    app_ini = (app_ini or binary.parent / "browser/application.ini").resolve()
    output = output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    report = {"binary": str(binary), "applicationIni": str(app_ini), "port": port,
              "profileOwnershipVerified": False, "pages": [], "failures": []}
    client = None
    actual_pid = None
    with tempfile.TemporaryDirectory(prefix="kadasta-product-ui-") as directory:
        profile = Path(directory)
        (profile / "kadasta-profile.json").write_text(json.dumps({"stage": 0, "scenario": "normal", "instanceId": str(uuid.uuid4())}))
        preferences = {"marionette.port": port, "remote.prefs.recommended": False,
                       "browser.shell.checkDefaultBrowser": False, "browser.aboutwelcome.enabled": False,
                       "browser.startup.homepage_override.mstone": "ignore"}
        (profile / "user.js").write_text("".join(f"user_pref({json.dumps(key)}, {json.dumps(value)});\n" for key, value in preferences.items()))
        stdout = (output / "host.stdout.log").open("wb")
        stderr = (output / "host.stderr.log").open("wb")
        args = [str(binary)] + (["-app", str(app_ini)] if use_app else [])
        process = subprocess.Popen(args + ["-no-remote", "--marionette", "--remote-allow-system-access", "-profile", str(profile), "-new-window", "about:blank"], stdout=stdout, stderr=stderr, creationflags=subprocess.CREATE_NO_WINDOW)
        stdout.close(); stderr.close()
        try:
            client = Marionette(host="127.0.0.1", port=port, socket_timeout=3)
            deadline = time.monotonic() + timeout
            while True:
                try:
                    client.start_session(capabilities={"pageLoadStrategy": "none"})
                    break
                except Exception:
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Owned Marionette session did not start")
                    time.sleep(.2)
            client.socket_timeout = timeout
            capabilities = client.session_capabilities
            if os.path.normcase(os.path.realpath(capabilities["moz:profile"])) != os.path.normcase(os.path.realpath(profile)):
                raise RuntimeError("Refusing to inspect a different browser profile")
            report["profileOwnershipVerified"] = True
            actual_pid = capabilities["moz:processID"]
            client.set_context("chrome")
            report["appinfo"] = client.execute_script("return {name:Services.appinfo.name,vendor:Services.appinfo.vendor,version:Services.appinfo.version,processId:Services.appinfo.processID};")
            expected_preferences = {"browser.newtabpage.enabled": True, "browser.preferences.moreFromMozilla": False,
                                    "browser.vpn_promo.enabled": False, "signon.firefoxRelay.feature": "disabled",
                                    "identity.fxaccounts.enabled": False, "toolkit.telemetry.enabled": False,
                                    "datareporting.policy.dataSubmissionEnabled": False, "datareporting.healthreport.uploadEnabled": False,
                                    "termsofuse.bypassNotification": True, "extensions.htmlaboutaddons.recommendations.enabled": False,
                                    "browser.discovery.enabled": False}
            keys = list(expected_preferences)
            report["preferences"] = client.execute_script("return Object.fromEntries(arguments[0].map(k=>{let t=Services.prefs.getPrefType(k);return [k,t===128?Services.prefs.getBoolPref(k):t===64?Services.prefs.getIntPref(k):t===32?Services.prefs.getStringPref(k):null]}));", script_args=[keys])
            if report["preferences"] != expected_preferences:
                report["failures"].append("product-preferences")
            report["telemetry"] = client.execute_script("const {TelemetryReportingPolicy}=ChromeUtils.importESModule('resource://gre/modules/TelemetryReportingPolicy.sys.mjs');return {canUpload:TelemetryReportingPolicy.canUpload(),acceptedVersion:Services.prefs.getIntPref('termsofuse.acceptedVersion',0)};")
            if report["telemetry"]["canUpload"] or report["telemetry"]["acceptedVersion"] != 0:
                report["failures"].append("unexpected-telemetry-or-terms-acceptance")
            if report["appinfo"]["name"] != expected_name:
                report["failures"].append("application-identity")
            report["chromeLabels"] = client.execute_script("return Array.from(document.querySelectorAll('[label],[value],[aria-label]')).map(e=>({id:e.id,label:e.getAttribute('label')||e.getAttribute('value')||e.getAttribute('aria-label')})).filter(x=>x.label && /Firefox|Kadasta/.test(x.label));")
            if any("Firefox" in item["label"] for item in report["chromeLabels"]):
                report["failures"].append("chrome-product-label")
            with (output / "browser-chrome.png").open("wb") as screenshot:
                client.save_screenshot(screenshot)
            client.set_context("content")
            for page in pages:
                client.navigate(page)
                deadline = time.monotonic() + 12
                earliest_capture = time.monotonic() + 1.5
                state = {}
                while time.monotonic() < deadline:
                    state = client.execute_script("""
                        const doc=document, text=doc.documentElement?.innerText||'';
                        const root=doc.querySelector('#root');
                        const isNewTab=['about:home','about:newtab'].includes(doc.documentURI);
                        return {uri:doc.documentURI,title:doc.title,text,
                          ready:doc.readyState==='complete' && (isNewTab ? !!root?.childElementCount : text.length>30),
                          rootChildren:root?.childElementCount ?? null,
                          assets:Array.from(doc.querySelectorAll('[src],[imagesrc]')).filter(e=>e.getBoundingClientRect().width>0).map(e=>e.getAttribute('src')||e.getAttribute('imagesrc')).slice(0,30),
                          globals:{NewtabRenderUtils:typeof window.wrappedJSObject?.NewtabRenderUtils,React:typeof window.wrappedJSObject?.React}};
                    """) or {}
                    if state.get("uri") == page and state.get("ready") and time.monotonic() >= earliest_capture:
                        break
                    time.sleep(.25)
                if page in ("about:home", "about:newtab"):
                    state["renderer"] = client.execute_script("const w=window.wrappedJSObject;return {remote:w.__REMOTE_RENDERER__??null,cached:w.__FROM_STARTUP_CACHE__??null,startupState:!!w.__STARTUP_STATE__,props:!!w.__APP_PROPS__,utils:Object.keys(w.NewtabRenderUtils||{}),send:typeof w.RPMSendAsyncMessage,listen:typeof w.RPMAddMessageListener,visibility:document.visibilityState,reactRoot:!!document.querySelector('#root')?._reactRootContainer};")
                    client.set_context("chrome")
                    state["parent"] = client.execute_script("const {AboutNewTab}=ChromeUtils.importESModule('resource:///modules/AboutNewTab.sys.mjs');const {AboutNewTabParent}=ChromeUtils.importESModule('resource:///actors/AboutNewTabParent.sys.mjs');const s=AboutNewTab.activityStream?.store?.getState();return {initialized:AboutNewTab.initialized,hasStream:!!AboutNewTab.activityStream,streamInitialized:AboutNewTab.activityStream?.initialized??null,app:s?.App??null,loadedTabs:AboutNewTabParent.loadedTabs?.size??null};")
                    client.set_context("content")
                text = state.pop("text", "")
                state["requestedPage"] = page
                state["textSample"] = text[:1600]
                state["firefoxLines"] = [line for line in text.splitlines() if "firefox" in line.lower()][:15]
                if page not in TECHNICAL and (not state.get("ready") or state["firefoxLines"]):
                    report["failures"].append(page)
                report["pages"].append(state)
                filename = page.replace(":", "-").replace("#", "-") + ".png"
                with (output / filename).open("wb") as screenshot:
                    client.save_screenshot(screenshot)
            client.set_context("chrome")
            report["console"] = client.execute_script("return Services.console.getMessageArray().map(m=>m.message).filter(s=>/Kadasta bootstrap|error|newtab|activity-stream/i.test(s)).slice(-20);")
            report["aboutCommandAvailable"] = client.execute_script("return typeof window.openAboutDialog==='function';")
            if report["aboutCommandAvailable"]:
                client.execute_script("window.openAboutDialog();")
                time.sleep(1)
                report["aboutDialog"] = client.execute_script("const w=Services.wm.getMostRecentWindow('Browser:About');if(!w)return null;const d=w.document,tw=d.createTreeWalker(d.documentElement,NodeFilter.SHOW_TEXT),texts=[];let n;while(n=tw.nextNode()){const p=n.parentElement;if(!p||w.getComputedStyle(p).visibility!=='visible')continue;const r=d.createRange();r.selectNodeContents(n);if(r.getBoundingClientRect().width>0)texts.push(n.textContent.trim());}return {title:d.title,text:texts.filter(Boolean).join(' '),labels:Array.from(d.querySelectorAll('[value],[label]')).filter(e=>e.getBoundingClientRect().width>0).map(e=>e.getAttribute('value')||e.getAttribute('label'))};")
                dialog = report["aboutDialog"]
                if not dialog or "Firefox" in json.dumps(dialog):
                    report["failures"].append("about-dialog-product-label")
                main_handle = client.current_chrome_window_handle
                for handle in client.chrome_window_handles:
                    if handle == main_handle:
                        continue
                    client.switch_to_window(handle)
                    with (output / "about-dialog.png").open("wb") as screenshot:
                        client.save_screenshot(screenshot)
                    client.switch_to_window(main_handle)
                    break
                client.execute_script("Services.wm.getMostRecentWindow('Browser:About')?.close();")
            else:
                report["failures"].append("about-dialog-command")
        finally:
            if client and report["profileOwnershipVerified"]:
                try: client.quit()
                except Exception: pass
            try: process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                spec=importlib.util.spec_from_file_location('owned_helpers',ROOT/'tests/stage0/smoke_windows.py')
                helpers=importlib.util.module_from_spec(spec);spec.loader.exec_module(helpers)
                if actual_pid: helpers.terminate_owned(actual_pid,binary)
                helpers.terminate_owned(process.pid,binary)
                process.wait(timeout=10)
    report["passed"] = not report["failures"]
    (output / "report.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    return report


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--binary",type=Path,required=True)
    parser.add_argument("--output",type=Path,default=ROOT/'artifacts/branding/product-ui')
    parser.add_argument("--app-ini",type=Path)
    args=parser.parse_args()
    report=run_ui_smoke(args.binary,args.output,app_ini=args.app_ini)
    print(json.dumps({"passed":report["passed"],"failures":report["failures"],"report":str(args.output/'report.json')},indent=2))
    raise SystemExit(0 if report["passed"] else 1)


if __name__=='__main__': main()
