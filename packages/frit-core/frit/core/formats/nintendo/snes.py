# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Super Nintendo Entertainment System ROMs.'''

import re

from enum import Flag, FlagBoundary, IntEnum, StrEnum, auto
from typing import TYPE_CHECKING
lazy import hashlib
lazy import os
lazy import struct

lazy from contextlib import ExitStack
lazy from io import BytesIO
lazy from pathlib import Path

from .._helpers.sound import PSFHeader, SoundHeader, SoundRip
from .._platform import Platform
from ...rom.base import ROM, CompoundROMFormat, FileSizeConstraint, ROMMedia, ROMView, ROMViewRole
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM, HeaderROM, convert_strip_header
from ...rom.hash import FullHash, LibRetroCRC, RANotSupported
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import (
    HeaderDataMeta,
    ValidationStatus,
    parse_ascii,
    parse_bool,
    parse_direct,
    validate_magic_number,
    validate_not_unknown,
    validate_via_header_regex,
)
from ...rom.header.fields import CompoundFieldMeta, CompoundFieldType, FieldType, HeaderFieldMeta
from ...types.format import PRIORITY_DIRECTORY
lazy from .._helpers.sound import sound_text
lazy from ...dat.formats.ares_bml import _blocks
lazy from ...file import open_file
lazy from ...file.node import Archive, DirectoryBase, FileBase, get_node
lazy from ...rom.base import ROMFile
lazy from ...rom.header.exceptions import BadHeader
lazy from ...types.format import FormatMatch, InvalidFormat
lazy from ...util import file_size, is_power_of_two, preserve_stream_position

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping
    from typing import Any, Final, Self

    from ...file import FileObjectInfo
    from ...rom.header.core import VariableHeader
    from ...types.file import ROBinary
    from ...types.info import InfoDict

SWC_HEADER_REGEX: Final = re.compile(rb'''
..         # ROM size in 8k increments
.          # Emulation mode
\0{5}      # Reserved
\xAA\xBB   # Magic number
[\x04\x05] # SNES image marker
\0{501}    # Padding
''', re.VERBOSE | re.DOTALL)

SNES_CART_HEADER_REGEX: Final = re.compile(rb'''
.{16}                          # Extended header data
[ -~]{20}[ -~\0]               # Cartridge title
[\x20-\x7e]                    # ROM speed and memory map mode, or the last character of a 22 character title
.                              # Chipset
[\x01-\x0e]                    # ROM size
.{8}                           # Assorted header fields
.{32}                          # Interrupt table
''', re.VERBOSE | re.DOTALL)


def _shiftkilo(v: int) -> int:
    '''Interpret a shift counted number of kilobytes.

       This is used for size fields in the SNES cartridge header.'''
    return (1 << v) * 1024


