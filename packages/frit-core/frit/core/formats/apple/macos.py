# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Apple Mac OS executables.'''

import re

from typing import TYPE_CHECKING, Self, cast

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import HeaderFieldMeta
from ...rom.helpers.executable.pef import PEF_MAGIC
from ...struct import FieldType
from ...types.format import PRIORITY_DEFAULT
lazy from ...rom.header.exceptions import BadHeader
lazy from ...rom.helpers.executable.pef import InvalidPEF, parse_pef
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from typing import Final

    from ...rom.header.core import BaseHeader
    from ...rom.helpers.executable.pef import PEFHeader, PEFSection
    from ...types.file import ROBinary

PLATFORM: Final = Platform.APPLE_MACOS


def _pef_architecture(header: BaseHeader) -> str:
    return cast('MacOSPEFHeader', header).pef.architecture


def _pef_format_version(header: BaseHeader) -> int:
    return cast('MacOSPEFHeader', header).pef.format_version


def _pef_timestamp(header: BaseHeader) -> int:
    return cast('MacOSPEFHeader', header).pef.timestamp


def _pef_sections(header: BaseHeader) -> tuple[PEFSection, ...]:
    return cast('MacOSPEFHeader', header).pef.sections


class MacOSPEFHeader(
    FixedHeader,
    name='Mac OS PEF header',
    regex=re.compile(re.escape(PEF_MAGIC) + rb'.{32}', re.DOTALL),
    fields=(HeaderFieldMeta(name='PEF header', type=FieldType.FIXED_STRING, size=0x28),),
    data=(
        HeaderDataMeta(name='Architecture', parser=_pef_architecture),
        HeaderDataMeta(name='Format Version', parser=_pef_format_version),
        HeaderDataMeta(name='Timestamp', parser=_pef_timestamp),
        HeaderDataMeta(name='Sections', parser=_pef_sections),
    ),
):
    '''Classic Mac OS Preferred Executable Format (PEF) container header.'''
    __slots__ = ('_pef',)

    @property
    def pef(self: Self) -> PEFHeader:
        '''Parsed PEF container header.'''
        return self._pef

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)

        try:
            self._pef = parse_pef(file)
        except InvalidPEF as error:
            raise BadHeader(str(error)) from error


class MacOSPEFExecutable(
    FlatROM,
    name='Apple Mac OS Executable (PEF)',
    id='apple-macos-pef',
    aliases=frozenset({'macos-pef'}),
    priority=PRIORITY_DEFAULT,
    file_extensions=frozenset({'.pef', '.shlb'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(MacOSPEFHeader,),
    file_size=FileSizeConstraint(minimum=0x28),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''A Classic Mac OS Preferred Executable Format (PEF) executable or shared library.'''
    __slots__ = ()


FORMATS: Final = (MacOSPEFExecutable,)
