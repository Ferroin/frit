# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes shared by the Commodore 8-bit computers.'''

import re

from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.format import PRIORITY_HEURISTIC
lazy from ...types.format import FormatMatch
lazy from ...util import file_size

if TYPE_CHECKING:
    from collections.abc import Mapping
    from typing import Final

    from ...file import FileObjectInfo
    from ...rom.header.core import BaseHeader, VariableHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary

PLATFORM: Final = Platform.COMMODORE_8BIT

#: Size of the address space of the 6502 family CPUs used by the Commodore 8-bit computers.
_ADDRESS_SPACE: Final = 0x10000

#: Start of BASIC program memory on the Commodore 8-bit computers, used as the load address of BASIC programs.
BASIC_STARTS: Final = frozendict({
    0x0401: 'BASIC (PET, or VIC-20 with 3K expansion)',
    0x0801: 'BASIC (C64)',
    0x1001: 'BASIC (Plus/4, C16, or unexpanded VIC-20)',
    0x1201: 'BASIC (VIC-20 with 8K or larger expansion)',
    0x1c01: 'BASIC (C128)',
})


def _parse_program_type(header: BaseHeader) -> str:
    '''Describe the program by its load address.'''
    return BASIC_STARTS.get(header.fields.get_value(int, 'Load Address'), 'Machine code or data')


def _validate_program_end(load: int, _header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Check that the program data fits in the address space above its load address.'''
    end = load + file_size(file) - 2
    if end <= _ADDRESS_SPACE:
        return (True, '')
    return (False, f'Program data runs past the end of the address space to ${end:x}')


class CBMProgramHeader(
    FixedHeader,
    name='Program Header',
    regex=re.compile(rb'..', re.DOTALL),
    required=True,
    fields=(
        HeaderFieldMeta(name='Load Address', type=FieldType.INTEGER, size=2, little_endian=True),
    ),
    data=(
        HeaderDataMeta(name='Load Address', type=int, validator=_validate_program_end),
        HeaderDataMeta(name='Program Type', parser=_parse_program_type),
    ),
):
    '''Class for the load address at the start of Commodore program files.'''
    __slots__ = ()


class CBMProgram(
    FlatROM,
    name='Commodore Program File in PRG Format',
    id='commodore-8bit-prg',
    file_extensions=frozenset({
        '.prg',
    }),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(CBMProgramHeader,),
    file_size=FileSizeConstraint(
        minimum=3,
        maximum=_ADDRESS_SPACE + 2,
    ),
    priority=PRIORITY_HEURISTIC,
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''Class for Commodore program files in PRG format.

       A PRG file holds a 2-byte little-endian load address followed by the
       data loaded there. Nothing else marks the format, so files are only
       detected by their extension, and match heuristically when they load at
       the start of BASIC memory of one of the Commodore 8-bit computers.'''
    __slots__ = ()

    @classmethod
    def _probe_structure(cls: type[CBMProgram], file: ROBinary, size: int) -> bool:
        return False

    @classmethod
    def _extra_match_checks(
        cls: type[CBMProgram],
        headers: Mapping[str, FixedHeader | VariableHeader],
        file: FileObjectInfo,
        result: FormatMatch,
    ) -> FormatMatch:
        # A program that overruns the address space is not a PRG file, and
        # nothing else in the file could support a partial structure match.
        if result != FormatMatch.FULL_MATCH:
            return FormatMatch.BAD_STRUCTURE
        load = headers['Program Header'].fields.get_value(int, 'Load Address')
        return FormatMatch.HEURISTIC_MATCH if load in BASIC_STARTS else FormatMatch.EXTENSION_MATCH


#: The formats provided by this module.
FORMATS: Final = (
    CBMProgram,
)
