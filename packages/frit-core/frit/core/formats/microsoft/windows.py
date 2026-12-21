# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''ROM format classes for Microsoft Windows NE, LE, LX, PE, and PE32+ executables.'''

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
lazy from ...rom.helpers.executable.mz import InvalidMZ, parse_le_lx, parse_ne, parse_pe
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from typing import Final

    from ...rom.header.core import BaseHeader
    from ...rom.helpers.executable.mz import LELXHeader, NEHeader, PEHeader, PESection
    from ...types.file import ROBinary

PLATFORM: Final = Platform.MICROSOFT_WINDOWS

_MZ_STUB_REGEX: Final = re.compile(rb'(?:MZ|ZM).{62}', re.DOTALL)


def _ne_linker_version(header: BaseHeader) -> str:
    major, minor = cast('WindowsNEHeader', header).ne.linker_version
    return f'{major}.{minor}'


def _ne_target_os(header: BaseHeader) -> str:
    return cast('WindowsNEHeader', header).ne.target_os


def _ne_segment_count(header: BaseHeader) -> int:
    return cast('WindowsNEHeader', header).ne.segment_count


def _ne_entry_point(header: BaseHeader) -> str:
    ne = cast('WindowsNEHeader', header).ne
    return f'{ne.initial_cs:04x}:{ne.initial_ip:04x}'


class WindowsNEHeader(
    FixedHeader,
    name='Windows NE header',
    regex=_MZ_STUB_REGEX,
    fields=(HeaderFieldMeta(name='MZ stub', type=FieldType.FIXED_STRING, size=0x40),),
    data=(
        HeaderDataMeta(name='Linker Version', parser=_ne_linker_version),
        HeaderDataMeta(name='Target OS', parser=_ne_target_os),
        HeaderDataMeta(name='Segment Count', parser=_ne_segment_count),
        HeaderDataMeta(name='Entry Point', parser=_ne_entry_point),
    ),
):
    '''16-bit Windows New Executable (NE) header.'''
    __slots__ = ('_ne',)

    @property
    def ne(self: Self) -> NEHeader:
        '''Parsed NE header.'''
        return self._ne

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)

        try:
            self._ne = parse_ne(file)
        except InvalidMZ as error:
            raise BadHeader(str(error)) from error


