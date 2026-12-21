# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Identification of Sony PlayStation discs shared by the formats of several manufacturers.'''

import re

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from typing import Final


# Constants from detect_system() and detect_ps1_game() in RetroArch (tasks/task_database_cue.c).
_LIBRETRO_SCAN_SIZE: Final = 60_000
_LIBRETRO_LICENSE: Final = (0x24f8, b'Sony Computer ')
_LIBRETRO_PREFIXES: Final = frozenset((
    b'SCUS_', b'SLUS_', b'SLES_', b'SCED_', b'SLPS_', b'SLPM_', b'SCPS_', b'SLED_', b'SIPS_', b'ESPM_', b'SCES_', b'SLKA_', b'SCAJ_',
))
_LIBRETRO_ID_SIZE: Final = 50
_C_SPACE: Final = b' \t\n\v\f\r'


def _c_string(data: bytes | bytearray) -> bytes:
    '''The bytes of a NUL-terminated C string.'''
    return bytes(data.split(b'\0', 1)[0])


def _libretro_boots_psx_exe(data: bytes, length: int) -> bool:
    '''Replicates ps1_boots_psx_exe() in RetroArch.'''
    window = data[:length]
    lower = window.lower()

    for match in re.finditer(re.escape(b'cdrom:'), lower):
        boot = match.end()

        while boot < length and data[boot] == 0x5c:
            boot += 1

        if boot + 7 <= length and lower[boot:boot + 7] == b'psx.exe':
            return True

    return b'PSX.EXE' in window and b'SYSTEM.CNF' not in window


def libretro_serial(data: bytes) -> str | None:
    '''Detect the serial number RetroArch's database scanner finds for a PlayStation disc, without any disc suffix.

       `data` is the start of track 1 as stored in the disc image, with full 2352-byte sectors. This replicates
       detect_ps1_game() in RetroArch, which scans the first 60000 bytes for strings starting with a known serial
       number prefix, such as `SLUS_`, and is only used when RetroArch's detect_system() identifies the disc by the
       license string in the system area. Returns None for discs RetroArch identifies by CRC32 instead, including
       discs booting from PSX.EXE.

       RetroArch copies each candidate string into a reused buffer, so bytes of earlier candidates remain after the
       end of shorter ones. This is replicated, since it affects the serial numbers produced from candidates near
       NUL bytes.'''
    offset, license = _LIBRETRO_LICENSE

    if data[offset:offset + len(license)] != license:
        return None

    length = min(len(data), _LIBRETRO_SCAN_SIZE)
    disc = bytearray(data[:length])

    if length < _LIBRETRO_SCAN_SIZE:
        disc.append(0)
    else:
        disc[-1] = 0

    if _libretro_boots_psx_exe(bytes(disc), length):
        return None

    game_id = bytearray(_LIBRETRO_ID_SIZE)

    for position in range(length):
        end = disc.find(0, position, position + _LIBRETRO_ID_SIZE - 1)
        count = (end if end >= 0 else position + _LIBRETRO_ID_SIZE - 1) - position
        game_id[:count] = disc[position:position + count]
        game_id[count] = 0
        game_id[12] = 0

        if game_id[0] in b'SE':
            if bytes(game_id[:5]) not in _LIBRETRO_PREFIXES:
                continue

            game_id[4] = 0x2d

            if game_id[8] == 0x2e:
                game_id[8:10] = game_id[9:11]
            elif game_id[7] == 0x2e:
                game_id[7:10] = game_id[8:11]
        elif game_id[:4] != b'LSP-':
            continue

        game_id[10] = 0
        return bytes(c for c in _c_string(game_id) if c not in _C_SPACE).decode('latin-1')

    return None
