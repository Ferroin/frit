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
     any other file type, regardless of their unit code.

   Each format also has a variant for ROMs prefixed with the 512-byte
   header used by the SuperCard flash cartridge. That header is only
   identified by the values that rcheevos checks to detect it in
   rc_hash_nintendo_ds()
   (https://github.com/RetroAchievements/rcheevos/blob/develop/src/hash/rc_hash_rom.c):
   the first four bytes are 0x2E, 0x00, 0x00, 0xEA, and the four bytes at
   offset 0xB0 are 0x44, 0x46, 0x96, 0x00.

   DSi digital titles are also supported in the TAD format used to
   distribute them.'''

import logging
import re

from enum import StrEnum
from typing import TYPE_CHECKING
lazy import hashlib

from .wad import _TMD
from ..platform import Platform
from ...rom.base import ROM, FileSizeConstraint, ROMConverter, ROMMedia
from ...rom.cartridge.rom_weaver import OLD_FOOTER_SIZE, RomWeaverFlatROM, convert_trim
from ...rom.flat import FlatROM, HeaderROM, convert_strip_header
from ...rom.hash import DeferredHash, LibRetroCRC, RANotSupported
from ...rom.header.core import BaseHeader, FixedHeader, VariableHeader
from ...rom.header.data import HeaderDataMeta, ValidationStatus, parse_ascii, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMap, HeaderFieldMeta, HeaderFields
from ...rom.trim import TrimRules
from ...types.format import PRIORITY_DIRECTORY, FormatMatch
lazy from .wad import _aes_cbc_decrypt, _align, _ContentFS, _is_dsi_title, _Layout, _parse_contents, _read
lazy from .._plugin.ds import dsi_common_key
lazy from ...rom.cartridge.rom_weaver import RomWeaverROM, read_footer
lazy from ...rom.fs.nitro import NitroROMImage
lazy from ...rom.header.exceptions import BadHeader
lazy from ...types.format import InvalidFormat
lazy from ...util import file_size, preserve_stream_position, stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path
    from typing import Any, Final, Self

    from ...file import FileObjectInfo
    from ...rom.base import ROMPart
    from ...rom.cartridge.rom_weaver import Footer
    from ...types.file import ROBinary

# Title metadata and encrypted content for Nintendo DSi installable archives.
#  TAD Delivery Tool documents the WAD-style layout used on hardware.
# libTWLPy also supports archives with the metadata block before content.

_NUMERIC_FIELDS: Final = (
    ('Title ID', 0x18C, 8),
    ('Title Type', 0x194, 4),
    ('Group ID', 0x198, 2),
    ('Title Version', 0x1DC, 2),
    ('Content Count', 0x1DE, 2),
    ('Boot Index', 0x1E0, 2),
)


class DSiTMD(
    VariableHeader, name='Title Metadata', min_offset=0, min_size=_TMD.size, max_size=0x49E4,
    regex=re.compile(rb'(\x00\x01\x00\x01)'),
    fields=(HeaderFieldMeta(name='Signature Type', type=FieldType.INTEGER, size=4),),
    data=(
        HeaderDataMeta(name='Issuer', type=bytes),
        *(HeaderDataMeta(name=name, type=int) for name, _, _ in _NUMERIC_FIELDS),
        HeaderDataMeta(name='Contents', type=tuple),
        HeaderDataMeta(name='Metadata Size', type=int),
    ),
):
    '''Title metadata for the DSi variant of the installable archive format.'''

    __slots__ = ('layout', 'ticket')

    def _init_header(self: Self, file: ROBinary) -> None:
        layout = self.layout = _Layout.read(file, tad=True)
        self._offset = layout.tmd
        self._raw = raw = _read(file, layout.tmd, layout.tmd_size)
        self.ticket = ticket = _read(file, layout.ticket, 0x1F2)
        title_id = raw[0x18C:0x194]
        if (raw[:4] != b'\0\1\0\1' or ticket[:4] != b'\0\1\0\1'
                or not _is_dsi_title(int.from_bytes(title_id)) or ticket[0x1DC:0x1E4] != title_id):
            raise BadHeader('Invalid DSi ticket or title metadata')

        entries = _parse_contents(raw, _align(layout.data_size, 16))
        if not entries:
            raise BadHeader('TAD has no content records')

        fields: HeaderFieldMap = {
            'Signature Type': 0x10001,
            'Issuer': raw[0x140:0x180].rstrip(b'\0'),
            **{name: int.from_bytes(raw[offset:offset + size]) for name, offset, size in _NUMERIC_FIELDS},
            'Contents': entries,
            'Metadata Size': layout.footer_size,
        }
        self._fields = HeaderFields(fields)


def open_tad_contents(file: ROBinary, tmd: DSiTMD, common_key: bytes) -> _ContentFS | None:
    '''Create a read-only view of the decrypted contents using the user-supplied common key.'''
    ticket = tmd.ticket
    layout = tmd.layout
    key = _aes_cbc_decrypt(common_key, ticket[0x1DC:0x1E4] + bytes(8), ticket[0x1BF:0x1CF])
    size = _align(layout.data_size, 16)
    if not layout.footer_size:
        return _ContentFS(file, layout.data, size, tmd.fields, key)

    with stream_lock(file):
        length = file_size(file)

    # With metadata present, the header alone cannot distinguish the section order. The smallest nonempty
    # content's digest identifies the correct offset without reading the whole archive.
    items = tmd.fields.get_sequence('Contents')
    item = min(items, key=lambda record: record.get_value(int, 'Size') or float('inf'))
    name = f'{item.get_value(int, "Content ID"):08x}.app'
    digest = item.get_value(bytes, 'SHA-1')
    for start, end in (
        (layout.data, layout.footer + layout.footer_size),
        (layout.data + _align(layout.footer_size), layout.data + _align(layout.footer_size) + size),
    ):
        if max(end, start + size) > length:
            continue
        contents = _ContentFS(file, start, size, tmd.fields, key)
        child = contents.children[name]
        checksum = hashlib.sha1(usedforsecurity=False)
        while chunk := child.read(0x1_0000):
            checksum.update(chunk)
        if checksum.digest() == digest:
            child.seek(0)
            return contents
    return None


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

SUPERCARD_HEADER_REGEX: Final = re.compile(rb'''
\x2e\x00\x00\xea        # Branch instruction
.{172}                  # Loader
\x44\x46\x96\x00        # Signature
.{332}                  # Loader
''', re.VERBOSE | re.DOTALL)

# The size of the SuperCard header.
SUPERCARD_HEADER_SIZE: Final = 0x200

NDS_FILE_SIZE: Final = FileSizeConstraint(
    minimum=0x200,
    maximum=512 * 1024 * 1024,
)

DSI_FILE_SIZE: Final = FileSizeConstraint(
    minimum=0x1000,
    maximum=512 * 1024 * 1024,
)

NDS_SUPERCARD_FILE_SIZE: Final = FileSizeConstraint(
    minimum=NDS_FILE_SIZE.minimum + SUPERCARD_HEADER_SIZE,
    maximum=NDS_FILE_SIZE.maximum + SUPERCARD_HEADER_SIZE,
)

DSI_SUPERCARD_FILE_SIZE: Final = FileSizeConstraint(
    minimum=DSI_FILE_SIZE.minimum + SUPERCARD_HEADER_SIZE,
    maximum=DSI_FILE_SIZE.maximum + SUPERCARD_HEADER_SIZE,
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


def _rom_start(header: BaseHeader) -> int:
    '''Return the offset in the file of the start of the DS ROM that a header belongs to.

       This is nonzero for ROMs with a SuperCard header.'''
    assert isinstance(header, FixedHeader)

    return header.offset - (0x180 if isinstance(header, DSiHeader) else 0)


def _rom_size(header: BaseHeader, file: ROBinary) -> int:
    '''Return the size of the DS ROM that a header belongs to, excluding any SuperCard header.'''
    return file_size(file) - _rom_start(header)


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


def _validate_device_capacity(capacity: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the ROM fits in the device capacity given by the header.'''
    size = _rom_size(header, file)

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
        size = _rom_size(header, file)

        if end <= size:
            return (True, '')

        return (False, f'{name} binary ends past the end of the ROM (end: {end:#x}, ROM size: {size:#x})')

    return f


def _validate_used_size(used: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the ROM is at least as large as the used ROM size given by the header.'''
    size = _rom_size(header, file)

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


def _validate_emagcode(emagcode: bytes, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the title ID emagcode is the game code spelled backwards.'''
    file.seek(_rom_start(header) + 0x0c)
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


class SuperCardHeader(
    FixedHeader,
    name='SuperCard header',
    regex=SUPERCARD_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        _bytes_field('Branch Instruction', 4),
        _bytes_field('Loader 1', 0xac),
        _bytes_field('Signature', 4),
        _bytes_field('Loader 2', 0x14c),
    ),
    data=(
        HeaderDataMeta(
            name='Branch Instruction',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Signature',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
    ),
):
    '''Class for the 512-byte header added to DS ROMs by the SuperCard flash cartridge.

       Only the values that rcheevos uses to detect this header are
       checked: the first four bytes must be 0x2E, 0x00, 0x00, 0xEA, and
       the four bytes at offset 0xB0 must be 0x44, 0x46, 0x96, 0x00.'''
    __slots__ = ()


class NDSSuperCardHeader(
    NDSHeader,
    name='Nintendo DS cartridge header (after SuperCard header)',
    regex=NDS_HEADER_REGEX,
    offset=SUPERCARD_HEADER_SIZE,
    required=True,
    fields=NDSHeader.META.fields,
    data=NDSHeader.META.data,
):
    '''Class for the Nintendo DS cartridge header of ROMs with a SuperCard header.

       This is identical to NDSHeader, except that it follows the
       SuperCard header.'''
    __slots__ = ()


class DSiSuperCardHeader(
    DSiHeader,
    name='Nintendo DSi extended cartridge header (after SuperCard header)',
    regex=DSI_HEADER_REGEX,
    offset=SUPERCARD_HEADER_SIZE + 0x180,
    required=True,
    fields=DSiHeader.META.fields,
    data=DSiHeader.META.data,
):
    '''Class for the DSi extended header of ROMs with a SuperCard header.

       This is identical to DSiHeader, except that it follows the
       SuperCard header.'''
    __slots__ = ()


class DSiEnhancedSuperCardHeader(
    DSiHeader,
    name='Nintendo DSi extended cartridge header (optional, after SuperCard header)',
    regex=DSI_HEADER_REGEX,
    offset=SUPERCARD_HEADER_SIZE + 0x180,
    required=False,
    fields=DSiHeader.META.fields,
    data=DSiHeader.META.data,
):
    '''Class for the optional DSi extended header of Nintendo DS ROMs with a SuperCard header.

       This is identical to DSiEnhancedHeader, except that it follows the
       SuperCard header.'''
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

       The data passed in must not include a SuperCard header, which
       rcheevos skips when it detects one. Binaries that extend past
       the end of the ROM are also padded with zeros, where rcheevos would
       use undefined data. The position in the file is preserved.'''
    _LOGGER.info('Computing RetroAchievements hash for Nintendo DS ROM')
    state = hashlib.md5(usedforsecurity=False)
    cur = file.tell()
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

    file.seek(cur)

    return state.hexdigest()


class RANDSHash(
    DeferredHash,
    name='Custom (MD5 of header, ARM9 and ARM7 binaries, and icon)',
):
    '''Deferred hash implementing the RetroAchievements hash for DS and DSi ROMs.

       This hashes the `data` part of the ROM, which excludes any SuperCard
       header, or the `patched` part if the ROM ends with the footer of Rom
       Weaver, as rcheevos does not restore the padding. See ra_nds_hash()
       for details.'''
    __slots__ = (
        '__value',
    )

    def __init__(self: Self) -> None:
        self.__value = ''

    def update(self: Self, rom: ROM) -> None:
        self.__value = ra_nds_hash(rom['patched' if isinstance(rom, RomWeaverROM) else 'data'])

    @property
    def value(self: Self) -> str:
        return self.__value


def _unit_code(headers: Mapping[str, FixedHeader | VariableHeader]) -> NDSUnitCode:
    '''Return the unit code of the parsed headers.'''
    header = next(h for h in headers.values() if isinstance(h, NDSHeader))
    value = header['Unit Code'].value
    assert isinstance(value, NDSUnitCode)

    return value


def _file_type(headers: Mapping[str, FixedHeader | VariableHeader]) -> DSiFileType | None:
    '''Return the title ID file type of the parsed headers, or None if there is no DSi extended header.'''
    for header in headers.values():
        if isinstance(header, DSiHeader):
            value = header['Title ID File Type'].value
            assert isinstance(value, DSiFileType)

            return value

    return None


def _ds_match_checks(headers: Mapping[str, FixedHeader | VariableHeader], result: FormatMatch) -> FormatMatch:
    '''Accept only Nintendo DS cartridges, which are NDS-only or DSi-enhanced.'''
    if _unit_code(headers) == NDSUnitCode.DSI:
        return FormatMatch.BAD_STRUCTURE

    if _file_type(headers) not in {None, DSiFileType.CARTRIDGE}:
        return FormatMatch.BAD_STRUCTURE

    return result


def _dsi_match_checks(headers: Mapping[str, FixedHeader | VariableHeader], result: FormatMatch) -> FormatMatch:
    '''Accept only DSi-exclusive cartridges.'''
    if _unit_code(headers) != NDSUnitCode.DSI:
        return FormatMatch.BAD_STRUCTURE

    if _file_type(headers) != DSiFileType.CARTRIDGE:
        return FormatMatch.BAD_STRUCTURE

    return result


def _dsi_digital_match_checks(headers: Mapping[str, FixedHeader | VariableHeader], result: FormatMatch) -> FormatMatch:
    '''Accept only DSi digital titles.'''
    if _file_type(headers) == DSiFileType.CARTRIDGE:
        return FormatMatch.BAD_STRUCTURE

    return result


_DS_ID: Final = 'nintendo-ds-decrypted'
_DS_TRIMMED_ID: Final = f'{_DS_ID}-rom-weaver-trimmed'
_DSI_ID: Final = 'nintendo-dsi-decrypted'
_DSI_TRIMMED_ID: Final = f'{_DSI_ID}-rom-weaver-trimmed'

_DS_ALIASES: Final = frozenset({
    'nds',
    'nds-decrypted',
    'nintendo-ds',
})

_DSI_ALIASES: Final = frozenset({
    'ndsi',
    'ndsi-decrypted',
    'nintendo-dsi',
})

_DSI_DIGITAL_ALIASES: Final = frozenset({
    'dsi-digital',
    'dsi-digital-decrypted',
    'dsiware',
    'dsiware-decrypted',
    'nintendo-dsi-digital',
    'nintendo-dsiware',
    'nintendo-dsiware-decrypted',
})

_DS_EXTENSIONS: Final = frozenset({
    '.nds',
    '.srl',
})

_DSI_EXTENSIONS: Final = frozenset({
    '.dsi',
    '.nds',
    '.ndsi',
    '.srl',
})

_DSI_DIGITAL_EXTENSIONS: Final = frozenset({
    '.dsi',
    '.nds',
    '.srl',
})


def _declared_size(rom: ROM) -> int:
    '''Return the size of the cartridge that the header of a Nintendo DS or DSi ROM states.'''
    assert isinstance(rom, FlatROM)
    return _parse_device_capacity(rom.headers[NDSHeader.META.name])


# Full dumps of DS cartridges have 1 MiB to 512 MiB, and those of DSi cartridges 32 MiB to 512 MiB, always a power of two.
_NDS_TRIMMING: Final = TrimRules(sizes=tuple(1 << shift for shift in range(20, 30)), declared_size=_declared_size)
_DSI_TRIMMING: Final = TrimRules(sizes=tuple(1 << shift for shift in range(25, 30)), declared_size=_declared_size)


# The signature for Download Play that can follow the used data, which its size does not include.
_SIGNATURE_MAGIC: Final = b'ac'
_SIGNATURE_SIZE: Final = 0x88


def _read_ds_footer(file: ROBinary) -> Footer | None:
    '''Return the footer that Rom Weaver added to a DS or DSi ROM, or None if it has no valid one.'''
    maximum = NDS_FILE_SIZE.maximum
    assert maximum is not None  # nosec B101 # The largest size is the same for DS and DSi ROMs.
    return read_footer(file, maximum)


def _used_data_end(rom: ROM, data: ROMPart) -> int:
    '''Return the position where the used data of a DS or DSi ROM ends, according to its headers.

       This includes the signature for Download Play that can follow the
       data. The DSi data of a ROM is only counted by its DSi header.'''
    assert isinstance(rom, FlatROM)
    header: FixedHeader | VariableHeader = rom.headers[NDSHeader.META.name]
    minimum = NDS_FILE_SIZE.minimum

    if _unit_code(rom.headers) != NDSUnitCode.NDS:
        dsi_header = next((h for h in rom.headers.values() if isinstance(h, DSiHeader)), None)

        if dsi_header is None:
            raise InvalidFormat(f'Cannot trim {rom.path}: it has DSi data, but no valid DSi header')

        # The DSi header is larger than the other one, and has to stay complete.
        header = dsi_header
        minimum = DSI_FILE_SIZE.minimum

    end = header['Total Used ROM Size'].value
    assert isinstance(end, int)

    if not minimum <= end <= data.size:
        raise InvalidFormat(f'Cannot trim {rom.path}: the used size that its header states ({end}) is not possible')

    with stream_lock(data), preserve_stream_position(data):
        data.seek(end)
        return end + _SIGNATURE_SIZE if data.read(len(_SIGNATURE_MAGIC)) == _SIGNATURE_MAGIC else end


class _NitroROMMixin(ROM, base=True):
    '''Mixin exposing a NitroROMImage as the `data` part and `filesystem` property when present.'''
    __slots__ = ()

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        try:
            self._parts['data'] = NitroROMImage(self._parts['data'], name='ROM data')
            self._parts['fs0'] = self._parts['data']
        except ValueError:
            self._parts['data'].seek(0)

    @property
    def filesystem(self: Self) -> NitroROMImage | None:
        '''The NitroROM filesystem of the ROM, or None if it has no readable one.'''
        part = self._parts['data']
        return part if isinstance(part, NitroROMImage) else None


class NintendoDS(
    _NitroROMMixin,
    FlatROM,
    name='Nintendo DS Decrypted Cartridge Dump',
    id=_DS_ID,
    aliases=_DS_ALIASES,
    file_extensions=_DS_EXTENSIONS,
    preferred_extension='.nds',
    platform=Platform.NINTENDO_DS,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        NDSHeader,
        DSiEnhancedHeader,
    ),
    file_size=NDS_FILE_SIZE,
    trimming=_NDS_TRIMMING,
    ra_hash=RANDSHash,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'nintendo-ds-decrypted-supercard': convert_strip_header,
        _DS_TRIMMED_ID: convert_strip_header,
    }),
):
    '''Class for decrypted Nintendo DS cartridge dumps.

       This covers both NDS-only cartridges (unit code 0x00) and
       DSi-enhanced cartridges (unit code 0x02). DSi digital titles are
       excluded based on the file type in the DSi extended header, which
       NDS-only cartridges lack.'''
    __slots__ = ()

    @classmethod
    def _match_data(cls: type[FlatROM], file: ROBinary) -> ROBinary | None:
        return file if _read_ds_footer(file) is None else None

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        return _ds_match_checks(headers, result)

class NintendoDSRomWeaver(
    _NitroROMMixin,
    RomWeaverFlatROM,
    name='Nintendo DS Decrypted Cartridge Dump (Trimmed by Rom Weaver)',
    id=_DS_TRIMMED_ID,
    aliases=frozenset(f'{x}-rwt' for x in (_DS_ID, *_DS_ALIASES)),
    file_extensions=_DS_EXTENSIONS,
    preferred_extension='.nds',
    platform=Platform.NINTENDO_DS,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        NDSHeader,
        DSiEnhancedHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=NDS_FILE_SIZE.minimum,
        maximum=NDS_FILE_SIZE.maximum + OLD_FOOTER_SIZE,
    ),
    trimming=TrimRules(sizes=_NDS_TRIMMING.sizes, part='trimmed', part_format=_DS_ID),
    converter=ROMConverter({_DS_ID: convert_trim(_DS_TRIMMED_ID)}),
    ra_hash=RANDSHash,
    lr_crc=LibRetroCRC,
):
    '''Class for ROMs that Rom Weaver trimmed, and that end with its footer.

       Apart from the removed padding and the footer, these are identical to NintendoDS.'''
    __slots__ = ()

    @classmethod
    def _read_footer(cls: type[Self], file: ROBinary) -> Footer | None:
        return _read_ds_footer(file)

    @classmethod
    def _cut(cls: type[Self], rom: ROM, data: ROMPart) -> int:
        return _used_data_end(rom, data)

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        return _ds_match_checks(headers, result)


class NintendoDSi(
    _NitroROMMixin,
    FlatROM,
    name='Nintendo DSi Decrypted Cartridge Dump',
    id=_DSI_ID,
    aliases=_DSI_ALIASES,
    file_extensions=_DSI_EXTENSIONS,
    preferred_extension='.dsi',
    platform=Platform.NINTENDO_DSI,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        NDSHeader,
        DSiHeader,
    ),
    file_size=DSI_FILE_SIZE,
    trimming=_DSI_TRIMMING,
    ra_hash=RANDSHash,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'nintendo-dsi-decrypted-supercard': convert_strip_header,
        _DSI_TRIMMED_ID: convert_strip_header,
    }),
):
    '''Class for decrypted Nintendo DSi-exclusive cartridge dumps.

       These have a unit code of 0x03 and a title ID file type of 0x00
       (cartridge).'''
    __slots__ = ()

    @classmethod
    def _match_data(cls: type[FlatROM], file: ROBinary) -> ROBinary | None:
        return file if _read_ds_footer(file) is None else None

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        return _dsi_match_checks(headers, result)

class NintendoDSiRomWeaver(
    _NitroROMMixin,
    RomWeaverFlatROM,
    name='Nintendo DSi Decrypted Cartridge Dump (Trimmed by Rom Weaver)',
    id=_DSI_TRIMMED_ID,
    aliases=frozenset(f'{x}-rwt' for x in (_DSI_ID, *_DSI_ALIASES)),
    file_extensions=_DSI_EXTENSIONS,
    preferred_extension='.dsi',
    platform=Platform.NINTENDO_DSI,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        NDSHeader,
        DSiHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=DSI_FILE_SIZE.minimum,
        maximum=DSI_FILE_SIZE.maximum + OLD_FOOTER_SIZE,
    ),
    trimming=TrimRules(sizes=_DSI_TRIMMING.sizes, part='trimmed', part_format=_DSI_ID),
    converter=ROMConverter({_DSI_ID: convert_trim(_DSI_TRIMMED_ID)}),
    ra_hash=RANDSHash,
    lr_crc=LibRetroCRC,
):
    '''Class for ROMs that Rom Weaver trimmed, and that end with its footer.

       Apart from the removed padding and the footer, these are identical to NintendoDSi.'''
    __slots__ = ()

    @classmethod
    def _read_footer(cls: type[Self], file: ROBinary) -> Footer | None:
        return _read_ds_footer(file)

    @classmethod
    def _cut(cls: type[Self], rom: ROM, data: ROMPart) -> int:
        return _used_data_end(rom, data)

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        return _dsi_match_checks(headers, result)


class NintendoDSiDigital(
    _NitroROMMixin,
    FlatROM,
    name='Nintendo DSi Decrypted Digital Title',
    id='nintendo-dsi-digital-decrypted',
    aliases=_DSI_DIGITAL_ALIASES,
    file_extensions=_DSI_DIGITAL_EXTENSIONS,
    preferred_extension='.dsi',
    platform=Platform.NINTENDO_DSI,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(
        NDSHeader,
        DSiHeader,
    ),
    file_size=DSI_FILE_SIZE,
    ra_hash=RANDSHash,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'nintendo-dsi-digital-decrypted-supercard': convert_strip_header,
    }),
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
        return _dsi_digital_match_checks(headers, result)


class NintendoDSSuperCard(
    _NitroROMMixin,
    HeaderROM,
    name='Nintendo DS Decrypted Cartridge Dump (SuperCard Header)',
    id='nintendo-ds-decrypted-supercard',
    aliases=frozenset({f'{x}-supercard' for x in _DS_ALIASES}),
    file_extensions=_DS_EXTENSIONS,
    platform=Platform.NINTENDO_DS,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        NDSSuperCardHeader,
        DSiEnhancedSuperCardHeader,
    ),
    copier_header=SuperCardHeader,
    canonical_extension='.nds',
    file_size=NDS_SUPERCARD_FILE_SIZE,
    ra_hash=RANDSHash,
    lr_crc=LibRetroCRC,
    header_required=False,
):
    '''Class for decrypted Nintendo DS cartridge dumps with a SuperCard header.

       Apart from the SuperCard header, this is identical to NintendoDS.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        return _ds_match_checks(headers, result)


class NintendoDSiSuperCard(
    _NitroROMMixin,
    HeaderROM,
    name='Nintendo DSi Decrypted Cartridge Dump (SuperCard Header)',
    id='nintendo-dsi-decrypted-supercard',
    aliases=frozenset({f'{x}-supercard' for x in _DSI_ALIASES}),
    file_extensions=_DSI_EXTENSIONS,
    platform=Platform.NINTENDO_DSI,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        NDSSuperCardHeader,
        DSiSuperCardHeader,
    ),
    copier_header=SuperCardHeader,
    canonical_extension='.dsi',
    file_size=DSI_SUPERCARD_FILE_SIZE,
    ra_hash=RANDSHash,
    lr_crc=LibRetroCRC,
    header_required=False,
):
    '''Class for decrypted Nintendo DSi-exclusive cartridge dumps with a SuperCard header.

       Apart from the SuperCard header, this is identical to NintendoDSi.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        return _dsi_match_checks(headers, result)


class NintendoDSiDigitalSuperCard(
    _NitroROMMixin,
    HeaderROM,
    name='Nintendo DSi Decrypted Digital Title (SuperCard Header)',
    id='nintendo-dsi-digital-decrypted-supercard',
    aliases=frozenset({f'{x}-supercard' for x in _DSI_DIGITAL_ALIASES}),
    file_extensions=_DSI_DIGITAL_EXTENSIONS,
    platform=Platform.NINTENDO_DSI,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(
        NDSSuperCardHeader,
        DSiSuperCardHeader,
    ),
    copier_header=SuperCardHeader,
    canonical_extension='.dsi',
    file_size=DSI_SUPERCARD_FILE_SIZE,
    ra_hash=RANDSHash,
    lr_crc=LibRetroCRC,
    header_required=False,
):
    '''Class for decrypted Nintendo DSi digital titles with a SuperCard header.

       Apart from the SuperCard header, this is identical to NintendoDSiDigital.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        return _dsi_digital_match_checks(headers, result)


class NintendoDSiTAD(
    FlatROM, name='Nintendo DSi digital distribution archive in TAD format', id='nintendo-dsi-tad',
    priority=PRIORITY_DIRECTORY, file_extensions=frozenset({'.tad'}), platform=Platform.NINTENDO_DSI,
    media_types=(ROMMedia.DIGITAL_ARCHIVE,), headers=(DSiTMD,), ra_hash=RANotSupported, lr_crc=LibRetroCRC,
):
    '''Installable DSi titles with optional access to decrypted content.'''

    __slots__ = ()

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        tmd = self.headers['Title Metadata']
        assert isinstance(tmd, DSiTMD)
        if (key := dsi_common_key()) is not None:
            if (contents := open_tad_contents(self._parts['patched'], tmd, key)) is not None:
                self._parts['fs0'] = contents


#: The formats provided by this module.
FORMATS: Final = (
    NintendoDS,
    NintendoDSRomWeaver,
    NintendoDSSuperCard,
    NintendoDSi,
    NintendoDSiRomWeaver,
    NintendoDSiSuperCard,
    NintendoDSiDigital,
    NintendoDSiDigitalSuperCard,
    NintendoDSiTAD,
)
