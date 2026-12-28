# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Atari 5200 ROMs.'''

import re

from typing import TYPE_CHECKING

from ..platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM, HeaderROM, convert_strip_header
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, ValidationStatus
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.format import PRIORITY_HEURISTIC
lazy from ...rom.heuristics.mos6502 import ENTRY_OPCODES, has_matches, read_vector
lazy from ...util import file_size

if TYPE_CHECKING:
    from typing import Final

    from ...types.file import ROBinary

PLATFORM: Final = Platform.ATARI_5200

CAR_HEADER_REGEX: Final = re.compile(rb'''
CART   # Magic text
.{12}  # Cartridge type, checksum, and reserved bytes
''', re.VERBOSE | re.DOTALL)

# Atari 5200 cartridge type IDs from the Atari800 CART specification, mapped to
# (description, expected raw ROM size in bytes).
_CAR_5200_TYPES: Final = frozendict({
    4: ('Standard 32 KiB', 32 * 1024),
    6: ('Two chip 16 KiB', 16 * 1024),
    7: ('Bounty Bob Strikes Back 40 KiB', 40 * 1024),
    16: ('One chip 16 KiB', 16 * 1024),
    19: ('Standard 8 KiB', 8 * 1024),
    20: ('Standard 4 KiB', 4 * 1024),
    71: ('Super Cart 64 KiB', 64 * 1024),
    72: ('Super Cart 128 KiB', 128 * 1024),
    73: ('Super Cart 256 KiB', 256 * 1024),
    74: ('Super Cart 512 KiB', 512 * 1024),
})

# Accesses with absolute addressing (STY, STA, STX, STA abs,X, STA abs,Y,
# LDY, LDA, LDX, and BIT) to the registers of GTIA ($C000-$C01F),
# ANTIC ($D400-$D40F), or POKEY ($E800-$E80F), which only exist at
# these addresses on the 5200.
_HARDWARE_ACCESS: Final = re.compile(
    rb'[\x8c\x8d\x8e\x9d\x99\xac\xad\xae\x2c](?:[\x00-\x1f]\xc0|[\x00-\x0f][\xd4\xe8])'
)

# Minimum number of hardware register accesses needed for a match.
_MIN_HARDWARE_HITS: Final = 2

# Cartridge sizes that map linearly to the end of the cartridge
# address space at $BFFF.
_LINEAR_SIZES: Final = frozenset({4 * 1024, 8 * 1024, 16 * 1024, 32 * 1024})


def _looks_like_5200(data: bytes) -> bool:
    '''Heuristically check whether data looks like an Atari 5200 ROM.

       Cartridges end with a header at $BFE8-$BFFF, whose last two
       bytes are the start address of the cartridge. This checks that
       the start address is in the cartridge address space
       ($4000-$BFFF) and holds a plausible first instruction, and that
       the code accesses the registers of the 5200 custom chips.'''
    size = len(data)

    if size not in _LINEAR_SIZES:
        return False

    start = read_vector(data, 2)

    if not 0x4000 <= start <= 0xbfff:
        return False

    # Smaller cartridges are mirrored, so the low bits of the address
    # give the offset into the dump.
    if data[start & (size - 1)] not in ENTRY_OPCODES:
        return False

    return has_matches(_HARDWARE_ACCESS, data, _MIN_HARDWARE_HITS)


def _validate_car_type(cart_type: int) -> ValidationStatus:
    '''Validate that the CAR type ID is an Atari 5200 cartridge type.'''
    if cart_type in _CAR_5200_TYPES:
        return (True, '')

    return (False, f'{cart_type} is not a recognized Atari 5200 CAR cartridge type')


def _parse_car_type_name(header: BaseHeader) -> str:
    '''Return the human-readable name for the CAR cartridge type.'''
    cart_type = header.fields.get_value(int, 'Cartridge Type ID')
    entry = _CAR_5200_TYPES.get(cart_type)
    return entry[0] if entry is not None else f'Unknown ({cart_type})'


