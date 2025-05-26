# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Nintendo Entertainment System ROMs.'''

from __future__ import annotations

import hashlib
import logging
import math
import re
import struct

from typing import TYPE_CHECKING, Final, Self, TypeVar, cast

from ..base import BaseROM, CompoundROMFormat, CustomHash, FlatHeaderROM, FormatConverter, FormatInfo, LibretroCRC, convert_strip_header
from ..header import (FixedHeaderFieldMeta, FixedHeaderMeta, HeaderDataMeta, HeaderFieldMap, HeaderSubFieldMeta, ROMHeader, parse_bool,
                      parse_decode, parse_direct, simple_parser, simple_validator, validate_magic_number, validate_via_header_regex)
from ...util import file_size, is_power_of_two

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from ...types.file import ROBinaryFile
    from ...types.info import infoprop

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


@simple_parser
def _parse_swc_rom_size(fields: HeaderFieldMap) -> infoprop:
    '''Parse the ROM size field of a SWC copier header.'''
    assert isinstance(fields['ROM Size'], int)

    return 8192 * fields['ROM Size']


@simple_parser
def _parse_swc_sram_size(fields: HeaderFieldMap) -> int:
    '''Parse the SRAM size field of a SWC copier header.'''
    assert isinstance(fields['SWC Emulation Mode'], dict)
    assert isinstance(fields['SWC Emulation Mode']['Emulated SRAM Size'], int)

    match fields['SWC Emulation Mode']['Emulated SRAM Size']:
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
        little_endian=True,
        required=True,
        fields=(
            FixedHeaderFieldMeta(
                name='ROM Size',
                fmt='H',
            ),
            FixedHeaderFieldMeta(
                name='SWC Emualtion Mode',
                fmt='B',
                subfields=(
                    HeaderSubFieldMeta(
                        name='External Cartridge Memory Image',
                        size=1,
                    ),
                    HeaderSubFieldMeta(
                        name='Mode 2/3',
                        size=1,
                    ),
                    HeaderSubFieldMeta(
                        name='Emulated SRAM Size',
                        size=2,
                    ),
                    HeaderSubFieldMeta(
                        name='DRAM Mapping Mode',
                        size=1
                    ),
                    HeaderSubFieldMeta(
                        name='SRAM Mapping Mode',
                        size=1
                    ),
                    HeaderSubFieldMeta(
                        name='Last File of Game',
                        size=1,
                    ),
                    HeaderSubFieldMeta(
                        name='Mode 1',
                        size=1,
                    ),
                ),
            ),
            FixedHeaderFieldMeta(
                name='Padding 1',
                fmt='7s',
            ),
            FixedHeaderFieldMeta(
                name='File ID Code',
                fmt='2s',
            ),
            FixedHeaderFieldMeta(
                name='File ID Type',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='Padding 2',
                fmt='502s',
            ),
        ),
        data=(
            HeaderDataMeta(
                name='Reported ROM Size',
                parse=_parse_swc_rom_size,
            ),
            HeaderDataMeta(
                name='External Cartridge Memory Image',
                parse=parse_direct('SWC Emulation Mode', 'External Cartridge Memory Image'),
            ),
            HeaderDataMeta(
                name='Mode 2/3',
                parse=parse_bool(('Mode 2', 'Mode 3'), 'SWC Emulation Mode', 'Mode 2/3'),
            ),
            HeaderDataMeta(
                name='Emulated SRAM Size',
                parse=_parse_swc_sram_size,
            ),
            HeaderDataMeta(
                name='DRAM Mapping Mode',
                parse=parse_bool(('Mode 21', 'Mode 20'), 'SWC Emulation Mode', 'DRAM Mapping Mode'),
            ),
            HeaderDataMeta(
                name='SRAM Mapping Mode',
                parse=parse_bool(('Mode 2', 'Mode 1'), 'SWC Emulation Mode', 'SRAM Mapping Mode'),
            ),
            HeaderDataMeta(
                name='Last File of Game',
                parse=parse_direct('SWC Emulation Mode', 'Last File of Game'),
            ),
            HeaderDataMeta(
                name='Mode 1',
                parse=parse_bool(('Mode 0', 'Mode 1'), 'SWC Emulation Mode', 'Mode 1'),
            ),
            HeaderDataMeta(
                name='File ID Type',
                validate=validate_via_header_regex,
            ),
        ),
    )


@simple_parser
def _parse_snes_map_mode(fields: HeaderFieldMap) -> str:
    '''Parse the map mode from an SNES header.'''
    RSM = fields['ROM Speed & Map Mode']
    assert isinstance(RSM, dict)
    MODE = RSM['Map Mode']
    assert isinstance(MODE, int)

    match MODE:
        case 0x0:
            return 'LoROM'
        case 0x1:
            return 'HiROM'
        case 0x3:
            return 'SA-1'
        case 0x5:
            return 'ExHiROM'
        case _:
            return f'Unknown ({MODE:#X})'


