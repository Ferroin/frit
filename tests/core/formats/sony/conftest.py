# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Builders for synthetic PlayStation disc images.

   Filesystems follow ECMA-119 (ISO 9660). Raw sectors follow ECMA-130 section 14 for the sync pattern and header,
   and the CD-ROM XA subheader layout for Mode 2 Form 1 sectors. The system area holds the license string at the
   start of sector 4, as described in the `CDROM Disk Format` chapter of psx-spx. EDC and ECC bytes are left zeroed,
   since nothing under test reads them.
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
    from collections.abc import Mapping, Sequence
    from pathlib import Path

BLOCK: Final = 0x800
RAW_SECTOR: Final = 2352
SYNC: Final = b'\x00' + b'\xff' * 10 + b'\x00'
LICENSE: Final = b'          Licensed  by          Sony Computer Entertainment Amer  ica '


def both(value: int, width: int = 4) -> bytes:
    '''ECMA-119 7.2.3 and 7.3.3: both-byte-order integers.'''
    return value.to_bytes(width, 'little') + value.to_bytes(width, 'big')


def record(name: bytes, sector: int, size: int, *, directory: bool = False) -> bytes:
    '''ECMA-119 9.1: a directory record, padded to an even length.'''
    data = bytearray(0x21)
    data[2:0xa] = both(sector)
    data[0xa:0x12] = both(size)
    data[0x19] = 2 if directory else 0
    data[0x1c:0x20] = both(1, 2)
    data[0x20] = len(name)
    data += name

    if len(data) % 2:
        data += b'\0'

    data[0] = len(data)
    return bytes(data)


def exe(body: bytes = b'\x01' * BLOCK, *, size: int | None = None, marker: bytes = b'') -> bytes:
    '''A PS-X EXE executable, following the header layout in the psx-spx `CDROM File Formats` chapter.'''
    header = bytearray(BLOCK)
    header[0:8] = b'PS-X EXE'
    header[0x10:0x14] = (0x8001_0000).to_bytes(4, 'little')
    header[0x18:0x1c] = (0x8001_0000).to_bytes(4, 'little')
    header[0x1c:0x20] = (len(body) if size is None else size).to_bytes(4, 'little')
    header[0x30:0x34] = (0x801f_fff0).to_bytes(4, 'little')
    header[0x4c:0x4c + len(marker)] = marker
    return bytes(header) + body


@dataclass(kw_only=True)
class Disc:
    '''Description of a synthetic disc.

       `files` maps backslash-separated paths to file contents. Directories are created as needed. `extents` maps
       paths to the logical block to record for a file instead of storing its contents. `mode` is the sector mode of
       track 1, and `audio` holds the contents of the audio tracks following it. `data_tracks` adds Mode 2 data
       tracks of `data_track_sectors` sectors after track 1.'''
    files: Mapping[str, bytes]
    extents: Mapping[str, int] = field(default_factory=dict)
    mode: int = 2
    license: bool = True
    audio: Sequence[bytes] = ()
    data_tracks: int = 0
    data_track_sectors: int = 1


def _raw(lba: int, data: bytes, mode: int) -> bytes:
    address = lba + 150
    minute, second, frame = address // 4500, address // 75 % 60, address % 75
    header = bytes(int(str(value), 16) for value in (minute, second, frame)) + bytes((mode,))

    if mode == 1:
        return SYNC + header + data + bytes(288)

    return SYNC + header + bytes((0, 0, 8, 0)) * 2 + data + bytes(280)


def build_track(disc: Disc) -> bytes:
    '''Build the raw image of track 1 of a disc.'''
    directories: dict[str, list[tuple[bytes, str]]] = {'': []}

    for path in (*disc.files, *disc.extents):
        parts = path.split('\\')

        for depth in range(len(parts)):
            parent = '\\'.join(parts[:depth])
            child = '\\'.join(parts[:depth + 1])
            entry = (parts[depth].encode('latin-1'), child)

            if entry not in directories.setdefault(parent, []):
                directories[parent].append(entry)

            if depth < len(parts) - 1:
                directories.setdefault(child, [])

    directory_lba = {name: 18 + index for index, name in enumerate(directories)}
    next_lba = 18 + len(directories)
    file_lba: dict[str, int] = {}

    for path, content in disc.files.items():
        file_lba[path] = next_lba
        next_lba += -(-len(content) // BLOCK) or 1

    file_lba |= disc.extents
    sectors = [bytearray(BLOCK) for _ in range(next_lba)]

    if disc.license:
        sectors[4][:len(LICENSE)] = LICENSE

    pvd = sectors[16]
    pvd[0:7] = b'\x01CD001\x01'
    pvd[8:0x28] = b'PLAYSTATION'.ljust(32)
    pvd[0x28:0x48] = b'SYNTHETIC'.ljust(32)
    pvd[0x50:0x58] = both(next_lba)
    pvd[0x78:0x7c] = both(1, 2)
    pvd[0x7c:0x80] = both(1, 2)
    pvd[0x80:0x84] = both(BLOCK, 2)
    pvd[0x9c:0xbe] = record(b'\0', directory_lba[''], BLOCK, directory=True)
    sectors[17][0:7] = b'\xffCD001\x01'

    for name, children in directories.items():
        parent = name.rpartition('\\')[0]
        data = record(b'\0', directory_lba[name], BLOCK, directory=True) + record(b'\1', directory_lba[parent], BLOCK, directory=True)

        for child_name, child in sorted(children):
            if child in directories:
                data += record(child_name, directory_lba[child], BLOCK, directory=True)
            else:
                version = b'' if child_name.endswith(b';1') else b';1'
                size = len(disc.files.get(child, b'')) if child in disc.files else 0x800
                data += record(child_name + version, file_lba[child], size)

        sectors[directory_lba[name]][:len(data)] = data

    for path, content in disc.files.items():
        start = file_lba[path]

        for index in range(0, len(content), BLOCK):
            chunk = content[index:index + BLOCK]
            sectors[start + index // BLOCK][:len(chunk)] = chunk

    return b''.join(_raw(lba, bytes(data), disc.mode) for lba, data in enumerate(sectors))


class DiscWriter(Protocol):
    __slots__ = ()

    def __call__(self: Self, disc: Disc, /, *, name: str = 'disc', separate: bool = False) -> Path: ...


@pytest.fixture
def write_disc(tmp_path: Path) -> DiscWriter:
    '''Write a synthetic disc as a BIN/CUE image and return the path of the CUE sheet.

       With `separate`, each track is stored in its own BIN file, otherwise all tracks are stored in one BIN file.'''
    def write(disc: Disc, /, *, name: str = 'disc', separate: bool = False) -> Path:
        tracks: list[tuple[str, bytes]] = [(f'MODE{disc.mode}/2352', build_track(disc))]
        tracks += [('MODE2/2352', _raw(0, bytes(BLOCK), 2) * disc.data_track_sectors) for _ in range(disc.data_tracks)]
        tracks += [('AUDIO', audio) for audio in disc.audio]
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

            frames = offset // RAW_SECTOR
            lines += [f'  TRACK {number:02} {mode}', f'    INDEX 01 {frames // 4500:02}:{frames // 75 % 60:02}:{frames % 75:02}']
            offset += len(data)

        cue = tmp_path / f'{name}.cue'
        cue.write_text('\n'.join(lines) + '\n')
        return cue

    return write
