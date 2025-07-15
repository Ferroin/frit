# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Sega Master System / Game Gear ROMs.'''

from __future__ import annotations

import logging
import os
import re

from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

from ...rom.flat import FlatROM, FlatROMMeta
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import BaseHeader, FixedHeaderMeta, FlatHeader
from ...rom.header.data import HeaderDataMeta, ValidationStatus, parse_ascii, parse_direct, validate_not_unknown, validate_via_header_regex
from ...rom.header.fields import CompoundFieldMeta, CompoundFieldType, FieldType, HeaderFieldMeta
from ...types.format import FormatMatch
from ...util import file_size

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from ...types.file import ROBinary

_logger: Final = logging.getLogger(__name__)

SMS_HEADER_REGEX: Final = re.compile(rb'TMR SEGA.{8}', re.DOTALL)

CM_HEADER_REGEX: Final = re.compile(rb'''
.                                                                                               # ROM bank count
[\x00-\x09\x10-\x19\x20-\x29\x30-\x39\x40-\x49\x50-\x59\x60-\x69\x70-\x79\x80-\x89\x90-\x99]{5} # Release date
..                                                                                              # Checksum
..                                                                                              # Checksum complement
\0{6}                                                                                           # Padding
TMR SEGA                                                                                        # Sega Logo
''', re.VERBOSE | re.DOTALL)

SDSC_HEADER_REGEX: Final = re.compile(rb'''
SDSC                                                                                            # Header marker
[\x00-\x09\x10-\x19\x20-\x29\x30-\x39\x40-\x49\x50-\x59\x60-\x69\x70-\x79\x80-\x89\x90-\x99]{2} # Version
[\x00-\x09\x10-\x19\x20-\x29\x30-\x39\x40-\x49\x50-\x59\x60-\x69\x70-\x79\x80-\x89\x90-\x99]{4} # Release date
.{6}                                                                                            # Metadata pointers
TMR SEGA                                                                                        # Sega Logo
''', re.VERBOSE | re.DOTALL)

SDSC_STRING_REGEX: Final = re.compile(rb'^([^\0]+?)\0')


class SMSRegion(StrEnum):
    '''Enumerable of regions for SMS/GG games'''
    JAPAN = 'Japan'
    EXPORT = 'Export'
    INTERNATIONAL = 'International'
    UNKNOWN = 'Unknown'


class SMSSystemType(StrEnum):
    '''Enumerable of system types for SMS/GG games'''
    MASTER_SYSTEM = 'Master System'
    GAME_GEAR = 'Game Gear'
    UNKNOWN = 'Unknown'


def _compute_sms_checksum(file: ROBinary, rom_size: int) -> int:
    '''Compute the SMS checksum of a file.

       The computation is a simple sum of bytes within regions based on
       the reported ROM size, truncated to a 16-bit integer.'''
    cur = file.tell()
    file.seek(0, os.SEEK_SET)

    match rom_size:
        case 0xa:
            data = file.read(0x1fef)
        case 0xb:
            data = file.read(0x3fef)
        case 0xc:
            data = file.read(0x7fef)
        case 0xd:
            data = file.read(0xbfef)
        case 0xe:
            data = file.read(0x7fef)
            file.seek(0x8000, os.SEEK_SET)
            data += file.read(0x0fff)
        case 0xf:
            data = file.read(0x7fef)
            file.seek(0x8000, os.SEEK_SET)
            data += file.read(0x1fff)
        case 0x0:
            data = file.read(0x7fef)
            file.seek(0x8000, os.SEEK_SET)
            data += file.read(0x3fff)
        case 0x1:
            data = file.read(0x7fef)
            file.seek(0x8000, os.SEEK_SET)
            data += file.read(0x7fff)
        case 0x2:
            data = file.read(0x7fef)
            file.seek(0x8000, os.SEEK_SET)
            data += file.read(0xffff)
        case _:
            file.seek(cur, os.SEEK_SET)
            raise ValueError('Unsupported ROM size')

    file.seek(cur, os.SEEK_SET)

    return sum(data) & 0xffff