def _parse_car_rom_size(header: BaseHeader) -> int:
    '''Return the expected ROM size in bytes for the CAR cartridge type.'''
    cart_type = header.fields.get_value(int, 'Cartridge Type ID')
    entry = _CAR_5200_TYPES.get(cart_type)
    return entry[1] if entry is not None else 0


def _validate_car_rom_size(sz: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the file payload matches the size implied by the CAR type.'''
    actual = file_size(file) - 16

    if sz == 0:
        return (False, 'Unrecognized Atari 5200 CAR cartridge type')

    if actual == sz:
        return (True, '')

    return (False, f'Header indicates {sz} bytes of ROM data, but file has {actual} bytes')


class Atari5200CARHeader(
    FixedHeader,
    name='CAR Header',
    regex=CAR_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Magic',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Cartridge Type ID',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Checksum',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
        HeaderFieldMeta(
            name='Reserved',
            type=FieldType.INTEGER,
            size=4,
            little_endian=False,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Cartridge Type ID',
            type=int,
            validator=_validate_car_type,
        ),
        HeaderDataMeta(
            name='Cartridge Type',
            parser=_parse_car_type_name,
        ),
        HeaderDataMeta(
            name='ROM Size',
            parser=_parse_car_rom_size,
            validator=_validate_car_rom_size,
        ),
        HeaderDataMeta(
            name='Checksum',
            type=int,
        ),
    ),
):
    '''Class for Atari 5200 CAR cartridge headers.'''
    __slots__ = ()


class Atari5200CAR(
    HeaderROM,
    name='Atari 5200 Cartridge Dump with CAR header',
    id='atari-5200-car',
    aliases=frozenset({
        'a5200-car',
        'atari-supersystem-car',
    }),
    file_extensions=frozenset({
        '.car',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    copier_header=Atari5200CARHeader,
    canonical_extension='.a52',
    file_size=FileSizeConstraint(
        minimum=16 + 4 * 1024,
        maximum=16 + 1024 * 1024,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari 5200 cartridge dumps in CAR format.

       CAR images start with a 16-byte header containing the ASCII
       `CART` signature, a big-endian 32-bit Atari 5200 cartridge type
       ID, a 32-bit ROM checksum, and 4 reserved bytes, followed by the
       raw cartridge ROM data.'''
    __slots__ = ()


class Atari5200Headerless(
    FlatROM,
    name='Atari 5200 Cartridge Dump without headers',
    id='atari-5200-raw',
    priority=PRIORITY_HEURISTIC,
    aliases=frozenset({
        'a5200-raw',
        'atari-supersystem-raw',
    }),
    file_extensions=frozenset({
        '.a52',
        '.bin',
    }),
    preferred_extension='.a52',
    platform=PLATFORM,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(
        minimum=1024,
        maximum=1024 * 1024,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'atari-5200-car': convert_strip_header,
    }),
):
    '''Class for Atari 5200 format ROMs without CAR headers.

       Atari 5200 ROMs are functionally just raw code dumps with little
       to no recognizable structure.

       Most ROMs will be an exact power of two multiple of 1024 bytes,
       but this is not a hard requirement.

       Files with a matching extension are additionally checked
       heuristically for linearly mapped 4, 8, 16, and 32 KiB ROMs,
       reporting FormatMatch.HEURISTIC_MATCH if the check passes.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[Atari5200Headerless], file: ROBinary, size: int) -> bool:
        return _looks_like_5200(file.read(size))


ATARI_5200: Final = CompoundROMFormat(
    name='Atari 5200 Cartridge Dump',
    id='atari-5200',
    aliases=frozenset({
        'a5200',
        'atari-supersystem',
    }),
    platform=PLATFORM,
    formats=(
        Atari5200CAR,
        Atari5200Headerless,
    ),
)


def __getattr__(name: str) -> CompoundROMFormat:
    '''Preserve the original public format name.'''
    if name == 'Atari5200':
        return ATARI_5200

    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')


#: The formats provided by this module.
FORMATS: Final = (
    ATARI_5200,
    Atari5200CAR,
    Atari5200Headerless,
)
