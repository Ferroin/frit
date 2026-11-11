# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Nintendo Entertainment System ROMs.

   There are currently five extant formats for NES ROMs:

   - iNES: The de-facto standard format. Consists of a 16-byte emulator
     header, followed by the PRG ROM data, CHR ROM data, and then any
     ancillary ROM data.
   - NES 2.0: An extension of the iNES format. Structure is the same,
     but it uses most of the reserved bits in the iNES header for
     additional fields.
   - TNES: A custom format developed by Nintendo and used in their newer
     virtual console platforms. Overall structure is the same as for
     iNES, but the header has a different internal structure. Can also
     encapsulate FDS QD images.
   - UNIF: The Universal NES Image Format. This is a tagged block format
     (conceptually similar to TIFF or PNG) that was developed to address
     the shortcomings of the iNES format, but introduced a bunch of
     issues of its own.
   - Headerless: Same format as iNES, but without the 16-byte header. This
     format is generally avoided as the raw ROM data does not include
     enough data on its own to properly emulate games unless the emulator
     matches the ROM data against a known configuration.

   frit currently supports iNES, NES 2.0, and headerless ROMs. There are
   plans to eventually support TNES and UNIF, but they are low priority
   at the moment.

   A majority of dumps in the wild are in iNES or NES 2.0 format, with
   a small handful only available in UNIF format.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'enum',
    'frit.core.formats._helpers.mos6502',
    'frit.core.rom.base',
    'frit.core.rom.convert',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'frit.core.rom.header.core',
    'frit.core.rom.header.data',
    'frit.core.rom.header.fields',
    'frit.core.types.format',
    'frit.core.types.frozen',
    'frit.core.util',
    'logging',
    're',
    'typing',
)

import logging
import re

from enum import Flag, FlagBoundary, StrEnum, auto
from typing import TYPE_CHECKING, Final, cast

from .._helpers.mos6502 import ABS_STORE, ENTRY_OPCODES, has_matches
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMPart
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM, HeaderROM, convert_strip_header
from ...rom.hash import LibRetroCRC, RAHeaderlessMD5
from ...rom.header.core import BaseHeader, FixedHeader, VariableHeader
from ...rom.header.data import (HeaderDataMeta, HeaderDataValue, ValidationStatus, parse_bool,
                                parse_direct, validate_not_unknown, validate_via_header_regex)
from ...rom.header.fields import CompoundFieldMeta, CompoundFieldType, FieldType, HeaderFieldMeta
from ...types.format import FormatMatch
from ...types.frozen import frozendict
from ...util import file_size

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from ...file import FileObjectInfo
    from ...types.file import ROBinary

_LOGGER: Final = logging.getLogger(__name__)

INES_HEADER_REGEX: Final = re.compile(rb'''
NES\x1a # Header magic number
.{12}   # Header fields
''', re.VERBOSE | re.DOTALL)

# Sizes of the units that PRG ROM and CHR ROM are dumped in.
_PRG_UNIT: Final = 16 * 1024
_CHR_UNIT: Final = 8 * 1024

# Size of the part of the address space that cartridge PRG ROM is mapped
# to, which ends at $FFFF.
_PRG_WINDOW: Final = 32 * 1024

# Opcodes plausible as the first instruction at the reset vector. Beyond
# the common ones, many programs start with LDA from PPUSTATUS, or with
# INC of a ROM address to reset an MMC1 mapper.
_NES_ENTRY_OPCODES: Final = ENTRY_OPCODES | {0xad, 0xee}

# Reads of the PPUSTATUS ($2002) register with BIT, LDY, LDA, and LDX,
# which programs use to wait for the PPU to warm up and for vertical
# blanking.
_PPU_STATUS_READ: Final = re.compile(rb'[\x2c\xac\xad\xae]\x02\x20')

# Stores to the PPUCTRL ($2000), PPUMASK ($2001), PPUSCROLL ($2005),
# PPUADDR ($2006), and PPUDATA ($2007) registers, which every program
# uses to set up the display.
_PPU_STORE: Final = re.compile(ABS_STORE + rb'[\x00\x01\x05\x06\x07]\x20')

# Minimum number of PPU register stores needed for a match.
_MIN_PPU_STORES: Final = 2


def _looks_like_nes(data: bytes) -> bool:
    '''Heuristically check whether data looks like an NES ROM without a header.

       The data is expected to consist of the PRG ROM followed by any
       CHR ROM, but nothing in it records where the PRG ROM ends. Each
       power of two multiple of 16 KiB that leaves a whole number of
       8 KiB CHR ROM units is therefore tried as the PRG ROM size.

       A size is accepted if the reset vector at $FFFC of a PRG ROM of
       that size points into the last 32 KiB of it and at a plausible
       first instruction, and if the PRG ROM reads the PPU status
       register and stores to the other PPU registers.'''
    size = len(data)

    if size % _CHR_UNIT:
        return False

    prg_size = _PRG_UNIT

    while prg_size <= size:
        vector = int.from_bytes(data[prg_size - 4:prg_size - 2], 'little')

        if vector >= 0x1_0000 - min(prg_size, _PRG_WINDOW) and data[prg_size - (0x1_0000 - vector)] in _NES_ENTRY_OPCODES:
            prg = data[:prg_size]

            if _PPU_STATUS_READ.search(prg) and has_matches(_PPU_STORE, prg, _MIN_PPU_STORES):
                return True

        prg_size *= 2

    return False


