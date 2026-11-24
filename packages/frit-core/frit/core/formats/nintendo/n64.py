# Copyright (c) 2025-2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for Nintendo 64 ROMs.

   There are three extant formats for N64 ROM images:

   - Native, commonly referred to as ‘big endian’. Uses the same
     byte ordering that the CPU in the N64 actually sees for the
     cartridge data. Conventionally uses the extension `.z64`, though
     there are a small number of misnamed ROMs in this format with a
     `.n64` extension.
   - 32-bit little-endian, commonly referred to as ‘little
     endian’. Uses the format of the data as presented by some early,
     questionably designed, cartridge dump systems. Conventionally uses
     the `.n64` extension.
   - 16-bit little-endian, commonly referred to as ‘byte
     swapped’. Uses the same byte ordering as the data was typically
     stored on the ROM chips in an N64 cartridge. Conventionally uses
     the `.v64` extension, though No-Intro databases use the `.n64`
     extension instead.

   frit supports all three formats, as do many (but not all) Nintendo
   64 emulators. The few N64 emulators that do not support all formats
   _usually_ only support the native format, and given that this is the
   format that software on the N64 platform itself sees it’s generally
   considered the canonical form of any given ROM.

   This does not apply to 64DD disk images, which are always native (big endian).'''

import logging
import re

from enum import StrEnum
from typing import TYPE_CHECKING, Final, Self, cast
lazy import hashlib
lazy import os
lazy import struct
lazy import zlib

from .._platform import Platform
from ...file.patch import DEFAULT_LIMITS
from ...rom.base import CompoundROMFormat, FileSizeConstraint, ROMMedia
from ...rom.convert import ROMConverter, convert_byte_order
from ...rom.flat import FlatROM
from ...rom.hash import FullHash, LibRetroCRC, RAFullMD5
from ...rom.header.core import BaseHeader, FixedHeader, VariableHeader
from ...rom.header.data import HeaderDataMeta, ValidationStatus, parse_decode, parse_direct, validate_not_unknown, validate_via_header_regex
from ...rom.header.fields import CompoundFieldMeta, CompoundFieldType, FieldType, HeaderFieldMeta
from ...rom.magnetic import MagneticMedia, MagneticROM, _MagneticROMMeta
from ...types.cache import Cache
lazy from ._n64dd import _probe as _probe_dd_disk, open_mfs
lazy from ...file import FileObjectInfo, FileSource, file_source, open_file
lazy from ...rom.header.exceptions import BadHeader
lazy from ...struct import CompoundData, byte_order_transform
lazy from ...types.format import FormatMatch
lazy from ...util import file_size, has_extension, stream_lock

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence
    from pathlib import Path
    from typing import Any

    from ._n64dd import MFSImage
    from ...file.patch import Patch, PatchLimits
    from ...types.file import ROBinary

_LOGGER: Final = logging.getLogger(__name__)

_N64_CHECKSUM_CACHE: Final[Cache[tuple[FileSource, N64CIC], int]] = Cache(maxsize=256)

N64_BE_HEADER_REGEX: Final = re.compile(rb'''
\x80...           # PI BSD DOM1 config flags
...[\x0F\x5F\xAF] # Clock rate
.{4}              # Boot address
.{4}              # libultra version
.{8}              # Checksum
.{8}              # Reserved
.{20}             # Game title
.{7}              # Reserved
[NDCEZ]           # Game code: Category code
[A-Za-z0-9]{2}    # Game code: Unique code
[\0A-LNPSUW-Z]    # Game code: Region code
.                 # ROM version
.{4032}           # IPL3 code
''', re.VERBOSE | re.DOTALL)

N64_LE_HEADER_REGEX: Final = re.compile(rb'''
\x40\x12\x37\x80  # PI BSD DOM1 config flags
[\x0F\x5F\xAF]... # Clock rate
.{4}              # Boot address
.{4}              # libultra version
.{8}              # Checksum
.{8}              # Reserved
.{20}             # Game title
.{4}              # Reserved
[NDCEZ]           # Game code: Category code
.{3}              # Reserved
.                 # ROM version
[\0A-LNPSUW-Z]    # Game code: Region code
[A-Za-z0-9]{2}    # Game code: Unique code
.{4032}           # IPL3 code
''', re.VERBOSE | re.DOTALL)

N64_BS_HEADER_REGEX: Final = re.compile(rb'''
\x37\x80\x40\x12  # PI BSD DOM1 config flags
..[\x0F\x5F\xAF]. # Clock rate
.{4}              # Boot address
.{4}              # libultra version
.{8}              # Checksum
.{8}              # Reserved
.{20}             # Game title
.{6}              # Reserved
[NDCEZ]           # Game code: Category code
.                 # Reserved
[A-Za-z0-9]{2}    # Game code: Unique code
.                 # ROM version
[\0A-LNPSUW-Z]    # Game code: Region code
.{4032}           # IPL3 code
''', re.VERBOSE | re.DOTALL)

N64_HEADER_SIZE: Final = 0x40
N64_IPL3_CSUM_START: Final = 0x00001000
N64_IPL3_CSUM_SIZE: Final = 0x00100000
N64_IPL3_CSUM_END: Final = N64_IPL3_CSUM_START + N64_IPL3_CSUM_SIZE
N64_FILE_SIZE: Final = FileSizeConstraint(
    minimum=1024 * 1024,
    maximum=240 * 1024 * 1024,
    alignment=4,
)


class N64CIC(StrEnum):
    '''Enumerable of CIC variants

       The CIC is the chip in an N64 cartridge responsible for region
       lockout and copy protection. Each CIC version corresponds to a
       specific version of the IPL3 boot code.

       DYNAMIC and XPLORE64 are special cases for specific
       debugging/cheating devices.'''
    __slots__ = ()
    CIC6101 = '6101'
    CIC6102 = '6102 / 7101'
    CIC7102 = '7102'
    CIC6103 = '6103 / 7103'
    CIC6105 = '6105 / 7105'
    CIC6106 = '6106 / 7106'
    DYNAMIC = 'Dynamic'
    XPLORE64 = 'Xplore64'
    UNKNOWN = 'Unknown'


class N64MediaType(StrEnum):
    '''Enumerable of media types for Nintendo 64 ROMs.

       The ‘Expandable’ types were part of what amounts to an early
       analog to DLC, the Game Pak would have the base game, and the
       associated 64DD disk would provide additional content. Only one
       game was commercially released that used this (F-Zero X).

       The Aleck64 was an arcade hardware platform based on the N64.'''
    __slots__ = ()
    GAME_PAK = 'Game Pak'
    DISK = '64DD Disk'
    EXPANDABLE_PAK = 'Expandable Game: Game Pak Part'
    EXPANDABLE_DISK = 'Expandable Game: 64DD Disk Part'
    ALECK64 = 'Aleck64 Game Pak'
    UNKNOWN = 'Unknown'


class N64Region(StrEnum):
    '''Enumerable of regions for Nintendo 64 ROMs.'''
    __slots__ = ()
    ALL = 'All'
    AUSTRALIA = 'Australia'
    BRAZIL = 'Brazil'
    CANADA = 'Canada'
    CHINA = 'China'
    EUROPE = 'Europe'
    FRANCE = 'France'
    GATEWAY64_NTSC = 'Gateway64 (NTSC)'
    GATEWAY64_PAL = 'Gateway64 (PAL)'
    GERMANY = 'Germany'
    ITALY = 'Italy'
    JAPAN = 'Japan'
    KOREA = 'Korea'
    NETHERLANDS = 'Netherlands'
    NORTH_AMERICA = 'North America'
    SCANDINAVIA = 'Scandinavia'
    SPAIN = 'Spain'
    UNKNOWN = 'Unknown'


N64_64DD_MEDIA: Final = frozenset({
    N64MediaType.DISK,
    N64MediaType.EXPANDABLE_DISK,
})

N64_IPL3_CSUM_SEED: Final = frozendict({
    N64CIC.CIC6101: 0x3f,
    N64CIC.CIC6102: 0x3f,
    N64CIC.CIC7102: 0x3f,
    N64CIC.CIC6103: 0x78,
    N64CIC.CIC6105: 0x91,
    N64CIC.CIC6106: 0x85,
})

N64_IPL3_CSUM_MAGIC: Final = frozendict({
    N64CIC.CIC6101: 0x5d588b65,
    N64CIC.CIC6102: 0x5d588b65,
    N64CIC.CIC7102: 0x5d588b65,
    N64CIC.CIC6103: 0x6c078965,
    N64CIC.CIC6105: 0x5d588b65,
    N64CIC.CIC6106: 0x6c078965,
})


def __uint32(i: int) -> int:
    '''Mask an integer to 32-bits'''
    return i & 0xffffffff


def n64_ipl3_checksum(cic: N64CIC, data: bytes) -> int:
    '''Compute the IPL3 checksum of the given data based on the specified CIC variant.

       The data must be at least 0x00101000 bytes long. The checksum is
       over the region from 0x00001000 to 0x00101000. The data _must_
       already be in the N64’s native (big-endian) byte order.

       The computation itself is a custom algorithm from Nintendo only
       used for this particular purpose, and produces a 64-bit integer
       as output. The initial state is computed from the combination
       of an 8-bit ‘seed’ provided by the CIC chip, and a ‘magic
       number’ hard-coded in the IPL3 code itself. Additionally, certain
       parts of the algorithm past the initial state vary based on the
       specific IPL3 code being used (and as a result depend directly
       on the particular CIC variant in the cartridge.

       Adapted from http://n64dev.org/n64crc.html, with some sanity
       checks.'''
    if len(data) < N64_IPL3_CSUM_END:
        raise ValueError('Data is too small')

    if len(data) % 4 != 0:
        raise ValueError('Data length must be an exact multiple of 4 bytes')

    seed = N64_IPL3_CSUM_SEED.get(cic, None)
    magic = N64_IPL3_CSUM_MAGIC.get(cic, None)

    if seed is None or magic is None:
        raise ValueError('Unknown CIC variant')

    mask = 0xffffffff
    t1 = t2 = t3 = t4 = t5 = t6 = ((seed * magic) + 1) & mask

    # Converting all words up front, inlining the 32-bit masking and
    # rotation, and reading the CIC 6105 table once avoid per-word
    # function calls and slicing. The loop itself must stay sequential,
    # because the update of t2 depends on its previous value.
    count = N64_IPL3_CSUM_SIZE // 4
    words = struct.unpack(f'>{count}I', data[N64_IPL3_CSUM_START:N64_IPL3_CSUM_END])
    table_start = N64_HEADER_SIZE + 0x0710
    table = struct.unpack('>64I', data[table_start:table_start + 0x100]) if cic == N64CIC.CIC6105 else None

    for index, d in enumerate(words):
        v = (t6 + d) & mask

        if v < t6:
            t4 = (t4 + 1) & mask

        t6 = v
        t3 ^= d
        shift = d & 0x1f
        r = ((d << shift) | (d >> (32 - shift))) & mask
        t5 = (t5 + r) & mask

        if t2 > d:
            t2 ^= r
        else:
            t2 ^= t6 ^ d

        if table is not None:
            t1 = (t1 + (table[index & 0x3f] ^ d)) & mask
        else:
            t1 = (t1 + (t5 ^ d)) & mask

    match cic:
        case N64CIC.CIC6103:
            return (
                __uint32((t6 ^ t4) + t3) << 32
            ) | (
                __uint32((t5 ^ t2) + t1)
            )
        case N64CIC.CIC6106:
            return (
                __uint32(__uint32(t6 * t4) + t3) << 32
            ) | (
                __uint32(__uint32(t5 * t2) + t1)
            )
        case _:
            return (
                __uint32(t6 ^ t4 ^ t3) << 32
            ) | (
                __uint32(t5 ^ t2 ^ t1)
            )


def _parse_clock_rate(header: BaseHeader) -> int:
    '''Parse the clock rate field from a N64 cartridge header.

       This field is used by early versions of the official SDK as
       a constant to translate from the Count register in the CPu to
       real time. The calculation is essentially never actually correct,
       but the value being ‘correct’ is important for some aspects
       of the behavior of games that used those versions of the official
       SDK.'''
    value = header.fields.get_value(int, 'Clock Rate')
    return int((value & 0xfffffff0) * 0.75)


def _parse_boot_address(header: BaseHeader) -> int:
    '''Parse the boot address from a N64 cartridge header.

       As the final step of the N64 boot process, the 1 MiB of ROM data
       starting immediately after the header gets copied to this address
       in system RAM, and then execution jumps to this address.

       The IPL3 code for two specific CIC variants handles this slightly
       differently, using an offset in addition to this value.'''
    value = header.fields.get_value(int, 'Boot Address')

    match header['CIC Variant'].value:
        case N64CIC.CIC6103:
            return value - 0x100000
        case N64CIC.CIC6106:
            return value - 0x200000
        case _:
            return value


def _parse_libultra_version(header: BaseHeader) -> str:
    '''Parse the libultra version out of a N64 cartridge header.'''
    version = header.fields.get_value(int, 'libultra Version')
    rev = header.fields.get_value(bytes, 'libultra Revision')
    v = str(version)

    if len(v) == 2 and rev[0] in range(0x41, 0x5B):
        return f'{v[0]}.{v[1]}{rev.decode("ascii")}'

    return f'Unknown ({version:02x} {rev[0]:02x})'


def _n64_file_checksum(cic: N64CIC, file: ROBinary) -> int:
    '''Compute the IPL3 checksum of a N64 ROM file in any byte order.

       Results are cached based on the source of the file, as described
       for frit.core.file.FileSource, together with the CIC variant, so that
       the checksum of a file opened with open_file() is computed only
       once when it is checked against several formats. Files from other
       sources are never cached.'''
    source = file_source(file)
    key = None if source is None else (source, cic)

    if key is not None and (cached := _N64_CHECKSUM_CACHE.get(key)) is not None:
        return cached

    cur = file.tell()
    file.seek(0, os.SEEK_SET)
    data = file.read(N64_IPL3_CSUM_END)
    file.seek(cur, os.SEEK_SET)

    if data[:0x4] == b'\x40\x12\x37\x80':
        data = byte_order_transform(data, (3, 2, 1, 0))
    elif data[:0x4] == b'\x37\x80\x40\x12':
        data = byte_order_transform(data, (1, 0, 3, 2))

    ret = n64_ipl3_checksum(cic, data)

    if key is not None:
        _N64_CHECKSUM_CACHE[key] = ret

    return ret


def _validate_n64_checksum(expected: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate the checksum of a N64 ROM.'''
    cic = cast(N64CIC, header['CIC Variant'].value)

    if cic not in N64_IPL3_CSUM_MAGIC.keys():
        return (None, 'Unknown CIC variant')

    actual = _n64_file_checksum(cic, file)

    if actual == expected:
        return (True, '')

    return (False, f'Actual: {actual}')


def _parse_media_type(header: BaseHeader) -> N64MediaType:
    '''Parse the media type from the game code in a N64 header.

       Most documentation refers to this as the ‘Category Code’, but
       it doesn’t officially identify anything but the media type.'''
    match header.fields.get_value(bytes, 'Category Code'):
        case b'N':
            return N64MediaType.GAME_PAK
        case b'D':
            return N64MediaType.DISK
        case b'C':
            return N64MediaType.EXPANDABLE_PAK
        case b'E':
            return N64MediaType.EXPANDABLE_DISK
        case b'Z':
            return N64MediaType.ALECK64
        case _:
            return N64MediaType.UNKNOWN


def _parse_region(header: BaseHeader) -> str:
    '''Parse the region from the game code in a N64 header.'''
    match header.fields.get_value(bytes, 'Destination Code'):
        case b'\0' | b'A':
            return N64Region.ALL
        case b'B':
            return N64Region.BRAZIL
        case b'C':
            return N64Region.CHINA
        case b'D':
            return N64Region.GERMANY
        case b'E':
            return N64Region.NORTH_AMERICA
        case b'F':
            return N64Region.FRANCE
        case b'G':
            return N64Region.GATEWAY64_NTSC
        case b'H':
            return N64Region.NETHERLANDS
        case b'I':
            return N64Region.ITALY
        case b'J':
            return N64Region.JAPAN
        case b'K':
            return N64Region.KOREA
        case b'L':
            return N64Region.GATEWAY64_PAL
        case b'N':
            return N64Region.CANADA
        case b'P' | b'X' | b'Y' | b'Z':
            return N64Region.EUROPE
        case b'S':
            return N64Region.SPAIN
        case b'U':
            return N64Region.AUSTRALIA
        case b'W':
            return N64Region.SCANDINAVIA
        case _:
            return N64Region.UNKNOWN


def _parse_rom_version(header: BaseHeader) -> int:
    '''Parse the ROM version from an N64 header.

       This is nontrivial because a de-facto standard extension to
       the official header that is used by a number of Homebrew games
       repurposes the field that normally stores the ROM version to
       encode information about the actual cartridge hardware.

       If we detect that usage, the ROM version will be reported as 0.'''
    version = header.fields.get_value(CompoundData, 'ROM Version')
    ext_marker = header.fields.get_value(bytes, 'Unique Code')

    if ext_marker == b'ED':
        return 0

    return int(version)


def _parse_save_type(header: BaseHeader) -> str | None:
    '''Parse the save type from an N64 header.

       This is a third-party extension to the header format that uses
       the high four bits of the ROM Version field to encode the save
       type. It originated with the EverDrive64 flashcart, but has since
       been included in the ‘Advanced Homebrew ROM Header’ format
       that the N64 homebrew community has agreed on.

       Normally, this extension usage is indicated by the ‘Unique
       Code’ (the middle two letters of the game code) being
       ‘ED’. However, there are some (rare) cases of ROMs which have
       a save type encoded in the ROM Version but lack this indicator,
       so if the high four bits of the ROM Version decode to a recognized
       save type, that will be reported even if the ‘Unique Code’
       is not ‘ED’'''
    match header.fields.get_value(int, 'ROM Version', 'Save Type'):
        case 0x01:
            return '4K EEPROM'
        case 0x02:
            return '16K EEPROM'
        case 0x03:
            return '256K SRAM'
        case 0x04:
            return '768K SRAM'
        case 0x05:
            return 'Flash RAM'
        case 0x06:
            return '1M SRAM'
        case v:
            if header.fields.get_value(bytes, 'Unique Code') == b'ED':
                if v == 0x00:
                    return 'No Save'

                return f'Unknown ({v})'

            return None


def _parse_advanced_homebrew(field: str, subfield: str) -> Callable[[BaseHeader], int | bool | None]:
    '''Create a parser for Advanced Homebrew specific fields.'''
    def f(header: BaseHeader) -> int | bool | None:
        if header.fields.get_value(bytes, 'Unique Code') == b'ED':
            data = header.fields.get_value(CompoundData, field)
            return data[subfield]

        return None

    return f


def _parse_cic_variant(header: BaseHeader) -> N64CIC:
    '''Infer the CIC variant ID for a N64 header.

       This is done by matching the CRC32 checksum of the IPL3 code in
       the header against a list of known variants.'''
    ipl3 = header.fields.get_value(bytes, 'IPL3')

    match zlib.crc32(ipl3):
        case 0x90BB6CB5:
            return N64CIC.CIC6102
        case 0x0B050EE0:
            return N64CIC.CIC6103
        case 0x98BC2C86:
            return N64CIC.CIC6105
        case 0xACC8580A:
            return N64CIC.CIC6106
        case 0x6170A4A1:
            return N64CIC.CIC6101
        case 0x009E9EA3:
            return N64CIC.CIC7102
        case 0xE8B8467D:
            return N64CIC.DYNAMIC
        case 0x2E46B62B:
            return N64CIC.XPLORE64
        case _:
            return N64CIC.UNKNOWN


N64_HEADER_FIELDS: Final = (
    HeaderFieldMeta(
        name='Reserved 1',
        type=FieldType.FIXED_STRING,
        size=1,
    ),
    HeaderFieldMeta(
        name='PI BSD DOM1 Config',
        type=FieldType.COMPOUND,
        extra=(
            CompoundFieldMeta(
                name='Reserved',
                type=CompoundFieldType.INTEGER,
                size=2,
            ),
            CompoundFieldMeta(
                name='RLS',
                type=CompoundFieldType.INTEGER,
                size=2,
            ),
            CompoundFieldMeta(
                name='PGS',
                type=CompoundFieldType.INTEGER,
                size=4,
            ),
            CompoundFieldMeta(
                name='PWD',
                type=CompoundFieldType.INTEGER,
                size=8,
            ),
            CompoundFieldMeta(
                name='LAT',
                type=CompoundFieldType.INTEGER,
                size=8,
            ),
        ),
    ),
    HeaderFieldMeta(
        name='Clock Rate',
        type=FieldType.INTEGER,
        size=4,
    ),
    HeaderFieldMeta(
        name='Boot Address',
        type=FieldType.INTEGER,
        size=4,
    ),
    HeaderFieldMeta(
        name='Reserved 2',
        type=FieldType.FIXED_STRING,
        size=2,
    ),
    HeaderFieldMeta(
        name='libultra Version',
        type=FieldType.INTEGER,
        size=1,
    ),
    HeaderFieldMeta(
        name='libultra Revision',
        type=FieldType.FIXED_STRING,
        size=1,
    ),
    HeaderFieldMeta(
        name='Checksum',
        type=FieldType.INTEGER,
        size=8,
    ),
    HeaderFieldMeta(
        name='Reserved 3',
        type=FieldType.FIXED_STRING,
        size=8,
    ),
    HeaderFieldMeta(
        name='Game Title',
        type=FieldType.FIXED_STRING,
        size=20,
    ),
    HeaderFieldMeta(
        name='Reserved 4',
        type=FieldType.FIXED_STRING,
        size=7,
    ),
    HeaderFieldMeta(
        name='Category Code',
        type=FieldType.FIXED_STRING,
        size=1,
    ),
    HeaderFieldMeta(
        name='Unique Code',
        type=FieldType.FIXED_STRING,
        size=2,
    ),
    HeaderFieldMeta(
        name='Destination Code',
        type=FieldType.FIXED_STRING,
        size=1,
    ),
    HeaderFieldMeta(
        name='ROM Version',
        type=FieldType.COMPOUND,
        extra=(
            CompoundFieldMeta(
                name='Save Type',
                type=CompoundFieldType.INTEGER,
                size=4,
            ),
            CompoundFieldMeta(
                name='Reserved',
                type=CompoundFieldType.INTEGER,
                size=2,
            ),
            CompoundFieldMeta(
                name='Region Free',
                type=CompoundFieldType.BOOLEAN,
            ),
            CompoundFieldMeta(
                name='Serial RTC',
                type=CompoundFieldType.BOOLEAN,
            ),
        ),
    ),
    HeaderFieldMeta(
        name='IPL3',
        type=FieldType.FIXED_STRING,
        size=4032,
    ),
)

N64_HEADER_DATA: Final[tuple[HeaderDataMeta, ...]] = (
    HeaderDataMeta(
        name='PI BSD DOM1 RLS',
        parser=parse_direct(int, 'PI BSD DOM1 Config', 'RLS'),
        validator=validate_via_header_regex,
    ),
    HeaderDataMeta(
        name='PI BSD DOM1 PGS',
        parser=parse_direct(int, 'PI BSD DOM1 Config', 'PGS'),
        validator=validate_via_header_regex,
    ),
    HeaderDataMeta(
        name='PI BSD DOM1 PWD',
        parser=parse_direct(int, 'PI BSD DOM1 Config', 'PWD'),
        validator=validate_via_header_regex,
    ),
    HeaderDataMeta(
        name='PI BSD DOM1 LAT',
        parser=parse_direct(int, 'PI BSD DOM1 Config', 'LAT'),
        validator=validate_via_header_regex,
    ),
    HeaderDataMeta(
        name='Reported Clock Rate',
        parser=_parse_clock_rate,
    ),
    HeaderDataMeta(
        name='Boot Address',
        parser=_parse_boot_address,
    ),
    HeaderDataMeta(
        name='libultra Version',
        parser=_parse_libultra_version,
    ),
    HeaderDataMeta(
        name='Checksum',
        validator=_validate_n64_checksum,
    ),
    HeaderDataMeta(
        name='Game Title',
        parser=parse_decode('shift_jisx0213', 'Game Title'),
        validator=validate_not_unknown,
    ),
    HeaderDataMeta(
        name='Media Type',
        parser=_parse_media_type,
        validator=validate_not_unknown,
    ),
    HeaderDataMeta(
        name='Region',
        parser=_parse_region,
        validator=validate_not_unknown,
    ),
    HeaderDataMeta(
        name='ROM Version',
        parser=_parse_rom_version,
    ),
    HeaderDataMeta(
        name='Advanced Homebrew Save Type',
        parser=_parse_save_type,
    ),
    HeaderDataMeta(
        name='Advanced Homebrew Region Free',
        parser=_parse_advanced_homebrew('ROM Version', 'Region Free'),
    ),
    HeaderDataMeta(
        name='Advanced Homebrew Serial RTC',
        parser=_parse_advanced_homebrew('ROM Version', 'Serial RTC'),
    ),
    HeaderDataMeta(
        name='CIC Variant',
        parser=_parse_cic_variant,
        validator=validate_not_unknown,
    ),
)


class N64NativeHeader(
    FixedHeader,
    name='Nintendo 64 Cartridge Header (Big Endian)',
    regex=N64_BE_HEADER_REGEX,
    offset=0,
    required=True,
    transform=None,
    fields=N64_HEADER_FIELDS,
    data=N64_HEADER_DATA,
):
    '''ROM header class for Nintendo 64 cartridge dumps in native byte order.'''
    __slots__ = ()


class _N64DDCartridgeHeader(
    N64NativeHeader,
    name='Nintendo 64 Cartridge Header (Big Endian)',
    regex=N64_BE_HEADER_REGEX,
    offset=0,
    required=False,
    transform=None,
    fields=N64_HEADER_FIELDS,
    data=N64_HEADER_DATA,
):
    __slots__ = ()


class N64LittleEndianHeader(
    FixedHeader,
    name='Nintendo 64 Cartridge Header (Little Endian)',
    regex=N64_LE_HEADER_REGEX,
    offset=0,
    required=True,
    transform=(3, 2, 1, 0),
    fields=N64_HEADER_FIELDS,
    data=N64_HEADER_DATA,
):
    '''ROM header class for Nintendo 64 cartridge dumps in little-endian byte order.'''
    __slots__ = ()


class N64BSHeader(
    FixedHeader,
    name='Nintendo 64 Cartridge Header (Byte Swapped)',
    regex=N64_BS_HEADER_REGEX,
    offset=0,
    required=True,
    transform=(1, 0, 3, 2),
    fields=N64_HEADER_FIELDS,
    data=N64_HEADER_DATA,
):
    '''ROM header class for Nintendo 64 cartridge dumps in byte-swapped byte order.'''
    __slots__ = ()


class N64LEMD5(
    FullHash,
    name='Custom (MD5 of big endian ROM)',
):
    __slots__ = (
        '__state',
    )

    def __init__(self: Self) -> None:
        self.__state = hashlib.md5(usedforsecurity=False)

    def update(self: Self, data: bytes) -> None:
        self.__state.update(byte_order_transform(data, (3, 2, 1, 0)))

    @property
    def value(self: Self) -> str:
        return self.__state.digest().hex()


class N64BSMD5(
    FullHash,
    name='Custom (MD5 of big endian ROM)',
):
    __slots__ = (
        '__state',
    )

    def __init__(self: Self) -> None:
        self.__state = hashlib.md5(usedforsecurity=False)

    def update(self: Self, data: bytes) -> None:
        self.__state.update(byte_order_transform(data, (1, 0, 3, 2)))

    @property
    def value(self: Self) -> str:
        return self.__state.digest().hex()


class N64LELRCRC(
    FullHash,
    name='Libretro CRC of big endian ROM',
):
    __slots__ = (
        '__state',
    )

    def __init__(self: Self) -> None:
        self.__state = 0

    def update(self: Self, data: bytes) -> None:
        self.__state = zlib.crc32(
            byte_order_transform(
                data,
                (3, 2, 1, 0),
            ),
            self.__state,
        )

    @property
    def value(self: Self) -> str:
        return f'{self.__state:08X}|crc'


class N64BSLRCRC(
    FullHash,
    name='Libretro CRC of big endian ROM',
):
    __slots__ = (
        '__state',
    )

    def __init__(self: Self) -> None:
        self.__state = 0

    def update(self: Self, data: bytes) -> None:
        self.__state = zlib.crc32(
            byte_order_transform(
                data,
                (1, 0, 3, 2),
            ),
            self.__state,
        )

    @property
    def value(self: Self) -> str:
        return f'{self.__state:08X}|crc'


class N64Native(
    FlatROM,
    name='Nintendo 64 Cartridge Dump (Native Format)',
    id='nintendo-64-native',
    aliases=frozenset({
        'n64-native',
        'z64',
    }),
    file_extensions=frozenset({
        '.z64',
        '.n64',
    }),
    platform=Platform.NINTENDO_64,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        N64NativeHeader,
    ),
    file_size=N64_FILE_SIZE,
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
    converter=ROMConverter({
        'nintendo-64-little-endian': convert_byte_order((3, 2, 1, 0)),
        'nintendo-64-byte-swapped': convert_byte_order((1, 0, 3, 2)),
    }),
):
    '''Class for N64 ROMs in native (big endian) format.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[N64Native],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if headers['Nintendo 64 Cartridge Header (Big Endian)']['Media Type'].value in N64_64DD_MEDIA:
            return FormatMatch.BAD_STRUCTURE

        return result


class N64LittleEndian(
    FlatROM,
    name='Nintendo 64 Cartridge Dump (Little Endian)',
    id='nintendo-64-little-endian',
    aliases=frozenset({
        'n64-little-endian',
    }),
    file_extensions=frozenset({
        '.n64',
    }),
    platform=Platform.NINTENDO_64,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        N64LittleEndianHeader,
    ),
    file_size=N64_FILE_SIZE,
    ra_hash=N64LEMD5,
    lr_crc=N64LELRCRC,
    converter=ROMConverter({
        'nintendo-64-native': convert_byte_order((3, 2, 1, 0)),
        'nintendo-64-byte-swapped': convert_byte_order((2, 3, 0, 1)),
    }),
):
    '''Class for N64 ROMs in little endian format.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[N64LittleEndian],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if headers['Nintendo 64 Cartridge Header (Little Endian)']['Media Type'].value in N64_64DD_MEDIA:
            return FormatMatch.BAD_STRUCTURE

        return result


