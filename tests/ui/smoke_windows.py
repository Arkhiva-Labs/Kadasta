"""Owned native chrome QA for the compact Kadasta tabs and Rooms overview.

This fixture is intentionally separate from the Rooms state smoke test.  It
uses a marked profile, local data URLs only, and the real chrome controllers;
it never attaches to a user's browser.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import traceback
import uuid

ROOT = Path(__file__).resolve().parents[2]


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


rooms = load("ui_rooms_fixture", ROOT / "tests/rooms/smoke_windows.py")


def chrome(client, script: str, args=None):
    return client.execute_script(script, script_args=args or [])


def wait_for(predicate, timeout: float = 20.0, interval: float = 0.15):
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(interval)
    raise TimeoutError("ChromeShell QA deadline expired")


def attach_controllers(client):
    return chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const roomMod = ChromeUtils.importESModule('resource://kadasta/Rooms.sys.mjs');
      const shellMod = ChromeUtils.importESModule('resource://kadasta/ChromeShell.sys.mjs');
      return Promise.resolve(roomMod.attachRooms(w)).then(() =>
        Promise.resolve(shellMod.attachChromeShell(w)).then(() => ({
          rooms: !!roomMod.getRooms(w), shell: !!shellMod.getChromeShell(w)
        })));
    """)


def room_call(client, method: str, args=None):
    return chrome(client, f"""
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const mod = ChromeUtils.importESModule('resource://kadasta/Rooms.sys.mjs');
      const controller = mod.getRooms(w);
      return Promise.resolve(controller[{json.dumps(method)}](...arguments[0]));
    """, [args or []])


def shell_call(client, method: str):
    return chrome(client, f"""
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const mod = ChromeUtils.importESModule('resource://kadasta/ChromeShell.sys.mjs');
      const controller = mod.getChromeShell(w);
      if (!controller) throw new Error('ChromeShell controller unavailable');
      return Promise.resolve(controller[{json.dumps(method)}]());
    """)


def shell_snapshot(client):
    return chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const mod = ChromeUtils.importESModule('resource://kadasta/ChromeShell.sys.mjs');
      return mod.getChromeShell(w)?.snapshot();
    """)


def open_local_tab(client, marker: str):
    result = chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const principal = Services.scriptSecurityManager.getSystemPrincipal();
      const html = `<!doctype html><title>${arguments[0]}</title><style>
        :root{color-scheme:dark}body{margin:0;min-height:100vh;display:grid;place-items:center;
        background:#111a1c;color:#d9f5f1;font:600 28px system-ui,sans-serif}
        main{padding:48px 64px;border:1px solid #2a7774;border-radius:18px;background:#162629;
        box-shadow:0 20px 60px #0008}small{display:block;margin-top:12px;color:#71d2c8;font-size:14px}
      </style><main>${arguments[0]}<small>Kadasta local fixture</small></main>`;
      const url = `data:text/html;charset=utf-8,${encodeURIComponent(html)}`;
      const tab = w.gBrowser.addTab(url, {triggeringPrincipal: principal});
      w.gBrowser.selectedTab = tab;
      return url;
    """, [marker])
    rooms.wait_fixture_loaded(client, result)
    return result


def resize(client, width: int, height: int):
    chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      w.resizeTo(arguments[0], arguments[1]);
      return {outerWidth: w.outerWidth, outerHeight: w.outerHeight};
    """, [width, height])
    return wait_for(lambda: chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      return {outerWidth: w.outerWidth, outerHeight: w.outerHeight,
              innerWidth: w.innerWidth, innerHeight: w.innerHeight};
    """))


def screenshot(client, output: Path, name: str, evidence: dict):
    path = output / f"{name}.png"
    with path.open("wb") as handle:
        client.save_screenshot(handle)
    evidence["screenshots"].append(path.name)


