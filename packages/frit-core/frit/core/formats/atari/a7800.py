# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format class for Atari 7800 ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'enum',
    'frit.core.formats._helpers.mos6502',
    'frit.core.formats._platform',
    'frit.core.rom.base',
    'frit.core.rom.convert',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'frit.core.rom.header.core',
    'frit.core.rom.header.data',
    'frit.core.rom.header.fields',
    'frit.core.util',
    're',
    'typing',
)

import re

from enum import Enum
from typing import TYPE_CHECKING

from .._helpers.mos6502 import ABS_STORE, ENTRY_OPCODES, ZP_STORE, has_matches, read_vector
from .._platform import Platform
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia
from ...rom.convert import ROMConverter
from ...rom.flat import FlatROM, HeaderROM, convert_strip_header
from ...rom.hash import LibRetroCRC, RAFullMD5, RAHeaderlessMD5
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, ValidationStatus, parse_ascii, validate_not_unknown, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...util import file_size

if TYPE_CHECKING:
    from typing import Final, Self

    from ...types.file import ROBinary

A78_HEADER_REGEX: Final = re.compile(rb'''
.                                # Header version
ATARI7800[ \0]{7}                # Atari 7800 magic text
[ -~]+\0+                        # Cartridge title
.{10}                            # Various header fields
\0{4}                            # Reserved area
.{7}                             # v4+ header fields
\0{30}                           # Reserved area
ACTUAL\ CART\ DATA\ STARTS\ HERE # Header end magic text
''', re.VERBOSE | re.DOTALL)

# Stores to the MARIA CTRL ($3C), DPPH ($2C), and DPPL ($30)
# registers, which every 7800 program uses to set up the display.
_MARIA_STORE: Final = re.compile(
    ZP_STORE + rb'[\x2c\x30\x3c]|' + ABS_STORE + rb'[\x2c\x30\x3c]\x00'
)

# Minimum number of MARIA register stores needed for a match.
_MIN_MARIA_HITS: Final = 2

# Largest ROM that maps linearly to the end of the address space. Larger
# ROMs are bank switched, with only the last 16 KiB fixed at $C000.
_LINEAR_MAX: Final = 48 * 1024
_FIXED_BANK: Final = 16 * 1024


def _looks_like_7800(data: bytes) -> bool:
    '''Heuristically check whether data looks like an Atari 7800 ROM without a header.

       This checks that the reset vector at $FFFC points into the part
       of the ROM that is mapped at power on and holds a plausible
       first instruction, and that the code stores to the MARIA display
       registers.'''
    size = len(data)
    window = size if size <= _LINEAR_MAX else _FIXED_BANK
    vector = read_vector(data, 4)

    if vector < 0x10000 - window:
        return False

    if data[size - (0x10000 - vector)] not in ENTRY_OPCODES:
        return False

    return has_matches(_MARIA_STORE, data, _MIN_MARIA_HITS)


class A78Mapper(Enum):
    '''Enumerable of recognized A78 Mappers'''
    __slots__ = ()
    Linear = 0x00
    SuperGame = 0x01
    Activision = 0x02
    Absolute = 0x03
    Souper = 0x04

    def __str__(self: Self) -> str:
        return self.name


def _validate_header_version(b: int) -> ValidationStatus:
    '''Validate the header version.'''
    if b in {1, 3, 4}:
        return (True, '')

    return (False, f'{b} is not a recognized A78 header version')


