"""Owned native Marionette smoke test for Kadasta Rooms.

This deliberately exercises the real browser window and the Rooms controller,
while keeping all tabs and profile data inside a marked test profile.  It is a
development-only fixture; it never attaches to an existing browser.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import time
import uuid
import traceback

ROOT = Path(__file__).resolve().parents[2]


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


stage0 = load("rooms_stage0", ROOT / "tests/stage0/smoke_windows.py")
launcher = load("rooms_launcher", ROOT / "tooling/stage0/launch_windows.py")


def wait_for(predicate, timeout: float = 30.0, interval: float = 0.2):
    deadline = time.monotonic() + timeout
    latest = None
    while time.monotonic() < deadline:
        latest = predicate()
        if latest:
            return latest
        time.sleep(interval)
    raise TimeoutError(f"Rooms browser deadline expired; last={latest!r}")


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def start_host(binary: Path, app_ini: Path, profile: Path, port: int, *, restore: bool = False):
    profile.mkdir(parents=True, exist_ok=True)
    if not (profile / "kadasta-profile.json").exists():
        (profile / "kadasta-profile.json").write_text(
            json.dumps({"stage": 0, "scenario": "normal", "instanceId": str(uuid.uuid4())}),
            encoding="utf-8",
        )
    prefs = {
        "marionette.port": port,
        "remote.prefs.recommended": False,
        "browser.shell.checkDefaultBrowser": False,
        "browser.aboutwelcome.enabled": False,
        "browser.startup.homepage_override.mstone": "ignore",
        "browser.startup.page": 3,
        "browser.sessionstore.resume_from_crash": False,
        "browser.tabs.warnOnClose": False,
        "datareporting.policy.dataSubmissionEnabled": False,
        "toolkit.telemetry.enabled": False,
    }
    (profile / "user.js").write_text(
        "".join(f"user_pref({json.dumps(k)}, {json.dumps(v)});\n" for k, v in prefs.items()),
        encoding="utf-8",
    )
    args = [str(binary), "-app", str(app_ini), "-no-remote", "--marionette",
            "--remote-allow-system-access", "-profile", str(profile)]
    # A fresh profile needs an initial window.  On subsequent launches, omit
    # -new-window so native SessionStore owns restoration.
    if not restore:
        args += ["-new-window", "about:blank"]
    stdout = (profile / ("rooms-restore.stdout.log" if restore else "rooms.stdout.log")).open("wb")
    stderr = (profile / ("rooms-restore.stderr.log" if restore else "rooms.stderr.log")).open("wb")
    process = subprocess.Popen(args, stdout=stdout, stderr=stderr, creationflags=subprocess.CREATE_NO_WINDOW)
    stdout.close()
    stderr.close()
    return process


def connect(profile: Path, port: int, timeout: float = 40.0):
    from marionette_driver.marionette import Marionette

    client = Marionette(host="127.0.0.1", port=port, socket_timeout=5)
    deadline = time.monotonic() + timeout
    while True:
        try:
            client.start_session(capabilities={"pageLoadStrategy": "none"})
            break
        except Exception:
            if time.monotonic() >= deadline:
                raise TimeoutError("Owned Rooms Marionette session did not start")
            time.sleep(0.2)
    client.socket_timeout = timeout
    # marionette-driver keeps the socket timeout on its transport object;
    # retain the public assignment for older releases but update the transport
    # when available (long native startup/restore can exceed five seconds).
    if hasattr(client, "client") and hasattr(client.client, "socket_timeout"):
        client.client.socket_timeout = timeout
    actual = Path(client.session_capabilities["moz:profile"]).resolve()
    if os.path.normcase(str(actual)) != os.path.normcase(str(profile.resolve())):
        raise RuntimeError(f"Refusing foreign profile: {actual}")
    client.set_context("chrome")
    return client


def chrome(client, script: str, args=None):
    return client.execute_script(script, script_args=args or [])


ATTACH = """
  const w = Services.wm.getMostRecentWindow('navigator:browser');
  const mod = ChromeUtils.importESModule('resource://kadasta/Rooms.sys.mjs');
  return Promise.resolve(mod.attachRooms(w)).then(() => {
    const controller = mod.getRooms(w);
    if (!controller) throw new Error('Rooms controller unavailable');
    return controller.snapshot();
  });
