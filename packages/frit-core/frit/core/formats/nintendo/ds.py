# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for decrypted Nintendo DS and Nintendo DSi ROMs.

   The header layouts follow GBATEK, DS Cartridge Header and DSi Cartridge
   Header:

   - https://problemkaputt.de/gbatek-ds-cartridge-header.htm
   - https://problemkaputt.de/gbatek-dsi-cartridge-header.htm

   All three formats share the same header layout, and are distinguished
   by the unit code at offset 0x12 and, for ROMs with a DSi extended
   header, the title ID file type at offset 0x234:

   - Nintendo DS cartridge dumps have a unit code of 0x00 (NDS only)
     or 0x02 (NDS with DSi enhancements), and either lack a DSi
     extended header or have a file type of 0x00 (cartridge).
   - Nintendo DSi cartridge dumps have a unit code of 0x03 (DSi only)
     and a file type of 0x00 (cartridge).
   - Nintendo DSi digital titles (DSiWare and system titles) have
     any other file type, regardless of their unit code.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'enum',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'frit.core.rom.header.core',
    'frit.core.rom.header.data',
    'frit.core.rom.header.fields',
    'frit.core.types.format',
    'frit.core.types.frozen',
    'frit.core.util',
    'hashlib',
    'logging',
    're',
    'typing',
)

import hashlib
import logging
import re

from enum import StrEnum
from typing import TYPE_CHECKING

from ...rom.base import FileSizeConstraint
from ...rom.flat import FlatROM
from ...rom.hash import DeferredHash, LibRetroCRC
from ...rom.header.core import BaseHeader, FixedHeader, VariableHeader
from ...rom.header.data import HeaderDataMeta, ValidationStatus, parse_ascii, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.format import FormatMatch
from ...types.frozen import frozendict
from ...util import file_size

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from typing import Final, Self

    from ...file import FileObjectInfo
    from ...rom.base import ROM
    from ...types.file import ROBinary

_LOGGER: Final = logging.getLogger(__name__)

# The CRC-16 of the Nintendo logo, which the BIOS checks instead of the logo itself.
NDS_LOGO_CRC: Final = 0xcf56

# The largest ARM9 or ARM7 binary that fits in main RAM on a Nintendo DS.
NDS_MAX_BINARY_SIZE: Final = 0x3b_fe00

# The amount of icon and title data included in the RetroAchievements hash.
_RA_ICON_SIZE: Final = 0xa00

# The size of each read when hashing the ARM9 and ARM7 binaries.
_RA_CHUNK_SIZE: Final = 0x1_0000

NDS_HEADER_REGEX: Final = re.compile(rb'''
[\x20-\x7e\0]{12}       # Game title
[\x20-\x7e\0]{4}        # Game code
[\x20-\x7e\0]{2}        # Maker code
[\x00\x02\x03]          # Unit code
[\x00-\x07]             # Encryption seed select
.                       # Device capacity
\0{7}                   # Reserved
.{320}                  # Remaining fields up to the logo checksum
\x56\xcf                # Nintendo logo checksum
.{34}                   # Header checksum and debug fields
''', re.VERBOSE | re.DOTALL)

DSI_HEADER_REGEX: Final = re.compile(rb'''
.{180}                  # Fields up to the title ID file type
.                       # Title ID file type
\x00\x03\x00            # Title ID platform (0x03 for DSi), surrounded by zeros
.{3528}                 # Remaining fields
''', re.VERBOSE | re.DOTALL)

NDS_FILE_SIZE: Final = FileSizeConstraint(
    minimum=0x200,
    maximum=512 * 1024 * 1024,
)

DSI_FILE_SIZE: Final = FileSizeConstraint(
    minimum=0x1000,
    maximum=512 * 1024 * 1024,
)


class NDSUnitCode(StrEnum):
    '''Enumerable of DS/DSi unit codes.'''
    __slots__ = ()
    NDS = 'Nintendo DS'
    NDS_DSI = 'Nintendo DS with DSi enhancements'
    DSI = 'Nintendo DSi'
    UNKNOWN = 'Unknown'


