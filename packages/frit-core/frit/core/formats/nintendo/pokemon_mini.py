# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM class for Nintendo Pokemon Mini ROMs'''

import re

from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, parse_ascii, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta

if TYPE_CHECKING:
    from typing import Final

PKMN_MINI_HEADER_REGEX: Final = re.compile(rb'''
MN                  # Header start marker
.{162}              # Interrupt table
NINTENDO            # Copyright logo
[ -~]{2}([ -~]{2}|[ -~]\0|\0{2}) # Game ID (last 2 bytes may be NUL padding)
[ -~\xa1-\xdf]{1,12}[\0\xff]{0,11} # Game title (ASCII or half-width katakana, padded with NUL or 0xFF)
2P                  # Header end marker
[\0\xff]{18}        # Padding
''', re.VERBOSE | re.DOTALL)


def _parse_game_title(header: BaseHeader) -> str:
    '''Parse the game title from a Pokemon Mini header.

       Trailing NUL and 0xFF padding is removed, and the remainder is
       decoded as Shift-JIS to support half-width katakana titles.'''
    return header.fields.get_value(bytes, 'Game Title').rstrip(b'\0\xff').decode('shift_jis').rstrip()


class MiniHeader(
    FixedHeader,
    name='Pokemon Mini cartridge header',
    regex=PKMN_MINI_HEADER_REGEX,
    offset=0x2100,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='PM Marker',
            type=FieldType.FIXED_STRING,
            size=2,
        ),
        HeaderFieldMeta(
            name='Interrupt Table',
            type=FieldType.FIXED_STRING,
            size=162,
        ),
        HeaderFieldMeta(
            name='Nintendo Logo',
            type=FieldType.FIXED_STRING,
            size=8,
        ),
        HeaderFieldMeta(
            name='Game ID',
            type=FieldType.FIXED_STRING,
            size=4,
        ),
        HeaderFieldMeta(
            name='Game Title',
            type=FieldType.FIXED_STRING,
            size=12,
        ),
        HeaderFieldMeta(
            name='2P Marker',
            type=FieldType.FIXED_STRING,
            size=2,
        ),
        HeaderFieldMeta(
            name='Padding',
            type=FieldType.FIXED_STRING,
            size=18,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='PM Marker',
            type=bytes,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Nintendo Logo',
            type=bytes,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Game ID',
            parser=parse_ascii('Game ID'),
        ),
        HeaderDataMeta(
            name='Game Title',
            parser=_parse_game_title,
        ),
        HeaderDataMeta(
            name='2P Marker',
            type=bytes,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
    ),
):
    '''Class for Pokemon Mini ROM headers.

       The ROM header for these is inherent to the cartridge data format
       itself, not something added by external tools.

       The header is 208 bytes in length and consists of:

       - 2 ASCII bytes spelling 'MN'.
       - 162 bytes of machine code, which comprise the interrupt
         table. Each interrupt vector is six bytes, corresponding
         to one MOV U instruction and one JMPW instruction. Only the
         first one is guaranteed to be valid though (because it’s the
         reset vector).
       - 8 ASCII bytes spelling 'NINTENDO', which appears to be checked
         by the system boot ROM.
       - 4 ASCII bytes which comprise the game ID. Some homebrew images
         use a 2 or 3 character ID padded with NUL bytes.
       - 12 bytes for a zero-padded game title. Some homebrew images pad
         the title with 0xFF instead of 0x00. Titles of Japanese
         releases use single-byte half-width katakana (0xA1-0xDF) in
         addition to ASCII, so titles are decoded as Shift-JIS.
       - 2 ASCII bytes, always ‘2P’, which also appears to be checked
         by the system boot ROM.
       - 18 bytes of zero padding. Some homebrew images instead use 0xff
         instead of 0x00 for padding.

       This class matches on the following parts of the header:

       - ‘MN’ is found in the right place.
       - ‘NINTENDO’ is found in the right place.
       - The game ID holds printable ASCII characters, with its last two
         bytes optionally null padding.
       - The game title holds 1 to 12 printable ASCII or half-width
         katakana characters, padded with null or 0xff bytes.
       - ‘2P’ is found in the right place.
       - The padding is made of null or 0xff bytes.'''
    __slots__ = ()


class PokemonMini(
    FlatROM,
    name='Nintendo Pokemon Mini Cartridge Dump',
    id='nintendo-pokemon-mini',
    aliases=frozenset({
        'pkmn-mini',
    }),
    file_extensions=frozenset({
        '.mini',
        '.min',
    }),
    platform=Platform.NINTENDO_POKEMON_MINI,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        MiniHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=0x21d0,
        maximum=2 * 1024 * 1024,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Pokemon Mini format ROMs.

       All Pokemon Mini ROMs include an internal ROM header 208 bytes
       in size starting at address 0x2100 within the ROM file (this
       strange offset is a side-effect of the equally strange memory
       map the hardware uses).

       This, in turn, means that they have to be at least 0x21D0 bytes
       in size to be valid.'''
    __slots__ = ()


#: The formats provided by this module.
FORMATS: Final = (
    PokemonMini,
)
