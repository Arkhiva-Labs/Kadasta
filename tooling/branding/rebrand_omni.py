"""Deterministically rebrand a Firefox omni archive into Kadasta resources."""
from __future__ import annotations

import argparse
import base64
import json
import re
import zipfile
from pathlib import Path

from omni import OmniEntry, read_omni


LEGAL = ("license.html", "aboutLicense", "aboutMozilla", "MPL", "third_party", "LICENSE")
TEXT_EXTS = {".ftl", ".properties", ".dtd", ".html", ".xhtml", ".css"}
BRAND_FILES = {"chrome/en-US/locale/branding/brand.properties", "localization/en-US/branding/brand.ftl"}
ASSET_WORDS = ("firefox", "fox", "wordmark", "about-logo")
BRANDING_ASSETS = {
    "about-logo.png": "kadasta-128.png", "about-logo@2x.png": "kadasta-256.png",
    "about-logo-private.png": "kadasta-128.png", "about-logo-private@2x.png": "kadasta-256.png",
    "about.png": "kadasta-128.png", "icon16.png": "kadasta-16.png", "icon32.png": "kadasta-32.png",
    "icon48.png": "kadasta-48.png", "icon64.png": "kadasta-64.png", "icon128.png": "kadasta-128.png",
    "document.ico": "kadasta.ico",
}
ILLUSTRATION_ASSETS = {
    "chrome/toolkit/skin/classic/global/illustrations/kit-concerned.svg",
    "chrome/toolkit/skin/classic/global/illustrations/kit-happy.svg",
    "chrome/toolkit/skin/classic/global/illustrations/kit-in-circle.svg",
    "chrome/toolkit/content/global/megalist/icons/cpm-fox-illustration.svg",
    "chrome/browser/skin/classic/browser/firefox-view.svg",
    "chrome/browser/skin/classic/browser/sidebar/firefox.svg",
}


def _protected_urls(text: str) -> tuple[str, dict[str, str]]:
    saved: dict[str, str] = {}
    def keep(m: re.Match[str]) -> str:
        key = f"\x00URL{len(saved)}\x00"
        saved[key] = m.group(0)
        return key
    return re.sub(r"https?://[^\s\"'<>)]*", keep, text), saved