"""


def snapshot(client):
    return chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const mod = ChromeUtils.importESModule('resource://kadasta/Rooms.sys.mjs');
      const c = mod.getRooms(w);
      return c && c.snapshot();
    """)


def controller(client, method: str, args=None):
    return chrome(client, f"""
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const mod = ChromeUtils.importESModule('resource://kadasta/Rooms.sys.mjs');
      const c = mod.getRooms(w);
      if (!c) throw new Error('Rooms controller unavailable');
      return Promise.resolve(c[{json.dumps(method)}](...arguments[0]));
    """, [args or []])


def popup_command(client, element_id: str):
    # Popupshowing rebuilds the actual native menu; command dispatch then uses
    # the same handlers as a user menu activation.
    return chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const popup = w.document.getElementById('kadasta-rooms-popup');
      popup?.dispatchEvent(new w.Event('popupshowing', {bubbles: false}));
      const node = w.document.getElementById(arguments[0]);
      if (!node) throw new Error(`Missing Rooms command ${arguments[0]}`);
      node.doCommand();
      return true;
    """, [element_id])


def open_rooms_popup(client):
    return chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const button = w.document.getElementById('kadasta-rooms');
      const popup = w.document.getElementById('kadasta-rooms-popup');
      if (!button || !popup) throw new Error('Rooms toolbar popup unavailable');
      popup.openPopup(button, 'after_startup', 0, 0, false, false);
      return true;
    """)


def close_rooms_popup(client):
    return chrome(client, """
      Services.wm.getMostRecentWindow('navigator:browser').document
        .getElementById('kadasta-rooms-popup')?.hidePopup();
      return true;
    """)


def add_fixture_tab(client, marker: str):
    return chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const principal = Services.scriptSecurityManager.getSystemPrincipal();
      const marker = arguments[0];
      const url = `data:text/html,<title>${marker}</title><body>${marker}</body>`;
      const tab = w.gBrowser.addTab(url, {triggeringPrincipal: principal});
      w.gBrowser.selectedTab = tab;
      // Do not dereference contentDocument here: remote/Fission browsers can
      // legitimately expose null from chrome context.  Python polls the
      // parent-side URI/progress state below instead.
      return {url, id: tab.linkedBrowser.outerWindowID};
    """, [marker])


def wait_fixture_loaded(client, url: str):
    def ready():
        return chrome(client, """
          const w = Services.wm.getMostRecentWindow('navigator:browser');
          const tab = [...w.gBrowser.tabs].find(t => t.linkedBrowser?.currentURI?.spec === arguments[0]);
          if (!tab) return null;
          return {url: tab.linkedBrowser.currentURI.spec,
                  loading: !!tab.linkedBrowser.webProgress?.isLoadingDocument,
                  id: tab.linkedBrowser.outerWindowID};
        """, [url])
    def check():
        value = ready()
        return value if value and not value["loading"] else None
    value = wait_for(check)
    return value


def assert_visibility(snap):
    active = snap["activeRoomId"]
    selected = [tab for tab in snap["tabs"] if tab["selected"]]
    if len(selected) != 1 or (not selected[0]["pinned"] and selected[0]["roomId"] != active):
        raise AssertionError(f"selected tab does not belong to active room: {snap}")
    for tab in snap["tabs"]:
        if tab["pinned"] and tab["hidden"]:
            raise AssertionError("pinned tab was hidden")
        if not tab["pinned"] and tab["roomId"] != active and not tab["hidden"]:
            raise AssertionError(f"inactive room tab remained visible: {snap}")


def move_selected_tab(client, room_id: str):
    return chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const mod = ChromeUtils.importESModule('resource://kadasta/Rooms.sys.mjs');
      const c = mod.getRooms(w);
      const tab = w.gBrowser.selectedTab;
      if (!tab) throw new Error('No selected tab');
      return Promise.resolve(c.moveTab(tab, arguments[0]));
    """, [room_id])