class WindowsNEExecutable(
    FlatROM,
    name='Microsoft Windows Executable (NE)',
    id='microsoft-windows-ne',
    aliases=frozenset({'windows-ne'}),
    priority=PRIORITY_DEFAULT,
    file_extensions=frozenset({'.dll', '.drv', '.exe', '.fon'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(WindowsNEHeader,),
    file_size=FileSizeConstraint(minimum=0x80),
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
):
    '''A 16-bit Windows New Executable (NE) file.'''
    __slots__ = ()


def _lelx_cpu(header: BaseHeader) -> str:
    return cast('_WindowsLELXHeader', header).lelx.cpu


def _lelx_target_os(header: BaseHeader) -> str:
    return cast('_WindowsLELXHeader', header).lelx.target_os


def _lelx_page_count(header: BaseHeader) -> int:
    return cast('_WindowsLELXHeader', header).lelx.page_count


def _lelx_page_size(header: BaseHeader) -> int:
    return cast('_WindowsLELXHeader', header).lelx.page_size


def _lelx_eip(header: BaseHeader) -> int:
    return cast('_WindowsLELXHeader', header).lelx.eip


class _WindowsLELXHeader(
    FixedHeader,
    base=True,
    fields=(HeaderFieldMeta(name='MZ stub', type=FieldType.FIXED_STRING, size=0x40),),
):
    __slots__ = ('_lelx',)
    _expected_signature: str = ''

    @property
    def lelx(self: Self) -> LELXHeader:
        '''Parsed LE or LX header.'''
        return self._lelx

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)

        try:
            lelx = parse_le_lx(file)
        except InvalidMZ as error:
            raise BadHeader(str(error)) from error

        if lelx.signature != self._expected_signature:
            raise BadHeader(f'Expected {self._expected_signature} executable, got {lelx.signature}')
        self._lelx = lelx


class WindowsLEHeader(
    _WindowsLELXHeader,
    name='Windows LE header',
    regex=_MZ_STUB_REGEX,
    fields=(HeaderFieldMeta(name='MZ stub', type=FieldType.FIXED_STRING, size=0x40),),
    data=(
        HeaderDataMeta(name='CPU', parser=_lelx_cpu),
        HeaderDataMeta(name='Target OS', parser=_lelx_target_os),
        HeaderDataMeta(name='Page Count', parser=_lelx_page_count),
        HeaderDataMeta(name='Page Size', parser=_lelx_page_size),
        HeaderDataMeta(name='Entry Point', parser=_lelx_eip),
    ),
):
    '''Windows Linear Executable (LE) header.'''
    __slots__ = ()
    _expected_signature = 'LE'


class WindowsLEExecutable(
    FlatROM,
    name='Microsoft Windows Executable (LE)',
    id='microsoft-windows-le',
    aliases=frozenset({'windows-le'}),
    priority=PRIORITY_DEFAULT,
    file_extensions=frozenset({'.386', '.dll', '.exe', '.vxd'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(WindowsLEHeader,),
    file_size=FileSizeConstraint(minimum=0x80),
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
):
    '''A Windows Linear Executable (LE) file.'''
    __slots__ = ()


class WindowsLXHeader(
    _WindowsLELXHeader,
    name='Windows LX header',
    regex=_MZ_STUB_REGEX,
    fields=(HeaderFieldMeta(name='MZ stub', type=FieldType.FIXED_STRING, size=0x40),),
    data=(
        HeaderDataMeta(name='CPU', parser=_lelx_cpu),
        HeaderDataMeta(name='Target OS', parser=_lelx_target_os),
        HeaderDataMeta(name='Page Count', parser=_lelx_page_count),
        HeaderDataMeta(name='Page Size', parser=_lelx_page_size),
        HeaderDataMeta(name='Entry Point', parser=_lelx_eip),
    ),
):
    '''Linear Executable (LX) header.'''
    __slots__ = ()
    _expected_signature = 'LX'


class WindowsLXExecutable(
    FlatROM,
    name='Microsoft Windows Executable (LX)',
    id='microsoft-windows-lx',
    aliases=frozenset({'windows-lx'}),
    priority=PRIORITY_DEFAULT,
    file_extensions=frozenset({'.dll', '.exe'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(WindowsLXHeader,),
    file_size=FileSizeConstraint(minimum=0x80),
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
):
    '''A Linear Executable (LX) file.'''
    __slots__ = ()


def _pe_machine(header: BaseHeader) -> str:
    return cast('_WindowsPEHeader', header).pe.machine


def _pe_subsystem(header: BaseHeader) -> str:
    return cast('_WindowsPEHeader', header).pe.subsystem


def _pe_entry_point(header: BaseHeader) -> int:
    return cast('_WindowsPEHeader', header).pe.entry_point


def _pe_image_base(header: BaseHeader) -> int:
    return cast('_WindowsPEHeader', header).pe.image_base


def _pe_sections(header: BaseHeader) -> tuple[PESection, ...]:
    return cast('_WindowsPEHeader', header).pe.sections


class _WindowsPEHeader(
    FixedHeader,
    base=True,
    fields=(HeaderFieldMeta(name='MZ stub', type=FieldType.FIXED_STRING, size=0x40),),
):
    __slots__ = ('_pe',)
    _expect_pe32_plus: bool = False

    @property
    def pe(self: Self) -> PEHeader:
        '''Parsed PE or PE32+ header.'''
        return self._pe

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)

        try:
            pe = parse_pe(file)
        except InvalidMZ as error:
            raise BadHeader(str(error)) from error

        if pe.is_pe32_plus is not self._expect_pe32_plus:
            raise BadHeader('PE optional header format does not match expected PE32/PE32+ variant')
        self._pe = pe


class WindowsPEHeader(
    _WindowsPEHeader,
    name='Windows PE header',
    regex=_MZ_STUB_REGEX,
    fields=(HeaderFieldMeta(name='MZ stub', type=FieldType.FIXED_STRING, size=0x40),),
    data=(
        HeaderDataMeta(name='Machine', parser=_pe_machine),
        HeaderDataMeta(name='Subsystem', parser=_pe_subsystem),
        HeaderDataMeta(name='Entry Point', parser=_pe_entry_point),
        HeaderDataMeta(name='Image Base', parser=_pe_image_base),
        HeaderDataMeta(name='Sections', parser=_pe_sections),
    ),
):
    '''32-bit Windows Portable Executable (PE32) header.'''
    __slots__ = ()
    _expect_pe32_plus = False


class WindowsPEExecutable(
    FlatROM,
    name='Microsoft Windows Executable (PE)',
    id='microsoft-windows-pe',
    aliases=frozenset({'windows-pe'}),
    priority=PRIORITY_DEFAULT,
    file_extensions=frozenset({'.cpl', '.dll', '.efi', '.exe', '.ocx', '.scr', '.sys'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(WindowsPEHeader,),
    file_size=FileSizeConstraint(minimum=0x9c),
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
):
    '''A 32-bit Windows Portable Executable (PE32) file.'''
    __slots__ = ()


class WindowsPE32PlusHeader(
    _WindowsPEHeader,
    name='Windows PE32+ header',
    regex=_MZ_STUB_REGEX,
    fields=(HeaderFieldMeta(name='MZ stub', type=FieldType.FIXED_STRING, size=0x40),),
    data=(
        HeaderDataMeta(name='Machine', parser=_pe_machine),
        HeaderDataMeta(name='Subsystem', parser=_pe_subsystem),
        HeaderDataMeta(name='Entry Point', parser=_pe_entry_point),
        HeaderDataMeta(name='Image Base', parser=_pe_image_base),
        HeaderDataMeta(name='Sections', parser=_pe_sections),
    ),
):
    '''64-bit Windows Portable Executable (PE32+) header.'''
    __slots__ = ()
    _expect_pe32_plus = True


class WindowsPE32PlusExecutable(
    FlatROM,
    name='Microsoft Windows Executable (PE32+)',
    id='microsoft-windows-pe32plus',
    aliases=frozenset({'windows-pe32plus'}),
    priority=PRIORITY_DEFAULT,
    file_extensions=frozenset({'.cpl', '.dll', '.efi', '.exe', '.ocx', '.scr', '.sys'}),
    platform=PLATFORM,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(WindowsPE32PlusHeader,),
    file_size=FileSizeConstraint(minimum=0x9c),
    ra_hash=RANotSupported,
    lr_crc=RANotSupported,
):
    '''A 64-bit Windows Portable Executable (PE32+) file.'''
    __slots__ = ()


FORMATS: Final = (
    WindowsNEExecutable,
    WindowsLEExecutable,
    WindowsLXExecutable,
    WindowsPEExecutable,
    WindowsPE32PlusExecutable,
)
