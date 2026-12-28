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

   frit currently supports iNES, NES 2.0, TNES, UNIF, and headerless ROMs.

   A majority of dumps in the wild are in iNES or NES 2.0 format, with
   a small handful only available in UNIF format.

   NES sound rips in the NSF and NSFe formats are also supported.'''

import re

from dataclasses import dataclass
from enum import Flag, FlagBoundary, StrEnum, auto
from typing import TYPE_CHECKING, Final, cast
lazy import os
lazy import zlib

lazy from dataclasses import replace

from ..platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia, ROMPart
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM, HeaderROM, convert_strip_header
from ...rom.hash import LibRetroCRC, RAHeaderlessMD5, RANotSupported
from ...rom.header.core import BaseHeader, FixedHeader, VariableHeader
from ...rom.header.data import (
    HeaderDataMeta,
    HeaderDataValue,
    ValidationStatus,
    parse_bool,
    parse_direct,
    validate_not_unknown,
    validate_via_header_regex,
)
from ...rom.header.fields import CompoundFieldMeta, CompoundFieldType, FieldType, HeaderFieldMeta
from ...rom.helpers.sound import METADATA_LIMIT, SoundHeader, SoundRip
from ...rom.heuristics.mos6502 import ABS_STORE, ENTRY_OPCODES, has_matches
from ...types.format import PRIORITY_DEFAULT, PRIORITY_HEURISTIC, PRIORITY_STEP
lazy from ...rom.header.exceptions import BadHeader
lazy from ...rom.helpers.sound import sound_text
lazy from ...types.format import FormatMatch
lazy from ...util import copy_file_data, file_size, new_output

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path
    from typing import Self

    from ...file import FileObjectInfo
    from ...rom.base import ROM, CanonicalData
    from ...types.file import ROBinary
    from ...types.info import InfoDict

INES_HEADER_REGEX: Final = re.compile(rb'''
NES\x1a # Header magic number
.{12}   # Header fields
''', re.VERBOSE | re.DOTALL)

UNIF_HEADER_REGEX: Final = re.compile(rb'''
UNIF   # Header magic number
.{28}  # Header fields (4-byte version and 24 zero bytes)
''', re.VERBOSE | re.DOTALL)

TNES_HEADER_REGEX: Final = re.compile(rb'''
TNES  # Header magic number
.{12} # Header fields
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


class TNESMirroring(StrEnum):
    '''Enumeration of nametable mirroring types in TNES format.'''
    __slots__ = ()
    MAPPER_CONTROLLED = 'Mapper Controlled'
    HORIZONTAL = 'Horizontal'
    VERTICAL = 'Vertical'
    UNKNOWN = 'Unknown'


class UNIFMirroring(StrEnum):
    '''Enumeration of nametable mirroring types in UNIF format.'''
    __slots__ = ()
    HORIZONTAL = 'Horizontal'
    VERTICAL = 'Vertical'
    ONE_SCREEN_LOWER = 'One-Screen (Lower Bank)'
    ONE_SCREEN_UPPER = 'One-Screen (Upper Bank)'
    FOUR_SCREEN = 'Four-Screen'
    MAPPER_CONTROLLED = 'Mapper Controlled'
    UNKNOWN = 'Unknown'


class UNIFTVStandard(StrEnum):
    '''Enumeration of TV compatibility modes in UNIF format.'''
    __slots__ = ()
    NTSC = 'NTSC'
    PAL = 'PAL'
    DUAL = 'NTSC/PAL'
    UNKNOWN = 'Unknown'


class UNIFControllers(Flag, boundary=FlagBoundary.STRICT):
    '''Flag enumeration of compatible controller types in UNIF format.'''
    __slots__ = ()
    STANDARD = auto()
    ZAPPER = auto()
    ROB = auto()
    ARKANOID = auto()
    POWER_PAD = auto()
    FOUR_SCORE = auto()

    def __str__(self: Self) -> str:
        names: Final[Mapping[UNIFControllers, str]] = frozendict({
            UNIFControllers.STANDARD: 'Standard Controller',
            UNIFControllers.ZAPPER: 'NES Zapper',
            UNIFControllers.ROB: 'R.O.B.',
            UNIFControllers.ARKANOID: 'Arkanoid Controller',
            UNIFControllers.POWER_PAD: 'Power Pad',
            UNIFControllers.FOUR_SCORE: 'Four Score',
        })
        return ', '.join(names[flag] for flag in UNIFControllers if flag in self)


def __parse_nes2_exp_size(value: int) -> int:
    '''Parse a NES 2.0 style exponential size value.'''
    mult = (value & 0x3) * 2 + 1
    exp = value >> 2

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

            extended_console_type = header.fields.get_value(int, 'Extended Console Type')
            ppu_id = extended_console_type & 0xf
            hw_id = extended_console_type >> 4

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

            extended_console_type = header.fields.get_value(int, 'Extended Console Type') & 0xf

            match extended_console_type:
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


def _parse_nes2_expansion_device(header: BaseHeader) -> str | None:
    '''Parse the NES 2.0 Default Expansion Device'''
    if not header['NES 2.0'].value:
        return None

    expansion_device = header.fields.get_value(int, 'Default Expansion Device')

    match expansion_device:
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
            return f'Unknown ({expansion_device:#02X})'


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


def _parse_tnes_mapper_name(header: BaseHeader) -> str:
    '''Map TNES mapper code to board/hardware name.'''
    code = cast(FixedHeader, header).fields.get_value(int, 'Mapper ID')
    match code:
        case 0:
            return 'NROM'
        case 1:
            return 'SxROM (MMC1)'
        case 2:
            return 'PNROM (MMC2)'
        case 3:
            return 'TxROM (MMC3)'
        case 4:
            return 'FxROM (MMC4)'
        case 5:
            return 'ExROM (MMC5)'
        case 6:
            return 'UxROM'
        case 7:
            return 'CNROM'
        case 9:
            return 'AxROM'
        case 31:
            return 'Jaleco JF-13'
        case _:
            return f'Unknown ({code})'


def _parse_tnes_mirroring(header: BaseHeader) -> TNESMirroring:
    '''Parse nametable mirroring from TNES header.'''
    mode = cast(FixedHeader, header).fields.get_value(int, 'Mirroring')
    match mode:
        case 0:
            return TNESMirroring.MAPPER_CONTROLLED
        case 1:
            return TNESMirroring.HORIZONTAL
        case 2:
            return TNESMirroring.VERTICAL
        case _:
            return TNESMirroring.UNKNOWN


