# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Synthetic disc image builders for generic optical media format tests.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'struct',
    'tests.core.rom.chd.builder',
    'typing',
)

import struct

from typing import TYPE_CHECKING

from tests.core.rom.chd.builder import V5Hunk, build_v5, cht2, deflate

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path
    from typing import Final

SECTOR_SIZE: Final = 2048
RAW_SECTOR_SIZE: Final = 2352
CHD_FRAME_SIZE: Final = 2448


def _both16(value: int) -> bytes:
    return value.to_bytes(2, 'little') + value.to_bytes(2, 'big')


def _both32(value: int) -> bytes:
    return value.to_bytes(4, 'little') + value.to_bytes(4, 'big')


def _dir_record(name: bytes, lba: int, size: int, *, is_dir: bool = False) -> bytes:
    pad = 1 - (len(name) % 2)
    length = 0x21 + len(name) + pad
    flags = 0x02 if is_dir else 0x00
    rec = bytearray(length)
    rec[0] = length
    rec[2:10] = _both32(lba)
    rec[10:18] = _both32(size)
    rec[18:25] = bytes((126, 1, 1, 0, 0, 0, 0))
    rec[25] = flags
    rec[28:32] = _both16(1)
    rec[32] = len(name)
    rec[33:33 + len(name)] = name
    return bytes(rec)


