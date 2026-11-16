# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM classes for SNK Neo Geo Pocket and Neo Geo Pocket Color ROMs.

   Cartridges for both consoles have the same structure, and start
   with a header that holds a byte indicating the console that the
   cartridge is for. Dumps are named for the console that their
   cartridge was released for, and dumps of Neo Geo Pocket Color
   cartridges exist whose header does not indicate that console. The
   two are therefore told apart by file extension where it is one of
   theirs, and by the header otherwise.'''

from __future__ import annotations

__lazy_modules__: Final = (
    'frit.core.formats._platform',
    'frit.core.rom.base',
    'frit.core.rom.flat',
    'frit.core.rom.hash',
    'frit.core.rom.header.core',
    'frit.core.rom.header.data',
    'frit.core.rom.header.fields',
    'frit.core.types.format',
    'frit.core.types.frozen',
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
from ...rom.header.data import HeaderDataMeta, parse_ascii, validate_not_unknown, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.format import FormatMatch
from ...types.frozen import frozendict
from ...util import file_size

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final

    from ...file import FileObjectInfo
    from ...rom.header.core import VariableHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary

NEO_GEO_POCKET_HEADER_REGEX: Final = re.compile(rb'''
(?:COPYRIGHT|\ LICENSED)\ BY\ SNK\ CORPORATION # License
.{36}               # Entry point, catalog number, system, game title, and reserved bytes
''', re.VERBOSE | re.DOTALL)

_HEADER_SIZE: Final = 0x40

# The address that the start of the ROM is mapped at.
_ROM_BASE: Final = 0x20_0000

# The size of the address range starting at the base address, which
# the first 2 MiB of the ROM are mapped in.
_ROM_WINDOW: Final = 2 * 1024 * 1024

# The largest ROM that a cartridge can hold.
_MAX_ROM_SIZE: Final = 4 * 1024 * 1024

_SYSTEM_MONOCHROME: Final = 'Neo Geo Pocket'
_SYSTEM_COLOR: Final = 'Neo Geo Pocket Color'
_SYSTEMS: Final = frozendict({
    0x00: _SYSTEM_MONOCHROME,
    0x10: _SYSTEM_COLOR,
})


def _parse_license(header: BaseHeader) -> str:
    '''Parse the license text, which is padded with a leading space when shorter than its field.'''
    return header.fields.get_value(bytes, 'License').decode('ascii').strip()


def _validate_entry_point(entry: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Validate that the entry point is an address in the mapped part of the ROM that follows the header.'''
    end = _ROM_BASE + min(file_size(file), _ROM_WINDOW)

    if _ROM_BASE + _HEADER_SIZE <= entry < end:
        return (True, '')

    return (False, f'Entry point is not within {_ROM_BASE + _HEADER_SIZE:#08x}-{end - 1:#08x}')


def _parse_catalog_number(header: BaseHeader) -> str:
    '''Parse the catalog number of the game, which is written as four hexadecimal digits.'''
    return f'{header.fields.get_value(int, "Catalog Number"):04X}'


def _parse_system(header: BaseHeader) -> str:
    '''Parse the console that the cartridge is for.'''
    b = header.fields.get_value(int, 'System')

    return _SYSTEMS.get(b, f'Unknown ({b:#04x})')


