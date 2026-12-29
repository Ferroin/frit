# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Disc images storing the pregap of a data track, and checks of their libretro IDs, shared between test modules.'''

from typing import TYPE_CHECKING, Final
lazy import struct

lazy from tests.core.rom.optical.chd.builder import build_v5_uncompressed, cht2
lazy from tests.upstream_ids import check_libretro_id, libretro_crc, retroarch_chd_crc, retroarch_cue_crc, retroarch_serial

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

       `data` is the data track without the pregap, and `track_type` its type in the CUE sheet. No serial number it holds
       is detected, as RetroArch only looks for one at fixed offsets from the start of the pregap. If `audio_first`, it
       follows an audio track stored in its own file.'''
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
    assert retroarch_serial(pregap + data, 'data.bin') is None
    expected = libretro_crc(pregap + data)
    assert retroarch_cue_crc(cue) == expected
    check_libretro_id(fmt(cue), expected)


def check_chd_pregap(fmt: type[ROM], tmp_path: Path, track_type: str, data: bytes, *, audio_first: bool = False) -> None:
    '''Check the libretro IDs of CD-style CHD images with a pregap of the data track that is stored, and one that is not.

       The parameters are those of check_cue_pregap(), but `track_type` is the type of the data track in the CHD.'''
    size = 2048 if track_type == 'MODE1' else RAW_SECTOR
    pregap = _pregap(size)
    number = 2 if audio_first else 1

    for stored in (True, False):
        tracks = [('AUDIO', _AUDIO)] if audio_first else []
        tracks.append((track_type, pregap + data if stored else data))
        metadata = []
        contents = b''

        for index, (kind, track) in enumerate(tracks, 1):
            sector = size if index == number else RAW_SECTOR
            frames = len(track) // sector
            contents += b''.join(track[offset:offset + sector].ljust(2448, b'\0') for offset in range(0, len(track), sector))
            contents += bytes(-frames % 4 * 2448)
            metadata.append(cht2(
                index, kind, frames, pregap=PREGAP if index == number else 0, pgtype=f'V{kind}' if stored and index == number else kind,
            ))

        image = bytearray(build_v5_uncompressed(hunk_bytes=len(contents), blocks=(1,), data=contents, metadata=metadata))
        struct.pack_into('>I', image, 0x3c, 2448)
        chd = tmp_path / f'pregap-{"stored" if stored else "unstored"}.chd'
        chd.write_bytes(image)

        # RetroArch reads all frames stored for the track, and zero bytes in place of a pregap that is not stored.
        stream = (pregap if stored else bytes(len(pregap))) + data
        assert retroarch_serial(stream, chd.name) is None
        expected = libretro_crc(stream)
        assert retroarch_chd_crc(tracks, {} if stored else {number: PREGAP}) == expected
        check_libretro_id(fmt(chd), expected)