def _rom_mirror_layout(size: int) -> tuple[int, int]:
    '''Describe the ROM mirroring used for SNES checksum calculation.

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
       be applied.

       Returns the size of the first region and the number of times the
       second region (the rest of the data) is repeated. Padding consists
       of null bytes, so it does not need to be described.'''
    if size == 0 or is_power_of_two(size):
        return (size, 0)

    region1_sz = 1 << (size.bit_length() - 1)
    region2_total = 1 << (size - region1_sz - 1).bit_length()

    return (region1_sz, region1_sz // region2_total)


def _mirrored_sum(data: memoryview) -> int:
    '''Sum the bytes of ROM data after mirroring, as described for _rom_mirror_layout().'''
    region1_sz, repeats = _rom_mirror_layout(len(data))
    return sum(data[:region1_sz]) + repeats * sum(data[region1_sz:])


def _parse_swc_sram_size(header: BaseHeader) -> int:
    '''Parse the SRAM size field of a SWC copier header.'''
    match header.fields.get_value(int, 'SWC Emulation Mode', 'Emulated SRAM Size'):
        case 0x0:
            return 32 * 1024
        case 0x1:
            return 8 * 1024
        case 0x2:
            return 2 * 1024
        case 0x3:
            return 0
        case _:
            raise RuntimeError


class SWCHeader(
    FixedHeader,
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
            name='SWC Emulation Mode',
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
            size=5,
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
            size=501,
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
):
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
       - 5 null bytes
       - The exact bytes 0xAA 0xBB (serving as a format identifier)
       - 1 byte flagging the file type (a similar header format was used
         in other copiers from the same company, this distinguishes what
         the file contents are).
       - 501 null bytes

       When validating the header, this class checks that:
       - The parts that are supposed to be null bytes are indeed null bytes.
       - The magic numbers are correct.

       The ROM size the header reports is parsed but not checked.'''
    __slots__ = ()


class SNESHeaderOffset(IntEnum):
    '''Enumeration of valid SNES ROM header offsets.

       These must be defined in descending order.'''
    __slots__ = ()
    ExHiROM_SWC = 0x4101b0
    ExHiROM = 0x40ffb0
    HiROM_SWC = 0x0101b0
    HiROM = 0x00ffb0
    LoROM_SWC = 0x0081b0
    LoROM = 0x007fb0


class SNESMapMode(StrEnum):
    '''Enumerable of mapping modes for SNES ROMs.'''
    __slots__ = ()
    LoROM = 'LoROM'
    HiROM = 'HiROM'
    SDD1 = 'LoROM + S-DD1'
    SA1 = 'SA-1'
    ExHiROM = 'ExHiROM'
    SPC7110 = 'HiROM + SPC7110'
    UNKNOWN = 'Unknown'


class SNESChipset(Flag, boundary=FlagBoundary.STRICT):
    '''Flag enumerable representing cartridge chipset.

       Includes a custom __str__() implementation for user-friendly representations.'''
    __slots__ = ()
    ROM = auto()
    RAM = auto()
    BATTERY = auto()
    DSP = auto()
    SUPERFX = auto()
    OBC1 = auto()
    SA1 = auto()
    SDD1 = auto()
    SRTC = auto()
    OTHER = auto()
    SPC7110 = auto()
    ST010 = auto()
    ST011 = ST010
    ST018 = auto()
    CX4 = auto()
    UNKNOWN = auto()
    UNKNOWN_COPROCESSOR = auto()
    RTC4513 = auto()

    def __str__(self: SNESChipset) -> str:
        if self is SNESChipset.ROM:
            return 'ROM Only'

        if SNESChipset.UNKNOWN in self:
            return 'Unknown'

        names = frozendict({
            SNESChipset.ROM: 'ROM',
            SNESChipset.RAM: 'RAM',
            SNESChipset.BATTERY: 'Battery',
            SNESChipset.DSP: 'DSP',
            SNESChipset.SUPERFX: 'SuperFX',
            SNESChipset.OBC1: 'OBC1',
            SNESChipset.SA1: 'SA-1',
            SNESChipset.SDD1: 'SDD-1',
            SNESChipset.SRTC: 'S-RTC',
            SNESChipset.OTHER: 'Other Coprocessor',
            SNESChipset.SPC7110: 'SPC7110',
            SNESChipset.ST010: 'ST010/ST011',
            SNESChipset.ST018: 'ST018',
            SNESChipset.CX4: 'CX4',
            SNESChipset.UNKNOWN_COPROCESSOR: 'Unknown Coprocessor',
            SNESChipset.RTC4513: 'RTC-4513',
        })

        return ' + '.join([names[x] for x in self])


class SNESRegion(StrEnum):
    '''Enumeration of SNES ROM regions.'''
    __slots__ = ()
    AUSTRALIA = 'Australia'
    BRAZIL = 'Brazil'
    CANADA = 'Canada'
    CHINESE = 'Chinese'
    COMMON = 'Common'
    DUTCH = 'Dutch'
    EUROPE = 'All of Europe'
    FRENCH = 'Europe (French only)'
    GERMAN = 'German'
    ITALIAN = 'Italian'
    JAPAN = 'Japan'
    KOREAN = 'Korean'
    NORTH_AMERICA = 'North America (USA and Canada)'
    OTHERX = 'Other Variation (X)'
    OTHERY = 'Other Variation (Y)'
    OTHERZ = 'Other Variation (Z)'
    SCANDINAVIA = 'Scandinavia'
    SPANISH = 'Spanish'
    UNKNOWN = 'Unknown'


def _parse_snes_map_mode(header: BaseHeader) -> SNESMapMode:
    '''Parse the map mode from an SNES header.

       Documented map mode values have the upper three bits set to 001.
       Some cartridges have a 22 character title, which overwrites the
       map mode byte with the last character of the title. Any other
       printable ASCII value is therefore treated as indicating LoROM,
       which only validates if the header is in the LoROM location.'''
    fixed = header.fields.get_value(int, 'ROM Speed & Map Mode', 'Fixed Value')
    speed = header.fields.get_value(bool, 'ROM Speed & Map Mode', 'ROM Speed')
    mode = header.fields.get_value(int, 'ROM Speed & Map Mode', 'Map Mode')

    if fixed == 0x1:
        match mode:
            case 0x0:
                return SNESMapMode.LoROM
            case 0x1:
                return SNESMapMode.HiROM
            case 0x2:
                return SNESMapMode.SDD1
            case 0x3:
                return SNESMapMode.SA1
            case 0x5:
                return SNESMapMode.ExHiROM
            case 0xa:
                return SNESMapMode.SPC7110

    raw = (fixed << 5) | (int(speed) << 4) | mode

    return SNESMapMode.LoROM if raw in range(0x20, 0x7f) else SNESMapMode.UNKNOWN


def _validate_snes_map_mode(value: str, header: BaseHeader, _file: ROBinary) -> ValidationStatus:
    '''Validate the memory map mode in a SNES/SFC header.'''
    assert isinstance(header, FixedHeader)

    match value:
        case SNESMapMode.LoROM | SNESMapMode.SDD1 | SNESMapMode.SA1:
            if header.offset in {
                SNESHeaderOffset.LoROM,
                SNESHeaderOffset.LoROM_SWC,
            }:
                return (True, '')
        case SNESMapMode.HiROM | SNESMapMode.SPC7110:
            if header.offset in {
                SNESHeaderOffset.HiROM,
                SNESHeaderOffset.HiROM_SWC,
            }:
                return (True, '')
        case SNESMapMode.ExHiROM:
            if header.offset in {
                SNESHeaderOffset.ExHiROM,
                SNESHeaderOffset.ExHiROM_SWC,
            }:
                return (True, '')
        case _:
            return (False, 'Unknown map mode')

    return (False, 'Header is not located at the correct location for the indicated map mode')


def _parse_snes_chipset(header: BaseHeader) -> SNESChipset:
    '''Parse the chipset information from a SNES/SFC header.'''
    chipset = header.fields.get_value(int, 'Chipset')

    match chipset:
        case 0x00:
            return SNESChipset.ROM
        case 0x01:
            return SNESChipset.ROM | SNESChipset.RAM
        case 0x02:
            return SNESChipset.ROM | SNESChipset.RAM | SNESChipset.BATTERY

    ret = SNESChipset.ROM

    match chipset & 0x0f:
        case 0x2:
            # Same as 0x5, used only by the F1 Grand Prix Sample (J) prototype.
            ret = ret | SNESChipset.RAM | SNESChipset.BATTERY
        case 0x3:
            pass
        case 0x4:
            ret = ret | SNESChipset.RAM
        case 0x5:
            ret = ret | SNESChipset.RAM | SNESChipset.BATTERY
        case 0x6:
            ret = ret | SNESChipset.BATTERY
        case 0x9:
            ret = ret | SNESChipset.RAM | SNESChipset.BATTERY | SNESChipset.RTC4513
        case 0xa:
            # Used only by Stunt Race FX, with a GSU-1 that may run in a faster mode.
            ret = ret | SNESChipset.RAM | SNESChipset.BATTERY
        case _:
            return SNESChipset.UNKNOWN

    match chipset >> 4:
        case 0x0:
            ret |= SNESChipset.DSP
        case 0x1:
            ret |= SNESChipset.SUPERFX
        case 0x2:
            ret |= SNESChipset.OBC1
        case 0x3:
            ret |= SNESChipset.SA1
        case 0x4:
            ret |= SNESChipset.SDD1
        case 0x5:
            ret |= SNESChipset.SRTC
        case 0xe:
            ret |= SNESChipset.OTHER
        case 0xf:
            subtype = header.fields.get_value(int, 'Chipset Subtype')

            match subtype:
                case 0x00:
                    ret |= SNESChipset.SPC7110
                case 0x01:
                    ret |= SNESChipset.ST010
                case 0x02:
                    ret |= SNESChipset.ST018
                case 0x10:
                    ret |= SNESChipset.CX4
                case _:
                    ret |= SNESChipset.UNKNOWN_COPROCESSOR
        case _:
            return SNESChipset.UNKNOWN

    return ret


def _validate_snes_rom_size(value: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the ROM size in an SNES header.'''
    if value > 16777216:
        return (False, 'ROM size is impossible')

    sz = file_size(file)

    if isinstance(header, FixedHeader) and header.offset in {
        SNESHeaderOffset.LoROM_SWC,
        SNESHeaderOffset.HiROM_SWC,
        SNESHeaderOffset.ExHiROM_SWC,
    }:
        sz -= 0x200

    if sz in range(value >> 1, value + 512):
        return (True, '')

    return (False, f'ROM size is outside of expected range (actual: {sz}, expected is between {value >> 1} and {value} inclusive)')


def _parse_snes_destination_code(header: BaseHeader) -> SNESRegion:
    '''Parse the destination code from an SNES header.'''
    dc = header.fields.get_value(int, 'Destination Code')

    match dc:
        case 0x00:
            return SNESRegion.JAPAN
        case 0x01:
            return SNESRegion.NORTH_AMERICA
        case 0x02:
            return SNESRegion.EUROPE
        case 0x03:
            return SNESRegion.SCANDINAVIA
        case 0x06:
            return SNESRegion.FRENCH
        case 0x07:
            return SNESRegion.DUTCH
        case 0x08:
            return SNESRegion.SPANISH
        case 0x09:
            return SNESRegion.GERMAN
        case 0x0a:
            return SNESRegion.ITALIAN
        case 0x0b:
            return SNESRegion.CHINESE
        case 0x0d:
            return SNESRegion.KOREAN
        case 0x0e:
            return SNESRegion.COMMON
        case 0x0f:
            return SNESRegion.CANADA
        case 0x10:
            return SNESRegion.BRAZIL
        case 0x11:
            return SNESRegion.AUSTRALIA
        case 0x12:
            return SNESRegion.OTHERX
        case 0x13:
            return SNESRegion.OTHERY
        case 0x14:
            return SNESRegion.OTHERZ
        case _:
            return SNESRegion.UNKNOWN


def _parse_snes_developer_id(header: BaseHeader) -> int | str:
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


def _validate_snes_checksum_complement(value: int, header: BaseHeader, _file: ROBinary) -> ValidationStatus:
    '''Validate the checksum complement in an SNES header.'''
    csum = header.fields.get_value(int, 'ROM Checksum')

    if (csum + value) & 0xffff == 0xffff:
        return (True, '')

    return (False, 'Checksum complement and checksum do not sum to 65535')


def snes_checksum(data: bytes, header_offset: int) -> int:
    '''Calculate the SNES checksum of the given data.

       The checksum and its complement in the header are treated as
       0xFFFF and 0x0000 respectively. Instead of copying the data to
       replace them, the sum is adjusted for the difference, once for each
       time those bytes appear in the mirrored data.'''
    view = memoryview(data)
    position = header_offset + 44

    if (len(view) - 512) % 8192 == 0:
        view = view[0x200:]
        position -= 0x200

    region1_sz, repeats = _rom_mirror_layout(len(view))
    count = 1 if position < region1_sz else repeats
    adjustment = (0xff + 0xff) - sum(view[position:position + 4])

    return (_mirrored_sum(view) + count * adjustment) & 0xffff


def _validate_snes_checksum(value: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the header checksum in a SNES header.'''
    assert isinstance(header, FixedHeader)
    cur = file.tell()
    file.seek(0, os.SEEK_SET)
    actual = snes_checksum(file.read(-1), header.offset)
    file.seek(cur, os.SEEK_SET)

    if actual == value:
        return (True, '')

    return (False, f'Invalid checksum (expected: {value:#04x}, actual: {actual:#04x})')


def _parse_snes_reset_vector(header: BaseHeader) -> int:
    '''Parse the reset vector from an SNES header.'''
    return int(struct.unpack(
        '<H',
        header.fields.get_value(bytes, 'Interrupt Vectors')[-4:-2],
    )[0])


def _validate_snes_reset_vector(value: int) -> ValidationStatus:
    '''Validate the reset vector from an SNES header.

       The CPU always starts in 6502 mode in bank 0x00, so the reset
       vector must point into the ROM area at 0x8000-0xFFFE. Some games
       place a short boot routine in the unused exception vector slots
       at the end of this area, so the full range is accepted.'''
    if value in range(0x8000, 0xffff):
        return (True, '')

    return (False, 'Reset vector is outside of the range 0x8000-0xFFFE')


def _snes_extended_header_parser[T](func: Callable[[BaseHeader], T]) -> Callable[[BaseHeader], T | None]:
    '''Decorator to wrap parsers for SNES extended header fields.'''
    def f(header: BaseHeader) -> T | None:
        if header.fields.get_value(int, 'Developer ID') != 0x33:
            return None

        return func(header)

    return f


@_snes_extended_header_parser
def _parse_snes_game_code(header: BaseHeader) -> str:
    '''Parse the game code from an SNES header.'''
    return header.fields.get_value(bytes, 'Game Code').decode('ascii')


@_snes_extended_header_parser
def _parse_snes_expansion_flash_size(header: BaseHeader) -> int:
    '''Parse the expansion flash size from an SNES header.'''
    return _shiftkilo(header.fields.get_value(int, 'Expansion Flash Size'))


@_snes_extended_header_parser
def _parse_snes_expansion_ram_size(header: BaseHeader) -> int:
    '''Parse the expansion RAM size from an SNES header.'''
    return _shiftkilo(header.fields.get_value(int, 'Expansion RAM Size'))


class SNESCartHeader(
    FixedHeader,
    name='SNES/SFC cartridge header',
    regex=SNES_CART_HEADER_REGEX,
    offset=tuple(SNESHeaderOffset),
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
            size_check=True,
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
            validator=_validate_snes_reset_vector,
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
):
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
       hardware, there are three possible locations the header may be
       found at in the actual ROM file:

       - Offset 0x007FB0 for ROMs that use the LoROM mapping, including
         LoROM with an S-DD1 or SA-1.
       - Offset 0x00FFB0 for ROMs that use the HiROM mapping, including
         HiROM with an SPC7110.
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
       - 1 byte indicating the ROM size
       - 1 byte indicating the RAM size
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
         location of the header within the file. A printable ASCII
         character that is not a documented map mode value, as left by a
         22 character title overwriting the byte, is treated as LoROM,
         and so is only accepted at the LoROM header locations.
       - The reset vector in the interrupt vectors points to a location
         within ROM data in bank 0x00 (that is, it is in the range
         0x8000-0xFFFE).
       - The file size (minus any header) is at least half of the
         specified ROM size and no more than 511 bytes larger than it.
         A ROM failing only this check is reported as a size mismatch.
       - Both the specified ROM size and specified RAM size are no
         larger than 16 MiB (this is a hard upper limit due to addressing
         constraints).

       The checksum and its complement are validated and reported as
       metadata. Failures do not prevent parsing, since ROM hacks and
       homebrew content may contain incorrect checksums.'''
    __slots__ = ()


class SNESRAHash(
    FullHash,
    name='Custom (MD5 of headerless ROM)',
):
    '''SNES RetroAchievements hash.

       RA looks at the file size to identify if there is a file header
       or not. If the size is exactly 512 bytes greater than a multiple
       of 8192 bytes, it skips the first 512 bytes and hashes the rest
       of the file. Otherwise it hashes the whole file.'''
    __slots__ = (
        '__size',
        '__state1',
        '__state2',
    )

    def __init__(self: Self) -> None:
        self.__state1 = hashlib.md5(usedforsecurity=False)
        self.__state2 = hashlib.md5(usedforsecurity=False)
        self.__size = 0

    def update(self: Self, data: bytes) -> None:
        self.__state1.update(data)

        skip = max(0, 0x200 - self.__size)
        self.__state2.update(data[skip:])

        self.__size += len(data)

    @property
    def value(self: Self) -> str:
        if (self.__size - 512) % 8192 == 0:
            return self.__state2.digest().hex()

        return self.__state1.digest().hex()


class SNESHeadered(
    HeaderROM,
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
    platform=Platform.SUPER_NINTENDO_ENTERTAINMENT_SYSTEM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        SNESCartHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=0x8200,
        maximum=(16 * 1024 * 1024) + 512,
        alignment=8192,
        alignment_offset=0x200,
    ),
    copier_header=SWCHeader,
    ra_hash=SNESRAHash,
    lr_crc=LibRetroCRC,
):
    '''Format class for SNES ROMs with SWC copier headers.'''
    __slots__ = ()


_GDSF_SIGNATURE: Final = b'GAME DOCTOR SF 3'
_GDSF_BANK: Final = 0x8000
_GDSF_ID: Final = 'super-nintendo-entertainment-system-gdsf'


class GameDoctorHeader(
    FixedHeader,
    name='Game Doctor SF copier header',
    regex=re.compile(rb'GAME DOCTOR SF 3.{496}', re.DOTALL),
    required=True,
    fields=(
        HeaderFieldMeta(name='Copier ID', type=FieldType.FIXED_STRING, size=16),
        HeaderFieldMeta(name='SRAM Size Code', type=FieldType.INTEGER, size=1),
        HeaderFieldMeta(name='DRAM Mapping', type=FieldType.FIXED_STRING, size=24),
        HeaderFieldMeta(name='HiROM SRAM Mapping', type=FieldType.FIXED_STRING, size=2),
        HeaderFieldMeta(name='Reserved', type=FieldType.FIXED_STRING, size=469),
    ),
    data=(
        HeaderDataMeta(name='Copier ID', parser=parse_ascii('Copier ID')),
        HeaderDataMeta(name='SRAM Size Code', type=int),
    ),
):
    '''Header shared by the Game Doctor SF3, SF6, and SF7.'''
    __slots__ = ()


def _gdsf_interleave_regions(size: int) -> tuple[tuple[int, int, int], ...]:
    '''Return (lower halves, upper halves, length of each half) in cartridge order.'''
    if size == 0x300000:
        return ((0x200000, 0, 0x100000), (0x180000, 0x100000, 0x80000))
    if size > 0x400000:
        extra = size - 0x400000
        return ((extra + 0x200000, extra, 0x200000), (extra // 2, 0, extra // 2))
    return ((size // 2, 0, size // 2),)


def _gdsf_payload(file: ROBinary) -> tuple[ROBinary, SNESCartHeader]:
    '''Validate and restore cartridge order for a single-file Game Doctor dump.'''
    with preserve_stream_position(file):
        size = file.seek(0, os.SEEK_END) - 0x200
        if size not in SNESRaw.META.file_size or size % 8192:
            raise BadHeader('Invalid Game Doctor SF payload size')
        file.seek(0x200)
        payload = file.read(size)

    data = BytesIO(payload)
    try:
        linear = SNESCartHeader(data)
    except BadHeader:
        linear = None

    # A linear LoROM already has its header in the upper half of bank zero.
    # Interleaved HiROM puts that same half first, so its map byte identifies it.
    if linear is not None and linear.offset == SNESHeaderOffset.LoROM:
        return data, linear

    if size % (2 * _GDSF_BANK) == 0:
        regions = _gdsf_interleave_regions(size)
        # The HiROM header must be in the first upper bank of its ROM region.
        header_bank = regions[-1][1] if size > 0x400000 else regions[0][1]
        prefix = header_bank + 0x7FB0
        if SNES_CART_HEADER_REGEX.fullmatch(payload[prefix:prefix + 80]) and payload[prefix + 37] in {
            0x21, 0x31, 0x25, 0x35, 0x2A, 0x3A,
        }:
            restored = BytesIO(b''.join(
                payload[base + offset:base + offset + _GDSF_BANK]
                for low, high, length in regions
                for offset in range(0, length, _GDSF_BANK)
                for base in (low, high)
            ))
            try:
                header = SNESCartHeader(restored)
            except BadHeader:
                pass
            else:
                if header.offset in (SNESHeaderOffset.HiROM, SNESHeaderOffset.ExHiROM):
                    return restored, header

    if linear is not None:
        return data, linear

    raise BadHeader('No SNES cartridge header in a supported Game Doctor SF bank layout')


class SNESGameDoctor(
    HeaderROM,
    name='Super Nintendo Entertainment System Cartridge Dump (Game Doctor SF Header)',
    id=_GDSF_ID,
    file_extensions=frozenset({'.gd3', '.gd7', '.mgd'}),
    platform=Platform.SUPER_NINTENDO_ENTERTAINMENT_SYSTEM,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(minimum=0x8200, maximum=0x1000200, alignment=8192, alignment_offset=0x200),
    headers=(GameDoctorHeader,),
    copier_header=GameDoctorHeader,
    ra_hash=SNESRAHash,
    lr_crc=LibRetroCRC,
):
    '''Single-file Game Doctor SF cartridge dump with a normalized data view.'''
    __slots__ = ('__cartridge',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        data, self.__cartridge = _gdsf_payload(self['patched'])
        self._parts['data'] = ROMFile(file=data, name='ROM data')

    @classmethod
    def _probe_structure(cls: type[FlatROM], file: ROBinary, size: int) -> bool:
        return file.read(len(_GDSF_SIGNATURE)) == _GDSF_SIGNATURE

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM], headers: Mapping[str, FixedHeader | VariableHeader], file: FileObjectInfo, result: FormatMatch,
    ) -> FormatMatch:
        try:
            _, header = _gdsf_payload(file.file)
        except BadHeader:
            return FormatMatch.BAD_STRUCTURE
        if header['ROM Size'].valid is False:
            return FormatMatch.SIZE_MISMATCH
        return result

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'headers': {
                GameDoctorHeader.META.name: self.copier_header.info,
                SNESCartHeader.META.name: self.__cartridge.info,
            },
        }


class SNESRaw(
    FlatROM,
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
    platform=Platform.SUPER_NINTENDO_ENTERTAINMENT_SYSTEM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        SNESCartHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=0x8000,
        maximum=16 * 1024 * 1024,
    ),
    ra_hash=SNESRAHash,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'super-nintendo-entertainment-system-swc': convert_strip_header,
        _GDSF_ID: convert_strip_header,
    }),
):
    '''Format class for raw SNES ROMs.'''
    __slots__ = ()


