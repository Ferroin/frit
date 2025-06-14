# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Nintendo Entertainment System ROMs.'''

from __future__ import annotations

import hashlib
import logging
import math
import os
import re
import struct

from typing import TYPE_CHECKING, Final, Self, TypeVar

from ..base import BaseROM, CompoundROMFormat, CustomHash, FlatHeaderROM, FormatConverter, FormatInfo, LibretroCRC, convert_strip_header
from ..header.core import FixedHeaderMeta, ROMHeader
from ..header.data import (HeaderDataMeta, ValidationStatus, parse_ascii, parse_bool, parse_direct,
                           validate_magic_number, validate_not_unknown, validate_via_header_regex)
from ..header.fields import CompoundFieldMeta, CompoundFieldType, FieldType, HeaderFieldMeta
from ...util import file_size, is_power_of_two

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from ...types.file import ROBinaryFile

_logger: Final = logging.getLogger(__name__)

T = TypeVar('T')

SWC_HEADER_REGEX: Final = re.compile(rb'''
..         # ROM size in 8k increments
.          # Emulation mode
\0{7}      # Reserved
\xAA\xBB   # Magic number
[\x04\x05] # SNES image marker
\0{502}    # Padding
''', re.VERBOSE | re.DOTALL)

SNES_CART_HEADER_REGEX: Final = re.compile(rb'''
.{16}                          # Extended header data
[ -~]{20}[ -~\0]               # Cartridge title
[\x20\x21\x23\x25\x30\x31\x35] # ROM speed and memory map mode
.{10}                          # Assorted header fields
.{32}                          # Interrupt table
''', re.VERBOSE | re.DOTALL)


def _shiftkilo(v: int) -> int:
    '''Interpret a shift counted number of kilobytes.

       This is used for size fields in the SNES cartridge header.'''
    return (1 << v) * 1024


