# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Bandai WonderSwan and WonderSwan Color ROMs.

   Cartridges for both consoles have the same structure, which is
   described at https://ws.nesdev.org/wiki/ROM_header. The header has a
   flag for support of the WonderSwan Color, but dumps are named for
   the console their cartridge was released for, and commercial
   WonderSwan Color cartridges exist that do not have the flag set. The
   two are therefore told apart by file extension where it is one of
   theirs, and by the flag otherwise.

   WonderSwan sound rips in the WSR format are also supported.'''

import re

from typing import TYPE_CHECKING
lazy import os

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, validate_not_unknown, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...rom.helpers.sound import SoundHeader, SoundRip
lazy from ...rom.base import ROMFile
lazy from ...rom.header.exceptions import BadHeader
lazy from ...types.format import FormatMatch
lazy from ...util import file_size

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final, Self

    from ...file import FileObjectInfo
    from ...rom.header.core import VariableHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary
    from ...types.info import InfoDict

WONDERSWAN_HEADER_REGEX: Final = re.compile(rb'''
\xea                # Opcode of the far jump to the entry point
.{4}                # Offset and segment of the entry point
[\x00\x10\x20\x30\x40\x50\x60\x70\x80\x90\xa0\xb0\xc0\xd0\xe0\xf0] # Maintenance byte (the lower four bits must be zero)
.{7}                # Publisher ID, color flag, game ID, game version, ROM size, save type, and flags
[\x00-\x0f]         # Mapper (the upper four bits must be zero)
.{2}                # Checksum
''', re.VERBOSE | re.DOTALL)

# The size of the banks that the mapper of a cartridge maps ROM in.
_BANK_SIZE: Final = 0x1_0000

# The largest ROM that the header can describe.
_MAX_ROM_SIZE: Final = 64 * 1024 * 1024

# The size of the checksum that ends the header, which is not part of
# the data that it covers.
_CHECKSUM_SIZE: Final = 2

_READ_SIZE: Final = 1024 * 1024

_ROM_SIZES: Final = frozendict({
    0x00: 128 * 1024,
    0x01: 256 * 1024,
    0x02: 512 * 1024,
    0x03: 1024 * 1024,
    0x04: 2 * 1024 * 1024,
    0x05: 3 * 1024 * 1024,
    0x06: 4 * 1024 * 1024,
    0x07: 6 * 1024 * 1024,
    0x08: 8 * 1024 * 1024,
    0x09: 16 * 1024 * 1024,
    0x0a: 32 * 1024 * 1024,
    0x0b: 64 * 1024 * 1024,
})
_SAVE_TYPES: Final = frozendict({
    0x00: 'None',
    0x01: 'SRAM (256 Kbit)',
    0x02: 'SRAM (256 Kbit)',
    0x03: 'SRAM (1 Mbit)',
    0x04: 'SRAM (2 Mbit)',
    0x05: 'SRAM (4 Mbit)',
    0x10: 'EEPROM (1 Kbit)',
    0x20: 'EEPROM (16 Kbit)',
    0x50: 'EEPROM (8 Kbit)',
})
_MAPPERS: Final = frozendict({
    0x00: 'Bandai 2001',
    0x01: 'Bandai 2003',
})


def _parse_entry_point(header: BaseHeader) -> str:
    '''Parse the target of the far jump that starts the header, as a segment and an offset.'''
    return f'{header.fields.get_value(int, "Entry Point Segment"):04X}:{header.fields.get_value(int, "Entry Point Offset"):04X}'


def _parse_color(header: BaseHeader) -> bool:
    '''Parse whether the cartridge supports the color mode of the WonderSwan Color.'''
    return bool(header.fields.get_value(int, 'Color') & 0x01)


def _parse_version(header: BaseHeader) -> int:
    '''Parse the game version, which is the lower seven bits of its byte.'''
    return header.fields.get_value(int, 'Game Version') & 0x7f


def _parse_eeprom_protection(header: BaseHeader) -> bool:
    '''Parse whether the write protection of the internal EEPROM is left enabled.'''
    return not header.fields.get_value(int, 'Game Version') & 0x80


def _parse_rom_size(header: BaseHeader) -> int | None:
    '''Parse the ROM size, which is None for values without a known meaning.'''
    return _ROM_SIZES.get(header.fields.get_value(int, 'ROM Size'))


def _validate_rom_size(size: int | None, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the ROM size against the size of the file.

       The field is not used by the console, and commercial cartridges
       exist whose ROM is larger than it claims, so only files that are
       smaller than the header claims are treated as invalid. Values
       without a known meaning cannot be validated.'''
    if size is None:
        return (None, 'Unknown ROM size')

    actual = file_size(file)

    if actual >= size:
        return (True, '')

    return (False, f'Actual ROM size {actual}')