_MANIFEST: Final = 'manifest.bml'
_BML_LIMIT: Final = 1024 * 1024
_BML_PART: Final = re.compile(r'(?:program|data|expansion|msu1|[a-z0-9-]+\.(?:program|data))\.rom|track-[0-9]+\.pcm', re.IGNORECASE)


class SNESBML(
    ROM,
    name='Super Nintendo Entertainment System Cartridge (BML Game Folder)',
    id='super-nintendo-entertainment-system-bml',
    priority=PRIORITY_DIRECTORY,
    file_extensions=frozenset({'.bml'}),
    platform=Platform.SUPER_NINTENDO_ENTERTAINMENT_SYSTEM,
    media_types=(ROMMedia.CARTRIDGE,),
    multi_file=True,
    supports_softpatching=False,
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
):
    '''A Super Famicom game manifest and its sibling cartridge components.'''
    __slots__ = ('__game', '__manifest_path')
    whole_set = True

    @classmethod
    def _primary_member(cls: type[ROM], archive: Archive) -> str | None:
        manifests = tuple(name for name in archive.members if name.rsplit('/', 1)[-1] == _MANIFEST)
        return manifests[0] if len(manifests) == 1 else None

    @classmethod
    def _resolve_path(cls: type[ROM], path: Path, /, **kwargs: Any) -> Path:
        node = get_node(path, skip_container_formats=kwargs.get('skip_container_formats', ()))
        if isinstance(node, Archive):
            member = cls._primary_member(node)
            if member is None:
                raise InvalidFormat('Expected one manifest.bml in the archive')
            return path / member
        if isinstance(node, DirectoryBase):
            return path / _MANIFEST
        return path

    @classmethod
    def _match_format(
        cls: type[SNESBML], file: Path | FileObjectInfo, *args: Any,
        skip_container_formats: Collection[str] = (), **kwargs: Any,
    ) -> FormatMatch:
        try:
            path = cls._resolve_path(file if isinstance(file, Path) else file.path, skip_container_formats=skip_container_formats)
            if path.name != _MANIFEST:
                return FormatMatch.NO_MATCH
            _snes_bml_components(path, skip_container_formats)
        except (FileNotFoundError, InvalidFormat):
            return FormatMatch.BAD_STRUCTURE
        return FormatMatch.FULL_MATCH

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        self.__manifest_path = self._resolve_path(path, skip_container_formats=self.skip_container_formats)
        self.__game, components = _snes_bml_components(self.__manifest_path, self.skip_container_formats)
        with ExitStack() as resources:
            for node in components:
                opened = resources.enter_context(open_file(node.path, skip_container_formats=self.skip_container_formats))
                self._parts[node.file_name] = ROMFile(file=opened.file, name=node.file_name)
            resources.pop_all()

    @property
    def _hash_data(self: Self) -> None:
        return None

    @property
    def primary_path(self: Self) -> Path:
        return self.__manifest_path

    @property
    def _storage_hash_paths(self: Self) -> tuple[Path, ...]:
        return tuple(self.__manifest_path.with_name(name) for name in self)

    @property
    def secondary_paths(self: Self) -> tuple[Path, ...]:
        return tuple(path for path in self._storage_hash_paths if path != self.primary_path)

    @property
    def match_views(self: Self) -> tuple[ROMView, ...]:
        return tuple(ROMView(name=name, role=ROMViewRole.STORED, data=part, part=name) for name, part in self.items())

    @property
    def info(self: Self) -> InfoDict:
        return super().info | {
            'manifest': self.__game,
            'files': {name: part.size for name, part in self.items()},
        }


