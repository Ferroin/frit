# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Nintendo GameBoy ROMs.'''

import logging
import re

from enum import Flag, FlagBoundary, StrEnum, auto
from typing import TYPE_CHECKING

from ..platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia, ROMView, ROMViewRole
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM, convert_strip_header
from ...rom.hash import LibRetroCRC, RAFullMD5, RANotSupported
from ...rom.header.core import BaseHeader, FixedHeader, VariableHeader
from ...rom.header.data import HeaderDataMeta, ValidationStatus, parse_ascii, validate_not_unknown, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.helpers.sound import SoundHeader, SoundRip, sound_text
from ...types.cache import Cache
from ...types.format import PRIORITY_DEFAULT, PRIORITY_STEP
lazy from ...file import FileObjectInfo, FileSource, file_source
lazy from ...rom.base import ROMFile
lazy from ...rom.header.exceptions import BadHeader
lazy from ...types.format import FormatMatch
lazy from ...util import file_size

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path
    from typing import Any, Final, Self

    from ...types.file import ROBinary
    from ...types.info import InfoDict

_LOGGER: Final = logging.getLogger(__name__)

_GB_CART_CHECKSUM_CACHE: Final[Cache[FileSource, int]] = Cache(maxsize=256)

GB_HEADER_REGEX: Final = re.compile(rb'''
....                                                             # Entry point
\xce\xed\x66\x66\xcc\x0d\x00\x0b\x03\x73\x00\x83\x00\x0c\x00\x0d # Nintendo logo, part 1
\x00\x08\x11\x1f\x88\x89\x00\x0e\xdc\xcc\x6e\xe6\xdd\xdd\xd9\x99 # Nintendo logo, part 2
\xbb\xbb\x67\x63\x6e\x0e\xec\xcc\xdd\xdc\x99\x9f\xbb\xb9\x33\x3e # Nintendo logo, part 3
[ -~\0]{15}                                                      # Game title
.{13}                                                            # Remaining header fields
''', re.VERBOSE | re.DOTALL)

GB_CART_SIZE: Final = FileSizeConstraint(
    minimum=32 * 1024,
    maximum=8 * 1024 * 1024,
)


class CGB(StrEnum):
    '''Enumerable of CGB support statuses'''
    __slots__ = ()
    SUPPORTED = 'Supported'
    EXCLUSIVE = 'CGB Only'
    UNSUPPORTED = 'Unsupported'
    UNKNOWN = 'Unknown'


class GBCartType(Flag, boundary=FlagBoundary.STRICT):
    '''Flag enumerable representing mapper types.

       Includes a custom __str__() implementation for user-friendly representations.'''
    __slots__ = ()
    ROM = auto()
    MBC1 = auto()
    MBC2 = auto()
    MBC3 = auto()
    MBC5 = auto()
    MBC6 = auto()
    MBC7 = auto()
    MMM01 = auto()
    EMS_MULTI = auto()
    BUNG_MULTI = auto()
    WISDOM_TREE = auto()
    CAMERA = auto()
    TAMA5 = auto()
    HuC1 = auto()
    HuC3 = auto()
    SENSOR = auto()
    RUMBLE = auto()
    RTC = auto()
    RAM = auto()
    BATTERY = auto()
    UNKNOWN = auto()

    def __str__(self: GBCartType) -> str:
        if self is GBCartType.ROM:
            return 'ROM Only'

        if GBCartType.UNKNOWN in self:
            return 'Unknown'

        names = frozendict({
            GBCartType.ROM: 'ROM',
            GBCartType.MBC1: 'MBC1',
            GBCartType.MBC2: 'MBC2',
            GBCartType.MBC3: 'MBC3',
            GBCartType.MBC5: 'MBC5',
            GBCartType.MBC6: 'MBC6',
            GBCartType.MBC7: 'MBC7',
            GBCartType.MMM01: 'MMM01',
            GBCartType.EMS_MULTI: 'EMS Multicart',
            GBCartType.BUNG_MULTI: 'Bung Multicart',
            GBCartType.WISDOM_TREE: 'Wisdom Tree',
            GBCartType.CAMERA: 'Pocket Camera',
            GBCartType.TAMA5: 'Bandai TAMA5',
            GBCartType.HuC1: 'HuC1',
            GBCartType.HuC3: 'HuC3',
            GBCartType.RAM: 'RAM',
            GBCartType.BATTERY: 'Battery',
            GBCartType.RTC: 'RTC',
            GBCartType.RUMBLE: 'Rumble',
            GBCartType.SENSOR: 'Sensor',
        })

        return '+'.join([names[x] for x in self])