class NDSRegion(StrEnum):
    '''Enumerable of values of the NDS region field.'''
    __slots__ = ()
    NORMAL = 'Normal'
    CHINA = 'China'
    KOREA = 'Korea'
    UNKNOWN = 'Unknown'


class NDSDestination(StrEnum):
    '''Enumerable of destinations/languages encoded in the last character of a game code.'''
    __slots__ = ()
    ASIAN = 'Asian'
    AUSTRALIAN = 'Australian'
    CHINESE = 'Chinese'
    DANISH = 'Danish'
    DUTCH = 'Dutch'
    ENGLISH = 'English/USA'
    EUROPE = 'Europe'
    EUROPE_AUSTRALIA = 'Europe and Australia'
    EUROPE_OTHER = 'Europe (Other)'
    FRENCH = 'French'
    GERMAN = 'German'
    INTERNATIONAL = 'International'
    ITALIAN = 'Italian'
    JAPANESE = 'Japanese'
    KOREAN = 'Korean'
    NORWEGIAN = 'Norwegian'
    RUSSIAN = 'Russian'
    SPANISH = 'Spanish'
    SWEDISH = 'Swedish'
    USA_2 = 'USA #2'
    USA_AUSTRALIA = 'USA and Australia'
    UNKNOWN = 'Unknown'


class NDSCategory(StrEnum):
    '''Enumerable of title categories encoded in the first character of a game code.'''
    __slots__ = ()
    NDS = 'NDS game'
    DSI_EXCLUSIVE = 'DSi-exclusive game'
    DSIWARE_SYSTEM = 'DSiWare system utility'
    INFRARED = 'NDS or DSi-enhanced game with infrared port'
    DSIWARE = 'DSiWare'
    DEMO = 'NDS Nintendo Channel demo'
    EXTRA_HARDWARE = 'NDS or DSi game with extra hardware'
    DSI_ENHANCED = 'DSi-enhanced game'
    UNKNOWN = 'Unknown'


class DSiFileType(StrEnum):
    '''Enumerable of DSi title ID file types.'''
    __slots__ = ()
    CARTRIDGE = 'Cartridge'
    DSIWARE = 'DSiWare'
    SYSTEM_FUN_TOOLS = 'System Fun Tools'
    DATA = 'Non-executable data file'
    SYSTEM_BASE_TOOLS = 'System Base Tools'
    SYSTEM_MENU = 'System Menu'
    UNKNOWN = 'Unknown'


_DESTINATIONS: Final = frozendict({
    ord('A'): NDSDestination.ASIAN,
    ord('C'): NDSDestination.CHINESE,
    ord('D'): NDSDestination.GERMAN,
    ord('E'): NDSDestination.ENGLISH,
    ord('F'): NDSDestination.FRENCH,
    ord('H'): NDSDestination.DUTCH,
    ord('I'): NDSDestination.ITALIAN,
    ord('J'): NDSDestination.JAPANESE,
    ord('K'): NDSDestination.KOREAN,
    ord('L'): NDSDestination.USA_2,
    ord('M'): NDSDestination.SWEDISH,
    ord('N'): NDSDestination.NORWEGIAN,
    ord('O'): NDSDestination.INTERNATIONAL,
    ord('P'): NDSDestination.EUROPE,
    ord('Q'): NDSDestination.DANISH,
    ord('R'): NDSDestination.RUSSIAN,
    ord('S'): NDSDestination.SPANISH,
    ord('T'): NDSDestination.USA_AUSTRALIA,
    ord('U'): NDSDestination.AUSTRALIAN,
    ord('V'): NDSDestination.EUROPE_AUSTRALIA,
    ord('W'): NDSDestination.EUROPE_OTHER,
    ord('X'): NDSDestination.EUROPE_OTHER,
    ord('Y'): NDSDestination.EUROPE_OTHER,
    ord('Z'): NDSDestination.EUROPE_OTHER,
})