def _validate_snes_map_mode(value: str, _data: bytes, offset: int, _file: ROBinaryFile) -> tuple[bool, str]:
    '''Validate the memory map mode in a SNES/SFC header.'''
    match value:
        case 'LoROM' | 'SA-1':
            if offset in {
                0x0081b0,
                0x007fb0,
            }:
                return (True, '')
        case 'HiROM':
            if offset in {
                0x0101b0,
                0x00ffb0,
            }:
                return (True, '')
        case 'ExHiROM':
            if offset in {
                0x4101b0,
                0x40ffb0,
            }:
                return (True, '')

    return (False, 'Header is not located at the correct location for the indicated map mode')


@simple_parser
def _parse_snes_chipset(fields: HeaderFieldMap) -> str:
    '''Parse the chipset information from a SNES/SFC header.'''
    assert isinstance(fields['Chipset'], int)
    assert isinstance(fields['Chipset Subtype'], int)

    match fields['Chipset']:
        case 0x00:
            return 'ROM only'
        case 0x01:
            return 'ROM + RAM'
        case 0x02:
            return 'ROM + RAM + Battery'

    match fields['Chipset'] & 0x0f:
        case 0x3:
            ret = 'ROM + '
        case 0x4:
            ret = 'ROM + RAM + '
        case 0x5:
            ret = 'ROM + RAM + Battery + '
        case 0x6:
            ret = 'ROM + Battery + '
        case _:
            return f'Unknown ({fields["Chipset"]:#02X})'

    match fields['Chipset'] >> 4:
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
            match fields['Chipset Subtype']:
                case 0x00:
                    ret += 'SPC7110'
                case 0x01:
                    ret += 'ST010/ST011'
                case 0x02:
                    ret += 'ST018'
                case 0x03:
                    ret += 'Cx4'
                case _:
                    ret += f'Unknown Custom Coprocessor ({fields["Chipset Subtype"]:#02X})'
        case _:
            return f'Unknown ({fields["Chipset"]:#02X})'

    return ret


def _validate_snes_rom_size(value: int, _data: bytes, _offset: int, file: ROBinaryFile) -> tuple[bool, str]:
    '''Validate the ROM size in an SNES header.'''
    if value > 16777216:
        return (False, 'ROM size is impossible')

    sz = file_size(file)

    if sz in range(value >> 1, value + 512):
        return (True, '')

    return (False, f'ROM size is outside of expected range (actual: {sz}, expected is between {value >> 1} and {value} inclusive)')


@simple_parser
def _parse_snes_destination_code(fields: HeaderFieldMap) -> str:
    '''Parse the destination code from an SNES header.'''
    assert isinstance(fields['Destination Code'], int)

    match fields['Destination Code']:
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
            return f'Other Variation ({fields["Destination Code"]:#02X})'
        case _:
            return f'Unknown ({fields["Destination Code"]:#02X})'


@simple_parser
def _parse_snes_developer_id(fields: HeaderFieldMap) -> int | str:
    '''Parse the developer ID from an SNES header.'''
    assert isinstance(fields['Developer ID'], int)
    assert isinstance(fields['Maker Code'], bytes)

    if fields['Developer ID'] == 0x33:
        unknown = False

        try:
            mc = fields['Maker Code'].decode('ascii')
        except UnicodeDecodeError:
            unknown = True
        else:
            if not mc.isprintable():
                unknown = True

        if unknown:
            return f'Unknown (0x{fields["Maker Code"].hex()})'

        return mc
    else:
        return fields['Developer ID']


def _validate_snes_checksum_complement(value: int, data: bytes, _offset: int, _file: ROBinaryFile) -> tuple[bool, str]:
    '''Validate the checksum complement in an SNES header.'''
    csum = struct.unpack('<H', data[46:48])[0]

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


def _validate_snes_checksum(value: int, _data: bytes, offset: int, file: ROBinaryFile) -> tuple[bool, str]:
    '''Validate the header checksum in a SNES header.'''
    actual = snes_checksum(file.read(-1), offset)

    if actual == value:
        return (True, '')

    return (False, f'Invalid checksum (expected: {value:#04x}, actual: {actual:#04x})')


@simple_parser
def _parse_snes_reset_vector(fields: HeaderFieldMap) -> int:
    '''Parse the reset vector from an SNES header.'''
    assert isinstance(fields['Interrupt Vectors'], bytes)

    return int(struct.unpack('<H', fields['Interrupt Vectors'][-4:-2])[0])


def _snes_extended_header_parser(func: Callable[[HeaderFieldMap], T]) -> Callable[[HeaderFieldMap, bytes, int, ROBinaryFile], T | None]:
    '''Decorator to wrap parsers for SNES extended header fields.'''
    def f(fields: HeaderFieldMap) -> T | None:
        assert isinstance(fields['Developer ID'], int)

        if fields['Developer ID'] != 0x33:
            return None

        return func(fields)

    return simple_parser(f)