class GBDestination(StrEnum):
    '''Enumerable of destination code values'''
    __slots__ = ()
    JAPAN = 'Japan (and possibly overseas)'
    OVERSEAS = 'Overseas only'


def _gb_parse_game_title(header: BaseHeader) -> str:
    '''Parse the game title in a GB/GBC header.

       The last byte represents GBC support status. If it’s 0x80,
       then both GBC and original GB are supported. If it’s 0xC0 then
       only GBC is supported. Otherwise only original GB is supported.

       If GBC is supported, then the title may be either 11 or 15
       characters depending on how old the cartridge is.'''
    game_title = header.fields.get_value(bytes, 'Game Title')
    mfg_code = header.fields.get_value(bytes, 'Manufacturer Code')
    cgb = header.fields.get_value(int, 'CGB')

    match cgb:
        case 0x80 | 0xc0:
            if all(tuple(map(lambda x: x in range(65, 91) or x in range(48, 58), mfg_code))):
                try:
                    return (game_title + mfg_code).decode('ascii').rstrip('\0 ')
                except UnicodeDecodeError:
                    return game_title.decode('ascii').rstrip('\0 ')
            else:
                return game_title.decode('ascii').rstrip('\0 ')
        case _:
            try:
                return (
                    game_title + mfg_code + cgb.to_bytes(1, byteorder='big')
                ).decode('ascii').rstrip('\0 ')
            except UnicodeDecodeError:
                try:
                    return (game_title + mfg_code).decode('ascii').rstrip('\0 ')
                except UnicodeDecodeError:
                    return game_title.decode('ascii').rstrip('\0 ')


def _gb_parse_manufacturer_code(header: BaseHeader) -> str:
    '''Parse the manufacturer code for a GB/GBC header.'''
    mfg_code = header.fields.get_value(bytes, 'Manufacturer Code')
    cgb = header.fields.get_value(int, 'CGB')

    if bool(cgb & 0x80) and all(tuple(map(lambda x: x in range(65, 91) or x in range(48, 58), mfg_code))):
        return mfg_code.decode('ascii')

    return mfg_code.hex().upper()


def _gb_parse_cgb_flag(header: BaseHeader) -> CGB:
    '''Parse the CGB flag in a GB/GBC header.'''
    cgb = header.fields.get_value(int, 'CGB')

    match cgb:
        case 0x80:
            return CGB.SUPPORTED
        case 0xC0:
            return CGB.EXCLUSIVE
        case 0x00:
            return CGB.UNSUPPORTED
        case cgb if cgb in range(0x20, 0x7F):
            return CGB.UNSUPPORTED
        case _:
            return CGB.UNKNOWN


