# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Sega MegaDrive/Genesis/32X/Pico ROMs.'''

from __future__ import annotations

import logging
import os
import re
import struct

from enum import Flag, FlagBoundary, StrEnum, auto
from typing import TYPE_CHECKING, Final, Self, cast

from frozendict import frozendict

from ...rom.base import CompoundROMFormat
from ...rom.flat import FlatROM, FlatROMMeta
from ...rom.hash import LibRetroCRC, RAFullMD5, RANotSupported
from ...rom.header.core import BaseHeader, FixedHeaderMeta, FlatHeader
from ...rom.header.data import HeaderDataMeta, ValidationStatus, parse_ascii, parse_decode, validate_not_unknown, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.format import FormatMatch

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from ...types.file import ROBinary

_logger: Final = logging.getLogger(__name__)

MD_HEADER_REGEX: Final = re.compile(rb'''
SEGA                       # SEGA text
[ ][A-Z0-9 ]{11}           # System type
\(C\)                      # Copyright sign
[A-Z0-9 ]{4}               # Publisher ID
[ ][0-9]{4}                # Copyright year
\.[A-Z]{3}                 # Copyright month
.{48}                      # Domestic game title (Shift-JIS)
.{48}                      # Overseas game title (Shift-JIS)
[A-Z]{2}                   # Software type
[ ][A-Z0-9]{8}-            # Serial number
[0-9]{2}                   # Revision number
..                         # ROM checksum
[A-Z0-9 ]{16}              # Device/feature support list
\0{4}                      # ROM start address
.{4}                       # ROM end address
\0\xff\0{2}                # RAM start address
\0\xff{3}                  # RAM end address
([ ]{2}|RA)                # Extra memory field start
.{10}                      # Extra memory field
([ ]{12}|MO.{6}[,.].{3})   # Modem support
.{40}                      # Padding
([ JUE]{3}|[0-9A-F][ ]{2}) # Region support code
.{13}                      # Padding
''', re.VERBOSE | re.DOTALL)


class MDSystemType(StrEnum):
    '''Enumerable of system types for MD ROMs'''
    MEGA_DRIVE = 'Sega Mega Drive / Genesis'
    GENESIS = 'Sega Mega Drive / Genesis'
    SEGA32X = 'Sega 32X'
    EVERDRIVE = 'Sega Mega Drive / Genesis (with Everdrive extensions)'
    SSF = 'Sega Mega Drive / Genesis (with Mega Everdrive extensions)'
    MEGA_EVERDRIVE = 'Sega Mega Drive / Genesis (with Mega Everdrive extensions)'
    MEGAWIFI = 'Sega Mega Drive / Genesis (with Mega WiFi extensions)'
    PICO = 'Sega Pico'
    TERA68K = 'Sega Tera Drive (boot from 68k side)'
    TERA286 = 'Sega Tera Drive (boot from x86 side)'
    UNKNOWN = 'Unknown'


class MDSoftwareType(StrEnum):
    '''Enumerable of software types for MD ROMs'''
    GAME = 'Game'
    AID = 'Aid'
    TMSS_BOOT = 'Boot ROM (TMSS)'
    MCD_BOOT = 'Boot ROM (Mega CD)'
    UNKNOWN = 'Unknown'


class MDDevice(StrEnum):
    '''Flag enumerable of devices for device support field'''
    CONTROLLER_3_BUTTON = '3-button controller'
    CONTROLLER_6_BUTTON = '6-button controller'
    CONTROLLER_MASTER_SYSTEM = 'Master System controller'
    ANALOG_JOYSTICK = 'Analog joystick'
    MULTITAP = 'Multitap'
    LIGHTGUN = 'Lightgun'
    ACTIVATOR = 'Activator'
    MOUSE = 'Mouse'
    TRACKBALL = 'Trackball'
    TABLET = 'Tablet'
    PADDLE = 'Paddle'
    KEYBOARD = 'Keyboard or keypad'
    RS232 = 'RS-232'
    PRINTER = 'Printer'
    CDROM = 'CD-ROM (Mega CD)'
    FLOPPY = 'Floppy drive'
    DOWNLOAD = 'Download'


