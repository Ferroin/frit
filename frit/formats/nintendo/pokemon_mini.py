# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM class for Nintendo Pokemon Mini ROMs'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.rom.base',
    'frit.rom.flat',
    'frit.rom.hash',
    'frit.rom.header.core',
    'frit.rom.header.data',
    'frit.rom.header.fields',
    're',
    'typing',
)

import re

from typing import TYPE_CHECKING

from ...rom.base import FileSizeConstraint
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta, parse_ascii, parse_decode, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta

if TYPE_CHECKING:
    from typing import Final

PKMN_MINI_HEADER_REGEX: Final = re.compile(rb'''
MN                  # Header start marker
.{162}              # Interrupt table
NINTENDO            # Copyright logo
[ -~]{4}            # Game ID
[ -~\xa1-\xdf]{1,12}\0{0,11} # Game title (ASCII or half-width katakana)
2P                  # Header end marker
[\0\xff]{18}        # Padding
''', re.VERBOSE | re.DOTALL)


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
            parser=parse_decode('shift_jis', 'Game Title'),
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
       - 4 ASCII bytes which comprise the game ID.
       - 12 bytes for a zero-padded game title. Titles of Japanese
         releases use single-byte half-width katakana (0xA1-0xDF) in
         addition to ASCII, so titles are decoded as Shift-JIS.
       - 2 ASCII bytes, always ‘2P’, which also appears to be checked
         by the system boot ROM.
       - 18 bytes of zero padding. Some homebrew images instead use 0xff
         instead of 0x00 for padding.

       This class matches on the following parts of the header:

       - ‘MN’ is found in the right place.
       - ‘NINTENDO’ is found in the right place.
       - ‘2P’ is found in the right place'''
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
    platform='Nintendo Pokemon Mini',
    headers=(
        MiniHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=0x21cf,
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