def _parse_tnes_wram_size(header: BaseHeader) -> int:
    '''Parse WRAM size from TNES header.'''
    wram = cast(FixedHeader, header).fields.get_value(int, 'WRAM Size')
    return wram * 8192


def _parse_tnes_expected_rom_size(header: BaseHeader, file: ROBinary) -> int:
    '''Compute expected total file size of TNES cartridge dump.'''
    return (
        16 +
        cast(int, header['PRG ROM Size'].value) +
        cast(int, header['CHR ROM Size'].value)
    )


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


@dataclass(frozen=True, slots=True, kw_only=True)
class UNIFChunk:
    '''A single chunk parsed from a UNIF container.'''
    tag: bytes
    data: bytes
    offset: int


@dataclass(frozen=True, slots=True, kw_only=True)
class UNIFFileInfo:
    '''Parsed summary of chunks in a UNIF file.'''
    chunks: tuple[UNIFChunk, ...]
    board: str | None
    name: str | None
    writer: str | None
    readme: str | None
    dumper_name: str | None
    dump_date: str | None
    dump_tool: str | None
    mirroring: UNIFMirroring | None
    tv_standard: UNIFTVStandard | None
    controllers: UNIFControllers | None
    battery: bool
    vror: bool
    prg_rom_size: int
    chr_rom_size: int
    prg_crc_errors: tuple[str, ...]
    chr_crc_errors: tuple[str, ...]
    duplicate_banks: tuple[str, ...]
    unknown_chunks: tuple[str, ...]
    error: str = ''


def _is_unif_rom_chunk(tag: bytes) -> bool:
    '''Check if a tag identifies a PRG or CHR ROM bank chunk.'''
    return len(tag) == 4 and tag[:3] in (b'PRG', b'CHR') and tag[3:4] in b'0123456789ABCDEF'


def _parse_unif_file(file: ROBinary) -> UNIFFileInfo:
    '''Read and parse all chunks from a UNIF file.'''
    cur = file.tell()
    try:
        size = file_size(file)
        if size < 0x20:
            return UNIFFileInfo(
                chunks=(),
                board=None,
                name=None,
                writer=None,
                readme=None,
                dumper_name=None,
                dump_date=None,
                dump_tool=None,
                mirroring=None,
                tv_standard=None,
                controllers=None,
                battery=False,
                vror=False,
                prg_rom_size=0,
                chr_rom_size=0,
                prg_crc_errors=(),
                chr_crc_errors=(),
                duplicate_banks=(),
                unknown_chunks=(),
                error='Truncated UNIF header',
            )

        file.seek(0x20, os.SEEK_SET)
        offset = 0x20
        raw_chunks: list[UNIFChunk] = []
        error = ''

        while offset < size:
            header = file.read(8)
            if len(header) < 8:
                error = 'Truncated UNIF chunk header'
                break

            tag = header[:4]
            chunk_size = int.from_bytes(header[4:8], 'little')
            offset += 8

            if chunk_size > size - offset:
                error = 'Truncated UNIF chunk payload'
                break

            payload = file.read(chunk_size)
            raw_chunks.append(UNIFChunk(tag=tag, data=payload, offset=offset))
            offset += chunk_size

        board: str | None = None
        game_name: str | None = None
        writer: str | None = None
        readme: str | None = None
        dumper_name: str | None = None
        dump_date: str | None = None
        dump_tool: str | None = None
        mirroring: UNIFMirroring | None = None
        tv_standard: UNIFTVStandard | None = None
        controllers: UNIFControllers | None = None
        battery = False
        vror = False

        prg_banks: dict[bytes, bytes] = {}
        chr_banks: dict[bytes, bytes] = {}
        seen_banks: set[bytes] = set()
        duplicate_banks: list[str] = []
        unknown_chunks: list[str] = []

        for c in raw_chunks:
            tag = c.tag
            data = c.data

            if _is_unif_rom_chunk(tag):
                if tag in seen_banks:
                    duplicate_banks.append(tag.decode('ascii', errors='replace'))
                seen_banks.add(tag)
                if tag.startswith(b'PRG'):
                    prg_banks[tag] = data
                else:
                    chr_banks[tag] = data
            elif tag == b'MAPR':
                board = data.split(b'\0', 1)[0].decode('utf-8', errors='replace')
            elif tag == b'NAME':
                game_name = data.split(b'\0', 1)[0].decode('utf-8', errors='replace')
            elif tag == b'WRTR':
                writer = data.split(b'\0', 1)[0].decode('utf-8', errors='replace')
            elif tag == b'READ':
                readme = data.split(b'\0', 1)[0].decode('utf-8', errors='replace')
            elif tag == b'DINF':
                if len(data) >= 204:
                    dumper_name = data[:100].split(b'\0', 1)[0].decode('utf-8', errors='replace')
                    day = data[100]
                    month = data[101]
                    year = int.from_bytes(data[102:104], 'little')
                    dump_date = f'{year:04}-{month:02}-{day:02}'
                    dump_tool = data[104:204].split(b'\0', 1)[0].decode('utf-8', errors='replace')
            elif tag == b'MIRR':
                if len(data) >= 1:
                    match data[0]:
                        case 0:
                            mirroring = UNIFMirroring.HORIZONTAL
                        case 1:
                            mirroring = UNIFMirroring.VERTICAL
                        case 2:
                            mirroring = UNIFMirroring.ONE_SCREEN_LOWER
                        case 3:
                            mirroring = UNIFMirroring.ONE_SCREEN_UPPER
                        case 4:
                            mirroring = UNIFMirroring.FOUR_SCREEN
                        case 5:
                            mirroring = UNIFMirroring.MAPPER_CONTROLLED
                        case _:
                            mirroring = UNIFMirroring.UNKNOWN
            elif tag == b'TVCI':
                if len(data) >= 1:
                    match data[0]:
                        case 0:
                            tv_standard = UNIFTVStandard.NTSC
                        case 1:
                            tv_standard = UNIFTVStandard.PAL
                        case 2:
                            tv_standard = UNIFTVStandard.DUAL
                        case _:
                            tv_standard = UNIFTVStandard.UNKNOWN
            elif tag == b'CTRL':
                if len(data) >= 1:
                    ctrl_val = UNIFControllers(0)
                    b = data[0]
                    if b & 0x01:
                        ctrl_val |= UNIFControllers.STANDARD
                    if b & 0x02:
                        ctrl_val |= UNIFControllers.ZAPPER
                    if b & 0x04:
                        ctrl_val |= UNIFControllers.ROB
                    if b & 0x08:
                        ctrl_val |= UNIFControllers.ARKANOID
                    if b & 0x10:
                        ctrl_val |= UNIFControllers.POWER_PAD
                    if b & 0x20:
                        ctrl_val |= UNIFControllers.FOUR_SCORE
                    controllers = ctrl_val
            elif tag == b'BATR':
                battery = True
            elif tag == b'VROR':
                vror = True
            elif tag[:3] in (b'PCK', b'CCK') and len(tag) == 4 and tag[3:4] in b'0123456789ABCDEF':
                pass
            else:
                unknown_chunks.append(tag.decode('ascii', errors='replace'))

        prg_crc_errors: list[str] = []
        chr_crc_errors: list[str] = []
        for c in raw_chunks:
            tag = c.tag
            data = c.data
            if len(tag) == 4 and tag[3:4] in b'0123456789ABCDEF' and len(data) == 4:
                idx = tag[3:4]
                crc = int.from_bytes(data, 'little')
                if tag.startswith(b'PCK'):
                    bank_tag = b'PRG' + idx
                    if bank_tag in prg_banks and (zlib.crc32(prg_banks[bank_tag]) & 0xffff_ffff) != crc:
                        prg_crc_errors.append(bank_tag.decode('ascii'))
                elif tag.startswith(b'CCK'):
                    bank_tag = b'CHR' + idx
                    if bank_tag in chr_banks and (zlib.crc32(chr_banks[bank_tag]) & 0xffff_ffff) != crc:
                        chr_crc_errors.append(bank_tag.decode('ascii'))

        prg_rom_size = sum(len(d) for d in prg_banks.values())
        chr_rom_size = sum(len(d) for d in chr_banks.values())

        return UNIFFileInfo(
            chunks=tuple(raw_chunks),
            board=board,
            name=game_name,
            writer=writer,
            readme=readme,
            dumper_name=dumper_name,
            dump_date=dump_date,
            dump_tool=dump_tool,
            mirroring=mirroring,
            tv_standard=tv_standard,
            controllers=controllers,
            battery=battery,
            vror=vror,
            prg_rom_size=prg_rom_size,
            chr_rom_size=chr_rom_size,
            prg_crc_errors=tuple(prg_crc_errors),
            chr_crc_errors=tuple(chr_crc_errors),
            duplicate_banks=tuple(duplicate_banks),
            unknown_chunks=tuple(unknown_chunks),
            error=error,
        )
    finally:
        file.seek(cur, os.SEEK_SET)


