# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Builders for synthetic NEC CD-ROM² disc images.

   The IPL information data block follows the PC Engine CD-ROM documentation at
   http://shu.sheldows.com/shu/download/pcedocs/pce_cdrom.html: it starts the second sector of the data track, and
   holds the fields listed there in its first 32 bytes, followed by the NUL-terminated system ID and copyright
   notice, the 16-byte program name, and 6 reserved bytes. Raw sectors follow ECMA-130 section 14 for the sync
   pattern and Mode 1 header. EDC and ECC bytes are left zeroed, since nothing under test reads them.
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
SYSTEM_ID: Final = b'PC Engine CD-ROM SYSTEM\0'
COPYRIGHT: Final = b'Copyright HUDSON SOFT / NEC Home Electronics,Ltd.\0'
PROGRAM: Final = b''.join(bytes((value,)) * BLOCK for value in (0xa1, 0xb2, 0xc3))


@dataclass(kw_only=True, frozen=True)
class Disc:
    '''A synthetic data track. The program is stored from sector `program_sector`, and the track is padded with
       zeroed sectors to `sectors` sectors if it would otherwise be shorter. `program_sectors` overrides the
       program length recorded in the IPL information data block.'''
    program: bytes = PROGRAM
    program_sector: int = 2
    program_sectors: int | None = None
    load_address: int = 0x4000
    execute_address: int = 0x4070
    mpr: bytes = bytes((0, 1, 2, 3, 4))
    opening_mode: int = 0x60
    graphics_sector: int = 0
    graphics_sectors: int = 0
    graphics_address: int = 0
    adpcm_sector: int = 0
    adpcm_sectors: int = 0
    adpcm_rate: int = 0
    system_id: bytes = SYSTEM_ID
    copyright: bytes = COPYRIGHT
    name: bytes = b'SYNTHETIC DISC'
    reserved: bytes = bytes(6)
    sectors: int = 0


def ipl_block(disc: Disc = Disc()) -> bytes:
    '''The 128-byte IPL information data block of a disc.'''
    length = len(disc.program) // BLOCK if disc.program_sectors is None else disc.program_sectors
    data = bytearray(0x80)
    data[0x00:0x03] = disc.program_sector.to_bytes(3, 'big')
    data[0x03] = length
    data[0x04:0x06] = disc.load_address.to_bytes(2, 'little')
    data[0x06:0x08] = disc.execute_address.to_bytes(2, 'little')
    data[0x08:0x0d] = disc.mpr
    data[0x0d] = disc.opening_mode
    data[0x0e:0x11] = disc.graphics_sector.to_bytes(3, 'big')
    data[0x11] = disc.graphics_sectors
    data[0x12:0x14] = disc.graphics_address.to_bytes(2, 'little')
    data[0x14:0x17] = disc.adpcm_sector.to_bytes(3, 'big')
    data[0x17] = disc.adpcm_sectors
    data[0x18] = disc.adpcm_rate
    data[0x20:0x20 + len(disc.system_id)] = disc.system_id
    data[0x38:0x38 + len(disc.copyright)] = disc.copyright
    data[0x6a:0x7a] = disc.name.ljust(16)
    data[0x7a:0x80] = disc.reserved
    return bytes(data)


def user_data(disc: Disc = Disc()) -> list[bytes]:
    '''The 2048-byte user data of each sector of the data track.'''
    count = max(disc.sectors, disc.program_sector + len(disc.program) // BLOCK, 2)
    sectors = [bytes(BLOCK) for _ in range(count)]
    sectors[1] = ipl_block(disc).ljust(BLOCK, b'\0')

    for index in range(len(disc.program) // BLOCK):
        sectors[disc.program_sector + index] = disc.program[index * BLOCK:(index + 1) * BLOCK]

    return sectors


def raw_sector(lba: int, data: bytes) -> bytes:
    '''A raw Mode 1 sector holding the given user data.'''
    address = lba + 150
    minute, second, frame = address // 4500, address // 75 % 60, address % 75
    header = bytes(int(str(value), 16) for value in (minute, second, frame)) + b'\x01'
    return SYNC + header + data + bytes(288)


def build_track(disc: Disc = Disc(), *, raw: bool = True) -> bytes:
    '''Build the image of the data track, with raw 2352-byte sectors, or with 2048-byte sectors if not `raw`.'''
    sectors = user_data(disc)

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

       With `separate`, each track is stored in its own BIN file, otherwise all tracks are stored in one BIN file,
       which requires all of them to use the same sector size.'''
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
