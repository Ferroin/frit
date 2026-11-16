# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Sega Master System / Game Gear ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'datetime',
    'enum',
    'frit.core.formats._platform',
    'frit.core.formats.sega._heuristics',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'frit.core.rom.header.core',
    'frit.core.rom.header.data',
    'frit.core.rom.header.fields',
    'frit.core.types.format',
    'frit.core.util',
    'logging',
    'os',
    're',
    'typing',
)

import logging
import os
import re

from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Final, cast

from ._heuristics import MIN_SMS_TRAITS, SCAN_SIZE, count_sms_traits, looks_like_sega_z80
from .._platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import BaseHeader, FixedHeader, VariableHeader
from ...rom.header.data import HeaderDataMeta, ValidationStatus, parse_ascii, parse_direct, validate_not_unknown, validate_via_header_regex
from ...rom.header.fields import CompoundFieldMeta, CompoundFieldType, FieldType, HeaderFieldMeta
from ...types.format import FormatMatch
from ...util import file_size

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from ...file import FileObjectInfo
    from ...types.file import ROBinary

_LOGGER: Final = logging.getLogger(__name__)

# One packed BCD byte, holding two decimal digits.
_BCD_BYTE: Final = rb'[\x00-\x09\x10-\x19\x20-\x29\x30-\x39\x40-\x49\x50-\x59\x60-\x69\x70-\x79\x80-\x89\x90-\x99]'

SMS_HEADER_REGEX: Final = re.compile(
    rb'TMR SEGA'  # Sega logo
    rb'..'  # Reserved bytes
    rb'..'  # Checksum
    rb'..'  # Product code (packed BCD, but not required to be valid)
    + rb'..',  # Product code high digit and version, region and ROM size
    re.DOTALL,
)

SMS_FILE_SIZE: Final = FileSizeConstraint(
    minimum=8 * 1024,
    maximum=8 * 1024 * 1024,
)

CM_HEADER_REGEX: Final = re.compile(rb'''
[\x01-\xff]  # ROM bank count, which is never zero
''' + _BCD_BYTE + rb'''{5}  # Release date
..  # Checksum
..  # Checksum complement
\0{6}  # Padding
TMR\ SEGA  # Sega Logo
''', re.VERBOSE | re.DOTALL)

SDSC_HEADER_REGEX: Final = re.compile(rb'''
SDSC  # Header marker
''' + _BCD_BYTE + rb'''{2}  # Version
''' + _BCD_BYTE + rb'''{4}  # Release date
.{6}  # Metadata pointers
TMR\ SEGA  # Sega Logo
''', re.VERBOSE | re.DOTALL)

SDSC_STRING_REGEX: Final = re.compile(rb'^([^\0]+?)\0')


class SMSRegion(StrEnum):
    '''Enumerable of regions for SMS/GG games'''
    __slots__ = ()
    JAPAN = 'Japan'
    EXPORT = 'Export'
    INTERNATIONAL = 'International'
    UNKNOWN = 'Unknown'


class SMSSystemType(StrEnum):
    '''Enumerable of system types for SMS/GG games'''
    __slots__ = ()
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
            data = file.read(0x1ff0)
        case 0xb:
            data = file.read(0x3ff0)
        case 0xc:
            data = file.read(0x7ff0)
        case 0xd:
            data = file.read(0x7ff0)
            file.seek(0x8000, os.SEEK_SET)
            data += file.read(0x4000)
        case 0xe:
            data = file.read(0x7ff0)
            file.seek(0x8000, os.SEEK_SET)
            data += file.read(0x8000)
        case 0xf:
            data = file.read(0x7ff0)
            file.seek(0x8000, os.SEEK_SET)
            data += file.read(0x18000)
        case 0x0:
            data = file.read(0x7ff0)
            file.seek(0x8000, os.SEEK_SET)
            data += file.read(0x38000)
        case 0x1:
            data = file.read(0x7ff0)
            file.seek(0x8000, os.SEEK_SET)
            data += file.read(0x78000)
        case 0x2:
            data = file.read(0x7ff0)
            file.seek(0x8000, os.SEEK_SET)
            data += file.read(0xf8000)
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


def _parse_product_code(header: BaseHeader) -> int | str:
    '''Parse the product code from a SMS header.

       The last four digits are stored as little-endian packed BCD, and
       the leading digits as a binary value in the high nibble of the
       following byte. Some cartridges store other data in place of the
       packed BCD digits. Those product codes are returned as an
       ‘Unknown’ string containing the raw digits, so that they fail
       validation without preventing the header from matching.'''
    digits = header.fields.get_value(bytes, 'Product Code')[::-1].hex()
    high = header.fields.get_value(int, 'Data 0', 'Product Code')

    if not digits.isdecimal():
        return f'Unknown ({high:x}{digits})'

    return int(digits) + 10000 * high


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


class SMSHeader(
    FixedHeader,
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
            type=FieldType.FIXED_STRING,
            size=2,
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
            validator=validate_not_unknown,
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
            size_check=True,
        ),
    ),
):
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
         Some cartridges store other data here. Such product codes are
         accepted, but fail validation.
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
    __slots__ = ()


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

       The checksum is calculated as a 16-bit sum of little-endian words in the
       data except for the region from 0x7ff0 to 0x7fff inclusive.'''
    view = memoryview(data)
    ret = 0

    # A sum of little-endian words is the sum of the low bytes plus 256 times
    # the sum of the high bytes. Both regions start at even offsets of the
    # payload, so they can be summed separately. A trailing odd byte falls
    # on an even index and is added as a value.
    for region in (view[:0x7ff0], view[0x8000:]):
        ret += sum(region[0::2]) + (sum(region[1::2]) << 8)

    return ret & 0xffff


def _validate_cm_checksum(value: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the ROM checksum from a Codemasters header.'''
    cur = file.tell()
    file.seek(0, os.SEEK_SET)
    actual = _compute_cm_checksum(file.read(-1))
    file.seek(cur, os.SEEK_SET)

    if actual != value:
        return (False, f'Actual: {actual}')

    return (True, '')