def _parse_unif_header_info(file: ROBinary) -> UNIFFileInfo:
    '''Read metadata and checksum results without retaining every ROM bank.'''
    return replace(_parse_unif_file(file), chunks=())


def _unif_info(header: BaseHeader, file: ROBinary) -> UNIFFileInfo:
    '''Return the file data shared by the header's field hooks.'''
    return cast('FixedHeader', header)._parse_file_once(file, _parse_unif_header_info)


def _parse_unif_board(header: BaseHeader, file: ROBinary) -> str | None:
    '''Parse the board identifier from the MAPR chunk of a UNIF file.'''
    return _unif_info(header, file).board


def _validate_unif_board(value: str | None, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the MAPR chunk is present in a UNIF file.'''
    info = _unif_info(header, file)
    if info.error:
        return (False, info.error)
    if not value:
        return (False, 'Missing MAPR chunk')
    return (True, '')


def _parse_unif_prg_rom_size(header: BaseHeader, file: ROBinary) -> int:
    '''Parse total PRG ROM size from all PRGn chunks in a UNIF file.'''
    return _unif_info(header, file).prg_rom_size


def _validate_unif_prg_rom_size(size: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that at least PRG0 is present in a UNIF file.'''
    info = _unif_info(header, file)
    if info.error:
        return (False, info.error)
    if size <= 0:
        return (False, 'UNIF image contains no PRG ROM chunks')
    return (True, '')


def _parse_unif_chr_rom_size(header: BaseHeader, file: ROBinary) -> int:
    '''Parse total CHR ROM size from all CHRn chunks in a UNIF file.'''
    return _unif_info(header, file).chr_rom_size


def _parse_unif_name(header: BaseHeader, file: ROBinary) -> str | None:
    '''Parse game name from NAME chunk in a UNIF file.'''
    return _unif_info(header, file).name


def _parse_unif_writer(header: BaseHeader, file: ROBinary) -> str | None:
    '''Parse writer / ripper from WRTR chunk in a UNIF file.'''
    return _unif_info(header, file).writer


def _parse_unif_readme(header: BaseHeader, file: ROBinary) -> str | None:
    '''Parse comments / readme from READ chunk in a UNIF file.'''
    return _unif_info(header, file).readme


def _parse_unif_dumper_name(header: BaseHeader, file: ROBinary) -> str | None:
    '''Parse dumper name from DINF chunk in a UNIF file.'''
    return _unif_info(header, file).dumper_name


def _parse_unif_dump_date(header: BaseHeader, file: ROBinary) -> str | None:
    '''Parse dump date from DINF chunk in a UNIF file.'''
    return _unif_info(header, file).dump_date


def _parse_unif_dump_tool(header: BaseHeader, file: ROBinary) -> str | None:
    '''Parse dump tool from DINF chunk in a UNIF file.'''
    return _unif_info(header, file).dump_tool


def _parse_unif_mirroring(header: BaseHeader, file: ROBinary) -> UNIFMirroring | None:
    '''Parse mirroring mode from MIRR chunk in a UNIF file.'''
    return _unif_info(header, file).mirroring


def _parse_unif_tv_standard(header: BaseHeader, file: ROBinary) -> UNIFTVStandard | None:
    '''Parse TV compatibility mode from TVCI chunk in a UNIF file.'''
    return _unif_info(header, file).tv_standard


def _parse_unif_controllers(header: BaseHeader, file: ROBinary) -> UNIFControllers | None:
    '''Parse compatible controller types from CTRL chunk in a UNIF file.'''
    return _unif_info(header, file).controllers


def _parse_unif_battery(header: BaseHeader, file: ROBinary) -> bool:
    '''Parse battery backup flag from BATR chunk in a UNIF file.'''
    return _unif_info(header, file).battery


def _parse_unif_vror(header: BaseHeader, file: ROBinary) -> bool:
    '''Parse VRAM override flag from VROR chunk in a UNIF file.'''
    return _unif_info(header, file).vror


def _parse_unif_crc_errors(header: BaseHeader, file: ROBinary) -> list[str]:
    '''Parse any failed PCKn or CCKn chunk checksums in a UNIF file.'''
    info = _unif_info(header, file)
    errors: list[str] = []
    if info.prg_crc_errors:
        errors.extend(f'{b} CRC mismatch' for b in info.prg_crc_errors)
    if info.chr_crc_errors:
        errors.extend(f'{b} CRC mismatch' for b in info.chr_crc_errors)
    return errors


def _validate_unif_crc_errors(errors: list[str], header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that all PCKn / CCKn checksums match their respective banks.'''
    info = _unif_info(header, file)
    if info.error:
        return (False, info.error)
    if errors:
        return (False, ', '.join(errors))
    return (True, '')


def _parse_unif_duplicate_banks(header: BaseHeader, file: ROBinary) -> list[str]:
    '''Parse list of duplicate ROM banks in a UNIF file.'''
    return list(_unif_info(header, file).duplicate_banks)


def _validate_unif_duplicate_banks(banks: list[str], header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that no duplicate ROM banks exist in a UNIF file.'''
    info = _unif_info(header, file)
    if info.error:
        return (False, info.error)
    if banks:
        return (False, f'Duplicate UNIF ROM banks: {", ".join(banks)}')
    return (True, '')


class UNIFHeader(
    FixedHeader,
    name='UNIF header',
    regex=UNIF_HEADER_REGEX,
    offset=0x0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='UNIF magic number',
            type=FieldType.FIXED_STRING,
            size=4,
        ),
        HeaderFieldMeta(
            name='Minimum Version',
            type=FieldType.INTEGER,
            size=4,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Reserved',
            type=FieldType.FIXED_STRING,
            size=24,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='UNIF magic number',
            type=bytes,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Minimum Version',
            parser=parse_direct(int, 'Minimum Version'),
        ),
        HeaderDataMeta(
            name='Board Identifier',
            parser=_parse_unif_board,
            validator=_validate_unif_board,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='PRG ROM Size',
            parser=_parse_unif_prg_rom_size,
            validator=_validate_unif_prg_rom_size,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='CHR ROM Size',
            parser=_parse_unif_chr_rom_size,
        ),
        HeaderDataMeta(
            name='Game Name',
            parser=_parse_unif_name,
        ),
        HeaderDataMeta(
            name='Writer',
            parser=_parse_unif_writer,
        ),
        HeaderDataMeta(
            name='Read Me',
            parser=_parse_unif_readme,
        ),
        HeaderDataMeta(
            name='Dumper Name',
            parser=_parse_unif_dumper_name,
        ),
        HeaderDataMeta(
            name='Dump Date',
            parser=_parse_unif_dump_date,
        ),
        HeaderDataMeta(
            name='Dump Tool',
            parser=_parse_unif_dump_tool,
        ),
        HeaderDataMeta(
            name='Mirroring',
            parser=_parse_unif_mirroring,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='TV Standard',
            parser=_parse_unif_tv_standard,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='Controllers',
            parser=_parse_unif_controllers,
        ),
        HeaderDataMeta(
            name='Battery-Backed RAM',
            parser=_parse_unif_battery,
        ),
        HeaderDataMeta(
            name='VRAM Override',
            parser=_parse_unif_vror,
        ),
        HeaderDataMeta(
            name='Bank CRC Errors',
            parser=_parse_unif_crc_errors,
            validator=_validate_unif_crc_errors,
        ),
        HeaderDataMeta(
            name='Duplicate ROM Banks',
            parser=_parse_unif_duplicate_banks,
            validator=_validate_unif_duplicate_banks,
        ),
    ),
):
    '''Class for UNIF ROM headers.

       UNIF (Universal NES Image Format) files begin with a 32-byte header
       consisting of:
       - The 4-byte ASCII signature b'UNIF'
       - 4-byte little-endian minimum version number
       - 24 reserved bytes, which should be zero but are not checked

       This is followed by variable Type-Length-Value chunks including:
       - MAPR: Null-terminated board identifier (required)
       - PRGn: Program ROM banks (PRG0 required)
       - CHRn: Character ROM banks
       - PCKn / CCKn: CRC-32 checksums of PRG and CHR banks
       - NAME: Game title
       - WRTR: Dumper / writer
       - READ: Comments / readme
       - DINF: 204-byte dumping information structure
       - MIRR: Hardware nametable mirroring configuration
       - TVCI: TV standard compatibility (NTSC, PAL, Dual)
       - CTRL: Controller bitmask
       - BATR: Battery-backed RAM present
       - VROR: Treat CHR-ROM as RAM

       When validating the header, this class requires the magic number,
       a board identifier, and PRG ROM banks. A ROM whose mirroring or TV
       standard is not recognized, or whose banks fail their checksums or
       are duplicated, is only a partial match.'''
    __slots__ = ()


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
            name='Persistent Memory',
            parser=parse_direct(bool, 'Flags 6', 'Persistent Memory'),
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
            parser=_parse_nes2_expansion_device,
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

       When validating the header, this class requires that the magic
       number at the start of the header is correct. A ROM whose console
       type, CPU/PPU timing, or default expansion device is not
       recognized, or whose size does not match the header, is only a
       partial match.'''
    __slots__ = ()


class TNESHeader(
    FixedHeader,
    name='TNES emulator header',
    regex=TNES_HEADER_REGEX,
    offset=0x0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='TNES magic number',
            type=FieldType.FIXED_STRING,
            size=4,
        ),
        HeaderFieldMeta(
            name='Mapper ID',
            type=FieldType.INTEGER,
            size=1,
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
            name='WRAM Size',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Mirroring',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Battery',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='FDS Info',
            type=FieldType.INTEGER,
            size=2,
        ),
        HeaderFieldMeta(
            name='Reserved',
            type=FieldType.INTEGER,
            size=4,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='TNES magic number',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Mapper ID',
            parser=parse_direct(int, 'Mapper ID'),
        ),
        HeaderDataMeta(
            name='Mapper',
            parser=_parse_tnes_mapper_name,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='PRG ROM Size',
            parser=lambda h, _: cast(FixedHeader, h).fields.get_value(int, 'PRG ROM Size') * 8192,
        ),
        HeaderDataMeta(
            name='CHR ROM Size',
            parser=lambda h, _: cast(FixedHeader, h).fields.get_value(int, 'CHR ROM Size') * 8192,
        ),
        HeaderDataMeta(
            name='WRAM Size',
            parser=_parse_tnes_wram_size,
        ),
        HeaderDataMeta(
            name='Mirroring',
            parser=_parse_tnes_mirroring,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='Battery',
            parser=lambda h, _: bool(cast(FixedHeader, h).fields.get_value(int, 'Battery')),
        ),
        HeaderDataMeta(
            name='Expected ROM Size',
            parser=_parse_tnes_expected_rom_size,
            validator=_validate_nes_rom_size,
            size_check=True,
        ),
    ),
):
    '''Class for TNES emulator headers.

       The TNES format is a custom ROM header format developed by Nintendo
       for Virtual Console releases.

       The header is 0x10 bytes long and is located at offset 0x0 within
       the file.

       This header consists of:
       - The 4-byte ASCII magic string b'TNES'.
       - 1 byte for the mapper number.
       - 1 byte for PRG ROM size in 8192-byte units.
       - 1 byte for CHR ROM size in 8192-byte units.
       - 1 byte for WRAM size (0 for none, 1 for 8192 bytes).
       - 1 byte for mirroring (0 = mapper-controlled, 1 = horizontal, 2 = vertical).
       - 1 byte for battery-backed persistent memory (0 = none, 1 = present).
       - 2 bytes used for FDS images.
       - 4 bytes reserved (zero padding).'''
    __slots__ = ()


# Mapping of normalized UNIF board names to (mapper, submapper).
_UNIF_BOARD_MAP: Final = frozendict({
    # NROM
    'NROM': (0, 0),
    'NROM-128': (0, 0),
    'NROM-256': (0, 0),
    'RROM': (0, 0),
    'RROM-128': (0, 0),
    # MMC1
    'SAROM': (1, 0),
    'SBROM': (1, 0),
    'SCROM': (1, 0),
    'SC1ROM': (1, 0),
    'SEROM': (1, 0),
    'SFROM': (1, 0),
    'SF1ROM': (1, 0),
    'SGROM': (1, 0),
    'SKROM': (1, 0),
    'SLROM': (1, 0),
    'SL1ROM': (1, 0),
    'SL2ROM': (1, 0),
    'SL3ROM': (1, 0),
    'SLRROM': (1, 0),
    'SMROM': (1, 0),
    'SNROM': (1, 0),
    'SOROM': (1, 0),
    'SUROM': (1, 0),
    'SXROM': (1, 0),
    # UxROM
    'UNROM': (2, 0),
    'UOROM': (2, 0),
    # CNROM
    'CNROM': (3, 0),
    # MMC3 / MMC6
    'TBROM': (4, 0),
    'TEROM': (4, 0),
    'TFROM': (4, 0),
    'TGROM': (4, 0),
    'TKROM': (4, 0),
    'TK1ROM': (4, 0),
    'TLROM': (4, 0),
    'TL1ROM': (4, 0),
    'TL2ROM': (4, 0),
    'TLSROM': (4, 0),
    'TNROM': (4, 0),
    'TQROM': (4, 0),
    'TRROM': (4, 0),
    'TSROM': (4, 0),
    'TVROM': (4, 0),
    'HKROM': (4, 1),
    'MC-ACC': (4, 3),
    # MMC5
    'EKROM': (5, 0),
    'ELROM': (5, 0),
    'ETROM': (5, 0),
    'EWROM': (5, 0),
    # AxROM
    'AMROM': (7, 0),
    'ANROM': (7, 0),
    'AOROM': (7, 0),
    # MMC2
    'PNROM': (9, 0),
    'PEEOROM': (9, 0),
    # MMC4
    'FJROM': (10, 0),
    'FKROM': (10, 0),
    # Color Dreams
    'COLORDREAMS': (11, 0),
    # Camerica
    'CAMERICA': (71, 0),
    # Sunsoft
    'SUNSOFT-1': (184, 0),
    'SUNSOFT-2': (89, 0),
    'SUNSOFT-3': (67, 0),
    'SUNSOFT-4': (68, 0),
    'SUNSOFT-FME7': (69, 0),
    'FME-7': (69, 0),
    # Rambo-1
    'RAMBO-1': (64, 0),
    # GNROM / MHROM
    'GNROM': (66, 0),
    'MHROM': (66, 0),
    # Bootleg / Unlicensed / Pirate
    'SL1632': (14, 0),
    'FCG-1': (16, 4),
    'FCG-2': (16, 4),
    'LZ93D50': (16, 5),
    'AC-08': (42, 0),
    'LH-09': (42, 0),
    'SUPERHIK8IN1': (45, 0),
    'SUPERVISION16IN1': (53, 0),
    'TEK90': (90, 0),
    'LZ93D50+24C01': (159, 0),
    'FS304': (162, 0),
    'FK23C': (176, 0),
    '8237': (215, 0),
    'N625092': (221, 0),
    '42IN1RESETSWITCH': (226, 0),
    '603-5052': (238, 0),
    'SHERO': (262, 0),
    'PC2-P3127-01': (279, 0),
    'DRIPGAME': (284, 0),
    '11160': (299, 0),
    '190IN1': (300, 0),
    '8157': (301, 0),
    'KS7057': (302, 0),
    'KS7017': (303, 0),
    'SMB2J': (304, 0),
    'KS7037': (307, 0),
    'G-146': (326, 0),
    'TRANSFORMER': (329, 0),
    '12-IN-1': (331, 0),
    'WS': (332, 0),
    'KS7012': (346, 0),
    '830118C': (348, 0),
    '831128C': (528, 0),
    'QTAI': (547, 0),
})

_UNIF_PREFIX_RE: Final = re.compile(r'^(?:NES|HVC|UNL|BMC|BTL|IREM|BANDAI|NAMCOT|TAITO|KONAMI|SUNSOFT|ACCLAIM)[-_]', re.IGNORECASE)


def _resolve_unif_mapper(board: str) -> tuple[int, int]:
    '''Resolve a UNIF board identifier to (mapper, submapper).'''
    clean = board.strip().upper()
    if clean in _UNIF_BOARD_MAP:
        return _UNIF_BOARD_MAP[clean]
    stripped = _UNIF_PREFIX_RE.sub('', clean)
    if stripped in _UNIF_BOARD_MAP:
        return _UNIF_BOARD_MAP[stripped]
    raise ValueError(f'Unsupported UNIF board: {board}')


def _extract_unif_payload(source: ROM) -> tuple[UNIFFileInfo, bytes, bytes]:
    '''Extract UNIFFileInfo along with concatenated PRG and CHR bank data from a UNIF ROM.'''
    cur = source['data'].tell()
    source['data'].seek(0, os.SEEK_SET)
    try:
        info = _parse_unif_file(source['data'])
    finally:
        source['data'].seek(cur, os.SEEK_SET)

    if info.error or not info.board or info.prg_rom_size <= 0:
        raise ValueError(f'Invalid UNIF ROM data: {info.error or "Missing board or PRG"}')

    prg_chunks: list[tuple[int, bytes]] = []
    chr_chunks: list[tuple[int, bytes]] = []

    for chunk in info.chunks:
        if _is_unif_rom_chunk(chunk.tag):
            idx = int(chunk.tag[3:4], 16)
            if chunk.tag.startswith(b'PRG'):
                prg_chunks.append((idx, chunk.data))
            else:
                chr_chunks.append((idx, chunk.data))

    prg_data = b''.join(data for _, data in sorted(prg_chunks, key=lambda x: x[0]))
    chr_data = b''.join(data for _, data in sorted(chr_chunks, key=lambda x: x[0]))
    return info, prg_data, chr_data


def _convert_unif_to_raw(source: ROM, target: Path) -> None:
    '''Convert UNIF ROM to headerless NESRaw format.'''
    _, prg, chr_rom = _extract_unif_payload(source)
    with new_output(target) as f:
        f.write(prg)
        f.write(chr_rom)


def _convert_unif_to_ines(source: ROM, target: Path) -> None:
    '''Convert UNIF ROM to classic iNES format.'''
    info, prg, chr_rom = _extract_unif_payload(source)
    mapper, _ = _resolve_unif_mapper(cast(str, info.board))

    if mapper > 255:
        raise ValueError(f'Mapper {mapper} exceeds iNES 8-bit limit')
    if len(prg) % _PRG_UNIT != 0:
        raise ValueError(f'PRG size {len(prg)} is not a multiple of {_PRG_UNIT}')
    if len(chr_rom) % _CHR_UNIT != 0:
        raise ValueError(f'CHR size {len(chr_rom)} is not a multiple of {_CHR_UNIT}')

    prg_units = len(prg) // _PRG_UNIT
    chr_units = len(chr_rom) // _CHR_UNIT
    if prg_units > 255 or chr_units > 255:
        raise ValueError('ROM size exceeds iNES 8-bit unit limits')

    flags6 = (mapper & 0x0F) << 4
    if info.mirroring == UNIFMirroring.VERTICAL:
        flags6 |= 0x01
    if info.mirroring == UNIFMirroring.FOUR_SCREEN:
        flags6 |= 0x08
    if info.battery:
        flags6 |= 0x02

    flags7 = mapper & 0xF0

    header = bytearray(16)
    header[0:4] = b'NES\x1a'
    header[4] = prg_units
    header[5] = chr_units
    header[6] = flags6
    header[7] = flags7

    with new_output(target) as f:
        f.write(header)
        f.write(prg)
        f.write(chr_rom)


_TNES_MAPPER_MAP: Final = frozendict({
    0: (0, 0),    # NROM
    1: (1, 0),    # MMC1
    2: (9, 0),    # MMC2
    3: (4, 0),    # MMC3 / MMC6
    4: (10, 0),   # MMC4
    5: (5, 0),    # MMC5
    6: (2, 0),    # UxROM
    7: (3, 0),    # CNROM
    9: (7, 0),    # AxROM
    31: (86, 0),  # Jaleco JF-13
})


def _convert_tnes_to_ines(source: ROM, target: Path) -> None:
    '''Convert TNES cartridge dump to classic iNES format.'''
    header = cast(TNESHeader, cast(HeaderROM, source).headers['TNES emulator header'])
    code = header.fields.get_value(int, 'Mapper ID')
    if code not in _TNES_MAPPER_MAP:
        raise ValueError(f'TNES mapper {code} cannot be mapped to iNES')

    mapper, _ = _TNES_MAPPER_MAP[code]
    prg_bytes = cast(int, header['PRG ROM Size'].value)
    chr_bytes = cast(int, header['CHR ROM Size'].value)

    if prg_bytes % _PRG_UNIT != 0:
        raise ValueError(f'PRG size {prg_bytes} is not a multiple of {_PRG_UNIT}')

    prg_units = prg_bytes // _PRG_UNIT
    chr_units = chr_bytes // _CHR_UNIT
    if prg_units > 255 or chr_units > 255:
        raise ValueError('ROM size exceeds iNES 8-bit unit limits')

    flags6 = (mapper & 0x0F) << 4
    if header['Mirroring'].value == TNESMirroring.VERTICAL:
        flags6 |= 0x01
    if header['Battery'].value:
        flags6 |= 0x02

    flags7 = mapper & 0xF0

    ines_hdr = bytearray(16)
    ines_hdr[0:4] = b'NES\x1a'
    ines_hdr[4] = prg_units
    ines_hdr[5] = chr_units
    ines_hdr[6] = flags6
    ines_hdr[7] = flags7

    with new_output(target) as f:
        f.write(ines_hdr)
        copy_file_data(source['data'], f, target_offset=16)


def _convert_tnes_to_nes2(source: ROM, target: Path) -> None:
    '''Convert TNES cartridge dump to NES 2.0 format.'''
    header = cast(TNESHeader, cast(HeaderROM, source).headers['TNES emulator header'])
    code = header.fields.get_value(int, 'Mapper ID')
    if code not in _TNES_MAPPER_MAP:
        raise ValueError(f'TNES mapper {code} cannot be mapped to NES 2.0')

    mapper, submapper = _TNES_MAPPER_MAP[code]
    prg_bytes = cast(int, header['PRG ROM Size'].value)
    chr_bytes = cast(int, header['CHR ROM Size'].value)

    if prg_bytes % _PRG_UNIT != 0:
        raise ValueError(f'PRG size {prg_bytes} is not a multiple of {_PRG_UNIT}')

    prg_units = prg_bytes // _PRG_UNIT
    chr_units = chr_bytes // _CHR_UNIT

    battery = bool(header['Battery'].value)
    wram_size = cast(int, header['WRAM Size'].value)

    flags6 = (mapper & 0x0F) << 4
    if header['Mirroring'].value == TNESMirroring.VERTICAL:
        flags6 |= 0x01
    if battery:
        flags6 |= 0x02

    flags7 = (mapper & 0xF0) | 0x08
    mapper_ext = (submapper << 4) | ((mapper >> 8) & 0x0F)
    rom_msb = ((chr_units >> 8) << 4) | (prg_units >> 8)

    prg_nvram = 0x70 if (battery and wram_size > 0) else 0x00
    prg_ram = 0x07 if (not battery and wram_size > 0) else 0x00
    chr_ram = 0x07 if chr_bytes == 0 else 0x00

    nes2_hdr = bytearray(16)
    nes2_hdr[0:4] = b'NES\x1a'
    nes2_hdr[4] = prg_units & 0xFF
    nes2_hdr[5] = chr_units & 0xFF
    nes2_hdr[6] = flags6
    nes2_hdr[7] = flags7
    nes2_hdr[8] = mapper_ext
    nes2_hdr[9] = rom_msb
    nes2_hdr[10] = prg_nvram | prg_ram
    nes2_hdr[11] = chr_ram

    with new_output(target) as f:
        f.write(nes2_hdr)
        copy_file_data(source['data'], f, target_offset=16)


def _convert_unif_to_nes2(source: ROM, target: Path) -> None:
    '''Convert UNIF ROM to NES 2.0 format.'''
    info, prg, chr_rom = _extract_unif_payload(source)
    mapper, submapper = _resolve_unif_mapper(cast(str, info.board))

    if len(prg) % _PRG_UNIT != 0:
        raise ValueError(f'PRG size {len(prg)} is not a multiple of {_PRG_UNIT}')
    if len(chr_rom) % _CHR_UNIT != 0:
        raise ValueError(f'CHR size {len(chr_rom)} is not a multiple of {_CHR_UNIT}')

    prg_units = len(prg) // _PRG_UNIT
    chr_units = len(chr_rom) // _CHR_UNIT

    flags6 = (mapper & 0x0F) << 4
    if info.mirroring == UNIFMirroring.VERTICAL:
        flags6 |= 0x01
    if info.mirroring == UNIFMirroring.FOUR_SCREEN:
        flags6 |= 0x08
    if info.battery:
        flags6 |= 0x02

    flags7 = (mapper & 0xF0) | 0x08
    mapper_ext = (submapper << 4) | ((mapper >> 8) & 0x0F)
    rom_msb = ((chr_units >> 8) << 4) | (prg_units >> 8)

    prg_ram = 0x70 if info.battery else 0x00
    chr_ram = 0x07 if len(chr_rom) == 0 else 0x00

    timing = 0x01 if info.tv_standard == UNIFTVStandard.PAL else 0x00

    expansion = 0x00
    if info.controllers:
        match info.controllers:
            case c if UNIFControllers.FOUR_SCORE in c:
                expansion = 0x02
            case c if UNIFControllers.ZAPPER in c:
                expansion = 0x08
            case c if UNIFControllers.ROB in c:
                expansion = 0x1F
            case c if UNIFControllers.ARKANOID in c:
                expansion = 0x0F
            case c if UNIFControllers.POWER_PAD in c:
                expansion = 0x0B
            case _:
                expansion = 0x01

    header = bytearray(16)
    header[0:4] = b'NES\x1a'
    header[4] = prg_units & 0xFF
    header[5] = chr_units & 0xFF
    header[6] = flags6
    header[7] = flags7
    header[8] = mapper_ext
    header[9] = rom_msb
    header[10] = prg_ram
    header[11] = chr_ram
    header[12] = timing
    header[15] = expansion

    with new_output(target) as f:
        f.write(header)
        f.write(prg)
        f.write(chr_rom)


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


def _has_trainer(rom: HeaderROM, /) -> bool:
    return rom.copier_header.fields.get_value(bool, 'Flags 6', '512-Byte Trainer at 0x7000')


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
    platform=Platform.NINTENDO_ENTERTAINMENT_SYSTEM,
    media_types=(ROMMedia.CARTRIDGE,),
    copier_header=iNESHeader,
    canonical_extension='.nes',
    file_size=FileSizeConstraint(
        minimum=1024 + 16,
        maximum=(1024 * 1024) + 16,
    ),
    ra_hash=iNESRAHash,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'nintendo-entertainment-system-tnes': _convert_tnes_to_ines,
        'nintendo-entertainment-system-unif': _convert_unif_to_ines,
    }),
):
    '''Class for NES ROMs with classic iNES headers.'''
    __slots__ = ()

    @property
    def canonical_data(self: Self) -> CanonicalData | None:
        '''The data without the iNES header, as described for ROM, or None if there is a trainer, which is not part of the dump.'''
        return None if _has_trainer(self) else super().canonical_data


class NES2(
    HeaderROM,
    name='Nintendo Entertainment System / Family Computer Cartridge Dump (NES 2.0 format)',
    id='nintendo-entertainment-system-nes2.0',
    # NES 2.0 headers are also valid iNES headers, so this format is preferred to iNES.
    priority=PRIORITY_DEFAULT - PRIORITY_STEP,
    aliases=frozenset({
        'famicom-nes2.0',
        'nes2.0',
        'nes-nes2.0',
        'nintendo-family-computer-nes2.0',
    }),
    file_extensions=frozenset({'.nes'}),
    platform=Platform.NINTENDO_ENTERTAINMENT_SYSTEM,
    media_types=(ROMMedia.CARTRIDGE,),
    copier_header=iNESHeader,
    canonical_extension='.nes',
    file_size=FileSizeConstraint(
        minimum=1024 + 16,
        maximum=(1024 * 1024) + 16,
    ),
    ra_hash=iNESRAHash,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'nintendo-entertainment-system-tnes': _convert_tnes_to_nes2,
        'nintendo-entertainment-system-unif': _convert_unif_to_nes2,
    }),
):
    '''Class for NES ROMs with NES 2.0 headers.'''
    __slots__ = ()

    @property
    def canonical_data(self: Self) -> CanonicalData | None:
        '''The data without the iNES header, as described for ROM, or None if there is a trainer, which is not part of the dump.'''
        return None if _has_trainer(self) else super().canonical_data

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


class TNES(
    HeaderROM,
    name='Nintendo Entertainment System / Family Computer Cartridge Dump (TNES format)',
    id='nintendo-entertainment-system-tnes',
    aliases=frozenset({
        'famicom-tnes',
        'nes-tnes',
        'nintendo-family-computer-tnes',
        'tnes',
    }),
    file_extensions=frozenset({
        '.nes',
        '.tnes',
    }),
    preferred_extension='.tnes',
    platform=Platform.NINTENDO_ENTERTAINMENT_SYSTEM,
    media_types=(ROMMedia.CARTRIDGE,),
    copier_header=TNESHeader,
    canonical_extension='.nes',
    file_size=FileSizeConstraint(
        minimum=1024 + 16,
        maximum=(1024 * 1024) + 16,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'nintendo-entertainment-system-raw': convert_strip_header,
    }),
):
    '''Class for NES ROMs in TNES format.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[HeaderROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch,
    ) -> FormatMatch:
        hdr = headers['TNES emulator header']
        if not hdr['Mapper'].valid or not hdr['Mirroring'].valid:
            return FormatMatch.BAD_STRUCTURE
        if cast(int, hdr['PRG ROM Size'].value) <= 0:
            return FormatMatch.BAD_STRUCTURE

        return result


