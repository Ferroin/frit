# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Expected RetroAchievements and libretro IDs, computed as rcheevos and RetroArch compute them, shared between test modules.

   The rules followed are those of the current master branches of rcheevos (src/hash/rc_hash.c and
   src/hash/rc_hash_rom.c) and RetroArch (tasks/task_database.c).'''

import hashlib
import zlib

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from frit.core.rom.base import ROM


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
