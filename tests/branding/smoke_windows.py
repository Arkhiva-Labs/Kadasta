"""Verify the native Windows icon applied by the Gecko chrome overlay.

This launches one owned normal user session, reads its visible top-level HWND,
and compares WM_GETICON pixel data with the assembled Kadasta ICO. It never
attaches to an existing browser or terminates an unowned process.
"""
from __future__ import annotations

import ctypes
import importlib.util
import json
import platform
import time
import uuid
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


runtime_launcher = load_module("runtime_launcher", ROOT / "tooling/runtime/launch_windows.py")
stage0 = load_module("stage0_helpers", ROOT / "tests/stage0/smoke_windows.py")
user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

enum_callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [enum_callback, wintypes.LPARAM]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.LoadImageW.restype = wintypes.HANDLE
user32.GetIconInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
user32.DestroyIcon.argtypes = [wintypes.HANDLE]
gdi32.GetObjectW.argtypes = [wintypes.HGDIOBJ, ctypes.c_int, ctypes.c_void_p]
gdi32.GetObjectW.restype = ctypes.c_int
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
user32.DrawIconEx.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.HICON, ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.HBRUSH, wintypes.UINT]
gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]

WM_CLOSE = 0x0010
WM_GETICON = 0x007F
ICON_BIG = 1
ICON_SMALL = 0
IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
DIB_RGB_COLORS = 0


class BITMAP(ctypes.Structure):
    _fields_ = [("bmType", ctypes.c_long), ("bmWidth", ctypes.c_long), ("bmHeight", ctypes.c_long),
                ("bmWidthBytes", ctypes.c_long), ("bmPlanes", ctypes.c_ushort), ("bmBitsPixel", ctypes.c_ushort),
                ("bmBits", ctypes.c_void_p)]


class ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD), ("yHotspot", wintypes.DWORD),
                ("hbmMask", wintypes.HBITMAP), ("hbmColor", wintypes.HBITMAP)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


