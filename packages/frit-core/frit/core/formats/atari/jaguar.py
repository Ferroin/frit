# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Atari Jaguar ROMs and executables.'''

import re

from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, ValidationStatus, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.format import PRIORITY_DEFAULT, PRIORITY_STEP
lazy from ...types.format import FormatMatch
lazy from ...util import file_size

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final

    from ...file import FileObjectInfo
    from ...rom.header.core import VariableHeader
    from ...types.file import ROBinary

PLATFORM: Final = Platform.ATARI_JAGUAR

_MIB: Final = 1024 * 1024
_J64_MIN_SIZE: Final = 1 * _MIB
_J64_MAX_SIZE: Final = 6 * _MIB

_J64_HEADER_OFFSET: Final = 0x400
_DRI_HEADER_SIZE: Final = 28
_DRI_ABS_HEADER_SIZE: Final = 0x24
_COFF_PAYLOAD_OFFSET: Final = 0xa8

_JAGR_OFFSET: Final = 0x1c
_JAGR_MAGIC: Final = b'JAGR'

_J64_HEADER_REGEX: Final = re.compile(rb'.{12}', re.DOTALL)

DRI_HEADER_REGEX: Final = re.compile(rb'''
\x60\x1a  # GEMDOS/DRI executable magic word
.{26}     # Remaining 26 bytes of the 28-byte header
''', re.VERBOSE | re.DOTALL)

DRI_ABS_HEADER_REGEX: Final = re.compile(rb'''
\x60\x1b  # DRI absolute executable magic word
.{34}     # Remaining 34 bytes of the 36-byte header
''', re.VERBOSE | re.DOTALL)

COFF_HEADER_REGEX: Final = re.compile(rb'''
\x01\x50  # Big-endian COFF magic word
.{46}     # Remaining 46 bytes of COFF + optional header
''', re.VERBOSE | re.DOTALL)

JAGR_HEADER_REGEX: Final = re.compile(rb'''
\x60\x1a  # GEMDOS/DRI executable magic word
.{26}     # Remaining 26 bytes of the 28-byte stub header
JAGR      # Jaguar Server magic string
.{10}     # Command, load address, and payload length
''', re.VERBOSE | re.DOTALL)

_JAGR_PREFIX_REGEX: Final = re.compile(rb'^\x60\x1a.{26}JAGR', re.DOTALL)


def _has_jagr_header(file: FileObjectInfo) -> bool:
    '''Return True if the file starts with a Jaguar Server JAGR header.'''
    file.file.seek(0, 0)
    return bool(_JAGR_PREFIX_REGEX.match(file.file.read(_JAGR_OFFSET + len(_JAGR_MAGIC))))


def _parse_dri_payload_size(header: BaseHeader) -> int:
    '''Compute the minimum file size implied by a GEMDOS/DRI header.'''
    return (
        _DRI_HEADER_SIZE +
        header.fields.get_value(int, 'Text Size') +
        header.fields.get_value(int, 'Data Size') +
        header.fields.get_value(int, 'Symbol Table Size')
    )


def _parse_dri_abs_payload_size(header: BaseHeader) -> int:
    '''Compute the minimum file size implied by a DRI absolute header.'''
    return (
        _DRI_ABS_HEADER_SIZE +
        header.fields.get_value(int, 'Text Size') +
        header.fields.get_value(int, 'Data Size')
    )


def _parse_coff_payload_size(header: BaseHeader) -> int:
    '''Compute the minimum file size implied by a Jaguar COFF header.'''
    return (
        _COFF_PAYLOAD_OFFSET +
        header.fields.get_value(int, 'Text Size') +
        header.fields.get_value(int, 'Data Size')
    )


