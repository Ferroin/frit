# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM formats for Satellaview memory packs.

   Header layout: https://wiki.superfamicom.org/bs-x-satellaview-header
'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats._platform',
    'frit.core.rom.base',
    'frit.core.rom.convert',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'frit.core.rom.header.core',
    'frit.core.rom.header.data',
    'frit.core.rom.header.fields',
    're',
    'typing',
)

import re

from typing import TYPE_CHECKING

from .snes import SNESRAHash, SWCHeader
from .._platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM, HeaderROM, convert_strip_header
from ...rom.hash import LibRetroCRC
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, ValidationStatus
from ...rom.header.fields import FieldType, HeaderFieldMeta

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary

# No reset vector constraint: packs can contain data or BS-X bytecode.
SATELLAVIEW_HEADER_REGEX: Final = re.compile(
    rb'.{38}(?:[\x10\x20\x30\x40\x50\x60\x70\x80\x90\xa0\xb0\xc0]'
    rb'[\x08\x10\x18\x20\x28\x30\x38\x40\x48\x50\x58\x60\x68\x70\x78'
    rb'\x80\x88\x90\x98\xa0\xa8\xb0\xb8\xc0\xc8\xd0\xd8\xe0\xe8\xf0\xf8]'
    rb'|\xff\xff|\x00\x00)[\x20\x21\x30\x31]'
    rb'[\x00\x10\x20\x30\x80\x90\xa0\xb0][\x33\xff].{37}', re.DOTALL,
)


def _parse_title(header: BaseHeader) -> str:
    '''Decode the Shift-JIS title, replacing damaged byte sequences.'''
    return header.fields.get_value(bytes, 'Title').rstrip(b'\x00\xff').decode('shift_jis', errors='replace').rstrip()


def _parse_date(header: BaseHeader, field: str, shift: int) -> int | None:
    '''Parse a date component, leaving erased or unset values unspecified.'''
    value = header.fields.get_value(int, field)
    return None if value in (0, 0xff) else value >> shift


def _validate_map_mode(value: str, header: BaseHeader, _file: ROBinary) -> ValidationStatus:
    '''Check the mapping against the candidate header location.'''
    assert isinstance(header, FixedHeader)
    expected = 'HiROM' if header.offset in (0xffb0, 0x101b0) else 'LoROM'
    return (value == expected, '' if value == expected else 'Map mode disagrees with header location')


class SatellaviewHeader(
    FixedHeader,
    name='Satellaview memory pack header',
    regex=SATELLAVIEW_HEADER_REGEX,
    offset=(0x101b0, 0xffb0, 0x81b0, 0x7fb0),
    fields=(
        HeaderFieldMeta(name='Maker Code', type=FieldType.FIXED_STRING, size=2),
        HeaderFieldMeta(name='Program Type', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='Reserved', type=FieldType.FIXED_STRING, size=10),
        HeaderFieldMeta(name='Title', type=FieldType.FIXED_STRING, size=16),
        HeaderFieldMeta(name='Block Allocation Flags', type=FieldType.INTEGER, size=4, little_endian=True),
        HeaderFieldMeta(name='Limited Starts', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Month', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Day', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Speed and Map Mode', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Execution Type', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Marker', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Version', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Checksum Complement', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Checksum', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Exception Vectors', type=FieldType.FIXED_STRING, size=32),
    ),
    data=(
        HeaderDataMeta(name='Title', parser=_parse_title),
        HeaderDataMeta(name='Maker Code', type=bytes),
        HeaderDataMeta(name='Program Type', type=int),
        HeaderDataMeta(name='Block Allocation Flags', type=int),
        HeaderDataMeta(name='Limited Starts', type=int),
        HeaderDataMeta(name='Month', parser=lambda h: _parse_date(h, 'Month', 4)),
        HeaderDataMeta(name='Day', parser=lambda h: _parse_date(h, 'Day', 3)),
        HeaderDataMeta(name='ROM Speed',
                       parser=lambda h: 'Fast' if h.fields.get_value(int, 'Speed and Map Mode') >> 4 > 2 else 'Slow'),
        HeaderDataMeta(name='Map Mode',
                       parser=lambda h: 'HiROM' if h.fields.get_value(int, 'Speed and Map Mode') & 1 else 'LoROM',
                       validator=_validate_map_mode, must_validate=True),
        HeaderDataMeta(name='Execution Type', type=int),
        HeaderDataMeta(name='Version', type=int),
        HeaderDataMeta(name='Checksum', type=int),
        HeaderDataMeta(name='Checksum Complement', type=int),
    ),
):
    '''Downloaded-content header; checksum words and boot limits are exposed without interpretation.'''
    __slots__ = ()


class SatellaviewSWC(
    HeaderROM,
    name='Nintendo Satellaview Memory Pack Dump (SWC Header)',
    id='nintendo-satellaview-swc',
    platform=Platform.NINTENDO_SATELLAVIEW,
    media_types=(ROMMedia.CARTRIDGE,),
    ra_hash=SNESRAHash,
    lr_crc=LibRetroCRC,
    file_extensions=frozenset({'.bs', '.smc', '.swc', '.sfc'}),
    headers=(SatellaviewHeader,),
    copier_header=SWCHeader,
    file_size=FileSizeConstraint(minimum=0x8200, maximum=0x400200, alignment=0x2000, alignment_offset=0x200),
):
    '''Satellaview dump with a 512-byte SWC copier header.'''
    __slots__ = ()


class SatellaviewRaw(
    FlatROM,
    name='Nintendo Satellaview Memory Pack Dump (Raw)',
    id='nintendo-satellaview-raw',
    platform=Platform.NINTENDO_SATELLAVIEW,
    media_types=(ROMMedia.CARTRIDGE,),
    ra_hash=SNESRAHash,
    lr_crc=LibRetroCRC,
    file_extensions=frozenset({'.bs', '.smc', '.swc', '.sfc'}),
    headers=(SatellaviewHeader,),
    file_size=FileSizeConstraint(minimum=0x8000, maximum=0x400000, alignment=0x2000),
    converter=ROMConverter({'nintendo-satellaview-swc': convert_strip_header}),
):
    '''Raw Satellaview dump, including trimmed downloaded content.'''
    __slots__ = ()


Satellaview: Final = CompoundROMFormat(
    name='Nintendo Satellaview Memory Pack Dump',
    id='nintendo-satellaview',
    aliases=frozenset(),
    platform=Platform.NINTENDO_SATELLAVIEW,
    formats=(SatellaviewSWC, SatellaviewRaw),
)
