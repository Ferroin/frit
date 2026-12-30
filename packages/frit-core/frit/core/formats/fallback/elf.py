# Copyright (c) 2026 Austin S. Hemmelgarn
# SPDX-License-Identifier: GPL-3.0-or-later

'''Fallback format for Executable and Linkable Format (ELF) files.'''

import re

from typing import TYPE_CHECKING, Final, Self, cast

from ..platform import Platform
from ...rom.base import FileSizeConstraint, ROMMedia
from ...rom.flat import FlatROM
from ...rom.hash import LibRetroCRC, RANotSupported
from ...rom.header.core import FixedHeader
from ...rom.header.data import HeaderDataMeta
from ...rom.header.fields import HeaderFieldMeta
from ...rom.helpers.executable.elf import ELF_MAGIC
from ...struct import FieldType
from ...types.format import PRIORITY_FALLBACK
lazy from ...rom.header.exceptions import BadHeader
lazy from ...rom.helpers.executable.elf import PT_LOAD, InvalidELF, parse_elf
lazy from ...util import stream_lock

if TYPE_CHECKING:
    from ...rom.header.core import BaseHeader
    from ...rom.helpers.executable.elf import ELFHeader, ELFSegment
    from ...types.file import ROBinary

_ELF_TYPES: Final = frozendict({
    0: 'ET_NONE',
    1: 'ET_REL',
    2: 'ET_EXEC',
    3: 'ET_DYN',
    4: 'ET_CORE',
})

_ELF_MACHINES: Final = frozendict({
    0: 'EM_NONE',
    2: 'EM_SPARC',
    3: 'EM_386',
    4: 'EM_68K',
    8: 'EM_MIPS',
    20: 'EM_PPC',
    21: 'EM_PPC64',
    40: 'EM_ARM',
    42: 'EM_SH',
    43: 'EM_SPARCV9',
    50: 'EM_IA_64',
    62: 'EM_X86_64',
    183: 'EM_AARCH64',
    243: 'EM_RISCV',
})

_ELF_OSABIS: Final = frozendict({
    0: 'System V',
    1: 'HP-UX',
    2: 'NetBSD',
    3: 'Linux',
    6: 'Solaris',
    7: 'AIX',
    8: 'IRIX',
    9: 'FreeBSD',
    12: 'OpenBSD',
    64: 'ARM EABI',
    97: 'ARM',
    255: 'Standalone',
})


def _elf_object_type(header: BaseHeader) -> str:
    elf_type = cast('GenericELFHeader', header).elf.type
    return _ELF_TYPES.get(elf_type, f'0x{elf_type:04x}')


def _elf_bits(header: BaseHeader) -> int:
    return cast('GenericELFHeader', header).elf.bits


def _elf_byte_order(header: BaseHeader) -> str:
    return cast('GenericELFHeader', header).elf.byte_order


def _elf_os_abi(header: BaseHeader) -> str:
    os_abi = cast('GenericELFHeader', header).elf.os_abi
    return _ELF_OSABIS.get(os_abi, f'0x{os_abi:02x}')


def _elf_machine(header: BaseHeader) -> str:
    machine = cast('GenericELFHeader', header).elf.machine
    return _ELF_MACHINES.get(machine, f'0x{machine:04x}')


def _elf_entry_point(header: BaseHeader) -> int:
    return cast('GenericELFHeader', header).elf.entry_point


def _elf_flags(header: BaseHeader) -> int:
    return cast('GenericELFHeader', header).elf.flags


def _elf_load_segments(header: BaseHeader) -> tuple[ELFSegment, ...]:
    return cast('GenericELFHeader', header).load_segments


class GenericELFHeader(
    FixedHeader,
    name='ELF header',
    regex=re.compile(re.escape(ELF_MAGIC) + rb'.{48}', re.DOTALL),
    fields=(HeaderFieldMeta(name='ELF header', type=FieldType.FIXED_STRING, size=0x34),),
    data=(
        HeaderDataMeta(name='Object Type', parser=_elf_object_type),
        HeaderDataMeta(name='Bits', parser=_elf_bits),
        HeaderDataMeta(name='Byte Order', parser=_elf_byte_order),
        HeaderDataMeta(name='OS/ABI', parser=_elf_os_abi),
        HeaderDataMeta(name='Machine', parser=_elf_machine),
        HeaderDataMeta(name='Entry Point', parser=_elf_entry_point),
        HeaderDataMeta(name='Flags', parser=_elf_flags),
        HeaderDataMeta(name='Load Segments', parser=_elf_load_segments),
    ),
):
    '''ELF file header and program headers.'''
    __slots__ = ('_elf', '_load_segments')

    @property
    def elf(self: Self) -> ELFHeader:
        '''Parsed ELF header, including every program header.'''
        return self._elf

    @property
    def load_segments(self: Self) -> tuple[ELFSegment, ...]:
        '''Loadable program segments.'''
        return self._load_segments

    def _init_header(self: Self, file: ROBinary) -> None:
        with stream_lock(file):
            super()._init_header(file)

        try:
            elf = parse_elf(file)
        except InvalidELF as error:
            raise BadHeader(str(error)) from error

        self._elf = elf
        self._load_segments = tuple(segment for segment in elf.segments if segment.type == PT_LOAD)


class GenericELF(
    FlatROM,
    name='Generic ELF executable',
    id='unknown-elf',
    priority=PRIORITY_FALLBACK,
    aliases=frozenset({'elf'}),
    file_extensions=frozenset({'.axf', '.elf', '.irx', '.o', '.out', '.prx', '.so'}),
    fallback=True,
    platform=Platform.UNKNOWN,
    media_types=(ROMMedia.DIGITAL_FILE,),
    headers=(GenericELFHeader,),
    file_size=FileSizeConstraint(minimum=0x34),
    ra_hash=RANotSupported,
    lr_crc=LibRetroCRC,
):
    '''ELF files that do not match a more specific platform.'''
    __slots__ = ()


FORMATS: Final = (GenericELF,)