def _a78_validate_rom_size(sz: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the ROM size field.'''
    if sz == 0:
        return (False, 'Header indicates zero ROM size')

    actual = file_size(file) - 128

    if sz == actual:
        return (True, '')

    return (False, f'Actual ROM size {actual}')


def _parse_tv_type(header: BaseHeader) -> str:
    '''Parse the TV type byte.'''
    ret = ''
    b = header.fields.get_value(int, 'TV Type')

    if b in range(0, 8):
        ret = 'PAL' if bool(b & 0x1) else 'NTSC'

        if bool(b & 0x2):
            ret += ', composite'
        else:
            ret += ', component'

        if bool(b & 0x4):
            ret += ', multi-region'
        else:
            ret += ', single-region'
    else:
        ret = f'Unknown ({b})'

    return ret


def _parse_v4_mapper(header: BaseHeader) -> A78Mapper | str | None:
    '''Parse the v4+ mapper type byte.'''
    if header.fields.get_value(int, 'Header Version') < 4:
        return None

    mapper = header.fields.get_value(int, 'v4+ Mapper')

    if mapper in A78Mapper:
        return A78Mapper(mapper)

    return f'Unknown ({mapper})'


def _parse_v4_mapper_options(header: BaseHeader) -> str | None:
    '''Parse the v4+ mapper options byte.'''
    if header.fields.get_value(int, 'Header Version') < 4:
        return None

    mapper = header.fields.get_value(int, 'v4+ Mapper')
    mapper_opts = header.fields.get_value(int, 'v4+ Mapper Options')

    opts = []

    match mapper:
        case 0x00:
            if bool(mapper_opts & 0x80):
                opts.append('Bankset ROM')

            match mapper_opts & 0x03:
                case 0x01:
                    opts.append('16 KiB RAM at 0x4000')
                case 0x02:
                    opts.append('8 KiB EXRAM/A8 at 0x4000')
                case 0x03:
                    opts.append('32K EXRAM/M2 at 0x4000')
        case 0x01:
            if bool(mapper_opts & 0x80):
                opts.append('Bankset ROM')

            match mapper_opts & 0x07:
                case 0x01:
                    opts.append('16 KiB RAM at 0x4000')
                case 0x02:
                    opts.append('8 KiB EXRAM/A8 at 0x4000')
                case 0x03:
                    opts.append('32K EXRAM/M2 at 0x4000')
                case 0x04:
                    opts.append('EXROM at 0x4000')
                case 0x05:
                    opts.append('EXFIX at 0x4000')
                case 0x06:
                    opts.append('32K EXRAM/X2 at 0x4000')
        case _:
            return None

    return ', '.join(opts)


def _parse_v4_audio(header: BaseHeader) -> str | None:
    '''Parse the v4+ audio data.'''
    if header.fields.get_value(int, 'Header Version') < 4:
        return None

    opts = []
    audio = header.fields.get_value(int, 'v4+ Audio')
    v = audio & 0x3f

    match v & 0x07:
        case 0x0:
            pass
        case 0x1:
            opts.append('POKEY at 0x440')
        case 0x2:
            opts.append('POKEY at 0x450')
        case 0x3:
            opts.append('POKEY at 0x450 and 0x440')
        case 0x4:
            opts.append('POKEY at 0x800')
        case 0x5:
            opts.append('POKEY at 0x4000')
        case _:
            opts.append('POKEY at unknown address')

    if bool(v & 0x08):
        opts.append('YM2151 at 0x460')

    if bool(v & 0x10):
        opts.append('COVOX at 0x430')

    if bool(v & 0x20):
        opts.append('ADPCM Audio Stream at 0x420')

    if audio ^ v:
        opts.append('Unknown Audio Device')

    if not opts:
        return None

    return ', '.join(opts)


def _parse_v4_interrupt(header: BaseHeader) -> str | None:
    '''Parse the v4+ interrupt data.'''
    if header.fields.get_value(int, 'Header Version') < 4:
        return None

    opts = []
    interrupts = header.fields.get_value(int, 'v4+ Interrupt')
    v = interrupts & 0x7

    if bool(v & 0x1):
        opts.append('POKEY 1 (at 0x450, 0x800, or 0x4000)')

    if bool(v & 0x2):
        opts.append('POKEY 2 (at 0x440)')

    if bool(v & 0x4):
        opts.append('YM2151')

    if interrupts ^ v:
        opts.append('Unknown Interrupt')

    if not opts:
        return None

    return ', '.join(opts)


class A78Header(
    FixedHeader,
    name='A78 file header',
    regex=A78_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Header Version',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='ATARI7800 Magic Text',
            type=FieldType.FIXED_STRING,
            size=16,
        ),
        HeaderFieldMeta(
            name='Cart Title',
            type=FieldType.FIXED_STRING,
            size=32,
        ),
        HeaderFieldMeta(
            name='ROM Size',
            type=FieldType.INTEGER,
            size=4,
        ),
        HeaderFieldMeta(
            name='Cart Type',
            type=FieldType.INTEGER,
            size=2,
        ),
        HeaderFieldMeta(
            name='Controller 1 Type',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Controller 2 Type',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='TV Type',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Save Device',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Reserved 1',
            type=FieldType.FIXED_STRING,
            size=4,
        ),
        HeaderFieldMeta(
            name='Slot Passthrough Device',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='v4+ Mapper',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='v4+ Mapper Options',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='v4+ Audio',
            type=FieldType.INTEGER,
            size=2,
        ),
        HeaderFieldMeta(
            name='v4+ Interrupt',
            type=FieldType.INTEGER,
            size=2,
        ),
        HeaderFieldMeta(
            name='Reserved 2',
            type=FieldType.FIXED_STRING,
            size=30,
        ),
        HeaderFieldMeta(
            name='Header End Magic Text',
            type=FieldType.FIXED_STRING,
            size=28,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Header Version',
            validator=_validate_header_version,
        ),
        HeaderDataMeta(
            name='ATARI7800 Magic Text',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Cart Title',
            parser=parse_ascii('Cart Title'),
        ),
        HeaderDataMeta(
            name='ROM Size',
            validator=_a78_validate_rom_size,
            size_check=True,
        ),
        HeaderDataMeta(
            name='Cart Type',
            type=int,
        ),
        HeaderDataMeta(
            name='Controller 1 Type',
            type=int,
        ),
        HeaderDataMeta(
            name='Controller 2 Type',
            type=int,
        ),
        HeaderDataMeta(
            name='TV Type',
            parser=_parse_tv_type,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='Save Device',
            type=int,
        ),
        HeaderDataMeta(
            name='Slot Passthrough Device',
            type=int,
        ),
        HeaderDataMeta(
            name='v4+ Mapper',
            parser=_parse_v4_mapper,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='v4+ Mapper Options',
            parser=_parse_v4_mapper_options,
        ),
        HeaderDataMeta(
            name='v4+ Audio',
            parser=_parse_v4_audio,
        ),
        HeaderDataMeta(
            name='v4+ Interrupt',
            parser=_parse_v4_interrupt,
        ),
        HeaderDataMeta(
            name='Header End Magic Text',
            validator=validate_via_header_regex,
            must_validate=True,
        ),
    ),
):
    '''Class for Atari 7800 ROM headers.

       The header itself is a fixed 128 byte block of binary data found
       at the beginning of many Atari 7800 ROMs.

       This class validates the following aspects of the header:

       - The requisite magic numbers at offsets 0x01 and 0x64 are present and correct.

       This class supports version 1, 3, and 4 headers.'''
    __slots__ = ()


class A78RAHash(
    RAHeaderlessMD5,
    header_size=A78Header.META.size,
    header_regex=re.compile(b'(?s).ATARI7800')
):
    '''Atari 7800 RetroAchievements hash.

       RA looks for the exact ASCII string 'ATARI7800' starting at offset
       0x01 within the file. If found it skips the first 128 bytes,
       if not it hashes the whole file.'''
    __slots__ = ()


class Atari7800Headered(
    HeaderROM,
    name='Atari 7800 Cartridge Dump with A78 Header',
    id='atari-7800-a78',
    aliases=frozenset({
        'a7800-a78',
        'atari-prosystem-a78',
    }),
    file_extensions=frozenset({
            '.a78',
            '.bin',
        }),
    platform=Platform.ATARI_7800,
    media_types=(ROMMedia.CARTRIDGE,),
    copier_header=A78Header,
    file_size=FileSizeConstraint(
        minimum=(4 * 1024) + 128,
        maximum=(1024 * 1024) + 128,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Atari 7800 format ROMs with A78 Headers.

       Many (but not all) Atari 7800 ROMs have a 128 byte header with a
       specific structure, which includes information about the cartridge
       type, supported controllers, and numerous other things an emulator
       needs to know to run the ROM.'''
    __slots__ = ()


class Atari7800Headerless(
    FlatROM,
    name='Atari 7800 Cartridge Dump without headers',
    id='atari-7800-raw',
    aliases=frozenset({
        'a7800-raw',
        'atari-prosystem-raw',
    }),
    file_extensions=Atari7800Headered.META.file_extensions,
    platform=Atari7800Headered.META.platform,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(
        minimum=4 * 1024,
        maximum=1024 * 1024,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'atari-7800-a78': convert_strip_header,
    }),
):
    '''Class for Atari 7800 format ROMs without A78 headers.

       These are functionally just raw code dumps with little to no
       recognizable structure.

       Files with a matching extension are additionally checked
       heuristically for linearly mapped ROMs of up to 48 KiB and for
       larger bank switched ROMs with a fixed last bank, reporting
       FormatMatch.HEURISTIC_MATCH if the check passes.'''
    __slots__ = ()

    @classmethod
    def _heuristic_match(cls: type[Atari7800Headerless], file: ROBinary, size: int) -> bool:
        return _looks_like_7800(file.read(size))


ATARI_7800: Final = CompoundROMFormat(
    name='Atari 7800 Cartridge Dump',
    id='atari-7800',
    aliases=frozenset({
        'a7800',
        'atari-prosystem',
    }),
    platform=Platform.ATARI_7800,
    formats=(
        Atari7800Headered,
        Atari7800Headerless,
    ),
)


def __getattr__(name: str) -> CompoundROMFormat:
    '''Preserve the original public format name.'''
    if name == 'Atari7800':
        return ATARI_7800

    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