class NESConsoleType(Flag, boundary=FlagBoundary.STRICT):
    '''Flag enumeration of NES console types.

       The system type, copy protection, and PPU are all encoded as
       separate components of the flag.

       Includes a custom __str__() implementation to produce a user-friendly representation.'''
    __slots__ = ()
    NES = auto()
    FAMICOM = NES
    PC10 = auto()
    VS_SYSTEM = auto()
    VS_UNISYSTEM = auto()
    VS_DUAL_SYSTEM = auto()
    VS_UNKNOWN = auto()
    UNKNOWN_EXTENDED = auto()
    FAMICLONE_DECIMAL = auto()
    EPSM = auto()
    VR_VT01 = auto()
    VR_VT02 = auto()
    VR_VT03 = auto()
    VR_VT09 = auto()
    VR_VT32 = auto()
    VR_VT369 = auto()
    UMC_UM6578 = auto()
    FAMINET = auto()
    UNKNOWN = auto()

    PROT_NORMAL = auto()
    PROT_BUNGELING_BAY = auto()
    PROT_RBI = auto()
    PROT_TKO = auto()
    PROT_XEVIOUS = auto()
    PROT_ICE_CLIMBER = auto()

    PPU_RP2C02 = auto()
    PPU_RP2C03 = PPU_RP2C02
    PPU_RP2C04_1 = auto()
    PPU_RP2C04_2 = auto()
    PPU_RP2C04_3 = auto()
    PPU_RP2C04_4 = auto()
    PPU_RP2C05_1 = auto()
    PPU_RP2C05_2 = auto()
    PPU_RP2C05_3 = auto()
    PPU_RP2C05_4 = auto()
    PPU_UNKNOWN = auto()

    def __str__(self: NESConsoleType) -> str:
        names = frozendict({
            NESConsoleType.NES: 'Nintendo Entertainment System / Family Computer',
            NESConsoleType.PC10: 'Nintendo PlayChoice 10',
            NESConsoleType.VS_SYSTEM: 'Nintendo Vs. System',
            NESConsoleType.VS_UNISYSTEM: 'Nintendo Vs. Unisystem',
            NESConsoleType.VS_DUAL_SYSTEM: 'Nintendo Vs. Dual System',
            NESConsoleType.VS_UNKNOWN: 'Unknown Nintendo Vs. System Variant',
            NESConsoleType.UNKNOWN_EXTENDED: 'Unknown (NES 2.0 extended console in iNES header)',
            NESConsoleType.FAMICLONE_DECIMAL: 'Famicom Clone with CPU Decimal Mode',
            NESConsoleType.EPSM: 'Nintendo Entertainment System/Family Computer with EPSM or plug-through cartridge',
            NESConsoleType.VR_VT01: 'V.R. Technology VT01 with red/cyan STN palette',
            NESConsoleType.VR_VT02: 'V.R. Technology VT02',
            NESConsoleType.VR_VT03: 'V.R. Technology VT03',
            NESConsoleType.VR_VT09: 'V.R. Technology VT09',
            NESConsoleType.VR_VT32: 'V.R. Technology VT32',
            NESConsoleType.VR_VT369: 'V.R. Technology VT369',
            NESConsoleType.UMC_UM6578: 'UMC UM6578',
            NESConsoleType.FAMINET: 'Famicom Network System',
            NESConsoleType.UNKNOWN: 'Unknown Console Type',

            NESConsoleType.PROT_NORMAL: 'normal',
            NESConsoleType.PROT_BUNGELING_BAY: 'Raid on Bungeling Bay protection',
            NESConsoleType.PROT_RBI: 'RBI Baseball protection',
            NESConsoleType.PROT_TKO: 'TKO Boxing protection',
            NESConsoleType.PROT_XEVIOUS: 'Super Xevious protection',
            NESConsoleType.PROT_ICE_CLIMBER: 'Ice Climber Japan protection',

            NESConsoleType.PPU_RP2C02: 'RP2C02/RP2C03 PPU',
            NESConsoleType.PPU_RP2C04_1: 'RP2C04-0001 PPU',
            NESConsoleType.PPU_RP2C04_2: 'RP2C04-0002 PPU',
            NESConsoleType.PPU_RP2C04_3: 'RP2C04-0003 PPU',
            NESConsoleType.PPU_RP2C04_4: 'RP2C04-0004 PPU',
            NESConsoleType.PPU_RP2C05_1: 'RP2C05-01 PPU',
            NESConsoleType.PPU_RP2C05_2: 'RP2C05-02 PPU',
            NESConsoleType.PPU_RP2C05_3: 'RP2C05-03 PPU',
            NESConsoleType.PPU_RP2C05_4: 'RP2C05-04 PPU',
            NESConsoleType.PPU_UNKNOWN: 'Unknown PPU Variant',
        })

        ALL_TYPE: Final = (
            NESConsoleType.NES |
            NESConsoleType.PC10 |
            NESConsoleType.VS_SYSTEM |
            NESConsoleType.VS_UNISYSTEM |
            NESConsoleType.VS_DUAL_SYSTEM |
            NESConsoleType.VS_UNKNOWN |
            NESConsoleType.UNKNOWN_EXTENDED |
            NESConsoleType.FAMICLONE_DECIMAL |
            NESConsoleType.EPSM |
            NESConsoleType.VR_VT01 |
            NESConsoleType.VR_VT02 |
            NESConsoleType.VR_VT03 |
            NESConsoleType.VR_VT09 |
            NESConsoleType.VR_VT32 |
            NESConsoleType.VR_VT369 |
            NESConsoleType.UMC_UM6578 |
            NESConsoleType.FAMINET
        )

        ALL_PROT: Final = (
            NESConsoleType.PROT_BUNGELING_BAY |
            NESConsoleType.PROT_RBI |
            NESConsoleType.PROT_TKO |
            NESConsoleType.PROT_XEVIOUS |
            NESConsoleType.PROT_ICE_CLIMBER |
            NESConsoleType.PROT_NORMAL
        )

        ALL_PPU: Final = (
            NESConsoleType.PPU_RP2C02 |
            NESConsoleType.PPU_RP2C04_1 |
            NESConsoleType.PPU_RP2C04_2 |
            NESConsoleType.PPU_RP2C04_3 |
            NESConsoleType.PPU_RP2C04_4 |
            NESConsoleType.PPU_RP2C05_1 |
            NESConsoleType.PPU_RP2C05_2 |
            NESConsoleType.PPU_RP2C05_3 |
            NESConsoleType.PPU_RP2C05_4 |
            NESConsoleType.PPU_UNKNOWN
        )

        if len(self) == 1:
            return names[self]

        if (
            NESConsoleType.VS_SYSTEM in self and (
                NESConsoleType.VS_UNISYSTEM in self or
                NESConsoleType.VS_DUAL_SYSTEM in self or
                NESConsoleType.VS_UNKNOWN in self
            ) and
            len(self & ALL_TYPE) == 2 and
            len(self & ALL_PROT) == 1 and
            len(self & ALL_PPU) == 1
        ):
            ret = names[self & ALL_TYPE & ~NESConsoleType.VS_SYSTEM]

            if NESConsoleType.PROT_NORMAL not in self:
                return f'{ret} ({names[self & ALL_PROT]}) with {names[self & ALL_PPU]}'
            else:
                return f'{ret} with {names[self & ALL_PPU]}'

        return Flag.__str__(self)


