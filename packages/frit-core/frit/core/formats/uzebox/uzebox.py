# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM class for Uzebox ROMs in UZE format.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats._platform',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'frit.core.rom.header.core',
    'frit.core.rom.header.data',
    'frit.core.rom.header.fields',
    'frit.core.types.frozen',
    'frit.core.util',
    'os',
    're',
    'typing',
    'zlib',
)

import os
import re
import zlib

from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, validate_not_unknown, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.frozen import frozendict
from ...util import file_size

if TYPE_CHECKING:
    from collections.abc import Callable
    from typing import Final

    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary

UZE_HEADER_REGEX: Final = re.compile(rb'UZEBOX.{506}', re.DOTALL)

_HEADER_SIZE: Final = 512

_TARGETS: Final = frozendict({
    0x00: 'ATmega644',
    0x01: 'ATmega1284',
})


def _parse_target(header: BaseHeader) -> str:
    '''Parse the microcontroller that the program targets.'''
    b = header.fields.get_value(int, 'Target')

    return _TARGETS.get(b, f'Unknown ({b:#04x})')


def _parse_text(field: str) -> Callable[[BaseHeader], str]:
    '''Factory function for creating parsing functions for zero-terminated text fields.'''
    def f(header: BaseHeader) -> str:
        return header.fields.get_value(bytes, field).split(b'\0', 1)[0].decode('ascii', errors='replace').strip()

    return f


def _validate_program_size(size: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the file holds all of the program.

       The program may be followed by other data that it depends on,
       so the file is allowed to be larger than the program.'''
    if size == 0:
        return (False, 'Header indicates zero program size')

    actual = file_size(file) - _HEADER_SIZE

    if actual >= size:
        return (True, '')

    return (False, f'Actual program size {actual}')


def _validate_crc32(crc: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the CRC32 of the program, which does not cover the header or any data after the program.'''
    file.seek(_HEADER_SIZE, os.SEEK_SET)
    actual = zlib.crc32(file.read(header.fields.get_value(int, 'Program Size')))

    if actual == crc:
        return (True, '')

    return (False, f'Actual CRC32 {actual:#010x}')


class UzeboxHeader(
    FixedHeader,
    name='UZE file header',
    regex=UZE_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Marker',
            type=FieldType.FIXED_STRING,
            size=6,
        ),
        HeaderFieldMeta(
            name='Header Version',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Target',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Program Size',
            type=FieldType.INTEGER,
            size=4,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Year',
            type=FieldType.INTEGER,
            size=2,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Name',
            type=FieldType.FIXED_STRING,
            size=32,
        ),
        HeaderFieldMeta(
            name='Author',
            type=FieldType.FIXED_STRING,
            size=32,
        ),
        HeaderFieldMeta(
            name='Icon',
            type=FieldType.FIXED_STRING,
            size=256,
        ),
        HeaderFieldMeta(
            name='CRC32',
            type=FieldType.INTEGER,
            size=4,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Supported Peripherals',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Description',
            type=FieldType.FIXED_STRING,
            size=64,
        ),
        HeaderFieldMeta(
            name='Default Peripherals',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='JAMMA Options',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Dependency Size',
            type=FieldType.INTEGER,
            size=4,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='SPI RAM Banks',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='SD Timing',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='UART',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Video',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Reserved',
            type=FieldType.FIXED_STRING,
            size=99,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Marker',
            type=bytes,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Header Version',
            type=int,
        ),
        HeaderDataMeta(
            name='Target',
            parser=_parse_target,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='Program Size',
            validator=_validate_program_size,
            size_check=True,
        ),
        HeaderDataMeta(
            name='Year',
            type=int,
        ),
        HeaderDataMeta(
            name='Name',
            parser=_parse_text('Name'),
        ),
        HeaderDataMeta(
            name='Author',
            parser=_parse_text('Author'),
        ),
        HeaderDataMeta(
            name='Description',
            parser=_parse_text('Description'),
        ),
        HeaderDataMeta(
            name='CRC32',
            validator=_validate_crc32,
        ),
        HeaderDataMeta(
            name='Dependency Size',
            type=int,
        ),
    ),
):
    '''Class for the headers of Uzebox ROMs in UZE format.

       The header is a fixed 512 byte block that the packrom tool of
       the Uzebox project places in front of a program, and which is
       not part of the program itself. It is defined by the source of
       that tool, and consists of:

       - the marker ‘UZEBOX’;
       - the version of the header, which is normally 1;
       - the microcontroller that the program targets (0 for the
         ATmega644, 1 for the ATmega1284);
       - the size of the program as a little-endian 32-bit integer;
       - the year of release as a little-endian 16-bit integer;
       - the zero-terminated name of the program (32 bytes) and of its
         author (32 bytes);
       - a 16 by 16 pixel icon with one byte per pixel;
       - the CRC32 of the program as a little-endian 32-bit integer;
       - a byte describing the peripherals that the program supports;
       - the zero-terminated description of the program (64 bytes);
       - hints for emulators that later versions of the tool added in
         space that was reserved before, and that are zero in headers
         written by older versions: the peripherals to enable on start,
         options for JAMMA cabinets, the size of data that follows the
         program as a little-endian 32-bit integer, the amount of SPI
         RAM in banks of 64 KiB, the timing of the SD card, options for
         the UART, and options for video output;
       - 99 reserved bytes.

       The marker must be present for the class to recognize the
       header. The target, the size of the program, and the CRC32 of
       the program are additionally validated.'''
    __slots__ = ()


class Uzebox(
    FlatROM,
    name='Uzebox Game Dump',
    id='uzebox-uzebox',
    aliases=frozenset({
        'uze',
        'uzebox',
    }),
    file_extensions=frozenset({
        '.uze',
    }),
    platform=Platform.UZEBOX,
    media_types=(ROMMedia.DIGITAL_FILE,),
    file_size=FileSizeConstraint(
        minimum=_HEADER_SIZE + 1,
    ),
    headers=(
        UzeboxHeader,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Uzebox ROMs in UZE format.

       These consist of a 512 byte header starting with the marker
       ‘UZEBOX’, followed by the program as it is written to the
       flash memory of the microcontroller, and optionally by other
       data that the program depends on.

       Programs in Intel HEX format are not supported.'''
    __slots__ = ()