def _validate_cm_checksum_complement(value: int, header: BaseHeader, _file: ROBinary) -> ValidationStatus:
    '''Validate the ROM checksum complement from a Codemasters header.'''
    csum = cast(int, header['Checksum'].value)

    if (csum + value) & 0xffff != 0:
        return (False, 'Checksum complement is not the complement of the checksum')

    return (True, '')


class CodemastersHeader(
    FixedHeader,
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
            parser=lambda x: 16384 * x.fields.get_value(int, 'ROM Size'),
            validator=_validate_cm_rom_size,
            size_check=True,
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
):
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
       - The checksum and its complement sum to 0.
       - The checksum is valid.
       - The header is followed by the 'TMR SEGA' string that marks the
         start of a regular SMS header.'''
    __slots__ = ()


def _parse_sdsc_version(header: BaseHeader) -> str:
    '''Parse the version from a SDSC header.'''
    major = header.fields.get_value(int, 'Major Version')
    minor = header.fields.get_value(int, 'Minor Version')

    # The minor version is a two-digit BCD byte, so 1.05 is stored as 01 05.
    return f'{major}.{minor:02}'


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
                return m[1].decode('utf8')
            except UnicodeDecodeError:
                return None
        else:
            return None

    return f


class SDSCHeader(
    FixedHeader,
    name='Sega Master System / Game Gear SDSC header',
    regex=SDSC_HEADER_REGEX,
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
):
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
    __slots__ = ()


SMS_FILE_EXTENSIONS: Final = frozenset({
    '.sms',
    '.bms',
    '.rom',
    '.bin',
})


class SMSModern(
    FlatROM,
    name='Sega Master System / Mark III cartridge dump (with TMR SEGA header)',
    id='sega-master-system-modern',
    aliases=frozenset({
        'sega-mark-iii-modern',
        'master-system-modern',
        'mark-iii-modern',
        'sms-modern',
    }),
    file_extensions=SMS_FILE_EXTENSIONS,
    platform=Platform.SEGA_MASTER_SYSTEM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        SMSHeader,
        CodemastersHeader,
        SDSCHeader,
    ),
    file_size=SMS_FILE_SIZE,
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Sega Master System ROMs with a TMR SEGA header.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if headers['Sega Master System / Game Gear cartridge header']['System Type'].value != SMSSystemType.MASTER_SYSTEM:
            return FormatMatch.BAD_STRUCTURE

        return result


class SMSLegacy(
    FlatROM,
    name='Sega Master System / Mark III cartridge dump (without TMR SEGA header)',
    id='sega-master-system-legacy',
    aliases=frozenset({
        'sega-mark-iii-legacy',
        'master-system-legacy',
        'mark-iii-legacy',
        'sms-legacy',
    }),
    file_extensions=SMS_FILE_EXTENSIONS,
    platform=Platform.SEGA_MASTER_SYSTEM,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=SMS_FILE_SIZE,
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Sega Master System ROMs without a TMR SEGA header.

       This format exists specifically to support Master System BIOS
       images and early Japanese releases, neither of which use the
       standard TMR SEGA ROM header. Japanese consoles do not check for
       the header, and the BIOS is not loaded as a cartridge, so these
       images cannot be identified by their structure.

       Files with a matching extension are additionally checked
       heuristically, reporting FormatMatch.HEURISTIC_MATCH if the
       check passes. The check inspects the first 48 KiB of the file,
       and requires a plausible first instruction, accesses to the VDP
       ports, and at least two traits of a Master System program, since
       the SG-1000 and SC-3000 run the same kind of code. The traits
       are use of the paging registers, of the memory and I/O control
       ports, of VDP registers and of VDP register tables specific to
       mode 4, and of a stack at the top of the 8 KiB of RAM.

       The opcodes, patterns, and limits used by that check were chosen
       by examining dumps of commercial cartridges instead of being
       documented properties of the format. Programs that show fewer
       than two of the traits or that reach the VDP in unusual ways
       are not detected, and the check does not consider whether the
       file has a TMR SEGA header.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[SMSLegacy], file: ROBinary, size: int) -> bool:
        data = file.read(SCAN_SIZE)

        return looks_like_sega_z80(data) and count_sms_traits(data) >= MIN_SMS_TRAITS


SMS: Final = CompoundROMFormat(
    name='Sega Master System / Mark III cartridge dump',
    id='sega-master-system',
    aliases=frozenset({
        'sega-mark-iii',
        'master-system',
        'mark-iii',
        'sms',
    }),
    platform=Platform.SEGA_MASTER_SYSTEM,
    formats=(
        SMSModern,
        SMSLegacy,
    ),
)


class GameGear(
    FlatROM,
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
    platform=Platform.SEGA_GAME_GEAR,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        SMSHeader,
        CodemastersHeader,
        SDSCHeader,
    ),
    file_size=SMS_FILE_SIZE,
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Sega Game Gear ROMs.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if headers['Sega Master System / Game Gear cartridge header']['System Type'].value != SMSSystemType.GAME_GEAR:
            return FormatMatch.BAD_STRUCTURE

        return result