def _sectors(data: bytes) -> int:
    return max(1, (len(data) + SECTOR_SIZE - 1) // SECTOR_SIZE)


def build_iso9660(files: Mapping[str, bytes]) -> bytes:
    '''Build a minimal ECMA-119 ISO 9660 image with 2048-byte sectors supporting one level of subdirectories.'''
    dirs: dict[str, dict[str, bytes]] = {'': {}}
    for full_path, content in files.items():
        if '/' in full_path:
            folder, name = full_path.split('/', 1)
            dirs.setdefault(folder, {})[name] = content
        else:
            dirs[''][full_path] = content

    next_lba = 18
    dir_lbas: dict[str, int] = {'': next_lba}
    next_lba += 1
    for folder in sorted(k for k in dirs if k):
        dir_lbas[folder] = next_lba
        next_lba += 1

    file_extents: dict[tuple[str, str], tuple[int, int]] = {}
    file_blocks: list[bytes] = []
    for folder in sorted(dirs):
        for name, content in sorted(dirs[folder].items()):
            file_extents[(folder, name)] = (next_lba, len(content))
            count = _sectors(content)
            file_blocks.append(content.ljust(count * SECTOR_SIZE, b'\0'))
            next_lba += count

    dir_blocks: dict[str, bytes] = {}
    for folder in sorted(dirs):
        parent_lba = dir_lbas['']
        entries = [
            _dir_record(b'\x00', dir_lbas[folder], SECTOR_SIZE, is_dir=True),
            _dir_record(b'\x01', parent_lba, SECTOR_SIZE, is_dir=True),
        ]
        if folder == '':
            for sub in sorted(k for k in dirs if k):
                entries.append(_dir_record(sub.encode('ascii'), dir_lbas[sub], SECTOR_SIZE, is_dir=True))
        for name in sorted(dirs[folder]):
            lba, size = file_extents[(folder, name)]
            entries.append(_dir_record(name.encode('ascii'), lba, size, is_dir=False))
        dir_blocks[folder] = b''.join(entries).ljust(SECTOR_SIZE, b'\0')

    pvd = bytearray(SECTOR_SIZE)
    pvd[0] = 1
    pvd[1:6] = b'CD001'
    pvd[6] = 1
    pvd[8:40] = b'SYSTEM'.ljust(32)
    pvd[40:72] = b'SYNTHETIC'.ljust(32)
    pvd[80:88] = _both32(next_lba)
    pvd[120:124] = _both16(1)
    pvd[124:128] = _both16(1)
    pvd[128:132] = _both16(SECTOR_SIZE)
    root_rec = _dir_record(b'\x00', dir_lbas[''], SECTOR_SIZE, is_dir=True)
    pvd[156:156 + len(root_rec)] = root_rec

    vdt = bytearray(SECTOR_SIZE)
    vdt[0] = 255
    vdt[1:6] = b'CD001'
    vdt[6] = 1

    return (
        bytes(16 * SECTOR_SIZE)
        + bytes(pvd)
        + bytes(vdt)
        + b''.join(dir_blocks[folder] for folder in sorted(dirs))
        + b''.join(file_blocks)
    )


def build_sfo(entries: Sequence[tuple[str, int, bytes]]) -> bytes:
    '''Serialize a PARAM.SFO table.'''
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


def raw_mode1_from_iso(iso: bytes) -> bytes:
    '''Wrap 2048-byte ISO sectors in 2352-byte Mode 1 raw sectors.'''
    return b''.join(
        b'\x00' + b'\xff' * 10 + b'\x00\x00\x02\x00\x01' + iso[off:off + SECTOR_SIZE] + bytes(288)
        for off in range(0, len(iso), SECTOR_SIZE)
    )


def build_dvd_chd(data: bytes) -> bytes:
    '''Wrap 2048-byte sector data in a DVD-style CHD (`chdman createdvd`).'''
    hunk = 1 << max(11, (len(data) - 1).bit_length())
    padded = data.ljust(hunk, b'\0')
    return build_v5(
        hunk_bytes=hunk,
        unit_bytes=SECTOR_SIZE,
        codecs=(b'zlib',),
        symbols=(0,),
        hunks=(V5Hunk(code=0, data=deflate(padded), plain=padded),),
        logical_bytes=len(data),
        metadata=[(b'DVD ', b'\0')],
    )


def build_cd_chd(tracks: Sequence[tuple[str, str, bytes, bytes | None]]) -> bytes:
    '''Build a CD-style CHD from `(track_type, subtype, sector_data, subcode_data)` entries.'''
    metadata = []
    contents = bytearray()
    for number, (track_type, subtype, data, subcode) in enumerate(tracks, 1):
        sector_size = SECTOR_SIZE if track_type == 'MODE1' else RAW_SECTOR_SIZE
        frames = len(data) // sector_size
        metadata.append(cht2(number, track_type, frames, subtype=subtype))
        for frame in range(frames):
            sector = data[frame * sector_size:(frame + 1) * sector_size].ljust(RAW_SECTOR_SIZE, b'\0')
            sub = subcode[frame * 96:(frame + 1) * 96] if subcode is not None else bytes(96)
            contents += sector + sub
        contents += bytes(-frames % 4 * CHD_FRAME_SIZE)

    hunk = max(CHD_FRAME_SIZE, len(contents))
    padded = bytes(contents).ljust(hunk, b'\0')
    return build_v5(
        hunk_bytes=hunk,
        unit_bytes=CHD_FRAME_SIZE,
        codecs=(b'zlib',),
        symbols=(0,),
        hunks=(V5Hunk(code=0, data=deflate(padded), plain=padded),),
        logical_bytes=len(contents),
        metadata=metadata,
    )


def write_cue(tmp_path: Path, tracks: Sequence[tuple[str, bytes]], *, cue_name: str = 'disc.cue') -> Path:
    '''Write a BIN/CUE disc image with one BIN file per `(cue_track_type, data)` entry.'''
    lines: list[str] = []
    for index, (track_type, data) in enumerate(tracks, 1):
        bin_name = f'track{index:02}.bin'
        (tmp_path / bin_name).write_bytes(data)
        lines.extend([f'FILE "{bin_name}" BINARY', f'  TRACK {index:02} {track_type}', '    INDEX 01 00:00:00'])

    cue_path = tmp_path / cue_name
    cue_path.write_text('\n'.join(lines) + '\n', encoding='ascii')
    return cue_path
