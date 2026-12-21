# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for MS-DOS executables.'''

import re

from typing import TYPE_CHECKING, Self, cast

from .._platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import HeaderFieldMeta
from ...struct import FieldType
from ...types.format import PRIORITY_DEFAULT
lazy from ...rom.header.exceptions import BadHeader
lazy from ...rom.helpers.executable.mz import InvalidMZ, parse_mz
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from typing import Final

    from ...rom.header.core import BaseHeader
    from ...rom.helpers.executable.mz import MZHeader
    from ...types.file import ROBinary

PLATFORM: Final = Platform.MS_DOS

_MZ_REGEX: Final = re.compile(rb'(?:MZ|ZM).{26}', re.DOTALL)


def _mz_signature(header: BaseHeader) -> str:
    return cast('DOSMZHeader', header).mz.signature


def _mz_pages(header: BaseHeader) -> int:
    return cast('DOSMZHeader', header).mz.pages


def _mz_relocations(header: BaseHeader) -> int:
    return cast('DOSMZHeader', header).mz.relocations


def _mz_header_paragraphs(header: BaseHeader) -> int:
    return cast('DOSMZHeader', header).mz.header_paragraphs


def _mz_initial_cs_ip(header: BaseHeader) -> str:
    mz = cast('DOSMZHeader', header).mz
    return f'{mz.initial_cs:04x}:{mz.initial_ip:04x}'


def _mz_initial_ss_sp(header: BaseHeader) -> str:
    mz = cast('DOSMZHeader', header).mz
    return f'{mz.initial_ss:04x}:{mz.initial_sp:04x}'


class DOSMZHeader(
    FixedHeader,
    name='DOS MZ header',
    regex=_MZ_REGEX,
    fields=(HeaderFieldMeta(name='MZ header', type=FieldType.FIXED_STRING, size=0x1c),),
    data=(
        HeaderDataMeta(name='Signature', parser=_mz_signature),
        HeaderDataMeta(name='Pages', parser=_mz_pages),
        HeaderDataMeta(name='Relocations', parser=_mz_relocations),
        HeaderDataMeta(name='Header Paragraphs', parser=_mz_header_paragraphs),
        HeaderDataMeta(name='Initial CS:IP', parser=_mz_initial_cs_ip),
        HeaderDataMeta(name='Initial SS:SP', parser=_mz_initial_ss_sp),
    ),
):
    '''MS-DOS MZ executable header, excluding files with NE/LE/LX/PE extended headers.'''
    __slots__ = ('_mz',)

    @property
    def mz(self: Self) -> MZHeader:
        '''Parsed MZ header.'''
        return self._mz

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)

        try:
            mz = parse_mz(file)
        except InvalidMZ as error:
            raise BadHeader(str(error)) from error

        if mz.extended_signature is not None:
            raise BadHeader(f'File contains a {mz.extended_signature} extended executable header')

        self._mz = mz


class DOSMZExecutable(
    FlatROM,
    name='MS-DOS Executable (MZ)',
    id='microsoft-dos-mz',
    aliases=frozenset({'dos-mz', 'ms-dos-mz'}),
    priority=PRIORITY_DEFAULT,
    file_extensions=frozenset({'.exe'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(DOSMZHeader,),
    file_size=FileSizeConstraint(minimum=0x20),
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
):
    '''An MS-DOS executable in MZ format.'''
    __slots__ = ()


FORMATS: Final = (DOSMZExecutable,)