class UNIF(
    FlatROM,
    name='Nintendo Entertainment System / Family Computer Cartridge Dump (UNIF Format)',
    id='nintendo-entertainment-system-unif',
    aliases=frozenset({
        'famicom-unif',
        'nes-unif',
        'nintendo-family-computer-unif',
        'unif',
    }),
    file_extensions=frozenset({
        '.nes',
        '.unf',
        '.unif',
    }),
    platform=Platform.NINTENDO_ENTERTAINMENT_SYSTEM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        UNIFHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=0x20 + 8 + 1,
    ),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''Class for NES ROMs in UNIF (Universal NES Image Format) format.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch,
    ) -> FormatMatch:
        info = _parse_unif_file(file.file)
        if info.error or not info.board or info.prg_rom_size <= 0:
            return FormatMatch.BAD_STRUCTURE

        return result


class NESRaw(
    FlatROM,
    name='Nintendo Entertainment System / Family Computer Cartridge Dump (Headerless)',
    id='nintendo-entertainment-system-raw',
    priority=PRIORITY_HEURISTIC,
    aliases=frozenset({
        'famicom-raw',
        'nes-raw',
        'nintendo-family-computer-raw',
    }),
    file_extensions=frozenset({'.nes'}),
    platform=Platform.NINTENDO_ENTERTAINMENT_SYSTEM,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(
        minimum=1024,
        maximum=1024 * 1024,
    ),
    ra_hash=iNESRAHash,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'nintendo-entertainment-system-ines': convert_strip_header,
        'nintendo-entertainment-system-nes2.0': convert_strip_header,
        'nintendo-entertainment-system-tnes': convert_strip_header,
        'nintendo-entertainment-system-unif': _convert_unif_to_raw,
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
    platform=Platform.NINTENDO_ENTERTAINMENT_SYSTEM,
    formats=(
        NES2,
        iNES,
        TNES,
        UNIF,
        NESRaw,
    ),
)


