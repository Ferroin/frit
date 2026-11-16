# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Mattel Intellivision ROMs in the Intellicart and Cuttle Cart 3 image formats.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'binascii',
    'frit.core.formats._platform',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'frit.core.rom.header.core',
    'frit.core.rom.header.data',
    'frit.core.rom.header.fields',
    'frit.core.types.frozen',
    'os',
    're',
    'typing',
)

import binascii
import os
import re

from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.frozen import frozendict

if TYPE_CHECKING:
    from typing import Final

    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary

INTELLICART_HEADER_REGEX: Final = re.compile(rb'\xa8..', re.DOTALL)
CUTTLE_CART_3_HEADER_REGEX: Final = re.compile(rb'[\x41\x61]..', re.DOTALL)

# Size of the header, which holds the auto-baud byte, the number of
# segments, and its complement.
_HEADER_SIZE: Final = 0x03

# Size of the attribute table, the fine address table, and the CRC-16
# that covers both.
_ATTRIBUTE_TABLE_SIZE: Final = 0x10
_FINE_ADDRESS_TABLE_SIZE: Final = 0x20
_TABLES_SIZE: Final = _ATTRIBUTE_TABLE_SIZE + _FINE_ADDRESS_TABLE_SIZE + 2

# Number of 2048 word blocks described by the tables, each of which is
# divided into 8 pages of 256 words for the fine address table.
_BLOCKS: Final = 32
_BLOCK_SHIFT: Final = 11
_PAGE_SHIFT: Final = 8

# Size in bytes of the start and end page numbers of a segment, and of a
# CRC-16.
_SEGMENT_RANGE_SIZE: Final = 2
_CRC_SIZE: Final = 2

# Size in bytes of each word of a segment.
_WORD_SIZE: Final = 2

# Initial value of the CRC-16 (CCITT polynomial, not reflected) used for
# segments and tables.
_CRC_INIT: Final = 0xffff

# Attribute flags, in the order in which they are reported.
_ATTRIBUTES: Final = (
    (0x1, 'R'),
    (0x2, 'W'),
    (0x4, 'N'),
    (0x8, 'B'),
)

# Auto-baud bytes of the two modes of the Cuttle Cart 3.
_CUTTLE_CART_3_MODES: Final = frozendict({
    0x41: 'Standard',
    0x61: 'Advanced',
})


def _crc16(data: bytes) -> int:
    '''Compute the CRC-16 used by the format.'''
    return binascii.crc_hqx(data, _CRC_INIT)


def _validate_segment_count(count: int, header: BaseHeader, _file: ROBinary) -> ValidationStatus:
    '''Validate the number of segments against its one's complement.'''
    if count ^ header.fields.get_value(int, 'Segment Count Complement') == 0xff:
        return (True, '')

    return (False, 'Segment count does not match its complement')


def _walk_segments(header: BaseHeader, file: ROBinary) -> tuple[list[str], int | None, str]:
    '''Walk the segments that follow the header.

       Returns the address ranges of the segments that could be read,
       the offset following the last segment, or None if not all of
       them could be read, and a description of the first problem
       found, which is empty if there is none.'''
    segments: list[str] = []
    pos = _HEADER_SIZE
    error = ''

    for _ in range(header.fields.get_value(int, 'Segment Count')):
        file.seek(pos, os.SEEK_SET)
        raw = file.read(_SEGMENT_RANGE_SIZE)

        if len(raw) < _SEGMENT_RANGE_SIZE:
            return (segments, None, f'Truncated segment at {pos:#x}')

        if raw[1] < raw[0]:
            return (segments, None, f'Segment ends before it starts at {pos:#x}')

        lo = raw[0] << _PAGE_SHIFT
        hi = (raw[1] + 1) << _PAGE_SHIFT
        size = _SEGMENT_RANGE_SIZE + (hi - lo) * _WORD_SIZE
        raw += file.read(size - _SEGMENT_RANGE_SIZE + _CRC_SIZE)

        if len(raw) < size + _CRC_SIZE:
            return (segments, None, f'Truncated segment at {pos:#x}')

        segments.append(f'${lo:04X}-${hi - 1:04X}')

        if not error and _crc16(raw[:size]) != int.from_bytes(raw[size:], 'big'):
            error = f'CRC-16 mismatch in segment at {pos:#x}'

        pos += size + _CRC_SIZE

    return (segments, pos, error)


