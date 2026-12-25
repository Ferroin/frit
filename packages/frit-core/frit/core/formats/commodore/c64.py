# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Commodore 64 cartridges.'''

import re

from typing import TYPE_CHECKING

from ._crt import (
    C64_SIGNATURE,
    CHIP_HEADER_SIZE,
    HEADER_SIZE,
    CRTCartridge,
    contiguous_chips,
    header_data,
    header_fields,
    header_regex,
    read_chips_data,
    read_patched,
    write_crt,
)
from ..platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta
lazy from ...util import new_output

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Final

    from ...rom.base import ROM
    from ...rom.header.core import BaseHeader

PLATFORM: Final = Platform.COMMODORE_64

#: C64 CRT hardware types from the CRT chapter of the VICE file formats specification.
C64_HARDWARE_TYPES: Final = frozendict({
    0: 'Generic cartridge',
    1: 'Action Replay',
    2: 'KCS Power Cartridge',
    3: 'Final Cartridge III',
    4: "Simons' BASIC",
    5: 'Ocean type 1',
    6: 'Expert Cartridge',
    7: 'Fun Play, Power Play',
    8: 'Super Games',
    9: 'Atomic Power',
    10: 'Epyx Fastload',
    11: 'Westermann Learning',
    12: 'Rex Utility',
    13: 'Final Cartridge I',
    14: 'Magic Formel',
    15: 'C64 Game System, System 3',
    16: 'Warp Speed',
    17: 'Dinamic',
    18: 'Zaxxon, Super Zaxxon (SEGA)',
    19: 'Magic Desk, Domark, HES Australia',
    20: 'Super Snapshot V5',
    21: 'Comal-80',
    22: 'Structured BASIC',
    23: 'Ross',
    24: 'Dela EP64',
    25: 'Dela EP7x8',
    26: 'Dela EP256',
    27: 'Rex EP256',
    28: 'Mikro Assembler',
    29: 'Final Cartridge Plus',
    30: 'Action Replay 4',
    31: 'Stardos',
    32: 'EasyFlash',
    33: 'EasyFlash Xbank',
    34: 'Capture',
    35: 'Action Replay 3',
    36: 'Retro Replay',
    37: 'MMC64',
    38: 'MMC Replay',
    39: 'IDE64',
    40: 'Super Snapshot V4',
    41: 'IEEE-488',
    42: 'Game Killer',
    43: 'Prophet64',
    44: 'EXOS',
    45: 'Freeze Frame',
    46: 'Freeze Machine',
    47: 'Snapshot64',
    48: 'Super Explode V5.0',
    49: 'Magic Voice',
    50: 'Action Replay 2',
    51: 'MACH 5',
    52: 'Diashow-Maker',
    53: 'Pagefox',
    54: 'Kingsoft',
    55: 'Silverrock 128K Cartridge',
    56: 'Formel 64',
    57: 'RGCD',
    58: 'RR-Net MK3',
    59: 'EasyCalc',
    60: 'GMod2',
    61: 'MAX Basic',
    62: 'GMod3',
    63: 'ZIPP-CODE 48',
    64: 'Blackbox V8',
    65: 'Blackbox V3',
    66: 'Blackbox V4',
    67: 'REX RAM-Floppy',
    68: 'BIS-Plus',
    69: 'SD-BOX',
    70: 'MultiMAX',
    71: 'Blackbox V9',
    72: 'Lt. Kernal Host Adaptor',
    73: 'RAMLink',
    74: 'H.E.R.O. (Drean)',
    75: 'IEEE Flash! 64',
    76: 'Turtle Graphics II',
    77: 'Freeze Frame MK2',
    78: 'Partner 64',
    79: 'Hyper-BASIC',
    80: 'Universal Cartridge 1',
    81: 'Universal Cartridge 1.5',
    82: 'Universal Cartridge 2',
    83: 'BMP Data Turbo 2000',
    84: 'Profi-DOS',
    85: 'Magic Desk 16',
    86: 'Protovision Megabyter',
})

#: Memory configurations selected by the EXROM and GAME lines, keyed by (EXROM, GAME).
_C64_MODES: Final = frozendict({
    (0, 0): '16K game',
    (0, 1): '8K game',
    (1, 0): 'Ultimax',
    (1, 1): 'RAM/off',
})


def _parse_mode(header: BaseHeader) -> str:
    '''Return the startup memory configuration selected by the EXROM and GAME lines.'''
    lines = (header.fields.get_value(int, 'EXROM Line'), header.fields.get_value(int, 'GAME Line'))
    return _C64_MODES.get((min(lines[0], 1), min(lines[1], 1)), 'Unknown')