def _gb_parse_cart_type(header: BaseHeader) -> GBCartType | str:
    '''Parse the cartridge type for a GB/GBC cartridge.'''
    assert isinstance(header, FixedHeader)

    cart_type = header.fields.get_value(int, 'Cartridge Type')

    match cart_type:
        case 0x00 if header.raw[0x48] == 0 and header.raw[0x34:0x3F] in {b'WISDOM TREE', b'WISDOM\0TREE'}:
            return GBCartType.WISDOM_TREE
        case 0x00:
            return GBCartType.ROM
        case 0x01:
            return GBCartType.MBC1
        case 0x02:
            return GBCartType.MBC1 | GBCartType.RAM
        case 0x03:
            return GBCartType.MBC1 | GBCartType.RAM | GBCartType.BATTERY
        case 0x05:
            return GBCartType.MBC2
        case 0x06:
            return GBCartType.MBC2 | GBCartType.BATTERY
        case 0x08:
            return GBCartType.ROM | GBCartType.RAM
        case 0x09:
            return GBCartType.ROM | GBCartType.RAM | GBCartType.BATTERY
        case 0x0b:
            return GBCartType.MMM01
        case 0x0c:
            return GBCartType.MMM01 | GBCartType.RAM
        case 0x0d:
            return GBCartType.MMM01 | GBCartType.RAM | GBCartType.BATTERY
        case 0x0f:
            return GBCartType.MBC3 | GBCartType.RTC | GBCartType.BATTERY
        case 0x10:
            return GBCartType.MBC3 | GBCartType.RTC | GBCartType.RAM | GBCartType.BATTERY
        case 0x11:
            return GBCartType.MBC3
        case 0x12:
            return GBCartType.MBC3 | GBCartType.RAM
        case 0x13:
            return GBCartType.MBC3 | GBCartType.RAM | GBCartType.BATTERY
        case 0x19:
            return GBCartType.MBC5
        case 0x1a:
            return GBCartType.MBC5 | GBCartType.RAM
        case 0x1b if header.raw[0x4a] == 0xe1:
            return GBCartType.EMS_MULTI
        case 0x1b:
            return GBCartType.MBC5 | GBCartType.RAM | GBCartType.BATTERY
        case 0x1c:
            return GBCartType.MBC5 | GBCartType.RUMBLE
        case 0x1d:
            return GBCartType.MBC5 | GBCartType.RUMBLE | GBCartType.RAM
        case 0x1e:
            return GBCartType.MBC5 | GBCartType.RUMBLE | GBCartType.RAM | GBCartType.BATTERY
        case 0x20:
            return GBCartType.MBC6
        case 0x22:
            return GBCartType.MBC7 | GBCartType.SENSOR | GBCartType.RUMBLE | GBCartType.RAM | GBCartType.BATTERY
        case 0xbe:
            return GBCartType.BUNG_MULTI
        case 0xc0 if header.raw[0x4a] == 0xd1:
            return GBCartType.WISDOM_TREE
        case 0xfc:
            return GBCartType.CAMERA
        case 0xfd:
            return GBCartType.TAMA5
        case 0xfe:
            return GBCartType.HuC3
        case 0xff:
            return GBCartType.HuC1 | GBCartType.RAM | GBCartType.BATTERY
        case _:
            return GBCartType.UNKNOWN