def _snes_bml_components(path: Path, skip_container_formats: Collection[str]) -> tuple[InfoDict, tuple[FileBase, ...]]:
    if path.name != _MANIFEST:
        raise InvalidFormat('A Super Famicom game folder requires manifest.bml')

    try:
        manifest = get_node(path, skip_container_formats=skip_container_formats)
        program = get_node(path.with_name('program.rom'), skip_container_formats=skip_container_formats)
    except ValueError as exc:
        raise InvalidFormat('Missing Super Famicom game folder member') from exc
    if not isinstance(manifest, FileBase) or not isinstance(program, FileBase):
        raise InvalidFormat('A Super Famicom game folder requires manifest.bml and program.rom')
    with manifest.open('r') as source:
        raw = source.read(_BML_LIMIT + 1)
    if len(raw) > _BML_LIMIT:
        raise InvalidFormat('Super Famicom manifest is too large')
    roots = tuple(_blocks(raw))
    if not roots or (
        roots[0].name == 'game' and len(roots) != 1
        or roots[0].name == 'cartridge' and tuple(node.name for node in roots[1:]) not in ((), ('information',))
        or roots[0].name not in {'game', 'cartridge'}
    ):
        raise InvalidFormat('Expected a Super Famicom cartridge manifest')
    game = roots[0]
    if game.name == 'game' and not any(child.name == 'board' for child in game.children):
        raise InvalidFormat('Super Famicom manifest lacks a cartridge board')

    with program.open('r') as source:
        try:
            SNESCartHeader(source)
        except BadHeader as exc:
            raise InvalidFormat('program.rom lacks a Super Famicom cartridge header') from exc

    siblings = tuple(
        node for node in manifest.parent.children
        if isinstance(node, FileBase) and node.file_name != program.file_name and _BML_PART.fullmatch(node.file_name)
    )
    fields = game.fields()
    if len(roots) == 2:
        fields |= roots[1].fields()
    metadata: InfoDict = {name: fields[name] for name in ('label', 'name', 'region', 'revision', 'board') if name in fields}
    return metadata, (manifest, program, *siblings)


