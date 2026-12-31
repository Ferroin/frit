# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Nintendo GameBoy Advance ROMs.'''

import logging
import re

from enum import StrEnum
from typing import TYPE_CHECKING

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.cartridge.rom_weaver import OLD_FOOTER_SIZE, RomWeaverFlatROM, convert_trim
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM, convert_strip_header
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, ValidationStatus, parse_ascii, validate_not_unknown, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.helpers.sound import PSFHeader, SoundRip
from ...rom.trim import TrimRules
lazy from ...rom.cartridge.rom_weaver import read_footer
lazy from ...util import preserve_stream_position, stream_lock

if TYPE_CHECKING:
    from typing import Final, Self

    from ...rom.base import ROM, ROMPart
    from ...rom.cartridge.rom_weaver import Footer
    from ...types.file import ROBinary

_LOGGER: Final = logging.getLogger(__name__)

GBA_HEADER_REGEX: Final = re.compile(rb'''
....                                                             # Entry point
\x24\xff\xae\x51\x69\x9a\xa2\x21\x3d\x84\x82\x0a                 # Nintendo logo, part 1
\x84\xe4\x09\xad\x11\x24\x8b\x98\xc0\x81\x7f\x21\xa3\x52\xbe\x19 # Nintendo logo, part 2
\x93\x09\xce\x20\x10\x46\x4a\x4a\xf8\x27\x31\xec\x58\xc7\xe8\x33 # Nintendo logo, part 3
\x82\xe3\xce\xbf\x85\xf4\xdf\x94\xce\x4b\x09\xc1\x94\x56\x8a\xc0 # Nintendo logo, part 4
\x13\x72\xa7\xfc\x9f\x84\x4d\x73\xa3\xca\x9a\x61\x58\x97\xa3\x27 # Nintendo logo, part 5
\xfc\x03\x98\x76\x23\x1d\xc7\x61\x03\x04\xae\x56\xbf\x38\x84\x00 # Nintendo logo, part 6
\x40\xa7\x0e\xfd\xff\x52\xfe\x03\x6f\x95\x30\xf1\x97\xfb\xc0\x85 # Nintendo logo, part 7
\x60\xd6\x80\x25\xa9\x63\xbe\x03\x01\x4e\x38\xe2\xf9\xa2\x34\xff # Nintendo logo, part 8
\xbb\x3e\x03\x44\x78\x00\x90\xcb\x88\x11\x3a\x94\x65\xc0\x7c\x63 # Nintendo logo, part 9
\x87\xf0\x3c\xaf\xd6\x25\xe4\x8b\x38\x0a\xac\x72                 # Nintendo logo, part 10
[\x21\x23\xa1\xa3]\xd4[\xf8\xf9\xfa\xfb]\x07                     # Nintendo logo, part 11
[ -~\0]{12}                                                      # Game title
[A-Z0-9\0]{4}                                                    # Game code
[A-Z0-9\0]{2}                                                    # Maker code
\x96                                                             # Fixed value
..                                                               # Header fields
\0{7}                                                            # Reserved area
..                                                               # Header fields
\0\0                                                             # Reserved area
''', re.VERBOSE | re.DOTALL)


class GBACartType(StrEnum):
    '''Enumerable of GBA cartridge types'''
    __slots__ = ()
    NORMAL_A = 'Normal cartridge (Rev A)'
    NORMAL_B = 'Normal cartridge (Rev B)'
    CLASSIC_NES = 'Famicom/Classic NES Series cartridge'
    ACCELEROMETER = 'Cartridge with Accelerometer'
    PASSME = 'Nintendo DS PASSme Image'
    E_READER = 'e-Reader'
    GYROSCOPE = 'Cartridge with rumble and z-axis gyroscope'
    SOLAR = 'Cartridge with RTC and solar sensor'
    RUMBLE = 'Cartridge with rumble'
    UNKNOWN = 'Unknown'