def _rebrand_text(name: str, data: bytes) -> tuple[bytes, bool]:
    if Path(name).suffix.lower() not in TEXT_EXTS or any(x.lower() in name.lower() for x in LEGAL):
        return data, False
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return data, False
    protected, urls = _protected_urls(text)
    if name == "localization/en-US/branding/brand.ftl":
        # The upstream trademark statement describes a different product. Its
        # legal notices remain available verbatim in about:license.
        protected = re.sub(r"(?m)^trademarkInfo\s*=.*$", "trademarkInfo = Built with Gecko. Open-source notices are available in about:license.", protected)
    if name == "localization/en-US/browser/aboutDialog.ftl":
        # Do not relabel the upstream foundation's community/donation copy as
        # Kadasta's own organization or fundraising program.
        for key, value in {
            "community-exp": "Kadasta is an experimental browser built with Gecko.",
            "community-2": "Kadasta is an experimental browser built with Gecko.",
            "helpus": "This local development build is unsigned. See Licensing Information for open-source notices.",
            "aboutdialog-channel-description": "Local Kadasta development build; automatic updates are disabled.",
            "update-policy-disabled": "Automatic updates are disabled in this local build.",
        }.items():
            protected = re.sub(rf"(?m)^{re.escape(key)}\s*=.*$", f"{key} = {value}", protected)
    if name == "localization/en-US/toolkit/about/aboutAddons.ftl":
        protected = re.sub(
            r"(?m)^discopane-intro3[ \t]*=[^\n]*(?:\n[ \t]+[^\n]*)*",
            "discopane-intro3 = Extensions and themes let you customize Kadasta. Choose add-ons from publishers you trust, and manage them in Extensions and Themes.",
            protected,
        )
    # Keep Fluent/property/DTD identifiers intact; alter only values and
    # ordinary markup text.  HTML/CSS visible attributes are handled globally.
    if Path(name).suffix.lower() in {".ftl", ".properties", ".dtd"}:
        lines = []
        for line in protected.splitlines(keepends=True):
            stripped = line.lstrip()
            # Fluent/property continuation values are indented; DTD entities
            # carry their value in a quoted attribute rather than after '='.
            if stripped.startswith("#") or stripped.startswith("//"):
                lines.append(line)
                continue
            if "trademark" in line.lower() or "mozilla foundation" in line.lower():
                lines.append(line)
                continue
            if re.match(r"^\s*[-.\w]+\s*=", line):
                head, value = line.split("=", 1)
                value = re.sub(r"Mozilla Firefox|Firefox|Mozilla", "Kadasta", value)
                line = head + "=" + value
            elif Path(name).suffix.lower() == ".dtd":
                line = re.sub(r'("|>)(Firefox|Mozilla Firefox|Mozilla)("|<)', lambda m: m.group(1) + "Kadasta" + m.group(3), line)
            elif line[:1].isspace():
                line = re.sub(r"Mozilla Firefox|Firefox|Mozilla", "Kadasta", line)
            lines.append(line)
        protected = "".join(lines)
    else:
        suffix = Path(name).suffix.lower()
        if suffix in {".html", ".xhtml"}:
            # Keep tag names, ids, classes, data-l10n keys and script bodies
            # stable.  Fluent values provide most chrome labels; this handles
            # literal about-page text without changing JS-facing identifiers.
            chunks: list[str] = []
            cursor = 0
            for match in re.finditer(r"<script\b.*?</script\s*>|<[^>]+>", protected, re.I | re.S):
                chunks.append(re.sub(r"Mozilla Firefox|Firefox|Mozilla", "Kadasta", protected[cursor : match.start()]))
                markup = match.group(0)
                if not markup.lower().startswith("<script"):
                    markup = re.sub(
                        r"(\b(?:alt|title|aria-label|label|placeholder)\s*=\s*)([\"'])(.*?)\2",
                        lambda attr: attr.group(1) + attr.group(2) + re.sub(r"Mozilla Firefox|Firefox|Mozilla", "Kadasta", attr.group(3)) + attr.group(2),
                        markup, flags=re.I | re.S,
                    )
                chunks.append(markup)
                cursor = match.end()
            chunks.append(re.sub(r"Mozilla Firefox|Firefox|Mozilla", "Kadasta", protected[cursor:]))
            protected = "".join(chunks)
        elif suffix == ".css":
            protected = re.sub(
                r"(content\s*:\s*[\"'])(.*?)([\"'])",
                lambda m: m.group(1) + re.sub(r"Mozilla Firefox|Firefox|Mozilla", "Kadasta", m.group(2)) + m.group(3),
                protected,
                flags=re.I | re.S,
            )
    for key, value in urls.items():
        protected = protected.replace(key, value)
    result = protected.encode("utf-8")
    return result, result != data


def _svg_raster_wrapper(png: bytes, size: int = 128) -> bytes:
    encoded = base64.b64encode(png).decode("ascii")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" '
            f'viewBox="0 0 {size} {size}"><image width="{size}" height="{size}" '
            f'href="data:image/png;base64,{encoded}"/></svg>\n').encode()


def _visible_localization_residual(text: str, suffix: str) -> tuple[bool, int]:
    """Return product words remaining in values, excluding keys/comments."""
    values: list[str] = []
    for line in text.splitlines():
        stripped = line.lstrip()
        if not stripped or stripped.startswith(("#", "//")):
            continue
        if "=" in line:
            values.append(line.split("=", 1)[1])
        elif line[:1].isspace():
            values.append(line)
        elif suffix == ".dtd":
            values.append(line)
    visible = re.sub(r"https?://[^\s\"'<>)]*", "", "\n".join(values))
    hits = re.findall(r"(?i)\b(?:firefox|mozilla)\b", visible)
    # These are deliberately retained as true attribution, not product UI.
    retained = sum(len(re.findall(r"(?i)\b(?:firefox|mozilla)\b", line)) for line in visible.splitlines() if re.search(r"(?i)trademark|mozilla foundation|copyright", line))
    return bool(hits), max(0, len(hits) - retained)