@_snes_extended_header_parser
def _parse_snes_game_code(fields: HeaderFieldMap) -> str:
    '''Parse the game code from an SNES header.'''
    assert isinstance(fields['Game Code'], bytes)

    return fields['Game Code'].decode('ascii')


@_snes_extended_header_parser
def _parse_snes_expansion_flash_size(fields: HeaderFieldMap) -> int:
    '''Parse the expansion flash size from an SNES header.'''
    assert isinstance(fields['Expansion Flash Size'], int)

    return _shiftkilo(fields['Expansion Flash Size'])


@_snes_extended_header_parser
def _parse_snes_expansion_ram_size(fields: HeaderFieldMap) -> int:
    '''Parse the expansion RAM size from an SNES header.'''
    assert isinstance(fields['Expansion RAM Size'], int)

    return _shiftkilo(fields['Expansion RAM Size'])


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
        little_endian=True,
        required=True,
        fields=(
            FixedHeaderFieldMeta(
                name='Maker Code',
                fmt='2s',
            ),
            FixedHeaderFieldMeta(
                name='Game Code',
                fmt='4s',
            ),
            FixedHeaderFieldMeta(
                name='Reserved',
                fmt='6s',
            ),
            FixedHeaderFieldMeta(
                name='Expansion Flash Size',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='Expansion RAM Size',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='Special Version',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='Chipset Subtype',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='Cartridge Title',
                fmt='21s',
            ),
            FixedHeaderFieldMeta(
                name='ROM Speed & Map Mode',
                fmt='B',
                subfields=(
                    HeaderSubFieldMeta(
                        name='Fixed Value',
                        size=3,
                    ),
                    HeaderSubFieldMeta(
                        name='ROM Speed',
                        size=1,
                    ),
                    HeaderSubFieldMeta(
                        name='Map Mode',
                        size=4,
                    ),
                ),
            ),
            FixedHeaderFieldMeta(
                name='Chipset',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='ROM Size',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='RAM Size',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='Destination Code',
                fmt='B'
            ),
            FixedHeaderFieldMeta(
                name='Developer ID',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='ROM Version',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='ROM Checksum Complement',
                fmt='H',
            ),
            FixedHeaderFieldMeta(
                name='ROM Checksum',
                fmt='H',
            ),
            FixedHeaderFieldMeta(
                name='Interrupt Vectors',
                fmt='32s',
            ),
        ),
        data=(
            HeaderDataMeta(
                name='Cartridge Title',
                parse=parse_decode('ascii', 'Cartridge Title'),
            ),
            HeaderDataMeta(
                name='RSM Magic Number',
                parse=parse_direct('ROM Speed & Map Mode', 'Fixed Value'),
                validate=validate_magic_number(1),
            ),
            HeaderDataMeta(
                name='ROM Speed',
                parse=parse_bool(('Fast', 'Slow'), 'ROM Speed & Map Mode', 'ROM Speed'),
            ),
            HeaderDataMeta(
                name='Map Mode',
                parse=_parse_snes_map_mode,
                validate=_validate_snes_map_mode,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Chipset',
                parse=_parse_snes_chipset,
            ),
            HeaderDataMeta(
                name='ROM Size',
                parse=simple_parser(lambda x: _shiftkilo(cast(int, x['ROM Size']))),
                validate=_validate_snes_rom_size,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='RAM Size',
                parse=simple_parser(lambda x: _shiftkilo(cast(int, x['RAM Size']))),
                validate=simple_validator(lambda x: (True, '') if x <= 16777216 else (False, 'RAM Size is impossible')),
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Region',
                parse=_parse_snes_destination_code,
            ),
            HeaderDataMeta(
                name='Developer ID',
                parse=_parse_snes_developer_id,
            ),
            HeaderDataMeta(
                name='ROM Version',
            ),
            HeaderDataMeta(
                name='ROM Checksum Complement',
                validate=_validate_snes_checksum_complement,
            ),
            HeaderDataMeta(
                name='ROM Checksum',
                validate=_validate_snes_checksum,
            ),
            HeaderDataMeta(
                name='Reset Vector',
                parse=_parse_snes_reset_vector,
                validate=simple_validator(lambda x: (True, '') if x in range(0x8000, 0xFFBC) else (False, 'Reset vector points outside of ROM data')),
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Game Code',
                parse=_parse_snes_game_code,
            ),
            HeaderDataMeta(
                name='Expansion Flash Size',
                parse=_parse_snes_expansion_flash_size,
            ),
            HeaderDataMeta(
                name='Expansion RAM Size',
                parse=_parse_snes_expansion_ram_size,
            ),
            HeaderDataMeta(
                name='Special Version',
                parse=_snes_extended_header_parser(lambda x: cast(int, x['Special Version'])),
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
        preferred_file_extension='.sfc',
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
        preferred_file_extension='.sfc',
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
    preferred_file_extension='.sfc',
    platform='Super Nintendo Entertainment System / Super Famicom',
    formats=(
        SNESHeadered,
        SNESRaw,
    ),
)