#: Size of one ROML or ROMH bank of a standard cartridge.
_BANK_SIZE: Final = 0x2000

#: The `CBM80` autostart signature in PETSCII, which the KERNAL checks for at $8004 when the system starts.
CBM80: Final = b'\xc3\xc2\xcd80'


def _convert_raw_to_crt(source: ROM, target: Path) -> None:
    '''Wrap a raw 8 KiB or 16 KiB cartridge dump in a generic C64 CRT image starting in 8K or 16K game mode.'''
    data = read_patched(source)
    write_crt(target, C64_SIGNATURE, ((0, 0x8000, data),), version=0x0100, game=int(len(data) == _BANK_SIZE))


def _convert_crt_to_raw(source: ROM, target: Path) -> None:
    '''Extract the ROM of a generic 8 KiB or 16 KiB C64 CRT image mapped from $8000 with the CBM80 signature.'''
    data = read_chips_data(source, contiguous_chips(source, 0x8000, (_BANK_SIZE, 2 * _BANK_SIZE)))
    if data[0x4:0x9] != CBM80:
        raise ValueError('CRT image does not hold the CBM80 autostart signature')
    with new_output(target) as out:
        out.write(data)


class C64CRTHeader(
    FixedHeader,
    name='CRT Header',
    regex=header_regex(C64_SIGNATURE),
    required=True,
    fields=header_fields(),
    data=(
        *header_data(C64_HARDWARE_TYPES),
        HeaderDataMeta(name='EXROM Line', type=int),
        HeaderDataMeta(name='GAME Line', type=int),
        HeaderDataMeta(name='Startup Mode', parser=_parse_mode),
    ),
):
    '''Class for the header of C64 CRT cartridge images.'''
    __slots__ = ()


class C64CRT(
    CRTCartridge,
    name='Commodore 64 Cartridge Image in CRT Format',
    id='commodore-c64-crt',
    file_extensions=frozenset({
        '.crt',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(C64CRTHeader,),
    file_size=FileSizeConstraint(
        minimum=HEADER_SIZE + CHIP_HEADER_SIZE,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'commodore-c64-raw': _convert_raw_to_crt,
    }),
):
    '''Class for Commodore 64 cartridge images in the VICE CRT format.

       Images start with a header holding the `C64 CARTRIDGE` signature, the
       hardware type, and the EXROM and GAME line states, followed by CHIP
       packets holding the ROM banks of the cartridge.'''
    __slots__ = ()


_RAW_HEADER_REGEX: Final = re.compile(rb'.{4}' + re.escape(CBM80), re.DOTALL)


class C64RawHeader(
    FixedHeader,
    name='Autostart Header',
    regex=_RAW_HEADER_REGEX,
    required=True,
    fields=(
        HeaderFieldMeta(name='Cold Start Vector', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Warm Start Vector', type=FieldType.INTEGER, size=2, little_endian=True),
        HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=5),
    ),
    data=(
        HeaderDataMeta(name='Cold Start Vector', type=int),
        HeaderDataMeta(name='Warm Start Vector', type=int),
    ),
):
    '''Class for the autostart header at the start of the ROML bank of a C64 cartridge.'''
    __slots__ = ()


class C64Raw(
    FlatROM,
    name='Commodore 64 Raw Cartridge Dump',
    id='commodore-c64-raw',
    file_extensions=frozenset({
        '.bin',
        '.rom',
    }),
    preferred_extension='.bin',
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(C64RawHeader,),
    file_size=FileSizeConstraint(
        minimum=_BANK_SIZE,
        maximum=2 * _BANK_SIZE,
        alignment=_BANK_SIZE,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'commodore-c64-crt': _convert_crt_to_raw,
    }),
):
    '''Class for headerless dumps of standard 8 KiB and 16 KiB Commodore 64 cartridges.

       The ROM is mapped from $8000 and must start with the cold and warm start
       vectors followed by the `CBM80` autostart signature.'''
    __slots__ = ()


COMMODORE_64: Final = CompoundROMFormat(
    name='Commodore 64 ROM',
    id='commodore-c64',
    aliases=frozenset(),
    platform=PLATFORM,
    formats=(
        C64CRT,
        C64Raw,
    ),
)

#: The formats provided by this module.
FORMATS: Final = (
    COMMODORE_64,
    C64CRT,
    C64Raw,
)
