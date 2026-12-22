"""Read Firefox's four-byte-prefixed omni archive without mutating it.

Firefox's omni.ja is a zip-like archive whose central directory is at the
front and whose local records use absolute offsets.  This module intentionally
has no build or product policy so it can be unit-tested against small fixtures.
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass


@dataclass(frozen=True)
class OmniEntry:
    name: str
    data: bytes
    method: int = 0
    external_attr: int = 0


_CENTRAL = struct.Struct("<4s6H3I5H2I")
_LOCAL = struct.Struct("<4s5H3I2H")


def read_omni(blob: bytes) -> list[OmniEntry]:
    """Decode a Firefox omni archive, validating central/local boundaries."""
    if len(blob) < 8 or blob[4:8] != b"PK\x01\x02":
        raise ValueError("expected Firefox omni archive with four-byte prefix")
    pos, result = 4, []
    while pos + _CENTRAL.size <= len(blob) and blob[pos : pos + 4] == b"PK\x01\x02":
        fields = _CENTRAL.unpack_from(blob, pos)
        _, _, _, flags, method, _, _, crc, compressed_size, size, name_len, extra_len, comment_len, _, _, external_attr, offset = fields
        end = pos + _CENTRAL.size + name_len + extra_len + comment_len
        if end > len(blob):
            raise ValueError("truncated central directory entry")
        name = blob[pos + _CENTRAL.size : pos + _CENTRAL.size + name_len].decode("utf-8")
        if offset + _LOCAL.size > len(blob):
            raise ValueError(f"local header outside archive: {name}")
        local = _LOCAL.unpack_from(blob, offset)
        if local[0] != b"PK\x03\x04":
            raise ValueError(f"invalid local header: {name}")
        local_flags, local_method = local[2], local[3]
        if local_flags != flags or local_method != method:
            raise ValueError(f"central/local header mismatch: {name}")
        local_name_len, local_extra_len = local[-2:]
        local_name_start = offset + _LOCAL.size
        local_name = blob[local_name_start : local_name_start + local_name_len]
        if local_name != blob[pos + _CENTRAL.size : pos + _CENTRAL.size + name_len]:
            raise ValueError(f"central/local name mismatch: {name}")
        # Omni inputs currently carry sizes and CRCs in local headers.  Keep
        # accepting ZIP data-descriptor records (bit 3), where those fields
        # are intentionally deferred to the descriptor after the payload.
        if not (flags & 0x08) and (local[6], local[7], local[8]) != (crc, compressed_size, size):
            raise ValueError(f"central/local size or CRC mismatch: {name}")
        start = offset + _LOCAL.size + local_name_len + local_extra_len
        payload = blob[start : start + compressed_size]
        if len(payload) != compressed_size:
            raise ValueError(f"truncated payload: {name}")
        if method == 8:
            payload = zlib.decompress(payload, -15)
        elif method != 0:
            raise ValueError(f"unsupported compression method {method}: {name}")
        if len(payload) != size:
            raise ValueError(f"size mismatch: {name}")
        if zlib.crc32(payload) & 0xFFFFFFFF != crc:
            raise ValueError(f"CRC mismatch: {name}")
        result.append(OmniEntry(name, payload, method, external_attr))
        pos = end
    if not result:
        raise ValueError("empty omni central directory")
    return result