def open_normal_tab(client, marker: str):
    return chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const principal = Services.scriptSecurityManager.getSystemPrincipal();
      const url = `data:text/html,<title>${arguments[0]}</title><body>${arguments[0]}</body>`;
      const tab = w.gBrowser.addTab(url, {triggeringPrincipal: principal});
      w.gBrowser.selectedTab = tab;
      return {url, id: tab.linkedBrowser.outerWindowID};
    """, [marker])


def close_selected_tab(client):
    return chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const tab = w.gBrowser.selectedTab;
      if (!tab || tab.pinned) throw new Error('Cannot close selected tab');
      w.gBrowser.removeTab(tab);
      return true;
    """)


def restore_chrome_window(client, preferred, timeout: float = 8.0):
    """Re-select the owned chrome browsing context after a tab is removed."""
    deadline = time.monotonic() + timeout
    last = []
    while time.monotonic() < deadline:
        try:
            last = list(client.chrome_window_handles)
            if preferred in last:
                client.switch_to_window(preferred)
                return {"preferred": preferred, "handles": last}
            if last:
                client.switch_to_window(last[0])
                return {"preferred": preferred, "handles": last, "fallback": last[0]}
        except Exception:
            pass
        time.sleep(0.2)
    raise AssertionError(f"Owned browser chrome window disappeared after tab close; handles={last!r}")


def close_other_room_tabs(client, room_id: str, keep_url: str):
    return chrome(client, """
      const w = Services.wm.getMostRecentWindow('navigator:browser');
      const {SessionStore} = ChromeUtils.importESModule('resource:///modules/sessionstore/SessionStore.sys.mjs');
      const tabs = [...w.gBrowser.tabs].filter(tab =>
        !tab.pinned && tab.linkedBrowser.currentURI.spec !== arguments[1] &&
        SessionStore.getCustomTabValue(tab, 'kadasta.roomId') === arguments[0]);
      for (const tab of tabs) w.gBrowser.removeTab(tab);
      return tabs.length;
    """, [room_id, keep_url])


def native_quit(client):
    """Request an owned Gecko shutdown; Marionette.quit() rejects Popen hosts."""
    if client is None:
        return
    try:
        chrome(client, """
          const quit = () => Services.startup.quit(Ci.nsIAppStartup.eAttemptQuit);
          Services.tm.dispatchToMainThread({run: quit});
          return true;
        """)
    except Exception:
        # The browser can close before Marionette receives the script result.
        pass


def save_screenshot(client, output: Path, name: str):
    with (output / f"{name}.png").open("wb") as handle:
        client.save_screenshot(handle)


