from __future__ import annotations

import struct
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "tooling" / "branding"))
from omni import read_omni  # noqa: E402
from rebrand_omni import rebrand_entries, write_standard_zip  # noqa: E402


def custom_omni(entries: list[tuple[str, bytes]]) -> bytes:
    locals_, centrals = [], []
    offset = 0
    for name, data in entries:
        name_b = name.encode()
        crc = __import__("binascii").crc32(data) & 0xFFFFFFFF
        local = struct.pack("<4s5H3I2H", b"PK\x03\x04", 20, 0, 0, 0, 0, crc, len(data), len(data), len(name_b), 0) + name_b + data
        locals_.append(local)
        centrals.append((name_b, data, crc, offset))
        offset += len(local)
    central_size = sum(46 + len(n) for n, *_ in centrals)
    central, offset = [], central_size + 4
    for name_b, data, crc, _ in centrals:
        central.append(struct.pack("<4s6H3I5H2I", b"PK\x01\x02", 20, 20, 0, 0, 0, 0, crc, len(data), len(data), len(name_b), 0, 0, 0, 0, 0, offset) + name_b)
        offset += 30 + len(name_b) + len(data)
    return b"\x01\x00\x00\x00" + b"".join(central) + b"".join(locals_)


def test_reads_prefixed_archive_and_round_trips_entries(tmp_path: Path):
    source = custom_omni([("x.txt", b"stable"), ("localization/en-US/branding/brand.ftl", b"-brand-name = Firefox\n")])
    entries = read_omni(source)
    assert [entry.name for entry in entries] == ["x.txt", "localization/en-US/branding/brand.ftl"]
    assert entries[0].data == b"stable"
    changed, audit = rebrand_entries(entries)
    assert changed[1].data == b"-brand-name = Kadasta\n"
    assert audit["modified_resources"] == ["localization/en-US/branding/brand.ftl"]
    output = tmp_path / "omni.ja"
    write_standard_zip(changed, output)
    with zipfile.ZipFile(output) as archive:
        assert archive.namelist() == ["x.txt", "localization/en-US/branding/brand.ftl"]
        assert archive.read("x.txt") == b"stable"


def test_rejects_same_length_payload_corruption():
    source = bytearray(custom_omni([("x.txt", b"stable")]))
    source[source.index(b"stable")] ^= 0x01
    try:
        read_omni(bytes(source))
    except ValueError as error:
        assert "CRC mismatch" in str(error)
    else:
        raise AssertionError("corrupt payload was accepted")


def test_preserves_urls_and_legal_pages():
    from rebrand_omni import _rebrand_text
    data, changed = _rebrand_text("localization/en-US/browser/about.ftl", b"label = Firefox\nurl = https://www.mozilla.org/firefox/\n")
    assert changed
    assert b"label = Kadasta" in data
    assert b"https://www.mozilla.org/firefox/" in data
    legal, changed = _rebrand_text("chrome/toolkit/content/global/license.html", b"Firefox Mozilla")
    assert not changed and legal == b"Firefox Mozilla"


def test_rebrands_continuations_and_dtd_values_without_keys():
    from rebrand_omni import _rebrand_text, _visible_localization_residual
    source = b"-brand-name = Firefox\n    Mozilla Firefox browser\n<!ENTITY title \"Firefox\">\n"
    data, changed = _rebrand_text("localization/en-US/browser/test.ftl", source)
    assert changed
    assert b"-brand-name = Kadasta" in data
    assert b"Kadasta browser" in data
    data, changed = _rebrand_text("chrome/en-US/locale/en-US/test.dtd", b'<!ENTITY firefoxTitle "Firefox">')
    assert changed and b'firefoxTitle "Kadasta"' in data
    assert _visible_localization_residual(data.decode(), ".dtd") == (False, 0)


def test_rebrands_visible_attributes_preserving_markup_contracts():
    from rebrand_omni import _rebrand_text
    source = b'<img id="firefox-logo" data-l10n-id="firefox" src="https://mozilla.org/firefox.png" alt="Firefox" title="Mozilla Firefox"><script>const Firefox = "Firefox";</script>'
    data, changed = _rebrand_text("chrome/browser/content/browser/test.xhtml", source)
    assert changed
    assert b'alt="Kadasta" title="Kadasta"' in data
    assert b'id="firefox-logo" data-l10n-id="firefox"' in data
    assert b'src="https://mozilla.org/firefox.png"' in data
    assert b'<script>const Firefox = "Firefox";</script>' in data


def test_product_footer_references_preserved_license_page():
    from rebrand_omni import _rebrand_text
    data, changed = _rebrand_text("localization/en-US/branding/brand.ftl", b"trademarkInfo = Firefox and the Firefox logos are trademarks of the Mozilla Foundation.\n")
    assert changed and b"about:license" in data and b"Firefox" not in data


def test_fluent_continuations_with_html_attributes_are_values():
    from rebrand_omni import _rebrand_text
    source = b'description =\n    A selection Firefox <a data-l10n-name="learn-more">recommends</a>.\n'
    data, changed = _rebrand_text("localization/en-US/toolkit/about/aboutAddons.ftl", source)
    assert changed and b"selection Kadasta" in data
    assert b'data-l10n-name="learn-more"' in data