class NSFHeader(SoundHeader, name='NSF header', signature=b'NESM\x1a', size=0x80):
    '''Fixed Nintendo Sound Format header.'''
    __slots__ = ()

    def _parse_metadata(self: Self, _file: ROBinary, size: int) -> InfoDict:
        version, track_count, first_track = self.raw[0x05:0x08]
        if version not in (1, 2) or not 1 <= first_track <= track_count or size == 0x80:
            raise BadHeader('Invalid NSF version or track range, or missing program data')

        declared_size = int.from_bytes(self.raw[0x7D:0x80], 'little') if version == 2 else 0
        program_size = declared_size or size - 0x80
        if program_size > size - 0x80:
            raise BadHeader('Truncated NSF program data')

        return {
            'version': version,
            'track_count': track_count,
            'first_track': first_track,
            'load_address': int.from_bytes(self.raw[0x08:0x0A], 'little'),
            'init_address': int.from_bytes(self.raw[0x0A:0x0C], 'little'),
            'play_address': int.from_bytes(self.raw[0x0C:0x0E], 'little'),
            'title': sound_text(self.raw[0x0E:0x2E]),
            'artist': sound_text(self.raw[0x2E:0x4E]),
            'copyright': sound_text(self.raw[0x4E:0x6E]),
            'ntsc_period_us': int.from_bytes(self.raw[0x6E:0x70], 'little'),
            'banks': tuple(self.raw[0x70:0x78]),
            'pal_period_us': int.from_bytes(self.raw[0x78:0x7A], 'little'),
            'region_flags': self.raw[0x7A],
            'expansion_audio_flags': self.raw[0x7B],
            'program_size': program_size,
        }