def _validate_dri_payload_size(sz: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the file is large enough to hold the DRI segments.'''
    actual = file_size(file)

    if sz <= actual:
        return (True, '')

    return (False, f'Header indicates {sz} bytes of data, but file is only {actual} bytes')


def _parse_rom_width(header: BaseHeader) -> str:
    '''Decode the ROM bus width from the $800400 configuration word.'''
    cfg = (header.fields.get_value(int, 'ROM Configuration') >> 24) & 0x06
    return {
        0x00: '8-bit',
        0x02: '16-bit',
        0x04: '32-bit',
        0x06: '64-bit',
    }[cfg]


def _parse_skip_logo(header: BaseHeader) -> bool:
    '''Return True if the boot flags at $800408 skip the Jaguar startup logo.'''
    return bool(header.fields.get_value(int, 'Boot Flags'))


class JaguarCartHeader(
    FixedHeader,
    name='Atari Jaguar Cartridge Header',
    regex=_J64_HEADER_REGEX,
    offset=_J64_HEADER_OFFSET,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='ROM Configuration',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Entry Point',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Boot Flags',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='ROM Width',
            parser=_parse_rom_width,
        ),
        HeaderDataMeta(
            name='Entry Point',
            type=int,
        ),
        HeaderDataMeta(
            name='Skip Boot Logo',
            parser=_parse_skip_logo,
        ),
    ),
):
    '''Internal boot configuration header at $800400 in Jaguar cartridges.'''
    __slots__ = ()


class JaguarDRIHeader(
    FixedHeader,
    name='Atari Jaguar DRI/Alcyon Header',
    regex=DRI_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Magic',
            type=FieldType.INTEGER,
            size=2,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Text Size',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Data Size',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='BSS Size',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Symbol Table Size',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Reserved',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Program Flags',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Absolute Flag',
            type=FieldType.INTEGER,
            size=2,
            little_endian=False,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Magic',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Text Size',
            type=int,
        ),
        HeaderDataMeta(
            name='Data Size',
            type=int,
        ),
        HeaderDataMeta(
            name='Symbol Table Size',
            type=int,
        ),
        HeaderDataMeta(
            name='Minimum File Size',
            parser=_parse_dri_payload_size,
            validator=_validate_dri_payload_size,
            must_validate=True,
        ),
    ),
):
    '''28-byte GEMDOS/DRI/Alcyon executable header.'''
    __slots__ = ()


class JaguarServerHeader(
    FixedHeader,
    name='Atari Jaguar Server Header',
    regex=JAGR_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Magic',
            type=FieldType.INTEGER,
            size=2,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Text Size',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Data Size',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='BSS Size',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Symbol Table Size',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Reserved',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Program Flags',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Absolute Flag',
            type=FieldType.INTEGER,
            size=2,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Jaguar Server Magic',
            type=FieldType.FIXED_STRING,
            size=4,
        ),
        HeaderFieldMeta(
            name='Command',
            type=FieldType.INTEGER,
            size=2,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Load Address',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Payload Length',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Jaguar Server Magic',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Command',
            type=int,
        ),
        HeaderDataMeta(
            name='Load Address',
            type=int,
        ),
        HeaderDataMeta(
            name='Payload Length',
            type=int,
        ),
    ),
):
    '''Jaguar Server executable header.'''
    __slots__ = ()


def _looks_like_jaguar_cart_header(header: FixedHeader) -> bool:
    '''Return True if the $800400 header has a valid ROM width and cartridge entry point.'''
    cfg = header.fields.get_value(int, 'ROM Configuration')
    entry = header.fields.get_value(int, 'Entry Point')
    width_byte = (cfg >> 24) & 0xff
    return (
        cfg == width_byte * 0x01010101 and
        (width_byte & ~0x06) == 0 and
        0x00800000 <= entry < 0x00e00000
    )


class AtariJaguarJ64(
    FlatROM,
    name='Atari Jaguar Cartridge Dump (J64)',
    id='atari-jaguar-j64',
    aliases=frozenset({
        'jaguar-j64',
    }),
    file_extensions=frozenset({
        '.j64',
        '.jag',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        JaguarCartHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=_J64_MIN_SIZE,
        maximum=_J64_MAX_SIZE,
        alignment=2,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari Jaguar cartridge dumps in J64 format.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch,
    ) -> FormatMatch:
        if _has_jagr_header(file):
            return FormatMatch.BAD_STRUCTURE

        cart_header = headers[JaguarCartHeader.META.name]
        if isinstance(cart_header, FixedHeader) and _looks_like_jaguar_cart_header(cart_header):
            return result

        return FormatMatch.EXTENSION_MATCH if result is FormatMatch.FULL_MATCH else FormatMatch.NO_MATCH


class AtariJaguarServer(
    FlatROM,
    name='Atari Jaguar Executable (Jaguar Server)',
    id='atari-jaguar-server',
    aliases=frozenset({
        'jaguar-server',
    }),
    file_extensions=frozenset({
        '.jag',
    }),
    # Less preferred than atari-jaguar-j64, which shares the .jag extension.
    priority=PRIORITY_DEFAULT + PRIORITY_STEP,
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(
        JaguarServerHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=JaguarServerHeader.META.size,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari Jaguar executables in Jaguar Server format.'''
    __slots__ = ()


class AtariJaguarDRI(
    FlatROM,
    name='Atari Jaguar Executable (DRI/Alcyon)',
    id='atari-jaguar-dri',
    aliases=frozenset({
        'jaguar-dri',
    }),
    file_extensions=frozenset({
        '.abs',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(
        JaguarDRIHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=JaguarDRIHeader.META.size,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari Jaguar executables in DRI/Alcyon format.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch,
    ) -> FormatMatch:
        if _has_jagr_header(file):
            return FormatMatch.BAD_STRUCTURE

        return result


class JaguarDRIAbsoluteHeader(
    FixedHeader,
    name='Atari Jaguar DRI Absolute Header',
    regex=DRI_ABS_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Magic',
            type=FieldType.INTEGER,
            size=2,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Text Size',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Data Size',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='BSS Size',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Symbol Table Size',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Reserved',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Load Address',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Absolute Flag',
            type=FieldType.INTEGER,
            size=2,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Data Load Address',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='BSS Load Address',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Magic',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Text Size',
            type=int,
        ),
        HeaderDataMeta(
            name='Data Size',
            type=int,
        ),
        HeaderDataMeta(
            name='Load Address',
            type=int,
        ),
        HeaderDataMeta(
            name='Minimum File Size',
            parser=_parse_dri_abs_payload_size,
            validator=_validate_dri_payload_size,
            must_validate=True,
        ),
    ),
):
    '''36-byte DRI absolute executable header.'''
    __slots__ = ()


class JaguarCOFFHeader(
    FixedHeader,
    name='Atari Jaguar COFF Header',
    regex=COFF_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Magic',
            type=FieldType.INTEGER,
            size=2,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Section Count',
            type=FieldType.INTEGER,
            size=2,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Timestamp',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Symbol Table Offset',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Symbol Count',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Optional Header Size',
            type=FieldType.INTEGER,
            size=2,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Flags',
            type=FieldType.INTEGER,
            size=2,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Optional Magic',
            type=FieldType.INTEGER,
            size=2,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Version Stamp',
            type=FieldType.INTEGER,
            size=2,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Text Size',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Data Size',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='BSS Size',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Entry Point',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Load Address',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Data Load Address',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Magic',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Text Size',
            type=int,
        ),
        HeaderDataMeta(
            name='Data Size',
            type=int,
        ),
        HeaderDataMeta(
            name='Entry Point',
            type=int,
        ),
        HeaderDataMeta(
            name='Load Address',
            type=int,
        ),
        HeaderDataMeta(
            name='Minimum File Size',
            parser=_parse_coff_payload_size,
            validator=_validate_dri_payload_size,
            must_validate=True,
        ),
    ),
):
    '''COFF file and optional header for Atari Jaguar executables.'''
    __slots__ = ()


