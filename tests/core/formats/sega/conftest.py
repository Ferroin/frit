# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Builders for synthetic Sega Mega CD disc images.

   The boot sector follows the Sega `Mega-CD Disc Format Specifications` (version 2.00, February 1992): the system
   ID layout of figure A-2 and appendix 2, and the disc ID layout of figure A-3 and appendix 3, in sector 0 of a
   Mode 1 track 1 (sections 3-1 and 3-2). The filesystem follows ECMA-119 (ISO 9660), starting at sector 16 as in
   figure 3-1. Raw sectors follow ECMA-130 section 14 for the sync pattern and Mode 1 header. EDC and ECC bytes
   are left zeroed, since nothing under test reads them.

   build_track() with its default arguments, written by the `write_disc` fixture with one audio track of
   `AUDIO_SECTORS` sectors of the byte 0x5a, is the source of tests/data/mcd-synthetic.chd (see tests/data/mcd.md).
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'dataclasses',
    'pytest',
    'typing',
)

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Protocol, Self

import pytest

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

BLOCK: Final = 0x800
RAW_SECTOR: Final = 2352
SYNC: Final = b'\x00' + b'\xff' * 10 + b'\x00'
AUDIO_SECTORS: Final = 4
FILE_DATA: Final = b'MEGA CD FILE\n' * 10


@dataclass(kw_only=True, frozen=True)
class BootSector:
    '''The fields of a boot sector, with the values described in appendices 2 and 3.'''
    identifier: bytes = b'SEGADISCSYSTEM  '
    volume_name: bytes = b'SYNTHETIC'
    volume_version: int = 0x0100
    system_name: bytes = b'SYNTHSYS'
    system_version: int = 0x0100
    hardware: bytes = b'SEGA MEGA DRIVE'
    copyright: bytes = b'(C)SEGA 1992.FEB'
    domestic_title: bytes = b'SYNTHETIC DISC'
    overseas_title: bytes = b'SYNTHETIC DISC'
    product_code: bytes = b'GM T-12345 -00'
    io_support: bytes = b'J'
    regions: bytes = b'JUE'


def _field(value: bytes, size: int) -> bytes:
    '''Pad a text field with spaces, as appendix 3 requires for open addresses.'''
    return value.ljust(size, b' ')


def boot_sector(fields: BootSector = BootSector()) -> bytes:
    '''Build sector 0 of track 1: the system ID, the disc ID, and an initial program area filled with 0x4e.'''
    data = bytearray(BLOCK)
    data[0:0x10] = _field(fields.identifier, 0x10)
    data[0x10:0x1b] = _field(fields.volume_name, 0xb)
    data[0x1c:0x1e] = fields.volume_version.to_bytes(2, 'big')
    data[0x1e:0x20] = (1).to_bytes(2, 'big')
    data[0x20:0x2b] = _field(fields.system_name, 0xb)
    data[0x2c:0x2e] = fields.system_version.to_bytes(2, 'big')
    # Initial program at $200 with the usual size of $600, and system program at sector 2 with the usual size of $7800.
    for offset, value in ((0x30, 0x200), (0x34, 0x600), (0x38, 0), (0x3c, 0), (0x40, 0x1000), (0x44, 0x7800), (0x48, 0), (0x4c, 0)):
        data[offset:offset + 4] = value.to_bytes(4, 'big')
    data[0x50:0x100] = b' ' * 0xb0
    data[0x100:0x110] = _field(fields.hardware, 0x10)
    data[0x110:0x120] = _field(fields.copyright, 0x10)
    data[0x120:0x150] = _field(fields.domestic_title, 0x30)
    data[0x150:0x180] = _field(fields.overseas_title, 0x30)
    data[0x180:0x190] = _field(fields.product_code, 0x10)
    data[0x190:0x1a0] = _field(fields.io_support, 0x10)
    data[0x1a0:0x1f0] = b' ' * 0x50
    data[0x1f0:0x200] = _field(fields.regions, 0x10)
    data[0x200:BLOCK] = b'\x4e' * (BLOCK - 0x200)
    return bytes(data)


def _both(value: int, width: int = 4) -> bytes:
    '''ECMA-119 7.2.3 and 7.3.3: both-byte-order integers.'''
    return value.to_bytes(width, 'little') + value.to_bytes(width, 'big')


