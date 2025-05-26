# Copyright (c) 2025 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format class for Atari 7800 ROMs.'''

from __future__ import annotations

import re

from typing import TYPE_CHECKING, Final, cast

from ..base import BaseROM, CompoundROMFormat, FlatHeaderROM, FormatConverter, FormatInfo, LibretroCRC, RAHeaderlessMD5, convert_strip_header
from ..header import (FixedHeaderFieldMeta, FixedHeaderMeta, HeaderDataMeta, HeaderFieldMap,
                      ROMHeader, parse_decode, simple_parser, validate_via_header_regex)
from ...util import file_size

if TYPE_CHECKING:
    from ...types.file import ROBinaryFile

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


def _validate_header_version(b: int, _data: bytes, _offset: int, _file: ROBinaryFile) -> tuple[bool, str]:
    '''Validate the header version.'''
    if b in {1, 3, 4}:
        return (True, '')

    return (False, f'{b} is not a recognized A78 header version')


def _a78_validate_rom_size(sz: int, _data: bytes, _offset: int, file: ROBinaryFile) -> tuple[bool, str]:
    '''Validate the ROM size field.'''
    if sz == 0:
        return (False, 'Header indicates zero ROM size')

    actual = file_size(file) - 128

    if sz == actual:
        return (True, '')

    return (False, f'Actual ROM size {actual}')


@simple_parser
def _parse_tv_type(fields: HeaderFieldMap) -> str:
    '''Parse the TV type byte.'''
    ret = ''
    b = cast(int, fields['TV Type'])

    if b in range(0, 8):
        if bool(b & 0x1):
            ret = 'PAL'
        else:
            ret = 'NTSC'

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


@simple_parser
def _parse_v4_mapper(fields: HeaderFieldMap) -> str | None:
    '''Parse the v4+ mapper type byte.'''
    assert isinstance(fields['Header Version'], int)
    assert isinstance(fields['v4+ Mapper'], int)

    if fields['Header Version'] < 4:
        return None

    match fields['v4+ Mapper']:
        case 0x00:
            return 'Linear'
        case 0x01:
            return 'SuperGame'
        case 0x02:
            return 'Activision'
        case 0x03:
            return 'Absolute'
        case 0x04:
            return 'Souper'
        case _:
            return f'Unknown ({fields["v4 Mapper"]})'  # type: ignore


@simple_parser
def _parse_v4_mapper_options(fields: HeaderFieldMap) -> str | None:
    '''Parse the v4+ mapper options byte.'''
    assert isinstance(fields['Header Version'], int)
    assert isinstance(fields['v4+ Mapper'], int)
    assert isinstance(fields['v4+ Mapper Options'], int)

    if fields['Header Version'] < 4:
        return None

    opts: list[str] = []

    match fields['v4+ Mapper']:
        case 0x00:
            if bool(fields['v4+ Mapper Options'] & 0x80):
                opts.append('Bankset ROM')

            match fields['v4+ Mapper Options'] & 0x03:
                case 0x01:
                    opts.append('16 KiB RAM at 0x4000')
                case 0x02:
                    opts.append('8 KiB EXRAM/A8 at 0x4000')
                case 0x03:
                    opts.append('32K EXRAM/M2 at 0x4000')
        case 0x01:
            if bool(fields['v4+ Mapper Options'] & 0x80):
                opts.append('Bankset ROM')

            match fields['v4+ Mapper Options'] & 0x07:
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


@simple_parser
def _parse_v4_audio(fields: HeaderFieldMap) -> str | None:
    '''Parse the v4+ audio data.'''
    assert isinstance(fields['Header Version'], int)
    assert isinstance(fields['v4+ Audio'], int)

    if fields['Header Version'] < 4:
        return None

    opts: list[str] = []

    v = fields['v4+ Audio'] & 0x1f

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

    if fields['v4+ Audio'] ^ v:
        opts.append('Unknown Audio Device')

    if not opts:
        return None

    return ', '.join(opts)


@simple_parser
def _parse_v4_interrupt(fields: HeaderFieldMap) -> str | None:
    '''Parse the v4+ interrupt data.'''
    assert isinstance(fields['Header Version'], int)
    assert isinstance(fields['v4+ Interrupt'], int)

    if fields['Header Version'] < 4:
        return None

    opts: list[str] = []

    v = fields['v4+ Interrupt'] & 0x7

    if bool(v & 0x1):
        opts.append('POKEY 1 (at 0x450, 0x800, or 0x4000)')

    if bool(v & 0x2):
        opts.append('POKEY 2 (at 0x440)')

    if bool(v & 0x4):
        opts.append('YM2151')

    if fields['v4+ Interrupt'] ^ v:
        opts.append('Unknown Interrupt')

    if not opts:
        return None

    return ', '.join(opts)


