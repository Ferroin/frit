# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Expected RetroAchievements and libretro IDs, computed as rcheevos and RetroArch compute them, shared between test modules.

   The rules followed are those of the current master branches of rcheevos (src/hash/rc_hash.c and
   src/hash/rc_hash_rom.c) and RetroArch (tasks/task_database.c).'''

import hashlib
import re
import zlib

from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence
    from pathlib import Path

    from frit.core.rom.base import ROM

#: The first 12 bytes of a raw CD sector, which RetroArch takes as the magic number of a CD-i data track in track 1.
_CDI_MAGIC: Final = b'\0' + b'\xff' * 10 + b'\0'
_RAW_SECTOR: Final = 2352
_CUE_TOKEN: Final = re.compile(r'"([^"]*)"|(\S+)')


def md5(data: bytes) -> str:
    '''The MD5 of `data` as rcheevos records it, as 32 lowercase hexadecimal digits.'''
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


def libretro_crc(data: bytes) -> str:
    '''The libretro ID RetroArch's database scanner records for a file holding `data` that it identifies by CRC32.

       This is how RetroArch identifies every file other than disc images and archives that it reads specially: the
       CRC32 of the whole file as it is stored, written as `%08lX|crc`.'''
    return f'{zlib.crc32(data):08X}|crc'


def check_ids(rom: ROM, data: bytes, *, ra_data: bytes | None = None) -> None:
    '''Check the IDs of `rom`, read from a file holding `data`, against those of rcheevos and RetroArch.

       The libretro ID MUST be the CRC32 of the whole file. If `ra_data` is given, the RetroAchievements hash MUST be
       its MD5, as rcheevos hashes the whole file, or the part left after removing a header it ignores.'''
    if ra_data is not None:
        assert rom.hashes['retroachievements_hash'] == md5(ra_data)
    assert rom.hashes['libretro_crc'] == libretro_crc(data)


def _cue_tokens(text: str) -> Iterator[str]:
    for match in _CUE_TOKEN.finditer(text):
        yield match[1] if match[1] is not None else match[2]


def retroarch_cue_crc(cue: Path) -> str | None:
    '''The libretro ID RetroArch records for a BIN/CUE image without a serial number that it detects, or None if it has none.

       This follows cue_find_track_internal() in tasks/task_database_cue.c as task_database_crc_open() calls it: the
       data track spanning the most bytes is selected, counting from its first INDEX to the next INDEX of another
       track or the end of its file, with every INDEX converted to a byte offset as if sectors held 2352 bytes. A first
       AUDIO track starting with the sync pattern of a raw sector counts as a CD-i data track. The ID is the CRC32 of
       the selected span of its file. The fallback to the first track of a second session is not followed.'''
    tokens = _cue_tokens(cue.read_text())
    largest = 0
    best: tuple[Path, int, int] | None = None
    cand_index = cand_track = last_index = file_size = -1
    last_file: Path | None = None
    track = 0
    is_data = False

    def update() -> None:
        nonlocal cand_index, largest, best
        if cand_index != -1:
            assert last_file is not None
            if last_index >= cand_index and last_index - cand_index > largest:
                largest = last_index - cand_index
                best = (last_file, cand_index, largest)
            cand_index = -1

    for token in tokens:
        match token.upper():
            case 'FILE':
                if file_size != -1:
                    last_index = file_size
                update()
                last_file = cue.parent / next(tokens)
                file_size = last_file.stat().st_size if last_file.exists() else -1
                next(tokens)
            case 'TRACK':
                next(tokens)
                is_data = next(tokens).upper() != 'AUDIO'
                track += 1
                if not is_data and track == 1 and last_file is not None and last_file.exists():
                    with last_file.open('rb') as stream:
                        is_data = stream.read(len(_CDI_MAGIC)) == _CDI_MAGIC
            case 'INDEX':
                next(tokens)
                minutes, seconds, frames = map(int, next(tokens).split(':'))
                last_index = ((minutes * 60 + seconds) * 75 + frames) * _RAW_SECTOR
                if cand_track != -1 and track != cand_track:
                    update()
                if is_data and cand_index == -1:
                    cand_index = last_index
                    cand_track = track

    if file_size != -1:
        last_index = file_size
    update()

    if best is None:
        return None
    path, offset, size = best
    with path.open('rb') as stream:
        stream.seek(offset)
        return libretro_crc(stream.read(size))


def retroarch_chd_crc(tracks: Sequence[tuple[str, bytes]]) -> str | None:
    '''The libretro ID RetroArch records for a CHD image without a serial number that it detects, or None if it has none.

       `tracks` holds the CHD track type and the sector data stored for each track, without pregaps. This follows
       task_database_crc_open() in tasks/task_database_cue.c and chdstream_find_special_track() and chdstream_open() in
       libretro-common/streams/chd_stream.c: a first track starting with the sync pattern of a raw sector is selected
       for CD-i discs, and otherwise the first DVD track, or else the non-AUDIO track with the most frames, the first of
       them if several have as many. The ID is the CRC32 of the sectors of that track, which the CHD stream reads in
       full for raw tracks and as 2048 bytes for cooked mode 1 tracks.'''
    sizes = {'MODE1': 2048, 'MODE1_RAW': _RAW_SECTOR, 'MODE2_RAW': _RAW_SECTOR, 'AUDIO': _RAW_SECTOR}
    if tracks and tracks[0][1].startswith(_CDI_MAGIC):
        return libretro_crc(tracks[0][1])
    selected: bytes | None = None
    largest = 0
    for kind, data in tracks:
        if kind == 'DVD':
            return libretro_crc(data)
        if kind != 'AUDIO' and len(data) // sizes[kind] > largest:
            largest = len(data) // sizes[kind]
            selected = data
    return None if selected is None else libretro_crc(selected)


def check_libretro_id(rom: ROM, expected: str | None) -> None:
    '''Check that the libretro ID of `rom` is `expected`, or `Not Supported` if RetroArch records no ID for it.'''
    assert rom.hashes['libretro_crc'] == ('Not Supported' if expected is None else expected)