class AtariJaguarDRIAbsolute(
    FlatROM,
    name='Atari Jaguar Executable (DRI Absolute)',
    id='atari-jaguar-dri-abs',
    aliases=frozenset({
        'jaguar-dri-abs',
    }),
    file_extensions=frozenset({
        '.abs',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(
        JaguarDRIAbsoluteHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=_DRI_ABS_HEADER_SIZE,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari Jaguar executables in DRI absolute (0x601B) format.'''
    __slots__ = ()


class AtariJaguarCOFF(
    FlatROM,
    name='Atari Jaguar Executable (COFF)',
    id='atari-jaguar-coff',
    aliases=frozenset({
        'jaguar-coff',
    }),
    file_extensions=frozenset({
        '.cof',
        '.abs',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(
        JaguarCOFFHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=_COFF_PAYLOAD_OFFSET,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari Jaguar executables in COFF (0x0150) format.'''
    __slots__ = ()


ATARI_JAGUAR: Final = CompoundROMFormat(
    name='Atari Jaguar ROM Image',
    id='atari-jaguar',
    aliases=frozenset({
        'jaguar',
    }),
    platform=PLATFORM,
    formats=(
        AtariJaguarJ64,
        AtariJaguarServer,
        AtariJaguarDRI,
        AtariJaguarDRIAbsolute,
        AtariJaguarCOFF,
    ),
)


#: The formats provided by this module.
FORMATS: Final = (
    ATARI_JAGUAR,
    AtariJaguarCOFF,
    AtariJaguarDRI,
    AtariJaguarDRIAbsolute,
    AtariJaguarJ64,
    AtariJaguarServer,
)