_CATEGORIES: Final = frozendict({
    ord('A'): NDSCategory.NDS,
    ord('B'): NDSCategory.NDS,
    ord('C'): NDSCategory.NDS,
    ord('D'): NDSCategory.DSI_EXCLUSIVE,
    ord('H'): NDSCategory.DSIWARE_SYSTEM,
    ord('I'): NDSCategory.INFRARED,
    ord('K'): NDSCategory.DSIWARE,
    ord('N'): NDSCategory.DEMO,
    ord('T'): NDSCategory.NDS,
    ord('U'): NDSCategory.EXTRA_HARDWARE,
    ord('V'): NDSCategory.DSI_ENHANCED,
    ord('Y'): NDSCategory.NDS,
})

_FILE_TYPES: Final = frozendict({
    0x00: DSiFileType.CARTRIDGE,
    0x04: DSiFileType.DSIWARE,
    0x05: DSiFileType.SYSTEM_FUN_TOOLS,
    0x0f: DSiFileType.DATA,
    0x15: DSiFileType.SYSTEM_BASE_TOOLS,
    0x17: DSiFileType.SYSTEM_MENU,
})

_DSI_REGIONS: Final = (
    'Japan',
    'USA',
    'Europe',
    'Australia',
    'China',
    'Korea',
)


def nds_crc16(data: bytes, crc: int = 0xffff) -> int:
    '''Calculate the CRC-16 used by the DS BIOS GetCRC16 function.

       This is the reflected CRC-16 with polynomial 0xa001, as described
       in GBATEK, BIOS Misc Functions.'''
    for b in data:
        crc ^= b

        for _ in range(8):
            crc = (crc >> 1) ^ 0xa001 if crc & 1 else crc >> 1

    return crc


def _parse_unit_code(header: BaseHeader) -> NDSUnitCode:
    '''Parse the unit code field.'''
    match header.fields.get_value(int, 'Unit Code'):
        case 0x00:
            return NDSUnitCode.NDS
        case 0x02:
            return NDSUnitCode.NDS_DSI
        case 0x03:
            return NDSUnitCode.DSI
        case _:
            return NDSUnitCode.UNKNOWN


def _parse_category(header: BaseHeader) -> NDSCategory:
    '''Parse the title category out of the first character of the game code.'''
    gcode = header.fields.get_value(bytes, 'Game Code')

    return _CATEGORIES.get(gcode[0], NDSCategory.UNKNOWN)


def _parse_destination(header: BaseHeader) -> NDSDestination:
    '''Parse the destination/language out of the last character of the game code.'''
    gcode = header.fields.get_value(bytes, 'Game Code')

    return _DESTINATIONS.get(gcode[-1], NDSDestination.UNKNOWN)


def _parse_device_capacity(header: BaseHeader) -> int:
    '''Parse the device capacity field into a size in bytes.'''
    return 0x2_0000 << header.fields.get_value(int, 'Device Capacity')