def _generate_rom_mirror_data(data: bytes | bytearray) -> Generator[int, None, None]:
    '''Generator that handles the ROM mirroring required for SNES checksum calculation.

       A physical cartridge will mirror its ROM chips to fill the memory
       map, but a ROM file dump will usually try to omit duplication. To
       accommodate this, when the file's size is not already a power of 2,
       it will be treated as a combination of two regions, each a power of
       2 in size. The larger of the two always comes first in the file,
       and the smaller one will be duplicated until the combined size
       reaches the next power of 2. The total size will match what is
       specified in the ROM header, and when preparing a dump we must
       ensure the result of this process matches the physical cart's
       mirrored memory map.

       If a ROM file's data size is neither a power of 2 nor the sum of
       two powers of 2, the smaller portion will be padded using null
       bytes to the next power of two and then the above logic will
       be applied.'''
    total_sz = len(data)

    if is_power_of_two(total_sz):
        for x in data:
            yield x
    else:
        region1_sz = 2 ** math.floor(math.log2(total_sz))
        region2_sz = total_sz - region1_sz
        padding_sz = 0

        if not is_power_of_two(region2_sz):
            padding_sz = (2 ** math.ceil(math.log2(total_sz))) - region2_sz

        region2_total = region2_sz + padding_sz

        for x in data[:region1_sz]:
            yield x

        for i in range(0, region1_sz // region2_total):
            for x in data[region1_sz:]:
                yield x

            for j in range(0, padding_sz):
                yield 0


def _parse_swc_sram_size(header: ROMHeader) -> int:
    '''Parse the SRAM size field of a SWC copier header.'''
    match header.fields.get_value(int, 'SWC Emulation Mode', 'Emulated SRAM Size'):
        case 0x0:
            return 0
        case 0x1:
            return 16 * 1024
        case 0x2:
            return 64 * 1024
        case 0x3:
            return 256 * 1024
        case _:
            raise RuntimeError


class SWCHeader(ROMHeader):
    '''Class for Super Wild Card copier headers.

       This type of copier header was used by most widely used copiers
       for the SNES/SFC, but emulators almost never actually need it to
       use a ROM.

       The header consists of 512 bytes of data starting at offset 0.

       The header fields are:

       - 2 bytes for the ROM size, stored in units of 8192.
       - 1 byte for the SWC emulation mode:
         - Bit 0 indicates the use of an external cartridge memory image
         - Bit 1 indicates ‘Mode 2’ versus ‘Mode 3’
         - Bits 2-3 indicate emulated SRAM size
         - Bit 4 indicates DRAM/ROM mapping mode
         - Bit 5 indicates SRAM mapping mode
         - Bit 6 is used with multi-file game dumps to indicate the final file
         - Bit 7 indicates ‘Mode 1’
       - 7 null bytes
       - The exact bytes 0xAA 0xBB (serving as a format identifier)
       - 1 byte flagging the file type (a similar header format was used
         in other copiers from the same company, this distinguishes what
         the file contents are).
       - 502 null bytes

       When validating the header, this class checks that:
       - The parts that are supposed to be null bytes are indeed null bytes.
       - The magic numbers are correct.
       - The ROM size is correct.'''
    META = FixedHeaderMeta(
        name='SWC/SMC copier header',
        regex=SWC_HEADER_REGEX,
        offset=0x0,
        required=True,
        fields=(
            HeaderFieldMeta(
                name='ROM Size',
                type=FieldType.INTEGER,
                little_endian=True,
                size=2,
            ),
            HeaderFieldMeta(
                name='SWC Emualtion Mode',
                type=FieldType.COMPOUND,
                extra=(
                    CompoundFieldMeta(
                        name='External Cartridge Memory Image',
                        type=CompoundFieldType.BOOLEAN,
                        size=1,
                    ),
                    CompoundFieldMeta(
                        name='Mode 2/3',
                        type=CompoundFieldType.BOOLEAN,
                        size=1,
                    ),
                    CompoundFieldMeta(
                        name='Emulated SRAM Size',
                        type=CompoundFieldType.INTEGER,
                        size=2,
                    ),
                    CompoundFieldMeta(
                        name='DRAM Mapping Mode',
                        type=CompoundFieldType.BOOLEAN,
                        size=1
                    ),
                    CompoundFieldMeta(
                        name='SRAM Mapping Mode',
                        type=CompoundFieldType.BOOLEAN,
                        size=1
                    ),
                    CompoundFieldMeta(
                        name='Last File of Game',
                        type=CompoundFieldType.BOOLEAN,
                        size=1,
                    ),
                    CompoundFieldMeta(
                        name='Mode 1',
                        type=CompoundFieldType.BOOLEAN,
                        size=1,
                    ),
                ),
            ),
            HeaderFieldMeta(
                name='Padding 1',
                type=FieldType.FIXED_STRING,
                size=7,
            ),
            HeaderFieldMeta(
                name='File ID Code',
                type=FieldType.FIXED_STRING,
                size=2,
            ),
            HeaderFieldMeta(
                name='File ID Type',
                type=FieldType.INTEGER,
                size=1,
            ),
            HeaderFieldMeta(
                name='Padding 2',
                type=FieldType.FIXED_STRING,
                size=502,
            ),
        ),
        data=(
            HeaderDataMeta(
                name='Reported ROM Size',
                parser=lambda x: 8192 * x.fields.get_value(int, 'ROM Size'),
            ),
            HeaderDataMeta(
                name='External Cartridge Memory Image',
                parser=parse_direct(bool, 'SWC Emulation Mode', 'External Cartridge Memory Image'),
            ),
            HeaderDataMeta(
                name='Mode 2/3',
                parser=parse_bool(('Mode 2', 'Mode 3'), 'SWC Emulation Mode', 'Mode 2/3'),
            ),
            HeaderDataMeta(
                name='Emulated SRAM Size',
                parser=_parse_swc_sram_size,
            ),
            HeaderDataMeta(
                name='DRAM Mapping Mode',
                parser=parse_bool(('Mode 21', 'Mode 20'), 'SWC Emulation Mode', 'DRAM Mapping Mode'),
            ),
            HeaderDataMeta(
                name='SRAM Mapping Mode',
                parser=parse_bool(('Mode 2', 'Mode 1'), 'SWC Emulation Mode', 'SRAM Mapping Mode'),
            ),
            HeaderDataMeta(
                name='Last File of Game',
                parser=parse_direct(bool, 'SWC Emulation Mode', 'Last File of Game'),
            ),
            HeaderDataMeta(
                name='Mode 1',
                parser=parse_bool(('Mode 0', 'Mode 1'), 'SWC Emulation Mode', 'Mode 1'),
            ),
            HeaderDataMeta(
                name='File ID Type',
                validator=validate_via_header_regex,
            ),
        ),
    )


def _parse_snes_map_mode(header: ROMHeader) -> str:
    '''Parse the map mode from an SNES header.'''
    mode = header.fields.get_value(int, 'ROM Speed & Map Mode', 'Map Mode')

    match mode:
        case 0x0:
            return 'LoROM'
        case 0x1:
            return 'HiROM'
        case 0x3:
            return 'SA-1'
        case 0x5:
            return 'ExHiROM'
        case _:
            return f'Unknown ({mode:#X})'


def _validate_snes_map_mode(value: str, header: ROMHeader, _file: ROBinaryFile) -> ValidationStatus:
    '''Validate the memory map mode in a SNES/SFC header.'''
    match value:
        case 'LoROM' | 'SA-1':
            if header.offset in {
                0x0081b0,
                0x007fb0,
            }:
                return (True, '')
        case 'HiROM':
            if header.offset in {
                0x0101b0,
                0x00ffb0,
            }:
                return (True, '')
        case 'ExHiROM':
            if header.offset in {
                0x4101b0,
                0x40ffb0,
            }:
                return (True, '')
        case _:
            return (False, 'Unknown map mode')

    return (False, 'Header is not located at the correct location for the indicated map mode')


def _parse_snes_chipset(header: ROMHeader) -> str:
    '''Parse the chipset information from a SNES/SFC header.'''
    chipset = header.fields.get_value(int, 'Chipset')

    match chipset:
        case 0x00:
            return 'ROM only'
        case 0x01:
            return 'ROM + RAM'
        case 0x02:
            return 'ROM + RAM + Battery'

    match chipset & 0x0f:
        case 0x3:
            ret = 'ROM + '
        case 0x4:
            ret = 'ROM + RAM + '
        case 0x5:
            ret = 'ROM + RAM + Battery + '
        case 0x6:
            ret = 'ROM + Battery + '
        case _:
            return f'Unknown ({chipset:#02X})'

    match chipset >> 4:
        case 0x0:
            ret += 'DSP'
        case 0x1:
            ret += 'Super FX'
        case 0x2:
            ret += 'OBC1'
        case 0x3:
            ret += 'SA-1'
        case 0x4:
            ret += 'SDD-1'
        case 0x5:
            ret += 'S-RTC'
        case 0xe:
            ret += 'Other Coprocessor'
        case 0xf:
            subtype = header.fields.get_value(int, 'Chipset Subtype')

            match subtype:
                case 0x00:
                    ret += 'SPC7110'
                case 0x01:
                    ret += 'ST010/ST011'
                case 0x02:
                    ret += 'ST018'
                case 0x03:
                    ret += 'Cx4'
                case _:
                    ret += f'Unknown Custom Coprocessor ({subtype:#02X})'
        case _:
            return f'Unknown ({chipset:#02X})'

    return ret


def _validate_snes_rom_size(value: int, _header: ROMHeader, file: ROBinaryFile) -> ValidationStatus:
    '''Validate the ROM size in an SNES header.'''
    if value > 16777216:
        return (False, 'ROM size is impossible')

    sz = file_size(file)

    if sz in range(value >> 1, value + 512):
        return (True, '')

    return (False, f'ROM size is outside of expected range (actual: {sz}, expected is between {value >> 1} and {value} inclusive)')


def _parse_snes_destination_code(header: ROMHeader) -> str:
    '''Parse the destination code from an SNES header.'''
    dc = header.fields.get_value(int, 'Destination Code')

    match dc:
        case 0x00:
            return 'Japan'
        case 0x01:
            return 'North America (USA and Canada)'
        case 0x02:
            return 'All of Europe'
        case 0x03:
            return 'Scandinavia'
        case 0x06:
            return 'Europe (French only)'
        case 0x07:
            return 'Dutch'
        case 0x08:
            return 'Spanish'
        case 0x09:
            return 'German'
        case 0x0a:
            return 'Italian'
        case 0x0b:
            return 'Chinese'
        case 0x0d:
            return 'Korean'
        case 0x0e:
            return 'Common'
        case 0x0f:
            return 'Canada'
        case 0x10:
            return 'Brazil'
        case 0x11:
            return 'Australia'
        case 0x12 | 0x13 | 0x14:
            return f'Other Variation ({dc:#02X})'
        case _:
            return f'Unknown ({dc:#02X})'


def _parse_snes_developer_id(header: ROMHeader) -> int | str:
    '''Parse the developer ID from an SNES header.'''
    dev_id = header.fields.get_value(int, 'Developer ID')

    if dev_id == 0x33:
        unknown = False
        mc = header.fields.get_value(bytes, 'Maker Code')

        try:
            pmc = mc.decode('ascii')
        except UnicodeDecodeError:
            unknown = True
        else:
            if not pmc.isprintable():
                unknown = True

        if unknown:
            return f'Unknown (0x{mc.hex()})'

        return pmc
    else:
        return str(dev_id)


def _validate_snes_checksum_complement(value: int, header: ROMHeader, _file: ROBinaryFile) -> ValidationStatus:
    '''Validate the checksum complement in an SNES header.'''
    csum = header.fields.get_value(int, 'ROM Checksum')

    if (csum + value) & 0xffff == 0xffff:
        return (True, '')

    return (False, 'Checksum complement and checksum do not sum to 65535')


def snes_checksum(data: bytes, header_offset: int) -> int:
    '''Calculate the SNES checksum of the given data.'''
    tmp = bytearray(data)
    tmp[header_offset + 44] = 0xff
    tmp[header_offset + 45] = 0xff
    tmp[header_offset + 46] = 0x00
    tmp[header_offset + 47] = 0x00

    if (len(tmp) - 512) % 8192 == 0:
        tmp = tmp[512:]

    ret = 0

    for x in _generate_rom_mirror_data(tmp):
        ret += x

    return ret & 0xffff


def _validate_snes_checksum(value: int, header: ROMHeader, file: ROBinaryFile) -> ValidationStatus:
    '''Validate the header checksum in a SNES header.'''
    cur = file.tell()
    file.seek(0, os.SEEK_SET)
    actual = snes_checksum(file.read(-1), header.offset)
    file.seek(cur, os.SEEK_SET)

    if actual == value:
        return (True, '')

    return (False, f'Invalid checksum (expected: {value:#04x}, actual: {actual:#04x})')


def _parse_snes_reset_vector(header: ROMHeader) -> int:
    '''Parse the reset vector from an SNES header.'''
    return int(struct.unpack(
        '<H',
        header.fields.get_value(bytes, 'Interrupt Vectors')[-4:-2],
    )[0])


def _snes_extended_header_parser(func: Callable[[ROMHeader], T]) -> Callable[[ROMHeader], T | None]:
    '''Decorator to wrap parsers for SNES extended header fields.'''
    def f(header: ROMHeader) -> T | None:
        if header.fields.get_value(int, 'Developer ID') != 0x33:
            return None

        return func(header)

    return f


@_snes_extended_header_parser
def _parse_snes_game_code(header: ROMHeader) -> str:
    '''Parse the game code from an SNES header.'''
    return header.fields.get_value(bytes, 'Game Code').decode('ascii')


@_snes_extended_header_parser
def _parse_snes_expansion_flash_size(header: ROMHeader) -> int:
    '''Parse the expansion flash size from an SNES header.'''
    return _shiftkilo(header.fields.get_value(int, 'Expansion Flash Size'))


@_snes_extended_header_parser
def _parse_snes_expansion_ram_size(header: ROMHeader) -> int:
    '''Parse the expansion RAM size from an SNES header.'''
    return _shiftkilo(header.fields.get_value(int, 'Expansion RAM Size'))


class SNESCartHeader(ROMHeader):
    '''Class for SNES/SFC cartridge headers.

       This is an internal header found in all valid SNES/SFC ROM images
       which describes the cartridge hardware. It’s not actually used
       by the original SNES hardware, but is required by all emulators
       as it encodes information that is critical to correct emulation.

       There are two versions of this header, the original which is 64
       bytes long, and an extended version which is 80 bytes long. This
       class always loads the header as if it were the extended version,
       but only populates the fields for the extended version if it can
       confirm that it is an extended header.

       Additionally, due to complexities in memory map of the SNES/SFC
       hardware, there are three posssible locations the header may be
       found at in the actual ROM file:

       - Offset 0x007FB0 for ROMs that use the LoROM mapping.
       - Offset 0x00FFB0 for ROMs that use the HiROM mapping.
       - Offset 0x40FFB0 for ROMs that use the ExHiROM mapping.

       Because we support headered ROMs, we also need to check locations
       exactly 512 bytes after these offsets.

       These offsets are checked in reverse order and the first one that
       is valid is used.

       The header fields are:

       - 2 ASCII bytes for a maker code, only in the extended header
       - 4 ASCII bytes for a game code, only in the extended header
       - 6 reserved bytes, only in the extended header
       - 1 byte for the expansion flash size, only in the extended header
       - 1 byte for the expansion RAM size, only in the extended header
       - 1 byte for the ‘special version’, only in the extended header
       - 1 byte for the chipset subtype, only in the extended header
       - 21 ASCII bytes for the game title
       - 1 byte for the ROM speed and memory map mode consisting of:
         - 3 bits used for an unknown purpose. The official NoA
           documentation says these must be 0b001, but in practice the
           console does not verify this and a number of commercial games
           had different values (usually 0b000 or 0b011) here.
         - A single bit indicating the ROM speed (0=slow, 1=fast)
         - 4 bits indicating the map mode. Only values of 0x0, 0x1,
           0x3, or 0x5 are valid, and correspond to LoROM, SA-1 LoROM,
           HiROM, and ExHiROM respectively.
       - 1 byte indicating the chipset type
       - 1 byte indicating the region
       - 1 byte indicating the developer ID, a value of 0x33 here marks
         the presence of an extended header
       - 1 byte indicating the ROM version
       - 2 bytes for the complement of the ROM checksum
       - 2 bytes for the ROM checksum
       - 32 bytes for the interrupt vectors (bytes 29 and 30 are the
         reset vector).

       This class validates the following aspects of the header:

       - The ROM speed and memory map mode byte is correct based on the
         location of the header within the file.
       - The reset vector in the interrupt vectors points to a location
         within ROM data (that is, it has a value of at least 0x8000).
       - The specified ROM size is at least as large as the file size
         (minus any header).
       - Both the specified ROM size and specified RAM size are no
         larger than 16 MiB (this is a hard upper limit due to addressing
         constraints).

       The checksum and it’s complement are intentionally not validated,
       as it is not unusual for them to be wrong in ROM hacks or homebrew
       content.'''
    META = FixedHeaderMeta(
        name='SNES/SFC cartridge header',
        regex=SNES_CART_HEADER_REGEX,
        offset=(
            0x4101b0,
            0x40ffb0,
            0x0101b0,
            0x00ffb0,
            0x0081b0,
            0x007fb0,
        ),
        required=True,
        fields=(
            HeaderFieldMeta(
                name='Maker Code',
                type=FieldType.FIXED_STRING,
                size=2,
            ),
            HeaderFieldMeta(
                name='Game Code',
                type=FieldType.FIXED_STRING,
                size=4,
            ),
            HeaderFieldMeta(
                name='Reserved',
                type=FieldType.FIXED_STRING,
                size=6,
            ),
            HeaderFieldMeta(
                name='Expansion Flash Size',
                type=FieldType.INTEGER,
                size=1,
            ),
            HeaderFieldMeta(
                name='Expansion RAM Size',
                type=FieldType.INTEGER,
                size=1,
            ),
            HeaderFieldMeta(
                name='Special Version',
                type=FieldType.INTEGER,
                size=1,
            ),
            HeaderFieldMeta(
                name='Chipset Subtype',
                type=FieldType.INTEGER,
                size=1,
            ),
            HeaderFieldMeta(
                name='Cartridge Title',
                type=FieldType.FIXED_STRING,
                size=21,
            ),
            HeaderFieldMeta(
                name='ROM Speed & Map Mode',
                type=FieldType.COMPOUND,
                extra=(
                    CompoundFieldMeta(
                        name='Fixed Value',
                        type=CompoundFieldType.INTEGER,
                        size=3,
                    ),
                    CompoundFieldMeta(
                        name='ROM Speed',
                        type=CompoundFieldType.BOOLEAN,
                    ),
                    CompoundFieldMeta(
                        name='Map Mode',
                        type=CompoundFieldType.INTEGER,
                        size=4,
                    ),
                ),
            ),
            HeaderFieldMeta(
                name='Chipset',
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
                name='Developer ID',
                type=FieldType.INTEGER,
                size=1,
            ),
            HeaderFieldMeta(
                name='ROM Version',
                type=FieldType.INTEGER,
                size=1,
            ),
            HeaderFieldMeta(
                name='ROM Checksum Complement',
                type=FieldType.INTEGER,
                little_endian=True,
                size=2,
            ),
            HeaderFieldMeta(
                name='ROM Checksum',
                type=FieldType.INTEGER,
                little_endian=True,
                size=2,
            ),
            HeaderFieldMeta(
                name='Interrupt Vectors',
                type=FieldType.FIXED_STRING,
                size=32,
            ),
        ),
        data=(
            HeaderDataMeta(
                name='Cartridge Title',
                parser=parse_ascii('Cartridge Title'),
            ),
            HeaderDataMeta(
                name='RSM Magic Number',
                parser=parse_direct(int, 'ROM Speed & Map Mode', 'Fixed Value'),
                validator=validate_magic_number(1, int),
            ),
            HeaderDataMeta(
                name='ROM Speed',
                parser=parse_bool(('Fast', 'Slow'), 'ROM Speed & Map Mode', 'ROM Speed'),
            ),
            HeaderDataMeta(
                name='Map Mode',
                parser=_parse_snes_map_mode,
                validator=_validate_snes_map_mode,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Chipset',
                parser=_parse_snes_chipset,
                validator=validate_not_unknown,
            ),
            HeaderDataMeta(
                name='ROM Size',
                parser=lambda x: _shiftkilo(x.fields.get_value(int, 'ROM Size')),
                validator=_validate_snes_rom_size,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='RAM Size',
                parser=lambda x: _shiftkilo(x.fields.get_value(int, 'RAM Size')),
                validator=lambda x: (True, '') if x <= 16777216 else (False, 'RAM Size is impossible'),
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Region',
                parser=_parse_snes_destination_code,
            ),
            HeaderDataMeta(
                name='Developer ID',
                parser=_parse_snes_developer_id,
                validator=validate_not_unknown,
            ),
            HeaderDataMeta(
                name='ROM Version',
                type=int,
            ),
            HeaderDataMeta(
                name='ROM Checksum Complement',
                validator=_validate_snes_checksum_complement,
            ),
            HeaderDataMeta(
                name='ROM Checksum',
                validator=_validate_snes_checksum,
            ),
            HeaderDataMeta(
                name='Reset Vector',
                parser=_parse_snes_reset_vector,
                validator=lambda x: (True, '') if x in range(0x8000, 0xFFBC) else (False, 'Reset vector points outside of ROM data'),
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Game Code',
                parser=_parse_snes_game_code,
            ),
            HeaderDataMeta(
                name='Expansion Flash Size',
                parser=_parse_snes_expansion_flash_size,
            ),
            HeaderDataMeta(
                name='Expansion RAM Size',
                parser=_parse_snes_expansion_ram_size,
            ),
            HeaderDataMeta(
                name='Special Version',
                parser=_snes_extended_header_parser(lambda x: x.fields.get_value(int, 'Special Version')),
            ),
        ),
    )


class SNESRAHash(CustomHash):
    '''SNES RetroAchievements hash.

       RA looks at the file size to identify if there is a file header
       or not. If the size is exactly 512 bytes greater than a multiple
       of 8192 bytes, it skips the first 512 bytes and hashes the rest
       of the file. Otherwise it hashes the whole file.'''
    NAME = 'Custom (MD5 of headerless ROM)'

    def __init__(self: Self) -> None:
        self.__state = hashlib.md5(usedforsecurity=False)
        self.__size = 0

    def hash(self: Self, rom: BaseROM) -> str:
        if (self.__size - 512) % 8192 == 0:
            return rom.md5
        else:
            return self.__state.digest().hex()

    def update(self: Self, data: bytes) -> None:
        self.__state.update(data)


class SNESHeadered(FlatHeaderROM):
    '''Format class for SNES ROMs with SWC copier headers.'''
    META = FormatInfo(
        name='Super Nintendo Entertainment System Cartridge Dump (SWC Header)',
        id='super-nintendo-entertainment-system-swc',
        aliases=frozenset({
            'sfc-smc',
            'sfc-swc',
            'snes-smc',
            'snes-swc',
            'super-famicom-smc',
            'super-famicom-swc',
            'super-nintendo-entertainment-system-smc',
        }),
        file_extensions=frozenset({
            '.fig',
            '.sfc',
            '.smc',
            '.swc',
        }),
        bin_valid=False,
        platform='Super Nintendo Entertainment System / Super Famicom',
        minimum_size=0x81ff,
        headers=(
            SWCHeader,
            SNESCartHeader,
        ),
        ra_hash=SNESRAHash,
        lr_crc=LibretroCRC,
    )


class SNESRaw(FlatHeaderROM):
    '''Format class for raw SNES ROMs.'''
    META = FormatInfo(
        name='Super Nintendo Entertainment System Cartridge Dump (Raw)',
        id='super-nintendo-entertainment-system-raw',
        aliases=frozenset({
            'sfc-raw',
            'snes-raw',
            'super-famicom-raw',
        }),
        file_extensions=frozenset({
            '.fig',
            '.sfc',
            '.smc',
            '.swc',
        }),
        bin_valid=False,
        platform='Super Nintendo Entertainment System / Super Famicom',
        minimum_size=0x7fff,
        headers=(
            SNESCartHeader,
        ),
        ra_hash=SNESRAHash,
        lr_crc=LibretroCRC,
        converter=FormatConverter({
            'super-nintendo-entertainment-system-swc': convert_strip_header(SWCHeader),
        }),
    )


SNES: Final = CompoundROMFormat(
    name='Super Nintendo Entertainment System Cartridge Dump',
    id='super-nintendo-entertainment-system',
    aliases=frozenset({
        'sfc',
        'snes',
        'super-famicom',
    }),
    platform='Super Nintendo Entertainment System / Super Famicom',
    formats=(
        SNESHeadered,
        SNESRaw,
    ),
)
