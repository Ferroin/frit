# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Sega MegaDrive/Genesis/32X/Pico ROMs.'''

from __future__ import annotations

import logging
import os
import re
import struct

from typing import TYPE_CHECKING, Final, cast

from frozendict import frozendict

from ..base import RAMD5, CompoundROMFormat, FlatHeaderROM, FormatInfo, FormatMatch, LibretroCRC, RAUnsupported
from ..header.core import FixedHeaderMeta, ROMHeader
from ..header.data import HeaderDataMeta, ValidationStatus, parse_ascii, parse_decode, validate_not_unknown, validate_via_header_regex
from ..header.fields import FieldType, HeaderFieldMeta

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ...file import ROMFile
    from ...types.file import ROBinaryFile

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

DEVICE_SUPPORT_MAP: Final = frozendict({
    ord('J'): '3-button controller',
    ord('6'): '6-button controller',
    ord('0'): 'Master System controller',
    ord('A'): 'Analog joystick',
    ord('4'): 'Multitap',
    ord('G'): 'Lightgun',
    ord('L'): 'Activator',
    ord('M'): 'Mouse',
    ord('B'): 'Trackball',
    ord('T'): 'Tablet',
    ord('V'): 'Paddle',
    ord('K'): 'Keyboard or keypad',
    ord('R'): 'RS-232',
    ord('P'): 'Printer',
    ord('C'): 'CD-ROM (Mega CD)',
    ord('F'): 'Floppy drive',
    ord('D'): 'Download',
})


def _parse_md_system_type(header: ROMHeader) -> str:
    '''Parse a Sega MD cartridge header system type value.'''
    sys_type = header.fields.get_value(bytes, 'System Type').rstrip()

    match sys_type:
        case b' MEGA DRIVE' | b' GENESIS':
            return 'Sega Mega Drive / Genesis'
        case b' 32X':
            return 'Sega 32X'
        case b' EVERDRIVE':
            return 'Sega Mega Drive / Genesis (with Everdrive extensions)'
        case b' SSF':
            return 'Sega Mega Drive / Genesis (with Mega Everdrive extensions)'
        case b' MEGAWIFI':
            return 'Sega Mega Drive / Genesis (with Mega WiFi extensions)'
        case b' PICO':
            return 'Sega Pico'
        case b' TERA68K':
            return 'Sega Tera Drive (boot from 68k side)'
        case b' TERA286':
            return 'Sega Tera Drive (boot from x86 side)'
        case _:
            return f'Unknown ({sys_type!r})'


def _parse_md_software_type(header: ROMHeader) -> str:
    '''Parse a Sega MD cartridge header software type value.'''
    f = header.fields.get_value(bytes, 'Serial Number')

    match f[0:2]:
        case b'GM':
            return 'Game'
        case b'AI':
            return 'Aid'
        case b'OS':
            return 'Boot ROM (TMSS)'
        case b'BR':
            return 'Boot ROM (Mega CD)'
        case _:
            return 'Unknown ({f[0:2]!r})'


def _parse_md_rom_version(header: ROMHeader) -> int:
    '''Parse the ROM version from a Sega MD cartridge header.'''
    f = header.fields.get_value(bytes, 'Serial Number')
    return int(f[-2:].decode('ascii'))


def _validate_md_checksum(value: int, _header: ROMHeader, file: ROBinaryFile) -> ValidationStatus:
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


def _parse_md_dev_support(header: ROMHeader) -> list[str]:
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


def _parse_extra_mem(header: ROMHeader) -> str | None:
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


def _parse_modem_game_id(header: ROMHeader) -> str | int | None:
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


def _parse_modem_game_version(header: ROMHeader) -> str | int | None:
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


def _parse_modem_region(header: ROMHeader) -> str | None:
    '''Parse modem support region from a Sega MD header.'''
    data = header.fields.get_value(bytes, 'Modem Support')

    if data == (b' ' * 12):
        return None

    if data.startswith(b'MO'):
        match data[11:13]:
            case b'00':
                return 'Japan Only (No Mic)'
            case b'10':
                return 'Japan Only (With Mic)'
            case b'20':
                return 'Overseas Only (No Mic)'
            case b'30':
                return 'Overseas Only (With Mic)'
            case b'40':
                return 'Japan (No Mic) and Overseas (No Mic)'
            case b'50':
                return 'Japan (With Mic) and Overseas (With Mic)'
            case b'60':
                return 'Japan (No Mic) and Overseas (With Mic)'
            case b'70':
                return 'Japan (With Mic) and Overseas (No Mic)'
            case _:
                return f'Unknown region ({data[11:13]!r})'

    return f'Unknown ({data!r})'