class A78Header(ROMHeader):
    '''Class for Atari 7800 ROM headers.

       The header itself is a fixed 128 byte block of binary data found
       at the beginning of many Atari 7800 ROMs.

       This class validates the following aspects of the header:

       - The requisite magic numbers at offsets 0x01 and 0x64 are present and correct.

       This class supports version 1, 3, and 4 headers.'''
    META = FixedHeaderMeta(
        name='A78 file header',
        regex=A78_HEADER_REGEX,
        offset=0,
        little_endian=False,
        required=True,
        fields=(
            FixedHeaderFieldMeta(
                name='Header Version',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='ATARI7800 Magic Text',
                fmt='16s',
            ),
            FixedHeaderFieldMeta(
                name='Cart Title',
                fmt='32s',
            ),
            FixedHeaderFieldMeta(
                name='ROM Size',
                fmt='I',
            ),
            FixedHeaderFieldMeta(
                name='Cart Type',
                fmt='H',
            ),
            FixedHeaderFieldMeta(
                name='Controller 1 Type',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='Controller 2 Type',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='TV Type',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='Save Device',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='Reserved 1',
                fmt='4s',
            ),
            FixedHeaderFieldMeta(
                name='Slot Passthrough Device',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='v4+ Mapper',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='v4+ Mapper Options',
                fmt='B',
            ),
            FixedHeaderFieldMeta(
                name='v4+ Audio',
                fmt='H',
            ),
            FixedHeaderFieldMeta(
                name='v4+ Interrupt',
                fmt='H',
            ),
            FixedHeaderFieldMeta(
                name='Reserved 2',
                fmt='30s',
            ),
            FixedHeaderFieldMeta(
                name='Header End Magic Text',
                fmt='28s',
            ),
        ),
        data=(
            HeaderDataMeta(
                name='Header Version',
                validate=_validate_header_version,
            ),
            HeaderDataMeta(
                name='ATARI7800 Magic Text',
                validate=validate_via_header_regex,
                must_validate=True,
            ),
            HeaderDataMeta(
                name='Cart Title',
                parse=parse_decode('ascii', 'Cart Title'),
            ),
            HeaderDataMeta(
                name='ROM Size',
                validate=_a78_validate_rom_size,
            ),
            HeaderDataMeta(
                name='Cart Type',
            ),
            HeaderDataMeta(
                name='Controller 1 Type',
            ),
            HeaderDataMeta(
                name='Controller 2 Type',
            ),
            HeaderDataMeta(
                name='TV Type',
                parse=_parse_tv_type,
            ),
            HeaderDataMeta(
                name='Save Device',
            ),
            HeaderDataMeta(
                name='Slot Passthrough Device',
            ),
            HeaderDataMeta(
                name='v4+ Mapper',
                parse=_parse_v4_mapper,
            ),
            HeaderDataMeta(
                name='v4+ Mapper Options',
                parse=_parse_v4_mapper_options,
            ),
            HeaderDataMeta(
                name='v4+ Audio',
                parse=_parse_v4_audio,
            ),
            HeaderDataMeta(
                name='v4+ Interrupt',
                parse=_parse_v4_interrupt,
            ),
            HeaderDataMeta(
                name='Header End Magic Text',
                validate=validate_via_header_regex,
                must_validate=True,
            ),
        ),
    )


class A78RAHash(RAHeaderlessMD5):
    '''Atari 7800 RetroAchievements hash.

       RA looks for the exact ASCII string 'ATARI7800' starting at offset
       0x01 within the file. If found it skips the first 128 bytes,
       if not it hashes the whole file.'''
    HEADER_SIZE = A78Header.META.size
    HEADER_REGEX = re.compile(b'(?s).ATARI7800')


class Atari7800Headered(FlatHeaderROM):
    '''Class for Atari 7800 format ROMs with A78 Headers.

       Many (but not all) Atari 7800 ROMs have a 128 byte header with a
       specific structure, which includes information about the cartridge
       type, supported controllers, and numerous other things an emulator
       needs to know to run the ROM.'''
    META = FormatInfo(
        name='Atari 7800 Cartridge Dump with A78 Header',
        id='atari-7800-a78',
        aliases=frozenset({
            'atari-prosystem-a78',
        }),
        file_extensions=frozenset({'.a78'}),
        preferred_file_extension='.a78',
        bin_valid=True,
        platform='Atari 7800',
        headers=(
            A78Header,
        ),
        ra_hash=A78RAHash,
        lr_crc=LibretroCRC,
    )


class Atari7800Headerless(BaseROM):
    '''Class for Atari 7800 format ROMs without A78 headers.

       These are functionally just raw code dumps with little to no
       recognizable structure.'''
    META = FormatInfo(
        name='Atari 7800 Catridge Dump without headers',
        id='atari-7800-raw',
        aliases=frozenset({
            'atari-prosystem-raw',
        }),
        file_extensions=Atari7800Headered.META.file_extensions,
        preferred_file_extension=Atari7800Headered.META.preferred_file_extension,
        bin_valid=Atari7800Headered.META.bin_valid,
        platform=Atari7800Headered.META.platform,
        ra_hash=A78RAHash,
        lr_crc=LibretroCRC,
        converter=FormatConverter({
            'atari-7800-a78': convert_strip_header(A78Header),
        }),
    )


Atari7800: Final = CompoundROMFormat(
    name='Atari 7800 Cartridge Dump',
    id='atari-7800',
    aliases=frozenset({
        'a7800',
        'atari-prosystem',
    }),
    preferred_file_extension='.a78',
    platform='Atari 7800',
    formats=(
        Atari7800Headered,
        Atari7800Headerless,
    ),
)
