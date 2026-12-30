# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Commodore Amiga executables.'''

import re

from typing import TYPE_CHECKING, Self, cast

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import HeaderFieldMeta
from ...rom.helpers.executable.hunk import HUNK_HEADER_MAGIC
from ...struct import FieldType
from ...types.format import PRIORITY_DEFAULT
lazy from ...rom.header.exceptions import BadHeader
lazy from ...rom.helpers.executable.hunk import InvalidHunk, parse_hunk
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from typing import Final

    from ...rom.header.core import BaseHeader
    from ...rom.helpers.executable.hunk import HunkEntry, HunkHeader
    from ...types.file import ROBinary

PLATFORM: Final = Platform.COMMODORE_AMIGA


def _hunk_libraries(header: BaseHeader) -> tuple[str, ...]:
    return cast('AmigaHunkHeader', header).hunk.resident_libraries


def _hunk_table_size(header: BaseHeader) -> int:
    return cast('AmigaHunkHeader', header).hunk.table_size


def _hunk_entries(header: BaseHeader) -> tuple[HunkEntry, ...]:
    return cast('AmigaHunkHeader', header).hunk.hunks


class AmigaHunkHeader(
    FixedHeader,
    name='Amiga Hunk header',
    regex=re.compile(re.escape(HUNK_HEADER_MAGIC) + rb'.{16}', re.DOTALL),
    fields=(HeaderFieldMeta(name='Hunk header', type=FieldType.FIXED_STRING, size=0x14),),
    data=(
        HeaderDataMeta(name='Resident Libraries', parser=_hunk_libraries),
        HeaderDataMeta(name='Table Size', parser=_hunk_table_size),
        HeaderDataMeta(name='Hunks', parser=_hunk_entries),
    ),
):
    '''AmigaOS Hunk executable header.'''
    __slots__ = ('_hunk',)

    @property
    def hunk(self: Self) -> HunkHeader:
        '''Parsed Amiga Hunk header.'''
        return self._hunk

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)

        try:
            self._hunk = parse_hunk(file)
        except InvalidHunk as error:
            raise BadHeader(str(error)) from error


class AmigaHunkExecutable(
    FlatROM,
    name='Commodore Amiga Executable (Hunk)',
    id='commodore-amiga-hunk',
    aliases=frozenset({'amiga-hunk'}),
    priority=PRIORITY_DEFAULT,
    file_extensions=frozenset({'.exe', '.hunk'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(AmigaHunkHeader,),
    file_size=FileSizeConstraint(minimum=0x14),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''An AmigaOS Hunk executable file.'''
    __slots__ = ()


FORMATS: Final = (AmigaHunkExecutable,)