class NESPPUTiming(StrEnum):
    '''Enumeration of PPU timings for iNES headers.'''
    __slots__ = ()
    RP2C02 = 'RP2C02'
    RP2C07 = 'RP2C07'
    MULTI_REGION = 'Multi-Region'
    UA6538 = 'UA6538'
    UNKNOWN = 'Unknown'


def __parse_nes2_exp_size(value: int) -> int:
    '''Parse a NES 2.0 style exponential size value.'''
    mult = (value & 0x3) * 2 + 1
    exp = (value ^ 0x3) >> 2

    return int((2 ** exp) * mult)


def __compute_nes2_rom_size(value: int, msn: int, mult: int) -> int:
    '''Compute the expected ROM size value for an NES 2.0 style header.'''
    if msn != 0xf:
        val = value
        val += (msn << 8)
        return (mult * val)
    else:
        return __parse_nes2_exp_size(value)


def _parse_is_nes2(header: BaseHeader, file: ROBinary) -> bool:
    '''Check if a header appears to be in NES 2.0 format.

       This verifies that bits 2-3 of byte 7 of the header are correct
       (they should have a value of 2) and that the file size is at
       least as large as the decoded PRG ROM and CHR ROM sizes indicate
       it should be.

       This function notably cannot use other header fields, as the ones
       it would need all have values that depend on whether the header
       is in NES 2.0 format or not.'''
    if isinstance(file, ROMPart):
        actual_sz = file.size
    else:
        actual_sz = file_size(file)

    expected_sz = 16

    if header.fields.get_value(bool, 'Flags 6', '512-Byte Trainer at 0x7000'):
        expected_sz += 512

    expected_sz += __compute_nes2_rom_size(
        value=header.fields.get_value(int, 'PRG ROM Size'),
        msn=header.fields.get_value(int, 'PRG/CHR ROM Size MSB', 'PRG ROM Size MSB'),
        mult=0x4000,
    )

    expected_sz += __compute_nes2_rom_size(
        value=header.fields.get_value(int, 'CHR ROM Size'),
        msn=header.fields.get_value(int, 'PRG/CHR ROM Size MSB', 'CHR ROM Size MSB'),
        mult=0x2000,
    )

    return (header.fields.get_value(int, 'Flags 7', 'NES 2.0 Identifier') == 0x2 and actual_sz >= expected_sz)