def rebrand_entries(entries: list[OmniEntry], assets: Path | None = None, wordmark: Path | None = None) -> tuple[list[OmniEntry], dict]:
    asset_map: dict[str, bytes] = {}
    if assets:
        for size in (16, 32, 48, 64, 128):
            path = assets / f"kadasta-{size}.png"
            if path.exists():
                asset_map[f"icon{size}.png"] = path.read_bytes()
    changed: list[str] = []
    untouched_brand: list[str] = []
    result: list[OmniEntry] = []
    for entry in entries:
        data = entry.data
        leaf = entry.name.rsplit("/", 1)[-1].lower()
        if entry.name in BRAND_FILES:
            data, did = _rebrand_text(entry.name, data)
        else:
            data, did = _rebrand_text(entry.name, data)
        if "content/branding/" in entry.name and leaf in BRANDING_ASSETS and assets:
            replacement = assets / BRANDING_ASSETS[leaf]
            if replacement.exists():
                data, did = replacement.read_bytes(), True
        elif "content/branding/" in entry.name and leaf in {"about-logo.svg"} and assets and (assets / "kadasta-128.png").exists():
            data, did = _svg_raster_wrapper((assets / "kadasta-128.png").read_bytes()), True
        elif "content/branding/" in entry.name and leaf in {"about-wordmark.svg", "firefox-wordmark.svg"} and wordmark and wordmark.exists():
            data, did = wordmark.read_bytes(), True
        elif entry.name in ILLUSTRATION_ASSETS and assets and (assets / "kadasta-128.png").exists():
            data, did = _svg_raster_wrapper((assets / "kadasta-128.png").read_bytes()), True
        elif "builtin-addons/newtab/data/data/content/assets/" in entry.name and any(x in leaf for x in ASSET_WORDS):
            if assets and (assets / "kadasta-128.png").exists() and entry.name.lower().endswith(".svg"):
                data, did = _svg_raster_wrapper((assets / "kadasta-128.png").read_bytes()), True
            else:
                untouched_brand.append(entry.name)
        if did:
            changed.append(entry.name)
        result.append(OmniEntry(entry.name, data, 0, entry.external_attr))
    localization_leftovers, static_leftovers, protected_count = [], [], 0
    for entry in result:
        if any(x.lower() in entry.name.lower() for x in LEGAL):
            continue
        try:
            text = entry.data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if entry.name.endswith((".ftl", ".properties", ".dtd")):
            has_visible, count = _visible_localization_residual(text, Path(entry.name).suffix.lower())
            if has_visible and count:
                localization_leftovers.append(entry.name)
            protected_count += count
        elif entry.name.endswith((".js", ".mjs", ".html", ".xhtml")):
            hits = re.findall(r"(?i)\b(?:firefox|mozilla)\b", text)
            if not hits:
                continue
            static_leftovers.append(entry.name)
            protected_count += len(hits)
    audit = {
        "modified_resources": sorted(changed),
        "unhandled_branding_values": sorted(set(untouched_brand) | set(localization_leftovers)),
        "remaining_localization_paths": sorted(set(localization_leftovers)),
        "static_js_string_leftovers": sorted(set(static_leftovers)),
        "protected_legal_or_technical_occurrences": protected_count,
    }
    return result, audit


def write_standard_zip(entries: list[OmniEntry], destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for entry in entries:
            info = zipfile.ZipInfo(entry.name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = entry.external_attr
            archive.writestr(info, entry.data)


def rebrand_file(source: Path, destination: Path, audit_path: Path, assets: Path | None = None, wordmark: Path | None = None) -> dict:
    entries, audit = rebrand_entries(read_omni(source.read_bytes()), assets, wordmark)
    write_standard_zip(entries, destination)
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    audit_path.write_text(json.dumps(audit, indent=2) + "\n", encoding="utf-8")
    return audit


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--assets", type=Path)
    parser.add_argument("--wordmark", type=Path)
    args = parser.parse_args()
    rebrand_file(args.source, args.destination, args.audit, args.assets, args.wordmark)


if __name__ == "__main__":
    main()
