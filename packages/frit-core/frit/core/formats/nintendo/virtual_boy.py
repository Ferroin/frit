# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM class for Nintendo Virtual Boy ROMs.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats._platform',
    'frit.core.rom.base',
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

from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import BaseHeader, FixedHeader
from ...rom.header.data import HeaderDataMeta, parse_ascii, parse_decode, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...util import file_size, is_power_of_two

if TYPE_CHECKING:
    from typing import Final

    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary

VIRTUAL_BOY_HEADER_REGEX: Final = re.compile(rb'''
.{20}               # Game title
\0{5}               # Reserved
[ -~]{2}            # Maker code
[ -~]{4}            # Game code
.                   # Version
''', re.VERBOSE | re.DOTALL)

# The offset of the header from the end of the ROM, where it is followed
# by the exception handlers of the processor.
_HEADER_OFFSET: Final = -0x220

# The size of the address range that the ROM of a game pak is mapped in.
_MAX_ROM_SIZE: Final = 16 * 1024 * 1024


def _parse_version(header: BaseHeader) -> str:
    '''Parse the version of the software, of which the header only holds the minor part.'''
    return f'1.{header.fields.get_value(int, "Version")}'


def _parse_rom_size(_header: BaseHeader, file: ROBinary) -> int:
    '''Parse the size of the ROM, which the header does not hold, from the size of the file.'''
    return file_size(file)


def _validate_rom_size(size: int) -> ValidationStatus:
    '''Validate that the ROM can be mirrored to fill its address range, which requires a power of two in size.'''
    if is_power_of_two(size):
        return (True, '')

    return (False, f'ROM size {size} is not a power of two')


class VirtualBoyHeader(
    FixedHeader,
    name='Virtual Boy ROM header',
    regex=VIRTUAL_BOY_HEADER_REGEX,
    offset=_HEADER_OFFSET,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='Game Title',
            type=FieldType.FIXED_STRING,
            size=20,
        ),
        HeaderFieldMeta(
            name='Reserved',
            type=FieldType.FIXED_STRING,
            size=5,
        ),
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
            name='Version',
            type=FieldType.INTEGER,
            size=1,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='Game Title',
            parser=parse_decode('shift_jis', 'Game Title'),
        ),
        HeaderDataMeta(
            name='Reserved',
            type=bytes,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Maker Code',
            parser=parse_ascii('Maker Code'),
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Game Code',
            parser=parse_ascii('Game Code'),
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Version',
            parser=_parse_version,
        ),
        HeaderDataMeta(
            name='ROM Size',
            parser=_parse_rom_size,
            validator=_validate_rom_size,
            size_check=True,
        ),
    ),
):
    '''Class for Virtual Boy ROM headers.

       The header is part of the ROM itself. The console maps the ROM so
       that it ends at the top of the address space, where the header
       occupies the 32 bytes at 0xFFFFFDE0, directly below the exception
       handlers of the processor. In a dump it is therefore found 0x220
       bytes before the end of the file. It consists of:

       - the title of the game in Shift JIS encoding (20 bytes), padded
         with spaces;
       - 5 reserved bytes, which are zero;
       - the 2 ASCII character code of the developer of the game;
       - the 4 ASCII character code of the game;
       - the minor version of the software as an unsigned byte, the
         major version always being 1.

       The reserved bytes must be zero and both codes must consist of
       printable ASCII characters for the class to recognize the
       header. The header does not hold the size of the ROM, which is
       taken from the size of the file instead, and is validated to be a
       power of two, as a ROM can only be mirrored to fill its address
       range if it is.'''
    __slots__ = ()


class VirtualBoy(
    FlatROM,
    name='Nintendo Virtual Boy Cartridge Dump',
    id='nintendo-virtual-boy',
    aliases=frozenset({
        'vb',
        'virtual-boy',
    }),
    file_extensions=frozenset({
        '.vb',
    }),
    platform=Platform.NINTENDO_VIRTUAL_BOY,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(
        minimum=-_HEADER_OFFSET,
        maximum=_MAX_ROM_SIZE,
    ),
    headers=(
        VirtualBoyHeader,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Virtual Boy format ROMs.

       All Virtual Boy ROMs include an internal ROM header 32 bytes in
       size that starts 0x220 bytes before the end of the ROM, and is
       followed by the exception handlers of the processor.

       ROMs are a power of two in size, and can be no larger than the
       16 MiB address range that the console maps them in.'''
    __slots__ = ()