def _parse_require_nes2[T](
    t: type[T],
    field: str,
    subfield: str | None = None,
) -> Callable[[BaseHeader, ROBinary], T | None]:
    '''Parse a given field only if the header is a NES 2.0 header.'''
    def f(header: BaseHeader, file: ROBinary) -> T | None:
        if not header['NES 2.0'].value:
            return None

        return header.fields.get_value(t, field, subfield)

    return f


def _parse_nes2_shift_count(
    field: str,
    subfield: str,
) -> Callable[[BaseHeader, ROBinary], int | None]:
    '''Parse a shift-count encoded NES 2.0 value.'''
    def f(header: BaseHeader, file: ROBinary) -> int | None:
        if not header['NES 2.0'].value:
            return None

        raw = header.fields.get_value(int, field, subfield)

        return (64 << raw) if raw else 0

    return f


def _parse_prg_rom_size(header: BaseHeader, file: ROBinary) -> int:
    '''Parse the PRG ROM size.'''
    sz = header.fields.get_value(int, 'PRG ROM Size')

    if header['NES 2.0'].value:
        return __compute_nes2_rom_size(
            value=sz,
            msn=header.fields.get_value(int, 'PRG/CHR ROM Size MSB', 'PRG ROM Size MSB'),
            mult=0x4000,
        )
    else:
        return (0x4000 * sz)


def _parse_chr_rom_size(header: BaseHeader, file: ROBinary) -> int:
    '''Parse the CHR ROM size.'''
    sz = header.fields.get_value(int, 'CHR ROM Size')

    if header['NES 2.0'].value:
        return __compute_nes2_rom_size(
            value=sz,
            msn=header.fields.get_value(int, 'PRG/CHR ROM Size MSB', 'CHR ROM Size MSB'),
            mult=0x2000,
        )
    else:
        return (0x2000 * sz)


def _parse_mapper_id(header: BaseHeader) -> int:
    '''Parse the Mapper ID.'''
    assert isinstance(header, FixedHeader)
    id_low = header.fields.get_value(int, 'Flags 6', 'Mapper ID Low Nybble')
    id_mid = header.fields.get_value(int, 'Flags 7', 'Mapper ID Mid Nybble')

    if header['NES 2.0'].value:
        return (
            id_low +
            (id_mid << 4) +
            (header.fields.get_value(int, 'Mapper/Submapper', 'Mapper ID High Nybble') << 8)
        )
    elif header.raw[0xc:0x10] == b'\0\0\0\0':
        return (
            id_low +
            (id_mid << 4)
        )
    else:
        return id_low


def _parse_console_type(header: BaseHeader) -> NESConsoleType:
    '''Parse the Console Type fields.'''
    match header.fields.get_value(int, 'Flags 7', 'Console Type'):
        case 0x0:
            return NESConsoleType.NES
        case 0x2:
            return NESConsoleType.PC10
        case 0x1:
            if not header['NES 2.0'].value:
                return NESConsoleType.VS_SYSTEM

            ect = header.fields.get_value(int, 'Extended Console Type')
            ppu_id = ect & 0xf
            hw_id = ect >> 4

            ret = NESConsoleType.VS_SYSTEM

            match hw_id:
                case 0x0:
                    ret |= NESConsoleType.VS_UNISYSTEM | NESConsoleType.PROT_NORMAL
                case 0x1:
                    ret |= NESConsoleType.VS_UNISYSTEM | NESConsoleType.PROT_RBI
                case 0x2:
                    ret |= NESConsoleType.VS_UNISYSTEM | NESConsoleType.PROT_TKO
                case 0x3:
                    ret |= NESConsoleType.VS_UNISYSTEM | NESConsoleType.PROT_XEVIOUS
                case 0x4:
                    ret |= NESConsoleType.VS_UNISYSTEM | NESConsoleType.PROT_ICE_CLIMBER
                case 0x5:
                    ret |= NESConsoleType.VS_DUAL_SYSTEM | NESConsoleType.PROT_NORMAL
                case 0x6:
                    ret |= NESConsoleType.VS_DUAL_SYSTEM | NESConsoleType.PROT_BUNGELING_BAY
                case _:
                    ret |= NESConsoleType.VS_UNKNOWN

            match ppu_id:
                case 0x0:
                    ret |= NESConsoleType.PPU_RP2C02
                case 0x2 | 0x3 | 0x4 | 0x5:
                    ret |= NESConsoleType[f'PPU_RP2C04_{ppu_id - 1}']
                case 0x8 | 0x9 | 0xA | 0xB:
                    ret |= NESConsoleType[f'PPU_RP2C05_{ppu_id - 7}']
                case _:
                    ret |= NESConsoleType.PPU_UNKNOWN

            return ret
        case 0x3:
            if not header['NES 2.0'].value:
                return NESConsoleType.UNKNOWN_EXTENDED

            ect = header.fields.get_value(int, 'Extended Console Type') & 0xf

            match ect:
                case 0x0:
                    return NESConsoleType.NES
                case 0x1:
                    return NESConsoleType.VS_SYSTEM
                case 0x2:
                    return NESConsoleType.PC10
                case 0x3:
                    return NESConsoleType.FAMICLONE_DECIMAL
                case 0x4:
                    return NESConsoleType.EPSM
                case 0x5:
                    return NESConsoleType.VR_VT01
                case 0x6:
                    return NESConsoleType.VR_VT02
                case 0x7:
                    return NESConsoleType.VR_VT03
                case 0x8:
                    return NESConsoleType.VR_VT09
                case 0x9:
                    return NESConsoleType.VR_VT32
                case 0xA:
                    return NESConsoleType.VR_VT369
                case 0xB:
                    return NESConsoleType.UMC_UM6578
                case 0xC:
                    return NESConsoleType.FAMINET
                case _:
                    return NESConsoleType.UNKNOWN

        case _:
            raise RuntimeError