class GBARegion(StrEnum):
    '''Enumerable of GBA regions/languages'''
    __slots__ = ()
    ANY = 'Any'
    ENGLISH = 'USA/English'
    EUROPE = 'Europe'
    FRENCH = 'French'
    GERMAN = 'German'
    ITALIAN = 'Italian'
    JAPAN = 'Japan'
    SPANISH = 'Spanish'
    USA = 'USA/English'
    UNKNOWN = 'Unknown'


def _parse_gba_cart_type(header: BaseHeader) -> GBACartType:
    '''Parse the cartridge type out of the game code field.'''
    gcode = header.fields.get_value(bytes, 'Game Code')

    if gcode == b'PASS':
        return GBACartType.PASSME

    match gcode[0]:
        case 0x41:
            return GBACartType.NORMAL_A
        case 0x42:
            return GBACartType.NORMAL_B
        case 0x46:
            return GBACartType.CLASSIC_NES
        case 0x4b:
            return GBACartType.ACCELEROMETER
        case 0x50:
            return GBACartType.E_READER
        case 0x52:
            return GBACartType.GYROSCOPE
        case 0x55:
            return GBACartType.SOLAR
        case 0x56:
            return GBACartType.RUMBLE
        case _:
            return GBACartType.UNKNOWN


def _parse_gba_region(header: BaseHeader) -> GBARegion:
    '''Parse the cartridge region/language out of the game code field.'''
    gcode = header.fields.get_value(bytes, 'Game Code')

    if gcode == b'PASS':
        return GBARegion.ANY

    match gcode[-1]:
        case 0x44:
            return GBARegion.GERMAN
        case 0x45:
            return GBARegion.USA
        case 0x46:
            return GBARegion.FRENCH
        case 0x49:
            return GBARegion.ITALIAN
        case 0x4a:
            return GBARegion.JAPAN
        case 0x50:
            return GBARegion.EUROPE
        case 0x53:
            return GBARegion.SPANISH
        case _:
            return GBARegion.UNKNOWN


def gba_header_checksum(data: bytes) -> int:
    '''Calculate the GBA header checksum of the given data.'''
    _LOGGER.info('Computing GameBoy Advance cartridge header checksum')
    csum = 0

    for i in range(0xa0, 0xbd):
        csum = (csum - data[i])

    csum = (csum - 0x19) & 0xff

    return csum


def _gba_validate_header_checksum(csum: int, header: BaseHeader, _file: ROBinary) -> ValidationStatus:
    '''Validate the GBA header checksum.'''
    assert isinstance(header, FixedHeader)
    actual = gba_header_checksum(header.raw)

    if csum == actual:
        return (True, '')

    return (False, f'Invalid header checksum (expected: {csum:#X}, actual: {actual:#X})')