def _gb_validate_rom_size(value: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the ROM size for a GB/GBC game.'''
    actual = file_size(file)

    if actual == value:
        return (True, '')

    return (False, f'ROM size does not match file size (actual: {actual}, expected: {value})')


def _gb_parse_ram_size(header: BaseHeader) -> int:
    '''Parse the RAM size value for a GB/GBC game.'''
    match header.fields.get_value(int, 'RAM Size'):
        case 0x01:
            return 2 * 1024
        case 0x02:
            return 8 * 1024
        case 0x03:
            return 32 * 1024
        case 0x04:
            return 128 * 1024
        case 0x05:
            return 64 * 1024
        case _:
            return 0


def _gb_parse_dest_code(header: BaseHeader) -> str:
    '''Parse the destination code for a GB/GBC header.'''
    if header.fields.get_value(int, 'Destination Code') & 0x01 == 0:
        return GBDestination.JAPAN

    return GBDestination.OVERSEAS


def gb_header_checksum(data: bytes) -> int:
    '''Compute the header checksum for a GB/GBC header.'''
    _LOGGER.info('Computing GameBoy cartridge header checksum.')
    csum = 0

    for i in range(0x34, 0x4d):
        csum = csum - data[i] - 1

    return csum & 0xff


def _gb_validate_header_checksum(csum: int, header: BaseHeader, _file: ROBinary) -> ValidationStatus:
    '''Validate the GB/GBC cartridge header checksum.'''
    assert isinstance(header, FixedHeader)
    actual = gb_header_checksum(header.raw)

    if csum == actual:
        return (True, '')

    return (False, f'Invalid header checksum (expected: {csum:#04x}, actual: {actual:#04x})')


def gb_cart_checksum(rom: ROBinary) -> int:
    '''Compute the GB/GBC cartridge checksum for a binary stream.

       The checksum is a 16-bit sum of every byte of the ROM except the
       two bytes of the checksum itself at 0x014E-0x014F.

       Results are cached based on the source of the stream, as described
       for frit.core.file.FileSource, so that the checksum of a file opened
       with open_file() is computed only once when it is checked against
       several formats. Streams from other sources are never cached.'''
    source = file_source(rom)

    if source is not None and (cached := _GB_CART_CHECKSUM_CACHE.get(source)) is not None:
        return cached

    _LOGGER.info('Computing GameBoy cartridge data checksum')
    cur = rom.tell()
    rom.seek(0)
    data = memoryview(rom.read())
    rom.seek(cur)

    ret = (sum(data[:0x014e]) + sum(data[0x0150:])) & 0xffff

    if source is not None:
        _GB_CART_CHECKSUM_CACHE[source] = ret

    return ret


def _gb_validate_cart_checksum(csum: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the GB/GBC cartridge checksum.'''
    actual = gb_cart_checksum(file)

    if csum == actual:
        return (True, '')

    return (False, f'Invalid cartridge checksum (expected: {csum:#06x}, actual: {actual:#06x})')


class GBHeader(
    FixedHeader,
    name='Game Boy / Game Boy Color cartridge header',
    regex=GB_HEADER_REGEX,
    offset=0x0100,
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
            size=48,
        ),
        HeaderFieldMeta(
            name='Game Title',
            type=FieldType.FIXED_STRING,
            size=11,
        ),
        HeaderFieldMeta(
            name='Manufacturer Code',
            type=FieldType.FIXED_STRING,
            size=4,
        ),
        HeaderFieldMeta(
            name='CGB',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='New Licensee Code',
            type=FieldType.FIXED_STRING,
            size=2,
        ),
        HeaderFieldMeta(
            name='SGB',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Cartridge Type',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='ROM Size',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='RAM Size',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Destination Code',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Old Licensee Code',
            type=FieldType.INTEGER,
            size=1,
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
            name='Global Checksum',
            type=FieldType.INTEGER,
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
            parser=_gb_parse_game_title,
        ),
        HeaderDataMeta(
            name='Manufacturer Code',
            parser=_gb_parse_manufacturer_code,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='CGB',
            parser=_gb_parse_cgb_flag,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='New Licensee Code',
            parser=parse_ascii('New Licensee Code'),
        ),
        HeaderDataMeta(
            name='SGB',
            parser=lambda x: 'Supported' if x.fields.get_value(int, 'SGB') == 0x03 else 'Unsupported',
        ),
        HeaderDataMeta(
            name='Cartridge Type',
            parser=_gb_parse_cart_type,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='ROM Size',
            parser=lambda x: 32768 * (1 << x.fields.get_value(int, 'ROM Size')),
            validator=_gb_validate_rom_size,
            size_check=True,
        ),
        HeaderDataMeta(
            name='RAM Size',
            parser=_gb_parse_ram_size,
        ),
        HeaderDataMeta(
            name='Destination Code',
            type=int,
            parser=_gb_parse_dest_code,
        ),
        HeaderDataMeta(
            name='Old Licensee Code',
            type=int,
        ),
        HeaderDataMeta(
            name='ROM Version',
            type=int,
        ),
        HeaderDataMeta(
            name='Header Checksum',
            validator=_gb_validate_header_checksum,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Global Checksum',
            validator=_gb_validate_cart_checksum,
        ),
    ),
):
    '''Class for GameBoy and GameBoyColor ROM headers.

       GameBoy and GameBoy Color games include a header block 0x50 bytes
       long starting at offset 0x0100 within the file.

       This header consists of:

       - 4 bytes for the reset vector (many games use the same value here,
         but not all do).
       - 48 bytes for the Nintendo Logo. This is checked by the boot ROM,
         though GBC hardware only checks the first 24 bytes.
       - 16 bytes used for the game title and other info:
           - If byte 15 (counting from 0) is not 0x80 or 0xC0, it’s a GB
             game and the full 16 bytes is the title.
           - If byte 15 is 0x80 or 0xC0, it’s a GBC game and only the
             first 11 or 15 bytes is the title. If the title is only 11
             bytes, then bytes 11-14 are a manufacturer code.
       - 2 bytes for a licensee code.
       - 1 byte indicating SGB support.
       - 1 byte indicating cartridge type.
       - 1 byte indicating ROM size.
       - 1 byte indicating cartridge RAM size.
       - 1 byte indicating non-Japanese games.
       - 1 byte for a licensee code. This will be 0x33 if the earlier
         2 bytes are to be used.
       - 1 byte for a mask ROM version number.
       - 1 byte for a header checksum.
       - 2 bytes for a ROM checksum (excluding these two checksum bytes,
         not checked by the boot ROM).

       When validating the header, this class requires that:

       - The header is exactly 0x50 bytes long.
       - The whole Nintendo logo at offset 0x04 is correct.
       - The game title holds only printable ASCII characters and null
         bytes.
       - The header checksum is correct.

       A ROM whose cartridge type, CGB flag, or manufacturer code is not
       recognized, whose ROM size does not match the file, or whose ROM
       checksum is wrong is only a partial match.'''
    __slots__ = ()