def _parse_nes2_cpu_timing(header: BaseHeader) -> NESPPUTiming | None:
    '''Parse the NES 2.0 CPU/PPU timing mode'''
    if not header['NES 2.0'].value:
        return None

    timing = header.fields.get_value(int, 'CPU/PPU Timing')

    match timing:
        case 0x00:
            return NESPPUTiming.RP2C02
        case 0x01:
            return NESPPUTiming.RP2C07
        case 0x02:
            return NESPPUTiming.MULTI_REGION
        case 0x03:
            return NESPPUTiming.UA6538
        case _:
            return NESPPUTiming.UNKNOWN


def _parse_nes2_ded(header: BaseHeader) -> str | None:
    '''Parse the NES 2.0 Default Expansion Device'''
    if not header['NES 2.0'].value:
        return None

    ded = header.fields.get_value(int, 'Default Expansion Device')

    match ded:
        case 0x00:
            return 'Unspecified'
        case 0x01:
            return 'Standard NES/Famicom controllers'
        case 0x02:
            return 'NES Four Score/Satellite with two additional standard controllers'
        case 0x03:
            return 'Famicom Four Players Adapter with two additional standard controllers using the "simple" protocol'
        case 0x04:
            return 'Vs. System (1P via 0x4016)'
        case 0x05:
            return 'Vs. System (1P via 0x4017)'
        case 0x07:
            return 'Vs. Zapper'
        case 0x08:
            return 'Zapper (0x4017)'
        case 0x09:
            return 'Two Zappers'
        case 0x0A:
            return 'Bandai Hyper Shot Lightgun'
        case 0x0B:
            return 'Power Pad Side A'
        case 0x0C:
            return 'Power Pad Side B'
        case 0x0D:
            return 'Family Trainer Side A'
        case 0x0E:
            return 'Family Trainer Side B'
        case 0x0F:
            return 'Arkanoid Vaus Controller (NES)'
        case 0x10:
            return 'Arkanoid Vaus Controller (Famicom)'
        case 0x11:
            return 'Two Vaus Controllers plus Famicom Data Recorder'
        case 0x12:
            return 'Konami Hyper Shot Controller'
        case 0x13:
            return 'Coconuts Pachinko Controller'
        case 0x14:
            return 'Exciting Boxing Punching Bag (Blowup Doll)'
        case 0x15:
            return 'Jissen Mahjong Controller'
        case 0x16:
            return 'Party Tap'
        case 0x17:
            return 'Oeka Kids Tablet'
        case 0x18:
            return 'Sunsoft Barcode Battler'
        case 0x19:
            return 'Miracle Piano Keyboard'
        case 0x1A:
            return 'Pokkun Moguraa (Whack-a-Mole Mat and Mallet)'
        case 0x1B:
            return 'Top Rider (Inflatable Bicycle)'
        case 0x1C:
            return 'Double-Fisted (Requires or allows use of two controllers by one player)'
        case 0x1D:
            return 'Famicom 3D System'
        case 0x1E:
            return 'Doremikko Keyboard'
        case 0x1F:
            return 'R.O.B. Gyro Set'
        case 0x20:
            return 'Famicom Data Recorder ("silent" keyboard)'
        case 0x21:
            return 'ASCII Turbo File'
        case 0x22:
            return 'IGS Storage Battle Box'
        case 0x23:
            return 'Family BASIC Keyboard plus Famicom Data Recorder'
        case 0x24:
            return '东达 (Dōngdá) PEC Keyboard'
        case 0x25:
            return '普澤 (Pǔzé, a.k.a. Bit Corp.) Bit-79 Keyboard'
        case 0x26:
            return '小霸王 (Xiǎobàwáng, a.k.a. Subor) Keyboard'
        case 0x27:
            return '小霸王 (Xiǎobàwáng, a.k.a. Subor) Keyboard plus mouse (3x8-bit protocol)'
        case 0x28:
            return '小霸王 (Xiǎobàwáng, a.k.a. Subor) Keyboard plus mouse (24-bit protocol via 0x4016)'
        case 0x29:
            return 'SNES Mouse (0x4017.d0)'
        case 0x2A:
            return 'Multicart'
        case 0x2B:
            return 'Two SNES controllers replacing the two standard NES controllers'
        case 0x2C:
            return 'RacerMate Bicycle'
        case 0x2D:
            return 'U-Force'
        case 0x2E:
            return 'R.O.B. Stack-Up'
        case 0x2F:
            return 'City Patrolman Lightgun'
        case 0x30:
            return 'Sharp C1 Cassette Interface'
        case 0x31:
            return 'Standard Controller with swapped Left-Right/Up-Down/B-A'
        case 0x32:
            return 'Excalibur Sudoku Pad'
        case 0x33:
            return 'ABL Pinball'
        case 0x34:
            return 'Golden Nugget Casino extra buttons'
        case 0x35:
            return '科达 (Kēdá) Keyboard'
        case 0x36:
            return '小霸王 (Xiǎobàwáng, a.k.a. Subor) Keyboard plus mouse (24-bit protocol via 0x4017)'
        case 0x37:
            return 'Port test controller'
        case 0x38:
            return 'Bandai Multi Game Player Gamepad buttons'
        case 0x39:
            return 'Venom TV Dance Mat'
        case 0x3A:
            return 'LG TV Remote Control'
        case 0x3B:
            return 'Famicom Network Controller'
        case 0x3C:
            return 'King Fishing Controller'
        case 0x3D:
            return 'Croaky Karaoke Controller'
        case 0x3E:
            return '科王 (Kēwáng, a.k.a. Kingwon) Keyboard'
        case 0x3F:
            return '泽诚 (Zéchéng) Keyboard'
        case 0x40:
            return '小霸王 (Xiǎobàwáng, a.k.a. Subor) Keyboard plus PS/2 mouse and adapter via 0x4017'
        case _:
            return f'Unknown ({ded:#02X})'


