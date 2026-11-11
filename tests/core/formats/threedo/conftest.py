# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Builders for synthetic 3DO disc images.

   The filesystem follows the OperaFS format description at
   https://github.com/barbeque/3dodump/blob/master/OperaFS-Format.md: a volume header at the start of sector 0, and
   directories made of blocks that start with a 20-byte header followed by directory entries. Blocks are 2048 bytes,
   so each block is one sector. Raw sectors follow ECMA-130 section 14 for the sync pattern and Mode 1 header. EDC and
   ECC bytes are left zeroed, since nothing under test reads them.

   build_track() with its default arguments, written by the `write_disc` fixture with one audio track of
   `AUDIO_SECTORS` sectors of the byte 0x5a, is the source of tests/data/3do-synthetic.chd (see tests/data/3do.md).
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'dataclasses',
    'pytest',
    'typing',
)

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, Protocol, Self

import pytest

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

BLOCK: Final = 0x800
RAW_SECTOR: Final = 2352
SYNC: Final = b'\x00' + b'\xff' * 10 + b'\x00'
AUDIO_SECTORS: Final = 4
SIGNATURE: Final = b'\x01\x5a\x5a\x5a\x5a\x5a\x01'
ROOT_BLOCK: Final = 2
LAUNCHME: Final = bytes(range(256)) * 9
FILE_FLAG: Final = 0x02
DIRECTORY_FLAG: Final = 0x07
LAST_IN_BLOCK: Final = 0x4000_0000
LAST_IN_DIRECTORY: Final = 0x8000_0000


@dataclass(kw_only=True, frozen=True)
class Entry:
    '''A directory entry. Files are stored in consecutive blocks after the directory unless `location` is given.'''
    name: bytes
    data: bytes = b''
    flags: int = FILE_FLAG
    entry_type: bytes = b'    '
    copies: int = 0
    location: int | None = None
    size: int | None = None


@dataclass(kw_only=True, frozen=True)
class Disc:
    '''A synthetic disc. `blocks` lists the entries of each block of the root directory, which are stored in
       consecutive blocks starting at block `ROOT_BLOCK`. `next_blocks` overrides the next block field of each
       directory block, which otherwise links each block to the following one.'''
    blocks: Sequence[Sequence[Entry]] = (
        (Entry(name=b'LaunchMe', data=LAUNCHME), Entry(name=b'readme.txt', data=b'README\n')),
    )
    label: bytes = b'CD-ROM'
    comment: bytes = b''
    signature: bytes = SIGNATURE
    root_copies: int = 1
    next_blocks: Sequence[int] | None = None
    extra_blocks: int = 0
    end_offsets: Sequence[int] | None = field(default=None)


def _entry(entry: Entry, location: int) -> bytes:
    '''A directory entry, with its data stored at the given block.'''
    data = bytearray(0x48 + entry.copies * 4)
    data[0:4] = entry.flags.to_bytes(4, 'big')
    data[4:8] = (0x1000 + location).to_bytes(4, 'big')
    data[8:0xc] = entry.entry_type
    data[0xc:0x10] = BLOCK.to_bytes(4, 'big')
    size = len(entry.data) if entry.size is None else entry.size
    data[0x10:0x14] = size.to_bytes(4, 'big')
    data[0x14:0x18] = (-(-size // BLOCK)).to_bytes(4, 'big')
    data[0x20:0x20 + len(entry.name)] = entry.name
    data[0x40:0x44] = entry.copies.to_bytes(4, 'big')

    for index in range(entry.copies + 1):
        data[0x44 + index * 4:0x48 + index * 4] = location.to_bytes(4, 'big')

    return bytes(data)


def user_data(disc: Disc = Disc()) -> list[bytes]:
    '''The 2048-byte user data of each sector of track 1.'''
    count = len(disc.blocks)
    next_block = ROOT_BLOCK + count
    locations: list[list[int]] = []

    for block in disc.blocks:
        locations.append([])

        for entry in block:
            if entry.location is None:
                locations[-1].append(next_block)
                next_block += -(-len(entry.data) // BLOCK) or 1
            else:
                locations[-1].append(entry.location)

    total = next_block + disc.extra_blocks
    sectors = [bytearray(BLOCK) for _ in range(total)]
    header = sectors[0]
    header[0:7] = disc.signature
    header[8:8 + len(disc.comment)] = disc.comment
    header[0x28:0x28 + len(disc.label)] = disc.label

    for offset, value in ((0x48, 0x1234_5678), (0x4c, BLOCK), (0x50, total), (0x54, 0x0abc_def0), (0x58, count),
                          (0x5c, BLOCK), (0x60, disc.root_copies)):
        header[offset:offset + 4] = value.to_bytes(4, 'big')

    for index in range(disc.root_copies + 1):
        header[0x64 + index * 4:0x68 + index * 4] = ROOT_BLOCK.to_bytes(4, 'big')

    for index, (block, block_locations) in enumerate(zip(disc.blocks, locations, strict=True)):
        entries = b''

        for number, (entry, location) in enumerate(zip(block, block_locations, strict=True)):
            last = LAST_IN_BLOCK | (LAST_IN_DIRECTORY if index == count - 1 else 0) if number == len(block) - 1 else 0
            entries += _entry(Entry(**{**entry.__dict__, 'flags': entry.flags | last}), location)

        default_next = index + 1 if index < count - 1 else -1
        next_value = default_next if disc.next_blocks is None else disc.next_blocks[index]
        end = 0x14 + len(entries) if disc.end_offsets is None else disc.end_offsets[index]
        sector = sectors[ROOT_BLOCK + index]
        sector[0:4] = next_value.to_bytes(4, 'big', signed=True)
        sector[4:8] = (index - 1 if index else -1).to_bytes(4, 'big', signed=True)
        sector[0xc:0x10] = end.to_bytes(4, 'big')
        sector[0x10:0x14] = (0x14).to_bytes(4, 'big')
        sector[0x14:0x14 + len(entries)] = entries

        for entry, location in zip(block, block_locations, strict=True):
            if entry.location is None:
                for start in range(0, len(entry.data), BLOCK):
                    chunk = entry.data[start:start + BLOCK]
                    sectors[location + start // BLOCK][:len(chunk)] = chunk

    return [bytes(sector) for sector in sectors]


def raw_sector(lba: int, data: bytes) -> bytes:
    '''A raw Mode 1 sector holding the given user data.'''
    address = lba + 150
    minute, second, frame = address // 4500, address // 75 % 60, address % 75
    header = bytes(int(str(value), 16) for value in (minute, second, frame)) + b'\x01'
    return SYNC + header + data + bytes(288)


def build_track(disc: Disc = Disc(), *, raw: bool = True) -> bytes:
    '''Build the image of track 1, with raw 2352-byte sectors, or with 2048-byte sectors if not `raw`.'''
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