def _parse_save_type(header: BaseHeader) -> str:
    '''Parse the type and size of the save memory.'''
    b = header.fields.get_value(int, 'Save Type')

    return _SAVE_TYPES.get(b, f'Unknown ({b:#04x})')


def _parse_orientation(header: BaseHeader) -> str:
    '''Parse the orientation that the console starts the cartridge in.'''
    return 'Vertical' if header.fields.get_value(int, 'Flags') & 0x01 else 'Horizontal'


def _parse_bus_width(header: BaseHeader) -> int:
    '''Parse the width in bits of the data bus of the ROM.'''
    return 16 if header.fields.get_value(int, 'Flags') & 0x04 else 8


def _parse_wait_state(header: BaseHeader) -> bool:
    '''Parse whether accesses to the ROM take an additional cycle.'''
    return bool(header.fields.get_value(int, 'Flags') & 0x08)


def _parse_mapper(header: BaseHeader) -> str:
    '''Parse the mapper of the cartridge.'''
    b = header.fields.get_value(int, 'Mapper')

    return _MAPPERS.get(b, f'Unknown ({b:#04x})')


def _validate_checksum(checksum: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the checksum, which is the 16-bit sum of all bytes of the ROM that precede it.'''
    remaining = file_size(file) - _CHECKSUM_SIZE
    actual = 0
    file.seek(0, os.SEEK_SET)

    while remaining > 0 and (block := file.read(min(remaining, _READ_SIZE))):
        actual += sum(block)
        remaining -= len(block)

    actual &= 0xffff

    if actual == checksum:
        return (True, '')

    return (False, f'Actual checksum {actual:#06x}')


class WonderSwanHeader(
    FixedHeader,
    name='WonderSwan cartridge header',
    regex=WONDERSWAN_HEADER_REGEX,
    offset=-0x10,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Entry Point Opcode',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Entry Point Offset',
            type=FieldType.INTEGER,
            size=2,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Entry Point Segment',
            type=FieldType.INTEGER,
            size=2,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Maintenance',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Publisher ID',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Color',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Game ID',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Game Version',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='ROM Size',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Save Type',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Flags',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Mapper',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Checksum',
            type=FieldType.INTEGER,
            size=_CHECKSUM_SIZE,
            little_endian=True,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Entry Point',
            parser=_parse_entry_point,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Maintenance',
            type=int,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Publisher ID',
            type=int,
        ),
        HeaderDataMeta(
            name='Color Support',
            parser=_parse_color,
        ),
        HeaderDataMeta(
            name='Game ID',
            type=int,
        ),
        HeaderDataMeta(
            name='Game Version',
            parser=_parse_version,
        ),
        HeaderDataMeta(
            name='Internal EEPROM Write Protection',
            parser=_parse_eeprom_protection,
        ),
        HeaderDataMeta(
            name='ROM Size',
            parser=_parse_rom_size,
            validator=_validate_rom_size,
            size_check=True,
        ),
        HeaderDataMeta(
            name='Save Type',
            parser=_parse_save_type,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='Orientation',
            parser=_parse_orientation,
        ),
        HeaderDataMeta(
            name='ROM Bus Width',
            parser=_parse_bus_width,
        ),
        HeaderDataMeta(
            name='ROM Wait State',
            parser=_parse_wait_state,
        ),
        HeaderDataMeta(
            name='Mapper',
            parser=_parse_mapper,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='Checksum',
            validator=_validate_checksum,
        ),
    ),
):
    '''Class for WonderSwan and WonderSwan Color cartridge headers.

       The header is part of the cartridge itself. It is the last 16
       bytes of the ROM, which is where the processor starts executing
       on reset, and consists of:

       - a far jump to the start of the program: the opcode 0xEA,
         followed by the offset and the segment of the target as
         little-endian 16-bit integers;
       - the maintenance byte, of which the console requires the lower
         four bits to be zero;
       - the ID of the publisher;
       - a byte whose lowest bit indicates support for the color mode
         of the WonderSwan Color;
       - the ID of the game;
       - a byte holding the version of the game in its lower seven
         bits, and a flag in its highest bit that disables the write
         protection of the internal EEPROM of the console;
       - the size of the ROM, as one of a list of values;
       - the type and size of the save memory, as one of a list of
         values;
       - a byte of flags: bit 0 is set if the cartridge starts in
         vertical orientation, bit 2 if the ROM has a 16-bit data bus
         instead of an 8-bit one, and bit 3 if accesses to the ROM
         take an additional cycle;
       - the mapper of the cartridge, of which the console requires
         the upper four bits to be zero;
       - the checksum, which is the sum of all preceding bytes of the
         ROM as a little-endian 16-bit integer.

       The opcode of the far jump must be present for the class to
       recognize the header, and the bits of the maintenance byte and
       of the mapper that the console requires to be zero must be
       zero. The save type, mapper, and checksum are additionally
       validated to have known or correct values. The ROM size is
       validated to not be larger than the file if it has a known value,
       as the field is not used by the console and commercial
       cartridges exist whose ROM is larger than it claims.'''
    __slots__ = ()


def _match_console(
    cls: type[FlatROM],
    other: type[FlatROM],
    color: bool,
    headers: Mapping[str, FixedHeader | VariableHeader],
    file: FileObjectInfo,
    result: FormatMatch,
    *,
    ignore_extensions: bool,
) -> FormatMatch:
    '''Decide whether a file with a valid header is for the console of `cls` instead of that of `other`.

       The file extension decides if it is one of either format.
       Otherwise the file is for the console of `cls` if the color
       support flag of its header is equal to `color`.'''
    # The match of the grandparent class only considers the file extension.
    if super(FlatROM, cls)._match_format(file, ignore_extensions=ignore_extensions) > FormatMatch.NO_MATCH:
        return result

    if super(FlatROM, other)._match_format(file, ignore_extensions=ignore_extensions) > FormatMatch.NO_MATCH:
        return FormatMatch.NO_MATCH

    if headers[WonderSwanHeader.META.name]['Color Support'].value is not color:
        return FormatMatch.BAD_STRUCTURE

    return result


_FILE_SIZE: Final = FileSizeConstraint(
    minimum=_BANK_SIZE,
    maximum=_MAX_ROM_SIZE,
    alignment=_BANK_SIZE,
)


class WonderSwan(
    FlatROM,
    name='Bandai WonderSwan Cartridge Dump',
    id='bandai-wonderswan',
    aliases=frozenset({
        'wonderswan',
        'ws',
    }),
    file_extensions=frozenset({
        '.ws',
    }),
    platform=Platform.BANDAI_WONDERSWAN,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=_FILE_SIZE,
    headers=(
        WonderSwanHeader,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for WonderSwan format ROMs.

       All WonderSwan ROMs end with a 16 byte header, and are a whole
       number of 64 KiB banks in size.

       Files with the extension of WonderSwan Color ROMs do not match.
       Files with neither extension only match if their header does not
       indicate support for the WonderSwan Color.'''
    __slots__ = ()

    @classmethod
    def _finish_match(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch,
        *,
        ignore_extensions: bool,
    ) -> FormatMatch:
        return _match_console(cls, WonderSwanColor, False, headers, file, result, ignore_extensions=ignore_extensions)


class WonderSwanColor(
    FlatROM,
    name='Bandai WonderSwan Color Cartridge Dump',
    id='bandai-wonderswan-color',
    aliases=frozenset({
        'wonderswan-color',
        'wsc',
    }),
    file_extensions=frozenset({
        '.wsc',
    }),
    platform=Platform.BANDAI_WONDERSWAN_COLOR,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=_FILE_SIZE,
    headers=(
        WonderSwanHeader,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for WonderSwan Color format ROMs.

       These have the same structure as WonderSwan ROMs.

       Files with the extension of WonderSwan ROMs do not match. Files
       with neither extension only match if their header indicates
       support for the WonderSwan Color.'''
    __slots__ = ()

    @classmethod
    def _finish_match(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch,
        *,
        ignore_extensions: bool,
    ) -> FormatMatch:
        return _match_console(cls, WonderSwan, True, headers, file, result, ignore_extensions=ignore_extensions)


class WSRHeader(SoundHeader, name='WSR footer', signature=b'WSRF', size=0x20, offset=-0x20):
    '''Footer of a WonderSwan sound rip.'''
    __slots__ = ()

    def _parse_metadata(self: Self, _file: ROBinary, size: int) -> InfoDict:
        if size == 0x20:
            raise BadHeader('WSR is missing its program data')

        return {'first_track': self.raw[5], 'program_size': self.offset}


class WonderSwanWSR(
    SoundRip,
    name='Bandai WonderSwan WSR Sound Rip',
    id='bandai-wonderswan-wsr',
    file_extensions=frozenset({'.wsr'}),
    platform=Platform.BANDAI_WONDERSWAN,
    headers=(WSRHeader,),
    file_size=FileSizeConstraint(minimum=0x21),
):
    '''Bandai WonderSwan WSR Sound Rip.'''
    __slots__ = ()

    @property
    def _hash_components(self: Self) -> Mapping[str, ROBinary]:
        footer = self.headers[WSRHeader.META.name]
        return {'raw': ROMFile(file=self._parts['patched'], name='WSR program data', size=footer.offset)}


#: The formats provided by this module.
FORMATS: Final = (
    WonderSwan,
    WonderSwanColor,
    WonderSwanWSR,
)