def _validate_sms_checksum(value: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the checksum for an SMS header.'''
    rom_size = header.fields.get_value(int, 'Data 1', 'ROM Size')

    if rom_size in range(3, 10):
        return (None, '')

    actual = _compute_sms_checksum(file, rom_size)

    if actual != value:
        return (False, f'Actual checksum: {actual}')

    return (True, '')


def _parse_product_code(header: BaseHeader) -> int:
    '''Parse the product code from a SMS header.'''
    ret = header.fields.get_value(int, 'Product Code')
    ret += 10000 * header.fields.get_value(int, 'Data 0', 'Product Code')

    return ret


def _parse_region_code(header: BaseHeader) -> SMSRegion:
    '''Parse the region code from a SMS header.'''
    code = header.fields.get_value(int, 'Data 1', 'Region')

    match code:
        case 0x3 | 0x5:
            return SMSRegion.JAPAN
        case 0x4 | 0x6:
            return SMSRegion.EXPORT
        case 0x7:
            return SMSRegion.INTERNATIONAL
        case _:
            return SMSRegion.UNKNOWN


def _parse_system_type(header: BaseHeader) -> SMSSystemType:
    '''Parse the system type from a SMS header.'''
    code = header.fields.get_value(int, 'Data 1', 'Region')

    match code:
        case 0x3 | 0x4:
            return SMSSystemType.MASTER_SYSTEM
        case 0x5 | 0x6 | 0x7:
            return SMSSystemType.GAME_GEAR
        case _:
            return SMSSystemType.UNKNOWN


def _parse_sms_rom_size(header: BaseHeader) -> int | str:
    '''Parse the ROM size from a SMS header.'''
    size = header.fields.get_value(int, 'Data 1', 'ROM Size')

    match size:
        case 0xa:
            return 8 * 1024
        case 0xb:
            return 16 * 1024
        case 0xc:
            return 32 * 1024
        case 0xd:
            return 48 * 1024
        case 0xe:
            return 64 * 1024
        case 0xf:
            return 128 * 1024
        case 0x0:
            return 256 * 1024
        case 0x1:
            return 512 * 1024
        case 0x2:
            return 1024 * 1024
        case _:
            return f'Unknown ({size})'


def _validate_sms_rom_size(value: int | str, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the reported ROM size from an SMS header.'''
    if isinstance(value, str):
        return (False, 'Unknown ROM size')

    sz = file_size(file)

    if sz != value:
        return (False, f'Actual ROM size {sz}')

    return (True, '')


class SMSHeader(FlatHeader):
    '''Class for Sega Master System and Game Gear cartridge headers.

       The two systems were functionally equivalent in software terms,
       and thus used the same header format.

       The header consists of 16 bytes starting at one of the offsets
       0x1ff0, 0x3ff0, or 0x7ff0, though in practice all commercial
       software used 0x7ff0. The data consists of:

       - The exact ASCII bytes ‘TMR SEGA’
       - 2 bytes of reserved space (functionally padding, usually 0x00, 0xff, or 0x20)
       - 2 bytes for a checksum (calculation is not over the whole ROM but based on the reported ROM size)
       - 2 bytes of bit-packed BCD for the last four digits of the product code
       - 1 byte storing the remaining product code bits and the version number, consisting of:
           - 4 bits storing the binary value of the leading digits of the product code
           - 4 bits storing the binary value of the ROM version
       - 1 byte storing the region code and ROM size, consisting of:
           - 4 bits storing the region code
           - 4 bits storing the encoded ROM size

       Many Japanese Master System cartridges lacked this header.

       Only ‘export’ Master System firmware actually validates the
       checksum, and it is often incorrect in Japanese Master System
       games or Game Gear games. The ROM size is also often not matched
       to the actual ROM size.

       When validating the header, this class checks that:
       - The ‘TMR SEGA’ text is correct.'''
    META = FixedHeaderMeta(
        name='Sega Master System / Game Gear cartridge header',
        regex=SMS_HEADER_REGEX,
        offset=(
            0x7ff0,
            0x3ff0,
            0x1ff0,
        ),
        required=True,
        fields=(
            HeaderFieldMeta(
                name='Sega Logo',
                type=FieldType.FIXED_STRING,
                size=8,
            ),
            HeaderFieldMeta(
                name='Reserved Bytes',
                type=FieldType.FIXED_STRING,
                size=2,
            ),
            HeaderFieldMeta(
                name='Checksum',
                type=FieldType.INTEGER,
                little_endian=True,
                size=2,
            ),
            HeaderFieldMeta(
                name='Product Code',
                type=FieldType.PACKED_BCD,
                extra=4,
            ),
            HeaderFieldMeta(
                name='Data 0',
                type=FieldType.COMPOUND,
                extra=(
                    CompoundFieldMeta(
                        name='Product Code',
                        type=CompoundFieldType.INTEGER,
                        size=4,
                    ),
                    CompoundFieldMeta(
                        name='Version',
                        type=CompoundFieldType.INTEGER,
                        size=4
                    ),
                ),
            ),
            HeaderFieldMeta(
                name='Data 1',
                type=FieldType.COMPOUND,
                extra=(
                    CompoundFieldMeta(
                        name='Region',
                        type=CompoundFieldType.INTEGER,
                        size=4,
                    ),
                    CompoundFieldMeta(
                        name='ROM Size',
                        type=CompoundFieldType.INTEGER,
                        size=4
                    ),
                ),
            ),
        ),
        data=(
            HeaderDataMeta(
                name='Sega Logo',
                parser=parse_ascii('Sega Logo'),
                validator=validate_via_header_regex,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Checksum',
                validator=_validate_sms_checksum,
            ),
            HeaderDataMeta(
                name='Product Code',
                parser=_parse_product_code,
                validator=validate_via_header_regex,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='ROM Version',
                parser=parse_direct(int, 'Data 0', 'Version'),
            ),
            HeaderDataMeta(
                name='Region',
                parser=_parse_region_code,
                validator=validate_not_unknown,
            ),
            HeaderDataMeta(
                name='System Type',
                parser=_parse_system_type,
                validator=validate_not_unknown,
            ),
            HeaderDataMeta(
                name='ROM Size',
                parser=_parse_sms_rom_size,
                validator=_validate_sms_rom_size,
            ),
        ),
    )


def _validate_cm_rom_size(value: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the reported ROM size from a Codemasters header.'''
    sz = file_size(file)

    if sz != value:
        return (False, f'Actual ROM size {sz}')

    return (True, '')


def _parse_cm_build_date(header: BaseHeader) -> str:
    '''Parse the build date from a Codemasters header.'''
    day = header.fields.get_value(int, 'Build Day')
    month = header.fields.get_value(int, 'Build Month')
    year = header.fields.get_value(int, 'Build Year')
    hour = header.fields.get_value(int, 'Build Hour')
    minute = header.fields.get_value(int, 'Build Minute')
    unknown = f'Unknown ({day} {month} {year} {hour} {minute})'

    if year < 86:
        year += 2000
    else:
        year += 1900

    try:
        return datetime(year, month, day, hour, minute).isoformat()
    except ValueError:
        return unknown


def _compute_cm_checksum(data: bytes) -> int:
    '''Compute the checksum of some data using the Codemasters checksum algorithm.

       The checksum is calculated as a 16-bit sum of all bytes in the
       data except for the region from 0x7ff0 to 0x7fff inclusive.'''
    if len(data) < 0x7ff0:
        return sum(data) & 0xffff
    elif len(data) < 0x8000:
        return sum(data[:0x7ff0]) & 0xffff
    else:
        return (sum(data[:0x7ff0]) + sum(data[0x8000:])) & 0xffff


def _validate_cm_checksum(value: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the ROM checksum from a Codemasters header.'''
    cur = file.tell()
    file.seek(0, os.SEEK_SET)
    actual = _compute_cm_checksum(file.read(-1))
    file.seek(cur, os.SEEK_SET)

    if actual != value:
        return (False, 'Actual: {actual}')

    return (True, '')


def _validate_cm_checksum_complement(value: int, header: BaseHeader, _file: ROBinary) -> ValidationStatus:
    '''Validate the ROM checksum complement from a Codemasters header.'''
    csum = cast(int, header['Checksum'])

    if (csum + value) & 0xffff != 0:
        return (False, 'Checksum complement is not the complement of the checksum')

    return (True, '')


class CodemastersHeader(FlatHeader):
    '''Class for the supplemental header used by SMS and GG games made by Codemasters.

       This is an optional secondary header found just before the usual
       Master System header that is found in games made by Codemasters.

       The header is 16 bytes long and consists of:

       - 1 byte indicating the number of 16 KiB banks of ROM data to
         use for calculating the extended checksum.
       - 5 bytes for a BCD encoded time and date stamp
       - 2 bytes for the extended checksum
       - 2 bytes for the complement of the extended checksum
       - 6 bytes of padding, which should always be null bytes

       When validating the header, this class checks that:
       - The 5 byte time and date stamp is valid BCD.
       - The checksum and it’s complement sum to 0.
       - The checksum is valid.
       - The header is followed by the 'TMR SEGA' string that marks the
         start of a regular SMS header.'''
    META = FixedHeaderMeta(
        name='Sega Master System / Game Gear Codemasters header',
        regex=CM_HEADER_REGEX,
        offset=0x7fe0,
        required=False,
        fields=(
            HeaderFieldMeta(
                name='ROM Size',
                type=FieldType.INTEGER,
                size=1,
            ),
            HeaderFieldMeta(
                name='Build Day',
                type=FieldType.PACKED_BCD,
                extra=2,
            ),
            HeaderFieldMeta(
                name='Build Month',
                type=FieldType.PACKED_BCD,
                extra=2,
            ),
            HeaderFieldMeta(
                name='Build Year',
                type=FieldType.PACKED_BCD,
                extra=2,
            ),
            HeaderFieldMeta(
                name='Build Hour',
                type=FieldType.PACKED_BCD,
                extra=2,
            ),
            HeaderFieldMeta(
                name='Build Minute',
                type=FieldType.PACKED_BCD,
                extra=2,
            ),
            HeaderFieldMeta(
                name='Checksum',
                type=FieldType.INTEGER,
                little_endian=True,
                size=2,
            ),
            HeaderFieldMeta(
                name='Checksum Complement',
                type=FieldType.INTEGER,
                little_endian=True,
                size=2,
            ),
            HeaderFieldMeta(
                name='Padding',
                type=FieldType.FIXED_STRING,
                size=6,
            ),
            HeaderFieldMeta(
                name='Sega Logo',
                type=FieldType.FIXED_STRING,
                size=8,
            ),
        ),
        data=(
            HeaderDataMeta(
                name='ROM Size',
                parser=lambda x: 16384 * x.get_value(int, 'ROM Size'),
                validator=_validate_cm_rom_size,
            ),
            HeaderDataMeta(
                name='Build Date',
                parser=_parse_cm_build_date,
            ),
            HeaderDataMeta(
                name='Checksum',
                validator=_validate_cm_checksum,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Checksum Complement',
                validator=_validate_cm_checksum_complement,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Sega Logo',
                parser=parse_ascii('Sega Logo'),
                validator=validate_via_header_regex,
                must_validate=True,
            ),
        ),
    )


def _parse_sdsc_version(header: BaseHeader) -> str:
    '''Parse the version from a SDSC header.'''
    major = header.fields.get_value(int, 'Major Version')
    minor = header.fields.get_value(int, 'Minor Version')

    return f'{major}.{minor}'


def _parse_sdsc_build_date(header: BaseHeader) -> str:
    '''Parse the build date from a SDSC header.'''
    day = header.fields.get_value(int, 'Build Day')
    month = header.fields.get_value(int, 'Build Month')
    year1 = header.fields.get_value(int, 'Build Year 1')
    year2 = header.fields.get_value(int, 'Build Year 2')
    year = year2 * 100 + year1

    return f'{year:04}-{month:02}-{day:02}'


def _parse_sdsc_pointer(field: str) -> Callable[[BaseHeader, ROBinary], str | None]:
    '''Factory function to create parsers for SDSC pointer fields.'''
    def f(header: BaseHeader, file: ROBinary) -> str | None:
        pointer = header.fields.get_value(int, field)

        if pointer in {0x0000, 0xffff}:
            return None

        cur = file.tell()
        file.seek(pointer, os.SEEK_SET)
        data = file.read(-1)
        file.seek(cur, os.SEEK_SET)

        if (m := SDSC_STRING_REGEX.match(data)) is not None:
            try:
                return m[0].decode('utf8')
            except UnicodeDecodeError:
                return None
        else:
            return None

    return f


class SDSCHeader(FlatHeader):
    '''Class for the supplemental header used by some homebrew SMS and GG games.

       This header is 16-bytes long and is found just before the regular
       Sega Master System cartridge header in the ROM file.

       It consists of:

       - The exact ASCII bytes 'SDSC'
       - 2 bytes of bit-packed BCD for the ROM version (first byte is major version, second is minor)
       - 4 bytes of bit-packed BCD for the release date
       - 2 bytes for a pointer within the ROM file to a null-terminated UTF-8 string containing the author’s name
       - 2 bytes for a pointer within the ROM file to a null-terminated UTF-8 string containing the program name
       - 2 bytes for a pointer within the ROM file to a null-terminated UTF-8 string containing a description of the program

       When validating the header, this class checks that:

       - The SDSC string is present
       - The ROM version and release date are valid BCD
       - The header is followed by the 'TMR SEGA' string that marks the
         start of a regular SMS header.'''
    META = FixedHeaderMeta(
        name='Sega Master System / Game Gear SDSC header',
        regex=SMS_HEADER_REGEX,
        offset=(
            0x7fe0,
            0x3fe0,
            0x1fe0,
        ),
        required=False,
        fields=(
            HeaderFieldMeta(
                name='SDSC Marker',
                type=FieldType.FIXED_STRING,
                size=4,
            ),
            HeaderFieldMeta(
                name='Major Version',
                type=FieldType.PACKED_BCD,
                extra=2,
            ),
            HeaderFieldMeta(
                name='Minor Version',
                type=FieldType.PACKED_BCD,
                extra=2,
            ),
            HeaderFieldMeta(
                name='Build Day',
                type=FieldType.PACKED_BCD,
                extra=2,
            ),
            HeaderFieldMeta(
                name='Build Month',
                type=FieldType.PACKED_BCD,
                extra=2,
            ),
            HeaderFieldMeta(
                name='Build Year 1',
                type=FieldType.PACKED_BCD,
                extra=2,
            ),
            HeaderFieldMeta(
                name='Build Year 2',
                type=FieldType.PACKED_BCD,
                extra=2,
            ),
            HeaderFieldMeta(
                name='Author Pointer',
                type=FieldType.INTEGER,
                little_endian=True,
                size=2,
            ),
            HeaderFieldMeta(
                name='Name Pointer',
                type=FieldType.INTEGER,
                little_endian=True,
                size=2,
            ),
            HeaderFieldMeta(
                name='Description Pointer',
                type=FieldType.INTEGER,
                little_endian=True,
                size=2,
            ),
            HeaderFieldMeta(
                name='Sega Logo',
                type=FieldType.FIXED_STRING,
                size=8,
            ),
        ),
        data=(
            HeaderDataMeta(
                name='SDSC Marker',
                parser=parse_ascii('SDSC Marker'),
                validator=validate_via_header_regex,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Version',
                parser=_parse_sdsc_version,
                validator=validate_via_header_regex,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Build Date',
                parser=_parse_sdsc_build_date,
                validator=validate_via_header_regex,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Author',
                parser=_parse_sdsc_pointer('Author Pointer'),
            ),
            HeaderDataMeta(
                name='Name',
                parser=_parse_sdsc_pointer('Name Pointer'),
            ),
            HeaderDataMeta(
                name='Description',
                parser=_parse_sdsc_pointer('Description Pointer'),
            ),
            HeaderDataMeta(
                name='Sega Logo',
                parser=parse_ascii('Sega Logo'),
                validator=validate_via_header_regex,
                must_validate=True,
            ),
        ),
    )


class MasterSystem(FlatROM):
    '''Class for Sega Master System ROMs.'''
    META = FlatROMMeta(
        name='Sega Master System / Mark III cartridge dump',
        id='sega-master-system',
        aliases=frozenset({
            'sega-mark-iii',
            'master-system',
            'mark-iii',
            'sms',
        }),
        file_extensions=frozenset({
            '.sms',
            '.bms',
            '.rom',
            '.bin',
        }),
        platform='Sega Master System / Mark III',
        minimum_size=0x1fff,
        headers=(
            SMSHeader,
            CodemastersHeader,
            SDSCHeader,
        ),
        ra_hash=RAFullMD5,
        lr_crc=LibRetroCRC,
    )

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FlatHeader],
        path: Path,
        result: FormatMatch
    ) -> FormatMatch:
        if headers['Sega Master System / Game Gear cartridge header']['System Type'].value != SMSSystemType.MASTER_SYSTEM:
            return FormatMatch.BAD_STRUCTURE

        return result


class GameGear(FlatROM):
    '''Class for Sega Game Gear ROMs.'''
    META = FlatROMMeta(
        name='Sega Game Gear cartridge dump',
        id='sega-game-gear',
        aliases=frozenset({
            'game-gear',
            'gg',
        }),
        file_extensions=frozenset({
            '.gg',
            '.rom',
            '.bin',
        }),
        platform='Sega Game Gear',
        minimum_size=0x1fff,
        headers=(
            SMSHeader,
            CodemastersHeader,
            SDSCHeader,
        ),
        ra_hash=RAFullMD5,
        lr_crc=LibRetroCRC,
    )

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FlatHeader],
        path: Path,
        result: FormatMatch
    ) -> FormatMatch:
        if headers['Sega Master System / Game Gear cartridge header']['System Type'].value != SMSSystemType.GAME_GEAR:
            return FormatMatch.BAD_STRUCTURE

        return result