SNES: Final = CompoundROMFormat(
    name='Super Nintendo Entertainment System Cartridge Dump',
    id='super-nintendo-entertainment-system',
    aliases=frozenset({
        'sfc',
        'snes',
        'super-famicom',
    }),
    platform=Platform.SUPER_NINTENDO_ENTERTAINMENT_SYSTEM,
    formats=(
        SNESHeadered,
        SNESGameDoctor,
        SNESRaw,
    ),
)


class SNSFHeader(PSFHeader, name='SNSF header', version=0x23):
    '''Super NES Portable Sound Format header.'''
    __slots__ = ()


class SPCHeader(SoundHeader, name='SPC header', signature=b'SNES-SPC700 Sound File Data v0.30\x1a\x1a', size=0x100):
    '''SPC700 snapshot header with optional ID666 tag.'''
    __slots__ = ()

    def _parse_metadata(self: Self, _file: ROBinary, size: int) -> InfoDict:
        if size < 0x10200 or self.raw[0x23] not in (0x1A, 0x1B):
            raise BadHeader('Invalid SPC tag marker or truncated SPC700 snapshot')

        metadata: InfoDict = {
            'version': self.raw[0x24],
            'program_counter': int.from_bytes(self.raw[0x25:0x27], 'little'),
            'register_a': self.raw[0x27],
            'register_x': self.raw[0x28],
            'register_y': self.raw[0x29],
            'processor_status': self.raw[0x2A],
            'stack_pointer': self.raw[0x2B],
        }
        if self.raw[0x23] == 0x1A:
            # These fields have the same layout in both forms of ID666.
            metadata.update({
                'title': sound_text(self.raw[0x2E:0x4E]),
                'game': sound_text(self.raw[0x4E:0x6E]),
                'dumper': sound_text(self.raw[0x6E:0x7E]),
                'comment': sound_text(self.raw[0x7E:0x9E]),
            })

        return metadata


class SNESSNSF(
    SoundRip,
    name='Super NES SNSF Sound Rip',
    id='super-nintendo-entertainment-system-snsf',
    file_extensions=frozenset({'.minisnsf', '.snsf', '.snsflib'}),
    platform=Platform.SUPER_NINTENDO_ENTERTAINMENT_SYSTEM,
    headers=(SNSFHeader,),
    file_size=FileSizeConstraint(minimum=0x10),
):
    '''Super NES SNSF Sound Rip.'''
    __slots__ = ()


class SNESSPC(
    SoundRip,
    name='Super NES SPC Sound Rip',
    id='super-nintendo-entertainment-system-spc',
    file_extensions=frozenset({'.spc'}),
    platform=Platform.SUPER_NINTENDO_ENTERTAINMENT_SYSTEM,
    headers=(SPCHeader,),
    file_size=FileSizeConstraint(minimum=0x10200),
):
    '''Super NES SPC Sound Rip.'''
    __slots__ = ()


#: The formats provided by this module.
FORMATS: Final = (
    SNES,
    SNESRaw,
    SNESSNSF,
    SNESSPC,
    SNESHeadered,
    SNESGameDoctor,
    SNESBML,
)
