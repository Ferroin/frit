# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format class for Atari 7800 ROMs.'''

from __future__ import annotations

import re

from struct import Struct
from typing import TYPE_CHECKING

from ..base import (FlatHeaderROM, FormatInfo, HeaderFieldInfo, HeaderInfo, LibretroCRC,
                    RAHeaderlessMD5, ROMHeader, parse_decode, validate_magic_number)

if TYPE_CHECKING:
    from ...file import ROMFile


def _validate_header_version(b: int, _: bytes) -> tuple[bool, str]:
    '''Validate the header version.'''
    if b in {1, 3, 4}:
        return (True, '')

    return (False, f'{b} is not a recognized A78 header version')


class A78Header(ROMHeader):
    '''Class for Atari 7800 ROM headers.

       The header itself is a fixed 128 byte block of binary data found
       at the beginning of many Atari 7800 ROMs.

       This class validates the following aspects of the header:

       - The requisite magic numbers at offsets 0x01 and 0x64 are present and correct.

       This class supports version 1, 3, and 4 headers.'''
    INFO = HeaderInfo(
        name='A78 file header',
        offset=0,
        required=False,
        structure=Struct('>1B16s32sIH4B4x3B2H30x28s'),
        fields=(
            HeaderFieldInfo(
                name='Header Version',
                validate=_validate_header_version,
            ),
            HeaderFieldInfo(
                name='ATARI7800 Magic Text',
                validate=validate_magic_number({
                    b'ATARI7800\0\0\0\0\0\0\0',
                    b'ATARI7800       ',
                }),
                must_validate=True,
            ),
            HeaderFieldInfo(
                name='Cart Title',
                parse=parse_decode('ascii'),
            ),
            HeaderFieldInfo(name='ROM Size'),
            HeaderFieldInfo(name='Cart Type'),
            HeaderFieldInfo(name='Controller 1 Type'),
            HeaderFieldInfo(name='Controller 2 Type'),
            HeaderFieldInfo(name='TV Type'),
            HeaderFieldInfo(name='Save Device'),
            HeaderFieldInfo(name='Slot Passthrough Device'),
            HeaderFieldInfo(name='v4+ Mapper'),
            HeaderFieldInfo(name='v4+ Mapper Options'),
            HeaderFieldInfo(name='v4+ Audio'),
            HeaderFieldInfo(name='v4+ Interrupt'),
            HeaderFieldInfo(
                name='Header End Magic Text',
                validate=validate_magic_number(b'ACTUAL CART DATA STARTS HERE'),
                must_validate=True,
            ),
        ),
        rom_size_field='ROM Size',
        version_field='Header Version',
        title_field='Cart Title',
    )


class A78RAHash(RAHeaderlessMD5):
    '''Atari 7800 RetroAchievements hash.

       RA looks for the exact ASCII string 'ATARI7800' starting at offset
       0x01 within the file. If found it skips the first 128 bytes,
       if not it hashes the whole file.'''
    HEADER_SIZE = A78Header.INFO.structure.size
    HEADER_REGEX = re.compile(b'(?s).ATARI7800')


class Atari7800(FlatHeaderROM):
    '''Class for Atari 7800 format ROMs.

       Many (but not all) Atari 7800 ROMs have a 128 byte header with a
       specific structure, which includes information about the cartridge
       type, supported controllers, and numerous other things an emulator
       needs to know to run the ROM.'''
    INFO = FormatInfo(
        name='Atari 7800 Cartridge Dump',
        id='a7800',
        file_extensions=frozenset({'.a78'}),
        preferred_file_extension='.a78',
        bin_valid=True,
        platform='Atari 7800',
        headers=(
            A78Header,
        ),
        ra_hash=A78RAHash,
        lr_crc=LibretroCRC,
    )

    @staticmethod
    def _header_valid(header: ROMHeader, rom: ROMFile) -> bool:
        return header.data_size == (rom.size - header.INFO.structure.size)
