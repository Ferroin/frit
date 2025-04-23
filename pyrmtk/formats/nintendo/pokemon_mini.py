# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM class for Nintendo Pokemon Mini ROMs'''

from __future__ import annotations

from typing import TYPE_CHECKING

from ..base import RAMD5, FlatHeaderROM, FormatInfo, LibretroCRC
from ..header import HeaderDataMeta, HeaderFieldMeta, HeaderMeta, ROMHeader, parse_decode, validate_magic_number

if TYPE_CHECKING:
    from ...file import ROMFile


class MiniHeader(ROMHeader):
    '''Class for Pokemon Mini ROM headers.

       The ROM header for these is inherent to the cartridge data format
       itself, not something added by external tools.

       The header is 208 bytes in length and consists of:

       - 2 ASCII bytes spelling 'MN'.
       - 162 bytes of machine code, which comprise the interrupt
         table. Each interrupt vector is six bytes, corresponding
         to one MOV U instrunction and one JMPW instruction. Only the
         first one is guaranteed to be valid though (because it’s the
         reset vector).
       - 8 ASCII bytes spelling 'NINTENDO', which appears to be checked
         by the system boot ROM.
       - 4 ASCII bytes which comprise the game ID.
       - 12 bytes for a zero-padded game title.
       - 2 ASCII bytes, always ‘2P’, which also appears to be checked
         by the system boot ROM.
       - 18 bytes of zero padding. Some homebrew images instead us 0xff
         instead of 0x00 for padding.

       This class matches on the following parts of the header:

       - ‘MN’ is found in the right place.
       - ‘NINTENDO’ is found in the right place.
       - ‘2P’ is found in the right place'''
    META = HeaderMeta(
        name='Pokemon Mini cartridge header',
        offset=0x2100,
        size=0xD0,
        little_endian=False,
        required=True,
        fields=(
            HeaderFieldMeta(
                name='PM Marker',
                fmt='2s',
            ),
            HeaderFieldMeta(
                name='Interrupt Table',
                fmt='162s',
            ),
            HeaderFieldMeta(
                name='Nintendo Logo',
                fmt='8s',
            ),
            HeaderFieldMeta(
                name='Game ID',
                fmt='4s',
            ),
            HeaderFieldMeta(
                name='Game Title',
                fmt='12s',
            ),
            HeaderFieldMeta(
                name='2P Marker',
                fmt='2s',
            ),
            HeaderFieldMeta(
                name='Padding',
                fmt='18s',
            ),
        ),
        data=(
            HeaderDataMeta(
                name='PM Marker',
                validate=validate_magic_number(b'MN'),
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Nintendo Logo',
                validate=validate_magic_number(b'NINTENDO'),
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Game ID',
                parse=parse_decode('ascii', 'Game ID'),
            ),
            HeaderDataMeta(
                name='Game Title',
                parse=parse_decode('ascii', 'Game Title'),
            ),
            HeaderDataMeta(
                name='2P Marker',
                validate=validate_magic_number(b'2P'),
                must_validate=True,
            ),
        ),
    )


class PokemonMini(FlatHeaderROM):
    '''Class for Pokemon Mini format ROMs.

       All Pokemon Mini ROMs include an internal ROM header 208 bytes
       in size starting at address 0x2100 within the ROM file (this
       strange offset is a side-effect of the equally strange memory
       map the hardware uses).

       This, in turn, means that they have to be at least 0x21CF bytes
       in size to be valid.'''
    META = FormatInfo(
        name='Nintendo Pokemon Mini Cartridge Dump',
        id='nintendo-pokemon-mini',
        aliases=frozenset({
            'pkmn-mini',
        }),
        file_extensions=frozenset({
            '.mini',
            '.min',
        }),
        preferred_file_extension='.mini',
        bin_valid=False,
        platform='Nintendo Pokemon Mini',
        minimum_size=0x21cf,
        headers=(
            MiniHeader,
        ),
        ra_hash=RAMD5,
        lr_crc=LibretroCRC,
    )

    @staticmethod
    def _header_valid(header: ROMHeader, rom: ROMFile) -> bool:
        '''Header validity is an implicit part of the checks done when loading the header.'''
        return True