def assert_layout(client, expected_rooms: int):
    value = chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const d = w.document;
      const overview = d.getElementById('kadasta-overview');
      const grid = d.getElementById('kadasta-overview-grid');
      const toolbar = d.getElementById('TabsToolbar');
      const cards = [...(grid?.querySelectorAll('[data-room-id]') || [])];
      const visible = overview && w.getComputedStyle(overview).display !== 'none' &&
        w.getComputedStyle(overview).visibility !== 'hidden';
      return {
        visible, cardCount: cards.length, roomIds: cards.map(c => c.dataset.roomId),
        overviewWidth: overview?.getBoundingClientRect().width ?? 0,
        overviewHeight: overview?.getBoundingClientRect().height ?? 0,
        gridScrollWidth: grid?.scrollWidth ?? 0, gridClientWidth: grid?.clientWidth ?? 0,
        gridScrollHeight: grid?.scrollHeight ?? 0, gridClientHeight: grid?.clientHeight ?? 0,
        addCard: !!d.getElementById('kadasta-overview-new'),
        bodyScrollWidth: d.documentElement.scrollWidth, bodyClientWidth: d.documentElement.clientWidth,
        toolbarScrollWidth: toolbar?.scrollWidth ?? 0, toolbarClientWidth: toolbar?.clientWidth ?? 0,
        toolbarClip: toolbar ? w.getComputedStyle(toolbar).overflowX : null,
        focusId: d.activeElement?.id || null
      };
    """)
    if not value["visible"]:
        raise AssertionError("Rooms overview is not visible")
    if value["cardCount"] != expected_rooms:
        raise AssertionError(f"overview card count {value['cardCount']} != room count {expected_rooms}")
    if not value["addCard"]:
        raise AssertionError("overview add-room card is missing")
    if value["gridScrollWidth"] > value["gridClientWidth"] + 2:
        raise AssertionError(f"overview grid horizontal overflow: {value}")
    if value["gridScrollHeight"] > value["gridClientHeight"] + 2:
        raise AssertionError(f"overview grid vertical clipping: {value}")
    if value["bodyScrollWidth"] > value["bodyClientWidth"] + 2:
        raise AssertionError(f"window horizontal overflow: {value}")
    if value["toolbarScrollWidth"] > value["toolbarClientWidth"] + 2:
        raise AssertionError(f"tab strip horizontal overflow: {value}")
    return value


def wait_preview_canvases(client, minimum: int = 2):
    latest = {}
    def ready():
        nonlocal latest
        latest = chrome(client, """
          const w = Services.wm.getMostRecentWindow('navigator:browser');
          const canvases = [...w.document.querySelectorAll('#kadasta-overview-grid canvas')];
          const samples = canvases.map(canvas => {
            const ctx = canvas.getContext('2d');
            if (!ctx || !canvas.width || !canvas.height) return 0;
            const data = ctx.getImageData(0, 0, 1, 1).data;
            return data[0] + data[1] + data[2] + data[3];
          });
          return {count: canvases.length, samples};
        """)
        return latest
    def check():
        value = ready()
        return value if value["count"] >= minimum and any(value["samples"]) else None
    try:
        return wait_for(check, timeout=3.0)
    except TimeoutError as error:
        raise AssertionError(f"preview canvases did not become ready: {latest}") from error


def click_id(client, element_id: str):
    return chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const node = w.document.getElementById(arguments[0]);
      if (!node) throw new Error(`Missing chrome element ${arguments[0]}`);
      if (typeof node.doCommand === 'function') node.doCommand();
      else node.click();
      return true;
    """, [element_id])


def open_via_grid_button(client):
    return chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const button = w.document.getElementById('kadasta-room-overview-button');
      if (!button) throw new Error('Missing Rooms overview grid button');
      button.focus();
      button.doCommand();
      return button.id;
    """)


def click_room_card(client, room_id: str):
    return chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const node = w.document.querySelector(`[data-room-id="${CSS.escape(arguments[0])}"]`);
      if (!node) throw new Error(`Missing Rooms overview card ${arguments[0]}`);
      node.click();
      return true;
    """, [room_id])