def _parse_region(header: ROMHeader) -> str | None:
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
            case '0' | ' ':
                return None
            case '1':
                return 'Japan'
            case '2':
                return 'Invalid'
            case '3':
                return 'Japan, Invalid'
            case '4':
                return 'Americas'
            case '5':
                return 'Japan, Americas'
            case '6':
                return 'Invalid, Americas'
            case '7':
                return 'Japan, Invalid, Americas'
            case '8':
                return 'Europe'
            case '9':
                return 'Japan, Europe'
            case 'A':
                return 'Invalid, Europe'
            case 'B':
                return 'Americas, Europe'
            case 'C':
                return 'Japan, Invalid, Europe'
            case 'D':
                return 'Japan, Americas, Europe'
            case 'E':
                return 'Europe'  # See docstring
            case 'F':
                return 'Japan, Invalid, Americas, Europe'
            case _:
                return 'Unknown'
    else:
        ret = []

        for char in region:
            match chr(char):
                case 'J':
                    ret.append('Japan')
                case 'U':
                    ret.append('Americas')
                case 'E':
                    ret.append('Europe')
                case _:
                    ret.append('Unknown')

        return ', '.join(ret)


def _validate_region(regions: str | None) -> ValidationStatus:
    '''Validate the region information for a Sega MD header.

       This is similar to validate_not_unknown(), but also rejects strings that include ‘Invalid’ and None values.'''
    if regions is None:
        return (False, 'No regions specified')

    if 'Unknown' in regions:
        return (False, 'Unknown region value')

    if 'Invalid' in regions:
        return (False, 'Invalid region specifier')

    return (True, '')


class MDHeader(ROMHeader):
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


class TMSSBoot(FlatHeaderROM):
    '''Class for TMSS Boot ROM images.'''
    META = FormatInfo(
        name='Sega TMSS Boot ROM',
        id='sega-tmss',
        aliases=frozenset({
            'tmss',
        }),
        file_extensions=frozenset({
            '.bin',
        }),
        bin_valid=True,
        platform='Sega Mega Drive / Genesis',
        minimum_size=0x400,
        headers=(
            MDHeader,
        ),
        ra_hash=RAUnsupported,
        lr_crc=LibretroCRC,
    )

    @classmethod
    def _extra_match_checks(
        cls: type[FlatHeaderROM],
        headers: Sequence[ROMHeader],
        rom: ROMFile,
        result: FormatMatch
    ) -> FormatMatch:
        if headers[0]['Software Type'].value != 'Boot ROM (TMSS)':
            return FormatMatch.BAD_STRUCTURE

        return result


class MCDBoot(FlatHeaderROM):
    '''Class for Sega Mega CD Boot ROM images.'''
    META = FormatInfo(
        name='Sega Mega CD Boot ROM',
        id='sega-mcd-boot',
        aliases=frozenset({
            'mcd-boot',
        }),
        file_extensions=frozenset({
            '.bin',
        }),
        bin_valid=True,
        platform='Sega Mega CD / Sega CD',
        minimum_size=0x400,
        headers=(
            MDHeader,
        ),
        ra_hash=RAUnsupported,
        lr_crc=LibretroCRC,
    )

    @classmethod
    def _extra_match_checks(
        cls: type[FlatHeaderROM],
        headers: Sequence[ROMHeader],
        rom: ROMFile,
        result: FormatMatch
    ) -> FormatMatch:
        if headers[0]['Software Type'].value != 'Boot ROM (Mega CD)':
            return FormatMatch.BAD_STRUCTURE

        return result


class MegaDrive(FlatHeaderROM):
    '''Class for Mega Drive / Genesis format ROM images.'''
    META = FormatInfo(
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
        bin_valid=True,
        platform='Sega Mega Drive / Genesis',
        minimum_size=0x400,
        headers=(
            MDHeader,
        ),
        ra_hash=RAMD5,
        lr_crc=LibretroCRC,
    )

    @classmethod
    def _extra_match_checks(
        cls: type[FlatHeaderROM],
        headers: Sequence[ROMHeader],
        rom: ROMFile,
        result: FormatMatch
    ) -> FormatMatch:
        if not headers[0]['System Type'].value.startswith('Sega Mega Drive / Genesis'):
            return FormatMatch.BAD_STRUCTURE

        if not headers[0]['Software Type'].value in {'Game', 'Aid'}:
            return FormatMatch.BAD_STRUCTURE

        return result