class GBAHeader(
    FixedHeader,
    name='Game Boy Advance cartridge header',
    regex=GBA_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Reset Vector',
            type=FieldType.FIXED_STRING,
            size=4,
        ),
        HeaderFieldMeta(
            name='Nintendo Logo',
            type=FieldType.FIXED_STRING,
            size=156,
        ),
        HeaderFieldMeta(
            name='Game Title',
            type=FieldType.FIXED_STRING,
            size=12,
        ),
        HeaderFieldMeta(
            name='Game Code',
            type=FieldType.FIXED_STRING,
            size=4,
        ),
        HeaderFieldMeta(
            name='Manufacturer Code',
            type=FieldType.FIXED_STRING,
            size=2,
        ),
        HeaderFieldMeta(
            name='Fixed Flag',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Main Unit Code',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Device Type',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Padding 1',
            type=FieldType.FIXED_STRING,
            size=7,
        ),
        HeaderFieldMeta(
            name='ROM Version',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Header Checksum',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Padding 2',
            type=FieldType.FIXED_STRING,
            size=2,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Reset Vector',
            type=int,
        ),
        HeaderDataMeta(
            name='Nintendo Logo',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Game Title',
            parser=parse_ascii('Game Title'),
        ),
        HeaderDataMeta(
            name='Game Code',
            parser=parse_ascii('Game Code'),
        ),
        HeaderDataMeta(
            name='Cartridge Type',
            parser=_parse_gba_cart_type,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='Region / Language',
            parser=_parse_gba_region,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='Manufacturer Code',
            parser=parse_ascii('Manufacturer Code'),
        ),
        HeaderDataMeta(
            name='Fixed Flag',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Main Unit Code',
            type=int,
        ),
        HeaderDataMeta(
            name='Device Type',
            type=int,
        ),
        HeaderDataMeta(
            name='ROM Version',
            type=int,
        ),
        HeaderDataMeta(
            name='Header Checksum',
            validator=_gba_validate_header_checksum,
            must_validate=True,
        ),
    ),
):
    '''Class for GameBoy Advance ROM headers.

       GameBoy Advance games include a 192-byte header starting at the
       beginning of the ROM.

       This header consists of:

       - 4 bytes for the reset vector (many games use the same value here,
         but not all do).
       - 156 bytes for the Nintendo Logo. This is checked by the boot ROM,
         though certain bits in bytes 0x9C and 0x9E are variable.
       - 12 bytes for the game title.
       - 4 bytes for the game code (a unique ID for the game itself).
       - 2 bytes for the maker code
       - 1 byte with a fixed value of 0x96.
       - 1 byte indicating the minimum required hardware revision.
       - 1 byte indicating the device type.
       - 7 reserved bytes which must be 0x00.
       - 1 byte for software version number.
       - 1 byte for a header checksum.
       - 2 reserved bytes which must be 0x00.

       When validating the header, this class requires that:

       - The header is exactly 0xC0 bytes long.
       - The Nintendo logo at offset 0x04 is correct, allowing the
         variations of its final bytes that enable debugging features.
       - The game title holds only printable ASCII characters and null
         bytes, and the game and maker codes only uppercase letters,
         digits, and null bytes.
       - The fixed value byte at offset 0xb2 has a value of 0x96.
       - The reserved bytes are 0x00.
       - The header checksum is correct.

       A ROM whose cartridge type or region is not recognized is only a
       partial match.'''
    __slots__ = ()


_GBA_ID: Final = 'nintendo-gameboy-advance'
_GBA_TRIMMED_ID: Final = f'{_GBA_ID}-rom-weaver-trimmed'

_GBA_ALIASES: Final = frozenset({
    'agb',
    'gameboy-advance',
    'gba',
})

_GBA_EXTENSIONS: Final = frozenset({
    '.gba',
    '.agb',
})

_GBA_MIN_SIZE: Final = 1024
_GBA_MAX_SIZE: Final = 64 * 1024 * 1024

# The size of the blocks that the end of a ROM is searched for padding in.
_BLOCK_SIZE: Final = 1024 * 1024

# The header does not state the size of the cartridge. Full dumps have 64 KiB to 64 MiB, always a power of two.
_GBA_SIZES: Final = tuple(1 << shift for shift in range(16, 27))


def _read_gba_footer(file: ROBinary) -> Footer | None:
    '''Return the footer that Rom Weaver added to a ROM, or None if it has no valid one.'''
    return read_footer(file, _GBA_MAX_SIZE)


def _padding_start(data: ROMPart) -> int:
    '''Return the position where the last run of 0x00 or 0xFF bytes starts, but not less than the smallest size of a ROM.

       This is the size of the data if it does not end with such a byte.'''
    with stream_lock(data), preserve_stream_position(data):
        end = data.size

        if end <= _GBA_MIN_SIZE:
            return end

        data.seek(end - 1)
        padding = data.read(1)

        if padding not in (b'\x00', b'\xff'):
            return end

        while end > _GBA_MIN_SIZE:
            start = max(_GBA_MIN_SIZE, end - _BLOCK_SIZE)
            data.seek(start)

            if used := len(data.read(end - start).rstrip(padding)):
                return start + used

            end = start

    return _GBA_MIN_SIZE