def _read_tables(header: BaseHeader, file: ROBinary) -> bytes | None:
    '''Read the attribute and fine address tables and their CRC-16, if all segments can be read.'''
    pos = _walk_segments(header, file)[1]

    if pos is None:
        return None

    file.seek(pos, os.SEEK_SET)

    return file.read(_TABLES_SIZE)


def _parse_segments(header: BaseHeader, file: ROBinary) -> list[str]:
    '''Parse the address ranges of the segments.'''
    return _walk_segments(header, file)[0]


def _validate_segments(_segments: list[str], header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the address ranges and CRC-16 values of the segments.'''
    error = _walk_segments(header, file)[2]

    return (not error, error)


def _parse_memory_map(header: BaseHeader, file: ROBinary) -> list[str]:
    '''Parse the address ranges with attributes from the attribute and fine address tables.

       Each entry is an inclusive address range followed by the flags
       of its attributes: R (readable), W (writable), N (narrow, 8-bit),
       and B (bank-switched).'''
    tables = _read_tables(header, file)
    ret: list[str] = []

    if tables is None or len(tables) < _TABLES_SIZE:
        return ret

    for i in range(_BLOCKS):
        attr = 0xf & (tables[i >> 1] >> ((i & 1) * 4))
        fine = tables[_ATTRIBUTE_TABLE_SIZE + ((i >> 1) | ((i & 1) << 4))]
        lo = (fine >> 4) & 0x7
        hi = (fine & 0x7) + 1

        if attr and lo < hi:
            flags = ''.join(map(lambda x: x[1] if attr & x[0] else '', _ATTRIBUTES))
            start = (i << _BLOCK_SHIFT) + (lo << _PAGE_SHIFT)
            end = (i << _BLOCK_SHIFT) + (hi << _PAGE_SHIFT) - 1
            ret.append(f'${start:04X}-${end:04X} {flags}')

    return ret


def _validate_memory_map(_memory_map: list[str], header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the fine address ranges and the CRC-16 of the attribute and fine address tables.'''
    tables = _read_tables(header, file)

    if tables is None:
        return (None, '')

    if len(tables) < _TABLES_SIZE:
        return (False, 'Truncated attribute tables')

    for i in range(_BLOCKS):
        fine = tables[_ATTRIBUTE_TABLE_SIZE + i]

        if (fine & 0x7) + 1 < (fine >> 4) & 0x7:
            return (False, 'Fine address range ends before it starts')

    if _crc16(tables[:-_CRC_SIZE]) != int.from_bytes(tables[-_CRC_SIZE:], 'big'):
        return (False, 'CRC-16 mismatch in attribute tables')

    return (True, '')


def _parse_mode(header: BaseHeader) -> str:
    '''Parse the mode of the Cuttle Cart 3 from the auto-baud byte.'''
    return _CUTTLE_CART_3_MODES[header.fields.get_value(bytes, 'Auto-Baud Byte')[0]]


_FIELDS: Final = (
    HeaderFieldMeta(
        name='Auto-Baud Byte',
        type=FieldType.FIXED_STRING,
        size=1,
    ),
    HeaderFieldMeta(
        name='Segment Count',
        type=FieldType.INTEGER,
        size=1,
    ),
    HeaderFieldMeta(
        name='Segment Count Complement',
        type=FieldType.INTEGER,
        size=1,
    ),
)

_DATA: Final = (
    HeaderDataMeta(
        name='Auto-Baud Byte',
        type=bytes,
        validator=validate_via_header_regex,
        must_validate=True,
    ),
    HeaderDataMeta(
        name='Segment Count',
        type=int,
        validator=_validate_segment_count,
        must_validate=True,
    ),
    HeaderDataMeta(
        name='Segments',
        parser=_parse_segments,
        validator=_validate_segments,
    ),
    HeaderDataMeta(
        name='Memory Map',
        parser=_parse_memory_map,
        validator=_validate_memory_map,
    ),
)


class IntellicartHeader(
    FixedHeader,
    name='Intellicart image header',
    regex=INTELLICART_HEADER_REGEX,
    offset=0,
    required=True,
    fields=_FIELDS,
    data=_DATA,
):
    '''Class for the headers of Intellicart images.

       The header consists of an auto-baud byte, which identifies the
       device that the image is meant for, the number of segments, and
       the one's complement of that number. It is followed by:

       - the segments, each of which consists of the upper bytes of its
         first and last address, the big-endian 16-bit words that it
         holds from the first address up to the end of the last 256 word
         page, and a big-endian CRC-16 of all of these;
       - a 16 byte attribute table holding 4 bits of attributes (readable,
         writable, narrow, and bank-switched) for each 2048 word block of
         the address space;
       - a 32 byte fine address table holding the range of 256 word pages
         of each block that the attributes apply to;
       - a big-endian CRC-16 of both tables.

       The CRC-16 values use the CCITT polynomial with an initial value
       of 0xFFFF. Any data after the tables, such as the metadata tags
       written by the tools of jzIntv, is ignored.

       Only the header itself is stored in this header. The segments and
       the tables are read from the file when they are parsed.

       The auto-baud byte must be present, and the number of segments
       must match its complement, for the class to recognize the header.
       The address ranges and CRC-16 values of the segments and of the
       tables are additionally validated.

       The auto-baud byte of these images is 0xA8.'''
    __slots__ = ()


class CuttleCart3Header(
    FixedHeader,
    name='Cuttle Cart 3 image header',
    regex=CUTTLE_CART_3_HEADER_REGEX,
    offset=0,
    required=True,
    fields=_FIELDS,
    data=(
        *_DATA,
        HeaderDataMeta(
            name='Mode',
            parser=_parse_mode,
        ),
    ),
):
    '''Class for the headers of Cuttle Cart 3 images.

       These have the same layout and validation as the headers of
       Intellicart images, as documented for IntellicartHeader, except
       that the auto-baud byte is 0x41 for images for the standard mode
       of the Cuttle Cart 3, and 0x61 for images for its advanced mode,
       which is reported as the mode of the image.'''
    __slots__ = ()


class Intellicart(
    FlatROM,
    name='Mattel Intellivision Intellicart Image',
    id='mattel-intellivision-intellicart',
    aliases=frozenset({
        'intellicart',
    }),
    file_extensions=frozenset({
        '.rom',
    }),
    platform=Platform.MATTEL_INTELLIVISION,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(
        minimum=_HEADER_SIZE + _TABLES_SIZE,
    ),
    headers=(
        IntellicartHeader,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Mattel Intellivision ROMs in the Intellicart image format.

       These consist of a header starting with the auto-baud byte 0xA8,
       followed by segments of the ROM with their addresses, and by
       tables describing how the address space of the cartridge is
       mapped, as documented for IntellicartHeader.'''
    __slots__ = ()


class CuttleCart3(
    FlatROM,
    name='Mattel Intellivision Cuttle Cart 3 Image',
    id='mattel-intellivision-cuttle-cart-3',
    aliases=frozenset({
        'cuttle-cart-3',
        'cc3',
    }),
    file_extensions=frozenset({
        '.rom',
    }),
    platform=Platform.MATTEL_INTELLIVISION,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(
        minimum=_HEADER_SIZE + _TABLES_SIZE,
    ),
    headers=(
        CuttleCart3Header,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Mattel Intellivision ROMs in the Cuttle Cart 3 image format.

       These use the layout of Intellicart images, but start with the
       auto-baud byte 0x41 or 0x61 instead, as documented for
       CuttleCart3Header.'''
    __slots__ = ()