class NeoGeoPocketHeader(
    FixedHeader,
    name='Neo Geo Pocket cartridge header',
    regex=NEO_GEO_POCKET_HEADER_REGEX,
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(
            name='License',
            type=FieldType.FIXED_STRING,
            size=28,
        ),
        HeaderFieldMeta(
            name='Entry Point',
            type=FieldType.INTEGER,
            size=4,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Catalog Number',
            type=FieldType.INTEGER,
            size=2,
            little_endian=True,
        ),
        HeaderFieldMeta(
            name='Catalog Sub-Number',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='System',
            type=FieldType.INTEGER,
            size=1,
        ),
        HeaderFieldMeta(
            name='Game Title',
            type=FieldType.FIXED_STRING,
            size=12,
        ),
        HeaderFieldMeta(
            name='Reserved',
            type=FieldType.FIXED_STRING,
            size=16,
        ),
    ),
    data=(
        HeaderDataMeta(
            name='License',
            parser=_parse_license,
            validator=validate_via_header_regex,
            must_validate=True,
        ),
        HeaderDataMeta(
            name='Entry Point',
            type=int,
            validator=_validate_entry_point,
        ),
        HeaderDataMeta(
            name='Catalog Number',
            parser=_parse_catalog_number,
        ),
        HeaderDataMeta(
            name='Catalog Sub-Number',
            type=int,
        ),
        HeaderDataMeta(
            name='System',
            parser=_parse_system,
            validator=validate_not_unknown,
        ),
        HeaderDataMeta(
            name='Game Title',
            parser=parse_ascii('Game Title'),
        ),
    ),
):
    '''Class for Neo Geo Pocket and Neo Geo Pocket Color cartridge headers.

       The header is part of the cartridge itself. It is the first 64
       bytes of the ROM, which the console maps at 0x200000, and
       consists of:

       - the license text (28 bytes), which is either ‘COPYRIGHT BY
         SNK CORPORATION’ or ‘ LICENSED BY SNK CORPORATION’;
       - the address at which the program starts as a little-endian
         32-bit integer;
       - the catalog number of the game as a little-endian 16-bit
         integer, which is written as four hexadecimal digits;
       - the catalog sub-number of the game;
       - the console that the cartridge is for: 0x00 for the Neo Geo
         Pocket, and 0x10 for the Neo Geo Pocket Color;
       - the title of the game in ASCII (12 bytes), padded with
         spaces or zero bytes;
       - 16 reserved bytes, which are zero.

       One of the two license texts must be present for the class to
       recognize the header. The entry point is additionally validated
       to be within the part of the ROM that is mapped at 0x200000 and
       follows the header, and the console to have a known value.'''
    __slots__ = ()


def _match_console(
    cls: type[FlatROM],
    other: type[FlatROM],
    system: str,
    headers: Mapping[str, FixedHeader | VariableHeader],
    file: FileObjectInfo,
    result: FormatMatch,
) -> FormatMatch:
    '''Decide whether a file with a valid header is for the console of `cls` instead of that of `other`.

       The file extension decides if it is one of either format.
       Otherwise the file is for the console of `cls` if the header
       indicates the console `system`.'''
    # The match of the grandparent class only considers the file extension.
    if super(FlatROM, cls)._match_format(file) > FormatMatch.NO_MATCH:
        return result

    if super(FlatROM, other)._match_format(file) > FormatMatch.NO_MATCH:
        return FormatMatch.NO_MATCH

    if headers[NeoGeoPocketHeader.META.name]['System'].value != system:
        return FormatMatch.BAD_STRUCTURE

    return result


_FILE_SIZE: Final = FileSizeConstraint(
    minimum=_HEADER_SIZE + 1,
    maximum=_MAX_ROM_SIZE,
)


class NeoGeoPocket(
    FlatROM,
    name='SNK Neo Geo Pocket Cartridge Dump',
    id='snk-neo-geo-pocket',
    aliases=frozenset({
        'neo-geo-pocket',
        'ngp',
    }),
    file_extensions=frozenset({
        '.ngp',
    }),
    platform=Platform.SNK_NEO_GEO_POCKET,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=_FILE_SIZE,
    headers=(
        NeoGeoPocketHeader,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Neo Geo Pocket format ROMs.

       All Neo Geo Pocket ROMs start with a 64 byte header, and are no
       more than 4 MiB in size.

       Files with the extension of Neo Geo Pocket Color ROMs do not
       match. Files with neither extension only match if their header
       indicates the Neo Geo Pocket.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        return _match_console(cls, NeoGeoPocketColor, _SYSTEM_MONOCHROME, headers, file, result)


class NeoGeoPocketColor(
    FlatROM,
    name='SNK Neo Geo Pocket Color Cartridge Dump',
    id='snk-neo-geo-pocket-color',
    aliases=frozenset({
        'neo-geo-pocket-color',
        'ngpc',
    }),
    file_extensions=frozenset({
        '.ngc',
    }),
    platform=Platform.SNK_NEO_GEO_POCKET_COLOR,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=_FILE_SIZE,
    headers=(
        NeoGeoPocketHeader,
    ),
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Neo Geo Pocket Color format ROMs.

       These have the same structure as Neo Geo Pocket ROMs.

       Files with the extension of Neo Geo Pocket ROMs do not match.
       Files with neither extension only match if their header
       indicates the Neo Geo Pocket Color.'''
    __slots__ = ()

    @classmethod
    def _extra_match_checks(
        cls: type[FlatROM],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch
    ) -> FormatMatch:
        return _match_console(cls, NeoGeoPocket, _SYSTEM_COLOR, headers, file, result)