def scenario(binary: Path, output: Path) -> dict:

    output.mkdir(parents=True, exist_ok=True)
    profile = ROOT / "work/rooms-tests" / str(uuid.uuid4())
    profile.mkdir(parents=True, exist_ok=True)
    port = free_port()
    app_ini = binary.parent / "browser/application.ini"
    process = start_host(binary, app_ini, profile, port)
    client = None
    evidence = {"profile": str(profile), "screenshots": [], "snapshots": []}
    actual_pid = None
    try:
        client = connect(profile, port)
        actual_pid = client.session_capabilities["moz:processID"]
        chrome_handle = client.current_chrome_window_handle
        evidence["profileOwnershipVerified"] = True
        wait_for(lambda: chrome(client, "return !!Services.wm.getMostRecentWindow('navigator:browser')"))
        chrome(client, ATTACH)
        save_screenshot(client, output, "rooms-initial")
        evidence["screenshots"].append("rooms-initial.png")
        first = controller(client, "createRoom", ["Alpha"])
        second = controller(client, "createRoom", ["Beta"])
        alpha, beta = first["id"], second["id"]
        controller(client, "switchRoom", [alpha])
        alpha_fixture = add_fixture_tab(client, "ROOM_ALPHA")
        wait_fixture_loaded(client, alpha_fixture["url"])
        alpha_initial = snapshot(client)
        assert_visibility(alpha_initial)
        popup_command(client, f"kadasta-room-{beta}")
        beta_fixture = add_fixture_tab(client, "ROOM_BETA")
        wait_fixture_loaded(client, beta_fixture["url"])
        beta_initial = snapshot(client)
        assert_visibility(beta_initial)
        alpha_url = alpha_fixture["url"]
        # Move the actual Alpha marker tab while Beta is active.
        controller(client, "switchRoom", [alpha])
        chrome(client, """
          const w = Services.wm.getMostRecentWindow('navigator:browser');
          const tab = [...w.gBrowser.tabs].find(t => t.linkedBrowser.currentURI.spec === arguments[0]);
          if (!tab) throw new Error('ROOM_ALPHA marker tab missing');
          w.gBrowser.selectedTab = tab;
        """, [alpha_url])
        move_selected_tab(client, beta)
        moved = snapshot(client)
        if not any(tab["url"] == alpha_url and tab["roomId"] == beta for tab in moved["tabs"]):
            raise AssertionError("marker tab did not move to Beta")
        assert_visibility(moved)
        popup_command(client, f"kadasta-room-{alpha}")
        normal_fixture = open_normal_tab(client, "ROOM_NORMAL_TAB")
        wait_fixture_loaded(client, normal_fixture["url"])
        def normal_snapshot():
            value = snapshot(client)
            return value if any(tab["url"].startswith("data:text/html") and tab["roomId"] == alpha for tab in value["tabs"]) else None
        normal = wait_for(normal_snapshot)
        if not any(tab["url"].startswith("data:text/html") and tab["roomId"] == alpha for tab in normal["tabs"]):
            raise AssertionError("Normal tabopen was not assigned to the active room")
        close_other_room_tabs(client, alpha, normal_fixture["url"])
        controller(client, "switchRoom", [alpha])
        close_selected_tab(client)
        handle_state = restore_chrome_window(client, chrome_handle)
        evidence["snapshots"].append({"phase": "after-last-alpha-close-handles", "value": handle_state})
        def stable_snapshot():
            try:
                return snapshot(client)
            except Exception:
                return None
        replacement = wait_for(stable_snapshot)
        if replacement["activeRoomId"] != alpha or not any(
            tab["selected"] and not tab["pinned"] and tab["roomId"] == alpha for tab in replacement["tabs"]
        ):
            raise AssertionError("closing Alpha's last tab did not retain an active Alpha replacement")
        popup_command(client, f"kadasta-room-{beta}")
        controller(client, "renameRoom", [alpha, "Research"])
        controller(client, "switchRoom", [alpha])
        snap = snapshot(client)
        assert_visibility(snap)
        evidence["snapshots"].append({"phase": "created-renamed", "value": snap})
        save_screenshot(client, output, "rooms-created-renamed")
        evidence["screenshots"].append("rooms-created-renamed.png")
        open_rooms_popup(client)
        save_screenshot(client, output, "rooms-menu")
        evidence["screenshots"].append("rooms-menu.png")
        close_rooms_popup(client)
        # Pinning is shared by native gBrowser and must remain visible in both rooms.
        chrome(client, """
          const w = Services.wm.getMostRecentWindow('navigator:browser');
          const tab = w.gBrowser.selectedTab;
          if (!tab.pinned) w.gBrowser.pinTab(tab);
          return tab.pinned;
        """)
        controller(client, "switchRoom", [beta])
        snap = snapshot(client)
        assert_visibility(snap)
        if not any(tab["pinned"] and not tab["hidden"] for tab in snap["tabs"]):
            raise AssertionError("pinned tab was not shared across rooms")
        evidence["snapshots"].append({"phase": "switched-beta-pinned", "value": snap})
        save_screenshot(client, output, "rooms-switched-beta")
        evidence["screenshots"].append("rooms-switched-beta.png")
        beta_before_delete = snapshot(client)
        beta_urls = {tab["url"] for tab in beta_before_delete["tabs"] if tab["roomId"] == beta}
        total_before_delete = len(beta_before_delete["tabs"])
        popup_command(client, f"kadasta-room-{beta}")
        popup_command(client, "kadasta-room-delete")
        snap = snapshot(client)
        assert_visibility(snap)
        if any(room["id"] == beta for room in snap["rooms"]):
            raise AssertionError("deleted room remained")
        if not beta_urls.issubset({tab["url"] for tab in snap["tabs"]}) or len(snap["tabs"]) < total_before_delete:
            raise AssertionError("deleting room lost tabs or reduced tab count")
        evidence["snapshots"].append({"phase": "deleted-beta", "value": snap})
        save_screenshot(client, output, "rooms-deleted")
        evidence["screenshots"].append("rooms-deleted.png")
        controller(client, "save")
        before_restart = snapshot(client)
        before_ids = [room["id"] for room in before_restart["rooms"]]
        before_membership = {(tab["url"], tab["roomId"], tab["pinned"]) for tab in before_restart["tabs"]}
        native_quit(client)
        client = None
        process.wait(timeout=20)
        port = free_port()
        process = start_host(binary, app_ini, profile, port, restore=True)
        client = connect(profile, port)
        actual_pid = client.session_capabilities["moz:processID"]
        chrome_handle = client.current_chrome_window_handle
        chrome(client, ATTACH)
        restored = wait_for(lambda: snapshot(client) if snapshot(client) and snapshot(client)["rooms"] else None)
        assert_visibility(restored)
        if [room["id"] for room in restored["rooms"]] != before_ids:
            raise AssertionError("room IDs did not persist")
        restored_membership = {(tab["url"], tab["roomId"], tab["pinned"]) for tab in restored["tabs"]}
        if not before_membership.issubset(restored_membership):
            raise AssertionError("room URL membership did not persist")
        evidence["snapshots"].append({"phase": "restored", "value": restored})
        save_screenshot(client, output, "rooms-restored")
        evidence["screenshots"].append("rooms-restored.png")
        if not any(room["id"] == alpha and room["name"] == "Research" for room in restored["rooms"]):
            raise AssertionError("Renamed room did not persist")
        if any(room["id"] == beta for room in restored["rooms"]):
            raise AssertionError("Deleted room persisted")
        return evidence
    except Exception as error:
        evidence.update({"passed": False, "error": str(error), "traceback": traceback.format_exc()})
        if client is not None:
            try:
                evidence["console"] = chrome(client, "return Services.console.getMessageArray().map(m => m.message).slice(-30);")
            except Exception:
                pass
        (output / "report.json").write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        raise
    finally:
        if client is not None:
            native_quit(client)
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            try:
                if actual_pid:
                    stage0.terminate_owned(actual_pid, binary)
            except Exception:
                pass
            if process.poll() is None:
                stage0.terminate_owned(process.pid, binary)
                process.wait(timeout=10)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path)
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/rooms/windows-smoke")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    report = {"passed": False, "scope": "Owned native Windows Kadasta Rooms UI; no personal profile or network fixture"}
    try:
        runtime = launcher.verify_runtime()
        binary = (args.binary or launcher.host_executable(runtime)).resolve()
        report.update(scenario(binary, args.output.resolve()))
        report.update({"passed": True, "binary": str(binary), "runtime": str(runtime)})
        # RuntimeHost's attachMode is the native guard preventing Rooms from
        # being attached to the dedicated headless worker role.
        source = (ROOT / "browser/kadasta/modules/KadastaHost.sys.mjs").read_text(encoding="utf-8")
        report["workerRoomsGuardVerified"] = '(config.stage === 0 || config.role === "user")' in source and 'Services.env.get("MOZ_HEADLESS") !== "1"' in source
        if not report["workerRoomsGuardVerified"]:
            raise AssertionError("worker Rooms attach guard is absent")
    except Exception as error:
        prior = args.output / "report.json"
        try:
            report.update(json.loads(prior.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
        report.update({"passed": False, "error": str(error), "traceback": traceback.format_exc()})
    (args.output / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"passed": report["passed"], "report": str(args.output / 'report.json')}, indent=2))
    raise SystemExit(0 if report["passed"] else 1)


if __name__ == "__main__":
    main()
