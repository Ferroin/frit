# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Atari ST, STE, TT, and Falcon ROMs and disk images.'''

import re

from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM, HeaderROM, convert_strip_header
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta

if TYPE_CHECKING:
    from typing import Final

PLATFORM: Final = Platform.ATARI_ST

_CART_MIN_SIZE: Final = 40
_CART_MAX_SIZE: Final = 0x20000
_CART_STC_HEADER_SIZE: Final = 4
_CART_STC_SIZE: Final = _CART_MAX_SIZE + _CART_STC_HEADER_SIZE

_STC_DUMMY_HEADER_REGEX: Final = re.compile(rb'.{4}', re.DOTALL)

_CART_MAGIC_APP: Final = 0xabcdef42
_CART_MAGIC_DIAG: Final = 0xfa52235f

_CART_HEADER_REGEX: Final = re.compile(rb'''
(?:\xab\xcd\xef\x42|\xfa\x52\x23\x5f)  # Application or diagnostic cartridge magic
''', re.VERBOSE | re.DOTALL)


def _parse_cart_type(header: BaseHeader) -> str:
    '''Return the Atari ST cartridge type from its 32-bit magic word.'''
    magic = header.fields.get_value(int, 'Magic')
    return 'Application' if magic == _CART_MAGIC_APP else 'Diagnostic'


class AtariSTCartHeader(
    FixedHeader,
    name='Atari ST Cartridge Header',
    regex=_CART_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Magic',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Cartridge Type',
            parser=_parse_cart_type,
        ),
    ),
):
    '''4-byte signature header at the start of an Atari ST cartridge ROM.'''
    __slots__ = ()


class AtariSTCartRaw(
    FlatROM,
    name='Atari ST Raw Cartridge Dump',
    id='atari-st-cart-raw',
    file_extensions=frozenset({
        '.img',
        '.rom',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(AtariSTCartHeader,),
    file_size=FileSizeConstraint(
        minimum=_CART_MIN_SIZE,
        maximum=_CART_MAX_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'atari-st-cart-stc': convert_strip_header,
    }),
):
    '''Class for raw Atari ST cartridge ROM dumps up to 128 KiB.'''
    __slots__ = ()


class AtariSTCartSTCDummyHeader(
    FixedHeader,
    name='Atari ST STC Header',
    regex=_STC_DUMMY_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Dummy Header',
            type=FieldType.FIXED_STRING,
            size=_CART_STC_HEADER_SIZE,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Dummy Header',
            type=bytes,
        ),
    ),
):
    '''4-byte dummy prefix prepended to 128 KiB Atari ST STC cartridge images.'''
    __slots__ = ()


class AtariSTCartSTCMagicHeader(
    FixedHeader,
    name='Atari ST Cartridge Header',
    regex=_CART_HEADER_REGEX,
    offset=_CART_STC_HEADER_SIZE,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Magic',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Cartridge Type',
            parser=_parse_cart_type,
        ),
    ),
):
    '''4-byte signature header following the 4-byte STC prefix.'''
    __slots__ = ()


class AtariSTCartSTC(
    HeaderROM,
    name='Atari ST Cartridge Dump (STC)',
    id='atari-st-cart-stc',
    file_extensions=frozenset({
        '.stc',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    copier_header=AtariSTCartSTCDummyHeader,
    headers=(AtariSTCartSTCDummyHeader, AtariSTCartSTCMagicHeader),
    file_size=FileSizeConstraint(
        minimum=_CART_STC_SIZE,
        maximum=_CART_STC_SIZE,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for 128 KiB Atari ST cartridge ROM dumps with a 4-byte STC header.'''
    __slots__ = ()


ATARI_ST_CART: Final = CompoundROMFormat(
    name='Atari ST Cartridge Dump',
    id='atari-st-cart',
    aliases=frozenset(),
    platform=PLATFORM,
    formats=(
        AtariSTCartSTC,
        AtariSTCartRaw,
    ),
)

ATARI_ST: Final = CompoundROMFormat(
    name='Atari ST ROM',
    id='atari-st',
    aliases=frozenset(),
    platform=PLATFORM,
    formats=(
        AtariSTCartSTC,
        AtariSTCartRaw,
    ),
)

#: The formats provided by this module.
FORMATS: Final = (
    ATARI_ST,
    ATARI_ST_CART,
    AtariSTCartRaw,
    AtariSTCartSTC,
)