_GBX_ID: Final = 'nintendo-gameboy-gbx'
_GBX_FOOTER_SIZE: Final = 64
_GBX_CONVERTER: Final = ROMConverter({_GBX_ID: convert_strip_header})


class GBXFooter(
    FixedHeader,
    name='GBX footer',
    offset=-_GBX_FOOTER_SIZE,
    regex=re.compile(rb'.{48}\x00\x00\x00\x40\x00\x00\x00\x01.{4}GBX!', re.DOTALL),
    fields=(
        HeaderFieldMeta(name='Mapper', type=FieldType.FIXED_STRING, size=4),
        HeaderFieldMeta(name='Battery', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Rumble', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Timer', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='Reserved', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='ROM Size', type=FieldType.INTEGER, size=4),
        HeaderFieldMeta(name='RAM Size', type=FieldType.INTEGER, size=4),
        HeaderFieldMeta(name='Mapper Data', type=FieldType.FIXED_STRING, size=32),
        HeaderFieldMeta(name='Footer Size', type=FieldType.INTEGER, size=4),
        HeaderFieldMeta(name='Major Version', type=FieldType.INTEGER, size=4),
        HeaderFieldMeta(name='Minor Version', type=FieldType.INTEGER, size=4),
        HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=4),
    ),
    data=(
        HeaderDataMeta(name='Mapper', parser=parse_ascii('Mapper')),
        HeaderDataMeta(name='Battery', type=int),
        HeaderDataMeta(name='Rumble', type=int),
        HeaderDataMeta(name='Timer', type=int),
        HeaderDataMeta(name='ROM Size', type=int),
        HeaderDataMeta(name='RAM Size', type=int),
        HeaderDataMeta(name='Mapper Data', type=bytes),
        HeaderDataMeta(name='Footer Size', type=int),
        HeaderDataMeta(name='Major Version', type=int),
        HeaderDataMeta(name='Minor Version', type=int),
    ),
):
    '''The big-endian cartridge metadata footer defined by the GBX v1.0 specification.'''
    __slots__ = ()

    def _init_header(self: Self, file: ROBinary) -> None:
        super()._init_header(file)
        if not self._offset or self.fields.get_value(int, 'ROM Size') != self._offset:
            raise BadHeader('GBX ROM size does not match the payload')


class GameBoyGBX(
    FlatROM,
    name='Nintendo Game Boy / Color Cartridge Dump in GBX Format',
    id=_GBX_ID,
    # A validated footer identifies the wrapper even when the internal header also matches a raw format.
    priority=PRIORITY_DEFAULT - 2 * PRIORITY_STEP,
    aliases=frozenset({'gbx', 'gameboy-gbx'}),
    file_extensions=frozenset({'.gb', '.gbc', '.gbx'}),
    platform=Platform.NINTENDO_GAME_BOY,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(GBXFooter,),
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
    file_size=FileSizeConstraint(minimum=_GBX_FOOTER_SIZE + 1, maximum=_GBX_FOOTER_SIZE + 0xFFFF_FFFF),
):
    '''A raw cartridge dump with a GBX cartridge metadata footer.'''
    __slots__ = ()

    def __init__(self: Self, path: Path, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        size = self.headers[GBXFooter.META.name].fields.get_value(int, 'ROM Size')
        self._parts['data'] = ROMFile(file=self._parts['patched'], name='ROM data', size=size)

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'rom_size': self._parts['data'].size,
            'original_rom_size': self._parts['raw'].size - _GBX_FOOTER_SIZE,
        }

    @property
    def match_views(self: Self) -> tuple[ROMView, ...]:
        data = self._parts['data']
        return super().match_views + (ROMView(name=data.name, role=ROMViewRole.DERIVED, data=data, part='data'),)


class GameBoyCGBUnsupported(
    FlatROM,
    name='Nintendo Game Boy Cartridge Dump (CGB Unsupported)',
    id='nintendo-gameboy-cgb-unsupported',
    aliases=frozenset({
        'gameboy-cgb-unsupported',
        'gb-cgb-unsupported',
    }),
    file_extensions=frozenset({
        '.gb',
        '.sgb',
    }),
    platform=Platform.NINTENDO_GAME_BOY,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        GBHeader,
    ),
    file_size=GB_CART_SIZE,
    converter=_GBX_CONVERTER,
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for GameBoy format ROMs that only support original hardware.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch,
    ) -> FormatMatch:
        if headers[GBHeader.META.name]['CGB'].value in {CGB.SUPPORTED, CGB.EXCLUSIVE}:
            return FormatMatch.BAD_STRUCTURE

        return result