class NSFeHeader(SoundHeader, name='NSFe header', signature=b'NSFE', size=4):
    '''Chunked Nintendo Sound Format header and metadata.'''
    __slots__ = ()

    def _parse_metadata(self: Self, file: ROBinary, size: int) -> InfoDict:
        metadata: InfoDict = {}
        offset = 4
        while offset + 8 <= size:
            file.seek(offset)
            chunk = file.read(8)
            length = int.from_bytes(chunk[:4], 'little')
            offset += 8 + length
            if offset > size:
                raise BadHeader('Truncated NSFe chunk')

            match chunk[4:]:
                case b'INFO':
                    if 'track_count' in metadata or length < 9:
                        raise BadHeader('Invalid NSFe INFO chunk')

                    info = file.read(min(length, 0x0A))
                    track_count = info[8]
                    first_track = info[9] if length >= 0x0A else 0
                    if first_track >= track_count:
                        raise BadHeader('Invalid NSFe track range')

                    metadata.update({
                        'load_address': int.from_bytes(info[:2], 'little'),
                        'init_address': int.from_bytes(info[2:4], 'little'),
                        'play_address': int.from_bytes(info[4:6], 'little'),
                        'region_flags': info[6],
                        'expansion_audio_flags': info[7],
                        'track_count': track_count,
                        'first_track': first_track,
                    })
                case b'DATA':
                    if 'track_count' not in metadata or 'program_size' in metadata:
                        raise BadHeader('NSFe requires one DATA chunk after INFO')

                    metadata['program_size'] = length
                case b'auth' if length <= METADATA_LIMIT:
                    values = file.read(length).split(b'\0', 4)
                    for key, value in zip(('title', 'artist', 'copyright', 'ripper'), values, strict=False):
                        metadata[key] = sound_text(value, 'utf-8')
                case b'tlbl' if length <= METADATA_LIMIT:
                    labels = file.read(length).removesuffix(b'\0').split(b'\0', 255)
                    metadata['track_titles'] = tuple(sound_text(label, 'utf-8') for label in labels[:255])
                case b'NEND':
                    if 'program_size' in metadata:
                        return metadata
                    break

        raise BadHeader('NSFe requires INFO, DATA and NEND chunks')


class NESNSF(
    SoundRip,
    name='NES / Famicom NSF Sound Rip',
    id='nintendo-entertainment-system-nsf',
    file_extensions=frozenset({'.nsf'}),
    platform=Platform.NINTENDO_ENTERTAINMENT_SYSTEM,
    headers=(NSFHeader,),
    file_size=FileSizeConstraint(minimum=0x81),
):
    '''NES / Famicom NSF Sound Rip.'''
    __slots__ = ()


class NESNSFe(
    SoundRip,
    name='NES / Famicom NSFe Sound Rip',
    id='nintendo-entertainment-system-nsfe',
    file_extensions=frozenset({'.nsfe'}),
    platform=Platform.NINTENDO_ENTERTAINMENT_SYSTEM,
    headers=(NSFeHeader,),
    file_size=FileSizeConstraint(minimum=0x25),
):
    '''NES / Famicom NSFe Sound Rip.'''
    __slots__ = ()


#: The formats provided by this module.
FORMATS: Final = (
    NES,
    iNES,
    NES2,
    NESNSF,
    NESNSFe,
    NESRaw,
    TNES,
    UNIF,
)
