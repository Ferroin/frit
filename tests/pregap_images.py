# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Disc images storing the pregap of a data track, and checks of their libretro IDs, shared between test modules.'''

from typing import TYPE_CHECKING, Final

lazy from tests.upstream_ids import check_libretro_id, libretro_crc, retroarch_cue_crc

if TYPE_CHECKING:
    from pathlib import Path

    from frit.core.rom.base import ROM

RAW_SECTOR: Final = 2352
#: The length of the pregap of the data track, in sectors.
PREGAP: Final = 3
_AUDIO: Final = b'\x5a' * RAW_SECTOR * 4


def _sector_size(track_type: str) -> int:
    return int(track_type.partition('/')[2])


def _pregap(sector_size: int) -> bytes:
    '''The data of the pregap, which differs from sectors that a reader could fill in.'''
    return b'\xa5' * sector_size * PREGAP


def check_cue_pregap(fmt: type[ROM], tmp_path: Path, track_type: str, data: bytes, *, audio_first: bool = False) -> None:
    '''Check the libretro ID of a BIN/CUE image with a pregap in the file of its data track, as Redump describes discs.

       `data` is the data track without the pregap, which MUST have no serial number that RetroArch detects, and
       `track_type` its type in the CUE sheet. If `audio_first`, it follows an audio track stored in its own file.'''
    pregap = _pregap(_sector_size(track_type))
    lines = []
    if audio_first:
        (tmp_path / 'audio.bin').write_bytes(_AUDIO)
        lines += ['FILE "audio.bin" BINARY', '  TRACK 01 AUDIO', '    INDEX 01 00:00:00']
    (tmp_path / 'data.bin').write_bytes(pregap + data)
    lines += ['FILE "data.bin" BINARY', f'  TRACK {len(lines) // 3 + 1:02} {track_type}', '    INDEX 00 00:00:00', f'    INDEX 01 00:00:{PREGAP:02}']
    cue = tmp_path / 'pregap.cue'
    cue.write_text('\n'.join(lines) + '\n')

    # RetroArch reads the track from its first INDEX, so that the pregap is included.
    expected = libretro_crc(pregap + data)
    assert retroarch_cue_crc(cue) == expected
    check_libretro_id(fmt(cue), expected)