def _validate_device_capacity(capacity: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the ROM fits in the device capacity given by the header.'''
    size = file_size(file)

    if size <= capacity:
        return (True, '')

    return (False, f'ROM is larger than the device capacity (capacity: {capacity}, ROM size: {size})')


def _parse_nds_region(header: BaseHeader) -> NDSRegion | None:
    '''Parse the NDS region field, which is only present on ROMs without DSi support.'''
    if header.fields.get_value(int, 'Unit Code') & 0x02:
        return None

    match header.fields.get_value(int, 'Region / Permit Jump'):
        case 0x00:
            return NDSRegion.NORMAL
        case 0x40:
            return NDSRegion.KOREA
        case 0x80:
            return NDSRegion.CHINA
        case _:
            return NDSRegion.UNKNOWN


def _parse_dsi_only(field: str) -> Callable[[BaseHeader], int | None]:
    '''Create a parser for a field that is only present on ROMs with DSi support.'''
    def f(header: BaseHeader) -> int | None:
        if header.fields.get_value(int, 'Unit Code') & 0x02:
            return header.fields.get_value(int, field)

        return None

    return f


def _validate_binary_size(size: int) -> ValidationStatus:
    '''Validate that an ARM9 or ARM7 binary fits in main RAM.'''
    if size <= NDS_MAX_BINARY_SIZE:
        return (True, '')

    return (False, f'Binary is larger than {NDS_MAX_BINARY_SIZE:#x} bytes ({size:#x} bytes)')


def _validate_binary_location(name: str) -> Callable[[int, BaseHeader, ROBinary], ValidationStatus]:
    '''Create a validator checking that a binary given by its ROM offset field lies within the ROM.'''
    def f(offset: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
        end = offset + header.fields.get_value(int, f'{name} Size')
        size = file_size(file)

        if end <= size:
            return (True, '')

        return (False, f'{name} binary ends past the end of the ROM (end: {end:#x}, ROM size: {size:#x})')

    return f


def _validate_used_size(used: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the ROM is at least as large as the used ROM size given by the header.'''
    size = file_size(file)

    if used <= size:
        return (True, '')

    return (False, f'ROM is smaller than the used ROM size (used size: {used}, ROM size: {size})')


def _validate_logo(_value: bytes, header: BaseHeader, _file: ROBinary) -> ValidationStatus:
    '''Validate the Nintendo logo against the logo checksum, as the firmware does.'''
    actual = nds_crc16(header.fields.get_value(bytes, 'Nintendo Logo'))

    if actual == NDS_LOGO_CRC:
        return (True, '')

    return (False, f'Invalid Nintendo logo (checksum: {actual:#x}, expected: {NDS_LOGO_CRC:#x})')


def _validate_header_checksum(csum: int, header: BaseHeader, _file: ROBinary) -> ValidationStatus:
    '''Validate the header checksum, which covers the header up to the checksum itself.'''
    assert isinstance(header, FixedHeader)
    actual = nds_crc16(header.raw[:0x15e])

    if csum == actual:
        return (True, '')

    return (False, f'Invalid header checksum (expected: {csum:#x}, actual: {actual:#x})')


def _parse_file_type(header: BaseHeader) -> DSiFileType:
    '''Parse the title ID file type.'''
    return _FILE_TYPES.get(header.fields.get_value(int, 'Title ID File Type'), DSiFileType.UNKNOWN)


def _parse_dsi_regions(header: BaseHeader) -> list[str]:
    '''Parse the DSi region flags into a list of regions.'''
    flags = header.fields.get_value(int, 'Region Flags')

    if flags == 0xffff_ffff:
        return ['Region Free']

    return [r for i, r in enumerate(_DSI_REGIONS) if flags & (1 << i)]


def _validate_emagcode(emagcode: bytes, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the title ID emagcode is the game code spelled backwards.'''
    file.seek(0x0c)
    gcode = file.read(4)

    if emagcode == gcode[::-1]:
        return (True, '')

    return (False, f'Title ID does not match game code (title ID: {emagcode!r}, game code: {gcode!r})')


def _int_field(name: str, size: int = 4) -> HeaderFieldMeta:
    '''Shorthand for a little-endian integer header field.'''
    return HeaderFieldMeta(name=name, type=FieldType.INTEGER, size=size, little_endian=True)


def _bytes_field(name: str, size: int) -> HeaderFieldMeta:
    '''Shorthand for a fixed-size raw data header field.'''
    return HeaderFieldMeta(name=name, type=FieldType.FIXED_STRING, size=size)


class NDSHeader(
    FixedHeader,
    name='Nintendo DS cartridge header',
    regex=NDS_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        _bytes_field('Game Title', 12),
        _bytes_field('Game Code', 4),
        _bytes_field('Maker Code', 2),
        _int_field('Unit Code', 1),
        _int_field('Encryption Seed Select', 1),
        _int_field('Device Capacity', 1),
        _bytes_field('Reserved 1', 7),
        _int_field('DSi Flags', 1),
        _int_field('Region / Permit Jump', 1),
        _int_field('ROM Version', 1),
        _int_field('Autostart', 1),
        _int_field('ARM9 ROM Offset'),
        _int_field('ARM9 Entry Address'),
        _int_field('ARM9 RAM Address'),
        _int_field('ARM9 Size'),
        _int_field('ARM7 ROM Offset'),
        _int_field('ARM7 Entry Address'),
        _int_field('ARM7 RAM Address'),
        _int_field('ARM7 Size'),
        _int_field('File Name Table Offset'),
        _int_field('File Name Table Size'),
        _int_field('File Allocation Table Offset'),
        _int_field('File Allocation Table Size'),
        _int_field('ARM9 Overlay Offset'),
        _int_field('ARM9 Overlay Size'),
        _int_field('ARM7 Overlay Offset'),
        _int_field('ARM7 Overlay Size'),
        _int_field('Normal Command Settings'),
        _int_field('KEY1 Command Settings'),
        _int_field('Icon/Title Offset'),
        _int_field('Secure Area Checksum', 2),
        _int_field('Secure Area Delay', 2),
        _int_field('ARM9 Auto Load Hook Address'),
        _int_field('ARM7 Auto Load Hook Address'),
        _bytes_field('Secure Area Disable', 8),
        _int_field('Total Used ROM Size'),
        _int_field('ROM Header Size'),
        _int_field('ARM9 Parameters Table Offset'),
        _int_field('ARM7 Parameters Table Offset'),
        _int_field('NTR ROM Region End', 2),
        _int_field('TWL ROM Region Start', 2),
        _int_field('NAND End of ROM Area', 2),
        _int_field('NAND Start of RW Area', 2),
        _bytes_field('Reserved 2', 0x18),
        _bytes_field('Reserved 3', 0x10),
        _bytes_field('Nintendo Logo', 0x9c),
        _int_field('Nintendo Logo Checksum', 2),
        _int_field('Header Checksum', 2),
        _int_field('Debug ROM Offset'),
        _int_field('Debug Size'),
        _int_field('Debug RAM Address'),
        _bytes_field('Reserved 4', 0x14),
    ),
    data=(
        HeaderDataMeta(
            name='Game Title',
            parser=parse_ascii('Game Title'),
        ),
        HeaderDataMeta(
            name='Game Code',
            parser=parse_ascii('Game Code'),
        ),
        HeaderDataMeta(
            name='Category',
            parser=_parse_category,
        ),
        HeaderDataMeta(
            name='Destination / Language',
            parser=_parse_destination,
        ),
        HeaderDataMeta(
            name='Maker Code',
            parser=parse_ascii('Maker Code'),
        ),
        HeaderDataMeta(
            name='Unit Code',
            parser=_parse_unit_code,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Encryption Seed Select',
            type=int,
        ),
        HeaderDataMeta(
            name='Device Capacity',
            parser=_parse_device_capacity,
            validator=_validate_device_capacity,
            size_check=True,
        ),
        HeaderDataMeta(
            name='NDS Region',
            parser=_parse_nds_region,
        ),
        HeaderDataMeta(
            name='DSi Flags',
            parser=_parse_dsi_only('DSi Flags'),
        ),
        HeaderDataMeta(
            name='DSi Permit Jump',
            parser=_parse_dsi_only('Region / Permit Jump'),
        ),
        HeaderDataMeta(
            name='ROM Version',
            type=int,
        ),
        HeaderDataMeta(
            name='Autostart',
            type=int,
        ),
        HeaderDataMeta(
            name='ARM9 ROM Offset',
            validator=_validate_binary_location('ARM9'),
        ),
        HeaderDataMeta(
            name='ARM9 Entry Address',
            type=int,
        ),
        HeaderDataMeta(
            name='ARM9 RAM Address',
            type=int,
        ),
        HeaderDataMeta(
            name='ARM9 Size',
            validator=_validate_binary_size,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='ARM7 ROM Offset',
            validator=_validate_binary_location('ARM7'),
        ),
        HeaderDataMeta(
            name='ARM7 Entry Address',
            type=int,
        ),
        HeaderDataMeta(
            name='ARM7 RAM Address',
            type=int,
        ),
        HeaderDataMeta(
            name='ARM7 Size',
            validator=_validate_binary_size,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Icon/Title Offset',
            type=int,
        ),
        HeaderDataMeta(
            name='Secure Area Checksum',
            type=int,
        ),
        HeaderDataMeta(
            name='Total Used ROM Size',
            validator=_validate_used_size,
            size_check=True,
        ),
        HeaderDataMeta(
            name='ROM Header Size',
            type=int,
        ),
        HeaderDataMeta(
            name='Nintendo Logo',
            validator=_validate_logo,
        ),
        HeaderDataMeta(
            name='Nintendo Logo Checksum',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Header Checksum',
            validator=_validate_header_checksum,
            must_validate=True,
        ),
    ),
):
    '''Class for the Nintendo DS cartridge header.

       This is the first 0x180 bytes of the header found at the start of
       every DS and DSi ROM, which is common to both platforms. Some
       fields that are reserved on the DS have other meanings on the DSi.

       When validating the header, this class checks that:

       - The unit code is 0x00, 0x02, or 0x03.
       - The encryption seed select is between 0x00 and 0x07.
       - The reserved bytes at offset 0x15 are zero.
       - The Nintendo logo checksum at offset 0x15c is 0xcf56. Like the
         BIOS, this does not require the logo itself to be correct,
         though the logo is checked as part of non-mandatory validation.
       - The header checksum at offset 0x15e is correct.
       - The ARM9 and ARM7 binaries are no larger than 0x3bfe00 bytes.'''
    __slots__ = ()


class DSiHeader(
    FixedHeader,
    name='Nintendo DSi extended cartridge header',
    regex=DSI_HEADER_REGEX,
    offset=0x180,
    required=True,
    fields=(
        _bytes_field('Global MBK1-MBK5 Settings', 20),
        _bytes_field('ARM9 MBK6-MBK8 Settings', 12),
        _bytes_field('ARM7 MBK6-MBK8 Settings', 12),
        _bytes_field('Global MBK9 Setting', 3),
        _int_field('Global WRAMCNT Setting', 1),
        _int_field('Region Flags'),
        _int_field('Access Control'),
        _int_field('ARM7 SCFG_EXT7 Setting'),
        _bytes_field('Reserved 1', 3),
        _int_field('Flags', 1),
        _int_field('ARM9i ROM Offset'),
        _int_field('Reserved 2'),
        _int_field('ARM9i RAM Address'),
        _int_field('ARM9i Size'),
        _int_field('ARM7i ROM Offset'),
        _int_field('SD/MMC Device List Address'),
        _int_field('ARM7i RAM Address'),
        _int_field('ARM7i Size'),
        _int_field('Digest NTR Region Offset'),
        _int_field('Digest NTR Region Size'),
        _int_field('Digest TWL Region Offset'),
        _int_field('Digest TWL Region Size'),
        _int_field('Digest Sector Hashtable Offset'),
        _int_field('Digest Sector Hashtable Size'),
        _int_field('Digest Block Hashtable Offset'),
        _int_field('Digest Block Hashtable Size'),
        _int_field('Digest Sector Size'),
        _int_field('Digest Block Sector Count'),
        _int_field('Icon/Title Size'),
        _bytes_field('Shared2 File Sizes 1', 2),
        _int_field('EULA Version', 1),
        _int_field('Use Ratings', 1),
        _int_field('Total Used ROM Size'),
        _bytes_field('Shared2 File Sizes 2', 4),
        _int_field('ARM9i Parameters Table Offset'),
        _int_field('ARM7i Parameters Table Offset'),
        _int_field('Modcrypt Area 1 Offset'),
        _int_field('Modcrypt Area 1 Size'),
        _int_field('Modcrypt Area 2 Offset'),
        _int_field('Modcrypt Area 2 Size'),
        _bytes_field('Title ID Emagcode', 4),
        _int_field('Title ID File Type', 1),
        _bytes_field('Title ID Platform', 3),
        _int_field('Public Save Size'),
        _int_field('Private Save Size'),
        _bytes_field('Reserved 3', 0xb0),
        _bytes_field('Age Ratings', 0x10),
        _bytes_field('ARM9 HMAC', 20),
        _bytes_field('ARM7 HMAC', 20),
        _bytes_field('Digest Master HMAC', 20),
        _bytes_field('Icon/Title HMAC', 20),
        _bytes_field('ARM9i HMAC', 20),
        _bytes_field('ARM7i HMAC', 20),
        _bytes_field('Reserved 4', 20),
        _bytes_field('Reserved 5', 20),
        _bytes_field('ARM9 HMAC Without Secure Area', 20),
        _bytes_field('Reserved 6', 0xa4c),
        _bytes_field('Reserved 7', 0x180),
        _bytes_field('RSA Signature', 0x80),
    ),
    data=(
        HeaderDataMeta(
            name='Region Flags',
            parser=_parse_dsi_regions,
        ),
        HeaderDataMeta(
            name='Access Control',
            type=int,
        ),
        HeaderDataMeta(
            name='Flags',
            type=int,
        ),
        HeaderDataMeta(
            name='ARM9i ROM Offset',
            type=int,
        ),
        HeaderDataMeta(
            name='ARM9i RAM Address',
            type=int,
        ),
        HeaderDataMeta(
            name='ARM9i Size',
            type=int,
        ),
        HeaderDataMeta(
            name='ARM7i ROM Offset',
            type=int,
        ),
        HeaderDataMeta(
            name='ARM7i RAM Address',
            type=int,
        ),
        HeaderDataMeta(
            name='ARM7i Size',
            type=int,
        ),
        HeaderDataMeta(
            name='Icon/Title Size',
            type=int,
        ),
        HeaderDataMeta(
            name='Total Used ROM Size',
            validator=_validate_used_size,
            size_check=True,
        ),
        HeaderDataMeta(
            name='Title ID Emagcode',
            validator=_validate_emagcode,
        ),
        HeaderDataMeta(
            name='Title ID File Type',
            parser=_parse_file_type,
        ),
        HeaderDataMeta(
            name='Public Save Size',
            type=int,
        ),
        HeaderDataMeta(
            name='Private Save Size',
            type=int,
        ),
    ),
):
    '''Class for the Nintendo DSi extended cartridge header.

       This covers offsets 0x180 to 0xfff of the header of DSi-enhanced
       and DSi-exclusive cartridges and of DSi digital titles.

       When validating the header, this class checks that the title ID
       platform bytes at offset 0x235 are 0x00, 0x03, 0x00, marking the
       title as a DSi title.'''
    __slots__ = ()


class DSiEnhancedHeader(
    DSiHeader,
    name='Nintendo DSi extended cartridge header (optional)',
    regex=DSI_HEADER_REGEX,
    offset=0x180,
    required=False,
    fields=DSiHeader.META.fields,
    data=DSiHeader.META.data,
):
    '''Class for the optional DSi extended header of Nintendo DS ROMs.

       This is identical to DSiHeader, except that it is not required,
       as only DSi-enhanced Nintendo DS cartridges have it.'''
    __slots__ = ()


def ra_nds_hash(file: ROBinary) -> str:
    '''Compute the RetroAchievements hash of a DS or DSi ROM.

       This follows rc_hash_nintendo_ds() in rcheevos
       (https://github.com/RetroAchievements/rcheevos/blob/develop/src/hash/rc_hash_rom.c),
       which hashes the MD5 of the following, in order:

       - The first 0x160 bytes of the header.
       - The ARM9 binary.
       - The ARM7 binary.
       - 0xa00 bytes of icon and title data, starting at the icon/title
         offset, padded with zeros if the ROM ends before then.

       Unlike rcheevos, this does not skip SuperCard headers, as the formats
       using it do not match ROMs that have one. Binaries that extend past
       the end of the ROM are also padded with zeros, where rcheevos would
       use undefined data.'''
    _LOGGER.info('Computing RetroAchievements hash for Nintendo DS ROM')
    state = hashlib.md5(usedforsecurity=False)
    file.seek(0)
    header = file.read(0x160)
    state.update(header)

    def le32(offset: int) -> int:
        return int.from_bytes(header[offset:offset + 4], 'little')

    for offset, size in ((le32(0x20), le32(0x2c)), (le32(0x30), le32(0x3c)), (le32(0x68), _RA_ICON_SIZE)):
        file.seek(offset)

        while size > 0:
            data = file.read(min(size, _RA_CHUNK_SIZE))

            if not data:
                data = bytes(size)

            state.update(data)
            size -= len(data)

    return state.hexdigest()


class RANDSHash(
    DeferredHash,
    name='Custom (MD5 of header, ARM9 and ARM7 binaries, and icon)',
):
    '''Deferred hash implementing the RetroAchievements hash for DS and DSi ROMs.

       See ra_nds_hash() for details.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        self.__value = ra_nds_hash(rom['patched'])

    @property
    def value(self: Self) -> str:
        return self.__value


def _file_type(headers: Mapping[str, FixedHeader | VariableHeader]) -> DSiFileType | None:
    '''Return the title ID file type of the parsed headers, or None if there is no DSi extended header.'''
    for name in (DSiHeader.META.name, DSiEnhancedHeader.META.name):
        if name in headers:
            value = headers[name]['Title ID File Type'].value
            assert isinstance(value, DSiFileType)

            return value

    return None


class NintendoDS(
    FlatROM,
    name='Nintendo DS Decrypted Cartridge Dump',
    id='nintendo-ds-decrypted',
    aliases=frozenset({
        'nds',
        'nds-decrypted',
        'nintendo-ds',
    }),
    file_extensions=frozenset({
        '.nds',
        '.srl',
    }),
    platform='Nintendo DS',
    headers=(
        NDSHeader,
        DSiEnhancedHeader,
    ),
    file_size=NDS_FILE_SIZE,
    ra_hash=RANDSHash,
    lr_crc=LibRetroCRC,
):
    '''Class for decrypted Nintendo DS cartridge dumps.

       This covers both NDS-only cartridges (unit code 0x00) and
       DSi-enhanced cartridges (unit code 0x02). DSi digital titles are
       excluded based on the file type in the DSi extended header, which
       NDS-only cartridges lack.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if headers[NDSHeader.META.name]['Unit Code'].value == NDSUnitCode.DSI:
            return FormatMatch.BAD_STRUCTURE

        if _file_type(headers) not in {None, DSiFileType.CARTRIDGE}:
            return FormatMatch.BAD_STRUCTURE

        return result


class NintendoDSi(
    FlatROM,
    name='Nintendo DSi Decrypted Cartridge Dump',
    id='nintendo-dsi-decrypted',
    aliases=frozenset({
        'ndsi',
        'ndsi-decrypted',
        'nintendo-dsi',
    }),
    file_extensions=frozenset({
        '.dsi',
        '.nds',
        '.ndsi',
        '.srl',
    }),
    platform='Nintendo DSi',
    headers=(
        NDSHeader,
        DSiHeader,
    ),
    file_size=DSI_FILE_SIZE,
    ra_hash=RANDSHash,
    lr_crc=LibRetroCRC,
):
    '''Class for decrypted Nintendo DSi-exclusive cartridge dumps.

       These have a unit code of 0x03 and a title ID file type of 0x00
       (cartridge).'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if headers[NDSHeader.META.name]['Unit Code'].value != NDSUnitCode.DSI:
            return FormatMatch.BAD_STRUCTURE

        if _file_type(headers) != DSiFileType.CARTRIDGE:
            return FormatMatch.BAD_STRUCTURE

        return result


class NintendoDSiDigital(
    FlatROM,
    name='Nintendo DSi Decrypted Digital Title',
    id='nintendo-dsi-digital-decrypted',
    aliases=frozenset({
        'dsi-digital',
        'dsi-digital-decrypted',
        'dsiware',
        'dsiware-decrypted',
        'nintendo-dsi-digital',
        'nintendo-dsiware',
        'nintendo-dsiware-decrypted',
    }),
    file_extensions=frozenset({
        '.dsi',
        '.nds',
        '.srl',
    }),
    platform='Nintendo DSi',
    headers=(
        NDSHeader,
        DSiHeader,
    ),
    file_size=DSI_FILE_SIZE,
    ra_hash=RANDSHash,
    lr_crc=LibRetroCRC,
):
    '''Class for decrypted Nintendo DSi digital titles, such as DSiWare and system titles.

       These have a title ID file type other than 0x00 (cartridge),
       regardless of their unit code, as some digital titles that run in
       NDS mode have a unit code of 0x00.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if _file_type(headers) == DSiFileType.CARTRIDGE:
            return FormatMatch.BAD_STRUCTURE

        return result