def _parse_expected_rom_size(header: BaseHeader, file: ROBinary) -> str | int:
    '''Compute the expected total size of the ROM file based on the header fields.'''
    expected_sz = 16
    expected_sz += 512 if header.fields.get_value(bool, 'Flags 6', '512-Byte Trainer at 0x7000') else 0
    expected_sz += cast(int, header['PRG ROM Size'].value)
    expected_sz += cast(int, header['CHR ROM Size'].value)

    match cast(NESConsoleType, header['Console Type'].value):
        case NESConsoleType.PC10:
            expected_sz += 8256
        case NESConsoleType.VR_VT369:
            expected_sz += 4096

    match cast(int, header['Mapper ID'].value):
        case 86:
            if _parse_require_nes2(int, 'Mapper/Submapper', 'Submapper ID')(header, file) == 1:
                expected_sz += 256 * 1024
        case 355:
            expected_sz += 1024
        case 561 | 562:
            return f'At least {expected_sz}'

    return expected_sz


def _validate_nes_rom_size(value: HeaderDataValue, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Cross-check the expected total ROM file size.'''
    if isinstance(file, ROMPart):
        actual = file.size
    else:
        actual = file_size(file)

    if isinstance(value, int):
        if actual == value:
            return (True, '')
    elif isinstance(value, str):
        if actual >= int(value.split()[-1]):
            return (True, '')
    else:
        raise RuntimeError

    return (False, f'Actual size {actual}')


class iNESHeader(
    FixedHeader,
    name='iNES/NES 2.0 ROM header',
    regex=INES_HEADER_REGEX,
    offset=0x0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='iNES magic number',
            type=FieldType.FIXED_STRING,
            size=4,
        ),
        HeaderFieldMeta(
            name='PRG ROM Size',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='CHR ROM Size',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Flags 6',
            type=FieldType.COMPOUND,
            extra=(
                CompoundFieldMeta(
                    name='Mapper ID Low Nybble',
                    type=CompoundFieldType.INTEGER,
                    size=4,
                ),
                CompoundFieldMeta(
                    name='Alternative Nametable Layout',
                    type=CompoundFieldType.BOOLEAN,
                ),
                CompoundFieldMeta(
                    name='512-Byte Trainer at 0x7000',
                    type=CompoundFieldType.BOOLEAN,
                ),
                CompoundFieldMeta(
                    name='Persistent Memory',
                    type=CompoundFieldType.BOOLEAN,
                ),
                CompoundFieldMeta(
                    name='Nametable Layout',
                    type=CompoundFieldType.BOOLEAN,
                ),
            ),
        ),
        HeaderFieldMeta(
            name='Flags 7',
            type=FieldType.COMPOUND,
            extra=(
                CompoundFieldMeta(
                    name='Mapper ID Mid Nybble',
                    type=CompoundFieldType.INTEGER,
                    size=4,
                ),
                CompoundFieldMeta(
                    name='NES 2.0 Identifier',
                    type=CompoundFieldType.INTEGER,
                    size=2,
                ),
                CompoundFieldMeta(
                    name='Console Type',
                    type=CompoundFieldType.INTEGER,
                    size=2,
                ),
            ),
        ),
        HeaderFieldMeta(
            name='Mapper/Submapper',
            type=FieldType.COMPOUND,
            extra=(
                CompoundFieldMeta(
                    name='Submapper ID',
                    type=CompoundFieldType.INTEGER,
                    size=4,
                ),
                CompoundFieldMeta(
                    name='Mapper ID High Nybble',
                    type=CompoundFieldType.INTEGER,
                    size=4,
                ),
            ),
        ),
        HeaderFieldMeta(
            name='PRG/CHR ROM Size MSB',
            type=FieldType.COMPOUND,
            extra=(
                CompoundFieldMeta(
                    name='CHR ROM Size MSB',
                    type=CompoundFieldType.INTEGER,
                    size=4,
                ),
                CompoundFieldMeta(
                    name='PRG ROM Size MSB',
                    type=CompoundFieldType.INTEGER,
                    size=4,
                ),
            ),
        ),
        HeaderFieldMeta(
            name='PRG RAM/EEPROM Size',
            type=FieldType.COMPOUND,
            extra=(
                CompoundFieldMeta(
                    name='PRG NVRAM/EEPROM Shift Count',
                    type=CompoundFieldType.INTEGER,
                    size=4,
                ),
                CompoundFieldMeta(
                    name='PRG RAM Shift Count',
                    type=CompoundFieldType.INTEGER,
                    size=4,
                ),
            ),
        ),
        HeaderFieldMeta(
            name='CHR RAM Size',
            type=FieldType.COMPOUND,
            extra=(
                CompoundFieldMeta(
                    name='CHR NVRAM Shift Count',
                    type=CompoundFieldType.INTEGER,
                    size=4,
                ),
                CompoundFieldMeta(
                    name='CHR RAM Shift Count',
                    type=CompoundFieldType.INTEGER,
                    size=4,
                ),
            ),
        ),
        HeaderFieldMeta(
            name='CPU/PPU Timing',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Extended Console Type',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Miscellaneous ROMs',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Default Expansion Device',
            type=FieldType.INTEGER,
            size=1,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='iNES magic number',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='NES 2.0',
            parser=_parse_is_nes2,
        ),
        HeaderDataMeta(
            name='PRG ROM Size',
            parser=_parse_prg_rom_size,
        ),
        HeaderDataMeta(
            name='CHR ROM Size',
            parser=_parse_chr_rom_size,
        ),
        HeaderDataMeta(
            name='Nametable Layout',
            parser=parse_bool(('Mirrored Vertically', 'Mirrored Horizontally'), 'Flags 6', 'Nametable Layout'),
        ),
        HeaderDataMeta(
            name='512-Byte Trainer at 0x7000',
            parser=parse_direct(bool, 'Flags 6', '512-Byte Trainer at 0x7000'),
        ),
        HeaderDataMeta(
            name='Alternative Nametable Layout',
            parser=parse_direct(bool, 'Flags 6', 'Alternative Nametable Layout'),
        ),
        HeaderDataMeta(
            name='Mapper ID',
            parser=_parse_mapper_id,
        ),
        HeaderDataMeta(
            name='Console Type',
            parser=_parse_console_type,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='NES 2.0 Identifier',
            parser=parse_direct(int, 'Flags 7', 'NES 2.0 Identifier'),
        ),
        HeaderDataMeta(
            name='Submapper ID',
            parser=_parse_require_nes2(int, 'Mapper/Submapper', 'Submapper ID'),
        ),
        HeaderDataMeta(
            name='PRG RAM Size',
            parser=_parse_nes2_shift_count('PRG RAM/EEPROM Size', 'PRG RAM Shift Count'),
        ),
        HeaderDataMeta(
            name='PRG NVRAM/EEPROM Size',
            parser=_parse_nes2_shift_count('PRG RAM/EEPROM Size', 'PRG NVRAM/EEPROM Shift Count'),
        ),
        HeaderDataMeta(
            name='CHR RAM Size',
            parser=_parse_nes2_shift_count('CHR RAM Size', 'CHR RAM Shift Count'),
        ),
        HeaderDataMeta(
            name='CHR NVRAM Size',
            parser=_parse_nes2_shift_count('CHR RAM Size', 'CHR NVRAM Shift Count'),
        ),
        HeaderDataMeta(
            name='CPU/PPU Timing',
            parser=_parse_nes2_cpu_timing,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='Miscellaneous ROMs',
            parser=_parse_require_nes2(int, 'Miscellaneous ROMs', None),
        ),
        HeaderDataMeta(
            name='Default Expansion Device',
            parser=_parse_nes2_ded,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='Expected ROM Size',
            parser=_parse_expected_rom_size,
            validator=_validate_nes_rom_size,
            size_check=True,
        ),
    ),
):
    '''Class for iNES and NES 2.0 emulator headers.

       These are the de-facto standard for NES ROMs, and most emulators
       functionally require this header to be present.

       The header block is 0x10 bytes long and is located at offset 0x0
       within the file.

       This header consists of:

       - The exact 4 bytes 0x4E 0x45 0x53 0x1A.
       - 1 byte indicating the size of the PRG ROM in 16 kiB units.
       - 1 byte indicating the size of the CHR ROM in 8 kiB units (0
         means that RAM is used instead of ROM)
       - 1 byte for ‘Flags 6’:
         - Bit 0 indicates the nametable mirroring style (0 for horizontal,
           1 for vertical)
         - Bit 1 indicates that the cartridge contains persistent memory
           (usually battery-backed PRG RAM)
         - Bit 2 indicates the presence of a 512 byte trainer (stored
           in the file between the header and the ROM data)
         - Bit 3 indicates a mapper-specific alternative nametable layout
         - Bits 4-7 are the low nybble of the mapper ID number.
       - 1 byte for ‘Flags 7’:
         - Bits 0-1 are console type flags:
           - 0x0 means a regular NES console
           - 0x1 means a VS Unisystem arcade system
           - 0x2 means a PlayChoice-10 arcade system
           - 0x3 means to use bits 0-3 of byte 13 for the console type
         - Bits 2-3 are used to flag the ROM header as NES 2.0 instead of iNES
         - Bits 4-7 are the high nybble of the mapper ID number.
       - 8 bytes that are format-specific:
         - For iNES headers:
           - 1 byte for total PRG RAM size.
           - 1 byte to flag NTSC versus PAL dumps.
           - 1 byte unofficially used for a few additional flags.
           - 5 bytes of padding
         - For NES 2.0 headers:
           - 1 byte for further mapper identification:
             - Bits 0-3 are a further higher four bits of the mapper
               ID number.
             - Bits 4-7 indicate mapper variants within the specified
               mapper ID number.
           - 1 byte for extended bits for PRG and CHR ROM sizes.
           - 1 byte for shift-counted PRG RAM and PRG EEPROM sizes.
           - 1 byte for shift-counted CHR RAM and CHR NVRAM sizes.
           - 1 byte for CPU timing info.
           - 1 byte for extended console type information.
           - 1 byte to indicate the number of miscellaneous ROMs present.
           - 1 byte for indicating the default controller type the ROM expects.

       When validating the header, this class checks that:
       - The magic number at the start of the header is correct.'''
    __slots__ = ()


class iNESRAHash(
    RAHeaderlessMD5,
    header_size=iNESHeader.META.size,
    header_regex=re.compile(b'NES\x1a'),
):
    '''iNES RetroAchievements hash.

       RA looks for the exact byte string b'NES\\x1a' starting at offset
       0x00 within the file. If found it skips the first 16 bytes,
       if not it hashes the whole file.'''
    __slots__ = ()


class iNES(
    HeaderROM,
    name='Nintendo Entertainment System / Family Computer Cartridge Dump (iNES Format)',
    id='nintendo-entertainment-system-ines',
    aliases=frozenset({
        'famicom-ines',
        'ines',
        'nes-ines',
        'nintendo-family-computer-ines',
    }),
    file_extensions=frozenset({'.nes'}),
    platform='Nintendo Entertainment System / Family Computer',
    copier_header=iNESHeader,
    file_size=FileSizeConstraint(
        minimum=1024 + 16,
        maximum=(1024 * 1024) + 16,
    ),
    ra_hash=iNESRAHash,
    lr_crc=LibRetroCRC,
):
    '''Class for NES ROMs with classic iNES headers.'''
    __slots__ = ()


class NES2(
    HeaderROM,
    name='Nintendo Entertainment System / Family Computer Cartridge Dump (NES 2.0 format)',
    id='nintendo-entertainment-system-nes2.0',
    priority=90,
    aliases=frozenset({
        'famicom-nes2.0',
        'nes2.0',
        'nes-nes2.0',
        'nintendo-family-computer-nes2.0',
    }),
    file_extensions=frozenset({'.nes'}),
    platform='Nintendo Entertainment System / Family Computer',
    copier_header=iNESHeader,
    file_size=FileSizeConstraint(
        minimum=1024 + 16,
        maximum=(1024 * 1024) + 16,
    ),
    ra_hash=iNESRAHash,
    lr_crc=LibRetroCRC,
):
    '''Class for NES ROMs with NES 2.0 headers.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[HeaderROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if not headers['iNES/NES 2.0 ROM header']['NES 2.0'].value:
            return FormatMatch.BAD_STRUCTURE

        return result


class NESRaw(
    FlatROM,
    name='Nintendo Entertainment System / Family Computer Cartridge Dump (Headerless)',
    id='nintendo-entertainment-system-raw',
    aliases=frozenset({
        'famicom-raw',
        'nes-raw',
        'nintendo-family-computer-raw',
    }),
    file_extensions=frozenset({'.nes'}),
    platform='Nintendo Entertainment System / Family Computer',
    file_size=FileSizeConstraint(
        minimum=1024,
        maximum=1024 * 1024,
    ),
    ra_hash=iNESRAHash,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'nintendo-entertainment-system-ines': convert_strip_header,
        'nintendo-entertainment-system-nes2.0': convert_strip_header,
    }),
):
    '''Class for NES ROMs without headers.

       These are the PRG ROM followed by any CHR ROM, with no
       recognizable structure and no record of the size of either.

       Files with a matching extension are additionally checked
       heuristically for a PRG ROM with a size of a power of two of at
       least 16 KiB that starts properly and accesses the PPU, reporting
       FormatMatch.HEURISTIC_MATCH if the check passes.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[NESRaw], file: ROBinary, size: int) -> bool:
        return _looks_like_nes(file.read(size))


NES: Final = CompoundROMFormat(
    name='Nintendo Entertainment System Cartridge Dump',
    id='nintendo-entertainment-system',
    aliases=frozenset({
        'famicom',
        'nes',
        'nintendo-family-computer',
    }),
    platform='Nintendo Entertainment System / Family Computer',
    formats=(
        NES2,
        iNES,
        NESRaw,
    ),
)