def scenario(binary: Path, output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    profile = ROOT / "work/ui-tests" / str(uuid.uuid4())
    profile.mkdir(parents=True, exist_ok=True)
    port = rooms.free_port()
    process = rooms.start_host(binary, binary.parent / "browser/application.ini", profile, port)
    client = None
    pid = None
    evidence = {"profile": str(profile), "viewports": [], "screenshots": [], "errors": []}
    try:
        client = rooms.connect(profile, port)
        pid = client.session_capabilities["moz:processID"]
        rooms.wait_for(lambda: chrome(client, "return !!Services.wm.getMostRecentWindow('navigator:browser')"))
        attached = attach_controllers(client)
        if not attached["rooms"] or not attached["shell"]:
            raise AssertionError(f"controller attach failed: {attached}")
        screenshot(client, output, "ui-normal", evidence)
        alpha = room_call(client, "createRoom", ["Alpha"])
        beta = room_call(client, "createRoom", ["Beta"])
        room_call(client, "switchRoom", [alpha["id"]])
        open_local_tab(client, "ROOM_ALPHA_UI")
        room_call(client, "switchRoom", [beta["id"]])
        beta_url = open_local_tab(client, "ROOM_BETA_UI")
        room_call(client, "switchRoom", [alpha["id"]])
        room_state = room_call(client, "snapshot")
        room_ids = [room["id"] for room in room_state["rooms"]]
        for width, height in ((1440, 900), (1280, 800), (1000, 760)):
            size = resize(client, width, height)
            open_via_grid_button(client)
            overview = wait_for(lambda: shell_snapshot(client) if shell_snapshot(client)["overviewOpen"] else None)
            layout = assert_layout(client, len(room_ids))
            previews = wait_preview_canvases(client, minimum=2)
            layout["previews"] = previews
            evidence["viewports"].append({"requested": [width, height], "actual": size, "overview": overview, "layout": layout})
            screenshot(client, output, f"overview-{width}x{height}", evidence)
            # Clicking a real room card selects its existing room and page.
            click_room_card(client, beta["id"])
            selected = wait_for(lambda: room_call(client, "snapshot") if room_call(client, "snapshot")["activeRoomId"] == beta["id"] else None)
            if shell_snapshot(client)["overviewOpen"]:
                raise AssertionError("room card did not close overview")
            if not any(tab["url"] == beta_url and tab["roomId"] == beta["id"] for tab in selected["tabs"]):
                raise AssertionError("overview card did not select Beta's real tab")
            open_via_grid_button(client)
            wait_for(lambda: shell_snapshot(client) if shell_snapshot(client)["overviewOpen"] else None)
            click_id(client, "kadasta-overview-close")
            wait_for(lambda: not shell_snapshot(client)["overviewOpen"])
            focus = chrome(client, "return Services.wm.getMostRecentWindow('navigator:browser').document.activeElement?.id || null;")
            if focus != "kadasta-room-overview-button":
                raise AssertionError(f"overview close did not restore focus: {focus}")
            open_via_grid_button(client)
            wait_for(lambda: shell_snapshot(client) if shell_snapshot(client)["overviewOpen"] else None)
            chrome(client, "document.getElementById('kadasta-overview').focus(); return true;")
            try:
                client.send_keys(["\ue00c"])
            except Exception:
                chrome(client, "document.getElementById('kadasta-overview').dispatchEvent(new KeyboardEvent('keydown',{key:'Escape',bubbles:true}));")
            escaped = wait_for(lambda: shell_snapshot(client) if not shell_snapshot(client)["overviewOpen"] else None)
            if not escaped["overviewOpen"]:
                evidence["viewports"][-1]["escapeClosed"] = True
            else:
                raise AssertionError("Escape did not close Rooms overview")
        # Exercise the overview primary CTA through the real inline form.
        open_via_grid_button(client)
        wait_for(lambda: shell_snapshot(client) if shell_snapshot(client)["overviewOpen"] else None)
        click_id(client, "kadasta-overview-new")
        wait_for(lambda: chrome(client, "return !!document.getElementById('kadasta-overview-new-form')"))
        chrome(client, """
          const input = document.getElementById('kadasta-room-name');
          if (!input || document.activeElement !== input) throw new Error('New room form did not focus name input');
          input.value = 'Added from overview';
          input.dispatchEvent(new Event('input', {bubbles: true}));
          return true;
        """)
        click_id(client, "kadasta-room-create-submit")
        added = wait_for(lambda: room_call(client, "snapshot") if any(
            room["name"] == "Added from overview" for room in room_call(client, "snapshot")["rooms"]
        ) else None)
        if shell_snapshot(client)["overviewOpen"]:
            raise AssertionError("accepting native New room prompt did not close overview")
        if added["activeRoomId"] not in {room["id"] for room in added["rooms"] if room["name"] == "Added from overview"}:
            raise AssertionError("new prompt-created room was not activated")
        evidence["inlineFormCreation"] = True
        screenshot(client, output, "overview-added-room", evidence)

        open_via_grid_button(client)
        wait_for(lambda: shell_snapshot(client) if shell_snapshot(client)["overviewOpen"] else None)
        before_cancel = room_call(client, "snapshot")
        click_id(client, "kadasta-overview-new")
        wait_for(lambda: chrome(client, "return !!document.getElementById('kadasta-overview-new-form')"))
        click_id(client, "kadasta-room-create-cancel")
        after_cancel = room_call(client, "snapshot")
        if len(after_cancel["rooms"]) != len(before_cancel["rooms"]):
            raise AssertionError("cancelling inline New room form changed room count")
        if not shell_snapshot(client)["overviewOpen"]:
            raise AssertionError("cancelling inline New room form closed overview")
        if not chrome(client, "return !!document.getElementById('kadasta-overview-new')"):
            raise AssertionError("cancelling inline New room form did not restore add card")
        evidence["inlineFormCancel"] = True
        screenshot(client, output, "overview-form-cancelled", evidence)
        return evidence
    except Exception as error:
        evidence.update({"passed": False, "error": str(error), "traceback": traceback.format_exc()})
        if client is not None:
            try:
                evidence["shellFailureSnapshot"] = shell_snapshot(client)
            except Exception as snapshot_error:
                evidence["shellFailureSnapshotError"] = str(snapshot_error)
            try:
                evidence["rawCanvasDiagnostics"] = chrome(client, """
                  const w = Services.wm.getMostRecentWindow('navigator:browser');
                  const canvases = [...w.document.querySelectorAll('#kadasta-overview-grid canvas')];
                  return {count: canvases.length, samples: canvases.map(canvas => {
                    const ctx = canvas.getContext('2d');
                    if (!ctx) return {width: canvas.width, height: canvas.height, pixel: null};
                    const p = ctx.getImageData(0, 0, 1, 1).data;
                    return {width: canvas.width, height: canvas.height, pixel: [...p]};
                  })};
                """)
            except Exception as canvas_error:
                evidence["rawCanvasDiagnosticsError"] = str(canvas_error)
            try:
                screenshot(client, output, "overview-failure", evidence)
            except Exception as screenshot_error:
                evidence["failureScreenshotError"] = str(screenshot_error)
        try:
            evidence["console"] = chrome(client, "return Services.console.getMessageArray().map(m => m.message).slice(-30);") if client else []
        except Exception:
            pass
        (output / "report.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        raise
    finally:
        if client is not None:
            rooms.native_quit(client)
        try:
            process.wait(timeout=15)
        except Exception:
            if pid:
                rooms.stage0.terminate_owned(pid, binary)
            if process.poll() is None:
                rooms.stage0.terminate_owned(process.pid, binary)
                process.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/ui/windows-smoke")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    report = {"passed": False, "scope": "Owned native chrome UI; local data URLs only"}
    try:
        runtime = rooms.launcher.verify_runtime()
        binary = (args.binary or rooms.launcher.host_executable(runtime)).resolve()
        report.update(scenario(binary, args.output.resolve()))
        report.update({"passed": True, "binary": str(binary), "runtime": str(runtime)})
    except Exception as error:
        try:
            report.update(json.loads((args.output / "report.json").read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
        report.update({"passed": False, "error": str(error), "traceback": traceback.format_exc()})
        report["passed"] = False
    (args.output / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"passed": report["passed"], "report": str(args.output / "report.json")}, indent=2))
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