def _record(name: bytes, sector: int, size: int, *, directory: bool = False) -> bytes:
    '''ECMA-119 9.1: a directory record, padded to an even length.'''
    data = bytearray(0x21)
    data[2:0xa] = _both(sector)
    data[0xa:0x12] = _both(size)
    data[0x19] = 2 if directory else 0
    data[0x1c:0x20] = _both(1, 2)
    data[0x20] = len(name)
    data += name

    if len(data) % 2:
        data += b'\0'

    data[0] = len(data)
    return bytes(data)


def user_data(fields: BootSector = BootSector(), *, filesystem: bool = True) -> list[bytes]:
    '''The 2048-byte user data of each sector of track 1.

       Sectors 1 to 15 hold system program data. With `filesystem`, sector 16 holds an ISO 9660 primary volume
       descriptor, sector 17 the set terminator, sector 18 the root directory, and sector 19 the file `FILE.TXT`.'''
    sectors = [boot_sector(fields)] + [bytes((index,)) * BLOCK for index in range(1, 16)]

    if not filesystem:
        return sectors + [bytes(BLOCK) for _ in range(4)]

    pvd = bytearray(BLOCK)
    pvd[0:7] = b'\x01CD001\x01'
    pvd[8:0x28] = b'MEGA_CD'.ljust(32)
    pvd[0x28:0x48] = b'SYNTHETIC'.ljust(32)
    pvd[0x50:0x58] = _both(20)
    pvd[0x78:0x7c] = _both(1, 2)
    pvd[0x7c:0x80] = _both(1, 2)
    pvd[0x80:0x84] = _both(BLOCK, 2)
    pvd[0x9c:0xbe] = _record(b'\0', 18, BLOCK, directory=True)
    terminator = b'\xffCD001\x01'.ljust(BLOCK, b'\0')
    root = _record(b'\0', 18, BLOCK, directory=True) + _record(b'\1', 18, BLOCK, directory=True)
    root += _record(b'FILE.TXT;1', 19, len(FILE_DATA))

    return sectors + [bytes(pvd), terminator, root.ljust(BLOCK, b'\0'), FILE_DATA.ljust(BLOCK, b'\0')]


def raw_sector(lba: int, data: bytes) -> bytes:
    '''A raw Mode 1 sector holding the given user data.'''
    address = lba + 150
    minute, second, frame = address // 4500, address // 75 % 60, address % 75
    header = bytes(int(str(value), 16) for value in (minute, second, frame)) + b'\x01'
    return SYNC + header + data + bytes(288)


def build_track(fields: BootSector = BootSector(), *, filesystem: bool = True, raw: bool = True) -> bytes:
    '''Build the image of track 1, with raw 2352-byte sectors, or with 2048-byte sectors if not `raw`.'''
    sectors = user_data(fields, filesystem=filesystem)

    if not raw:
        return b''.join(sectors)

    return b''.join(raw_sector(lba, data) for lba, data in enumerate(sectors))


class DiscWriter(Protocol):
    __slots__ = ()

    def __call__(
        self: Self,
        tracks: Sequence[tuple[str, bytes]],
        /, *,
        name: str = 'disc',
        separate: bool = False,
    ) -> Path: ...


@pytest.fixture
def write_disc(tmp_path: Path) -> DiscWriter:
    '''Write a BIN/CUE image from (track type, data) pairs and return the path of the CUE sheet.

       With `separate`, each track is stored in its own BIN file, otherwise all tracks are stored in one BIN file.'''
    def write(tracks: Sequence[tuple[str, bytes]], /, *, name: str = 'disc', separate: bool = False) -> Path:
        lines = []
        offset = 0

        if not separate:
            lines.append(f'FILE "{name}.bin" BINARY')
            (tmp_path / f'{name}.bin').write_bytes(b''.join(data for _, data in tracks))

        for number, (mode, data) in enumerate(tracks, 1):
            if separate:
                file_name = f'{name} (Track {number}).bin'
                (tmp_path / file_name).write_bytes(data)
                lines.append(f'FILE "{file_name}" BINARY')
                offset = 0

            frames = offset // (BLOCK if mode == 'MODE1/2048' else RAW_SECTOR)
            lines += [f'  TRACK {number:02} {mode}', f'    INDEX 01 {frames // 4500:02}:{frames // 75 % 60:02}:{frames % 75:02}']
            offset += len(data)

        cue = tmp_path / f'{name}.cue'
        cue.write_text('\n'.join(lines) + '\n')
        return cue

    return write