class Pico(FlatHeaderROM):
    '''Class for Sega Pico format ROM images.'''
    META = FormatInfo(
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
        bin_valid=True,
        platform='Sega Pico',
        minimum_size=0x400,
        headers=(
            MDHeader,
        ),
        ra_hash=RAUnsupported,
        lr_crc=LibretroCRC,
    )

    @classmethod
    def _extra_match_checks(
        cls: type[FlatHeaderROM],
        headers: Sequence[ROMHeader],
        rom: ROMFile,
        result: FormatMatch
    ) -> FormatMatch:
        if headers[0]['System Type'] != 'Sega Pico':
            return FormatMatch.BAD_STRUCTURE

        if not headers[0]['Software Type'].value in {'Game', 'Aid'}:
            return FormatMatch.BAD_STRUCTURE

        return result


class Sega32X(FlatHeaderROM):
    '''Class for Sega 32X format ROM images.'''
    META = FormatInfo(
        name='Sega 32X Cartridge Dump',
        id='sega-32x',
        aliases=frozenset({
            '32x',
        }),
        file_extensions=frozenset({
            '.32x',
        }),
        bin_valid=True,
        platform='Sega 32X',
        minimum_size=0x400,
        headers=(
            MDHeader,
        ),
        ra_hash=RAMD5,
        lr_crc=LibretroCRC,
    )

    @classmethod
    def _extra_match_checks(
        cls: type[FlatHeaderROM],
        headers: Sequence[ROMHeader],
        rom: ROMFile,
        result: FormatMatch
    ) -> FormatMatch:
        if headers[0]['System Type'] != 'Sega 32X':
            return FormatMatch.BAD_STRUCTURE

        if not headers[0]['Software Type'].value in {'Game', 'Aid'}:
            return FormatMatch.BAD_STRUCTURE

        return result


class TeraDrive68k(FlatHeaderROM):
    '''Class for Sega TeraDrive format ROM images.'''
    META = FormatInfo(
        name='Sega TeraDrive Cartridge Dump (m68k boot)',
        id='sega-tera-drive-m68k',
        aliases=frozenset({
            'tera-drive-m68k',
            'sega-td-m68k',
        }),
        file_extensions=frozenset({
            '.68k',
        }),
        bin_valid=True,
        platform='Sega Tera Drive',
        minimum_size=0x400,
        headers=(
            MDHeader,
        ),
        ra_hash=RAUnsupported,
        lr_crc=LibretroCRC,
    )

    @classmethod
    def _extra_match_checks(
        cls: type[FlatHeaderROM],
        headers: Sequence[ROMHeader],
        rom: ROMFile,
        result: FormatMatch
    ) -> FormatMatch:
        if headers[0]['System Type'] != 'Sega Tera Drive (boot from 68k side)':
            return FormatMatch.BAD_STRUCTURE

        if not headers[0]['Software Type'].value in {'Game', 'Aid'}:
            return FormatMatch.BAD_STRUCTURE

        return result


class TeraDrivex86(FlatHeaderROM):
    '''Class for Sega TeraDrive format ROM images.'''
    META = FormatInfo(
        name='Sega TeraDrive Cartridge Dump (x86 boot)',
        id='sega-tera-drive-x86',
        aliases=frozenset({
            'tera-drive-x86',
            'sega-td-x86',
        }),
        file_extensions=frozenset({
            '.bin',
        }),
        bin_valid=True,
        platform='Sega Tera Drive',
        minimum_size=0x400,
        headers=(
            MDHeader,
        ),
        ra_hash=RAUnsupported,
        lr_crc=LibretroCRC,
    )

    @classmethod
    def _extra_match_checks(
        cls: type[FlatHeaderROM],
        headers: Sequence[ROMHeader],
        rom: ROMFile,
        result: FormatMatch
    ) -> FormatMatch:
        if headers[0]['System Type'] != 'Sega Tera Drive (boot from x86 side)':
            return FormatMatch.BAD_STRUCTURE

        if not headers[0]['Software Type'].value in {'Game', 'Aid'}:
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
