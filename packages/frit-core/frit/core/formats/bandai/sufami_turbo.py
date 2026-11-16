# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Bandai Sufami Turbo mini-cartridge dumps.

   Header layout and memory limits:
   https://problemkaputt.de/fullsnes.htm#snescartsufamiturboromramheaders

   BIOS ROMs and combined BIOS/game images are not mini-cartridge dumps.
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats._platform',
    'frit.core.formats.nintendo.snes',
    'frit.core.rom.base',
    'frit.core.rom.convert',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'frit.core.rom.header.core',
    'frit.core.rom.header.data',
    'frit.core.rom.header.fields',
    'frit.core.util',
    're',
    'typing',
)

import re

from typing import TYPE_CHECKING, cast

from .._platform import Platform
from ..nintendo.snes import SNESRAHash
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM, HeaderROM, convert_strip_header
from ...rom.hash import LibRetroCRC
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, parse_decode
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...util import file_size

if TYPE_CHECKING:
    from typing import Final

    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary

_SIZE_UNIT: Final = 128 * 1024
_PLATFORM: Final = Platform.BANDAI_SUFAMI_TURBO
_VECTORS: Final = ('Entry Point', 'NMI Vector', 'IRQ Vector', 'COP Vector', 'BRK Vector', 'ABT Vector')


def _validate_location(_magic: bytes, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Require the internal header to follow the copier header, when present.'''
    return (cast(FixedHeader, header).offset == file_size(file) % _SIZE_UNIT, 'Incorrect cartridge header location')


def _parse_rom_size(header: BaseHeader) -> int:
    return header.fields.get_value(int, 'ROM Size') * _SIZE_UNIT


def _validate_rom_size(size: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    return (size == file_size(file) - cast(FixedHeader, header).offset, 'ROM size differs from the file size')


def _parse_sram_size(header: BaseHeader) -> int:
    return header.fields.get_value(int, 'SRAM Size') * 2048


class SufamiTurboHeader(
    FixedHeader,
    name='Sufami Turbo cartridge header',
    offset=(0, 0x200),
    regex=re.compile(rb'BANDAI SFC-ADX..(?!SFC-ADX BACKUP).{48}', re.DOTALL),
    fields=(
        HeaderFieldMeta(name='Magic Number', type=FieldType.FIXED_STRING, size=14),
        HeaderFieldMeta(name='Reserved 1', type=FieldType.FIXED_STRING, size=2),
        HeaderFieldMeta(name='Title', type=FieldType.FIXED_STRING, size=14),
        HeaderFieldMeta(name='Reserved 2', type=FieldType.FIXED_STRING, size=2),
    ) + tuple(
        HeaderFieldMeta(name=name, type=FieldType.INTEGER, size=2, little_endian=True) for name in _VECTORS
    ) + (
        HeaderFieldMeta(name='Reserved 3', type=FieldType.FIXED_STRING, size=4),
        HeaderFieldMeta(name='Game ID', type=FieldType.INTEGER, size=3, little_endian=True),
        HeaderFieldMeta(name='Series Index', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='ROM Speed', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Features', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='ROM Size', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='SRAM Size', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Reserved 4', type=FieldType.FIXED_STRING, size=8),
    ),
    data=(
        HeaderDataMeta(name='Magic Number', type=bytes, validator=_validate_location, must_validate=True),
        HeaderDataMeta(name='Title', parser=parse_decode('shift_jis', 'Title')),
    ) + tuple(HeaderDataMeta(name=name, type=int) for name in _VECTORS) + (
        HeaderDataMeta(name='Game ID', type=int),
        HeaderDataMeta(name='Series Index', type=int),
        HeaderDataMeta(name='ROM Speed', type=int),
        HeaderDataMeta(name='Features', type=int),
        HeaderDataMeta(name='ROM Size', parser=_parse_rom_size, validator=_validate_rom_size, size_check=True),
        HeaderDataMeta(name='SRAM Size', parser=_parse_sram_size),
    ),
):
    '''The 64-byte game header at ROM offset zero, optionally after a copier header.

       Only the BIOS signature and header location are required for detection.
       Titles are decoded as Shift-JIS, including single-byte Japanese text.
       Vectors are little-endian addresses in bank 0x20. The three-byte game
       ID is exposed as a little-endian integer. Speed and feature bytes
       remain numeric because not all feature values have known meanings.
       ROM size disagreement is reported without preventing parsing.
    '''
    __slots__ = ()


class SufamiTurboCopierHeader(
    FixedHeader,
    name='Sufami Turbo copier header',
    offset=0,
    regex=re.compile(rb'.{512}', re.DOTALL),
    fields=(HeaderFieldMeta(name='Copier Data', type=FieldType.FIXED_STRING, size=512),),
    data=(HeaderDataMeta(name='Copier Data', type=bytes),),
):
    '''An opaque 512-byte copier prefix; its contents are not required to identify the cartridge.'''
    __slots__ = ()


class SufamiTurboHeadered(
    HeaderROM,
    name='Bandai Sufami Turbo Cartridge Dump (Copier Header)',
    id='bandai-sufami-turbo-copier',
    aliases=frozenset({'sufami-turbo-copier'}),
    platform=_PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    file_extensions=frozenset({'.st', '.sfc', '.smc', '.fig', '.swc'}),
    headers=(SufamiTurboHeader,),
    copier_header=SufamiTurboCopierHeader,
    file_size=FileSizeConstraint(
        minimum=_SIZE_UNIT + 512, maximum=1024 * 1024 + 512, alignment=_SIZE_UNIT, alignment_offset=512,
    ),
    ra_hash=SNESRAHash,
    lr_crc=LibRetroCRC,
):
    '''Mini-cartridge dump preceded by a 512-byte copier header.'''
    __slots__ = ()


class SufamiTurboRaw(
    FlatROM,
    name='Bandai Sufami Turbo Cartridge Dump (Raw)',
    id='bandai-sufami-turbo-raw',
    aliases=frozenset({'sufami-turbo-raw'}),
    platform=_PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    file_extensions=SufamiTurboHeadered.META.file_extensions,
    headers=(SufamiTurboHeader,),
    file_size=FileSizeConstraint(minimum=_SIZE_UNIT, maximum=1024 * 1024, alignment=_SIZE_UNIT),
    ra_hash=SNESRAHash,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({'bandai-sufami-turbo-copier': convert_strip_header}),
):
    '''Raw mini-cartridge dump, without BIOS data or a copier header.'''
    __slots__ = ()


SUFAMI_TURBO: Final = CompoundROMFormat(
    name='Bandai Sufami Turbo Cartridge Dump',
    id='bandai-sufami-turbo',
    aliases=frozenset({'sufami-turbo'}),
    platform=_PLATFORM,
    formats=(SufamiTurboHeadered, SufamiTurboRaw),
)