def bitmap_pixels(bitmap):
    info = BITMAP()
    if not gdi32.GetObjectW(bitmap, ctypes.sizeof(info), ctypes.byref(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    width, height = info.bmWidth, abs(info.bmHeight)
    if not width or not height:
        return (width, height, b"")
    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = width
    bmi.bmiHeader.biHeight = -height
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = info.bmBitsPixel or 32
    dc = gdi32.CreateCompatibleDC(None)
    if not dc:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        stride = ((width * bmi.bmiHeader.biBitCount + 31) // 32) * 4
        data = (ctypes.c_ubyte * (stride * height))()
        if not gdi32.GetDIBits(dc, bitmap, 0, height, data, ctypes.byref(bmi), DIB_RGB_COLORS):
            raise ctypes.WinError(ctypes.get_last_error())
        return (width, height, bytes(data))
    finally:
        gdi32.DeleteDC(dc)


def icon_pixels(icon):
    # Render both HICON handles through the same DIB path. GetIconInfo's raw
    # color bitmap can differ in alpha premultiplication even when WM_SETICON
    # displays the same pixels.
    info = ICONINFO()
    if not user32.GetIconInfo(icon, ctypes.byref(info)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        bitmap = BITMAP()
        if not gdi32.GetObjectW(info.hbmColor, ctypes.sizeof(bitmap), ctypes.byref(bitmap)):
            raise ctypes.WinError(ctypes.get_last_error())
        width, height = bitmap.bmWidth, abs(bitmap.bmHeight)
    finally:
        if info.hbmColor:
            gdi32.DeleteObject(info.hbmColor)
        if info.hbmMask:
            gdi32.DeleteObject(info.hbmMask)
    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth, bmi.bmiHeader.biHeight = width, -height
    bmi.bmiHeader.biPlanes, bmi.bmiHeader.biBitCount = 1, 32
    bits = ctypes.c_void_p()
    dc = gdi32.CreateCompatibleDC(None)
    dib = gdi32.CreateDIBSection(dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
    if not dc or not dib:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        ctypes.memset(bits, 0, width * height * 4)
        old = gdi32.SelectObject(dc, dib)
        if not user32.DrawIconEx(dc, 0, 0, icon, width, height, 0, None, 0x0003):
            raise ctypes.WinError(ctypes.get_last_error())
        gdi32.SelectObject(dc, old)
        return width, height, ctypes.string_at(bits, width * height * 4)
    finally:
        gdi32.DeleteObject(dib)
        gdi32.DeleteDC(dc)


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


def wait_for(function, predicate=lambda value: bool(value), timeout=45):
    end = time.monotonic() + timeout
    last = None
    while time.monotonic() < end:
        try:
            last = function()
            if predicate(last):
                return last
        except (OSError, ValueError, KeyError):
            pass
        time.sleep(0.1)
    raise AssertionError(f"deadline; last={last!r}")


def main():
    if platform.system() != "Windows":
        raise RuntimeError("Native Windows only")
    runtime = runtime_launcher.stage0.runtime_directory()
    icon_path = runtime / "browser/chrome/icons/default/kadasta.ico"
    assert icon_path.is_file(), icon_path
    session = ROOT / "work/branding-tests" / f"native-{uuid.uuid4()}"
    process = runtime_launcher.launch(session, user_url="about:blank", worker_url="about:blank", seconds=120)
    hwnd = None
    try:
        status = wait_for(lambda: json.loads((session / "runtime-status.json").read_text()),
                          lambda report: report["state"] == "running" and report["user"]["state"] == "ready")
        user_pid = status["user"]["hostPid"]
        hwnd = wait_for(lambda: visible_windows(user_pid), lambda windows: bool(windows))[0]
        actual_big = user32.SendMessageW(hwnd, WM_GETICON, ICON_BIG, 0)
        actual_small = user32.SendMessageW(hwnd, WM_GETICON, ICON_SMALL, 0)
        assert actual_big and actual_small, {"actualBig": bool(actual_big), "actualSmall": bool(actual_small)}
        actual_big_size = icon_pixels(actual_big)[:2]
        actual_small_size = icon_pixels(actual_small)[:2]
        expected_big = user32.LoadImageW(None, str(icon_path), IMAGE_ICON, *actual_big_size, LR_LOADFROMFILE)
        expected_small = user32.LoadImageW(None, str(icon_path), IMAGE_ICON, *actual_small_size, LR_LOADFROMFILE)
        assert expected_big and expected_small, ctypes.WinError(ctypes.get_last_error())
        try:
            expected_big_pixels = icon_pixels(expected_big)
            expected_small_pixels = icon_pixels(expected_small)
            actual_big_pixels = icon_pixels(actual_big)
            actual_small_pixels = icon_pixels(actual_small)
            large_match = actual_big_pixels == expected_big_pixels
            small_match = actual_small_pixels == expected_small_pixels
            if not (large_match and small_match):
                output = ROOT / "artifacts/branding/windows-smoke.json"
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_text(json.dumps({"passed": False, "platform": platform.platform(),
                    "scope": "Owned normal user browser only; WM_GETICON native pixel comparison.",
                    "runtime": str(runtime), "icon": str(icon_path), "userPid": user_pid, "hwnd": int(hwnd),
                    "actualBigSize": actual_big_pixels[:2], "expectedBigSize": expected_big_pixels[:2],
                    "actualSmallSize": actual_small_pixels[:2], "expectedSmallSize": expected_small_pixels[:2],
                    "largeIconPixelsMatch": large_match, "smallIconPixelsMatch": small_match}, indent=2) + "\n", encoding="utf-8")
                raise AssertionError("native WM_GETICON pixels differ from Kadasta ICO")
        finally:
            user32.DestroyIcon(expected_big)
            user32.DestroyIcon(expected_small)
        manifest = json.loads((runtime / "kadasta/runtime.json").read_text(encoding="utf-8"))
        evidence = {"passed": True, "platform": platform.platform(), "runtimeVersion": manifest["runtimeVersion"],
                    "scope": "Owned normal user browser only; WM_GETICON native pixel comparison; no personal profile or arbitrary navigation.",
                    "runtime": str(runtime), "icon": str(icon_path), "userPid": user_pid, "hwnd": int(hwnd),
                    "largeIconPixelsMatch": True, "smallIconPixelsMatch": True}
        output = ROOT / "artifacts/branding/windows-smoke.json"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"passed": True, "evidence": str(output)}, indent=2), flush=True)
    finally:
        if hwnd:
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        if process.poll() is None:
            process.wait(timeout=40)


if __name__ == "__main__":
    main()