class N64ByteSwapped(
    FlatROM,
    name='Nintendo 64 Cartridge Dump (Byte Swapped)',
    id='nintendo-64-byte-swapped',
    aliases=frozenset({
        'n64-byte-swapped',
        'v64',
    }),
    file_extensions=frozenset({
        '.v64',
        '.n64',
    }),
    platform=Platform.NINTENDO_64,
    media_types=(ROMMedia.CARTRIDGE,),
    headers=(
        N64BSHeader,
    ),
    file_size=N64_FILE_SIZE,
    ra_hash=N64BSMD5,
    lr_crc=N64BSLRCRC,
    converter=ROMConverter({
        'nintendo-64-native': convert_byte_order((1, 0, 3, 2)),
        'nintendo-64-little-endian': convert_byte_order((2, 3, 0, 1)),
    }),
):
    '''Class for N64 ROMs in byte swapped format.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[N64ByteSwapped],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        if headers['Nintendo 64 Cartridge Header (Byte Swapped)']['Media Type'].value in N64_64DD_MEDIA:
            return FormatMatch.BAD_STRUCTURE

        return result


N64: Final = CompoundROMFormat(
    name='Nintendo 64 Cartridge Dump',
    id='nintendo-64',
    aliases=frozenset({
        'n64',
    }),
    platform=Platform.NINTENDO_64,
    formats=(
        N64Native,
        N64ByteSwapped,
        N64LittleEndian,
    ),
)


class N64DD(
    MagneticROM,
    meta=_MagneticROMMeta,
    name='Nintendo 64 64DD Disk Image',
    id='nintendo-64-64dd',
    aliases=frozenset({
        'n64-64dd',
        '64dd',
        'ndd',
    }),
    file_extensions=frozenset({
        '.d64',
        '.ndd',
    }),
    platform=Platform.NINTENDO_64,
    media_types=(MagneticMedia.N64DD,),
    headers=(
        _N64DDCartridgeHeader,
    ),
    file_size=FileSizeConstraint(
        minimum=0x200,
        maximum=0x0435_b0c0,
        alignment=4,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for 64DD disk image ROMs.'''
    __slots__ = ('_filesystems',)

    def __init__(self: Self, path: Path, /, **kwargs: Any) -> None:
        super().__init__(path, **kwargs)
        source = self._parts['patched']
        disk = _probe_dd_disk(source)
        if disk is None and not self.headers:
            raise BadHeader
        self._filesystems = tuple(open_mfs(source, disk)) if disk is not None else ()
        for index, filesystem in enumerate(self._filesystems):
            self._parts[f'fs{index}'] = filesystem

    @property
    def filesystems(self: Self) -> tuple[MFSImage, ...]:
        '''The recognized MFS volumes in disk order, with the ROM volume first when present.'''
        return self._filesystems

    @classmethod
    def _match_format(
        cls: type[N64DD],
        file: Path | FileObjectInfo,
        *args: Any,
        patches: Sequence[str | Path | Patch] = (),
        autopatch: bool = False,
        skip_patch_formats: Collection[str] = (),
        skip_container_formats: Collection[str] = (),
        patch_limits: PatchLimits = DEFAULT_LIMITS,
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        result = super()._match_format(
            file, *args, patches=patches, autopatch=autopatch, skip_patch_formats=skip_patch_formats,
            skip_container_formats=skip_container_formats, patch_limits=patch_limits, ignore_extensions=ignore_extensions, **kwargs,
        )
        if result is FormatMatch.UNDETECTABLE or result >= FormatMatch.STRUCTURE_MATCH:
            return result
        if isinstance(file, FileObjectInfo):
            return cls._match_disk(file, result, ignore_extensions)
        with open_file(
            file, patches=patches, autopatch=autopatch, skip_patch_formats=skip_patch_formats,
            skip_container_formats=skip_container_formats, patch_limits=patch_limits,
        ) as opened:
            return cls._match_disk(opened, result, ignore_extensions)

    @classmethod
    def _match_disk(cls: type[N64DD], file: FileObjectInfo, result: FormatMatch, ignore_extensions: bool) -> FormatMatch:
        if _probe_dd_disk(file.file) is None:
            # Preserve the original minimum size and the required cartridge-style header for legacy images.
            with stream_lock(file.file):
                if not 0x10_0000 <= file_size(file.file) <= 0x0400_0000:
                    return FormatMatch.INVALID
            return FormatMatch.BAD_STRUCTURE if result in (FormatMatch.EXTENSION_MATCH, FormatMatch.NO_MATCH) else result
        if not ignore_extensions and has_extension(file.node.file_name, cls.META.file_extensions):
            return FormatMatch.FULL_MATCH
        return FormatMatch.STRUCTURE_MATCH

    @classmethod
    def _extra_match_checks(
        cls: type[N64DD],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        with stream_lock(file.file):
            if not 0x10_0000 <= file_size(file.file) <= 0x0400_0000:
                return FormatMatch.INVALID
        if headers['Nintendo 64 Cartridge Header (Big Endian)']['Media Type'].value not in N64_64DD_MEDIA:
            return FormatMatch.BAD_STRUCTURE

        return result


#: The formats provided by this module, in the order they are registered.
FORMATS: Final = (
    N64,
    N64DD,
    N64ByteSwapped,
    N64LittleEndian,
    N64Native,
)
