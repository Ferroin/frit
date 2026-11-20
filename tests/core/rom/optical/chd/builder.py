# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Construct synthetic CHD files for tests, and describe the bundled fixtures.

   The layouts follow the format description in MAME's src/lib/util/chd.cpp
   and chd.h: big-endian headers of 120 (v3), 108 (v4), and 124 (v5) bytes,
   16-byte v3/v4 map entries, compressed v5 maps, and 16-byte metadata entry
   headers. chdman can only write v5 files, so v3 and v4 files are built here;
   files produced by this module were checked to be readable by chdman 0.284.

   v5 maps are encoded with a Huffman tree giving every one of the 16 map
   symbols a four-bit code, which MAME's canonical code assignment maps to
   the symbol value itself, so each symbol is written as its own value.
'''

from dataclasses import dataclass
from typing import TYPE_CHECKING
lazy import struct
lazy import zlib

lazy from binascii import crc_hqx

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import Final, Self

MAGIC: Final = b'MComprHD'

# SHA-1 digests of the fixture source data, as documented in tests/data/chd.md.
TRACK1_SHA1: Final = '9c193f7f9f9db5f5d2bd393f317ff0db799d8bec'  # pragma: allowlist secret
TRACK2_SHA1: Final = 'e5f5843827891a1d7c23fd6802fed1d44f0d405d'  # pragma: allowlist secret
TRACK3_SHA1: Final = '8fa709d229d7042a80289a518ce69de728a23875'  # pragma: allowlist secret
RAW_SHA1: Final = 'aed8ff9226e96c0452c938bc7468fb1ee72d45c1'  # pragma: allowlist secret
DVD_SHA1: Final = '0bf2ac64efe992e8a45836941c11a0aecd8eb89f'  # pragma: allowlist secret
CHILD_SHA1: Final = '8a99d7cc4453f81352536945ea465e0b3081684a'  # pragma: allowlist secret


def deflate(data: bytes) -> bytes:
    compressor = zlib.compressobj(9, zlib.DEFLATED, -15)
    return compressor.compress(data) + compressor.flush()


@dataclass(frozen=True, slots=True, kw_only=True)
class LegacyHunk:
    '''A v3/v4 map entry and its stored data.

       `kind` is the map entry type: 1 compressed, 2 uncompressed, 3 mini,
       4 self reference, and 5 parent reference. For types 1 and 2 `data` is
       stored in the file; for others `value` is placed in the offset field.'''
    kind: int
    data: bytes = b''
    value: int = 0
    crc: int | None = None
    no_crc: bool = False


def metadata_chain(start: int, entries: Sequence[tuple[bytes, bytes]], flags: int = 1) -> bytes:
    '''Serialize metadata entries that will be placed at file offset `start`.'''
    result = bytearray()
    for index, (tag, data) in enumerate(entries):
        following = 0 if index == len(entries) - 1 else start + len(result) + 0x10 + len(data)
        result += struct.pack('>4sIQ', tag, (flags << 24) | len(data), following) + data
    return bytes(result)


def build_legacy(
    version: int,
    *,
    hunk_bytes: int,
    hunks: Sequence[LegacyHunk],
    logical_bytes: int | None = None,
    metadata: Sequence[tuple[bytes, bytes]] = (),
    compression: int = 1,
    flags: int = 0,
    parent_sha1: bytes = bytes(20),
    parent_md5: bytes = bytes(16),
) -> bytes:
    '''Build a v3 or v4 CHD.'''
    header_length = 120 if version == 3 else 108
    map_end = header_length + 16 * len(hunks) + 16
    body = bytearray()
    entries = bytearray()
    for hunk in hunks:
        if hunk.kind in (1, 2):
            offset = map_end + len(body)
            body += hunk.data
            length = len(hunk.data)
        else:
            offset = hunk.value
            length = 0
        crc = hunk.crc if hunk.crc is not None else 0
        entries += struct.pack('>QIHBB', offset, crc, length & 0xffff, length >> 16, hunk.kind | (0x10 if hunk.no_crc else 0))
    meta_offset = map_end + len(body) if metadata else 0
    total = logical_bytes if logical_bytes is not None else hunk_bytes * len(hunks)
    if version == 3:
        header = struct.pack(
            '>8sIIIIIQQ16s16sI20s20s', MAGIC, header_length, 3, flags, compression, len(hunks), total, meta_offset,
            bytes(16), parent_md5, hunk_bytes, bytes(20), parent_sha1,
        )
    else:
        header = struct.pack(
            '>8sIIIIIQQI20s20s20s', MAGIC, header_length, 4, flags, compression, len(hunks), total, meta_offset,
            hunk_bytes, bytes(20), parent_sha1, bytes(20),
        )
    return header + entries + b'EndOfListCookie\0' + body + metadata_chain(meta_offset, metadata)


def compressed_hunk(data: bytes) -> LegacyHunk:
    return LegacyHunk(kind=1, data=deflate(data), crc=zlib.crc32(data))


@dataclass(slots=True, kw_only=True)
class _Bits:
    value: int = 0
    count: int = 0

    def write(self: Self, value: int, count: int) -> None:
        self.value = (self.value << count) | (value & ((1 << count) - 1))
        self.count += count

    def tobytes(self: Self) -> bytes:
        pad = -self.count % 8
        return ((self.value << pad).to_bytes((self.count + pad) // 8, 'big'))


@dataclass(frozen=True, slots=True, kw_only=True)
class V5Hunk:
    '''A hunk of a v5 CHD with a compressed map.

       `code` is the hunk's map type after RLE expansion: 0-3 for a codec, 4
       for uncompressed, 5 self, 6 parent, and 9-13 for the self and parent
       shortcuts. `data` is stored for codes 0-4 and `plain` is its
       decompressed form, used for the CRC-16 unless `crc` is given. `value`
       is written to the map for codes 5 and 6, and `target` is the hunk or
       unit the entry resolves to for all self and parent codes.'''
    code: int
    data: bytes = b''
    plain: bytes = b''
    value: int = 0
    target: int | None = None
    crc: int | None = None


def build_v5(
    *,
    hunk_bytes: int,
    unit_bytes: int,
    codecs: Sequence[bytes],
    symbols: Sequence[int],
    hunks: Sequence[V5Hunk],
    logical_bytes: int | None = None,
    metadata: Sequence[tuple[bytes, bytes]] = (),
    length_bits: int = 24,
    self_bits: int = 8,
    parent_bits: int = 8,
    parent_sha1: bytes = bytes(20),
    map_crc: int | None = None,
) -> bytes:
    '''Build a v5 CHD with a compressed map.

       `symbols` is the raw stream of map symbols, including RLE codes and
       their counts, which must expand to the codes of `hunks`. The map CRC
       covers MAME's expanded 12-byte entries of type, length, offset, and
       CRC-16, where shortcut codes are recorded as plain self or parent
       references.'''
    bits = _Bits()
    for _ in range(16):
        bits.write(4, 4)
    for symbol in symbols:
        bits.write(symbol, 4)
    body = bytearray()
    expanded = []
    map_offset = 124
    for hunk in hunks:
        crc = crc_hqx(hunk.plain, 0xffff) if hunk.crc is None else hunk.crc
        if hunk.code <= 4:
            if hunk.code < 4:
                bits.write(len(hunk.data), length_bits)
            bits.write(crc, 16)
            expanded.append((hunk.code, len(hunk.data), len(body), crc))
            body += hunk.data
            continue
        if hunk.code == 5:
            bits.write(hunk.value, self_bits)
        elif hunk.code == 6:
            bits.write(hunk.value, parent_bits)
        target = hunk.value if hunk.target is None else hunk.target
        expanded.append((5 if hunk.code in (5, 9, 10) else 6, 0, target, 0))
    map_data = bits.tobytes()
    data_start = map_offset + 16 + len(map_data)
    raw = b''.join(
        bytes((kind,)) + length.to_bytes(3, 'big') + (offset + data_start if kind <= 4 else offset).to_bytes(6, 'big')
        + crc.to_bytes(2, 'big')
        for kind, length, offset, crc in expanded
    )
    crc = crc_hqx(raw, 0xffff) if map_crc is None else map_crc
    map_header = struct.pack('>I', len(map_data)) + data_start.to_bytes(6, 'big') + struct.pack(
        '>HBBBB', crc, length_bits, self_bits, parent_bits, 0,
    )
    meta_offset = data_start + len(body) if metadata else 0
    tags = [*codecs, *([bytes(4)] * (4 - len(codecs)))]
    header = struct.pack(
        '>8sII4s4s4s4sQQQII20s20s20s', MAGIC, 124, 5, *tags, hunk_bytes * len(hunks) if logical_bytes is None else logical_bytes,
        map_offset, meta_offset, hunk_bytes, unit_bytes, bytes(20), bytes(20), parent_sha1,
    )
    return header + map_header + map_data + body + metadata_chain(meta_offset, metadata)


def build_v5_uncompressed(*, hunk_bytes: int, blocks: Sequence[int], data: bytes, metadata: Sequence[tuple[bytes, bytes]] = (),
                          parent_sha1: bytes = bytes(20)) -> bytes:
    '''Build a v5 CHD with an uncompressed map; `blocks` are hunk-sized block numbers, `data` starts at block 1.'''
    header_size = 124 + 4 * len(blocks)
    padding = hunk_bytes - header_size
    meta_offset = hunk_bytes + len(data) if metadata else 0
    header = struct.pack(
        '>8sII4s4s4s4sQQQII20s20s20s', MAGIC, 124, 5, *([bytes(4)] * 4), hunk_bytes * len(blocks), 124, meta_offset, hunk_bytes,
        hunk_bytes, bytes(20), bytes(20), parent_sha1,
    )
    return header + b''.join(struct.pack('>I', block) for block in blocks) + bytes(padding) + data + metadata_chain(meta_offset, metadata)


def cht2(number: int, track_type: str, frames: int, *, subtype: str = 'NONE', pregap: int = 0, pgtype: str = 'MODE1',
         postgap: int = 0) -> tuple[bytes, bytes]:
    text = f'TRACK:{number} TYPE:{track_type} SUBTYPE:{subtype} FRAMES:{frames} PREGAP:{pregap} PGTYPE:{pgtype} PGSUB:NONE POSTGAP:{postgap}'
    return b'CHT2', text.encode() + b'\0'


def chgd(number: int, track_type: str, frames: int, *, pad: int = 0, pregap: int = 0, pgtype: str = 'MODE1', postgap: int = 0,
         tag: bytes = b'CHGD') -> tuple[bytes, bytes]:
    '''GD-ROM track metadata, which is CHT2 metadata with the number of padding frames added.'''
    text = f'TRACK:{number} TYPE:{track_type} SUBTYPE:NONE FRAMES:{frames} PAD:{pad} PREGAP:{pregap} PGTYPE:{pgtype} PGSUB:NONE POSTGAP:{postgap}'
    return tag, text.encode() + b'\0'


def chtr(number: int, track_type: str, frames: int, *, subtype: str = 'NONE') -> tuple[bytes, bytes]:
    return b'CHTR', f'TRACK:{number} TYPE:{track_type} SUBTYPE:{subtype} FRAMES:{frames}'.encode() + b'\0'


def chcd(tracks: Sequence[tuple[int, int, int, int, int, int]], *, order: str = '<') -> tuple[bytes, bytes]:
    '''Legacy binary CD metadata: a track count, then 99 records of type, subtype, data size, subcode size, frames, and padding.'''
    values = [len(tracks)]
    for index in range(99):
        values += tracks[index] if index < len(tracks) else (0,) * 6
    return b'CHCD', struct.pack(f'{order}{len(values)}I', *values)
