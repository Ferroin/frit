# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM class for Nintendo Pokémon Mini ROMs'''

from __future__ import annotations

from struct import Struct
from typing import TYPE_CHECKING

from ..base import RAMD5, FlatHeaderROM, FormatInfo, HeaderFieldInfo, HeaderInfo, LibretroCRC, ROMHeader, parse_decode, validate_magic_number

if TYPE_CHECKING:
    from ...file import ROMFile


class MiniHeader(ROMHeader):
    '''Class for Pokémon Mini ROM headers.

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
    INFO = HeaderInfo(
        name='Pokémon Mini cartridge header',
        offset=0x2100,
        required=True,
        structure=Struct('>2s162s8s4s12s2s18s'),
        fields=(
            HeaderFieldInfo(
                name='PM Marker',
                validate=validate_magic_number(b'MN'),
                must_validate=True,
            ),
            HeaderFieldInfo(name='Interrupt Table'),
            HeaderFieldInfo(
                name='Nintendo Logo',
                validate=validate_magic_number(b'NINTENDO'),
                must_validate=True,
            ),
            HeaderFieldInfo(
                name='Game ID',
                parse=parse_decode('ascii'),
            ),
            HeaderFieldInfo(
                name='Game Title',
                parse=parse_decode('ascii'),
            ),
            HeaderFieldInfo(
                name='2P Marker',
                validate=validate_magic_number(b'2P'),
                must_validate=True,
            ),
            HeaderFieldInfo(name='Padding'),
        ),
        title_field='Game Title',
        version_field=None,
        rom_size_field=None,
    )


class PokemonMini(FlatHeaderROM):
    '''Class for Pokémon Mini format ROMs.

       All Pokémon Mini ROMs include an internal ROM header 208 bytes
       in size starting at address 0x2100 within the ROM file (this
       strange offset is a side-effect of the equally strange memory
       map the hardware uses).

       This, in turn, means that they have to be at least 0x21CF bytes
       in size to be valid.'''
    INFO = FormatInfo(
        name='Nintendo Pokémon Mini Cartridge Dump',
        id='pkmn-mini',
        file_extensions=frozenset({
            '.mini',
            '.min',
        }),
        preferred_file_extension='.mini',
        bin_valid=False,
        platform='Nintendo Pokémon Mini',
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
