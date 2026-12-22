"""Rebrand a copy of a Win32 PE executable without touching the source file.

This is intentionally a small Windows-only development tool.  It uses the
resource update APIs instead of a PE parser or a third-party dependency.  The
output is unsigned: UpdateResource rewrites the image and the old Authenticode
certificate table is removed before the file is written.
"""
from __future__ import annotations

import argparse
import ctypes
import json
import shutil
import struct
from pathlib import Path

if ctypes.sizeof(ctypes.c_void_p) != 8:
    raise RuntimeError("windows_resources.py requires a 64-bit Python process")

KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
LOAD_LIBRARY_AS_DATAFILE = 0x00000002
RT_ICON, RT_GROUP_ICON, RT_VERSION = 3, 14, 16

LPVOID = ctypes.c_void_p
LPCWSTR = ctypes.c_wchar_p
WORD = ctypes.c_ushort
DWORD = ctypes.c_ulong
HANDLE = ctypes.c_void_p

KERNEL32.LoadLibraryExW.argtypes = [LPCWSTR, HANDLE, DWORD]
KERNEL32.LoadLibraryExW.restype = HANDLE
KERNEL32.FreeLibrary.argtypes = [HANDLE]
KERNEL32.FindResourceExW.argtypes = [HANDLE, LPCWSTR, LPCWSTR, WORD]
KERNEL32.FindResourceExW.restype = HANDLE
KERNEL32.LoadResource.argtypes = [HANDLE, HANDLE]
KERNEL32.LoadResource.restype = HANDLE
KERNEL32.LockResource.argtypes = [HANDLE]
KERNEL32.LockResource.restype = LPVOID
KERNEL32.SizeofResource.argtypes = [HANDLE, HANDLE]
KERNEL32.SizeofResource.restype = DWORD
ENUMRESNAMEPROC = ctypes.WINFUNCTYPE(ctypes.c_int, HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
ENUMRESLANGPROC = ctypes.WINFUNCTYPE(ctypes.c_int, HANDLE, ctypes.c_void_p, ctypes.c_void_p, WORD)
KERNEL32.EnumResourceNamesW.argtypes = [HANDLE, LPCWSTR, ENUMRESNAMEPROC, ctypes.c_void_p]
KERNEL32.EnumResourceNamesW.restype = ctypes.c_bool
KERNEL32.EnumResourceLanguagesW.argtypes = [HANDLE, LPCWSTR, LPCWSTR, ENUMRESLANGPROC, ctypes.c_void_p]
KERNEL32.EnumResourceLanguagesW.restype = ctypes.c_bool
KERNEL32.BeginUpdateResourceW.argtypes = [LPCWSTR, ctypes.c_bool]
KERNEL32.BeginUpdateResourceW.restype = HANDLE
KERNEL32.UpdateResourceW.argtypes = [HANDLE, LPCWSTR, LPCWSTR, WORD, LPVOID, DWORD]
KERNEL32.UpdateResourceW.restype = ctypes.c_bool
KERNEL32.EndUpdateResourceW.argtypes = [HANDLE, ctypes.c_bool]
KERNEL32.EndUpdateResourceW.restype = ctypes.c_bool


def _id(value: int | str) -> LPCWSTR:
    """Return an integer resource ID or a string resource name."""
    if isinstance(value, int):
        return ctypes.cast(ctypes.c_void_p(value), LPCWSTR)
    return LPCWSTR(value)


def _resource(path: Path, kind: int, name: int | str, lang: int) -> bytes:
    module = KERNEL32.LoadLibraryExW(str(path), None, LOAD_LIBRARY_AS_DATAFILE)
    if not module:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        found = KERNEL32.FindResourceExW(module, _id(kind), _id(name), lang)
        if not found:
            raise ctypes.WinError(ctypes.get_last_error())
        loaded = KERNEL32.LoadResource(module, found)
        pointer = KERNEL32.LockResource(loaded)
        size = KERNEL32.SizeofResource(module, found)
        if not pointer or not size:
            raise RuntimeError("empty Win32 resource")
        return ctypes.string_at(pointer, size)
    finally:
        KERNEL32.FreeLibrary(module)


def _resource_id(pointer: LPCWSTR) -> int | str:
    value = ctypes.cast(pointer, ctypes.c_void_p).value or 0
    return value if value <= 0xFFFF else ctypes.wstring_at(pointer)


def _group_resources(path: Path) -> list[tuple[int | str, int, bytes]]:
    """Enumerate every RT_GROUP_ICON name and language in a PE."""
    module = KERNEL32.LoadLibraryExW(str(path), None, LOAD_LIBRARY_AS_DATAFILE)
    if not module:
        raise ctypes.WinError(ctypes.get_last_error())
    found: list[tuple[int | str, int]] = []
    try:
        names: list[int | str] = []

        @ENUMRESNAMEPROC
        def on_name(_module, _type, name, _param):
            names.append(_resource_id(name))
            return True

        if not KERNEL32.EnumResourceNamesW(module, _id(RT_GROUP_ICON), on_name, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        for name in names:
            @ENUMRESLANGPROC
            def on_lang(_module, _type, lang_name, language):
                found.append((name, language))
                return True

            if not KERNEL32.EnumResourceLanguagesW(module, _id(RT_GROUP_ICON), _id(name), on_lang, 0):
                raise ctypes.WinError(ctypes.get_last_error())
    finally:
        KERNEL32.FreeLibrary(module)
    return [(name, language, _resource(path, RT_GROUP_ICON, name, language)) for name, language in found]


def _ico_images(path: Path) -> list[bytes]:
    data = path.read_bytes()
    if len(data) < 6 or struct.unpack_from("<HHH", data)[:2] != (0, 1):
        raise ValueError(f"not an ICO file: {path}")
    count = struct.unpack_from("<H", data, 4)[0]
    images = []
    for index in range(count):
        offset = 6 + index * 16
        if offset + 16 > len(data):
            raise ValueError("truncated ICO directory")
        _, _, _, _, _, _, size, start = struct.unpack_from("<BBBBHHII", data, offset)
        if not size or start + size > len(data):
            raise ValueError("invalid ICO image range")
        images.append(data[start:start + size])
    return images


def _group_icon(images: list[bytes]) -> bytes:
    # A group icon directory stores the ICO directory entries, except that
    # dwImageOffset is replaced by the RT_ICON resource ID.
    entries = []
    for index, image in enumerate(images, 1):
        if image[:8] == b"\x89PNG\r\n\x1a\n":
            width, height = struct.unpack_from(">II", image, 16)
            width = width if width < 256 else 0
            height = height if height < 256 else 0
            planes, bits = 1, 32
        else:
            width = height = 0
            if len(image) >= 16:
                width, height, planes, bits = struct.unpack_from("<iiHH", image, 4)
                height //= 2
            width = width if width < 256 else 0
            height = height if height < 256 else 0
        entries.append(struct.pack("<BBBBHHIH", width, height, 0, 0, planes, bits, len(image), index))
    return struct.pack("<HHH", 0, 1, len(entries)) + b"".join(entries)


def _group_icon_ids(group: bytes) -> list[int]:
    if len(group) < 6:
        raise ValueError("truncated group icon resource")
    count = struct.unpack_from("<H", group, 4)[0]
    if len(group) < 6 + count * 14:
        raise ValueError("truncated group icon entries")
    return [struct.unpack_from("<H", group, 6 + index * 14 + 12)[0] for index in range(count)]


def _update(handle: HANDLE, kind: int, name: int | str, lang: int, data: bytes) -> None:
    buffer = ctypes.create_string_buffer(data)
    if not KERNEL32.UpdateResourceW(handle, _id(kind), _id(name), lang, buffer, len(data)):
        raise ctypes.WinError(ctypes.get_last_error())


def _version_blob(product: str, file_name: str, version: bytes) -> bytes:
    """Patch existing UTF-16 values in-place, preserving the signed layout."""
    replacements = {
        "Mozilla Corporation": "Kadasta",
        # Remove the obsolete Firefox trademark field while leaving the
        # copyright/license attribution untouched.
        "Firefox is a Trademark of The Mozilla Foundation.": "",
        "Firefox": product,
        "firefox.exe": file_name,
        # Restore the source copyright wording after the product-name pass.
        "©Kadasta and Mozilla Developers; available under the MPL 2 license.":
            "©Firefox and Mozilla Developers; available under the MPL 2 license.",
    }
    result = bytearray(version)
    for old, new in replacements.items():
        needle = old.encode("utf-16le") + b"\0\0"
        replacement = new.encode("utf-16le") + b"\0\0"
        if len(replacement) > len(needle):
            raise ValueError(f"replacement is longer than existing VERSIONINFO slot: {old}")
        replacement += b"\0" * (len(needle) - len(replacement))
        offset = 0
        found = False
        while True:
            offset = version.find(needle, offset)
            if offset < 0:
                break
            result[offset:offset + len(needle)] = replacement
            offset += len(needle)
            found = True
        if not found:
            # A source may already carry part of the Kadasta metadata (for
            # example when a second reproducible pass is requested).
            continue
    return bytes(result)


def rebrand_executable(source: Path, destination: Path, icon: Path, product: str = "Kadasta") -> dict:
    """Copy *source* to *destination* and replace its icon/version resources."""
    if source.resolve() == destination.resolve():
        raise ValueError("destination must be a separate copy")
    shutil.copy2(source, destination)
    images = _ico_images(icon)
    original_version = _resource(source, RT_VERSION, 1, 0x0409)
    groups = _group_resources(source)
    if not groups:
        raise ValueError("source has no RT_GROUP_ICON resources")
    replacement_group = _group_icon(images)
    handle = KERNEL32.BeginUpdateResourceW(str(destination), False)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        languages = sorted({language for _name, language, _data in groups})
        for language in languages:
            for index, image in enumerate(images, 1):
                _update(handle, RT_ICON, index, language, image)
        for name, language, _data in groups:
            _update(handle, RT_GROUP_ICON, name, language, replacement_group)
        # Deliberately use a stable product filename in VERSIONINFO. The host
        # executable may be named kadasta-host.exe while provenance metadata
        # remains independent of the physical launcher filename.
        _update(handle, RT_VERSION, 1, 0x0409, _version_blob(product, "kadasta.exe", original_version))
        if not KERNEL32.EndUpdateResourceW(handle, False):
            raise ctypes.WinError(ctypes.get_last_error())
    except Exception:
        KERNEL32.EndUpdateResourceW(handle, True)
        raise
    return verify_executable(destination, icon, expected_groups=len(groups), expected_group=replacement_group)


def brand_launcher(source: Path, destination: Path, icon: Path, product_executable: Path) -> dict:
    """Add Kadasta resources to the native Rust launcher using this build's metadata."""
    if source.resolve() == destination.resolve():
        raise ValueError("destination must be a separate copy")
    shutil.copy2(source, destination)
    images = _ico_images(icon)
    group = _group_icon(images)
    version = _resource(product_executable, RT_VERSION, 1, 0x0409)
    handle = KERNEL32.BeginUpdateResourceW(str(destination), False)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        for index, image in enumerate(images, 1):
            _update(handle, RT_ICON, index, 0x0409, image)
        _update(handle, RT_GROUP_ICON, 1, 0x0409, group)
        _update(handle, RT_VERSION, 1, 0x0409, version)
        if not KERNEL32.EndUpdateResourceW(handle, False):
            raise ctypes.WinError(ctypes.get_last_error())
    except Exception:
        KERNEL32.EndUpdateResourceW(handle, True)
        raise
    return verify_executable(destination, icon, expected_groups=1, expected_group=group)


def verify_executable(path: Path, icon: Path | None = None, expected_groups: int | None = None,
                      expected_group: bytes | None = None) -> dict:
    version = _resource(path, RT_VERSION, 1, 0x0409)
    proof = {"path": str(path), "size": path.stat().st_size,
             "versionContainsKadasta": b"K\x00a\x00d\x00a\x00s\x00t\x00a\x00" in version,
             "versionContainsFirefox": b"F\x00i\x00r\x00e\x00f\x00o\x00x" in version}
    if icon:
        proof["iconImageCount"] = len(_ico_images(icon))
    if expected_groups is not None:
        groups = _group_resources(path)
        proof["groupIconCount"] = len(groups)
        proof["groupIconPayloadsMatch"] = bool(groups) and all(data == expected_group for _name, _lang, data in groups)
        if len(groups) != expected_groups or not proof["groupIconPayloadsMatch"]:
            raise AssertionError(proof)
    if not proof["versionContainsKadasta"]:
        raise AssertionError(proof)
    return proof


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--icon", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(rebrand_executable(args.source, args.destination, args.icon), indent=2))


if __name__ == "__main__":
    main()
