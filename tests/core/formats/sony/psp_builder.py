# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Synthetic PSP UMD builders.

   The SFO layout and type codes follow PPSSPP Core/ELF/ParamSFO.cpp. ISO 9660 follows ECMA-119 using the
   shared Sony disc builder. CHDs follow MAME src/lib/util/chd.h and cdrom.cpp. These minimal fixtures contain
   no third-party ROM data; no suitably licensed small game UMD fixture was identified.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'struct',
    'tests.core.formats.sony.conftest',
    'tests.core.rom.chd.builder',
    'typing',
)

import struct

from typing import TYPE_CHECKING

from tests.core.rom.chd.builder import V5Hunk, build_v5, build_v5_uncompressed, cht2, deflate

from .conftest import BLOCK, RAW_SECTOR, Disc, build_track

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from typing import Final

SFO_ENTRIES: Final = (
    ('CATEGORY', 0x0204, b'UG\0'),
    ('DISC_ID', 0x0204, b'UCUS00001\0'),
    ('TITLE', 0x0204, 'Synthetic Game 日本語\0'.encode()),
    ('DISC_VERSION', 0x0204, b'1.00\0'),
    ('PSP_SYSTEM_VER', 0x0204, b'2.00\0'),
    ('PARENTAL_LEVEL', 0x0404, b'\x01\0\0\0'),
    ('BINARY', 0x0004, b'\0\xff\0'),
)
EXECUTABLE: Final = b'~PSP' + bytes(12)


def sfo(entries: Sequence[tuple[str, int, bytes]] = SFO_ENTRIES) -> bytes:
    '''Serialize the SFO header, index, keys, and typed values with four-byte value alignment.'''
    keys = bytearray()
    values = bytearray()
    index = bytearray()

    for key, kind, value in entries:
        capacity = (len(value) + 3) // 4 * 4
        index += struct.pack('<HHIII', len(keys), kind, len(value), capacity, len(values))
        keys += key.encode() + b'\0'
        values += value.ljust(capacity, b'\0')

    start = 0x14 + len(index)
    keys += bytes(-(start + len(keys)) % 4)
    return struct.pack('<4s4I', b'\0PSF', 0x101, start, start + len(keys), len(entries)) + index + keys + values


def image(files: Mapping[str, bytes] | None = None) -> bytes:
    '''Build a cooked ISO with the PSP GAME system identifier.'''
    if files is None:
        files = {'PSP_GAME\\PARAM.SFO': sfo(), 'PSP_GAME\\SYSDIR\\EBOOT.BIN': EXECUTABLE,
                 'UMD_DATA.BIN': b'UCUS-00001|SYNTHETIC|0001|G|'}
    raw = build_track(Disc(files=files, mode=1, license=False))
    cooked = bytearray(b''.join(raw[offset + 0x10:offset + 0x10 + BLOCK] for offset in range(0, len(raw), RAW_SECTOR)))
    cooked[0x8008:0x8028] = b'PSP GAME'.ljust(32)
    return bytes(cooked)


def chd(
    data: bytes, *, cd: bool = False, track_type: str = 'MODE1', tracks: int = 1, parent: bool = False,
    compressed: bool = False,
) -> bytes:
    '''Store an ISO in a v5 CHD, with DVD or CD metadata and optional invalid track layouts.'''
    if cd:
        frames = len(data) // BLOCK
        if track_type == 'MODE1_RAW':
            # ECMA-130 Mode 1 sector: sync, address/mode, user data, EDC/reserved/ECC, then CHD subcode.
            contents = b''.join(
                b'\0' + b'\xff' * 10 + b'\0' + bytes((0, 2, index % 75, 1)) + data[offset:offset + BLOCK] + bytes(288 + 96)
                for index, offset in enumerate(range(0, len(data), BLOCK))
            )
        else:
            contents = b''.join(data[offset:offset + BLOCK] + bytes(400) for offset in range(0, len(data), BLOCK))
        contents += bytes(-frames % 4 * 2448)
        metadata = [cht2(1, track_type, frames)]
        if tracks > 1:
            metadata.append(cht2(2, 'AUDIO', 4))
            contents += bytes(4 * 2448)
    else:
        contents = data
        metadata = [(b'DVD ', b'\0')]

    hunk = len(contents) if cd else 1 << max(11, (len(contents) - 1).bit_length())
    if compressed:
        padded = contents.ljust(hunk, b'\0')
        return build_v5(
            hunk_bytes=hunk, unit_bytes=2448 if cd else BLOCK, codecs=(b'zlib',), symbols=(0,),
            hunks=(V5Hunk(code=0, data=deflate(padded), plain=padded),), logical_bytes=len(contents), metadata=metadata,
        )

    result = bytearray(build_v5_uncompressed(
        hunk_bytes=hunk, blocks=(1,), data=contents.ljust(hunk, b'\0'), metadata=metadata,
        parent_sha1=bytes([1]) * 20 if parent else bytes(20),
    ))
    struct.pack_into('>Q', result, 0x20, len(contents))
    struct.pack_into('>I', result, 0x3c, 2448 if cd else BLOCK)
    return bytes(result)