class MDRegion(Flag, boundary=FlagBoundary.STRICT):
    '''Flag enumeration of regions for MD ROMs

       Includes custom __str__() method for user-friendly output.'''
    JAPAN = 0x1
    INVALID = 0x2
    AMERICAS = 0x4
    EUROPE = 0x8

    def __str__(self: Self) -> str:
        return ', '.join([x.capitalize() for x in MDRegion.__members__.keys()])


class MDModemRegion(Flag, boundary=FlagBoundary.STRICT):
    '''Flag enumeration of modem support regions for MD ROMs

       Includes custom __str__() method for user-friendly output.'''
    JAPAN = auto()
    JAPAN_MIC = auto()
    OVERSEAS = auto()
    OVERSEAS_MIC = auto()
    UNKNOWN = auto()

    def __str__(self: MDModemRegion) -> str:
        if self == MDModemRegion(0):
            return 'None'

        if MDModemRegion.UNKNOWN in self:
            return 'Unknown'

        if self == MDModemRegion.JAPAN:
            return 'Japan only (no mic)'
        elif self == (MDModemRegion.JAPAN | MDModemRegion.JAPAN_MIC):
            return 'Japan only (with mic)'
        elif self == MDModemRegion.OVERSEAS:
            return 'Overseas only (no mic)'
        elif self == (MDModemRegion.OVERSEAS | MDModemRegion.OVERSEAS_MIC):
            return 'Overseas only (with mic)'
        elif self == (MDModemRegion.JAPAN | MDModemRegion.OVERSEAS):
            return 'Japan (no mic) and Overseas (no mic)'
        elif self == (MDModemRegion.JAPAN | MDModemRegion.JAPAN_MIC | MDModemRegion.OVERSEAS):
            return 'Japan (with mic) and Overseas (no mic)'
        elif self == (MDModemRegion.JAPAN | MDModemRegion.OVERSEAS | MDModemRegion.OVERSEAS_MIC):
            return 'Japan (no mic) and Overseas (with mic)'
        elif self == (MDModemRegion.JAPAN | MDModemRegion.JAPAN_MIC | MDModemRegion.OVERSEAS | MDModemRegion.OVERSEAS_MIC):
            return 'Japan (with mic) and Overseas (with mic)'
        else:
            return 'Unknown'


DEVICE_SUPPORT_MAP: Final = frozendict({
    ord('J'): MDDevice.CONTROLLER_3_BUTTON,
    ord('6'): MDDevice.CONTROLLER_6_BUTTON,
    ord('0'): MDDevice.CONTROLLER_MASTER_SYSTEM,
    ord('A'): MDDevice.ANALOG_JOYSTICK,
    ord('4'): MDDevice.MULTITAP,
    ord('G'): MDDevice.LIGHTGUN,
    ord('L'): MDDevice.ACTIVATOR,
    ord('M'): MDDevice.MOUSE,
    ord('B'): MDDevice.TRACKBALL,
    ord('T'): MDDevice.TABLET,
    ord('V'): MDDevice.PADDLE,
    ord('K'): MDDevice.KEYBOARD,
    ord('R'): MDDevice.RS232,
    ord('P'): MDDevice.PRINTER,
    ord('C'): MDDevice.CDROM,
    ord('F'): MDDevice.FLOPPY,
    ord('D'): MDDevice.DOWNLOAD,
})


def _parse_md_system_type(header: BaseHeader) -> MDSystemType:
    '''Parse a Sega MD cartridge header system type value.'''
    sys_type = header.fields.get_value(bytes, 'System Type').rstrip()

    match sys_type:
        case b' MEGA DRIVE' | b' GENESIS':
            return MDSystemType.MEGA_DRIVE
        case b' 32X':
            return MDSystemType.SEGA32X
        case b' EVERDRIVE':
            return MDSystemType.EVERDRIVE
        case b' SSF':
            return MDSystemType.SSF
        case b' MEGAWIFI':
            return MDSystemType.MEGAWIFI
        case b' PICO':
            return MDSystemType.PICO
        case b' TERA68K':
            return MDSystemType.TERA68K
        case b' TERA286':
            return MDSystemType.TERA286
        case _:
            return MDSystemType.UNKNOWN