class GameBoyAdvance(
    FlatROM,
    name='Nintendo Game Boy Advance Cartridge Dump',
    id=_GBA_ID,
    aliases=_GBA_ALIASES,
    file_extensions=_GBA_EXTENSIONS,
    preferred_extension='.gba',
    platform=Platform.NINTENDO_GAME_BOY_ADVANCE,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        GBAHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=_GBA_MIN_SIZE,
        maximum=_GBA_MAX_SIZE,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    trimming=TrimRules(sizes=_GBA_SIZES),
    converter=ROMConverter({_GBA_TRIMMED_ID: convert_strip_header}),
):
    '''Class for GameBoy Advance format ROMs.

       GBA ROMs have a mandatory 192 byte header starting at the beginning
       of the ROM file.

       Most commercial ROM images are at least 512 KiB in size, though
       in theory it’s possible for a valid ROM image to be much
       smaller. The class limits things to at least 1 KiB, but it’s
       technically possible to have an even smaller ROM file (though
       you couldn’t do much with it).

       Files that end with the footer of Rom Weaver have the format
       GameBoyAdvanceRomWeaver instead.'''
    __slots__ = ()

    @classmethod
    def _match_data(cls: type[FlatROM], file: ROBinary) -> ROBinary | None:
        return file if _read_gba_footer(file) is None else None


class GameBoyAdvanceRomWeaver(
    RomWeaverFlatROM,
    name='Nintendo Game Boy Advance Cartridge Dump (Trimmed by Rom Weaver)',
    id=_GBA_TRIMMED_ID,
    aliases=frozenset(f'{x}-rwt' for x in (_GBA_ID, *_GBA_ALIASES)),
    file_extensions=_GBA_EXTENSIONS,
    preferred_extension='.gba',
    platform=Platform.NINTENDO_GAME_BOY_ADVANCE,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        GBAHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=_GBA_MIN_SIZE,
        maximum=_GBA_MAX_SIZE + OLD_FOOTER_SIZE,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    trimming=TrimRules(sizes=_GBA_SIZES, part='trimmed', part_format=_GBA_ID),
    converter=ROMConverter({_GBA_ID: convert_trim(_GBA_TRIMMED_ID)}),
):
    '''Class for GameBoy Advance ROMs that Rom Weaver trimmed, and that end with its footer.

       Apart from the removed padding and the footer, these are identical to GameBoyAdvance.'''
    __slots__ = ()

    @classmethod
    def _read_footer(cls: type[Self], file: ROBinary) -> Footer | None:
        return _read_gba_footer(file)

    @classmethod
    def _cut(cls: type[Self], rom: ROM, data: ROMPart) -> int:
        return _padding_start(data)


class GSFHeader(PSFHeader, name='GSF header', version=0x22):
    '''Nintendo Game Boy Advance GSF Sound Rip header.'''
    __slots__ = ()


class GameBoyAdvanceGSF(
    SoundRip,
    name='Nintendo Game Boy Advance GSF Sound Rip',
    id='nintendo-gameboy-advance-gsf',
    file_extensions=frozenset({'.gsf', '.gsflib', '.minigsf'}),
    platform=Platform.NINTENDO_GAME_BOY_ADVANCE,
    headers=(GSFHeader,),
    file_size=FileSizeConstraint(minimum=0x10),
):
    '''Nintendo Game Boy Advance GSF Sound Rip.'''
    __slots__ = ()


#: The formats provided by this module.
FORMATS: Final = (
    GameBoyAdvance,
    GameBoyAdvanceRomWeaver,
    GameBoyAdvanceGSF,
)