class GameBoyCGBSupported(
    FlatROM,
    name='Nintendo Game Boy Cartridge Dump (CGB Supported)',
    id='nintendo-gameboy-cgb-supported',
    # Preferred to the other Game Boy formats that share its extensions.
    priority=PRIORITY_DEFAULT - PRIORITY_STEP,
    aliases=frozenset({
        'gameboy-cgb-supported',
        'gb-cgb-supported',
    }),
    file_extensions=frozenset({
        '.gb',
        '.gbc',
        '.sgb',
    }),
    platform=Platform.NINTENDO_GAME_BOY,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        GBHeader,
    ),
    file_size=GB_CART_SIZE,
    converter=_GBX_CONVERTER,
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for GameBoy format ROMs with GameBoy Color support.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if headers[GBHeader.META.name]['CGB'].value != CGB.SUPPORTED:
            return FormatMatch.BAD_STRUCTURE

        return result


GAME_BOY: Final = CompoundROMFormat(
    name='Nintendo Game Boy Cartridge Dump',
    id='nintendo-gameboy',
    aliases=frozenset({
        'gameboy',
        'gb',
    }),
    platform=Platform.NINTENDO_GAME_BOY,
    formats=(
        GameBoyCGBSupported,
        GameBoyCGBUnsupported,
    ),
)


class GameBoyColor(
    FlatROM,
    name='Nintendo Game Boy Color Cartridge Dump',
    id='nintendo-gameboy-color',
    aliases=frozenset({
        'cgb',
        'gameboy-color',
        'gbc',
    }),
    file_extensions=frozenset({'.gbc'}),
    platform=Platform.NINTENDO_GAME_BOY_COLOR,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        GBHeader,
    ),
    file_size=GB_CART_SIZE,
    converter=_GBX_CONVERTER,
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for GameBoyColor format ROMs'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if headers[GBHeader.META.name]['CGB'].value != CGB.EXCLUSIVE:
            return FormatMatch.BAD_STRUCTURE

        return result


def __getattr__(name: str) -> CompoundROMFormat:
    '''Preserve the original public format name.'''
    if name == 'GameBoy':
        return GAME_BOY

    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')


class GBSHeader(SoundHeader, name='GBS header', signature=b'GBS\x01', size=0x70):
    '''Game Boy sound program header.'''
    __slots__ = ()

    def _parse_metadata(self: Self, _file: ROBinary, size: int) -> InfoDict:
        track_count, first_track = self.raw[0x04:0x06]
        if not 1 <= first_track <= track_count or size == 0x70:
            raise BadHeader('Invalid GBS track range or missing program data')

        return {
            'version': self.raw[3],
            'track_count': track_count,
            'first_track': first_track,
            'load_address': int.from_bytes(self.raw[0x06:0x08], 'little'),
            'init_address': int.from_bytes(self.raw[0x08:0x0A], 'little'),
            'play_address': int.from_bytes(self.raw[0x0A:0x0C], 'little'),
            'stack_pointer': int.from_bytes(self.raw[0x0C:0x0E], 'little'),
            'timer_modulo': self.raw[0x0E],
            'timer_control': self.raw[0x0F],
            'title': sound_text(self.raw[0x10:0x30]),
            'artist': sound_text(self.raw[0x30:0x50]),
            'copyright': sound_text(self.raw[0x50:0x70]),
        }


class GameBoyGBS(
    SoundRip,
    name='Nintendo Game Boy GBS Sound Rip',
    id='nintendo-gameboy-gbs',
    file_extensions=frozenset({'.gbs'}),
    platform=Platform.NINTENDO_GAME_BOY,
    headers=(GBSHeader,),
    file_size=FileSizeConstraint(minimum=0x71),
):
    '''Nintendo Game Boy GBS Sound Rip.'''
    __slots__ = ()


#: The formats provided by this module.
FORMATS: Final = (
    GAME_BOY,
    GameBoyCGBSupported,
    GameBoyCGBUnsupported,
    GameBoyColor,
    GameBoyGBX,
    GameBoyGBS,
)