def _parse_md_software_type(header: BaseHeader) -> MDSoftwareType:
    '''Parse a Sega MD cartridge header software type value.'''
    f = header.fields.get_value(bytes, 'Serial Number')

    match f[0:2]:
        case b'GM':
            return MDSoftwareType.GAME
        case b'AI':
            return MDSoftwareType.AID
        case b'OS':
            return MDSoftwareType.TMSS_BOOT
        case b'BR':
            return MDSoftwareType.MCD_BOOT
        case _:
            return MDSoftwareType.UNKNOWN


def _parse_md_rom_version(header: BaseHeader) -> int:
    '''Parse the ROM version from a Sega MD cartridge header.'''
    f = header.fields.get_value(bytes, 'Serial Number')
    return int(f[-2:].decode('ascii'))


def _validate_md_checksum(value: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate a MD ROM image checksum.

       The checksum is a simple unsigned 16-bit sum of all bytes from
       offset 0x200 onwards.'''
    cur = file.tell()
    file.seek(0x200, os.SEEK_SET)

    data = file.read(-1)
    actual = sum(data) & 0xffff

    file.seek(cur, os.SEEK_SET)

    if value != actual:
        return (False, f'Checksum mismatch (expected: {value}, actual: {actual})')

    return (True, '')


def _parse_md_dev_support(header: BaseHeader) -> list[str]:
    '''Parse the device support list from a Sega MD cartridge header'''
    f = header.fields.get_value(bytes, 'Device Support')

    ret: list[str] = []

    for item in f:
        if item == 0x20:
            continue

        ret.append(DEVICE_SUPPORT_MAP.get(item, f'Unknown ({item!r})'))

    return ret


def _validate_md_dev_support(value: list[str]) -> ValidationStatus:
    '''Validate the device support list from a Sega MD cartridge header'''
    if any([x.startswith('Unknown ') for x in value]):
        return (False, 'Unknown device types in device support list')

    return (True, '')


def _parse_extra_mem(header: BaseHeader) -> str | None:
    '''Parse the extra memory information from a Sega MD cartridge header'''
    data = header.fields.get_value(bytes, 'Extra Memory')

    if data in {(b' ' * 12), b'  \0\0' + (b' ' * 8)}:
        return None

    if data.startswith(b'RA'):
        start, end = cast(tuple[int, int], struct.unpack('>II', data[4:]))
        addrs = f'from {start:06#X} to {end:06#X}'

        match data[2]:
            case 0xA0:
                return f'16-bit SRAM {addrs}'
            case 0xB0:
                return f'8-bit SRAM {addrs} (even addresses only)'
            case 0xB8:
                return f'8-bit SRAM {addrs} (odd addresses only)'
            case 0xE0:
                return f'16-bit NVRAM {addrs}'
            case 0xE8:
                return f'EEPROM {addrs}'
            case 0xF0:
                return f'8-bit NVRAM {addrs} (even addresses only)'
            case 0xF8:
                return f'8-bit NVRAM {addrs} (odd addresses only)'

    return f'Unknown ({data!r})'


def _parse_modem_game_id(header: BaseHeader) -> str | int | None:
    '''Parse modem support ID from a Sega MD header.'''
    data = header.fields.get_value(bytes, 'Modem Support')

    if data == (b' ' * 12):
        return None

    try:
        d = data.decode('ascii')

        if d.startswith('MO'):
            return int(d[6:8])
    except (UnicodeDecodeError, ValueError):
        pass

    return f'Unknown ({data!r})'


def _parse_modem_game_version(header: BaseHeader) -> str | int | None:
    '''Parse modem support version from a Sega MD header.'''
    data = header.fields.get_value(bytes, 'Modem Support')

    if data == (b' ' * 12):
        return None

    try:
        d = data.decode('ascii')

        if d.startswith('MO'):
            return int(d[8])
    except (UnicodeDecodeError, ValueError):
        pass

    return f'Unknown ({data!r})'


def _parse_modem_region(header: BaseHeader) -> MDModemRegion:
    '''Parse modem support region from a Sega MD header.'''
    data = header.fields.get_value(bytes, 'Modem Support')

    if data == (b' ' * 12):
        return MDModemRegion(0)

    if data.startswith(b'MO'):
        match data[11:13]:
            case b'00':
                return MDModemRegion.JAPAN
            case b'10':
                return MDModemRegion.JAPAN | MDModemRegion.JAPAN_MIC
            case b'20':
                return MDModemRegion.OVERSEAS
            case b'30':
                return MDModemRegion.OVERSEAS | MDModemRegion.OVERSEAS_MIC
            case b'40':
                return MDModemRegion.JAPAN | MDModemRegion.OVERSEAS
            case b'50':
                return MDModemRegion.JAPAN | MDModemRegion.JAPAN_MIC | MDModemRegion.OVERSEAS | MDModemRegion.OVERSEAS_MIC
            case b'60':
                return MDModemRegion.JAPAN | MDModemRegion.OVERSEAS | MDModemRegion.OVERSEAS_MIC
            case b'70':
                return MDModemRegion.JAPAN | MDModemRegion.JAPAN_MIC | MDModemRegion.OVERSEAS

    return MDModemRegion.UNKNOWN


def _parse_region(header: BaseHeader) -> MDRegion:
    '''Parse the region information from a Sega MD header.

       There are two possible formats for this three character bytestring:
       - ‘Old’ style, which uses the characters J, U, and E to
         represent Japan, the Americas, and Europe. They may be in any
         order in the field, and there may be spaces anywhere in the
         field as well.
       - ‘New’ style, which uses a single hexadecimal digit as an
         ASCII character to represent a bitfield of regions:
           - Bit 0 is Japan
           - Bit 1 is an invalid region
           - Bit 2 is Americas
           - Bit 3 is Europe

       The questionable design of the new style means that a single `E`
       in the first character is ambiguous (Europe in the old style,
       all regions except Japan in the new style). Because the new style
       interpretation of this case would indicate an invalid region,
       it is always interpreted using the old style.

       As usual this field is padded with ASCII spaces.'''
    region = header.fields.get_value(bytes, 'Region Support')

    if region.endswith(b'  '):
        match chr(region[0]):
            case ' ':
                return MDRegion(0)
            case 'J':
                return MDRegion.JAPAN
            case 'U':
                return MDRegion.AMERICAS
            case 'E':
                return MDRegion.EUROPE
            case _:
                try:
                    return MDRegion(int(chr(region[0]), 16))
                except ValueError:
                    return MDRegion.INVALID
    else:
        ret = MDRegion(0)

        for char in region:
            match chr(char):
                case 'J':
                    ret |= MDRegion.JAPAN
                case 'U':
                    ret |= MDRegion.AMERICAS
                case 'E':
                    ret |= MDRegion.EUROPE
                case ' ':
                    pass
                case _:
                    ret |= MDRegion.INVALID

        return ret


def _validate_region(regions: MDRegion) -> ValidationStatus:
    '''Validate the region information for a Sega MD header.

       This is similar to validate_not_unknown(), but also rejects strings that include ‘Invalid’ and None values.'''
    if regions == MDRegion(0):
        return (False, 'No regions specified')

    if MDRegion.INVALID in regions:
        return (False, 'Invalid region specifier')

    return (True, '')


class MDHeader(FlatHeader):
    '''Class for Mega Drive, Genesis, 32X, Pico, and TeraDrive ROM headers.

       The MD/Genesis and Pico used functionally identical internal
       hardware, and while their ROM cartridges were not physically
       compatible, they used an identical cartridge format with the only
       easy differentiation being the system type field.

       The 32X used a cartridge format that was physically compatible
       with the MD/Genesis, as well as utilizing the same cartridge
       header format.

       The TeraDrive, aside from being quite possibly the most insane
       thing Sega has ever designed, also used the same cartridge header,
       even for the ‘286 Side’ software.

       In all cases, the header consists of 256 bytes starting at offset
       0x100 in the file, right after the interrupt vectors for the m68k
       CPU in the MD/Genesis/Pico.

       This header consists of:

       - The exact four bytes SEGA in ASCII. This is strictly checked
         by the console hardware, and systems with TMSS lockout hardware
         will refuse to boot without this being present
       - 12 printable ASCII bytes indicating the system type
       - 16 bytes for the copyright and release date, consisting of:
           - 3 bytes for the ASCII copyright symbol
           - A four ASCII character publisher ID followed by a space
           - A four digit copyright/release year, followed by a `.`
           - A 3 character release month
       - 48 Shift-JIS encoded bytes for the ‘domestic’ (Japanese) title for the game
       - 48 Shift-JIS encoded bytes for the ‘overseas’ (International) title for the game
       - 14 bytes for the serial number, consisting of:
           - 2 ASCII bytes for the software type, followed by a space
           - 8 ASCII bytes for the serial number itself, followed by a `-`
           - 2 ASCII digits for the ROM revision
       - 2 bytes for the ROM checksum
       - 16 ASCII bytes for a list of supported peripherals and features
       - 4 bytes for the ROM start address in the memory map (always 0x00000000)
       - 4 bytes for the ROM end address in the memory map
       - 4 bytes for the RAM start address in the memory map (always 0x00FF0000)
       - 4 bytes for the RAM end address in the memory map (always 0x00FFFFFF)
       - 12 bytes for information about extra memory on the cartridge
       - 12 bytes for information about modem support
       - 40 bytes of padding
       - 3 bytes for information about supported regions
       - 13 bytes of padding

       All padding in this format consists of ASCII space characters (0x20)

       When validating the header, this class checks that:
       - The exact bytes `SEGA` are present at the start of the header
       - The ASCII copyright symbol at bytes 17-19 is valid
       - The system type and software type are both recognized values
       - The ROM end address is no larger than 0x003FFFFF (this is the
         max size of the ROM region of the memory map)
       - The ROM start address and RAM addresses are valid'''
    META = FixedHeaderMeta(
        name='Sega Mega Drive / Genesis / 32X cartridge header',
        regex=MD_HEADER_REGEX,
        offset=0x100,
        required=True,
        fields=(
            HeaderFieldMeta(
                name='Sega Logo',
                type=FieldType.FIXED_STRING,
                size=4,
            ),
            HeaderFieldMeta(
                name='System Type',
                type=FieldType.FIXED_STRING,
                size=12,
            ),
            HeaderFieldMeta(
                name='Copyright and Release Date',
                type=FieldType.FIXED_STRING,
                size=16,
            ),
            HeaderFieldMeta(
                name='Domestic Game Title',
                type=FieldType.FIXED_STRING,
                size=48,
            ),
            HeaderFieldMeta(
                name='Overseas Game Title',
                type=FieldType.FIXED_STRING,
                size=48,
            ),
            HeaderFieldMeta(
                name='Serial Number',
                type=FieldType.FIXED_STRING,
                size=14,
            ),
            HeaderFieldMeta(
                name='ROM Checksum',
                type=FieldType.INTEGER,
                size=2,
            ),
            HeaderFieldMeta(
                name='Device Support',
                type=FieldType.FIXED_STRING,
                size=16,
            ),
            HeaderFieldMeta(
                name='ROM Start Address',
                type=FieldType.INTEGER,
                size=4,
            ),
            HeaderFieldMeta(
                name='ROM End Address',
                type=FieldType.INTEGER,
                size=4,
            ),
            HeaderFieldMeta(
                name='RAM Start Address',
                type=FieldType.INTEGER,
                size=4,
            ),
            HeaderFieldMeta(
                name='RAM End Address',
                type=FieldType.INTEGER,
                size=4,
            ),
            HeaderFieldMeta(
                name='Extra Memory',
                type=FieldType.FIXED_STRING,
                size=12,
            ),
            HeaderFieldMeta(
                name='Modem Support',
                type=FieldType.FIXED_STRING,
                size=12,
            ),
            HeaderFieldMeta(
                name='Padding 1',
                type=FieldType.FIXED_STRING,
                size=40,
            ),
            HeaderFieldMeta(
                name='Region Support',
                type=FieldType.FIXED_STRING,
                size=3,
            ),
            HeaderFieldMeta(
                name='Padding 2',
                type=FieldType.FIXED_STRING,
                size=13,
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
                name='System Type',
                parser=_parse_md_system_type,
                validator=validate_not_unknown,
                must_validate=True
            ),
            HeaderDataMeta(
                name='Publisher',
                parser=parse_ascii('Copyright and Release Date', None, slice(3, 7)),
            ),
            HeaderDataMeta(
                name='Copyright Year',
                parser=parse_ascii('Copyright and Release Date', None, slice(8, 12)),
            ),
            HeaderDataMeta(
                name='Release Month',
                parser=parse_ascii('Copyright and Release Date', None, slice(13, 16)),
            ),
            HeaderDataMeta(
                name='Domestic Game Title',
                parser=parse_decode('shift_jis_2004', 'Domestic Game Title'),
            ),
            HeaderDataMeta(
                name='Overseas Game Title',
                parser=parse_decode('shift_jis_2004', 'Overseas Game Title'),
            ),
            HeaderDataMeta(
                name='Software Type',
                parser=_parse_md_software_type,
                validator=validate_not_unknown,
                must_validate=True
            ),
            HeaderDataMeta(
                name='Serial Number',
                parser=parse_ascii('Serial Number', None, slice(3, 11)),
            ),
            HeaderDataMeta(
                name='ROM Version',
                parser=_parse_md_rom_version,
            ),
            HeaderDataMeta(
                name='ROM Checksum',
                validator=_validate_md_checksum,
            ),
            HeaderDataMeta(
                name='Supported Devices',
                parser=_parse_md_dev_support,
                validator=_validate_md_dev_support,
            ),
            HeaderDataMeta(
                name='ROM Start Address',
                validator=validate_via_header_regex,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='ROM End Address',
                validator=lambda x: (True, '') if x <= 0x3fffff else (False, 'ROM End Address too high'),
                must_validate=True,
            ),
            HeaderDataMeta(
                name='RAM Start Address',
                validator=validate_via_header_regex,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='RAM End Address',
                validator=validate_via_header_regex,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Extra Memory',
                parser=_parse_extra_mem,
                validator=validate_not_unknown,
            ),
            HeaderDataMeta(
                name='Modem Game ID',
                parser=_parse_modem_game_id,
                validator=validate_not_unknown,
            ),
            HeaderDataMeta(
                name='Modem Game Version',
                parser=_parse_modem_game_version,
                validator=validate_not_unknown,
            ),
            HeaderDataMeta(
                name='Modem Region Support',
                parser=_parse_modem_region,
                validator=validate_not_unknown,
            ),
            HeaderDataMeta(
                name='Region',
                parser=_parse_region,
                validator=_validate_region,
            ),
        ),
    )


class TMSSBoot(FlatROM):
    '''Class for TMSS Boot ROM images.'''
    META = FlatROMMeta(
        name='Sega TMSS Boot ROM',
        id='sega-tmss',
        aliases=frozenset({
            'tmss',
        }),
        file_extensions=frozenset({
            '.bin',
        }),
        platform='Sega Mega Drive / Genesis',
        minimum_size=0x400,
        headers=(
            MDHeader,
        ),
        ra_hash=RANotSupported,
        lr_crc=LibRetroCRC,
    )

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FlatHeader],
        path: Path,
        result: FormatMatch,
    ) -> FormatMatch:
        if headers['Sega Mega Drive / Genesis / 32X cartridge header']['Software Type'].value != MDSoftwareType.TMSS_BOOT:
            return FormatMatch.BAD_STRUCTURE

        return result


class MCDBoot(FlatROM):
    '''Class for Sega Mega CD Boot ROM images.'''
    META = FlatROMMeta(
        name='Sega Mega CD Boot ROM',
        id='sega-mcd-boot',
        aliases=frozenset({
            'mcd-boot',
        }),
        file_extensions=frozenset({
            '.bin',
        }),
        platform='Sega Mega CD / Sega CD',
        minimum_size=0x400,
        headers=(
            MDHeader,
        ),
        ra_hash=RANotSupported,
        lr_crc=LibRetroCRC,
    )

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FlatHeader],
        path: Path,
        result: FormatMatch
    ) -> FormatMatch:
        if headers['Sega Mega Drive / Genesis / 32X cartridge header']['Software Type'].value != MDSoftwareType.MCD_BOOT:
            return FormatMatch.BAD_STRUCTURE

        return result


class MegaDrive(FlatROM):
    '''Class for Mega Drive / Genesis format ROM images.'''
    META = FlatROMMeta(
        name='Sega Mega Drive / Genesis Cartridge Dump',
        id='sega-mega-drive',
        aliases=frozenset({
            'sega-md',
            'sega-genesis',
            'mega-drive',
            'genesis',
            'smd',
            'gen',
        }),
        file_extensions=frozenset({
            '.md',
            '.mdx',
            '.smd',
            '.sg',
            '.gen',
            '.68k',
        }),
        platform='Sega Mega Drive / Genesis',
        minimum_size=0x400,
        headers=(
            MDHeader,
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
        if not headers['Sega Mega Drive / Genesis / 32X cartridge header']['System Type'].value in {
            MDSystemType.MEGA_DRIVE,
            MDSystemType.EVERDRIVE,
            MDSystemType.SSF,
            MDSystemType.MEGAWIFI,
        }:
            return FormatMatch.BAD_STRUCTURE

        return result


class Pico(FlatROM):
    '''Class for Sega Pico format ROM images.'''
    META = FlatROMMeta(
        name='Sega Pico Cartridge Dump',
        id='sega-pico',
        aliases=frozenset({
            'pico',
        }),
        file_extensions=frozenset({
            '.md',
            '.mdx',
            '.smd',
            '.sg',
            '.gen',
            '.68k',
        }),
        platform='Sega Pico',
        minimum_size=0x400,
        headers=(
            MDHeader,
        ),
        ra_hash=RANotSupported,
        lr_crc=LibRetroCRC,
    )

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FlatHeader],
        path: Path,
        result: FormatMatch
    ) -> FormatMatch:
        if headers['Sega Mega Drive / Genesis / 32X cartridge header']['System Type'] != MDSystemType.PICO:
            return FormatMatch.BAD_STRUCTURE

        return result


class Sega32X(FlatROM):
    '''Class for Sega 32X format ROM images.'''
    META = FlatROMMeta(
        name='Sega 32X Cartridge Dump',
        id='sega-32x',
        aliases=frozenset({
            '32x',
        }),
        file_extensions=frozenset({
            '.32x',
        }),
        platform='Sega 32X',
        minimum_size=0x400,
        headers=(
            MDHeader,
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
        if headers['Sega Mega Drive / Genesis / 32X cartridge header']['System Type'] != MDSystemType.SEGA32X:
            return FormatMatch.BAD_STRUCTURE

        return result


class TeraDrive68k(FlatROM):
    '''Class for Sega TeraDrive format ROM images.'''
    META = FlatROMMeta(
        name='Sega TeraDrive Cartridge Dump (m68k boot)',
        id='sega-tera-drive-m68k',
        aliases=frozenset({
            'tera-drive-m68k',
            'sega-td-m68k',
        }),
        file_extensions=frozenset({
            '.68k',
        }),
        platform='Sega Tera Drive',
        minimum_size=0x400,
        headers=(
            MDHeader,
        ),
        ra_hash=RANotSupported,
        lr_crc=LibRetroCRC,
    )

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FlatHeader],
        path: Path,
        result: FormatMatch
    ) -> FormatMatch:
        if headers['Sega Mega Drive / Genesis / 32X cartridge header']['System Type'] != MDSystemType.TERA68K:
            return FormatMatch.BAD_STRUCTURE

        return result


class TeraDrivex86(FlatROM):
    '''Class for Sega TeraDrive format ROM images.'''
    META = FlatROMMeta(
        name='Sega TeraDrive Cartridge Dump (x86 boot)',
        id='sega-tera-drive-x86',
        aliases=frozenset({
            'tera-drive-x86',
            'sega-td-x86',
        }),
        file_extensions=frozenset({
            '.bin',
        }),
        platform='Sega Tera Drive',
        minimum_size=0x400,
        headers=(
            MDHeader,
        ),
        ra_hash=RANotSupported,
        lr_crc=LibRetroCRC,
    )

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FlatHeader],
        path: Path,
        result: FormatMatch
    ) -> FormatMatch:
        if headers['Sega Mega Drive / Genesis / 32X cartridge header']['System Type'] != MDSystemType.TERA286:
            return FormatMatch.BAD_STRUCTURE

        return result


TeraDrive: Final = CompoundROMFormat(
    name='Sega Tera Drive Cartridge Dump',
    id='sega-tera-drive',
    aliases=frozenset({
        'sega-td',
        'td',
    }),
    platform='Sega Tera Drive',
    formats=(
        TeraDrive68k,
        TeraDrivex86,
    ),
)
