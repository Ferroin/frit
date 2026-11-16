# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Elektor TV Games Computer programs with a five-byte TVC header.'''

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
    'frit.core.util',
    'pathlib',
    're',
    'typing',
)

import re

from pathlib import Path
from typing import TYPE_CHECKING

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import HeaderROM
from ...rom.hash import LibRetroCRC, RAFullMD5
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta, validate_via_header_regex
from ...rom.header.fields import FieldType, HeaderFieldMeta
from ...types.format import FormatMatch
from ...util import file_size, has_extension

if TYPE_CHECKING:
    from typing import Any, Final

    from ...file import FileObjectInfo
    from ...rom.header.core import BaseHeader
    from ...rom.header.data import ValidationStatus
    from ...types.file import ROBinary


def _validate_load(address: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Require the payload to fit in the 15-bit S2650 address space.

       Some real files extend past the standard RAM into the PVI area,
       so this deliberately does not impose the standard RAM limit.
    '''
    valid = address + file_size(file) - 5 <= 0x8000
    return (valid, '' if valid else 'Program extends beyond the S2650 address space')


def _validate_execution(address: int, header: BaseHeader, file: ROBinary) -> ValidationStatus:
    '''Check that execution begins within the loaded program.'''
    start = header.fields.get_value(int, 'Load Address')
    valid = start <= address < start + file_size(file) - 5
    return (valid, '' if valid else 'Execution address is outside the loaded program')


class TVCHeader(
    FixedHeader,
    name='TVC file header',
    regex=re.compile(rb'\x02....', re.DOTALL),
    offset=0,
    required=True,
    fields=(
        HeaderFieldMeta(name='Signature', type=FieldType.FIXED_STRING, size=1),
        HeaderFieldMeta(name='Load Address', type=FieldType.INTEGER, size=2),
        HeaderFieldMeta(name='Execution Address', type=FieldType.INTEGER, size=2),
    ),
    data=(
        HeaderDataMeta(name='Signature', type=bytes, validator=validate_via_header_regex, must_validate=True),
        HeaderDataMeta(name='Load Address', validator=_validate_load),
        HeaderDataMeta(name='Execution Address', validator=_validate_execution),
    ),
):
    '''TVC marker followed by big-endian load and execution addresses.

       The format is documented by MAME's vc4000_state::quickload_cb:
       https://github.com/mamedev/mame/blob/master/src/mame/interton/vc4000.cpp
       Address validations are plausibility checks, not a full memory map
       validation, as files for expanded configurations also exist.
    '''
    __slots__ = ()


class TVGamesComputer(
    HeaderROM,
    name='Elektor TV Games Computer TVC Program',
    id='elektor-tv-games-computer',
    aliases=frozenset({'elektor-tvgc', 'tvgc'}),
    file_extensions=frozenset({'.tvc'}),
    platform=Platform.ELEKTOR_TV_GAMES_COMPUTER,
    media_types=(ROMMedia.CARTRIDGE,),
    file_size=FileSizeConstraint(minimum=6, maximum=0x8005),
    copier_header=TVCHeader,
    ra_hash=RAFullMD5,
    lr_crc=LibRetroCRC,
):
    '''TVC program with parsed addresses and a headerless data part.

       The TVC extension and marker identify the header; the addresses are additionally
       validated. Hashes cover the full file, including its header.
       PGM programs are a separate format and are not handled here.
    '''
    __slots__ = ()

    @classmethod
    def _match_format(
        cls: type[TVGamesComputer],
        file: Path | FileObjectInfo,
        *args: Any,
        ignore_extensions: bool = False,
        **kwargs: Any,
    ) -> FormatMatch:
        '''Require the TVC extension when extensions are checked because the marker is only one byte.'''
        result = super()._match_format(file, *args, ignore_extensions=ignore_extensions, **kwargs)

        if ignore_extensions or result <= FormatMatch.NO_MATCH:
            return result

        name = file.name if isinstance(file, Path) else file.node.file_name
        return result if has_extension(name, cls.META.file_extensions) else FormatMatch.NO_MATCH
